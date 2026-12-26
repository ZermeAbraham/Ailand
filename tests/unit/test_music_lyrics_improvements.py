"""Pruebas unitarias de mejoras de Música y Letras (Opción B)."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QWheelEvent

from app.services.lyrics_service import LyricLine, LyricsService, make_cache_key, select_best_lrclib_result
from app.services.media_service import MediaService
from app.storage import StorageManager
from app.themes import get_theme
from app.ui.music_tab import MusicTab, SyncedLyricsWidget
from tests._qt_helpers import ensure_qapp


class MusicLyricsImprovementsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        ensure_qapp()

    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)
        self.storage = StorageManager(db_path=self.tmp / "music_b.db")

    def tearDown(self) -> None:
        self.storage.close()
        self._td.cleanup()

    def test_select_best_lrclib_result_scores_artist_and_duration(self) -> None:
        candidates = [
            {
                "trackName": "Midnight City (Live at Festival)",
                "artistName": "Other Band",
                "duration": 310,
                "syncedLyrics": "[00:00.00] wrong",
            },
            {
                "trackName": "Midnight City",
                "artistName": "M83",
                "duration": 244,
                "syncedLyrics": "[00:00.00] right",
            },
            {
                "trackName": "Midnight City",
                "artistName": "M83",
                "duration": 243,
                "plainLyrics": "plain only",
            },
        ]
        best = select_best_lrclib_result(candidates, "Midnight City", "M83", 243)
        self.assertIsNotNone(best)
        assert best is not None
        self.assertEqual(best["syncedLyrics"], "[00:00.00] right")

        unrelated = [
            {
                "trackName": "Completely Different Song",
                "artistName": "Random",
                "duration": 240,
                "syncedLyrics": "[00:00.00] nope",
            }
        ]
        self.assertIsNone(select_best_lrclib_result(unrelated, "Midnight City", "M83", 243))

    def test_negative_cache_and_force_refresh_preserves_offset(self) -> None:
        ls = LyricsService(self.storage)
        emitted: list[tuple] = []
        ls.lyrics_ready.connect(lambda *args: emitted.append(args))

        cache_key = make_cache_key("Unknown Song", "Indie Artist")
        ls._fetch_worker(ls._active_request_id, cache_key, "Unknown Song", "Indie Artist", 180)
        self.assertIn(cache_key, ls._miss_cache)

        # Segunda llamada normal no debe lanzar hilo ni red
        with mock.patch("app.services.lyrics_service.http_get_json") as m_get:
            ls.fetch_lyrics("Unknown Song", "Indie Artist", 180)
        self.assertEqual(m_get.call_count, 0)
        self.assertIn("caché", emitted[-1][4])

        # Guardar offset previo y comprobar que force_refresh lo conserva y limpia miss cache
        self.storage.set_lyrics_cache(cache_key, "[00:01.00] Old", "", 750)
        with mock.patch(
            "app.services.lyrics_service.http_get_json",
            return_value=(200, {"syncedLyrics": "[00:01.00] Fresh"}),
        ):
            ls._fetch_worker(ls._active_request_id, cache_key, "Unknown Song", "Indie Artist", 180, 750)
        self.assertNotIn(cache_key, ls._miss_cache)
        cached = self.storage.get_lyrics_cache(cache_key)
        self.assertIsNotNone(cached)
        assert cached is not None
        self.assertEqual(int(cached["offset_ms"]), 750)
        self.assertEqual(emitted[-1][3], 750)
        ls.shutdown()

    def test_import_lrc_preserves_offset_and_rejects_oversized(self) -> None:
        ls = LyricsService(self.storage)
        cache_key = make_cache_key("Track", "Artist")
        self.storage.set_lyrics_cache(cache_key, "[00:00.00] Viejo", "", -400)
        ls._miss_cache[cache_key] = 123.0

        good_lrc = self.tmp / "good.lrc"
        good_lrc.write_text("[00:02.00] Linea uno\n[00:05.00] Linea dos\n", encoding="utf-8")
        parsed, _raw = ls.import_lrc_file(cache_key, str(good_lrc))
        self.assertEqual(len(parsed), 2)
        self.assertNotIn(cache_key, ls._miss_cache)
        cached = self.storage.get_lyrics_cache(cache_key)
        assert cached is not None
        self.assertEqual(int(cached["offset_ms"]), -400)

        huge_lrc = self.tmp / "huge.lrc"
        huge_lrc.write_text("x" * (ls._MAX_LRC_FILE_BYTES + 10), encoding="utf-8")
        parsed_huge, raw_huge = ls.import_lrc_file(cache_key, str(huge_lrc))
        self.assertEqual(parsed_huge, [])
        self.assertEqual(raw_huge, "")
        ls.shutdown()

    def test_synced_lyrics_manual_scroll_pause_resume_and_copy(self) -> None:
        lw = SyncedLyricsWidget()
        lw.resize(420, 220)
        lines = [
            LyricLine(time_ms=i * 2000, text="♪" if i == 1 else f"Verso largo de prueba numero {i} " * 2)
            for i in range(25)
        ]
        lw.set_lyrics(lines, "", "Sincronizada")
        lw.set_active_index(10)
        lw._scroll_anim.stop()
        lw._scroll_y = lw._center_scroll_for_index(10)

        states: list[bool] = []
        lw.manual_scroll_changed.connect(states.append)

        ev = QWheelEvent(
            QPointF(50, 50),
            QPointF(50, 50),
            QPointF(0, 0).toPoint(),
            QPointF(0, -120).toPoint(),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        )
        lw.wheelEvent(ev)
        self.assertTrue(lw.is_manual_scroll_active())
        self.assertTrue(states[-1])
        manual_y = lw._scroll_y

        # Al cambiar de verso durante pausa manual, no secuestra el scroll
        lw.set_active_index(15)
        self.assertEqual(lw._scroll_y, manual_y)

        # Texto copiable (verso actual y completo excluyendo '♪')
        self.assertIn("numero 15", lw.get_copyable_text(current_only=True))
        full_txt = lw.get_copyable_text(current_only=False)
        self.assertNotIn("♪", full_txt)
        self.assertEqual(len(full_txt.splitlines()), 24)

        # Render con verso activo largo no crashea
        lw.show()
        self.assertFalse(lw.grab().isNull())
        lw.resume_auto_scroll()
        self.assertFalse(lw.is_manual_scroll_active())
        self.assertFalse(states[-1])
        lw.cleanup()
        lw.close()

    def test_music_tab_controls_themes_and_multisession_badge(self) -> None:
        deltas: list[int] = []
        resets: list[bool] = []
        refetches: list[bool] = []
        copied: list[str] = []
        selected: list[str] = []

        mt = MusicTab(
            on_play_pause=lambda: None,
            on_prev=lambda: None,
            on_next=lambda: None,
            on_seek=lambda _ms: None,
            on_volume_action=lambda _a: None,
            on_offset_delta=deltas.append,
            on_import_lrc=lambda _p: None,
            on_dialog_state=lambda _f: None,
            on_toggle_lyrics=lambda _v: None,
            on_refetch_lyrics=lambda: refetches.append(True),
            on_reset_offset=lambda: resets.append(True),
            on_copy_lyrics=copied.append,
            on_select_session=selected.append,
        )
        self.assertEqual(mt.styleSheet(), "")
        self.assertEqual(mt.hero.styleSheet(), "")
        for theme_id in ("album_aura", "minimal_snow"):
            mt.apply_theme(get_theme(theme_id))

        mt.update_lyrics_view([LyricLine(0, "Hola mundo")], "", 200, "Sincronizada")
        self.assertFalse(mt.btn_offset_reset.isHidden())
        mt.btn_offset_reset.click()
        self.assertEqual(resets, [True])

        mt.btn_refetch_lyrics.click()
        self.assertEqual(refetches, [True])

        mt.btn_copy_lyrics.click()
        self.assertEqual(copied, ["Hola mundo"])

        mt.update_offset_display(0)
        self.assertTrue(mt.btn_offset_reset.isHidden())

        mt.set_available_sessions(
            [
                {"aumid": "Spotify", "app_name": "Spotify", "is_playing": True, "is_current": True},
                {"aumid": "Chrome", "app_name": "Chrome", "is_playing": False, "is_current": False},
            ]
        )
        self.assertIn("▼", mt.source_badge.text())
        mt.cleanup()
        mt.close()

    def test_media_service_select_session_and_copy(self) -> None:
        ms = MediaService()
        try:
            ms.select_session("SpotifyAB.SpotifyMusic")
            self.assertEqual(ms._preferred_aumid, "SpotifyAB.SpotifyMusic")
            ms._available_sessions = [{"aumid": "A", "app_name": "App A", "is_playing": False, "is_current": True}]
            snap_list = ms.available_sessions
            snap_list[0]["app_name"] = "MUTATED"
            self.assertEqual(ms.available_sessions[0]["app_name"], "App A")
            ms.select_session("")
            self.assertEqual(ms._preferred_aumid, "")
        finally:
            ms.shutdown()


if __name__ == "__main__":
    unittest.main()
