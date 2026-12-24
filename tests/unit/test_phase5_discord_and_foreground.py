"""Pruebas unitarias de Fase 5: Discord IPC/OAuth/eventos vivos, cierre rápido y Foreground Sampler unificado."""

from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from PySide6.QtWidgets import QApplication

from app.services import discord_ipc, discord_oauth, discord_service
from app.services.context_service import ContextService
from app.services.discord_ipc import DiscordVoiceState, _DiscordIpcClient, close_discord_cleanly, encode_ipc_frame
from app.services.discord_service import DiscordService
from app.services.system_monitor import ForegroundSnapshot, SystemMonitorService
from app.storage import StorageManager
from tests._qt_helpers import pump_events


class Phase5DiscordAndForegroundTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self._tmp_obj = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp_obj.name)

    def tearDown(self) -> None:
        self._tmp_obj.cleanup()

    def test_discord_reexports_match_submodules(self) -> None:
        self.assertIs(discord_service._DiscordIpcClient, discord_ipc._DiscordIpcClient)
        self.assertIs(discord_service._DiscordRpcError, discord_ipc._DiscordRpcError)
        self.assertIs(discord_service.close_discord_cleanly, discord_ipc.close_discord_cleanly)
        self.assertIs(discord_service.DiscordVoiceState, discord_ipc.DiscordVoiceState)
        self.assertIs(discord_service._exchange_oauth_token, discord_oauth._exchange_oauth_token)

    def test_refresh_missing_client_id_clears_last_state(self) -> None:
        st = StorageManager(self.tmp / "disc_no_id.db")
        svc = DiscordService(st)
        emitted: list[DiscordVoiceState] = []
        svc.voice_state_updated.connect(emitted.append)
        try:
            svc._last_state = DiscordVoiceState(connected=True, in_call=True, channel_id="123")
            with (
                mock.patch.object(svc, "is_discord_running", return_value=True),
                mock.patch("app.services.discord_service._is_discord_pipe_present", return_value=True),
            ):
                svc.refresh_voice_state_async()
                deadline = time.monotonic() + 2.0
                while time.monotonic() < deadline and not emitted:
                    pump_events(0.02)
            self.assertTrue(emitted)
            self.assertFalse(emitted[-1].connected)
            self.assertFalse(svc.last_voice_state.connected)
        finally:
            svc.shutdown()
            st.close()

    def test_live_voice_events_push_and_shutdown_stops_timer(self) -> None:
        st = StorageManager(self.tmp / "disc_live.db")
        svc = DiscordService(st)
        states: list[DiscordVoiceState] = []
        svc.voice_state_updated.connect(states.append)
        try:
            svc.save_config(
                enabled=True,
                client_id="12345",
                target_guild_id="g1",
                target_guild_name="Squad",
                target_channel_id="c1",
                target_channel_name="Voz",
            )

            class _LiveFakeClient:
                supports_live_events = True

                def __init__(self) -> None:
                    self.subscribed: list[str] = []
                    self.closed = False

                def is_alive(self) -> bool:
                    return not self.closed

                def drain_pending(self, max_frames: int = 32, on_event=None) -> None:
                    _ = (max_frames, on_event)

                def subscribe(self, event_name: str, args=None, timeout_sec: float = 4.0, cancel_event=None, on_event=None):
                    _ = (args, timeout_sec, cancel_event, on_event)
                    self.subscribed.append(event_name)
                    return {"cmd": "SUBSCRIBE", "evt": event_name}

                def poll_events(self, on_event, max_frames: int = 16) -> int:
                    _ = max_frames
                    on_event("VOICE_SETTINGS_UPDATE", {"mute": True, "deaf": True})
                    on_event("VOICE_CHANNEL_SELECT", {"channel_id": "c1", "guild_id": "g1"})
                    return 2

                def close(self) -> None:
                    self.closed = True

            fake = _LiveFakeClient()
            with mock.patch.object(svc, "_open_authenticated_client", return_value=fake):
                with svc._ipc_lock:
                    svc._get_or_open_client_locked(allow_interactive_auth=False, timeout_sec=2.0)
                pump_events(0.02)
                self.assertEqual(fake.subscribed, ["VOICE_SETTINGS_UPDATE", "VOICE_CHANNEL_SELECT"])
                self.assertTrue(svc._live_event_timer.isActive())

                n = svc.drain_live_events_nonblocking()
                self.assertEqual(n, 2)
                pump_events(0.02)
                self.assertTrue(svc.last_voice_state.connected)
                self.assertTrue(svc.last_voice_state.in_call)
                self.assertTrue(svc.last_voice_state.muted)
                self.assertTrue(svc.last_voice_state.deafened)
                self.assertEqual(svc.last_voice_state.channel_name, "Voz")
                self.assertEqual(svc.last_voice_state.guild_name, "Squad")
        finally:
            svc.shutdown()
            self.assertFalse(svc._live_event_timer.isActive())
            st.close()

    def test_ipc_client_poll_events_dispatches_frames(self) -> None:
        cli = _DiscordIpcClient()
        cli._handle = 99
        frame = encode_ipc_frame(1, {"cmd": "DISPATCH", "evt": "VOICE_SETTINGS_UPDATE", "data": {"mute": True, "deaf": False}})
        seen: list[tuple[str, dict]] = []
        with (
            mock.patch.object(cli, "_available_bytes", side_effect=[len(frame), 0]),
            mock.patch.object(cli, "read_frame", return_value=(1, {"cmd": "DISPATCH", "evt": "VOICE_SETTINGS_UPDATE", "data": {"mute": True, "deaf": False}})),
        ):
            cnt = cli.poll_events(lambda e, d: seen.append((e, d)))
        self.assertEqual(cnt, 1)
        self.assertEqual(seen, [("VOICE_SETTINGS_UPDATE", {"mute": True, "deaf": False})])

    def test_close_discord_cleanly_exits_fast_after_wm_close(self) -> None:
        t0 = time.monotonic()
        with (
            mock.patch("app.services.discord_ipc._find_discord_pids", side_effect=[[101, 202], []]),
            mock.patch.object(discord_ipc._user32, "EnumWindows", return_value=True),
            mock.patch.object(discord_ipc._kernel32, "OpenProcess") as m_open,
        ):
            self.assertTrue(close_discord_cleanly())
            m_open.assert_not_called()
        self.assertLess(time.monotonic() - t0, 0.25)

    def test_shared_foreground_sampler_avoids_duplicate_read_and_hook(self) -> None:
        sys_mon = SystemMonitorService()
        ctx_svc = ContextService(foreground_monitor=sys_mon)
        contexts = []
        ctx_svc.context_changed.connect(contexts.append)
        try:
            with (
                mock.patch.object(sys_mon, "_install_foreground_hook") as m_sys_hook,
                mock.patch("app.services.context_service.ctypes.windll.user32.SetWinEventHook", return_value=12345) as m_ctx_hook,
                mock.patch("app.services.context_service.ctypes.windll.user32.UnhookWinEvent"),
                mock.patch("app.services.context_service._read_foreground_exe_and_title") as m_read,
            ):
                ctx_svc.start()
                m_sys_hook.assert_called_once()
                # Solo debe instalarse EVENT_OBJECT_NAMECHANGE (0x800C), NO EVENT_SYSTEM_FOREGROUND (0x0003)
                self.assertEqual(m_ctx_hook.call_count, 1)
                self.assertEqual(m_ctx_hook.call_args.args[0], 0x800C)

                snap = ForegroundSnapshot(
                    hwnd=55,
                    exe_name="code.exe",
                    exe_path=r"c:\vscode\code.exe",
                    window_title="main.py - Visual Studio Code",
                    pid=4242,
                )
                sys_mon.foreground_changed.emit(snap)
                ctx_svc._poll_foreground()
                m_read.assert_not_called()
                self.assertEqual(ctx_svc.current_context.kind, "coding")
                self.assertTrue(contexts)
        finally:
            ctx_svc.stop()
            sys_mon.stop()


if __name__ == "__main__":
    unittest.main()
