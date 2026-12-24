"""Controlador de Modo Gamer, Game Bar, OLED Care, VRAM Guard, Mando y Perfiles de Pantalla."""

from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING, Optional

from PySide6.QtCore import QEasingCurve, QObject, QPropertyAnimation, QRectF, QTimer, Qt
from PySide6.QtGui import QGuiApplication

from app.config import (
    ANIM_EXPAND_MS,
    OLED_GAMING_OPACITY,
    OLED_PIXEL_SHIFT_MS,
    VRAM_ALERT_DURATION_MS,
)
from app.services.media_service import MediaService
from app.services.system_monitor import prettify_game_name
from app.services.win32_windows import (
    close_launchers_for_game,
    close_process_cleanly,
    launch_or_focus_playnite,
)
from app.themes import build_stylesheet
from app.ui.perf_overlay import PerfOverlayWindow
from modules.display_audio import detect_screen_is_oled
from modules.game_library import launch_game

if TYPE_CHECKING:
    from app.ui.island_window import IslandWindow

log = logging.getLogger("ailand.gaming")

_PIXEL_SHIFT_OFFSETS: tuple[tuple[int, int], ...] = (
    (0, 0),
    (1, 0),
    (2, 1),
    (1, 2),
    (0, 1),
    (-1, 2),
    (-2, 1),
    (-1, 0),
)


