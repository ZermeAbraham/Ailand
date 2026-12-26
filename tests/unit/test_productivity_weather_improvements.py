"""Pruebas unitarias de mejoras de Productividad y Clima (Opción A)."""

from __future__ import annotations

import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QPushButton

from app.services.pomodoro_service import PomodoroService
from app.services.weather_service import WeatherService
from app.storage import StorageManager
from app.themes import get_theme
from app.ui.pomodoro_tab import PomodoroTab
from app.ui.todos_tab import TodosTab
from app.ui.weather_tab import WeatherTab
from tests._qt_helpers import ensure_qapp, pump_events


class ProductivityWeatherImprovementsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        ensure_qapp()

    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)
        self.storage = StorageManager(db_path=self.tmp / "prod_a.db")

    def tearDown(self) -> None:
        self.storage.close()
        self._td.cleanup()

    def test_pomodoro_daily_reset_and_persistence(self) -> None:
        # Valor legado sin fecha debe reiniciarse a 0
        self.storage.set_setting("pomo_sessions_today", 5)
        with mock.patch.object(PomodoroService, "_today_iso", return_value="2026-12-26"):
            pomo = PomodoroService(self.storage)
            self.assertEqual(pomo.sessions_today, 0)
            self.assertEqual(self.storage.get_setting("pomo_sessions_date"), "2026-12-26")

            # Completar una sesión incrementa y persiste fecha + contador
            pomo.set_mode("focus")
            pomo.set_mute_chime(True)
            pomo.is_running = True
            pomo._end_mono = time.monotonic() - 1.0
            with mock.patch("app.services.pomodoro_service.winsound.PlaySound") as m_sound:
                pomo._on_timer()
                m_sound.assert_not_called()
            self.assertEqual(pomo.sessions_today, 1)
            self.assertEqual(self.storage.get_setting("pomo_sessions_today"), 1)
            self.assertEqual(self.storage.get_setting("pomo_sessions_date"), "2026-12-26")
            pomo.shutdown()

        # Al cargar al día siguiente se reinicia automáticamente
        with mock.patch.object(PomodoroService, "_today_iso", return_value="2026-12-27"):
            pomo_next = PomodoroService(self.storage)
            self.assertEqual(pomo_next.sessions_today, 0)
            self.assertEqual(self.storage.get_setting("pomo_sessions_today"), 0)
            self.assertEqual(self.storage.get_setting("pomo_sessions_date"), "2026-12-27")
            pomo_next.shutdown()

    def test_pomodoro_add_minutes_skip_auto_break_and_complete_task(self) -> None:
        tid = self.storage.add_todo("Terminar informe", "alta")
        completed_events: list[tuple[int, str]] = []

        pomo = PomodoroService(self.storage)
        pomo.linked_task_completed.connect(lambda i, t: completed_events.append((i, t)))
        pomo.set_mute_chime(True)
        pomo.set_auto_start_break(True)
        pomo.set_complete_task_on_finish(True)
        pomo.set_mode("focus")

        # +5 min pausado y corriendo
        base_rem = pomo.remaining_sec
        pomo.add_minutes(5)
        self.assertEqual(pomo.remaining_sec, base_rem + 300)
        pomo.start()
        end_before = pomo._end_mono
        pomo.add_minutes(5)
        self.assertGreater(pomo._end_mono, end_before + 295.0)
        pomo.pause()

        # Saltar fase no incrementa sesiones ni completa tarea
        nxt = pomo.skip_phase()
        self.assertEqual(nxt, "short_break")
        self.assertEqual(pomo.sessions_today, 0)
        self.assertEqual(pomo.skip_phase(), "focus")
        row_still = self.storage.get_todo(tid)
        assert row_still is not None
        self.assertEqual(row_still["completed"], 0)

        # Completar enfoque con tarea vinculada -> completa tarea y auto-inicia descanso
        pomo.set_linked_task("Terminar informe", tid)
        pomo.is_running = True
        pomo._end_mono = time.monotonic() - 1.0
        pomo._on_timer()

        self.assertEqual(pomo.sessions_today, 1)
        self.assertEqual(completed_events, [(tid, "Terminar informe")])
        row_done = self.storage.get_todo(tid)
        assert row_done is not None
        self.assertEqual(row_done["completed"], 1)
        self.assertEqual(pomo.mode, "short_break")
        self.assertTrue(pomo.is_running)
        pomo.shutdown()

    def test_pomodoro_tab_controls_and_themes(self) -> None:
        tid = self.storage.add_todo("Repasar PR", "media")
        pomo = PomodoroService(self.storage)
        tab = PomodoroTab(pomo, self.storage)
        try:
            for theme_id in ("album_aura", "minimal_snow"):
                tab.apply_theme(get_theme(theme_id))

            before = pomo.remaining_sec
            tab.btn_add_5.click()
            self.assertEqual(pomo.remaining_sec, before + 300)

            tab.btn_skip.click()
            self.assertEqual(pomo.mode, "short_break")

            tab.chk_mute.setChecked(True)
            tab.chk_auto_break.setChecked(True)
            tab.chk_complete_task.setChecked(True)
            self.assertTrue(pomo.mute_chime)
            self.assertTrue(pomo.auto_start_break)
            self.assertTrue(pomo.complete_task_on_finish)

            tab.select_task(tid, "Repasar PR")
            self.assertEqual(pomo.linked_task_id, tid)
            self.assertEqual(pomo.linked_task, "Repasar PR")
        finally:
            tab.cleanup()
            tab.close()
            pomo.shutdown()

    def test_todos_tab_single_initial_refresh(self) -> None:
        # 1) Uso diferido (como HubFactory): apply_theme ejecuta refresh exactamente 1 vez
        with mock.patch.object(TodosTab, "refresh", autospec=True, wraps=TodosTab.refresh) as m_ref:
            tab = TodosTab(
                self.storage,
                on_changed=lambda: None,
                defer_initial_refresh=True,
            )
            self.assertEqual(m_ref.call_count, 0)
            tab.apply_theme(get_theme("album_aura"))
            self.assertEqual(m_ref.call_count, 1)
            # Segunda llamada con mismo is_dark no repite refresh
            tab.apply_theme(get_theme("liquid_glass"))
            self.assertEqual(m_ref.call_count, 1)
            tab.cleanup()
            tab.close()

        # 2) Uso standalone con tema oscuro: __init__ refresca 1 vez y apply_theme oscuro no duplica
        with mock.patch.object(TodosTab, "refresh", autospec=True, wraps=TodosTab.refresh) as m_ref2:
            tab2 = TodosTab(self.storage, on_changed=lambda: None)
            self.assertEqual(m_ref2.call_count, 1)
            tab2.apply_theme(get_theme("album_aura"))
            self.assertEqual(m_ref2.call_count, 1)
            tab2.cleanup()
            tab2.close()

    def test_todos_tab_inline_edit_focus_pomodoro_and_undo(self) -> None:
        tid = self.storage.add_todo("Escribir tests", "baja")
        focused: list[tuple[int, str]] = []
        changed_calls: list[int] = []

        tab = TodosTab(
            self.storage,
            on_changed=lambda: changed_calls.append(1),
            on_focus_pomodoro=lambda i, t: focused.append((i, t)),
        )
        try:
            tab.apply_theme(get_theme("minimal_snow"))

            # Botón Enfocar en Pomodoro
            focus_btn = next(
                b for b in tab.findChildren(QPushButton) if b.toolTip() == "Enfocar en Pomodoro"
            )
            focus_btn.click()
            self.assertEqual(focused, [(tid, "Escribir tests")])

            # Edición inline (título y prioridad)
            tab._start_edit(tid)
            assert tab._active_edit_input is not None
            assert tab._active_edit_prio is not None
            tab._active_edit_input.setText("Escribir tests completos")
            tab._active_edit_prio.setCurrentIndex(tab._active_edit_prio.findData("alta"))
            tab._commit_edit(tid, tab._active_edit_input, tab._active_edit_prio)
            updated = self.storage.get_todo(tid)
            assert updated is not None
            self.assertEqual(updated["title"], "Escribir tests completos")
            self.assertEqual(updated["priority"], "alta")

            # Escape cancela edición sin modificar
            tab._start_edit(tid)
            assert tab._active_edit_input is not None
            tab._active_edit_input.setText("NO GUARDAR")
            esc_ev = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
            tab._active_edit_input.keyPressEvent(esc_ev)
            self.assertIsNone(tab._editing_todo_id)
            still = self.storage.get_todo(tid)
            assert still is not None
            self.assertEqual(still["title"], "Escribir tests completos")

            # Eliminar una tarea y deshacer
            tab._delete_todo(tid)
            self.assertEqual(self.storage.todo_counts(), (0, 0))
            self.assertFalse(tab.undo_bar.isHidden())
            self.assertFalse(tab.btn_undo.isHidden())
            tab.btn_undo.click()
            self.assertEqual(self.storage.todo_counts(), (0, 1))
            self.assertTrue(tab.undo_bar.isHidden())

            # Limpiar completadas y deshacer
            tid_done = self.storage.add_todo("Ya hecha", "media")
            self.storage.set_todo_completed(tid_done, True)
            tab._clear_done()
            self.assertEqual(self.storage.todo_counts(), (0, 1))
            self.assertFalse(tab.undo_bar.isHidden())
            tab.btn_undo.click()
            self.assertEqual(self.storage.todo_counts(), (1, 2))
        finally:
            tab.cleanup()
            tab.close()
        active_timers = [t for t in tab.findChildren(QTimer) if t.isActive()]
        self.assertEqual(active_timers, [])

    def test_weather_timezone_alignment_and_hourly_is_day(self) -> None:
        ws = WeatherService(self.storage)
        self.storage.set_setting(
            "weather_city",
            {"name": "Tokyo", "region": "Tokyo, Japan", "latitude": 35.6762, "longitude": 139.6503},
        )
        fake_response = {
            "current": {
                "time": "2026-12-26T22:15",
                "temperature_2m": 10.2,
                "relative_humidity_2m": 60,
                "apparent_temperature": 8.7,
                "is_day": 0,
                "precipitation": 0.0,
                "weather_code": 0,
                "wind_speed_10m": 12.0,
            },
            "hourly": {
                "time": [
                    "2026-12-26T20:00",
                    "2026-12-26T21:00",
                    "2026-12-26T22:00",
                    "2026-12-26T23:00",
                    "2026-12-27T00:00",
                    "2026-12-27T06:00",
                    "2026-12-27T07:00",
                ],
                "temperature_2m": [11, 10.5, 10, 9, 8, 7, 9],
                "weather_code": [0, 0, 0, 1, 2, 0, 0],
                "is_day": [0, 0, 0, 0, 0, 0, 1],
            },
            "daily": {
                "time": ["2026-12-26"],
                "weather_code": [0],
                "temperature_2m_max": [14],
                "temperature_2m_min": [6],
                "precipitation_probability_max": [10],
            },
        }
        received: list[dict] = []
        ws.weather_updated.connect(received.append)
        with mock.patch("app.services.weather_service.http_get_json", return_value=(200, fake_response)) as m_get:
            ws._refresh_worker()
            params = m_get.call_args.kwargs.get("params", {})
            self.assertIn("is_day", params.get("hourly", ""))

        self.assertEqual(len(received), 1)
        payload = received[0]
        # Alineado a 22:00 (current.time de Tokio), no a la hora local del PC
        self.assertEqual(payload["hourly"][0]["hour"], "22:00")
        self.assertFalse(payload["hourly"][0]["is_day"])
        self.assertTrue(payload["hourly"][-1]["is_day"])
        ws.shutdown()

    def test_weather_tab_debounce_no_results_units_and_recents(self) -> None:
        ws = WeatherService(self.storage)
        ws.set_city("Madrid", "Madrid, España", 40.4168, -3.7038)
        ws.set_city("Tokyo", "Tokyo, Japan", 35.6762, 139.6503)
        ws._current_weather = {
            "city": "Tokyo",
            "region": "Tokyo, Japan",
            "latitude": 35.6762,
            "longitude": 139.6503,
            "temp": 20,
            "feels_like": 19,
            "humidity": 50,
            "wind_kmh": 8,
            "is_day": False,
            "code": 0,
            "condition": "Despejado",
            "hourly": [
                {"hour": "22:00", "temp": 20, "code": 0, "is_day": False},
                {"hour": "07:00", "temp": 18, "code": 0, "is_day": True},
            ],
            "daily": [{"day": "Hoy", "code": 0, "min": 10, "max": 25, "rain_prob": 0}],
            "unit": "C",
            "updated_str": "22:15",
            "offline": False,
        }

        tab = WeatherTab(ws)
        try:
            with mock.patch("app.ui.weather_tab.wmo_to_icon_name", wraps=lambda c, d=True: "weather_moon" if not d else "weather_sun") as m_ico:
                tab.apply_theme(get_theme("minimal_snow"))
                # Verifica que se pasa is_day=False para la hora nocturna
                self.assertIn(mock.call(0, False), m_ico.call_args_list)
                self.assertIn(mock.call(0, True), m_ico.call_args_list)

            # Toggle °C / °F
            self.assertEqual(tab.temp_lbl.text(), "20°C")
            tab.btn_unit.click()
            self.assertEqual(ws.get_unit(), "F")
            self.assertEqual(tab.btn_unit.text(), "°F")
            self.assertEqual(tab.temp_lbl.text(), "68°F")
            self.assertIn("66°F", tab.feels_lbl.text())

            # Chips de ciudades recientes visibles (Tokyo y Madrid)
            self.assertFalse(tab.recent_row_widget.isHidden())
            chip_texts = [b.text() for b in tab.recent_row_widget.findChildren(QPushButton)]
            self.assertIn("Madrid", chip_texts)
            self.assertIn("Tokyo", chip_texts)

            # Debounce + estado "Sin resultados"
            with mock.patch.object(ws, "search_cities") as m_search:
                tab.city_input.setText("XyzNoExiste")
                self.assertTrue(tab._search_timer.isActive())
                self.assertEqual(m_search.call_count, 0)
                tab._search_timer.stop()
                tab._do_search()
                m_search.assert_called_once_with("XyzNoExiste")
                tab.show_search_results([])
                self.assertFalse(tab.search_status_lbl.isHidden())
                self.assertIn("Sin resultados", tab.search_status_lbl.text())
                self.assertTrue(tab.results_list.isHidden())
        finally:
            tab.cleanup()
            tab.close()
            ws.shutdown()
            pump_events(0.02)

        active_timers = [t for t in tab.findChildren(QTimer) if t.isActive()]
        self.assertEqual(active_timers, [])

    def test_weather_service_shutdown_stops_ip_detection_and_joins_worker(self) -> None:
        # Caso 1: shutdown() antes de _detect_city_by_ip() no realiza llamadas HTTP
        ws1 = WeatherService(self.storage)
        ws1.shutdown()
        with mock.patch("app.services.weather_service.http_get_json") as m_http:
            ws1._detect_city_by_ip()
            self.assertEqual(m_http.call_count, 0)

        # Caso 2: shutdown() durante ipwho.is corta antes de llamar a ipapi.co
        ws2 = WeatherService(self.storage)
        called_urls: list[str] = []

        def _fake_ipwho(url, **_kwargs):
            called_urls.append(url)
            ws2.shutdown()
            return (200, {"success": False})

        with mock.patch("app.services.weather_service.http_get_json", side_effect=_fake_ipwho):
            ws2._detect_city_by_ip()
        self.assertEqual(len(called_urls), 1)
        self.assertIn("ipwho.is", called_urls[0])

        # Caso 3: refresh() con hilo activo y shutdown() inmediato deja cero hilos ailand-weather-refresh
        ws3 = WeatherService(self.storage)

        def _slow_http(*_args, **_kwargs):
            time.sleep(0.08)
            return (200, {})

        with mock.patch("app.services.weather_service.http_get_json", side_effect=_slow_http):
            ws3.refresh()
            time.sleep(0.01)
            ws3.shutdown()

        alive_weather = [
            t.name
            for t in threading.enumerate()
            if t.is_alive() and t.name == "ailand-weather-refresh"
        ]
        self.assertEqual(alive_weather, [])


if __name__ == "__main__":
    unittest.main()
