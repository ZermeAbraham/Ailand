"""Controlador de toasts accionables, capturas/editor, descargas/ZIP, Steam, contexto y Discord Voice HUD."""

from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Optional

from PySide6.QtCore import QBuffer, QEasingCurve, QIODevice, QObject, QRectF, QTimer, Qt
from PySide6.QtGui import QImage

from app.services.context_service import (
    IDLE_CONTEXT,
    ActivityContext,
    ContextualSuggestion,
)
from app.services.discord_service import DiscordVoiceState
from app.services.download_monitor import DownloadProgress
from app.ui.compact_pill import ToastAction, compute_toast_action_rects

if TYPE_CHECKING:
    from app.ui.island_window import IslandWindow

log = logging.getLogger("ailand.contextual")

_IMAGE_EXTS: frozenset[str] = frozenset({".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"})
_ARCHIVE_EXTS: frozenset[str] = frozenset({".rar", ".7z", ".tar", ".gz"})
_INSTALLER_EXTS: frozenset[str] = frozenset({".exe", ".msi", ".msix"})


@dataclass
class _DeferredToast:
    title: str
    subtitle: str
    duration_ms: int
    category: str
    badge_text: str
    actions: list[ToastAction]
    on_dismiss: Optional[Callable[[], None]]
    priority: int


def _toast_priority(category: str, has_actions: bool) -> int:
    cat = (category or "info").strip().lower()
    if cat == "otp":
        return 100
    if cat == "vram":
        return 90
    if cat == "discord" and has_actions:
        return 70
    if has_actions:
        return 50
    if cat in ("gamer", "gamepad", "display"):
        return 35
    return 10