class GamingController(QObject):
    """Gestiona aislamiento gamer, OLED pixel-shift, Game Bar, alertas VRAM, gamepad y monitores."""

    def __init__(self, window: IslandWindow) -> None:
        super().__init__(window)
        self._win = window
        storage = window.storage

        self.game_mode_action = str(storage.get_setting("game_mode_action", "suspend_hide"))
        self.gamepad_haptics = bool(storage.get_setting("gamepad_haptics", True))
        self.auto_close_launchers = bool(storage.get_setting("auto_close_launchers", False))

        self.paused_for_game = False
        self.gaming_mode_active = False
        self.oled_care_active = False
        self.oled_monitor_name = ""
        self.gamer_hub_mode = False
        self.manual_desktop_override = False
        self.connected_controller_count = 0
        self.game_bar_over_paused_game = False
        self.active_game_name = ""
        self.active_game_pid = 0
        self.auto_gamer_from_game = False
        self.game_session_started_mono = 0.0
        self.oled_pixel_shift_idx = 0
        self.oled_pixel_shift: tuple[int, int] = (0, 0)
        self.pending_launcher_game = ""
        self.perf_overlay: Optional[PerfOverlayWindow] = None
        self.perf_overlay_enabled: bool = False
        self.gamer_isolated: bool = False
        self.last_batteries: dict = {}
        self.active_vram_alert: Optional[dict] = None
        self.pending_phase_toast: Optional[tuple[str, str, int, str, str]] = None
        self.game_bar_widget = None
        self.vram_alert_widget = None

        # Timers propios (hijos de self -> visibles en window.findChildren(QTimer))
        self.launcher_close_timer = QTimer(self)
        self.launcher_close_timer.setSingleShot(True)
        self.launcher_close_timer.setInterval(4500)
        self.launcher_close_timer.timeout.connect(self.close_pending_launchers)

        self.toast_phase_timer = QTimer(self)
        self.toast_phase_timer.setSingleShot(True)
        self.toast_phase_timer.timeout.connect(self.fire_pending_phase_toast)

        self.pixel_shift_timer = QTimer(self)
        self.pixel_shift_timer.setTimerType(Qt.TimerType.VeryCoarseTimer)
        self.pixel_shift_timer.setInterval(OLED_PIXEL_SHIFT_MS)
        self.pixel_shift_timer.timeout.connect(self.on_oled_pixel_shift_tick)

        self.vram_alert_timer = QTimer(self)
        self.vram_alert_timer.setSingleShot(True)
        self.vram_alert_timer.setInterval(VRAM_ALERT_DURATION_MS)
        self.vram_alert_timer.timeout.connect(self.dismiss_vram_alert)

    # ── Widgets bajo demanda ──────────────────────────────────────────────────
    def ensure_game_bar_widget(self):
        if self.game_bar_widget is not None:
            return self.game_bar_widget
        from app.ui.game_bar_widget import GamerHubWidget

        w = self._win

        def _on_gb_discord_join() -> None:
            if not w.discord.is_discord_running():
                w.app_launch.service.suppress_app("discord", 25.0)
            w.discord.join_target_channel_async(
                auto_launch=True,
                keep_minimized_over_game=bool(self.paused_for_game or self.gaming_mode_active),
            )

        def _on_gb_discord_settings() -> None:
            self.collapse_game_bar()
            w.open_settings_window(open_integrations=True)

        self.game_bar_widget = GamerHubWidget(
            on_select_profile=w.switch_display_profile,
            on_open_playnite=w._on_open_playnite,
            on_close=w.collapse_game_bar,
            on_play_pause=w.media.toggle_play_pause,
            on_prev=w.media.prev_track,
            on_next=w.media.next_track,
            on_volume_action=MediaService.system_volume,
            on_focus_media_app=w.focus_media_app,
            on_open_desktop_hub=w.switch_to_desktop_mode,
            on_launch_game=w._on_launch_game,
            on_toggle_perf_overlay=w.toggle_perf_overlay,
            on_toggle_hdr=w.toggle_monitor_hdr,
            on_quick_capture_profile=w._quick_capture_display_profile,
            on_open_display_settings=w.open_display_settings,
            on_discord_join=_on_gb_discord_join,
            on_discord_mute=w.discord.toggle_mute_async,
            on_discord_deafen=w.discord.toggle_deafen_async,
            on_discord_leave=w.discord.leave_voice_async,
            on_discord_refresh=w.discord.refresh_voice_state_async,
            on_open_discord_settings=_on_gb_discord_settings,
            parent=w._pill_clip_host,
        )
        self.game_bar_widget.hide()
        oled_t = w._oled_gaming_theme()
        self.game_bar_widget.setStyleSheet(build_stylesheet(oled_t, w._font_scale))
        self.game_bar_widget.apply_theme(oled_t)
        self.game_bar_widget.set_game_context(self.gaming_mode_active, self.active_game_name)
        self.game_bar_widget.set_perf_overlay_active(self.perf_overlay_enabled)
        self.game_bar_widget.set_games(w.game_library.get_top_games(limit=8))
        self.game_bar_widget.set_display_profiles(
            w.display_audio.list_profile_entries(),
            w.display_audio.detect_active_profile(),
        )
        self.game_bar_widget.set_hdr_monitors(w.display_audio.list_monitors_hdr())
        self.game_bar_widget.update_media(w.media.snapshot, w.media.artwork, oled_t)
        self._sync_discord_to_game_bar()
        w.discord.voice_state_updated.connect(self._on_game_bar_discord_state)
        w.discord.action_finished.connect(self._on_game_bar_discord_action)
        if self.last_batteries:
            self.game_bar_widget.update_batteries(self.last_batteries)
        return self.game_bar_widget

    def _sync_discord_to_game_bar(self, state=None, message: str = "") -> None:
        gb = self.game_bar_widget
        if gb is None:
            return
        w = self._win
        st = state if state is not None else w.discord.last_voice_state
        gb.update_discord_state(
            st,
            target_name=w.discord.target_display_name(),
            enabled=w.discord.is_enabled,
            message=message,
        )

    def _on_game_bar_discord_state(self, state: object) -> None:
        self._sync_discord_to_game_bar(state=state)

    def _on_game_bar_discord_action(self, _ok: bool, message: str, state: object) -> None:
        self._sync_discord_to_game_bar(state=state, message=message)

    def destroy_game_bar_widget(self) -> None:
        gb = self.game_bar_widget
        if gb is None:
            return
        w = self._win
        for sig, slot in (
            (w.discord.voice_state_updated, self._on_game_bar_discord_state),
            (w.discord.action_finished, self._on_game_bar_discord_action),
        ):
            try:
                sig.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
        gb.hide()
        gb.setParent(None)
        gb.deleteLater()
        self.game_bar_widget = None

    def ensure_vram_alert_widget(self):
        if self.vram_alert_widget is not None:
            return self.vram_alert_widget
        from app.ui.game_bar_widget import ResourceAlertWidget

        w = self._win
        self.vram_alert_widget = ResourceAlertWidget(
            on_kill_process=w._close_alert_bottleneck_process,
            on_dismiss=w._dismiss_vram_alert,
            parent=w._pill_clip_host,
        )
        self.vram_alert_widget.hide()
        oled_t = w._oled_gaming_theme()
        self.vram_alert_widget.setStyleSheet(build_stylesheet(oled_t, w._font_scale))
        self.vram_alert_widget.apply_theme(oled_t)
        return self.vram_alert_widget

    def destroy_vram_alert_widget(self) -> None:
        va = self.vram_alert_widget
        if va is None:
            return
        va.hide()
        va.setParent(None)
        va.deleteLater()
        self.vram_alert_widget = None

    # ── Preferencias ──────────────────────────────────────────────────────────
    def set_gamepad_haptics(self, enabled: bool) -> None:
        w = self._win
        self.gamepad_haptics = bool(enabled)
        w.storage.set_setting("gamepad_haptics", self.gamepad_haptics)
        w.gamepad_monitor.set_haptics_enabled(self.gamepad_haptics)

    def set_auto_close_launchers(self, enabled: bool) -> None:
        w = self._win
        self.auto_close_launchers = bool(enabled)
        w.storage.set_setting("auto_close_launchers", self.auto_close_launchers)
        if not self.auto_close_launchers:
            self.launcher_close_timer.stop()

    def set_game_mode_action(self, action: str) -> None:
        w = self._win
        self.game_mode_action = (
            action if action in ("suspend_hide", "gamer_hud", "quit", "off") else "suspend_hide"
        )
        w.storage.set_setting("game_mode_action", self.game_mode_action)
        w._configure_system_monitor()

    # ── Lanzador y detección de juego ─────────────────────────────────────────
    def on_launch_game(self, entry: object) -> None:
        w = self._win
        if launch_game(entry):
            title = str(getattr(entry, "title", "Juego"))
            self.collapse_game_bar()
            w.show_toast("Iniciando juego", title, duration_ms=2600, category="gamepad", badge_text="PLAY")

    def refresh_oled_monitor_state(self) -> None:
        w = self._win
        if w._shutdown_done:
            return
        ref = w._visible_global_rect().center() if w._current_rect.width() > 0 else w.frameGeometry().center()
        scr = QGuiApplication.screenAt(ref) or QGuiApplication.primaryScreen()
        sname = scr.name() if scr else ""
        smodel = scr.model() if scr else ""
        is_oled, label = detect_screen_is_oled(sname, smodel)
        self.oled_care_active = bool(is_oled)
        self.oled_monitor_name = label if is_oled else ""
        if self.oled_care_active or self.gaming_mode_active:
            if not self.pixel_shift_timer.isActive():
                self.pixel_shift_timer.start()
        elif self.pixel_shift_timer.isActive():
            self.pixel_shift_timer.stop()
            self.oled_pixel_shift_idx = 0
            self.oled_pixel_shift = (0, 0)
        self.sync_gaming_opacity()

    def schedule_launcher_close(self, exe_name: str) -> None:
        if not self.auto_close_launchers:
            return
        self.pending_launcher_game = (exe_name or "").strip()
        self.launcher_close_timer.start()

    def close_pending_launchers(self) -> None:
        if not self.auto_close_launchers:
            return
        if not (self.paused_for_game or self.gaming_mode_active):
            return
        close_launchers_for_game(self.pending_launcher_game, self._win.sys_monitor.active_game_path)

    def finish_game_hide_with_crt(self) -> None:
        """Cierra la isla con efecto CRT-off rápido (~340ms) antes de suspenderla durante el juego."""
        w = self._win
        w.contextual.discord_game_pending_name = ""
        w.contextual.discord_topmost_timer.stop()
        w.contextual.discord_game_hide_timer.stop()
        if w._shutdown_done or not self.auto_gamer_from_game or self.game_mode_action != "suspend_hide":
            return
        if w.app_launch.animations_enabled and w.app_launch.return_style == "crt" and w.isVisible():
            w.app_launch.play_crt_hide_from_current(
                accent_hex="#5865F2",
                on_complete=self.finalize_delayed_game_hide,
            )
            return
        self.finalize_delayed_game_hide()

    def on_game_process_exited(self, exe_name: str, pid: int) -> None:
        """Restaura por completo la isla (opacidad 1.0 y clicable) al cerrarse el proceso del juego."""
        w = self._win
        w.discord.cancel_pending_actions()
        w._discord_game_hide_timer.stop()
        w.contextual.discord_topmost_timer.stop()
        w.app_launch.cancel(restore_compact=False)

        self.paused_for_game = False
        self.game_bar_over_paused_game = False
        self.auto_gamer_from_game = False
        self.game_session_started_mono = 0.0
        self.gaming_mode_active = False
        self.gamer_hub_mode = self.connected_controller_count > 0
        self.manual_desktop_override = False
        self.active_game_name = ""
        self.active_game_pid = 0
        w._discord_game_pending_name = ""
        w._discord_hud_over_paused_game = False

        w.vram_guard.set_active(False)
        w.context_service.set_suspended(False)
        w.app_launch.set_suspended(False)
        w.media.set_game_suspended(False)
        self.sync_gamer_isolation()
        w._glass.clear()
        w._glass.set_album_aura(w._aura_to_p, w._aura_to_s, w._aura_wash, tertiary=w._aura_to_t)
        w._apply_theme_everywhere()
        w._schedule_next_minute_tick()
        if w.home_tab is not None and w.home_tab.isVisible():
            w.home_tab.update_clock()
            w.home_tab._clock_timer.start()
        w.show()
        if w._state != "toast":
            w._position_window_for_state(
                w._state if w._state in ("compact", "orb") else "compact",
                snap_rect=True,
            )
        self.sync_gaming_opacity()
        w._update_pulse_rate()
        w.update()
        w.contextual.on_game_process_exited(exe_name, pid)

    def _start_discord_prompt_or_hide(self, exe_name: str, pretty_name: str, pid: int) -> None:
        w = self._win
        if w._shutdown_done or not self.auto_gamer_from_game or self.game_mode_action != "suspend_hide":
            return
        if pid > 0 and not w.sys_monitor.is_active_game_process_alive(pid):
            self.auto_gamer_from_game = False
            self.game_session_started_mono = 0.0
            self.gaming_mode_active = False
            self.gamer_hub_mode = self.connected_controller_count > 0
            self.active_game_name = ""
            self.active_game_pid = 0
            w.vram_guard.set_active(False)
            w.context_service.set_suspended(False)
            w.app_launch.set_suspended(False)
            self.sync_gamer_isolation()
            w._state = "compact"
            w._position_window_for_state("compact", snap_rect=True)
            w._apply_theme_everywhere()
            w.update()
            return
        if not w.contextual.prompt_discord_on_game_start(
            exe_name,
            pretty_name,
            pid=pid,
            force_over_launch=True,
        ):
            self.finish_game_hide_with_crt()

    def finalize_delayed_game_hide(self) -> None:
        w = self._win
        w.contextual.discord_topmost_timer.stop()
        if w._shutdown_done or not self.auto_gamer_from_game:
            return
        if self.game_mode_action != "suspend_hide":
            return
        w._discord_game_pending_name = ""
        self.paused_for_game = True
        self.game_bar_over_paused_game = False
        w.app_launch.cancel(restore_compact=False)
        w.app_launch.set_suspended(True)
        w._morph_anim.stop()
        w._toast_timer.stop()
        w._toast_actions = []
        self.toast_phase_timer.stop()
        w._compact_pulse_timer.stop()
        w._minute_timer.stop()
        w._leave_watch_timer.stop()
        w._telemetry_timer.stop()
        w._update_snow_state()
        w._hide_all_child_widgets()
        if w._state in ("expanded", "quick_ask", "game_bar", "vram_alert", "toast", "app_launch"):
            w._state = "compact"
        w.media.set_game_suspended(True)
        self.sync_gamer_isolation(force_trim=True)
        if w.home_tab is not None:
            w.home_tab._clock_timer.stop()
        w.audio_meter.release()
        w.discord.close_idle_connection()
        w.hide()
        w.telemetry.trim_memory()

    def on_heavy_game_changed(self, active: bool, exe_name: str) -> None:
        w = self._win
        pretty_name = prettify_game_name(exe_name, w.sys_monitor.active_game_path) if active else ""
        if active:
            self.schedule_launcher_close(exe_name)
        elif not self.gaming_mode_active:
            self.launcher_close_timer.stop()
        if self.game_mode_action == "off":
            return
        if active:
            log.info(
                "Juego pesado o sin bordes detectado (%s -> %s) -> acción %s",
                exe_name,
                pretty_name,
                self.game_mode_action,
            )
            if self.game_mode_action == "quit":
                w.request_quit.emit()
                return
            if self.game_mode_action == "gamer_hud":
                self.auto_gamer_from_game = True
                self.game_session_started_mono = time.monotonic()
                self.on_gaming_mode_changed(True, pretty_name)
                w.show_toast(
                    f"Modo Gamer · {pretty_name}",
                    "Recursos aislados • Pulsa Guide o clic para HUD",
                    duration_ms=2600,
                    category="gamer",
                    badge_text="GAMER",
                )
                return
            if not self.paused_for_game:
                self.auto_gamer_from_game = True
                self.game_session_started_mono = time.monotonic()
                self.gaming_mode_active = True
                self.gamer_hub_mode = True
                self.active_game_name = pretty_name
                self.active_game_pid = int(getattr(w.sys_monitor, "active_game_pid", 0) or 0)
                w.vram_guard.set_active(True)
                w.context_service.set_suspended(True)
                w.app_launch.set_suspended(True)

                needs_discord = w.contextual.should_prompt_discord_for_game(
                    exe_name,
                    pretty_name,
                    pid=self.active_game_pid,
                )
                if w.app_launch.animations_enabled:
                    if needs_discord:
                        w.app_launch.trigger_for_game(
                            exe_name,
                            w.sys_monitor.active_game_path,
                            pretty_name,
                            exit_mode="discord_handoff",
                            on_complete=lambda e=exe_name, pn=pretty_name, gp=self.active_game_pid: (
                                self._start_discord_prompt_or_hide(e, pn, gp)
                            ),
                        )
                        return
                    w.app_launch.trigger_for_game(
                        exe_name,
                        w.sys_monitor.active_game_path,
                        pretty_name,
                        exit_mode="crt_hide",
                        on_complete=self.finalize_delayed_game_hide,
                    )
                    return

                if w.contextual.prompt_discord_on_game_start(exe_name, pretty_name, pid=self.active_game_pid):
                    return

                self.paused_for_game = True
                self.game_bar_over_paused_game = False
                w.app_launch.cancel(restore_compact=False)
                w._morph_anim.stop()
                w._toast_timer.stop()
                self.toast_phase_timer.stop()
                w._compact_pulse_timer.stop()
                w._minute_timer.stop()
                w._leave_watch_timer.stop()
                w._telemetry_timer.stop()
                w._update_snow_state()
                w._hide_all_child_widgets()
                if w._state in ("expanded", "quick_ask", "game_bar", "vram_alert", "toast", "app_launch"):
                    w._state = "compact"
                w.media.set_game_suspended(True)
                self.sync_gamer_isolation(force_trim=True)
                if w.home_tab is not None:
                    w.home_tab._clock_timer.stop()
                w.audio_meter.release()
                w.hide()
                w.telemetry.trim_memory()
        else:
            last_pid = int(self.active_game_pid or 0)
            game_still_alive = last_pid > 0 and w.sys_monitor.is_active_game_process_alive(last_pid)
            was_in_delayed_prompt = bool(w._discord_game_pending_name)
            # Evita cancelar la animación de juego o el aviso de Discord por parpadeo de foco (ej. CS2)
            if (was_in_delayed_prompt or w.app_launch.is_game_launch_active) and game_still_alive:
                return
            w._discord_game_hide_timer.stop()
            w.contextual.discord_topmost_timer.stop()
            w._discord_hud_over_paused_game = False
            pending_prev_game = w._discord_game_pending_name
            w._discord_game_pending_name = ""
            if (was_in_delayed_prompt or w.app_launch.is_game_launch_active) and not self.paused_for_game:
                w.app_launch.cancel(restore_compact=True)
                self.auto_gamer_from_game = False
                self.game_session_started_mono = 0.0
                self.gaming_mode_active = False
                self.gamer_hub_mode = self.connected_controller_count > 0
                self.active_game_name = ""
                if not game_still_alive:
                    self.active_game_pid = 0
                w.vram_guard.set_active(False)
                w.context_service.set_suspended(False)
                w.app_launch.set_suspended(False)
                self.sync_gamer_isolation()
                w._glass.clear()
                w._glass.set_album_aura(w._aura_to_p, w._aura_to_s, w._aura_wash, tertiary=w._aura_to_t)
                w._apply_theme_everywhere()
                if not game_still_alive:
                    w._maybe_prompt_discord_hangup(pending_prev_game or "Juego")
                return
            if self.game_mode_action == "gamer_hud" and self.auto_gamer_from_game:
                dur_min = (
                    int((time.monotonic() - self.game_session_started_mono) // 60)
                    if self.game_session_started_mono > 0
                    else 0
                )
                prev_game = self.active_game_name
                self.auto_gamer_from_game = False
                self.game_session_started_mono = 0.0
                if not game_still_alive:
                    self.active_game_pid = 0
                self.on_gaming_mode_changed(False, "")
                if (not game_still_alive and not w._maybe_prompt_discord_hangup(prev_game)) and dur_min >= 1:
                    w.show_toast(
                        "Modo Gamer finalizado",
                        f"{prev_game} • {dur_min} min",
                        duration_ms=2800,
                        category="gamepad",
                    )
                return
            if self.paused_for_game:
                dur_min = (
                    int((time.monotonic() - self.game_session_started_mono) // 60)
                    if self.game_session_started_mono > 0
                    else 0
                )
                prev_game = self.active_game_name
                self.paused_for_game = False
                self.game_bar_over_paused_game = False
                self.gaming_mode_active = False
                if game_still_alive:
                    # Alt+Tab con el juego vivo: mantener modo Gamer al abrir la isla, pero opacidad 1.0
                    self.gamer_hub_mode = not self.manual_desktop_override
                    w.vram_guard.set_active(False)
                    w.context_service.set_suspended(False)
                    w.app_launch.set_suspended(False)
                    w._glass.clear()
                    w._glass.set_album_aura(w._aura_to_p, w._aura_to_s, w._aura_wash, tertiary=w._aura_to_t)
                    w._apply_theme_everywhere()
                elif self.auto_gamer_from_game:
                    w.discord.cancel_pending_actions()
                    self.auto_gamer_from_game = False
                    self.game_session_started_mono = 0.0
                    self.gamer_hub_mode = self.connected_controller_count > 0
                    self.manual_desktop_override = False
                    self.active_game_name = ""
                    self.active_game_pid = 0
                    w.vram_guard.set_active(False)
                    w.context_service.set_suspended(False)
                    w.app_launch.set_suspended(False)
                    w._glass.clear()
                    w._glass.set_album_aura(w._aura_to_p, w._aura_to_s, w._aura_wash, tertiary=w._aura_to_t)
                    w._apply_theme_everywhere()
                w.media.set_game_suspended(False)
                self.sync_gamer_isolation()
                w._schedule_next_minute_tick()
                if w.home_tab is not None and w.home_tab.isVisible():
                    w.home_tab.update_clock()
                    w.home_tab._clock_timer.start()
                w.show()
                if w._state != "toast":
                    w._position_window_for_state(
                        w._state if w._state in ("compact", "orb") else "compact",
                        snap_rect=True,
                    )
                self.sync_gaming_opacity()
                w._update_pulse_rate()
                w.update()
                if (not game_still_alive and not w._maybe_prompt_discord_hangup(prev_game)) and dur_min >= 1 and prev_game:
                    w.show_toast(
                        "Modo Gamer finalizado",
                        f"{prev_game} • {dur_min} min",
                        duration_ms=2800,
                        category="gamepad",
                    )

    # ── OLED, opacidad y aislamiento gamer ────────────────────────────────────
    def animate_window_opacity(self, target_opacity: float) -> None:
        w = self._win
        target = max(0.20, min(1.0, float(target_opacity)))
        if abs(w.windowOpacity() - target) <= 0.01:
            w.setWindowOpacity(target)
            return
        w._opacity_anim.stop()
        w._opacity_anim.setStartValue(w.windowOpacity())
        w._opacity_anim.setEndValue(target)
        w._opacity_anim.start()

    def sync_gaming_opacity(self) -> None:
        w = self._win
        if w._state in ("app_launch", "toast"):
            # Nunca atenuar animaciones de apertura ni toasts activos (ej. aviso de Discord sobre CS2)
            target = 1.0
        elif self.gaming_mode_active:
            target = 0.94 if w._state in ("game_bar", "vram_alert") else OLED_GAMING_OPACITY
        elif w._state in ("game_bar", "vram_alert") or w._theme_id == "oled_dynamic":
            # En Modo Gaming / OLED Dinámico mantenemos opacidad 1.0 para negro puro #000000 sin coste extra
            target = 1.0
        elif self.oled_care_active and w._oled_idle_sleep and w._state in ("compact", "orb"):
            target = 0.72
        else:
            target = 1.0
        self.animate_window_opacity(target)

    def on_oled_pixel_shift_tick(self) -> None:
        w = self._win
        if not (self.gaming_mode_active or self.oled_care_active):
            self.pixel_shift_timer.stop()
            self.oled_pixel_shift = (0, 0)
            return
        self.oled_pixel_shift_idx = (self.oled_pixel_shift_idx + 1) % len(_PIXEL_SHIFT_OFFSETS)
        self.oled_pixel_shift = _PIXEL_SHIFT_OFFSETS[self.oled_pixel_shift_idx]
        if w._morph_anim.state() != QPropertyAnimation.State.Running:
            w._position_window_for_state(w._state, snap_rect=True)
            active = w._active_hub_widget()
            if active is not None and active.isVisible():
                w._position_child_widget(active, w._current_rect)
        else:
            _hwnd_rect, shifted_pill = w._window_geometry_for_state(w._state)
            w._target_rect = QRectF(shifted_pill)
        w.update()

    def on_gaming_mode_changed(self, active: bool, game_name: str) -> None:
        w = self._win
        active_bool = bool(active)
        self.gaming_mode_active = active_bool
        self.active_game_name = (game_name or "").strip() if active_bool else ""

        if active_bool:
            self.schedule_launcher_close(game_name)
            w._compact_pulse_timer.stop()
            w._snow_timer.stop()
            w._hover_timer.stop()
            w._hover_glow_anim.stop()
            w._aura_anim.stop()
            w._glass.set_hover_glow(0.0)
            w._glass.clear()
            w.vram_guard.set_active(True)
            if w._state in ("expanded", "quick_ask", "fullscreen_micro"):
                w.collapse()
            self.sync_gaming_opacity()
            w._apply_theme_everywhere()
            if self.game_bar_widget is not None:
                self.game_bar_widget.set_game_context(True, self.active_game_name)
            if not self.pixel_shift_timer.isActive():
                self.pixel_shift_timer.start()
        else:
            if not self.paused_for_game:
                self.launcher_close_timer.stop()
            w.vram_guard.set_active(False)
            if not self.oled_care_active:
                self.pixel_shift_timer.stop()
                self.oled_pixel_shift_idx = 0
                self.oled_pixel_shift = (0, 0)
            w._glass.clear()
            w._glass.set_album_aura(w._aura_to_p, w._aura_to_s, w._aura_wash, tertiary=w._aura_to_t)
            self.sync_gaming_opacity()
            w._apply_theme_everywhere()
            if self.game_bar_widget is not None:
                self.game_bar_widget.set_game_context(False, "")
            if w._state in ("compact", "orb"):
                w._position_window_for_state(w._state, snap_rect=True)
            w._update_pulse_rate()
        self.sync_gamer_isolation(force_trim=active_bool)
        w.update()

    def sync_gamer_isolation(self, force_trim: bool = False, defer_trim: bool = False) -> None:
        """Aísla y recorta memoria al entrar en Modo Gamer; restaura servicios en escritorio."""
        w = self._win
        in_real_game = bool(self.gaming_mode_active or self.paused_for_game)
        want = bool(
            in_real_game
            or self.gamer_hub_mode
            or w._state == "game_bar"
        )

        def _do_trim() -> None:
            if not w._shutdown_done:
                w.telemetry.trim_memory()

        if want and not self.gamer_isolated:
            self.gamer_isolated = True
            w._active_download = None
            w._destroy_full_hub()
            w._destroy_minimal_hub()
            w._destroy_quick_ask_widget()
            w._compact_pulse_timer.stop()
            w._snow_timer.stop()
            w._hover_timer.stop()
            w._leave_watch_timer.stop()
            w._telemetry_timer.stop()
            w._minute_timer.stop()
            w._recent_clip_timer.stop()
            w._hover_glow_anim.stop()
            w._aura_anim.stop()
            w._aura_mix_anim.stop()
            w._glass.set_hover_glow(0.0)
            w._glass.clear()
            w.notifications.set_game_suspended(in_real_game)
            w.otp_reader.set_suspended(in_real_game)
            w.download_monitor.set_game_suspended(True)
            w.clipboard.set_suspended(True)
            w.context_service.set_suspended(True)
            w.app_launch.set_suspended(in_real_game)
            w.audio_meter.release()
            if defer_trim:
                QTimer.singleShot(320, self, _do_trim)
            else:
                w.telemetry.trim_memory()
        elif not want and self.gamer_isolated:
            self.gamer_isolated = False
            w._glass.set_album_aura(w._aura_to_p, w._aura_to_s, w._aura_wash, tertiary=w._aura_to_t)
            w.notifications.set_game_suspended(False)
            w.otp_reader.set_suspended(False)
            w.download_monitor.set_game_suspended(False)
            w.clipboard.set_suspended(not w._modules.get("clipboard", True))
            w.context_service.set_suspended(False)
            w.app_launch.set_suspended(False)
            w._schedule_next_minute_tick()
            w._update_pulse_rate()
        elif want and force_trim:
            w.notifications.set_game_suspended(in_real_game)
            w.otp_reader.set_suspended(in_real_game)
            w.app_launch.set_suspended(in_real_game)
            if defer_trim:
                QTimer.singleShot(320, self, _do_trim)
            else:
                w.telemetry.trim_memory()

    # ── Perf Overlay y Game Bar ───────────────────────────────────────────────
    def toggle_perf_overlay(self) -> None:
        """Alterna la píldora ultracompacta de temperaturas/rendimiento (Ctrl+Alt+O)."""
        w = self._win
        self.perf_overlay_enabled = not self.perf_overlay_enabled
        if self.perf_overlay_enabled:
            if self.perf_overlay is None:
                self.perf_overlay = PerfOverlayWindow()
            metrics = w.vram_guard.read_metrics()
            self.perf_overlay.update_metrics(metrics)
            self.perf_overlay.show()
            self.perf_overlay.reposition()
            w.vram_guard.set_live_hud(True)
        else:
            ov = self.perf_overlay
            self.perf_overlay = None
            if ov is not None:
                try:
                    ov.hide()
                    ov.close()
                    ov.deleteLater()
                except Exception:
                    pass
            w.vram_guard.set_live_hud(w._state == "game_bar")
        if self.game_bar_widget is not None:
            self.game_bar_widget.set_perf_overlay_active(self.perf_overlay_enabled)

    def toggle_game_bar(self) -> None:
        if self._win._state == "game_bar":
            self.collapse_game_bar()
        else:
            self.open_game_bar(force_over_game=True)

    def open_game_bar(self, force_over_game: bool = False) -> None:
        w = self._win
        if self.paused_for_game:
            if not force_over_game:
                return
            self.game_bar_over_paused_game = True
            w.show()
        w._reset_transient_overlay_state(
            clear_toast_text=False,
            stop_hover_and_leave=True,
            reset_outside_ticks=False,
        )

        for child in (w._hub_container, w._minimal_hub, w._quick_ask_widget, self.vram_alert_widget):
            if child is not None:
                child.setVisible(False)
                child.setGraphicsEffect(None)

        created_gb = self.game_bar_widget is None
        gb = self.ensure_game_bar_widget()
        if not created_gb:
            oled_t = w._oled_gaming_theme()
            gb.setStyleSheet(build_stylesheet(oled_t, w._font_scale))
            gb.set_games(w.game_library.get_top_games(limit=8))
            gb.apply_theme(oled_t)
            gb.set_game_context(self.gaming_mode_active, self.active_game_name)
            gb.set_display_profiles(
                w.display_audio.list_profile_entries(),
                w.display_audio.detect_active_profile(),
            )
            gb.set_hdr_monitors(w.display_audio.list_monitors_hdr())
            gb.update_media(w.media.snapshot, w.media.artwork, oled_t)
            self._sync_discord_to_game_bar()
            if self.last_batteries:
                gb.update_batteries(self.last_batteries)
        gb.switch_tab("perf")
        gb.update_metrics(w.vram_guard.read_metrics())
        if not self.last_batteries:
            w.gamepad_monitor.request_audio_battery_async()
        w.vram_guard.set_live_hud(True)

        hwnd_rect, target_pill = w._window_geometry_for_state("game_bar")
        start_rect = QRectF(w._current_rect) if w._current_rect.width() > 0 else QRectF(target_pill)
        w._morph_anim.stop()
        w._state = "game_bar"
        w._morph_kind = "game_bar"
        w._raw_morph_progress = 0.0
        w._overlap_fade_started = False
        gb.setVisible(False)
        w._pill_clip_host.hide()
        w._capture_expand_snapshot(gb, target_pill)

        w._atomic_set_geometry(hwnd_rect, start_rect, start_rect, target_pill)
        w.gamepad_monitor.set_navigation_mode(True)
        self.sync_gaming_opacity()
        self.sync_gamer_isolation(force_trim=True, defer_trim=True)
        w._update_snow_state()
        w._update_pulse_rate()
        w._start_morph(255, QEasingCurve.Type.Linear)
        w.gamepad_monitor.trigger_haptic("open")
        w.activateWindow()

    def collapse_game_bar(self) -> None:
        w = self._win
        if w._shutdown_done:
            return
        if w._state == "game_bar":
            w.gamepad_monitor.trigger_haptic("close")
            w.collapse()

    # ── Mando, Bluetooth y navegación ─────────────────────────────────────────
    def on_batteries_updated(self, payload: dict) -> None:
        self.last_batteries = dict(payload or {})
        if self.game_bar_widget is not None:
            self.game_bar_widget.update_batteries(self.last_batteries)

    def on_gamepad_right_stick(self, dx: float, dy: float) -> None:
        if self._win._state == "game_bar" and self.game_bar_widget is not None:
            self.game_bar_widget.scroll_by_right_stick(dx, dy)

    def on_dpad_action(self, action: str) -> None:
        w = self._win
        act = (action or "").strip().lower()
        if w._state == "game_bar" and self.game_bar_widget is not None:
            if act in ("tab_prev", "tab_next"):
                w.gamepad_monitor.trigger_haptic("tab")
            elif act in ("up", "down", "left", "right"):
                w.gamepad_monitor.trigger_haptic("nav")
            elif act == "confirm":
                w.gamepad_monitor.trigger_haptic("confirm")
            elif act == "back":
                w.gamepad_monitor.trigger_haptic("close")
            self.game_bar_widget.navigate(action)
        elif w._state == "vram_alert":
            if act == "confirm":
                w.gamepad_monitor.trigger_haptic("confirm")
                self.close_alert_bottleneck_process()
            elif act == "back":
                w.gamepad_monitor.trigger_haptic("close")
                self.dismiss_vram_alert()

    def switch_to_desktop_mode(self) -> None:
        """Sale del Modo Gamer hacia el hub de escritorio incluso con controles conectados."""
        w = self._win
        self.gamer_hub_mode = False
        self.manual_desktop_override = True
        self.game_bar_over_paused_game = False
        if w._state == "game_bar":
            w._morph_anim.stop()
            w.gamepad_monitor.set_navigation_mode(False)
            if self.game_bar_widget is not None:
                self.game_bar_widget.setVisible(False)
                self.game_bar_widget.setGraphicsEffect(None)
        if self.paused_for_game:
            self.sync_gamer_isolation()
            w.hide()
            return
        w._suppress_auto_collapse = True
        try:
            w.expand("home")
            self.sync_gamer_isolation()
            self.update_gamer_return_visibility()
        finally:
            QTimer.singleShot(80, self, lambda: setattr(w, "_suppress_auto_collapse", False))

    def return_to_gamer_mode(self) -> None:
        self.manual_desktop_override = False
        self.gamer_hub_mode = True
        self.update_gamer_return_visibility()
        self.open_game_bar()
        self.sync_gamer_isolation(force_trim=True)

    def update_gamer_return_visibility(self) -> None:
        w = self._win
        if w._hub_container is not None and getattr(w, "btn_gamer_return", None) is not None:
            w.btn_gamer_return.setVisible(self.connected_controller_count > 0)

    def on_controller_changed(self, label: str) -> None:
        clean = (label or "").strip()
        if clean:
            self.on_controller_event("connected", clean, max(1, self.connected_controller_count))
        else:
            self.on_controller_event("disconnected", "Control", 0)

    def fire_pending_phase_toast(self) -> None:
        payload = self.pending_phase_toast
        self.pending_phase_toast = None
        if payload is not None:
            title, sub, dur, cat, badge = payload
            self._win.show_toast(title, sub, duration_ms=dur, category=cat, badge_text=badge)

    def on_controller_event(self, event_type: str, label: str, count: int) -> None:
        w = self._win
        clean = (label or "").strip() or "Control"
        ev = (event_type or "").strip().lower()
        self.toast_phase_timer.stop()
        self.pending_phase_toast = None

        if ev == "connected":
            self.connected_controller_count = max(1, int(count))
            self.manual_desktop_override = False
            self.gamer_hub_mode = True
            w._destroy_full_hub()
            w._destroy_minimal_hub()
            w.telemetry.trim_memory()
            self.update_gamer_return_visibility()

            w.notifications.push_notification(
                "Gamer Mode",
                clean,
                "Entrando a modo gamer",
                category="gamepad",
                trigger_toast=False,
            )
            w.show_toast(
                clean,
                "Control conectado",
                duration_ms=1900,
                category="gamepad",
                badge_text="PAD",
            )
            sub_phase = (
                f"{clean} • {self.connected_controller_count} controles"
                if self.connected_controller_count > 1
                else f"{clean} listo"
            )
            self.pending_phase_toast = (
                "Entrando a modo gamer",
                sub_phase,
                1800,
                "gamepad",
                "GAMER",
            )
            self.toast_phase_timer.start(1800)
            self.sync_gamer_isolation(force_trim=True)
        else:
            self.connected_controller_count = max(0, int(count))
            self.update_gamer_return_visibility()
            if self.connected_controller_count == 0:
                self.gamer_hub_mode = False
                self.manual_desktop_override = False
                self.sync_gamer_isolation()
                if isinstance(self.last_batteries, dict):
                    self.last_batteries["controllers"] = []
                    self.last_batteries["controller"] = None
                else:
                    self.last_batteries = {"controllers": [], "controller": None}
                if self.game_bar_widget is not None:
                    self.game_bar_widget.update_batteries(self.last_batteries)
                if w._state == "game_bar":
                    self.collapse_game_bar()
                w.notifications.push_notification(
                    "Gamer Mode",
                    "Saliendo de modo gamer",
                    "Controles desconectados • Modo escritorio",
                    category="gamepad",
                    trigger_toast=False,
                )
                w.show_toast(
                    "Saliendo de modo gamer",
                    "Controles desconectados • Modo escritorio",
                    duration_ms=2600,
                    category="gamepad",
                    badge_text="OFF",
                )
            else:
                w.show_toast(
                    f"{clean} desconectado",
                    f"{self.connected_controller_count} control(es) activo(s)",
                    duration_ms=2200,
                    category="gamepad",
                    badge_text="PAD",
                )

    def on_bluetooth_device_changed(self, connected: bool, dev: dict) -> None:
        w = self._win
        info = dict(dev or {})
        name = str(info.get("name") or "Dispositivo Bluetooth")
        pct = info.get("percent")
        if connected:
            badge = f"{int(pct)}%" if pct is not None else "BT ON"
            subtitle = (
                f"Conectado por Bluetooth • Batería {int(pct)}%"
                if pct is not None
                else "Conectado por Bluetooth"
            )
            w.notifications.push_notification(
                "Bluetooth",
                name,
                subtitle,
                category="bluetooth",
                trigger_toast=False,
            )
            w.show_toast(
                name,
                subtitle,
                duration_ms=3400,
                category="bluetooth",
                badge_text=badge,
            )
        else:
            w.notifications.push_notification(
                "Bluetooth",
                f"{name} desconectado",
                "",
                category="bluetooth",
                trigger_toast=False,
            )
            w.show_toast(
                name,
                "Desconectado",
                duration_ms=2600,
                category="bluetooth",
                badge_text="BT OFF",
            )
        if self.game_bar_widget is not None:
            self.game_bar_widget.update_batteries(w.gamepad_monitor.get_batteries())

    # ── Perfiles de pantalla y HDR ────────────────────────────────────────────
    def switch_display_profile(self, profile_key: str) -> None:
        w = self._win
        if not w._modules.get("monitors", True):
            w.show_toast(
                "Monitores desactivado",
                "Activa el módulo en Ajustes",
                duration_ms=2800,
                category="warning",
                badge_text="OFF",
            )
            return
        if self.game_bar_widget is not None:
            self.game_bar_widget.set_display_switching(True)
        w.display_audio.switch_profile(profile_key)

    def switch_display_profile_slot(self, slot_idx: int) -> None:
        w = self._win
        if not w._modules.get("monitors", True):
            w.show_toast(
                "Monitores desactivado",
                "Activa el módulo en Ajustes",
                duration_ms=2800,
                category="warning",
                badge_text="OFF",
            )
            return
        entry = w.display_audio.get_profile_by_slot(slot_idx)
        if entry is None:
            w.show_toast(
                f"Atajo {slot_idx + 1} vacío",
                "Guarda un perfil en Configuración → Pantallas",
                duration_ms=2800,
                category="display",
                badge_text=f"#{slot_idx + 1}",
            )
            return
        self.switch_display_profile(str(entry["id"]))

    def quick_capture_display_profile(self) -> None:
        w = self._win
        n = len(w.display_audio.list_profile_entries()) + 1
        entry = w.display_audio.capture_profile(f"Perfil {n}")
        w.show_toast(
            "Perfil guardado",
            str(entry.get("name") or f"Perfil {n}"),
            duration_ms=2600,
            category="display",
            badge_text="OK",
        )

    def open_display_settings(self) -> None:
        win = self._win.open_settings_window(open_integrations=False)
        if win is not None:
            win.settings_tab.open_displays()

    def on_display_profiles_changed(self) -> None:
        w = self._win
        if self.game_bar_widget is not None:
            self.game_bar_widget.set_display_profiles(
                w.display_audio.list_profile_entries(),
                w.display_audio.detect_active_profile(),
            )
        if w._settings_window is not None:
            w._settings_window.settings_tab.refresh_display_profiles()

    def toggle_monitor_hdr(self, target_id: Optional[int] = None) -> None:
        w = self._win
        if not w._modules.get("monitors", True):
            w.show_toast(
                "Monitores desactivado",
                "Activa el módulo en Ajustes",
                duration_ms=2600,
                category="warning",
                badge_text="OFF",
            )
            return
        ok, msg, new_state = w.display_audio.toggle_monitor_hdr(target_id)
        w.gamepad_monitor.trigger_haptic("toggle")
        if self.game_bar_widget is not None:
            self.game_bar_widget.set_hdr_monitors(w.display_audio.list_monitors_hdr())
            self.game_bar_widget.set_status_text(msg)
        if w._state not in ("game_bar", "vram_alert") and not self.gaming_mode_active:
            w.show_toast(
                "HDR Activado" if (ok and new_state) else ("HDR Desactivado" if ok else "HDR"),
                msg,
                duration_ms=2600,
                category="display" if ok else "warning",
                badge_text="HDR",
            )

    def on_display_profile_switched(self, ok: bool, info: str) -> None:
        w = self._win
        QTimer.singleShot(400, self, self.refresh_oled_monitor_state)
        if self.game_bar_widget is not None:
            self.game_bar_widget.set_display_feedback(ok, info)
            if ok:
                self.game_bar_widget.set_active_display_profile(w.display_audio.detect_active_profile())
                self.game_bar_widget.set_hdr_monitors(w.display_audio.list_monitors_hdr())
        if w._state not in ("game_bar", "vram_alert") and not self.gaming_mode_active:
            cat = "display" if ok else "alert"
            badge = "OK" if ok else "ERR"
            sub = w.display_audio.profile_label(info) if ok else info
            w.show_toast(
                "Pantalla y Audio" if ok else "Error de Perfil",
                sub,
                duration_ms=2800,
                category=cat,
                badge_text=badge,
            )

    # ── VRAM Guard y Playnite ─────────────────────────────────────────────────
    def on_vram_metrics_updated(self, metrics: dict) -> None:
        if self._win._state == "game_bar" and self.game_bar_widget is not None:
            self.game_bar_widget.update_metrics(metrics)
        if self.perf_overlay is not None and self.perf_overlay_enabled:
            self.perf_overlay.update_metrics(metrics)

    def on_open_playnite(self) -> None:
        ok, msg = launch_or_focus_playnite()
        if self.game_bar_widget is not None:
            self.game_bar_widget.set_status_text(msg)
        if ok:
            QTimer.singleShot(280, self, self.collapse_game_bar)

    def on_resource_alert(self, payload: dict) -> None:
        w = self._win
        if self.paused_for_game or w._state == "game_bar":
            return
        self.active_vram_alert = dict(payload or {})
        w._hover_timer.stop()
        w._leave_watch_timer.stop()
        w._toast_timer.stop()
        w._stop_active_fade()
        w._compact_resizing = False
        w._collapse_snapshot = None
        w._collapse_snapshot_rect = QRectF()

        for child in (w._hub_container, w._minimal_hub, w._quick_ask_widget, self.game_bar_widget):
            if child is not None:
                child.setVisible(False)
                child.setGraphicsEffect(None)

        va = self.ensure_vram_alert_widget()
        oled_t = w._oled_gaming_theme()
        va.setStyleSheet(build_stylesheet(oled_t, w._font_scale))
        va.apply_theme(oled_t)
        va.set_alert(self.active_vram_alert)

        hwnd_rect, target_pill = w._window_geometry_for_state("vram_alert")
        start_rect = QRectF(w._current_rect) if w._current_rect.width() > 0 else QRectF(target_pill)
        w._morph_anim.stop()
        w._state = "vram_alert"
        w._morph_kind = "vram_alert"
        w._raw_morph_progress = 0.0
        w._overlap_fade_started = False
        va.setVisible(False)
        w._pill_clip_host.hide()
        w._capture_expand_snapshot(va, target_pill)

        w._atomic_set_geometry(hwnd_rect, start_rect, start_rect, target_pill)
        w.gamepad_monitor.set_navigation_mode(True)
        self.sync_gaming_opacity()
        self.sync_gamer_isolation(force_trim=True)
        w._start_morph(ANIM_EXPAND_MS, QEasingCurve.Type.OutCubic)
        w.gamepad_monitor.trigger_haptic("alert")
        self.vram_alert_timer.start(VRAM_ALERT_DURATION_MS)

    def close_alert_bottleneck_process(self) -> None:
        payload = self.active_vram_alert or {}
        top = payload.get("top_process") if isinstance(payload, dict) else None
        if not isinstance(top, dict) or not top.get("pid"):
            self.dismiss_vram_alert()
            return
        pid = int(top["pid"])
        name = str(top.get("name") or "")
        ok, msg = close_process_cleanly(pid, expected_exe_name=name)
        if self.vram_alert_widget is not None:
            self.vram_alert_widget.set_status(msg)
        self.vram_alert_timer.start(900 if ok else 2000)

    def dismiss_vram_alert(self) -> None:
        self.vram_alert_timer.stop()
        self.active_vram_alert = None
        if self._win._state == "vram_alert":
            self._win.collapse()

    # ── Ciclo de vida ─────────────────────────────────────────────────────────
    def shutdown(self) -> None:
        for timer in (
            self.launcher_close_timer,
            self.toast_phase_timer,
            self.pixel_shift_timer,
            self.vram_alert_timer,
        ):
            try:
                timer.stop()
            except Exception as exc:
                log.warning("Error deteniendo timer gaming: %s", exc)
        for fn_name, fn in (
            ("destroy_game_bar", self.destroy_game_bar_widget),
            ("destroy_vram_alert", self.destroy_vram_alert_widget),
        ):
            try:
                fn()
            except Exception as exc:
                log.warning("Error en '%s': %s", fn_name, exc)
        if self.perf_overlay is not None:
            ov = self.perf_overlay
            self.perf_overlay = None
            try:
                ov.hide()
                ov.close()
                ov.deleteLater()
            except Exception as exc:
                log.warning("Error cerrando perf_overlay: %s", exc)
