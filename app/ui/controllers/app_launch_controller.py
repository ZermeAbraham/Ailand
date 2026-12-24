"""Controlador de animaciones de apertura de aplicaciones y juegos (Facade hijo de IslandWindow)."""

from __future__ import annotations

import logging
import math
from typing import TYPE_CHECKING, Callable, Optional

from PySide6.QtCore import QEasingCurve, QObject, QRectF, QTimer, QVariantAnimation
from PySide6.QtGui import QFont, QFontMetricsF, QPixmap

from app.config import (
    ANIM_APP_LAUNCH_FULL_MS,
    ANIM_APP_LAUNCH_PULSE_MS,
    ANIM_CRT_HIDE_MS,
    APP_LAUNCH_BADGE_SIZE,
    APP_LAUNCH_PILL_H,
    APP_LAUNCH_PILL_MAX_W,
    APP_LAUNCH_PILL_MIN_W,
    APP_LAUNCH_PULSE_H,
    APP_LAUNCH_PULSE_MAX_W,
    APP_LAUNCH_PULSE_MIN_W,
)
from app.icons import draw_icon_pixmap, extract_exe_icon_pixmap
from app.services.app_launch_service import (
    AppLaunchEvent,
    AppLaunchService,
    build_fullscreen_launch_event,
    build_game_launch_event,
)
from app.ui.app_launch_renderer import compute_app_launch_frame

if TYPE_CHECKING:
    from app.ui.island_window import IslandWindow

log = logging.getLogger("ailand.app_launch")


