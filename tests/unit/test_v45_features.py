"""Pruebas para mejoras v4.5: protección de toasts, ZIP asíncrono, Steam listo, Discord RPC y drag de imágenes."""

from __future__ import annotations

import sys
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from PySide6.QtCore import QTimer
from PySide6.QtGui import QColor, QImage

from app.services.discord_service import (
    IPC_OP_FRAME,
    DiscordService,
    DiscordVoiceState,
    decode_ipc_frame,
    encode_ipc_frame,
    find_discord_launch_command,
    matches_discord_trigger_game,
    parse_discord_channel_url,
)
from app.services.download_monitor import DownloadMonitorService
from app.services.notification_service import NotificationItem
from app.storage import StorageManager
from app.ui.clipboard_tab import _DraggableClipboardImageRow
from app.ui.compact_pill import ToastAction
from app.ui.island_window import IslandWindow, _is_screenshot_system_notification
from tests._qt_helpers import clear_qt_warnings, ensure_qapp, pump_events, qt_warnings


class V45FeaturesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        ensure_qapp()

    def setUp(self) -> None:
        clear_qt_warnings()
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)

    def tearDown(self) -> None:
        self._td.cleanup()

    def test_discord_ipc_framing_and_helpers(self) -> None:
        payload = {"cmd": "GET_VOICE_SETTINGS", "nonce": "abc123"}
        raw = encode_ipc_frame(IPC_OP_FRAME, payload)
        op, decoded = decode_ipc_frame(raw)
        self.assertEqual(op, IPC_OP_FRAME)
        self.assertEqual(decoded, payload)

        with self.assertRaises(ValueError):
            decode_ipc_frame(b"short")

        g, c = parse_discord_channel_url("https://discord.com/channels/123456789/987654321")
        self.assertEqual((g, c), ("123456789", "987654321"))
        self.assertEqual(parse_discord_channel_url("not-a-url"), ("", ""))

        games = ["cs2.exe", "valorant"]
        self.assertTrue(matches_discord_trigger_game("cs2.exe", "Counter-Strike 2", games))
        self.assertTrue(matches_discord_trigger_game("VALORANT-Win64-Shipping.exe", "Valorant", games))
        self.assertFalse(matches_discord_trigger_game("eldenring.exe", "Elden Ring", games))

    def test_discord_auto_launch_command_and_closed_prompt(self) -> None:
        fake_local = self.tmp / "LocalApp"
        upd = fake_local / "Discord" / "Update.exe"
        upd.parent.mkdir(parents=True, exist_ok=True)
        upd.write_bytes(b"MZ")
        with mock.patch.dict("os.environ", {"LOCALAPPDATA": str(fake_local)}):
            cmd = find_discord_launch_command()
        self.assertEqual(
            cmd,
            [str(upd), "--processStart", "Discord.exe", "--process-start-args", "--start-minimized"],
        )

        # Fallback a app-*/Discord.exe si no existe Update.exe
        upd.unlink()
        app_exe = fake_local / "Discord" / "app-1.0.9999" / "Discord.exe"
        app_exe.parent.mkdir(parents=True, exist_ok=True)
        app_exe.write_bytes(b"MZ")
        with mock.patch.dict("os.environ", {"LOCALAPPDATA": str(fake_local)}):
            cmd2 = find_discord_launch_command()
        self.assertEqual(cmd2, [str(app_exe), "--start-minimized"])

        # join_target_channel_async(auto_launch=True) abre Discord si está cerrado y reintenta hasta conectar
        st = StorageManager(self.tmp / "disc_autolaunch.db")
        svc = DiscordService(st)
        events: list[tuple[bool, str]] = []
        svc.action_finished.connect(lambda ok, msg, _s: events.append((ok, msg)))
        try:
            svc.save_config(
                enabled=True,
                client_id="123456",
                target_guild_name="pordos",
                target_channel_id="999888777",
                target_channel_name="General",
            )
            fake_client = mock.MagicMock()
            fake_state = DiscordVoiceState(connected=True, in_call=True, channel_id="999888777", channel_name="General")
            with (
                mock.patch.object(svc, "is_discord_running", return_value=False),
                mock.patch("app.services.discord_service.launch_discord_minimized", return_value=True) as m_launch,
                mock.patch.object(
                    svc,
                    "_open_authenticated_client",
                    side_effect=[RuntimeError("Discord no está abierto"), fake_client],
                ),
                mock.patch.object(svc, "_read_state_from_client", return_value=fake_state),
            ):
                svc.join_target_channel_async(auto_launch=True)
                deadline = time.monotonic() + 3.0
                while time.monotonic() < deadline and not any("Conectado" in msg for _, msg in events):
                    pump_events(0.03)
                m_launch.assert_called_once()
                self.assertTrue(any("Abriendo Discord" in msg for _, msg in events))
                self.assertTrue(any(ok and "Conectado" in msg for ok, msg in events))
                called_args, called_kwargs = fake_client.command.call_args
                self.assertEqual(
                    called_args,
                    ("SELECT_VOICE_CHANNEL", {"channel_id": "999888777", "force": True}),
                )
                self.assertIn("timeout_sec", called_kwargs)
                self.assertIn("cancel_event", called_kwargs)
        finally:
            svc.shutdown()
            st.close()

    def test_discord_secret_dpapi_storage(self) -> None:
        st = StorageManager(self.tmp / "disc.db")
        svc = DiscordService(st)
        try:
            svc.save_config(
                enabled=True,
                client_id="111222333",
                client_secret="super-secret-value",
                target_guild_name="pordos",
                target_channel_id="999888777",
                target_channel_name="General",
                trigger_games=["cs2.exe"],
            )
            raw_stored = st.get_setting("discord_client_secret_dpapi", "")
            self.assertTrue(raw_stored)
            self.assertNotIn("super-secret-value", str(raw_stored))
            self.assertTrue(svc.should_prompt_for_game("cs2.exe", "Counter-Strike 2"))
            self.assertFalse(svc.should_prompt_for_game("eldenring.exe", "Elden Ring"))
            self.assertEqual(svc.target_display_name(), "pordos · General")
        finally:
            svc.shutdown()
            st.close()

    def test_steam_download_completion_emits_signal(self) -> None:
        steam_dir = self.tmp / "steamapps"
        steam_dir.mkdir(parents=True, exist_ok=True)
        acf = steam_dir / "appmanifest_730.acf"
        acf.write_text(
            '"AppState"\n{\n\t"appid"\t"730"\n\t"name"\t"Counter-Strike 2"\n'
            '\t"StateFlags"\t"1026"\n\t"BytesToDownload"\t"1000"\n\t"BytesDownloaded"\t"500"\n}\n',
            encoding="utf-8",
        )
        completed: list[tuple[str, str]] = []
        mon = DownloadMonitorService(downloads_dir=self.tmp / "dl_empty", steam_dirs=[steam_dir])
        mon.steam_download_completed.connect(lambda aid, name: completed.append((aid, name)))
        try:
            mon._scan_active()
            self.assertIn("730", mon._active_steam_apps)
            self.assertEqual(completed, [])

            acf.write_text(
                '"AppState"\n{\n\t"appid"\t"730"\n\t"name"\t"Counter-Strike 2"\n'
                '\t"StateFlags"\t"4"\n\t"BytesToDownload"\t"1000"\n\t"BytesDownloaded"\t"1000"\n}\n',
                encoding="utf-8",
            )
            mon._scan_active()
            self.assertEqual(completed, [("730", "Counter-Strike 2")])
            self.assertNotIn("730", mon._active_steam_apps)
        finally:
            mon.stop()

    def test_screenshot_notif_dedup_and_actionable_toast_protection(self) -> None:
        snip_item = NotificationItem(
            id="n1",
            source_app="Herramienta Recortes",
            title="Captura guardada",
            body="Se ha guardado en el portapapeles",
            timestamp_str="12:00",
            category="system",
        )
        self.assertTrue(_is_screenshot_system_notification(snip_item))

        st = StorageManager(self.tmp / "toast_prot.db")
        isl = IslandWindow(st)
        isl.show()
        pump_events(0.05)
        try:
            isl._last_screenshot_toast_mono = time.monotonic()
            isl.show_toast(
                "Captura lista",
                "demo.png",
                duration_ms=6000,
                category="screenshot",
                actions=[ToastAction("edit", "Editar", True)],
            )
            self.assertEqual(isl._toast_title, "Captura lista")

            # Notificación del sistema de Recortes NO debe pisar el toast accionable
            isl._on_realtime_notification(snip_item)
            self.assertEqual(isl._toast_title, "Captura lista")

            # Otra notificación genérica tampoco debe pisar un toast con botones
            other_item = NotificationItem(
                id="n2",
                source_app="Sistema",
                title="Aviso genérico",
                body="Hola",
                timestamp_str="12:01",
                category="info",
            )
            isl._on_realtime_notification(other_item)
            self.assertEqual(isl._toast_title, "Captura lista")
            isl.show_toast("Info simple", "No debe pisar", duration_ms=1000, category="info")
            self.assertEqual(isl._toast_title, "Captura lista")
        finally:
            isl.shutdown()
            isl.close()
            pump_events(0.04)
            st.close()

    def test_island_discord_10s_prompt_hangup_and_hud_over_paused_game(self) -> None:
        st = StorageManager(self.tmp / "disc_isl.db")
        with (
            mock.patch("app.services.lyrics_service.http_get_json", return_value=(404, {})),
            mock.patch("app.services.weather_service.http_get_json", return_value=(200, {})),
        ):
            isl = IslandWindow(st)
            isl.show()
            pump_events(0.05)
            try:
                isl.discord.save_config(
                    enabled=True,
                    target_guild_name="pordos",
                    target_channel_id="999888777",
                    target_channel_name="Voz",
                    trigger_games=["cs2.exe"],
                    ask_on_game_start=True,
                    ask_on_game_exit=True,
                )
                isl._on_heavy_game_changed(True, "cs2.exe")
                if isl._state == "app_launch":
                    self.assertEqual(isl.app_launch.exit_mode, "discord_handoff")
                    isl.app_launch.anim.stop()
                    isl.app_launch._on_finished()
                self.assertTrue(isl._discord_game_hide_timer.isActive())
                self.assertEqual(isl._toast_category, "discord")
                self.assertIn("pordos", isl._toast_title)
                self.assertFalse(isl._paused_for_game)

                # Simular fin del timer de 10s -> oculta y pausa
                isl._discord_game_hide_timer.stop()
                isl._finalize_delayed_game_hide()
                self.assertTrue(isl._paused_for_game)
                self.assertFalse(isl.isVisible())

                # Ctrl+Alt+D muestra controles de voz sobre juego pausado
                with isl.discord._lock:
                    isl.discord._last_state = DiscordVoiceState(
                        connected=True, in_call=True, channel_id="999888777", channel_name="Voz", muted=False
                    )
                with mock.patch.object(isl.discord, "refresh_voice_state_async"):
                    isl.open_discord_voice_hud()
                self.assertTrue(isl._discord_hud_over_paused_game)
                self.assertEqual(isl._toast_category, "discord")
                self.assertEqual([a.id for a in isl._toast_actions], ["mute", "deaf", "leave"])
                isl._end_toast()
                self.assertFalse(isl._discord_hud_over_paused_game)
                self.assertFalse(isl.isVisible())

                # Al cerrar CS2 -> pregunta si colgar
                isl._discord_joined_for_game = True
                isl._on_heavy_game_changed(False, "")
                self.assertEqual(isl._toast_category, "discord")
                self.assertEqual([a.id for a in isl._toast_actions], ["hangup_discord", "stay_discord"])

                # Sesión con PID no vuelve a preguntar tras haber preguntado para ese (exe, pid)
                isl._discord_joined_for_game = False
                with isl.discord._lock:
                    isl.discord._last_state = DiscordVoiceState(connected=False, in_call=False)
                isl.contextual._discord_prompted_sessions.clear()
                isl.contextual._discord_prompted_exe_until.clear()
                with mock.patch.object(isl.discord, "is_discord_running", return_value=False):
                    self.assertTrue(isl.contextual.prompt_discord_on_game_start("cs2.exe", "Counter-Strike 2", pid=4242))
                    self.assertIn("Abrir Discord", isl._toast_title)
                    self.assertEqual(isl._toast_actions[0].label, "Abrir y unir")
                isl.contextual._finish_toast_dismiss(run_cb=True)
                self.assertFalse(isl.contextual.prompt_discord_on_game_start("cs2.exe", "Counter-Strike 2", pid=4242))

                # Clic en zona vacía de toast accionable NO dispara acción primaria, solo descarta
                fired: list[str] = []
                dismissed: list[bool] = []
                isl.show_toast(
                    "Prueba",
                    "Sub",
                    duration_ms=5000,
                    category="info",
                    actions=[ToastAction("go", "Aceptar", True, lambda: fired.append("go"))],
                    on_dismiss=lambda: dismissed.append(True),
                )
                from PySide6.QtCore import QPointF

                isl.contextual.handle_toast_action_click(QPointF(-50.0, -50.0))
                self.assertEqual(fired, [])
                self.assertEqual(dismissed, [True])

                # URL Discord inválida rechazada en save_config()
                isl.discord.save_config(channel_url="http://127.0.0.1")
                self.assertEqual(isl.discord.get_config()["channel_url"], "")

                # GamerHubWidget incluye pestaña 'discord' y actualiza estado
                isl.open_game_bar(force_over_game=True)
                pump_events(0.05)
                gb = isl._game_bar_widget
                self.assertIsNotNone(gb)
                self.assertIn("discord", gb.TABS_ORDER)
                gb.switch_tab("discord")
                self.assertEqual(gb.current_tab(), "discord")
                gb.update_discord_state(
                    DiscordVoiceState(connected=True, in_call=True, channel_name="General", guild_name="pordos", muted=True),
                    target_name="pordos · General",
                    enabled=True,
                )
                self.assertIn("General", gb.disc_title_lbl.full_text())
                self.assertEqual(gb.btn_disc_mute.text(), "Desmutear")
                isl.collapse_game_bar()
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

    def test_async_zip_extraction_and_draggable_clipboard_image(self) -> None:
        img = QImage(120, 80, QImage.Format.Format_ARGB32)
        img.fill(QColor("#E0526D"))
        img_path = self.tmp / "clip_test.png"
        self.assertTrue(img.save(str(img_path), "PNG"))

        row = _DraggableClipboardImageRow({"image_path": str(img_path), "content_text": "Imagen 120×80 px"})
        mime = row._build_mime_data()
        self.assertTrue(mime.hasUrls())
        self.assertTrue(mime.hasImage())
        drag_px = row._build_drag_pixmap()
        self.assertFalse(drag_px.isNull())
        row.deleteLater()

        zpath = self.tmp / "async_demo.zip"
        with zipfile.ZipFile(zpath, "w") as zf:
            zf.writestr("sample.txt", "extraido sin congelar")

        st = StorageManager(self.tmp / "zip_isl.db")
        isl = IslandWindow(st)
        isl.show()
        pump_events(0.05)
        try:
            isl._on_file_downloaded(str(zpath))
            self.assertEqual([a.id for a in isl._toast_actions], ["extract", "reveal"])
            extract_cb = isl._toast_actions[0].callback
            self.assertIsNotNone(extract_cb)
            # Evitar abrir explorer.exe durante el test
            import app.ui.island_window as iw_mod

            orig_reveal = iw_mod._reveal_in_explorer
            iw_mod._reveal_in_explorer = lambda _p: None
            try:
                extract_cb()
                deadline = time.monotonic() + 3.0
                extracted_txt = self.tmp / "async_demo" / "sample.txt"
                while time.monotonic() < deadline and not extracted_txt.exists():
                    pump_events(0.03)
                self.assertTrue(extracted_txt.exists())
                self.assertEqual(extracted_txt.read_text(encoding="utf-8"), "extraido sin congelar")
            finally:
                iw_mod._reveal_in_explorer = orig_reveal
        finally:
            isl.shutdown()
            isl.close()
            pump_events(0.05)
            st.close()

    def test_discord_persistent_session_reuses_single_connection(self) -> None:
        st = StorageManager(self.tmp / "disc_persist.db")
        svc = DiscordService(st)
        events: list[tuple[bool, str]] = []
        svc.action_finished.connect(lambda ok, msg, _s: events.append((ok, msg)))
        try:
            svc.save_config(
                enabled=True,
                client_id="123456",
                target_guild_name="pordos",
                target_channel_id="999888777",
                target_channel_name="General",
            )
            fake_client = mock.MagicMock()
            fake_client.is_alive.return_value = True
            fake_client.drain_pending.return_value = None

            def _fake_cmd(cmd, args=None, timeout_sec=5.0, cancel_event=None):
                if cmd == "GET_VOICE_SETTINGS":
                    return {"data": {"mute": False, "deaf": False}}
                if cmd == "GET_SELECTED_VOICE_CHANNEL":
                    return {"data": {"id": "999888777", "name": "General", "guild_id": "111"}}
                if cmd == "SET_VOICE_SETTINGS":
                    return {"data": {"mute": bool((args or {}).get("mute", False)), "deaf": bool((args or {}).get("deaf", False))}}
                if cmd == "SELECT_VOICE_CHANNEL":
                    return {"data": None}
                return {"data": {}}

            fake_client.command.side_effect = _fake_cmd

            with (
                mock.patch.object(svc, "is_discord_running", return_value=True),
                mock.patch.object(svc, "_open_authenticated_client", return_value=fake_client) as m_open,
            ):
                svc.refresh_voice_state_async()
                svc.toggle_mute_async()
                svc.toggle_deafen_async()
                svc.leave_voice_async(close_discord=False)
                deadline = time.monotonic() + 3.0
                while time.monotonic() < deadline and len(events) < 3:
                    pump_events(0.02)
                self.assertEqual(len(events), 3)
                self.assertTrue(all(ok for ok, _msg in events), f"Eventos fallidos: {events}")
                # Las 4 operaciones comparten UNA sola conexión IPC autenticada
                self.assertEqual(m_open.call_count, 1)
                self.assertEqual(fake_client.close.call_count, 0)
        finally:
            svc.shutdown()
            st.close()

    def test_discord_auth_timeout_does_not_refresh_token_and_rate_limit_sets_cooldown(self) -> None:
        from app.services.discord_service import _DiscordRpcError

        st = StorageManager(self.tmp / "disc_auth_err.db")
        svc = DiscordService(st)
        try:
            svc.save_config(enabled=True, client_id="123456", client_secret="sec")
            svc._save_tokens("tok_access", "tok_refresh")

            # 1) Timeout en AUTHENTICATE NO debe disparar refresh OAuth
            cli_timeout = mock.MagicMock()
            cli_timeout.connect.return_value = True
            cli_timeout.handshake.return_value = {"cmd": "DISPATCH", "evt": "READY"}
            cli_timeout.command.side_effect = TimeoutError("Discord tardó demasiado en responder.")
            with (
                mock.patch("app.services.discord_service._DiscordIpcClient", return_value=cli_timeout),
                mock.patch("app.services.discord_service._exchange_oauth_token") as m_oauth,
            ):
                with self.assertRaises(TimeoutError):
                    svc._open_authenticated_client(allow_interactive_auth=False, timeout_sec=2.0)
                m_oauth.assert_not_called()

            # 2) Error 4009 (Invalid token) SÍ dispara refresh OAuth y reautentica
            cli_bad_tok = mock.MagicMock()
            cli_bad_tok.connect.return_value = True
            cli_bad_tok.is_alive.return_value = True
            cli_bad_tok.handshake.return_value = {"cmd": "DISPATCH", "evt": "READY"}
            cli_bad_tok.command.side_effect = [
                _DiscordRpcError(4009, "Invalid token"),
                {"cmd": "AUTHENTICATE", "data": {"access_token": "tok_new"}},
            ]
            with (
                mock.patch("app.services.discord_service._DiscordIpcClient", return_value=cli_bad_tok),
                mock.patch(
                    "app.services.discord_service._exchange_oauth_token",
                    return_value={"access_token": "tok_new", "refresh_token": "ref_new"},
                ) as m_oauth2,
            ):
                authed = svc._open_authenticated_client(allow_interactive_auth=False, timeout_sec=2.0)
                self.assertIs(authed, cli_bad_tok)
                m_oauth2.assert_called_once()

            # 3) Close/Error 4002 (Rate limited) activa cooldown claro y no reintenta en bucle
            cli_rl = mock.MagicMock()
            cli_rl.connect.return_value = True
            cli_rl.handshake.return_value = {"cmd": "DISPATCH", "evt": "READY"}
            cli_rl.command.side_effect = _DiscordRpcError(4002, "Rate limited")
            with mock.patch("app.services.discord_service._DiscordIpcClient", return_value=cli_rl):
                with self.assertRaises(_DiscordRpcError):
                    svc._open_authenticated_client(allow_interactive_auth=False, timeout_sec=2.0)
            self.assertGreater(svc._rate_limit_until_mono, time.monotonic())
            with mock.patch("app.services.discord_service._DiscordIpcClient") as m_cli_next:
                with self.assertRaisesRegex(RuntimeError, "limitó temporalmente"):
                    svc._open_authenticated_client(allow_interactive_auth=False, timeout_sec=2.0)
                m_cli_next.assert_not_called()
        finally:
            svc.shutdown()
            st.close()

    def test_discord_hud_error_feedback_rehide_state_and_paused_game_guard(self) -> None:
        st = StorageManager(self.tmp / "disc_hud_ui.db")
        with (
            mock.patch("app.services.lyrics_service.http_get_json", return_value=(404, {})),
            mock.patch("app.services.weather_service.http_get_json", return_value=(200, {})),
        ):
            isl = IslandWindow(st)
            isl.show()
            pump_events(0.05)
            try:
                isl.discord.save_config(
                    enabled=True,
                    target_guild_name="pordos",
                    target_channel_id="999888777",
                    target_channel_name="Voz",
                )
                real_st = DiscordVoiceState(
                    connected=True, in_call=True, channel_id="999888777", channel_name="Voz", muted=False
                )
                with isl.discord._lock:
                    isl.discord._last_state = real_st

                # 1) Fallo de Mute con HUD abierto muestra el error y revierte etiqueta optimista
                with (
                    mock.patch.object(isl.discord, "refresh_voice_state_async"),
                    mock.patch.object(isl.discord, "toggle_mute_async"),
                ):
                    isl.contextual.open_discord_voice_hud()
                    mute_act = next(a for a in isl._toast_actions if a.id == "mute")
                    mute_act.callback()
                    self.assertEqual(next(a for a in isl._toast_actions if a.id == "mute").label, "Desmutear")
                    isl.contextual.on_discord_action_finished(False, "Discord ocupado", real_st)
                    self.assertEqual(isl._toast_subtitle, "Discord ocupado")
                    self.assertEqual(next(a for a in isl._toast_actions if a.id == "mute").label, "Mute")
                    isl._end_toast()

                # 2) maybe_rehide_after_discord_hud() limpia estado a compact al ocultar sobre juego pausado
                isl.gaming.paused_for_game = True
                isl.hide()
                with (
                    mock.patch.object(isl.discord, "is_discord_running", return_value=True),
                    mock.patch.object(isl.discord, "refresh_voice_state_async"),
                    mock.patch.object(isl.discord, "leave_voice_async"),
                ):
                    isl.open_discord_voice_hud()
                    self.assertTrue(isl._discord_hud_over_paused_game)
                    self.assertEqual(isl._state, "toast")
                    isl.contextual.maybe_rehide_after_discord_hud()
                    self.assertEqual(isl._state, "compact")
                    self.assertFalse(isl.isVisible())

                    # 3) Toast discord sin botones con juego pausado y ventana oculta NO secuestra _state
                    isl.show_toast("Discord", "Aviso fondo", category="discord")
                    self.assertEqual(isl._state, "compact")
                    self.assertFalse(isl.isVisible())
            finally:
                isl.shutdown()
                isl.close()
                pump_events(0.05)
                st.close()

    def test_discord_connecting_hold_animation_loops_and_exits_cleanly(self) -> None:
        st = StorageManager(self.tmp / "disc_hold_anim.db")
        with (
            mock.patch("app.services.lyrics_service.http_get_json", return_value=(404, {})),
            mock.patch("app.services.weather_service.http_get_json", return_value=(200, {})),
        ):
            isl = IslandWindow(st)
            isl.show()
            pump_events(0.05)
            try:
                started = isl.app_launch.start_discord_connecting(
                    "pordos · General",
                    launching_discord=True,
                    over_paused_game=False,
                )
                self.assertTrue(started)
                self.assertTrue(isl.app_launch.is_discord_connecting)
                self.assertEqual(isl._state, "app_launch")
                self.assertEqual(isl.app_launch.exit_mode, "hold_until_done")
                self.assertTrue(isl.app_launch._hold_safety_timer.isActive())

                # Al terminar un ciclo de animación sigue en hold loop
                isl.app_launch.anim.stop()
                isl.app_launch._on_finished()
                self.assertTrue(isl.app_launch.is_discord_connecting)
                self.assertEqual(isl.app_launch.anim.startValue(), 0.56)

                # Mensaje intermedio actualiza subtítulo sin cerrar el loop
                isl.contextual.on_discord_action_finished(
                    True,
                    "Abriendo Discord para unirte...",
                    DiscordVoiceState(connected=False),
                )
                self.assertTrue(isl.app_launch.is_discord_connecting)
                self.assertEqual(isl.app_launch.active_event.subtitle, "Abriendo Discord para unirte...")

                # Mensaje final exitoso muestra estado y programa salida tras hold
                isl.contextual.on_discord_action_finished(
                    True,
                    "Conectado a pordos · General",
                    DiscordVoiceState(connected=True, in_call=True, channel_id="1", channel_name="General"),
                )
                self.assertEqual(isl.app_launch.active_event.subtitle, "Conectado a pordos · General")
                self.assertTrue(isl.app_launch._hold_finish_timer.isActive())

                # Salida suave y verificación de cero timers tras shutdown
                isl.app_launch._hold_finish_timer.stop()
                isl.app_launch._on_hold_finish_exit()
                self.assertEqual(isl.app_launch.exit_mode, "normal")
                isl.app_launch.anim.stop()
                isl.app_launch._on_finished()
                self.assertEqual(isl._state, "compact")
                self.assertFalse(isl.app_launch.is_discord_connecting)
            finally:
                isl.shutdown()
                isl.close()
                pump_events(0.05)
                st.close()

        active_timers = [t for t in isl.findChildren(QTimer) if t.isActive()]
        self.assertEqual(active_timers, [], f"Timers activos tras shutdown: {active_timers}")


if __name__ == "__main__":
    unittest.main()
