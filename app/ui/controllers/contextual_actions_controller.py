"""Controlador de toasts accionables, capturas/editor, descargas/ZIP, Steam, contexto y Discord Voice HUD."""

from __future__ import annotations

import logging
import os
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Optional

from PySide6.QtCore import QEasingCurve, QObject, QRectF, QTimer, Qt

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
        self.active_download: Optional[DownloadProgress] = None

        self.discord_joined_for_game = False
        self.discord_hud_over_paused_game = False
        self.discord_game_pending_name = ""

        self.toast_title: str = ""
        self.toast_subtitle: str = ""
        self.toast_category: str = "info"
        self.toast_badge: str = ""
        self.toast_actions: list[ToastAction] = []
        self.toast_hovered_idx: int = -1
        self.toast_paused_remaining_ms: int = 0
        self.toast_hover_paused: bool = False
        self.toast_started_mono: float = 0.0
        self.toast_duration_ms: int = 2800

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
        self.discord_game_hide_timer.timeout.connect(window._finalize_delayed_game_hide)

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
    ) -> None:
        w = self._win
        cat = category or "info"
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
        if w._state == "toast" and self.toast_category == "otp" and cat != "otp":
            return
        if (
            w._state == "toast"
            and bool(self.toast_actions)
            and not actions
            and cat not in ("otp", "discord", "gamer")
        ):
            return
        if w._state in ("orb", "fullscreen_micro", "expanded", "quick_ask") and cat != "otp":
            if w._state == "expanded" and w._hub_container is not None:
                msg = f"{title} — {subtitle}" if subtitle else title
                w._toast_banner.setText(msg)
                w._toast_banner.setVisible(True)
                self.toast_banner_timer.start(max(1, int(duration_ms)))
            return
        if cat == "otp" and w._state in ("expanded", "quick_ask", "orb", "fullscreen_micro"):
            w._hide_all_child_widgets()

        self.toast_title = title
        self.toast_subtitle = subtitle
        self.toast_category = cat
        self.toast_badge = badge_text or ""
        self.toast_actions = list(actions) if actions else []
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
        w._animate_oled_mix()
        w._update_pulse_rate()
        w._atomic_set_geometry(hwnd_rect, start_rect, start_rect, target_pill)
        w._start_morph(200, QEasingCurve.Type.OutCubic)
        self.toast_timer.start(duration_ms)
        if self.toast_actions and w.isVisible():
            w._raise_topmost()
            w.raise_()

    def end_toast(self) -> None:
        w = self._win
        if w._state == "toast":
            self.toast_actions = []
            self.toast_hovered_idx = -1
            self.toast_hover_paused = False
            w.setCursor(Qt.CursorShape.ArrowCursor)
            if self.discord_hud_over_paused_game:
                self.discord_hud_over_paused_game = False
                if w._paused_for_game:
                    w._state = "compact"
                    w.hide()
                    return
            w.collapse()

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
        w = self._win
        if w._state == "toast":
            self.toast_timer.stop()
            self.toast_actions = []
            self.toast_hovered_idx = -1
            self.toast_hover_paused = False
            w.setCursor(Qt.CursorShape.ArrowCursor)
            w.collapse()
            return True
        return False

    def handle_toast_action_click(self, pos) -> bool:
        w = self._win
        if w._state == "toast" and self.toast_actions:
            rects = compute_toast_action_rects(w._current_rect, self.toast_actions, w._font_scale)
            chosen: Optional[ToastAction] = None
            for act, a_rect in zip(self.toast_actions, rects):
                if a_rect.contains(pos):
                    chosen = act
                    break
            if chosen is None and self.toast_actions[0].primary:
                chosen = self.toast_actions[0]
            if chosen is not None:
                cb = chosen.callback
                self.toast_timer.stop()
                self.toast_actions = []
                self.toast_hovered_idx = -1
                self.toast_hover_paused = False
                w.setCursor(Qt.CursorShape.ArrowCursor)
                if cb is not None:
                    cb()
                if w._state == "toast":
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

    def open_screenshot_editor(self, image_path: str) -> None:
        """Abre el editor rápido de capturas (0 MB cuando se cierra)."""
        from app.ui.screenshot_editor import ScreenshotEditorDialog

        w = self._win
        if not image_path or not Path(image_path).exists():
            return
        if self.screenshot_editor is not None:
            try:
                self.screenshot_editor.close()
            except RuntimeError:
                pass
            self.screenshot_editor = None
        if w._state in ("expanded", "quick_ask"):
            w.collapse()
        dlg = ScreenshotEditorDialog(image_path=image_path)
        dlg.image_copied.connect(lambda _img: setattr(self, "last_own_screenshot_mono", time.monotonic()))
        dlg.image_saved.connect(self.on_editor_image_saved)
        dlg.send_to_shelf.connect(self.add_file_to_shelf_with_toast)
        dlg.closed.connect(lambda: setattr(self, "screenshot_editor", None))
        self.screenshot_editor = dlg
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    def on_editor_image_saved(self, path: str, _img) -> None:
        self.last_own_screenshot_mono = time.monotonic()
        self._win._on_clipboard_changed()
        self.show_toast("Captura editada", Path(path).name, duration_ms=2400, category="screenshot")

    def on_prepare_screenshot(self) -> None:
        w = self._win
        w._suppress_auto_collapse = True
        w.hide()

    def on_screenshot_done(self, path: str, _img) -> None:
        w = self._win
        now_m = time.monotonic()
        self.last_own_screenshot_mono = now_m
        self.last_screenshot_toast_mono = now_m
        w._suppress_auto_collapse = False
        w.show()
        w._on_clipboard_changed()
        fname = path.replace("\\", "/").split("/")[-1]
        if self.contextual_suggestions:
            self.show_toast(
                "Captura lista",
                fname,
                duration_ms=6500,
                category="screenshot",
                actions=[
                    ToastAction("edit", "Editar", True, lambda p=path: self.open_screenshot_editor(p)),
                    ToastAction("shelf", "Estante", False, lambda p=path: self.add_file_to_shelf_with_toast(p)),
                ],
            )
        else:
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
        )

    # ── Discord Local RPC / Voice HUD (Ctrl+Alt+D) ────────────────────────────
    def on_discord_action_finished(self, ok: bool, message: str, _state: object) -> None:
        w = self._win
        if w._shutdown_done or not message:
            return
        if w._state == "toast" and self.toast_category == "discord" and bool(self.toast_actions):
            return
        self.show_toast(
            "Discord" if ok else "Discord — Aviso",
            message,
            duration_ms=2400,
            category="discord" if ok else "alert",
        )

    def open_discord_voice_hud(self) -> None:
        """Menú bajo demanda de voz en Discord (Ctrl+Alt+D). 0% CPU cuando no se usa."""
        w = self._win
        if w._state == "toast" and self.toast_category == "discord" and self.discord_hud_over_paused_game:
            self.toast_timer.stop()
            self.end_toast()
            return
        was_paused = w._paused_for_game
        if was_paused:
            self.discord_hud_over_paused_game = True
            w._paused_for_game = False
            w.show()
        w.discord.refresh_voice_state_async()
        st: DiscordVoiceState = w.discord.last_voice_state
        target = w.discord.target_display_name()

        def _mute() -> None:
            w.discord.toggle_mute_async()
            self.maybe_rehide_after_discord_hud()

        def _deaf() -> None:
            w.discord.toggle_deafen_async()
            self.maybe_rehide_after_discord_hud()

        def _hangup() -> None:
            self.discord_joined_for_game = False
            w.discord.leave_voice_async()
            self.maybe_rehide_after_discord_hud()

        def _join() -> None:
            self.discord_joined_for_game = True
            w.discord.join_target_channel_async()
            self.maybe_rehide_after_discord_hud()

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
            sub = "Controles rápidos • Ctrl+Alt+D"
            acts = [
                ToastAction("join", "Unirme", True, _join),
                ToastAction("mute", "Mute", False, _mute),
                ToastAction("leave", "Colgar", False, _hangup),
            ]
        self.show_toast(title, sub, duration_ms=6500, category="discord", actions=acts)
        if was_paused:
            w._paused_for_game = True

    def maybe_rehide_after_discord_hud(self) -> None:
        w = self._win
        if self.discord_hud_over_paused_game:
            self.discord_hud_over_paused_game = False
            if w._paused_for_game:
                w.hide()

    def prompt_discord_on_game_start(self, exe_name: str, pretty_name: str) -> bool:
        w = self._win
        if not w.discord.should_prompt_for_game(exe_name, pretty_name):
            return False
        target = w.discord.target_display_name()
        self.discord_game_pending_name = pretty_name
        self.discord_game_hide_timer.start(10_000)
        w._sync_gamer_isolation(force_trim=True)
        w._apply_theme_everywhere()
        w.show()

        def _join_now() -> None:
            self.discord_joined_for_game = True
            self.discord_game_hide_timer.stop()
            w.discord.join_target_channel_async()
            w._finalize_delayed_game_hide()

        def _skip_now() -> None:
            self.discord_game_hide_timer.stop()
            w._finalize_delayed_game_hide()

        self.show_toast(
            f"¿Entrar a voz en {target}?",
            f"{pretty_name} • Se oculta en 10 s • Ctrl+Alt+D",
            duration_ms=10_000,
            category="discord",
            actions=[
                ToastAction("join_discord", "Unirme", True, _join_now),
                ToastAction("skip_discord", "Ahora no", False, _skip_now),
            ],
        )
        return True

    def maybe_prompt_discord_hangup(self, prev_game: str) -> bool:
        w = self._win
        if not w.discord.is_enabled or not w.discord.ask_on_game_exit:
            return False
        if not (self.discord_joined_for_game or w.discord.last_voice_state.in_call):
            return False
        self.discord_joined_for_game = False
        target = w.discord.target_display_name()
        self.show_toast(
            f"{prev_game or 'Juego'} cerrado",
            f"¿Salir de llamada en {target}?",
            duration_ms=9000,
            category="discord",
            actions=[
                ToastAction("hangup_discord", "Colgar", True, w.discord.leave_voice_async),
                ToastAction("stay_discord", "Quedarme", False, None),
            ],
        )
        return True

    # ── Ciclo de vida ─────────────────────────────────────────────────────────
    def shutdown(self) -> None:
        for timer in (
            self.toast_timer,
            self.toast_banner_timer,
            self.ext_screenshot_timer,
            self.discord_game_hide_timer,
        ):
            try:
                timer.stop()
            except Exception as exc:
                log.warning("Error deteniendo timer contextual: %s", exc)
        if self.screenshot_editor is not None:
            ed = self.screenshot_editor
            self.screenshot_editor = None
            try:
                ed.close()
            except Exception as exc:
                log.warning("Error cerrando screenshot_editor: %s", exc)
        self.bg_cancel_event.set()
        for bg_t in list(self.bg_threads):
            if bg_t.is_alive():
                bg_t.join(timeout=1.5)
        self.bg_threads.clear()
