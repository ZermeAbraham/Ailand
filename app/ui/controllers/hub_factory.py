"""Factoría perezosa y ciclo de vida de los hubs (Completo, Minimalista, Quick Ask) y pestañas."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from app.services.media_service import MediaService
from app.ui.motion import SlidingNavCapsule

if TYPE_CHECKING:
    from app.ui.island_window import IslandWindow
    from app.ui.quick_ask_widget import QuickAskWidget


class HubFactory:
    """Construye, sincroniza y destruye de forma perezosa los contenedores UI de IslandWindow."""

    def __init__(self, window: IslandWindow) -> None:
        self._win = window

    def ensure_full_hub(self) -> QWidget:
        w = self._win
        if w._hub_container is not None:
            return w._hub_container

        w._hub_container = QWidget(w._pill_clip_host)
        w._hub_container.hide()
        hub_lay = QVBoxLayout(w._hub_container)
        hub_lay.setContentsMargins(16, 12, 16, 14)
        hub_lay.setSpacing(10)

        nav_row = QHBoxLayout()
        nav_row.setSpacing(4)

        w.brand_dot = QFrame(w._hub_container)
        w.brand_dot.setFixedSize(0, 0)
        w.brand_dot.setVisible(False)

        w.nav_capsule = SlidingNavCapsule(w._hub_container)
        w.nav_capsule.installEventFilter(w)
        cap_lay = QHBoxLayout(w.nav_capsule)
        cap_lay.setContentsMargins(3, 3, 3, 3)
        cap_lay.setSpacing(2)

        w._nav_buttons.clear()
        tabs_meta = [
            ("home", "Inicio"),
            ("music", "Música"),
            ("todos", "Tareas"),
            ("weather", "Clima"),
            ("pomodoro", "Foco"),
            ("clipboard", "Clip"),
            ("gemini", "Gemini"),
            ("shelf", "Estante"),
        ]
        for tid, label in tabs_meta:
            btn = QPushButton(label, w.nav_capsule)
            btn.setObjectName("NavBtn")
            btn.setProperty("active", tid == w._current_tab_id)
            w._nav_buttons[tid] = btn
            cap_lay.addWidget(btn)
            if tid in w._modules:
                btn.setVisible(w._modules[tid])
            btn.clicked.connect(lambda _=False, t=tid: w.switch_tab(t))
        w.nav_capsule.set_active_button(w._nav_buttons.get(w._current_tab_id), animate=False)

        nav_row.addWidget(w.nav_capsule, 1)

        w.btn_minimal = QPushButton(w._hub_container)
        w.btn_minimal.setObjectName("GhostBtn")
        w.btn_minimal.setFixedSize(26, 26)
        w.btn_minimal.setToolTip("Cambiar a Interfaz Minimalista (Ctrl+Alt+V)")
        w.btn_minimal.clicked.connect(w.toggle_ui_mode)

        w.btn_orb = QPushButton(w._hub_container)
        w.btn_orb.setObjectName("GhostBtn")
        w.btn_orb.setFixedSize(26, 26)
        w.btn_orb.setToolTip("Modo Bolita (Ctrl+Alt+S)")
        w.btn_orb.clicked.connect(w.enter_orb_mode)

        w.btn_settings = QPushButton(w._hub_container)
        w.btn_settings.setObjectName("GhostBtn")
        w.btn_settings.setFixedSize(26, 26)
        w.btn_settings.setToolTip("Abrir Configuración (app aparte)")
        w.btn_settings.clicked.connect(lambda: w.open_settings_window(False))

        w.btn_notifs = QPushButton(w._hub_container)
        w.btn_notifs.setObjectName("GhostBtn")
        w.btn_notifs.setFixedSize(26, 26)
        w.btn_notifs.setToolTip("Notificaciones en tiempo real")
        w.btn_notifs.clicked.connect(lambda: w.switch_tab("notifications"))

        w.btn_pin = QPushButton(w._hub_container)
        w.btn_pin.setObjectName("GhostBtn")
        w.btn_pin.setFixedSize(26, 26)
        w.btn_pin.setToolTip("Fijar abierta (desactiva cierre al salir el cursor)")
        w.btn_pin.clicked.connect(w._toggle_pin_open)

        w.btn_gamer_return = QPushButton(w._hub_container)
        w.btn_gamer_return.setObjectName("GhostBtn")
        w.btn_gamer_return.setFixedSize(26, 26)
        w.btn_gamer_return.setToolTip("Volver a Modo Gamer")
        w.btn_gamer_return.clicked.connect(w._return_to_gamer_mode)

        w.btn_collapse = QPushButton(w._hub_container)
        w.btn_collapse.setObjectName("GhostBtn")
        w.btn_collapse.setFixedSize(26, 26)
        w.btn_collapse.setToolTip("Contraer isla")
        w.btn_collapse.clicked.connect(w.collapse)

        for b in (
            w.btn_gamer_return,
            w.btn_minimal,
            w.btn_orb,
            w.btn_settings,
            w.btn_notifs,
            w.btn_pin,
            w.btn_collapse,
        ):
            nav_row.addWidget(b)
        w.btn_gamer_return.setVisible(w._connected_controller_count > 0)
        hub_lay.addLayout(nav_row)

        w.stack = QStackedWidget(w._hub_container)
        from app.ui.home_tab import HomeTab
        from app.ui.music_tab import MusicTab
        from app.ui.pomodoro_tab import PomodoroTab
        from app.ui.todos_tab import TodosTab

        w.home_tab = HomeTab(
            converter=w.converter,
            on_switch_tab=w.switch_tab,
            on_play_pause=w.media.toggle_play_pause,
            on_prev=w.media.prev_track,
            on_next=w.media.next_track,
            on_toggle_pomo=w.pomodoro.toggle_start_pause,
            on_snip_region=w.screenshot.capture_region,
            on_quick_ask_submit=w._ask_gemini_from_home,
            on_toast=w.show_toast,
            on_copy_recent_clip=w._copy_recent_clip,
            on_dismiss_recent_clip=w._dismiss_recent_clip,
            on_clip_to_shelf=w._send_recent_clip_to_shelf,
            on_focus_media_app=w.focus_media_app,
            parent=w.stack,
        )
        w.home_tab.set_modules_state(
            gemini=w._modules["gemini"],
            pomodoro=w._modules["pomodoro"],
            shelf=w._modules["shelf"],
            weather=w._modules["weather"],
        )
        w.home_tab.set_diagnostics_visible(w._show_home_diagnostics)
        w.music_tab = MusicTab(
            on_play_pause=w.media.toggle_play_pause,
            on_prev=w.media.prev_track,
            on_next=w.media.next_track,
            on_seek=w.media.seek_ms,
            on_volume_action=MediaService.system_volume,
            on_offset_delta=w._adjust_lyrics_offset,
            on_import_lrc=w._import_lrc_for_current,
            on_dialog_state=w._set_suppress_collapse,
            on_toggle_lyrics=w.set_show_lyrics,
            show_lyrics=w._show_lyrics,
            on_focus_media_app=w.focus_media_app,
            on_refetch_lyrics=w._refetch_current_lyrics,
            on_reset_offset=w._reset_lyrics_offset,
            on_copy_lyrics=w._on_copy_lyrics,
            on_select_session=w._select_media_session,
            parent=w.stack,
        )
        w.music_tab.set_available_sessions(w.media.available_sessions)
        w.todos_tab = TodosTab(
            w.storage,
            on_changed=w._refresh_todos_widgets,
            on_focus_pomodoro=w.focus_todo_in_pomodoro,
            defer_initial_refresh=True,
            parent=w.stack,
        )
        w.pomodoro_tab = PomodoroTab(w.pomodoro, w.storage, parent=w.stack)

        w._tabs.clear()
        w._tab_indices.clear()
        for tid, widget in (
            ("home", w.home_tab),
            ("music", w.music_tab),
            ("todos", w.todos_tab),
            ("pomodoro", w.pomodoro_tab),
        ):
            w._tabs[tid] = widget
            w._tab_indices[tid] = w.stack.addWidget(widget)

        w._tab_factories = {
            "weather": self.make_weather_tab,
            "clipboard": self.make_clipboard_tab,
            "gemini": self.make_gemini_tab,
            "shelf": self.make_shelf_tab,
            "notifications": self.make_notifications_tab,
        }
        for tid in ("weather", "clipboard", "gemini", "shelf", "notifications"):
            ph = QWidget(w.stack)
            w._tab_indices[tid] = w.stack.addWidget(ph)

        hub_lay.addWidget(w.stack, 1)

        w._toast_banner = QLabel("", w._hub_container)
        w._toast_banner.setObjectName("Badge")
        w._toast_banner.setAlignment(Qt.AlignmentFlag.AlignCenter)
        w._toast_banner.setVisible(False)
        hub_lay.addWidget(w._toast_banner)

        return w._hub_container

    def destroy_full_hub(self) -> None:
        w = self._win
        if w._hub_container is None:
            return
        w._stop_active_fade()
        for tid, tab in list(w._tabs.items()):
            try:
                if tid == "weather":
                    w.weather.search_results_ready.disconnect(tab.show_search_results)
                    if hasattr(tab, "cleanup"):
                        tab.cleanup()
                elif tid == "gemini":
                    w.gemini.response_ready.disconnect(tab.on_response)
                    w.gemini.stream_chunk.disconnect(tab.on_stream_chunk)
                    w.gemini.error_occurred.disconnect(tab.on_error)
                    w.gemini.model_changed.disconnect(tab._on_model_synced)
                    if hasattr(tab, "cleanup"):
                        tab.cleanup()
                elif tid == "shelf":
                    w.shelf_ocr.shelf_changed.disconnect(tab.refresh)
                elif tid == "clipboard":
                    w.clipboard.suspended_changed.disconnect(tab.set_paused_state)
                    if hasattr(tab, "cleanup"):
                        tab.cleanup()
            except (RuntimeError, TypeError):
                pass
        w._hub_container.hide()
        if w.nav_capsule is not None:
            try:
                w.nav_capsule.removeEventFilter(w)
            except (RuntimeError, TypeError):
                pass
        if w.home_tab is not None and hasattr(w.home_tab, "cleanup"):
            w.home_tab.cleanup()
        if w.music_tab is not None and hasattr(w.music_tab, "cleanup"):
            w.music_tab.cleanup()
        if w.pomodoro_tab is not None and hasattr(w.pomodoro_tab, "cleanup"):
            w.pomodoro_tab.cleanup()
        if w.todos_tab is not None and hasattr(w.todos_tab, "cleanup"):
            w.todos_tab.cleanup()
        w._hub_container.setParent(None)
        w._hub_container.deleteLater()
        w._hub_container = None
        w.home_tab = None
        w.music_tab = None
        w.todos_tab = None
        w.pomodoro_tab = None
        w.stack = None
        w._toast_banner = None
        w.nav_capsule = None
        w.brand_dot = None
        w.btn_minimal = None
        w.btn_orb = None
        w.btn_settings = None
        w.btn_notifs = None
        w.btn_pin = None
        w.btn_gamer_return = None
        w.btn_collapse = None
        w._tabs.clear()
        w._tab_indices.clear()
        w._nav_buttons.clear()

    def ensure_minimal_hub(self):
        w = self._win
        if w._minimal_hub is not None:
            return w._minimal_hub
        from app.ui.minimal_hub import MinimalHubWidget

        w._minimal_hub = MinimalHubWidget(
            storage=w.storage,
            pomodoro=w.pomodoro,
            on_play_pause=w.media.toggle_play_pause,
            on_prev=w.media.prev_track,
            on_next=w.media.next_track,
            on_seek=w.media.seek_ms,
            on_open_quick_gemini=w.open_gemini_quick,
            on_snip_region=w.screenshot.capture_region,
            on_open_settings=lambda: w.open_settings_window(False),
            on_open_full_tab=w._open_full_tab_from_minimal,
            on_toggle_ui_mode=w.toggle_ui_mode,
            on_enter_orb=w.enter_orb_mode,
            on_changed_todos=w._refresh_todos_widgets,
            shelf_ocr=w.shelf_ocr,
            on_drag_state=w._set_outgoing_drag_state,
            on_copy_recent_clip=w._copy_recent_clip,
            on_dismiss_recent_clip=w._dismiss_recent_clip,
            on_clip_to_shelf=w._send_recent_clip_to_shelf,
            on_focus_media_app=w.focus_media_app,
            on_toast=w.show_toast,
            parent=w._pill_clip_host,
        )
        w._minimal_hub.hide()
        w._minimal_hub.nav_capsule.installEventFilter(w)
        w._minimal_hub.set_modules_state(
            gemini=w._modules["gemini"],
            pomodoro=w._modules["pomodoro"],
            shelf=w._modules["shelf"],
            weather=w._modules["weather"],
        )
        self.sync_minimal_hub_state()
        return w._minimal_hub

    def destroy_minimal_hub(self) -> None:
        w = self._win
        if w._minimal_hub is None:
            return
        try:
            if hasattr(w._minimal_hub, "nav_capsule"):
                w._minimal_hub.nav_capsule.removeEventFilter(w)
        except (RuntimeError, TypeError):
            pass
        if hasattr(w._minimal_hub, "cleanup"):
            w._minimal_hub.cleanup()
        w._minimal_hub.hide()
        w._minimal_hub.setParent(None)
        w._minimal_hub.deleteLater()
        w._minimal_hub = None

    def ensure_quick_ask_widget(self) -> QuickAskWidget:
        w = self._win
        if w._quick_ask_widget is not None:
            return w._quick_ask_widget
        from app.ui.quick_ask_widget import QuickAskWidget

        w._quick_ask_widget = QuickAskWidget(
            gemini=w.gemini,
            converter=w.converter,
            get_context_fn=w._build_gemini_context,
            on_open_full_chat=w._open_full_gemini_from_quick,
            on_close=w.collapse,
            on_toast=w.show_toast,
            gemini_enabled=w._modules["gemini"],
            on_open_settings=w._open_integrations_in_settings,
            local_search=w.local_search,
            parent=w._pill_clip_host,
        )
        w._quick_ask_widget.hide()
        w._quick_ask_widget.height_changed.connect(w._on_quick_ask_height_changed)
        w._quick_ask_widget.apply_theme(w._effective_theme(), w._font_scale)
        return w._quick_ask_widget

    def destroy_quick_ask_widget(self, force: bool = False) -> None:
        w = self._win
        qa = w._quick_ask_widget
        if qa is None or (not force and getattr(qa, "_is_loading", False)):
            return
        if hasattr(qa, "cleanup"):
            qa.cleanup()
        try:
            qa.height_changed.disconnect(w._on_quick_ask_height_changed)
        except (RuntimeError, TypeError):
            pass
        qa.hide()
        qa.setParent(None)
        qa.deleteLater()
        w._quick_ask_widget = None

    def release_idle_secondary_tabs(self) -> None:
        w = self._win
        if w._hub_container is None or w.stack is None:
            return
        for tid in ("weather", "clipboard", "gemini", "shelf", "notifications"):
            tab = w._tabs.get(tid)
            if tab is None:
                continue
            if tid == "gemini" and getattr(tab, "_loading_bubble", None) is not None:
                continue
            try:
                if tid == "weather":
                    w.weather.search_results_ready.disconnect(tab.show_search_results)
                    if hasattr(tab, "cleanup"):
                        tab.cleanup()
                elif tid == "gemini":
                    w.gemini.response_ready.disconnect(tab.on_response)
                    w.gemini.stream_chunk.disconnect(tab.on_stream_chunk)
                    w.gemini.error_occurred.disconnect(tab.on_error)
                    w.gemini.model_changed.disconnect(tab._on_model_synced)
                    if hasattr(tab, "cleanup"):
                        tab.cleanup()
                elif tid == "shelf":
                    w.shelf_ocr.shelf_changed.disconnect(tab.refresh)
                elif tid == "clipboard":
                    w.clipboard.suspended_changed.disconnect(tab.set_paused_state)
                    if hasattr(tab, "cleanup"):
                        tab.cleanup()
            except (RuntimeError, TypeError):
                pass
            idx = w._tab_indices[tid]
            w.stack.removeWidget(tab)
            tab.hide()
            tab.setParent(None)
            tab.deleteLater()
            w.stack.insertWidget(idx, QWidget(w.stack))
            del w._tabs[tid]

    def sync_full_hub_state(self) -> None:
        w = self._win
        if w._hub_container is None:
            return
        w._apply_theme_everywhere()
        w._refresh_todos_widgets()
        w._on_clipboard_changed()
        w.home_tab.set_recent_clip(w._recent_clip, animate=False)
        snap = w.media.snapshot
        w.home_tab.update_position(snap.position_ms, snap.duration_ms)
        w.music_tab.update_position(snap.position_ms, snap.duration_ms)
        w.music_tab.set_lyrics_visible(w._show_lyrics)
        w.music_tab.set_available_sessions(w.media.available_sessions)
        if w._active_lyrics:
            w.music_tab.update_lyrics_view(
                w._active_lyrics,
                w._active_plain_lyrics,
                w._lyrics_offset_ms,
                "Sincronizada",
            )
            w._sync_active_lyric_line(snap.position_ms)

    def sync_minimal_hub_state(self) -> None:
        w = self._win
        if w._minimal_hub is None:
            return
        mt = w._media_theme() if w._aura_enabled() else w._theme
        p_col, s_col = w._glass.aura_colors()
        w._minimal_hub.set_aura_colors(p_col, s_col)
        w._minimal_hub.apply_theme(mt, pinned=w._pinned_open, font_scale=w._font_scale)
        w._minimal_hub.update_media(w.media.snapshot, w.media.artwork, w._active_lyric_line, mt)
        w._minimal_hub.update_position(w.media.snapshot.position_ms, w.media.snapshot.duration_ms)
        if w.weather.current_weather:
            w._minimal_hub.update_weather(w.weather.current_weather, mt)
        w._minimal_hub.update_notifications_count(w.notifications.unread_count)
        w._minimal_hub.update_pomodoro(w.pomodoro.remaining_sec, w.pomodoro.is_running)
        w._minimal_hub.update_todos_summary()
        w._minimal_hub.refresh_shelf()
        w._minimal_hub.set_recent_clip(w._recent_clip, animate=False)

    def active_hub_widget(self) -> Optional[QWidget]:
        w = self._win
        if w._state == "quick_ask":
            return w._quick_ask_widget
        if w._state == "game_bar":
            return w._game_bar_widget
        return w._minimal_hub if w._ui_mode == "minimal" else w._hub_container

    def make_weather_tab(self) -> QWidget:
        from app.ui.weather_tab import WeatherTab

        w = self._win
        tab = WeatherTab(w.weather)
        w.weather.search_results_ready.connect(tab.show_search_results)
        if w.weather.current_weather:
            tab.update_weather(w.weather.current_weather)
        return tab

    def make_clipboard_tab(self) -> QWidget:
        from app.ui.clipboard_tab import ClipboardTab

        w = self._win
        tab = ClipboardTab(
            w.clipboard,
            w.screenshot,
            on_snip_region=w.screenshot.capture_region,
            on_snip_full=w.screenshot.capture_fullscreen,
            on_toast=w.show_toast,
            on_dialog_state=w._set_suppress_collapse,
            on_drag_state=w._set_outgoing_drag_state,
            on_edit_image=w.open_screenshot_editor,
            on_preview_image=w.open_image_preview,
            on_snip_full_all=lambda: w.screenshot.capture_fullscreen(all_monitors=True),
            on_send_to_shelf=w._send_clipboard_item_to_shelf,
            on_send_to_gemini=w._send_clipboard_item_to_gemini,
            on_snip_ocr=w.capture_region_for_ocr,
            on_extract_text_path=w.extract_text_from_image_path,
        )
        w.clipboard.suspended_changed.connect(tab.set_paused_state)
        w._clipboard_dirty = False
        return tab

    def make_gemini_tab(self) -> QWidget:
        from app.ui.gemini_tab import GeminiTab

        w = self._win
        tab = GeminiTab(
            w.gemini,
            w.converter,
            get_context_fn=w._build_gemini_context,
            on_open_settings=w._open_integrations_in_settings,
            on_toast=w.show_toast,
        )
        w.gemini.response_ready.connect(tab.on_response)
        w.gemini.stream_chunk.connect(tab.on_stream_chunk)
        w.gemini.error_occurred.connect(tab.on_error)
        return tab

    def make_shelf_tab(self) -> QWidget:
        from app.ui.shelf_tab import ShelfTab

        w = self._win
        tab = ShelfTab(
            w.shelf_ocr,
            on_toast=w.show_toast,
            on_drag_state=w._set_outgoing_drag_state,
            on_edit_image=w.open_screenshot_editor,
            on_stamp_copy=w.contextual._stamp_own_copy,
            on_extract_text_path=w.extract_text_from_image_path,
        )
        w.shelf_ocr.shelf_changed.connect(tab.refresh)
        tab.refresh()
        return tab

    def make_notifications_tab(self) -> QWidget:
        from app.ui.notifications_tab import NotificationsTab

        w = self._win
        tab = NotificationsTab(
            w.notifications,
            on_open_integrations=w._open_integrations_in_settings,
        )
        tab.set_listener_status(*w._last_listener_status)
        tab.refresh()
        return tab

    def ensure_tab(self, tid: str) -> QWidget:
        w = self._win
        self.ensure_full_hub()
        if tid in w._tabs:
            return w._tabs[tid]
        factory = w._tab_factories[tid]
        real = factory()
        idx = w._tab_indices[tid]
        ph = w.stack.widget(idx)
        w.stack.removeWidget(ph)
        ph.deleteLater()
        w.stack.insertWidget(idx, real)
        w._tabs[tid] = real
        if tid == "settings":
            real.apply_theme(w._theme, w._theme_id)
        else:
            real.apply_theme(w._theme)
        return real

    def build_settings_window_kwargs(self) -> dict[str, Any]:
        w = self._win
        return {
            "gemini": w.gemini,
            "current_theme_id": w._theme_id,
            "theme": w._theme,
            "font_scale": w._font_scale,
            "ui_mode": w._ui_mode,
            "font_scale_key": w._font_scale_key,
            "is_notch_mode": w._is_notch_mode,
            "hover_to_open": w._hover_to_open,
            "auto_close_on_leave": w._auto_close_on_leave,
            "glass_opacity": w._glass_opacity,
            "show_lyrics": w._show_lyrics,
            "audio_reactive_waves": w._audio_reactive_waves,
            "fullscreen_behavior": w._fullscreen_behavior,
            "game_mode_action": w._game_mode_action,
            "clipboard_limits": w.clipboard.get_limits(),
            "modules_state": dict(w._modules),
            "on_theme_selected": w.set_theme,
            "on_ui_mode": w.set_ui_mode,
            "on_font_scale": w.set_font_scale,
            "on_notch_mode": w.set_notch_mode,
            "on_hover_mode": w.set_hover_to_open,
            "on_leave_close_mode": w.set_auto_close_on_leave,
            "on_glass_opacity": w.set_glass_opacity,
            "on_show_lyrics": w.set_show_lyrics,
            "on_audio_waves": w.set_audio_reactive_waves,
            "on_fullscreen_behavior": w.set_fullscreen_behavior,
            "on_game_mode_action": w.set_game_mode_action,
            "on_clipboard_limits": w.set_clipboard_limits,
            "on_module_toggled": w.set_module_enabled,
            "on_toast": w.show_toast,
            "on_check_updates": lambda: w.check_for_updates(silent=False),
            "on_install_update": w.install_pending_update,
            "gamepad_haptics": w._gamepad_haptics,
            "on_gamepad_haptics": w.set_gamepad_haptics,
            "auto_close_launchers": w._auto_close_launchers,
            "on_auto_close_launchers": w.set_auto_close_launchers,
            "music_aura_intensity": w._music_aura_intensity,
            "on_music_aura_intensity": w.set_music_aura_intensity,
            "display_audio": w.display_audio,
            "on_apply_display_profile": w.switch_display_profile,
            "default_currency": w.converter.get_default_currency(),
            "on_default_currency": w.set_default_currency,
            "notif_listener_enabled": w.notifications.listener_enabled,
            "on_notif_listener_enabled": w.set_notif_listener_enabled,
            "otp_reader_enabled": w._otp_reader_enabled,
            "on_otp_reader_enabled": w.set_otp_reader_enabled,
            "otp_allow_any_app": w._otp_allow_any_app,
            "on_otp_allow_any_app": w.set_otp_allow_any_app,
            "on_recheck_notif_permission": w.notifications.recheck_listener,
            "on_test_otp_demo": w.test_otp_notification_demo,
            "otp_imap_config": w.get_otp_imap_config_summary(),
            "on_otp_imap_changed": w.configure_otp_imap,
            "on_otp_imap_cleared": w.clear_otp_imap_account,
            "on_otp_imap_test": w.test_otp_imap_connection,
            "otp_paste_hotkey": w._otp_paste_hotkey,
            "on_otp_paste_hotkey_changed": w.set_otp_paste_hotkey,
            "otp_diagnostic": w.otp_reader.get_diagnostic_snapshot(),
            "show_home_diagnostics": w._show_home_diagnostics,
            "on_show_home_diagnostics": w.set_show_home_diagnostics,
            "contextual_mode": w._contextual_mode,
            "on_contextual_mode": w.set_contextual_mode,
            "contextual_suggestions": w._contextual_suggestions,
            "on_contextual_suggestions": w.set_contextual_suggestions,
            "app_launch_animations": w._app_launch_animations,
            "on_app_launch_animations": w.set_app_launch_animations,
            "app_launch_return_style": w._app_launch_return_style,
            "on_app_launch_return_style": w.set_app_launch_return_style,
            "on_preview_app_launch": w.preview_app_launch,
            "discord_service": w.discord,
        }
