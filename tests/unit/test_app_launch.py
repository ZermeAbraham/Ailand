"""Pruebas unitarias e integración para App Launch modular, prioridades, CRT-hide y Discord CS2/on-demand."""

from __future__ import annotations

import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from PySide6.QtCore import QRectF, QTimer

from app.services.app_launch_service import (
    AppLaunchEvent,
    AppLaunchService,
    build_fullscreen_launch_event,
    build_game_launch_event,
    classify_app_launch,
    detect_game_store,
    is_steam_or_epic_game,
)
from app.services.discord_service import DiscordService, DiscordVoiceState
from app.storage import StorageManager
from app.ui.app_launch_renderer import compute_app_launch_frame
from app.ui.compact_pill import ToastAction
from app.ui.island_window import IslandWindow
from tests._qt_helpers import clear_qt_warnings, ensure_qapp, pump_events, qt_warnings


class AppLaunchAndDiscordTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        ensure_qapp()

    def setUp(self) -> None:
        clear_qt_warnings()
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)
        p_weather = mock.patch("app.services.weather_service.http_get_json", return_value=(200, {}))
        p_lyrics = mock.patch("app.services.lyrics_service.http_get_json", return_value=(404, {}))
        p_weather.start()
        p_lyrics.start()
        self.addCleanup(p_weather.stop)
        self.addCleanup(p_lyrics.stop)

    def tearDown(self) -> None:
        self._td.cleanup()

    def test_classify_apps_all_game_stores_and_ignored(self) -> None:
        ev_disc = classify_app_launch("Discord.exe", r"C:\Users\u\AppData\Local\Discord\app-1.0\Discord.exe")
        self.assertIsNotNone(ev_disc)
        self.assertEqual((ev_disc.app_id, ev_disc.mode, ev_disc.icon_name), ("discord", "full", "discord"))

        ev_upd = classify_app_launch("Update.exe", r"C:\Users\u\AppData\Local\Discord\Update.exe")
        self.assertIsNotNone(ev_upd)
        self.assertEqual((ev_upd.app_id, ev_upd.mode), ("discord", "full"))
        self.assertIsNone(classify_app_launch("Update.exe", r"C:\Users\u\AppData\Local\OtherApp\Update.exe"))

        self.assertEqual(
            is_steam_or_epic_game("GoW.exe", r"D:\SteamLibrary\steamapps\common\God of War\GoW.exe"),
            (True, "steam"),
        )
        self.assertEqual(
            detect_game_store("VALORANT-Win64-Shipping.exe", r"C:\Riot Games\VALORANT\VALORANT-Win64-Shipping.exe"),
            (True, "riot"),
        )
        self.assertEqual(
            detect_game_store("cs2.exe", r"D:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive\game\bin\win64\cs2.exe"),
            (True, "steam"),
        )
        ev_cs2 = build_game_launch_event("cs2.exe", "", "Counter-Strike 2")
        self.assertTrue(ev_cs2.is_game)
        self.assertEqual(ev_cs2.mode, "full")
        self.assertEqual(ev_cs2.display_name, "Counter-Strike 2")

        ev_epic = classify_app_launch(
            "RocketLeague.exe",
            r"C:\Program Files\Epic Games\rocketleague\Binaries\RocketLeague.exe",
        )
        self.assertIsNotNone(ev_epic)
        self.assertTrue(ev_epic.is_game)
        self.assertEqual(ev_epic.mode, "full")

        ev_xbox = classify_app_launch("ForzaHorizon5.exe", r"C:\XboxGames\Forza Horizon 5\Content\ForzaHorizon5.exe")
        self.assertIsNotNone(ev_xbox)
        self.assertTrue(ev_xbox.is_game)

        ev_gog = classify_app_launch("witcher3.exe", r"D:\GOG Galaxy\Games\The Witcher 3\witcher3.exe")
        self.assertIsNotNone(ev_gog)
        self.assertTrue(ev_gog.is_game)

        # YouTube PWA vs pestaña normal
        ev_yt = classify_app_launch("msedge_proxy.exe", "", "YouTube")
        self.assertIsNotNone(ev_yt)
        self.assertEqual((ev_yt.app_id, ev_yt.mode), ("youtube", "full"))

        ev_tab = classify_app_launch("chrome.exe", "", "YouTube - Google Chrome")
        self.assertIsNotNone(ev_tab)
        self.assertEqual(ev_tab.mode, "pulse")

        # Ignorados
        self.assertIsNone(classify_app_launch("crashhandler.exe", r"D:\SteamLibrary\steamapps\common\Hades\crashhandler.exe"))
        self.assertIsNone(classify_app_launch("explorer.exe"))
        self.assertIsNone(classify_app_launch("Ailand.exe"))

        # Fullscreen helper
        ev_fs_vlc = build_fullscreen_launch_event("vlc.exe", r"C:\Program Files\VideoLAN\VLC\vlc.exe", "Movie - VLC")
        self.assertIsNotNone(ev_fs_vlc)
        self.assertEqual(ev_fs_vlc.mode, "full")
        self.assertEqual(ev_fs_vlc.subtitle, "Pantalla completa...")
        self.assertIsNone(build_fullscreen_launch_event("explorer.exe"))

    def test_service_dedup_alt_tab_and_suppress_app(self) -> None:
        svc = AppLaunchService()
        emitted: list[AppLaunchEvent] = []
        svc.app_launched.connect(emitted.append)
        try:
            # suppress_app silencia Discord lanzado en segundo plano por Ailand
            svc.suppress_app("discord", 25.0)
            r_sup = svc.process_launch_candidate(
                "Discord.exe",
                r"C:\Discord\Discord.exe",
                pid=999,
                hwnd=4999,
                proc_age_sec=0.5,
            )
            self.assertIsNone(r_sup)
            self.assertEqual(len(emitted), 0)

            # mark_app_launched evita duplicados entre servicios
            svc.mark_app_launched("game:counterstrike2", 20.0)
            r_dup = svc.process_launch_candidate(
                "cs2.exe",
                r"D:\SteamLibrary\steamapps\common\CS2\cs2.exe",
                pid=1001,
                hwnd=5001,
                proc_age_sec=0.8,
            )
            self.assertIsNone(r_dup)

            # App vieja al hacer Alt+Tab -> no dispara
            r_old = svc.process_launch_candidate(
                "notepad.exe",
                r"C:\Windows\System32\notepad.exe",
                pid=2001,
                hwnd=6001,
                is_show_event=False,
                proc_age_sec=600.0,
                now_mono=130.0,
            )
            self.assertIsNone(r_old)

            # Proceso recién abierto -> sí dispara pulso
            r_new = svc.process_launch_candidate(
                "notepad.exe",
                r"C:\Windows\System32\notepad.exe",
                pid=2002,
                hwnd=6002,
                is_show_event=True,
                proc_age_sec=0.4,
                now_mono=131.0,
            )
            self.assertIsNotNone(r_new)
            self.assertEqual(r_new.mode, "pulse")
        finally:
            svc.stop()

    def test_compute_app_launch_frame_all_exit_modes(self) -> None:
        r_start = QRectF(200.0, 6.0, 124.0, 34.0)
        r_badge = QRectF(239.0, 6.0, 46.0, 46.0)
        r_exp = QRectF(128.0, 6.0, 268.0, 44.0)
        r_end = QRectF(200.0, 6.0, 124.0, 34.0)
        r_micro = QRectF(230.0, 2.0, 64.0, 6.0)

        # normal CRT
        self.assertEqual(compute_app_launch_frame(0.15, "full", "crt", r_start, r_badge, r_exp, r_end)["stage"], "spin")
        self.assertEqual(compute_app_launch_frame(0.42, "full", "crt", r_start, r_badge, r_exp, r_end)["stage"], "expand")
        self.assertEqual(compute_app_launch_frame(0.65, "full", "crt", r_start, r_badge, r_exp, r_end)["stage"], "hold")
        self.assertEqual(compute_app_launch_frame(0.84, "full", "crt", r_start, r_badge, r_exp, r_end)["stage"], "crt_off")
        f_on = compute_app_launch_frame(0.95, "full", "crt", r_start, r_badge, r_exp, r_end)
        self.assertEqual(f_on["stage"], "crt_on")
        self.assertTrue(f_on["show_normal_content"])

        # normal smooth
        f_sm = compute_app_launch_frame(0.92, "full", "smooth", r_start, r_badge, r_exp, r_end)
        self.assertEqual((f_sm["stage"], f_sm["flash_alpha"]), ("smooth_out", 0.0))

        # crt_hide: NUNCA entra a crt_on ni muestra contenido normal en 0.78..1.0
        for p in (0.79, 0.85, 0.92, 0.99, 1.0):
            fh = compute_app_launch_frame(p, "full", "crt", r_start, r_badge, r_exp, r_end, exit_mode="crt_hide")
            self.assertEqual(fh["stage"], "crt_off")
            self.assertFalse(fh["show_normal_content"])
            self.assertEqual(fh["normal_opacity"], 0.0)

        # crt_only_hide: puro colapso CRT de 0.0 a 1.0
        fc0 = compute_app_launch_frame(0.25, "full", "crt", r_exp, r_badge, r_exp, r_exp, exit_mode="crt_only_hide")
        fc1 = compute_app_launch_frame(0.95, "full", "crt", r_exp, r_badge, r_exp, r_exp, exit_mode="crt_only_hide")
        self.assertEqual(fc0["stage"], "crt_off")
        self.assertEqual(fc1["stage"], "crt_off")
        self.assertFalse(fc1["show_normal_content"])
        self.assertLess(fc1["scale_x"], fc0["scale_x"])
        self.assertLess(fc1["launch_opacity"], fc0["launch_opacity"])

        # discord_handoff: mantiene píldora expandida hasta 1.0 sin volver a compacto
        fd = compute_app_launch_frame(0.98, "full", "crt", r_start, r_badge, r_exp, r_end, exit_mode="discord_handoff")
        self.assertEqual(fd["stage"], "hold")
        self.assertEqual(fd["draw_rect"], r_exp)
        self.assertFalse(fd["show_normal_content"])

        # micro: encoge hacia rectángulo fullscreen_micro sin contenido normal
        fm = compute_app_launch_frame(1.0, "full", "crt", r_start, r_badge, r_exp, r_micro, exit_mode="micro")
        self.assertEqual(fm["stage"], "smooth_out")
        self.assertEqual(fm["draw_rect"], r_micro)
        self.assertFalse(fm["show_normal_content"])

    def test_priority_arbitration_and_deferred_queue(self) -> None:
        st = StorageManager(self.tmp / "prio.db")
        isl = IslandWindow(st)
        isl.show()
        pump_events(0.05)
        try:
            # 1) OTP siempre interrumpe App Launch inmediatamente
            isl.preview_app_launch("discord")
            self.assertEqual(isl._state, "app_launch")
            isl.show_toast("Código 123456", "Banco", duration_ms=5000, category="otp", badge_text="Pegar")
            self.assertEqual(isl._state, "toast")
            self.assertEqual(isl._toast_category, "otp")
            # Pulse/Full no deben interrumpir OTP
            ev_full = AppLaunchEvent("steam", "Steam", "Cargando...", "full", "#1B9CFC", "#66C0F4", "steam")
            self.assertFalse(isl.app_launch.trigger(ev_full, force=False))
            self.assertEqual(isl._toast_category, "otp")
            isl.collapse()
            pump_events(0.03)

            # 2) Notificación no-OTP durante App Launch se encola (ranura única conserva mayor prioridad)
            isl.preview_app_launch("discord")
            isl.show_toast("Info normal", "Baja prioridad", duration_ms=3000, category="info")
            isl.show_toast(
                "Captura lista",
                "1920x1080",
                duration_ms=5000,
                category="screenshot",
                actions=[ToastAction("edit", "Editar", True, None)],
            )
            isl.show_toast("Otra info", "Menor prioridad", duration_ms=3000, category="info")
            self.assertEqual(isl._state, "app_launch")
            # Simular fin de animación -> debe aparecer la captura (mayor prioridad)
            isl.app_launch.anim.stop()
            isl.app_launch._on_finished()
            self.assertEqual(isl._state, "toast")
            self.assertEqual(isl._toast_title, "Captura lista")
            self.assertTrue(bool(isl._toast_actions))

            # 3) Pulse NO interrumpe toast activo
            ev_pulse = AppLaunchEvent("pulse:notepad.exe", "Bloc", "Abriendo", "pulse", "#6BA4C8", "#6BA4C8", "")
            self.assertFalse(isl.app_launch.trigger(ev_pulse, force=False))
            self.assertEqual(isl._toast_title, "Captura lista")

            # 4) Full SÍ interrumpe toast accionable y lo reencola al terminar
            self.assertTrue(isl.app_launch.trigger(ev_full, force=False))
            self.assertEqual(isl._state, "app_launch")
            isl.app_launch.anim.stop()
            isl.app_launch._on_finished()
            self.assertEqual(isl._state, "toast")
            self.assertEqual(isl._toast_title, "Captura lista")
        finally:
            isl.shutdown()
            isl.close()
            pump_events(0.05)
            st.close()

    def test_cs2_discord_prompt_visibility_focus_flicker_and_crt_hide(self) -> None:
        st = StorageManager(self.tmp / "cs2.db")
        isl = IslandWindow(st)
        isl.show()
        pump_events(0.05)
        try:
            isl.discord.save_config(
                enabled=True,
                target_guild_name="Squad",
                target_channel_id="1234567890",
                target_channel_name="CS2",
                trigger_games=["cs2.exe"],
                ask_on_game_start=True,
                ask_on_game_exit=True,
            )
            # Simular que estaba en fullscreen_micro antes del juego
            isl._state = "fullscreen_micro"
            with (
                mock.patch.object(isl.sys_monitor, "is_active_game_process_alive", return_value=True),
                mock.patch.object(isl.discord, "is_discord_running", return_value=False),
                mock.patch.object(isl.telemetry, "trim_memory"),
            ):
                isl.sys_monitor._active_game_pid = 4242
                isl.sys_monitor._active_game_path = r"D:\SteamLibrary\steamapps\common\CS2\cs2.exe"
                isl.gaming.on_heavy_game_changed(True, "cs2.exe")

                # 1) Debe arrancar animación del juego en modo discord_handoff, visible y opacidad 1.0
                self.assertEqual(isl._state, "app_launch")
                self.assertEqual(isl.app_launch.exit_mode, "discord_handoff")
                self.assertTrue(isl.isVisible())
                self.assertEqual(isl.windowOpacity(), 1.0)

                # 2) Parpadeo de foco (heavy_game_changed False mientras el PID de CS2 sigue vivo) NO cancela nada
                isl.gaming.on_heavy_game_changed(False, "")
                self.assertEqual(isl._state, "app_launch")
                self.assertEqual(isl.app_launch.exit_mode, "discord_handoff")

                # 3) Termina animación del juego -> pasa directo al prompt de Discord (opacidad 1.0, topmost timer activo)
                isl.app_launch.anim.stop()
                isl.app_launch._on_finished()
                self.assertEqual(isl._state, "toast")
                self.assertEqual(isl._toast_category, "discord")
                self.assertTrue(bool(isl._discord_game_pending_name))
                self.assertTrue(isl.isVisible())
                self.assertEqual(isl.windowOpacity(), 1.0)
                self.assertTrue(isl.contextual.discord_topmost_timer.isActive())

                # Otro parpadeo de foco durante el prompt de Discord tampoco debe cancelarlo
                isl.gaming.on_heavy_game_changed(False, "")
                self.assertEqual(isl._state, "toast")
                self.assertTrue(bool(isl._discord_game_pending_name))

                # 4) Al descartar/expirar el aviso de Discord -> CRT-only hide -> paused_for_game=True y oculta
                isl.gaming.finish_game_hide_with_crt()
                self.assertEqual(isl._state, "app_launch")
                self.assertEqual(isl.app_launch.exit_mode, "crt_only_hide")
                self.assertFalse(isl.contextual.discord_topmost_timer.isActive())

                isl.app_launch.anim.stop()
                isl.app_launch._on_finished()
                self.assertTrue(isl._paused_for_game)
                self.assertFalse(isl.isVisible())
                self.assertTrue(isl.app_launch.service.is_suspended)
        finally:
            isl.shutdown()
            isl.close()
            pump_events(0.05)
            st.close()

    def test_discord_on_demand_and_settings_controls(self) -> None:
        st = StorageManager(self.tmp / "disc_on_demand.db")
        svc = DiscordService(st)
        try:
            svc.save_config(
                enabled=True,
                target_guild_name="Squad",
                target_channel_id="555",
                target_channel_name="Voz",
                ask_on_game_exit=True,
                close_after_call=True,
            )
            self.assertTrue(svc.close_after_call)
            svc._launched_by_ailand = True

            fake_client = mock.MagicMock()
            fake_client.command.return_value = {"data": {}}
            with (
                mock.patch.object(svc, "_open_authenticated_client", return_value=fake_client),
                mock.patch("app.services.discord_service.close_discord_cleanly", return_value=True) as mock_close,
            ):
                messages: list[str] = []
                svc.action_finished.connect(lambda _ok, m, _s: messages.append(m))
                svc.leave_voice_async(close_discord=True)
                pump_events(0.6)
                for th in list(svc._threads):
                    th.join(timeout=2.0)
                pump_events(0.05)
                mock_close.assert_called_once()
                self.assertFalse(svc.launched_by_ailand)
                self.assertTrue(any("cerrado" in m.lower() for m in messages))
        finally:
            svc.shutdown()

        # Verificar controles de Ajustes (mockeando registro de Windows para no tocar HKCU real)
        isl = IslandWindow(st)
        try:
            with (
                mock.patch("app.services.discord_service.is_discord_windows_startup_enabled", return_value=False),
                mock.patch("app.services.discord_service.set_discord_windows_startup_enabled", return_value=True),
            ):
                sw = isl.open_settings_window(open_integrations=True)
                pump_events(0.05)
                self.assertTrue(hasattr(sw.settings_tab, "_app_launch_sw"))
                self.assertTrue(hasattr(sw.settings_tab, "_app_launch_ret_seg"))
                self.assertTrue(hasattr(sw.settings_tab, "_discord_no_autostart_sw"))
                self.assertTrue(hasattr(sw.settings_tab, "_discord_close_after_sw"))

                # Probar botón toggle de app_launch
                sw.settings_tab._app_launch_sw.setChecked(False)
                self.assertFalse(isl._app_launch_animations)
                self.assertFalse(isl.app_launch_service.is_enabled)

                # Verificar toast de colgar incluye "Colgar y cerrar" cuando Discord fue abierto por Ailand
                isl.discord._launched_by_ailand = True
                isl.contextual.discord_joined_for_game = True
                shown = isl.contextual.maybe_prompt_discord_hangup("Counter-Strike 2")
                self.assertTrue(shown)
                labels = [a.label for a in isl._toast_actions]
                self.assertIn("Colgar y cerrar", labels)

                sw.close()
                pump_events(0.05)
        finally:
            isl.shutdown()
            isl.close()
            pump_events(0.05)
            st.close()

        active_timers = [t for t in isl.findChildren(QTimer) if t.isActive()]
        self.assertEqual(active_timers, [], f"Timers activos tras shutdown: {active_timers}")
        alive_non_main = [t.name for t in threading.enumerate() if t is not threading.main_thread() and t.is_alive()]
        self.assertEqual(alive_non_main, [], f"Hilos activos tras shutdown: {alive_non_main}")
        self.assertEqual(qt_warnings, [], f"Warnings Qt: {qt_warnings}")

    def test_v461_hover_glow_covers_cs2_gamer_and_discord_hud_persistence(self) -> None:
        from PySide6.QtGui import QImage
        from app.ui.game_bar_widget import _round_cover_rect
        from modules.game_library import _find_cover_art

        # 1) Portada de alta calidad (ignora icono pequeño y prefiere library_600x900.jpg en subcarpeta hash)
        steam_root = self.tmp / "steam"
        hash_dir = steam_root / "appcache" / "librarycache" / "99999" / "abcdef12"
        hash_dir.mkdir(parents=True)
        (steam_root / "appcache" / "librarycache" / "99999" / "icon.jpg").write_bytes(b"x" * 200)
        best_cover = hash_dir / "library_600x900.jpg"
        best_cover.write_bytes(b"x" * 4096)
        found = _find_cover_art(steam_root, "99999")
        self.assertEqual(Path(found), best_cover)

        # Render HiDPI @2x para evitar portadas borrosas
        img = QImage(300, 450, QImage.Format.Format_ARGB32)
        img.fill(0xFF112233)
        pm = _round_cover_rect(img, 114, 138, 10)
        self.assertEqual(pm.devicePixelRatio(), 2.0)
        self.assertEqual((pm.width(), pm.height()), (228, 276))

        st = StorageManager(self.tmp / "v461.db")
        isl = IslandWindow(st)
        isl.show()
        pump_events(0.05)
        try:
            # 2) Hover -> expand -> collapse deja _hover_glow en 0.0 (sin tinte rojo claro)
            isl._glass.set_hover_glow(1.0)
            isl.expand("home")
            self.assertEqual(isl._glass._hover_glow, 0.0)
            isl._glass.set_hover_glow(0.9)
            isl.collapse()
            self.assertEqual(isl._glass._hover_glow, 0.0)

            # 3) CS2 Alt+Tab mantiene gamer_hub_mode=True y opacidad 1.0; expand() abre game_bar
            isl.gaming.paused_for_game = True
            isl.gaming.gaming_mode_active = True
            isl.gaming.auto_gamer_from_game = True
            isl.gaming.active_game_name = "Counter-Strike 2"
            isl.gaming.active_game_pid = 7777
            with (
                mock.patch.object(isl.sys_monitor, "is_active_game_process_alive", return_value=True),
                mock.patch.object(isl.telemetry, "trim_memory"),
                mock.patch.object(isl.gamepad_monitor, "request_audio_battery_async"),
            ):
                isl.gaming.on_heavy_game_changed(False, "")
                self.assertFalse(isl.gaming.paused_for_game)
                self.assertFalse(isl.gaming.gaming_mode_active)
                self.assertTrue(isl.gaming.gamer_hub_mode)
                self.assertEqual(isl.windowOpacity(), 1.0)
                isl.expand()
                self.assertEqual(isl._state, "game_bar")
                isl.collapse()

            # 4) Cierre real de CS2 limpia estado y restaura opacidad 1.0 antes de toast colgar
            isl.discord.save_config(enabled=True, ask_on_game_exit=True, target_guild_name="Squad", target_channel_name="Voz")
            isl.gaming.paused_for_game = True
            isl.gaming.gaming_mode_active = True
            isl.discord._launched_by_ailand = True
            isl.contextual.discord_joined_for_game = True
            with mock.patch.object(isl.telemetry, "trim_memory"):
                isl.gaming.on_game_process_exited("cs2.exe", 7777)
                self.assertFalse(isl.gaming.paused_for_game)
                self.assertFalse(isl.gaming.gaming_mode_active)
                self.assertEqual(isl.gaming.active_game_pid, 0)
                self.assertTrue(isl.isVisible())
                self.assertEqual(isl.windowOpacity(), 1.0)
                self.assertEqual(isl._state, "toast")
                self.assertEqual(isl._toast_category, "discord")

            # 5) Ctrl+Alt+D Mute mantiene HUD abierto y actualiza etiqueta al instante (optimista)
            with isl.discord._lock:
                isl.discord._last_state = DiscordVoiceState(
                    connected=True, in_call=True, channel_id="1", channel_name="Voz", muted=False
                )
            isl.collapse()
            with (
                mock.patch.object(isl.discord, "refresh_voice_state_async"),
                mock.patch.object(isl.discord, "toggle_mute_async"),
            ):
                isl.contextual.open_discord_voice_hud()
                self.assertEqual(isl._state, "toast")
                self.assertTrue(isl.contextual._discord_hud_active)
                mute_act = next(a for a in isl._toast_actions if a.id == "mute")
                self.assertEqual(mute_act.label, "Mute")
                # Invocar callback de mute -> no cierra el HUD y cambia a Desmutear
                mute_act.callback()
                self.assertEqual(isl._state, "toast")
                self.assertTrue(isl.contextual._discord_hud_active)
                self.assertEqual(next(a for a in isl._toast_actions if a.id == "mute").label, "Desmutear")

            # 6) cancel_pending_actions evita que join lance fallback discord://
            isl.discord.save_config(client_id="123456", target_channel_id="999", channel_url="https://discord.com/channels/1/999")
            with (
                mock.patch.object(isl.discord, "is_discord_running", return_value=False),
                mock.patch("app.services.discord_service.launch_discord_minimized", return_value=True),
                mock.patch("os.startfile") as mock_start,
            ):
                isl.discord.join_target_channel_async(auto_launch=True)
                isl.discord.cancel_pending_actions()
                for th in list(isl.discord._threads):
                    th.join(timeout=2.0)
                mock_start.assert_not_called()
        finally:
            isl.shutdown()
            isl.close()
            pump_events(0.05)
            st.close()

        active_timers = [t for t in isl.findChildren(QTimer) if t.isActive()]
        self.assertEqual(active_timers, [], f"Timers activos tras shutdown: {active_timers}")
        alive_non_main = [t.name for t in threading.enumerate() if t is not threading.main_thread() and t.is_alive()]
        self.assertEqual(alive_non_main, [], f"Hilos activos tras shutdown: {alive_non_main}")
        self.assertEqual(qt_warnings, [], f"Warnings Qt: {qt_warnings}")


if __name__ == "__main__":
    unittest.main()