class ContextualActionsController(QObject):
    """Gestiona toasts con botones, capturas/editor rápido, descargas/ZIP asíncrono, Steam, contexto y Discord."""

    def __init__(self, window: IslandWindow) -> None:
        super().__init__(window)
        self._win = window
        storage = window.storage

        self.contextual_mode = bool(storage.get_setting("contextual_mode", True))
        self.contextual_suggestions = bool(storage.get_setting("contextual_suggestions", True))
        self.current_context: ActivityContext = IDLE_CONTEXT

        self.last_own_screenshot_mono = 0.0
        self.last_screenshot_toast_mono = 0.0
        self.pending_ext_screenshot: Optional[dict] = None
        self.screenshot_editor = None
        self.image_preview = None
        self.pinned_screenshots: list = []
        self.active_download: Optional[DownloadProgress] = None

        self.discord_joined_for_game = False
        self.discord_hud_over_paused_game = False
        self.discord_game_pending_name = ""
        self._discord_prompted_sessions: set[tuple[str, int]] = set()
        self._discord_prompted_exe_until: dict[str, float] = {}
        self._discord_active_game_session: tuple[str, int] = ("", 0)

        self.toast_title: str = ""
        self.toast_subtitle: str = ""
        self.toast_category: str = "info"
        self.toast_badge: str = ""
        self.toast_actions: list[ToastAction] = []
        self.toast_dismiss_cb: Optional[Callable[[], None]] = None
        self._toast_return_to_orb: bool = False
        self.toast_hovered_idx: int = -1
        self.toast_paused_remaining_ms: int = 0
        self.toast_hover_paused: bool = False
        self.toast_started_mono: float = 0.0
        self.toast_duration_ms: int = 2800
        self._discord_hud_active: bool = False
        self._deferred_toast: Optional[_DeferredToast] = None

        self.bg_cancel_event = threading.Event()
        self.bg_threads: list[threading.Thread] = []

        # Timers propios (hijos de self -> visibles en window.findChildren(QTimer))
        self.toast_timer = QTimer(self)
        self.toast_timer.setSingleShot(True)
        self.toast_timer.timeout.connect(self.end_toast)

        self.toast_banner_timer = QTimer(self)
        self.toast_banner_timer.setSingleShot(True)
        self.toast_banner_timer.timeout.connect(self.hide_toast_banner)

        self.ext_screenshot_timer = QTimer(self)
        self.ext_screenshot_timer.setSingleShot(True)
        self.ext_screenshot_timer.timeout.connect(self.show_pending_ext_screenshot_toast)

        self.discord_game_hide_timer = QTimer(self)
        self.discord_game_hide_timer.setSingleShot(True)
        self.discord_game_hide_timer.setInterval(10_000)
        self.discord_game_hide_timer.timeout.connect(self._on_discord_game_hide_timeout)

        self.discord_topmost_timer = QTimer(self)
        self.discord_topmost_timer.setInterval(350)
        self.discord_topmost_timer.timeout.connect(self._reassert_discord_prompt_topmost)

    def _on_discord_game_hide_timeout(self) -> None:
        self.discord_topmost_timer.stop()
        self._win.gaming.finish_game_hide_with_crt()

    def _reassert_discord_prompt_topmost(self) -> None:
        w = self._win
        if w._shutdown_done or not self.discord_game_pending_name:
            self.discord_topmost_timer.stop()
            return
        if w.isVisible():
            w._raise_topmost()

    def stash_current_toast_as_deferred(self) -> None:
        """Guarda el toast accionable actual en la ranura única diferida al interrumpirlo por App Launch."""
        w = self._win
        if w._state != "toast" or not self.toast_actions:
            return
        rem = self.toast_timer.remainingTime() if self.toast_timer.isActive() else self.toast_paused_remaining_ms
        if rem <= 400:
            rem = max(2500, self.toast_duration_ms)
        prio = _toast_priority(self.toast_category, True)
        if self._deferred_toast is None or prio >= self._deferred_toast.priority:
            self._deferred_toast = _DeferredToast(
                title=self.toast_title,
                subtitle=self.toast_subtitle,
                duration_ms=int(rem),
                category=self.toast_category,
                badge_text=self.toast_badge,
                actions=list(self.toast_actions),
                on_dismiss=self.toast_dismiss_cb,
                priority=prio,
            )

    def flush_deferred_toast(self) -> bool:
        """Muestra la única notificación diferida pendiente cuando la isla vuelve a estar libre."""
        w = self._win
        pending = self._deferred_toast
        if pending is None:
            return False
        if w._shutdown_done or w._paused_for_game or w._gaming_mode_active or w._state != "compact":
            return False
        self._deferred_toast = None
        self.show_toast(
            pending.title,
            pending.subtitle,
            duration_ms=pending.duration_ms,
            category=pending.category,
            badge_text=pending.badge_text,
            actions=pending.actions or None,
            on_dismiss=pending.on_dismiss,
        )
        return True

    # ── Toasts accionables e interacción ──────────────────────────────────────
    def hide_toast_banner(self) -> None:
        w = self._win
        if w._hub_container is not None and hasattr(w, "_toast_banner"):
            w._toast_banner.setVisible(False)

    def show_toast(
        self,
        title: str,
        subtitle: str = "",
        duration_ms: int = 2800,
        category: str = "info",
        badge_text: str = "",
        actions: Optional[list[ToastAction]] = None,
        on_dismiss: Optional[Callable[[], None]] = None,
        force_over_launch: bool = False,
    ) -> None:
        w = self._win
        cat = category or "info"
        has_acts = bool(actions)
        prio = _toast_priority(cat, has_acts)
        if (w._gamer_isolated or w._gaming_mode_active) and cat not in (
            "gamepad",
            "gamer",
            "display",
            "vram",
            "discord",
        ):
            return
        if (w._paused_for_game and cat != "discord") or w._state in ("game_bar", "vram_alert"):
            return
        if w._paused_for_game and not has_acts and not w.isVisible():
            return
        if w._state == "toast" and self.toast_category == "otp" and cat != "otp":
            return
        if (
            w._state == "toast"
            and bool(self.toast_actions)
            and not actions
            and cat not in ("otp", "discord", "gamer")
        ):
            return

        # Arbitraje con animaciones de apertura (OTP y force_over_launch ganan; el resto espera en ranura única)
        if w._state == "app_launch":
            if cat == "otp" or force_over_launch:
                w.app_launch.cancel(restore_compact=False)
            else:
                if w.app_launch.exit_mode == "normal":
                    if self._deferred_toast is None or prio >= self._deferred_toast.priority:
                        self._deferred_toast = _DeferredToast(
                            title=title,
                            subtitle=subtitle,
                            duration_ms=max(1, int(duration_ms)),
                            category=cat,
                            badge_text=badge_text or "",
                            actions=list(actions) if actions else [],
                            on_dismiss=on_dismiss,
                            priority=prio,
                        )
                return

        allow_from_orb = has_acts and w._state == "orb"
        allow_discord_breakout = cat == "discord" and has_acts
        allow_breakout = allow_from_orb or allow_discord_breakout
        if w._state in ("orb", "fullscreen_micro", "expanded", "quick_ask") and cat != "otp" and not allow_breakout:
            if w._state == "expanded" and w._hub_container is not None:
                msg = f"{title} — {subtitle}" if subtitle else title
                w._toast_banner.setText(msg)
                w._toast_banner.setVisible(True)
                self.toast_banner_timer.start(max(1, int(duration_ms)))
            return
        if (cat == "otp" or allow_breakout) and w._state in ("expanded", "quick_ask", "orb", "fullscreen_micro"):
            self._toast_return_to_orb = w._state == "orb" and not allow_discord_breakout
            w._hide_all_child_widgets()
        elif w._state != "toast":
            self._toast_return_to_orb = False

        self.toast_title = title
        self.toast_subtitle = subtitle
        self.toast_category = cat
        self.toast_badge = badge_text or ""
        self.toast_actions = list(actions) if actions else []
        self.toast_dismiss_cb = on_dismiss
        self.toast_hovered_idx = -1
        self.toast_hover_paused = False
        self.toast_paused_remaining_ms = 0
        self.toast_started_mono = time.monotonic()
        self.toast_duration_ms = max(1, int(duration_ms))

        w._compact_resizing = False
        w._collapse_snapshot = None
        w._collapse_snapshot_rect = QRectF()
        hwnd_rect, target_pill = w._window_geometry_for_state("toast")
        start_rect = QRectF(w._current_rect)
        w._morph_anim.stop()
        w._state = "toast"
        w._morph_kind = "toast"
        w._raw_morph_progress = 0.0
        w._overlap_fade_started = False
        if not w.isVisible() and (allow_discord_breakout or cat == "otp"):
            w.show()
        w._sync_gaming_opacity()
        w._animate_oled_mix()
        w._update_pulse_rate()
        w._atomic_set_geometry(hwnd_rect, start_rect, start_rect, target_pill)
        w._start_morph(200, QEasingCurve.Type.OutCubic)
        self.toast_timer.start(duration_ms)
        if (self.toast_actions or cat == "otp") and w.isVisible():
            w._raise_topmost()
            w.raise_()

    def _finish_toast_dismiss(self, run_cb: bool = False) -> None:
        w = self._win
        dismiss_cb = self.toast_dismiss_cb if run_cb else None
        had_pending_game = bool(self.discord_game_pending_name)
        was_hud_over_paused = self.discord_hud_over_paused_game
        return_to_orb = self._toast_return_to_orb

        self.toast_timer.stop()
        self.discord_topmost_timer.stop()
        self._discord_hud_active = False
        self.toast_actions = []
        self.toast_dismiss_cb = None
        self._toast_return_to_orb = False
        self.toast_hovered_idx = -1
        self.toast_hover_paused = False
        w.setCursor(Qt.CursorShape.ArrowCursor)

        if dismiss_cb is not None:
            try:
                dismiss_cb()
            except Exception as exc:
                log.warning("Error en callback de descarte de toast: %s", exc)

        if had_pending_game and run_cb:
            self.discord_game_hide_timer.stop()
            w.gaming.finish_game_hide_with_crt()
            return
        if was_hud_over_paused:
            self.discord_hud_over_paused_game = False
            if w._paused_for_game:
                w._state = "compact"
                w.hide()
                return
        if return_to_orb and hasattr(w, "enter_orb_mode"):
            w.enter_orb_mode()
            return
        w.collapse()

    def end_toast(self) -> None:
        w = self._win
        if w._state == "toast":
            self._finish_toast_dismiss(run_cb=False)

    def pause_toast_on_enter(self) -> bool:
        if self._win._state == "toast" and self.toast_actions:
            if self.toast_timer.isActive():
                self.toast_paused_remaining_ms = max(1800, self.toast_timer.remainingTime())
                self.toast_timer.stop()
                self.toast_hover_paused = True
            return True
        return False

    def resume_toast_on_leave(self) -> None:
        w = self._win
        if w._state == "toast" and self.toast_hover_paused:
            self.toast_hover_paused = False
            self.toast_hovered_idx = -1
            w.setCursor(Qt.CursorShape.ArrowCursor)
            rem = max(1500, self.toast_paused_remaining_ms)
            self.toast_started_mono = time.monotonic()
            self.toast_duration_ms = rem
            self.toast_timer.start(rem)
            w.update()

    def handle_toast_right_click(self) -> bool:
        if self._win._state == "toast":
            self._finish_toast_dismiss(run_cb=True)
            return True
        return False

    def handle_toast_action_click(self, pos) -> bool:
        w = self._win
        if w._state == "toast" and self.toast_actions:
            rects = compute_toast_action_rects(w._current_rect, self.toast_actions, w._font_scale)
            chosen: Optional[ToastAction] = None
            for act, a_rect in zip(self.toast_actions, rects):
                if a_rect.adjusted(-2.0, -4.0, 2.0, 4.0).contains(pos):
                    chosen = act
                    break
            # Si se hace clic rápido durante el morph de apertura, probar contra el rectángulo final
            if chosen is None and w._target_rect.width() > 0:
                target_rects = compute_toast_action_rects(w._target_rect, self.toast_actions, w._font_scale)
                for act, a_rect in zip(self.toast_actions, target_rects):
                    if a_rect.adjusted(-2.0, -4.0, 2.0, 4.0).contains(pos):
                        chosen = act
                        break
            if chosen is None:
                # Clic fuera de los botones descarta el toast en vez de ejecutar una acción inesperada
                self._finish_toast_dismiss(run_cb=True)
                return True
            if self._discord_hud_active and chosen.id in ("mute", "deaf"):
                if chosen.callback is not None:
                    chosen.callback()
                return True
            cb = chosen.callback
            self.toast_timer.stop()
            self._discord_hud_active = False
            self.toast_actions = []
            self.toast_dismiss_cb = None
            return_to_orb = self._toast_return_to_orb
            self._toast_return_to_orb = False
            self.toast_hovered_idx = -1
            self.toast_hover_paused = False
            w.setCursor(Qt.CursorShape.ArrowCursor)
            if cb is not None:
                cb()
            if w._state == "toast":
                if return_to_orb and hasattr(w, "enter_orb_mode"):
                    w.enter_orb_mode()
                else:
                    w.collapse()
            return True
        return False

    def handle_toast_hover_move(self, pos) -> bool:
        w = self._win
        if w._state == "toast" and self.toast_actions:
            rects = compute_toast_action_rects(w._current_rect, self.toast_actions, w._font_scale)
            hov = -1
            for idx, a_rect in enumerate(rects):
                if a_rect.contains(pos):
                    hov = idx
                    break
            if hov != self.toast_hovered_idx:
                self.toast_hovered_idx = hov
                w.setCursor(Qt.CursorShape.PointingHandCursor if hov >= 0 else Qt.CursorShape.ArrowCursor)
                w.update()
            return True
        return False

    # ── Capturas y editor rápido ──────────────────────────────────────────────
    def maybe_queue_external_screenshot(self, item: dict) -> None:
        w = self._win
        if (
            self.contextual_suggestions
            and item.get("item_type") == "image"
            and item.get("from_os_clipboard", False)
            and not (w._gamer_isolated or w._gaming_mode_active or w._paused_for_game)
            and (time.monotonic() - self.last_own_screenshot_mono) > 2.0
            and int(item.get("width", 0) or 0) >= 120
            and int(item.get("height", 0) or 0) >= 80
        ):
            img_path = str(item.get("image_path") or "")
            if img_path and Path(img_path).exists():
                self.last_screenshot_toast_mono = time.monotonic()
                self.pending_ext_screenshot = dict(item)
                self.ext_screenshot_timer.start(260)

    def show_pending_ext_screenshot_toast(self) -> None:
        w = self._win
        item = self.pending_ext_screenshot
        self.pending_ext_screenshot = None
        if not item or w._shutdown_done:
            return
        if w._gamer_isolated or w._gaming_mode_active or w._paused_for_game:
            return
        img_path = str(item.get("image_path") or "")
        if not img_path or not Path(img_path).exists():
            return
        self.last_screenshot_toast_mono = time.monotonic()
        self.show_toast(
            "Captura detectada",
            f"{item.get('width')}×{item.get('height')} px • Lista para editar",
            duration_ms=6500,
            category="screenshot",
            actions=[
                ToastAction("edit", "Editar", True, lambda p=img_path: self.open_screenshot_editor(p)),
                ToastAction("shelf", "Estante", False, lambda p=img_path: self.add_file_to_shelf_with_toast(p)),
            ],
        )

    def add_file_to_shelf_with_toast(self, path: str) -> None:
        w = self._win
        if w._modules.get("shelf", True) and path and Path(path).exists():
            w.shelf_ocr.add_files([path], temporary=True)
            self.show_toast("Guardado en Estante", Path(path).name, duration_ms=2200, category="shelf")

    def _stamp_own_copy(self) -> None:
        now_m = time.monotonic()
        self.last_own_screenshot_mono = now_m
        self.last_screenshot_toast_mono = now_m

    def _close_image_preview(self) -> None:
        prev = self.image_preview
        self.image_preview = None
        if prev is not None:
            try:
                prev.closed.disconnect()
            except (RuntimeError, TypeError):
                pass
            try:
                prev.close()
            except RuntimeError:
                pass

    def extract_text_from_image(
        self,
        image: Optional[QImage] = None,
        image_path: str = "",
        label: str = "Captura",
    ) -> bool:
        """Envía una imagen o recorte al extractor OCR efímero de Gemini."""
        w = self._win
        if not w._modules.get("gemini", True):
            self.show_toast("Módulo Gemini desactivado", "Actívalo en Configuración → Módulos para extraer texto.", duration_ms=3400)
            return False
        if not w.gemini.get_api_key():
            self.show_toast(
                "Falta API Key de Gemini",
                "Configúrala para extraer texto de capturas",
                duration_ms=5200,
                actions=[ToastAction("cfg_gemini", "Configurar", True, w._open_integrations_in_settings)],
            )
            return False

        if image is not None and not image.isNull():
            buf = QBuffer()
            buf.open(QIODevice.OpenModeFlag.WriteOnly)
            ok_save = image.save(buf, "PNG")
            raw = bytes(buf.data())
            buf.close()
            if not ok_save or not raw:
                self.show_toast("Extracción de texto", "No se pudo codificar la imagen.", duration_ms=2600)
                return False
            started = w.gemini.extract_text_from_image(image_png_bytes=raw, source_label=label)
        elif image_path and Path(image_path).is_file():
            started = w.gemini.extract_text_from_image(
                image_path=image_path,
                source_label=label or Path(image_path).name,
            )
        else:
            self.show_toast("Extracción de texto", "No hay imagen válida para leer.", duration_ms=2600)
            return False

        if started:
            self.show_toast("Extrayendo texto...", label or "Captura", duration_ms=2200, category="info")
        return started

    def on_ocr_region_captured(self, img: QImage) -> None:
        w = self._win
        w._suppress_auto_collapse = False
        w.show()
        self.extract_text_from_image(image=img, label="Región OCR")

    def on_ocr_text_ready(self, text: str, _label: str) -> None:
        w = self._win
        clean = str(text or "").strip()
        if not clean:
            return
        w.clipboard.record_text(clean)
        w.clipboard.copy_text_to_clipboard(clean)
        preview = " ".join(clean.splitlines())[:72]
        acts: list[ToastAction] = []
        if w._modules.get("shelf", True):
            acts.append(
                ToastAction(
                    "ocr_shelf",
                    "+ Estante",
                    True,
                    lambda t=clean: self._save_ocr_text_to_shelf(t),
                )
            )
        if w._modules.get("gemini", True):
            acts.append(
                ToastAction(
                    "ocr_gemini",
                    "Gemini",
                    False,
                    lambda t=clean: w._send_clipboard_item_to_gemini({"item_type": "text", "content_text": t}),
                )
            )
        self.show_toast("Texto extraído y copiado", preview, duration_ms=5200, category="screenshot", actions=acts)

    def _save_ocr_text_to_shelf(self, text: str) -> None:
        w = self._win
        if w.shelf_ocr.add_text_snippet(text) is not None:
            w._trigger_drop_burst()
            self.show_toast("Estante Flotante", "Texto OCR guardado como nota", duration_ms=2400)

    def on_ocr_failed(self, err: str) -> None:
        w = self._win
        if err == "MISSING_API_KEY":
            self.show_toast(
                "Falta API Key de Gemini",
                "Configúrala para extraer texto de capturas",
                duration_ms=5200,
                actions=[ToastAction("cfg_gemini", "Configurar", True, w._open_integrations_in_settings)],
            )
            return
        self.show_toast("Extracción de texto", str(err or "No se pudo extraer texto."), duration_ms=3600)

    def pin_screenshot_image(self, image: QImage):
        """Fija una imagen como Sticky Screenshot flotante encima de otras ventanas."""
        from app.ui.screenshot_editor import PinnedScreenshotWindow

        if image is None or image.isNull():
            return None
        w = self._win
        while len(self.pinned_screenshots) >= 8:
            oldest = self.pinned_screenshots.pop(0)
            try:
                oldest.close()
            except RuntimeError:
                pass
        pin = PinnedScreenshotWindow(image=image, theme=w._effective_theme())
        pin.about_to_copy.connect(self._stamp_own_copy)
        pin.edit_requested.connect(lambda img: QTimer.singleShot(0, lambda i=img: self.open_screenshot_editor("", image=i)))
        pin.extract_text_requested.connect(lambda img: self.extract_text_from_image(image=img, label="Pin"))

        def _on_pin_closed(obj) -> None:
            try:
                self.pinned_screenshots.remove(obj)
            except ValueError:
                pass

        pin.closed.connect(_on_pin_closed)
        self.pinned_screenshots.append(pin)
        pin.show()
        pin.raise_()
        return pin

    def open_image_preview(self, image_path: str) -> None:
        """Abre el visor no modal independiente de imágenes (sin QDialog.exec())."""
        from app.ui.screenshot_editor import ImagePreviewDialog

        if not image_path or not Path(image_path).exists():
            return
        self._close_image_preview()
        dlg = ImagePreviewDialog(image_path=image_path, theme=self._win._effective_theme())
        dlg.about_to_copy.connect(self._stamp_own_copy)
        dlg.edit_requested.connect(lambda p: QTimer.singleShot(0, lambda path=p: self.open_screenshot_editor(path)))
        dlg.pin_requested.connect(self.pin_screenshot_image)
        dlg.extract_text_requested.connect(lambda img: self.extract_text_from_image(image=img, label=Path(image_path).name))
        dlg.closed.connect(lambda d=dlg: setattr(self, "image_preview", None) if self.image_preview is d else None)
        self.image_preview = dlg
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    def open_screenshot_editor(self, image_path: str, image=None) -> None:
        """Abre el editor rápido de capturas (0 MB cuando se cierra)."""
        from app.ui.screenshot_editor import ScreenshotEditorDialog

        w = self._win
        has_img = image is not None and not image.isNull()
        if not has_img and (not image_path or not Path(image_path).exists()):
            return
        self._close_image_preview()
        if self.screenshot_editor is not None:
            old = self.screenshot_editor
            self.screenshot_editor = None
            try:
                old.closed.disconnect()
            except (RuntimeError, TypeError):
                pass
            try:
                old.close()
            except RuntimeError:
                pass
        if w._state in ("expanded", "quick_ask"):
            w.collapse()
        dlg = ScreenshotEditorDialog(image_path=image_path, image=image, theme=w._effective_theme())
        dlg.about_to_copy.connect(self._stamp_own_copy)
        dlg.image_copied.connect(lambda _img: self._stamp_own_copy())
        dlg.image_saved.connect(self.on_editor_image_saved)
        dlg.send_to_shelf.connect(self.add_file_to_shelf_with_toast)
        dlg.pin_requested.connect(self.pin_screenshot_image)
        dlg.extract_text_requested.connect(lambda img: self.extract_text_from_image(image=img, label="Captura"))
        dlg.closed.connect(lambda d=dlg: setattr(self, "screenshot_editor", None) if self.screenshot_editor is d else None)
        self.screenshot_editor = dlg
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    def on_editor_image_saved(self, path: str, _img) -> None:
        self._stamp_own_copy()
        self._win._on_clipboard_changed()
        self.show_toast("Captura guardada", Path(path).name, duration_ms=2200, category="screenshot")

    def on_prepare_screenshot(self) -> None:
        w = self._win
        w._suppress_auto_collapse = True
        if w._state in ("expanded", "quick_ask"):
            w._hide_all_child_widgets()
            w._state = "compact"
        w.hide()

    def on_screenshot_done(self, path: str, img) -> None:
        w = self._win
        self._stamp_own_copy()
        w._suppress_auto_collapse = False
        w.show()
        w._on_clipboard_changed()
        has_img = img is not None and not img.isNull()
        if has_img or (path and Path(path).exists()):
            self.open_screenshot_editor(path, image=img if has_img else None)
        else:
            fname = path.replace("\\", "/").split("/")[-1]
            self.show_toast("Captura guardada y copiada", fname, category="screenshot")

    def on_screenshot_cancelled(self) -> None:
        w = self._win
        w._suppress_auto_collapse = False
        w.show()

    # ── Descargas, ZIP asíncrono y Steam «Listo para jugar» ───────────────────
    def on_download_updated(self, dl: object) -> None:
        w = self._win
        if w._gamer_isolated or w._gaming_mode_active or w._paused_for_game:
            self.active_download = None
            return
        self.active_download = dl if isinstance(dl, DownloadProgress) and dl.active else None
        if w._state == "compact":
            w._refresh_compact_geometry()
            w._update_pulse_rate()
            w.update()

    def on_file_downloaded(self, file_path: str) -> None:
        w = self._win
        if w._gamer_isolated or w._gaming_mode_active or w._paused_for_game:
            return
        name = os.path.basename(file_path)
        ext = Path(file_path).suffix.lower()
        if w._modules.get("shelf", True):
            added = w.shelf_ocr.add_files([file_path], temporary=True)
            if added > 0:
                w._clip_pulse = 1.0
                w._clip_pulse_anim.stop()
                w._clip_pulse_anim.start()
                w.notifications.push_notification(
                    "Estante",
                    "Descarga guardada en Estante",
                    name,
                    category="shelf",
                    trigger_toast=False,
                )

        if not self.contextual_suggestions:
            self.show_toast(
                "Guardado en Estante",
                name,
                duration_ms=2600,
                category="shelf",
                badge_text="SHELF",
            )
            return

        if ext in _IMAGE_EXTS:
            self.show_toast(
                "Imagen descargada",
                name,
                duration_ms=6500,
                category="download",
                actions=[
                    ToastAction("edit", "Editar", True, lambda p=file_path: self.open_screenshot_editor(p)),
                    ToastAction("reveal", "Carpeta", False, lambda p=file_path: w._reveal_path(p)),
                ],
            )
        elif ext == ".zip":
            def _do_extract(p: str = file_path) -> None:
                zp = Path(p)
                self.show_toast("Extrayendo ZIP...", zp.name, duration_ms=2200, category="download")

                def _worker() -> None:
                    out_dir = w._extract_zip(zp, cancel_event=self.bg_cancel_event)
                    if not self.bg_cancel_event.is_set():
                        try:
                            w._zip_extract_done.emit(zp.name, str(out_dir) if out_dir is not None else "")
                        except RuntimeError:
                            pass

                t = threading.Thread(target=_worker, name="ailand-zip-extract", daemon=True)
                self.bg_threads = [th for th in self.bg_threads if th.is_alive()]
                self.bg_threads.append(t)
                t.start()

            self.show_toast(
                "Archivo ZIP listo",
                name,
                duration_ms=6500,
                category="download",
                actions=[
                    ToastAction("extract", "Extraer", True, _do_extract),
                    ToastAction("reveal", "Carpeta", False, lambda p=file_path: w._reveal_path(p)),
                ],
            )
        elif ext in _ARCHIVE_EXTS:
            self.show_toast(
                "Archivo comprimido listo",
                name,
                duration_ms=6500,
                category="download",
                actions=[
                    ToastAction("reveal", "Carpeta", True, lambda p=file_path: w._reveal_path(p)),
                    ToastAction("shelf", "Estante", False, lambda: w.expand("shelf")),
                ],
            )
        elif ext in _INSTALLER_EXTS:
            self.show_toast(
                "Instalador descargado",
                name,
                duration_ms=6500,
                category="download",
                actions=[
                    ToastAction("reveal", "Carpeta", True, lambda p=file_path: w._reveal_path(p)),
                    ToastAction("shelf", "Estante", False, lambda: w.expand("shelf")),
                ],
            )
        else:
            def _open_file(p: str = file_path) -> None:
                try:
                    os.startfile(p)
                except OSError:
                    w._reveal_path(p)

            self.show_toast(
                "Descarga completada",
                name,
                duration_ms=6500,
                category="download",
                actions=[
                    ToastAction("open", "Abrir", True, _open_file),
                    ToastAction("reveal", "Carpeta", False, lambda p=file_path: w._reveal_path(p)),
                ],
            )

    def on_zip_extract_done(self, zip_name: str, out_dir_str: str) -> None:
        w = self._win
        if w._shutdown_done:
            return
        if out_dir_str:
            self.show_toast(
                "ZIP extraído",
                Path(out_dir_str).name,
                duration_ms=5200,
                category="download",
                actions=[
                    ToastAction("reveal", "Abrir carpeta", True, lambda d=out_dir_str: w._reveal_path(d)),
                ],
            )
            w._reveal_path(out_dir_str)
        else:
            self.show_toast("No se pudo extraer", zip_name, duration_ms=2800, category="alert")

    def on_steam_download_completed(self, appid: str, game_name: str) -> None:
        w = self._win
        if w._gamer_isolated or w._gaming_mode_active or w._paused_for_game:
            return
        if not self.contextual_suggestions:
            return
        self.show_toast(
            "Listo para jugar",
            f"{game_name} • Actualización completada",
            duration_ms=7500,
            category="gamer",
            actions=[
                ToastAction("play_steam", "Jugar", True, lambda aid=appid: self.launch_steam_appid(aid)),
                ToastAction("dismiss", "Cerrar", False, None),
            ],
        )

    @staticmethod
    def launch_steam_appid(appid: str) -> None:
        clean = (appid or "").strip()
        if not clean:
            return
        try:
            os.startfile(f"steam://rungameid/{clean}")
        except OSError as exc:
            log.warning("No se pudo iniciar Steam app %s: %s", clean, exc)

    # ── ContextService ────────────────────────────────────────────────────────
    def set_contextual_mode(self, enabled: bool) -> None:
        w = self._win
        self.contextual_mode = bool(enabled)
        w.storage.set_setting("contextual_mode", self.contextual_mode)
        w.context_service.set_enabled(self.contextual_mode)
        if not self.contextual_mode:
            self.current_context = IDLE_CONTEXT
        if w._state == "compact":
            w._refresh_compact_geometry()
            w.update()

    def set_contextual_suggestions(self, enabled: bool) -> None:
        w = self._win
        self.contextual_suggestions = bool(enabled)
        w.storage.set_setting("contextual_suggestions", self.contextual_suggestions)
        w.context_service.set_suggestions_enabled(self.contextual_suggestions)

    def on_context_changed(self, ctx: object) -> None:
        w = self._win
        if not isinstance(ctx, ActivityContext):
            return
        self.current_context = ctx if self.contextual_mode else IDLE_CONTEXT
        if w._state == "compact" and w.media.snapshot.source == "none" and not w.pomodoro.is_running:
            w._refresh_compact_geometry()
            w.update()

    def on_contextual_suggestion(self, sugg: object) -> None:
        w = self._win
        if not isinstance(sugg, ContextualSuggestion):
            return
        if not self.contextual_suggestions:
            return
        if w._gamer_isolated or w._gaming_mode_active or w._paused_for_game:
            return

        def _accept() -> None:
            if sugg.action_id == "start_pomodoro":
                if w._modules.get("pomodoro", True):
                    w.pomodoro.set_mode("focus")
                    w.pomodoro.start()
                    self.show_toast("Enfoque iniciado", "25:00 • ¡Tú puedes!", duration_ms=2200, category="context_focus")
            elif sugg.action_id == "start_break":
                if w._modules.get("pomodoro", True):
                    w.pomodoro.set_mode("short_break")
                    w.pomodoro.start()
                    self.show_toast("Descanso iniciado", "5:00 • Estira y hidrátate", duration_ms=2200, category="context_break")
            elif sugg.action_id == "pause_music":
                if w.media.snapshot.is_playing:
                    w.media.toggle_play_pause()
                    self.show_toast("Música pausada", "Buena llamada", duration_ms=2000, category="music")

        def _dismiss() -> None:
            w.context_service.dismiss_suggestion(sugg.kind)

        self.show_toast(
            sugg.title,
            sugg.subtitle,
            duration_ms=7500,
            category=sugg.category,
            actions=[
                ToastAction(sugg.action_id, sugg.primary_label, True, _accept),
                ToastAction("dismiss", sugg.secondary_label, False, _dismiss),
            ],
            on_dismiss=_dismiss,
        )

    def _sync_discord_hud_geometry(self, old_len: int, new_len: int) -> None:
        w = self._win
        if self.toast_hovered_idx >= new_len:
            self.toast_hovered_idx = -1
        if new_len != old_len and w._state == "toast":
            from PySide6.QtCore import QPropertyAnimation

            hwnd_rect, new_pill = w._window_geometry_for_state("toast")
            w._target_rect = QRectF(new_pill)
            if w._morph_anim.state() != QPropertyAnimation.State.Running:
                w._atomic_set_geometry(hwnd_rect, new_pill, new_pill, new_pill)

    # ── Discord Local RPC / Voice HUD (Ctrl+Alt+D) ────────────────────────────
    def on_discord_action_finished(self, ok: bool, message: str, state: object) -> None:
        w = self._win
        if w._shutdown_done or not message:
            return
        if w.app_launch.is_discord_connecting:
            if ok and "abriendo discord para unirte" in message.lower():
                w.app_launch.update_discord_connecting_subtitle(message)
                return
            if w.app_launch.finish_discord_connecting(ok, message):
                return
            if w._paused_for_game and not w.isVisible():
                return
        if w._state == "toast" and self._discord_hud_active and self.toast_category == "discord":
            old_len = len(self.toast_actions)
            if isinstance(state, DiscordVoiceState):
                title, _sub, acts = self._build_discord_hud_payload(state)
                self.toast_title = title
                self.toast_actions = acts
                self._sync_discord_hud_geometry(old_len, len(acts))
            self.toast_subtitle = message
            self.toast_started_mono = time.monotonic()
            self.toast_duration_ms = 8500
            if not self.toast_hover_paused:
                self.toast_timer.start(8500)
            w.update()
            return
        if w._paused_for_game and not w.isVisible():
            return
        if w._state == "toast" and self.toast_category == "discord" and bool(self.toast_actions):
            return
        self.show_toast(
            "Discord" if ok else "Discord — Aviso",
            message,
            duration_ms=2400,
            category="discord" if ok else "alert",
        )

    def _build_discord_hud_payload(self, st: DiscordVoiceState) -> tuple[str, str, list[ToastAction]]:
        w = self._win
        target = w.discord.target_display_name()

        def _mute() -> None:
            # Actualización optimista inmediata para que el HUD no se cierre ni se sienta lento
            if self._discord_hud_active and self.toast_actions:
                new_lbl = "Desmutear" if any(a.id == "mute" and a.label == "Mute" for a in self.toast_actions) else "Mute"
                self.toast_actions = [
                    ToastAction(a.id, new_lbl if a.id == "mute" else a.label, a.primary, a.callback)
                    for a in self.toast_actions
                ]
                self.toast_started_mono = time.monotonic()
                self.toast_duration_ms = 8500
                if not self.toast_hover_paused:
                    self.toast_timer.start(8500)
                w.update()
            w.discord.toggle_mute_async()

        def _deaf() -> None:
            if self._discord_hud_active and self.toast_actions:
                new_lbl = "Activar" if any(a.id == "deaf" and a.label == "Sordo" for a in self.toast_actions) else "Sordo"
                self.toast_actions = [
                    ToastAction(a.id, new_lbl if a.id == "deaf" else a.label, a.primary, a.callback)
                    for a in self.toast_actions
                ]
                self.toast_started_mono = time.monotonic()
                self.toast_duration_ms = 8500
                if not self.toast_hover_paused:
                    self.toast_timer.start(8500)
                w.update()
            w.discord.toggle_deafen_async()

        def _hangup() -> None:
            self.discord_joined_for_game = False
            self._discord_hud_active = False
            w.discord.leave_voice_async()
            self.maybe_rehide_after_discord_hud()

        def _join() -> None:
            self.discord_joined_for_game = True
            self._discord_hud_active = False
            over_paused = self.discord_hud_over_paused_game or bool(w._paused_for_game)
            self.discord_hud_over_paused_game = False
            discord_open = w.discord.is_discord_running()
            if not discord_open:
                w.app_launch.service.suppress_app("discord", 30.0)
            w.app_launch.start_discord_connecting(
                target,
                launching_discord=not discord_open,
                over_paused_game=over_paused,
            )
            w.discord.join_target_channel_async(
                auto_launch=True,
                keep_minimized_over_game=bool(w._paused_for_game or w._gaming_mode_active),
            )

        def _launch_only() -> None:
            self._discord_hud_active = False
            over_paused = self.discord_hud_over_paused_game or bool(w._paused_for_game)
            self.discord_hud_over_paused_game = False
            w.app_launch.service.suppress_app("discord", 30.0)
            w.app_launch.start_discord_connecting(
                target,
                launching_discord=True,
                over_paused_game=over_paused,
                subtitle_override="Abriendo Discord minimizado...",
            )
            w.discord.launch_discord_only_async()

        if st.in_call or st.connected:
            mute_lbl = "Desmutear" if st.muted else "Mute"
            deaf_lbl = "Activar" if st.deafened else "Sordo"
            title = f"Discord · {st.channel_name or target}" if st.in_call else "Discord conectado"
            sub = "En llamada • Ctrl+Alt+D para cerrar" if st.in_call else f"Listo • Canal: {target}"
            acts = (
                [
                    ToastAction("mute", mute_lbl, True, _mute),
                    ToastAction("deaf", deaf_lbl, False, _deaf),
                    ToastAction("leave", "Colgar", False, _hangup),
                ]
                if st.in_call
                else [
                    ToastAction("join", "Unirme", True, _join),
                    ToastAction("mute", mute_lbl, False, _mute),
                ]
            )
        else:
            title = f"Discord · {target}"
            sub = "Discord cerrado • Ábrelo aquí o con Ctrl+Alt+D"
            acts = [
                ToastAction("join", "Abrir y unir", True, _join),
                ToastAction("launch", "Abrir Discord", False, _launch_only),
                ToastAction("leave", "Colgar", False, _hangup),
            ]
        return title, sub, acts

    def on_discord_voice_state_updated(self, state: object) -> None:
        w = self._win
        if w._shutdown_done or not isinstance(state, DiscordVoiceState):
            return
        if w._state == "toast" and self._discord_hud_active and self.toast_category == "discord":
            old_len = len(self.toast_actions)
            title, sub, acts = self._build_discord_hud_payload(state)
            self.toast_title = title
            self.toast_subtitle = sub
            self.toast_actions = acts
            self._sync_discord_hud_geometry(old_len, len(acts))
            w.update()

    def open_discord_voice_hud(self) -> None:
        """Menú bajo demanda de voz en Discord (Ctrl+Alt+D). 0% CPU cuando no se usa."""
        w = self._win
        if w._state == "toast" and self.toast_category == "discord" and self._discord_hud_active:
            self.toast_timer.stop()
            self.end_toast()
            return
        was_paused = w._paused_for_game
        if was_paused:
            self.discord_hud_over_paused_game = True
            w._paused_for_game = False
            w.show()
        discord_open = w.discord.is_discord_running()
        w.discord.refresh_voice_state_async()
        st: DiscordVoiceState = w.discord.last_voice_state
        syncing = False
        if discord_open and not st.connected:
            st = DiscordVoiceState(
                connected=True,
                in_call=st.in_call,
                channel_id=st.channel_id,
                channel_name=st.channel_name,
                guild_name=st.guild_name,
                muted=st.muted,
                deafened=st.deafened,
            )
            syncing = True
        title, sub, acts = self._build_discord_hud_payload(st)
        if syncing:
            sub = "Sincronizando con Discord..."
        self._discord_hud_active = True
        self.show_toast(title, sub, duration_ms=10_000, category="discord", actions=acts)
        if was_paused:
            w._paused_for_game = True

    def maybe_rehide_after_discord_hud(self) -> None:
        w = self._win
        if self.discord_hud_over_paused_game:
            self.discord_hud_over_paused_game = False
            if w._paused_for_game:
                w._morph_anim.stop()
                self.toast_timer.stop()
                self._discord_hud_active = False
                self.toast_actions = []
                self.toast_title = ""
                self.toast_subtitle = ""
                self.toast_hovered_idx = -1
                self.toast_hover_paused = False
                w._state = "compact"
                w.hide()

    def should_prompt_discord_for_game(self, exe_name: str, pretty_name: str, pid: int = 0) -> bool:
        """Comprobación pura (sin mutar estado) de si procede mostrar el aviso de voz de Discord."""
        w = self._win
        if not w.discord.should_prompt_for_game(exe_name, pretty_name):
            return False
        if self.discord_joined_for_game or w.discord.last_voice_state.in_call:
            return False
        exe_low = (exe_name or "").strip().lower()
        pid_int = int(pid or 0)
        if pid_int > 0:
            if (exe_low, pid_int) in self._discord_prompted_sessions:
                return False
        else:
            if time.monotonic() < self._discord_prompted_exe_until.get(exe_low, -1e9):
                return False
        return True

    def prompt_discord_on_game_start(
        self,
        exe_name: str,
        pretty_name: str,
        pid: int = 0,
        force_over_launch: bool = False,
    ) -> bool:
        w = self._win
        if not self.should_prompt_discord_for_game(exe_name, pretty_name, pid=pid):
            return False

        exe_low = (exe_name or "").strip().lower()
        pid_int = int(pid or 0)
        now_m = time.monotonic()
        if pid_int > 0:
            self._discord_prompted_sessions.add((exe_low, pid_int))
        else:
            self._discord_prompted_exe_until[exe_low] = now_m + 1800.0
        self._discord_active_game_session = (exe_low, pid_int)

        target = w.discord.target_display_name()
        self.discord_game_pending_name = pretty_name
        self.discord_game_hide_timer.start(10_000)
        self.discord_topmost_timer.start(350)
        w._sync_gamer_isolation(force_trim=True)
        w._apply_theme_everywhere()
        w.show()

        def _join_now() -> None:
            self.discord_joined_for_game = True
            self.discord_game_pending_name = ""
            self.discord_game_hide_timer.stop()
            self.discord_topmost_timer.stop()
            if not w.discord.is_discord_running():
                w.app_launch.service.suppress_app("discord", 25.0)
            w.discord.join_target_channel_async(auto_launch=True, keep_minimized_over_game=True)
            w.gaming.finish_game_hide_with_crt()

        def _skip_now() -> None:
            self.discord_game_pending_name = ""
            self.discord_game_hide_timer.stop()
            self.discord_topmost_timer.stop()
            w.gaming.finish_game_hide_with_crt()

        discord_open = w.discord.is_discord_running()
        prompt_title = (
            f"¿Entrar a voz en {target}?"
            if discord_open
            else f"¿Abrir Discord y unirte a {target}?"
        )
        join_label = "Unirme" if discord_open else "Abrir y unir"

        self.show_toast(
            prompt_title,
            f"{pretty_name} • Se oculta en 10 s • Ctrl+Alt+D",
            duration_ms=10_000,
            category="discord",
            actions=[
                ToastAction("join_discord", join_label, True, _join_now),
                ToastAction("skip_discord", "Ahora no", False, _skip_now),
            ],
            on_dismiss=_skip_now,
            force_over_launch=force_over_launch,
        )
        w._sync_gaming_opacity()
        w._raise_topmost()
        w.raise_()
        return True

    def on_game_process_exited(self, exe_name: str, pid: int) -> None:
        exe_low = (exe_name or "").strip().lower()
        pid_int = int(pid or 0)
        self._discord_prompted_sessions.discard((exe_low, pid_int))
        self._discord_prompted_exe_until.pop(exe_low, None)
        if self._discord_active_game_session == (exe_low, pid_int):
            self._discord_active_game_session = ("", 0)
        if self.discord_joined_for_game or self._win.discord.last_voice_state.in_call:
            from app.services.system_monitor import prettify_game_name

            self.maybe_prompt_discord_hangup(prettify_game_name(exe_name))

    def maybe_prompt_discord_hangup(self, prev_game: str) -> bool:
        w = self._win
        if not w.discord.is_enabled or not w.discord.ask_on_game_exit:
            return False
        if not (self.discord_joined_for_game or w.discord.last_voice_state.in_call):
            return False
        self.discord_joined_for_game = False
        target = w.discord.target_display_name()
        if w.discord.launched_by_ailand:
            acts = [
                ToastAction(
                    "hangup_close",
                    "Colgar y cerrar",
                    True,
                    lambda: w.discord.leave_voice_async(close_discord=True),
                ),
                ToastAction(
                    "hangup_discord",
                    "Solo colgar",
                    False,
                    lambda: w.discord.leave_voice_async(close_discord=False),
                ),
                ToastAction("stay_discord", "Quedarme", False, None),
            ]
        else:
            acts = [
                ToastAction("hangup_discord", "Colgar", True, w.discord.leave_voice_async),
                ToastAction("stay_discord", "Quedarme", False, None),
            ]
        self.show_toast(
            f"{prev_game or 'Juego'} cerrado",
            f"¿Salir de llamada en {target}?",
            duration_ms=9000,
            category="discord",
            actions=acts,
        )
        return True

    # ── Ciclo de vida ─────────────────────────────────────────────────────────
    def shutdown(self) -> None:
        self._deferred_toast = None
        for timer in (
            self.toast_timer,
            self.toast_banner_timer,
            self.ext_screenshot_timer,
            self.discord_game_hide_timer,
            self.discord_topmost_timer,
        ):
            try:
                timer.stop()
            except Exception as exc:
                log.warning("Error deteniendo timer contextual: %s", exc)
        self._close_image_preview()
        for pin in list(self.pinned_screenshots):
            try:
                pin.closed.disconnect()
            except (RuntimeError, TypeError):
                pass
            try:
                pin.close()
            except RuntimeError:
                pass
        self.pinned_screenshots.clear()
        if self.screenshot_editor is not None:
            ed = self.screenshot_editor
            self.screenshot_editor = None
            try:
                ed.closed.disconnect()
            except (RuntimeError, TypeError):
                pass
            try:
                ed.close()
            except Exception as exc:
                log.warning("Error cerrando screenshot_editor: %s", exc)
        self.bg_cancel_event.set()
        for bg_t in list(self.bg_threads):
            if bg_t.is_alive():
                bg_t.join(timeout=1.5)
        self.bg_threads.clear()