class AppLaunchController(QObject):
    """Gestiona detección, arbitraje de prioridades, pre-caché de iconos y ciclo 60fps de App Launch."""

    def __init__(self, window: IslandWindow) -> None:
        super().__init__(window)
        self._win = window
        storage = window.storage

        self.animations_enabled = bool(storage.get_setting("app_launch_animations", True))
        raw_ret = str(storage.get_setting("app_launch_return_style", "crt") or "crt").strip().lower()
        self.return_style = "smooth" if raw_ret == "smooth" else "crt"

        self.active_event: Optional[AppLaunchEvent] = None
        self.progress: float = 0.0
        self.exit_mode: str = "normal"
        self.start_rect = QRectF()
        self.badge_rect = QRectF()
        self.expanded_rect = QRectF()
        self.end_rect = QRectF()
        self.preloaded_icon: QPixmap = QPixmap()
        self._on_complete: Optional[Callable[[], None]] = None
        self._active_game_exe: str = ""
        self._hold_loop_active: bool = False
        self._hold_over_paused_game: bool = False

        self.service = AppLaunchService(
            own_hwnd_provider=lambda: int(window.winId()),
            parent=self,
        )
        self.service.app_launched.connect(self._on_service_launched)
        self.service.set_enabled(self.animations_enabled)

        self.anim = QVariantAnimation(self)
        self.anim.setEasingCurve(QEasingCurve.Type.Linear)
        self.anim.setStartValue(0.0)
        self.anim.setEndValue(1.0)
        self.anim.valueChanged.connect(self._on_tick)
        self.anim.finished.connect(self._on_finished)

        self._topmost_timer = QTimer(self)
        self._topmost_timer.setInterval(350)
        self._topmost_timer.timeout.connect(self._reassert_topmost)

        self._hold_safety_timer = QTimer(self)
        self._hold_safety_timer.setSingleShot(True)
        self._hold_safety_timer.timeout.connect(self._on_hold_safety_timeout)

        self._hold_finish_timer = QTimer(self)
        self._hold_finish_timer.setSingleShot(True)
        self._hold_finish_timer.timeout.connect(self._on_hold_finish_exit)

    # ── Estado y propiedades ──────────────────────────────────────────────────
    @property
    def is_active(self) -> bool:
        return self._win._state == "app_launch" and self.active_event is not None

    @property
    def is_discord_connecting(self) -> bool:
        return (
            self._win._state == "app_launch"
            and self.active_event is not None
            and self.active_event.app_id == "discord:connecting"
        )

    @property
    def is_game_launch_active(self) -> bool:
        return (
            self._win._state == "app_launch"
            and self.active_event is not None
            and (self.active_event.is_game or self.exit_mode in ("discord_handoff", "crt_hide", "crt_only_hide"))
        )

    def start(self) -> None:
        self.service.set_enabled(self.animations_enabled)
        self.service.start()

    def set_suspended(self, suspended: bool) -> None:
        self.service.set_suspended(suspended)

    def set_animations_enabled(self, enabled: bool) -> None:
        self.animations_enabled = bool(enabled)
        self._win.storage.set_setting("app_launch_animations", self.animations_enabled)
        self.service.set_enabled(self.animations_enabled)
        if not self.animations_enabled and self._win._state == "app_launch":
            cb = self._on_complete
            self.cancel(restore_compact=(cb is None))
            if cb is not None:
                cb()

    def set_return_style(self, style: str) -> None:
        self.return_style = "smooth" if str(style).strip().lower() == "smooth" else "crt"
        self._win.storage.set_setting("app_launch_return_style", self.return_style)

    # ── Pre-resolución de geometría e icono (0 I/O en paintEvent) ─────────────
    def _expanded_width(self, ev: AppLaunchEvent) -> float:
        w = self._win
        f = QFont("Segoe UI", 12)
        f.setPixelSize(max(10, int(round(12 * w._font_scale))))
        f.setBold(True)
        title_w = math.ceil(QFontMetricsF(f, w).horizontalAdvance(ev.display_name or "App"))
        if ev.mode == "full":
            f_sub = QFont("Segoe UI", 10)
            f_sub.setPixelSize(max(9, int(round(10 * w._font_scale))))
            sub_w = math.ceil(QFontMetricsF(f_sub, w).horizontalAdvance(ev.subtitle or ""))
            raw_w = 46 + max(title_w, sub_w) + 28
            return float(max(APP_LAUNCH_PILL_MIN_W, min(APP_LAUNCH_PILL_MAX_W, raw_w)))
        raw_w = 38 + title_w + 24
        return float(max(APP_LAUNCH_PULSE_MIN_W, min(APP_LAUNCH_PULSE_MAX_W, raw_w)))

    def _preload_icon(self, ev: AppLaunchEvent) -> QPixmap:
        ico_size = 24
        if (ev.is_game or not ev.icon_name) and ev.exe_path:
            px = extract_exe_icon_pixmap(ev.exe_path, size=ico_size)
            if not px.isNull():
                return px
        draw_name = ev.icon_name or "monitor"
        return draw_icon_pixmap(draw_name, size=ico_size, color="#FFFFFF")

    def refresh_end_rect(self) -> None:
        if self._win._state == "app_launch" and self.exit_mode == "normal":
            _hwnd, live_compact = self._win._window_geometry_for_state("compact")
            self.end_rect = QRectF(live_compact)

    def _reassert_topmost(self) -> None:
        w = self._win
        if w._shutdown_done or w._state != "app_launch":
            self._topmost_timer.stop()
            return
        if w.isVisible():
            w._raise_topmost()

    # ── Disparo y arbitraje de prioridades ────────────────────────────────────
    def _on_service_launched(self, ev_obj: object) -> None:
        if not isinstance(ev_obj, AppLaunchEvent):
            return
        self.trigger(ev_obj, force=False, exit_mode="normal")

    def trigger(
        self,
        ev: AppLaunchEvent,
        *,
        force: bool = False,
        exit_mode: str = "normal",
        target_rect: Optional[QRectF] = None,
        on_complete: Optional[Callable[[], None]] = None,
    ) -> bool:
        """Inicia una animación de apertura respetando la jerarquía de prioridades."""
        w = self._win
        ex = (exit_mode or "normal").strip().lower()
        if w._shutdown_done or w._drag_hover_visual:
            return False
        if not force and not self.animations_enabled:
            return False
        if ex == "normal" and not force and (w._paused_for_game or w._gaming_mode_active or w._gamer_isolated):
            return False

        # Prioridad máxima: OTP y alerta crítica VRAM siempre ganan
        if w._state == "vram_alert" and not (force and ex in ("crt_hide", "crt_only_hide", "discord_handoff")):
            return False
        if w._state == "toast" and w._toast_category == "otp":
            if not force:
                return False
            # En preview explícito, cerramos el toast previo solo si el usuario lo pidió
            w._toast_timer.stop()
            w._toast_actions = []

        # Si hay un prompt pendiente de Discord para juego y no es forzado, no interrumpirlo
        if w._state == "toast" and w._discord_game_pending_name and not force:
            return False

        # Superficies abiertas por el usuario
        if w._state in ("expanded", "quick_ask", "game_bar"):
            if not force and ex == "normal":
                return False
            w._hide_all_child_widgets()

        # Modo pulse: solo si la isla está libre en estado compact
        if ev.mode == "pulse" and ex == "normal":
            if w._state != "compact":
                return False
        else:
            # Modo full
            if w._state == "app_launch":
                cur_is_pulse = self.active_event is not None and self.active_event.mode == "pulse"
                if not force and not cur_is_pulse and ex == "normal":
                    return False
            elif w._state == "toast":
                if ex == "normal" and w._toast_actions:
                    w.contextual.stash_current_toast_as_deferred()
                w._toast_timer.stop()
                w.contextual.toast_actions = []
                w.contextual.toast_hovered_idx = -1
                w.contextual.toast_hover_paused = False
            elif w._state in ("orb", "fullscreen_micro"):
                if ex == "normal" and not force:
                    return False

        w._morph_anim.stop()
        w._compact_resizing = False
        w._hover_timer.stop()
        w._hover_glow_anim.stop()
        w._glass.set_hover_glow(0.0)
        self.anim.stop()

        hwnd_rect, compact_pill = w._window_geometry_for_state("compact")
        if w._current_rect.width() > 0:
            start_rect = QRectF(w._current_rect)
        else:
            start_rect = QRectF(compact_pill)

        cx = compact_pill.center().x()
        top_y = compact_pill.top()
        badge_s = float(APP_LAUNCH_BADGE_SIZE)
        badge_rect = QRectF(cx - badge_s * 0.5, top_y, badge_s, badge_s)

        if ex == "crt_only_hide":
            exp_rect = QRectF(start_rect)
            end_rect = QRectF(start_rect)
            icon_px = QPixmap()
            dur = ANIM_CRT_HIDE_MS
        else:
            exp_w = self._expanded_width(ev)
            exp_h = float(APP_LAUNCH_PILL_H if ev.mode == "full" else APP_LAUNCH_PULSE_H)
            exp_rect = QRectF(cx - exp_w * 0.5, top_y, exp_w, exp_h)
            end_rect = QRectF(target_rect) if target_rect is not None else QRectF(compact_pill)
            icon_px = self._preload_icon(ev)
            if ex == "hold_until_done":
                dur = 1900
            else:
                dur = ANIM_APP_LAUNCH_FULL_MS if ev.mode == "full" else ANIM_APP_LAUNCH_PULSE_MS

        self.active_event = ev
        self.progress = 0.0
        self.exit_mode = ex
        self.start_rect = start_rect
        self.badge_rect = badge_rect
        self.expanded_rect = exp_rect
        self.end_rect = end_rect
        self.preloaded_icon = icon_px
        self._on_complete = on_complete
        self._active_game_exe = ev.app_id if ev.is_game else ""

        w._state = "app_launch"
        w._morph_kind = ""
        w._atomic_set_geometry(hwnd_rect, start_rect, start_rect, end_rect)

        if ex in ("crt_hide", "crt_only_hide", "discord_handoff", "micro") or (
            ex == "hold_until_done" and ev.is_game
        ):
            if not w.isVisible():
                w.show()
            w._raise_topmost()
            w.raise_()
            if not self._topmost_timer.isActive():
                self._topmost_timer.start()
        else:
            self._topmost_timer.stop()

        w._sync_gaming_opacity()
        w._update_pulse_rate()
        self.anim.setDuration(max(1, int(dur)))
        self.anim.setStartValue(0.0)
        self.anim.setEndValue(1.0)
        self.anim.start()
        w.update()
        return True

    def upgrade_active_game_exit(
        self,
        exit_mode: str,
        on_complete: Optional[Callable[[], None]] = None,
        target_rect: Optional[QRectF] = None,
    ) -> bool:
        """Adapta el exit_mode de una animación en curso sin reiniciarla desde 0."""
        w = self._win
        if w._state != "app_launch" or self.active_event is None:
            return False
        self.exit_mode = (exit_mode or "normal").strip().lower()
        self._on_complete = on_complete
        if target_rect is not None:
            self.end_rect = QRectF(target_rect)
        if self.exit_mode in ("crt_hide", "crt_only_hide", "discord_handoff", "micro"):
            if not w.isVisible():
                w.show()
            w._raise_topmost()
            w.raise_()
            if not self._topmost_timer.isActive():
                self._topmost_timer.start()
        return True

    def trigger_for_game(
        self,
        exe_name: str,
        exe_path: str = "",
        pretty_name: str = "",
        *,
        exit_mode: str = "crt_hide",
        on_complete: Optional[Callable[[], None]] = None,
    ) -> bool:
        """Dispara o actualiza la animación de apertura para un juego detectado por SystemMonitor."""
        if self.is_active and self.active_event is not None and self.active_event.is_game:
            return self.upgrade_active_game_exit(exit_mode, on_complete=on_complete)
        ev = build_game_launch_event(exe_name, exe_path=exe_path, pretty_name=pretty_name)
        self.service.mark_app_launched(ev.app_id)
        return self.trigger(ev, force=True, exit_mode=exit_mode, on_complete=on_complete)

    def trigger_for_fullscreen(
        self,
        exe_name: str,
        exe_path: str = "",
        window_title: str = "",
        *,
        exit_mode: str = "crt_hide",
        target_rect: Optional[QRectF] = None,
        on_complete: Optional[Callable[[], None]] = None,
    ) -> bool:
        """Dispara la animación para una app no-juego que entra en pantalla completa."""
        if not self.animations_enabled:
            return False
        ev = build_fullscreen_launch_event(exe_name, exe_path=exe_path, window_title=window_title)
        if ev is None:
            return False
        self.service.mark_app_launched(ev.app_id)
        return self.trigger(
            ev,
            force=True,
            exit_mode=exit_mode,
            target_rect=target_rect,
            on_complete=on_complete,
        )

    def play_crt_hide_from_current(
        self,
        accent_hex: str = "#5865F2",
        on_complete: Optional[Callable[[], None]] = None,
    ) -> bool:
        """Reproduce únicamente el apagado CRT (~340ms) antes de ocultar la isla."""
        w = self._win
        if (
            not self.animations_enabled
            or self.return_style != "crt"
            or w._shutdown_done
            or not w.isVisible()
        ):
            if on_complete is not None:
                on_complete()
            return False
        ev = AppLaunchEvent(
            app_id="crt:hide",
            display_name="",
            subtitle="",
            mode="full",
            accent_hex=accent_hex or "#5865F2",
            accent_secondary=accent_hex or "#5865F2",
            icon_name="",
            is_game=True,
        )
        return self.trigger(ev, force=True, exit_mode="crt_only_hide", on_complete=on_complete)

    def start_discord_connecting(
        self,
        target_name: str,
        *,
        launching_discord: bool = False,
        over_paused_game: bool = False,
        subtitle_override: str = "",
    ) -> bool:
        """Mantiene la cápsula blurple de Discord pulsando hasta que se conecte o falle."""
        self._hold_safety_timer.stop()
        self._hold_finish_timer.stop()
        sub = (subtitle_override or "").strip() or (
            "Abriendo y conectando..." if launching_discord else f"Conectando a {target_name or 'Discord'}..."
        )
        ev = AppLaunchEvent(
            app_id="discord:connecting",
            display_name="Discord",
            subtitle=sub,
            mode="full",
            accent_hex="#5865F2",
            accent_secondary="#7C89FF",
            icon_name="discord",
            is_game=bool(over_paused_game),
        )
        ok = self.trigger(ev, force=True, exit_mode="hold_until_done")
        if not ok:
            return False
        self._hold_loop_active = True
        self._hold_over_paused_game = bool(over_paused_game)
        if self.anim.duration() != 1900:
            self.anim.stop()
            self.anim.setDuration(1900)
            self.anim.setStartValue(0.0)
            self.anim.setEndValue(1.0)
            self.anim.start()
        self._hold_safety_timer.start(35_000)
        return True

    def update_discord_connecting_subtitle(self, subtitle: str) -> None:
        if not self.is_discord_connecting or not subtitle:
            return
        cur = self.active_event
        if cur is None:
            return
        updated = AppLaunchEvent(
            app_id=cur.app_id,
            display_name=cur.display_name,
            subtitle=str(subtitle).strip(),
            mode=cur.mode,
            accent_hex=cur.accent_hex,
            accent_secondary=cur.accent_secondary,
            icon_name=cur.icon_name,
            is_game=cur.is_game,
        )
        self.active_event = updated
        exp_w = self._expanded_width(updated)
        cx = self.expanded_rect.center().x()
        self.expanded_rect = QRectF(cx - exp_w * 0.5, self.expanded_rect.top(), exp_w, self.expanded_rect.height())
        self._win.update()

    def finish_discord_connecting(
        self,
        ok: bool,
        message: str,
        *,
        hide_after: Optional[bool] = None,
    ) -> bool:
        """Cierra o sostiene el mensaje final de la animación persistente de conexión a Discord."""
        if not self.is_discord_connecting:
            return False
        self._hold_safety_timer.stop()
        self._hold_finish_timer.stop()
        self._hold_loop_active = False
        should_hide = self._hold_over_paused_game if hide_after is None else bool(hide_after)
        if not ok:
            self.cancel(restore_compact=not should_hide)
            if should_hide:
                self._win.hide()
            return False
        self._hold_over_paused_game = should_hide
        if message:
            self.update_discord_connecting_subtitle(message)
        self._hold_finish_timer.start(1100)
        return True

    def _on_hold_finish_exit(self) -> None:
        if not self.is_discord_connecting:
            return
        if self._hold_over_paused_game:
            self.play_crt_hide_from_current(
                accent_hex="#5865F2",
                on_complete=self._hide_after_discord_connecting,
            )
            return
        self.exit_mode = "normal"
        self.anim.stop()
        self.anim.setDuration(520)
        self.anim.setStartValue(0.78)
        self.anim.setEndValue(1.0)
        self.anim.start()

    def _hide_after_discord_connecting(self) -> None:
        w = self._win
        w._state = "compact"
        if w._paused_for_game:
            w.hide()
        else:
            w._position_window_for_state("compact", snap_rect=True)
            w.update()

    def _on_hold_safety_timeout(self) -> None:
        if not self.is_discord_connecting:
            return
        hide = self._hold_over_paused_game and self._win._paused_for_game
        self.cancel(restore_compact=not hide)
        if hide:
            self._win.hide()

    def preview(self, preset: str = "discord") -> None:
        """Dispara una demostración en vivo de la animación de apertura en la píldora."""
        w = self._win
        if w._state in ("expanded", "quick_ask", "game_bar", "vram_alert"):
            w.collapse()
        key = (preset or "discord").strip().lower()
        if key == "pulse":
            ev = AppLaunchEvent(
                app_id="preview:pulse",
                display_name="Terminal",
                subtitle="Abriendo",
                mode="pulse",
                accent_hex="#38BDF8",
                accent_secondary="#38BDF8",
                icon_name="code",
            )
        elif key == "steam":
            ev = AppLaunchEvent(
                app_id="preview:steam",
                display_name="Steam",
                subtitle="Cargando biblioteca...",
                mode="full",
                accent_hex="#1B9CFC",
                accent_secondary="#66C0F4",
                icon_name="steam",
            )
        else:
            ev = AppLaunchEvent(
                app_id="preview:discord",
                display_name="Discord",
                subtitle="Iniciando...",
                mode="full",
                accent_hex="#5865F2",
                accent_secondary="#7C89FF",
                icon_name="discord",
            )
        self.trigger(ev, force=True, exit_mode="normal")

    # ── Ticks, cierre y cancelación ───────────────────────────────────────────
    def _on_tick(self, value: float) -> None:
        w = self._win
        if w._state != "app_launch" or self.active_event is None:
            return
        self.progress = max(0.0, min(1.0, float(value)))
        frame = compute_app_launch_frame(
            progress=self.progress,
            mode=self.active_event.mode,
            return_style=self.return_style,
            start_rect=self.start_rect,
            badge_rect=self.badge_rect,
            expanded_rect=self.expanded_rect,
            end_rect=self.end_rect,
            exit_mode=self.exit_mode,
        )
        w._current_rect = QRectF(frame["draw_rect"])
        w.update()

    def _on_finished(self) -> None:
        if self.exit_mode == "hold_until_done" and self._hold_loop_active and self.is_discord_connecting:
            self.anim.setDuration(1500)
            self.anim.setStartValue(0.56)
            self.anim.setEndValue(1.0)
            self.anim.start()
            return

        w = self._win
        self._topmost_timer.stop()
        self._hold_safety_timer.stop()
        self._hold_finish_timer.stop()
        self._hold_loop_active = False
        self._hold_over_paused_game = False
        was_app_launch = w._state == "app_launch"
        cb = self._on_complete
        self._on_complete = None
        self.active_event = None
        self.progress = 0.0
        self.exit_mode = "normal"
        self.preloaded_icon = QPixmap()
        self._active_game_exe = ""

        if cb is not None:
            try:
                cb()
            except Exception as exc:
                log.warning("Error en callback de finalización app_launch: %s", exc)
            return

        if was_app_launch:
            w._state = "compact"
            w._position_window_for_state("compact", snap_rect=True)
            w._animate_oled_mix()
            w._sync_gaming_opacity()
            w._update_pulse_rate()
            w.update()
            w.contextual.flush_deferred_toast()

    def cancel(self, restore_compact: bool = True) -> None:
        w = self._win
        self.anim.stop()
        self._topmost_timer.stop()
        self._hold_safety_timer.stop()
        self._hold_finish_timer.stop()
        self._hold_loop_active = False
        self._hold_over_paused_game = False
        self._on_complete = None
        self.active_event = None
        self.progress = 0.0
        self.exit_mode = "normal"
        self.preloaded_icon = QPixmap()
        self._active_game_exe = ""
        if w._state == "app_launch" and restore_compact:
            w._state = "compact"
            w._position_window_for_state("compact", snap_rect=True)
            w._animate_oled_mix()
            w._sync_gaming_opacity()
            w._update_pulse_rate()
            w.update()

    def shutdown(self) -> None:
        try:
            self.anim.stop()
        except Exception as exc:
            log.warning("Error deteniendo app_launch.anim: %s", exc)
        try:
            self._topmost_timer.stop()
        except Exception as exc:
            log.warning("Error deteniendo app_launch._topmost_timer: %s", exc)
        for t_name, t_obj in (
            ("_hold_safety_timer", self._hold_safety_timer),
            ("_hold_finish_timer", self._hold_finish_timer),
        ):
            try:
                t_obj.stop()
            except Exception as exc:
                log.warning("Error deteniendo app_launch.%s: %s", t_name, exc)
        self._hold_loop_active = False
        self._hold_over_paused_game = False
        try:
            self.service.stop()
        except Exception as exc:
            log.warning("Error deteniendo app_launch.service: %s", exc)
        self._on_complete = None
        self.active_event = None
        self.preloaded_icon = QPixmap()
