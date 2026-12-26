"""Servicio Pomodoro con temporizador monotónico sin deriva, tareas vinculadas y campana WAV."""

from __future__ import annotations

import math
import struct
import time
import wave
import winsound
from datetime import date
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QObject, QTimer, Signal

from app.config import DEMO_DIR, ensure_directories
from app.storage import StorageManager


def _ensure_chime_wav() -> Path:
    ensure_directories()
    chime_path = DEMO_DIR / "pomodoro_chime.wav"
    if not chime_path.exists():
        sr = 22050
        dur = 1.1
        frames = int(sr * dur)
        buf = bytearray()
        for i in range(frames):
            t = i / sr
            env = math.exp(-3.8 * t) * min(1.0, t / 0.02)
            val = (
                0.55 * math.sin(2 * math.pi * 880.0 * t)
                + 0.30 * math.sin(2 * math.pi * 1318.5 * t)
                + 0.15 * math.sin(2 * math.pi * 1760.0 * t)
            ) * env * 0.45
            s = int(max(-0.95, min(0.95, val)) * 32767)
            buf.extend(struct.pack("<h", s))
        with wave.open(str(chime_path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sr)
            wf.writeframes(bytes(buf))
    return chime_path


class PomodoroService(QObject):
    """Temporizador Pomodoro con modos Enfoque, Descanso Corto y Descanso Largo."""

    tick = Signal(int, int, str, bool)  # remaining_sec, total_sec, mode, is_running
    session_completed = Signal(str, int)  # completed_mode, total_focus_sessions
    linked_task_completed = Signal(int, str)  # todo_id, title

    MODE_LABELS = {
        "focus": "Enfoque",
        "short_break": "Descanso Corto",
        "long_break": "Descanso Largo",
    }

    MAX_SESSION_SEC = 180 * 60

    def __init__(self, storage: StorageManager, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self.storage = storage
        self.durations_min = {
            "focus": int(storage.get_setting("pomo_focus_min", 25)),
            "short_break": int(storage.get_setting("pomo_short_min", 5)),
            "long_break": int(storage.get_setting("pomo_long_min", 15)),
        }
        self.mode = "focus"
        self.total_sec = self.durations_min[self.mode] * 60
        self.remaining_sec = self.total_sec
        self.is_running = False
        self.linked_task = ""
        self.linked_task_id: Optional[int] = None

        today = self._today_iso()
        saved_date = str(storage.get_setting("pomo_sessions_date", "") or "")
        if saved_date == today:
            self.sessions_today = int(storage.get_setting("pomo_sessions_today", 0) or 0)
            self._sessions_date = today
        else:
            self.sessions_today = 0
            self._sessions_date = today
            storage.set_setting("pomo_sessions_today", 0)
            storage.set_setting("pomo_sessions_date", today)

        self.mute_chime = bool(storage.get_setting("pomo_mute_chime", False))
        self.auto_start_break = bool(storage.get_setting("pomo_auto_start_break", False))
        self.complete_task_on_finish = bool(
            storage.get_setting("pomo_complete_task_on_finish", False)
        )
        self._end_mono = 0.0

        self._timer = QTimer(self)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self._on_timer)

    @staticmethod
    def _today_iso() -> str:
        return date.today().isoformat()

    def _ensure_current_day(self) -> bool:
        today = self._today_iso()
        if self._sessions_date != today:
            self.sessions_today = 0
            self._sessions_date = today
            if not self.storage.is_closed:
                self.storage.set_setting("pomo_sessions_today", 0)
                self.storage.set_setting("pomo_sessions_date", today)
            return True
        return False

    def set_mute_chime(self, enabled: bool) -> None:
        self.mute_chime = bool(enabled)
        if not self.storage.is_closed:
            self.storage.set_setting("pomo_mute_chime", self.mute_chime)

    def set_auto_start_break(self, enabled: bool) -> None:
        self.auto_start_break = bool(enabled)
        if not self.storage.is_closed:
            self.storage.set_setting("pomo_auto_start_break", self.auto_start_break)

    def set_complete_task_on_finish(self, enabled: bool) -> None:
        self.complete_task_on_finish = bool(enabled)
        if not self.storage.is_closed:
            self.storage.set_setting("pomo_complete_task_on_finish", self.complete_task_on_finish)

    def set_mode(self, mode: str) -> None:
        if mode not in self.durations_min:
            return
        self.is_running = False
        self._timer.stop()
        self.mode = mode
        self.total_sec = max(60, self.durations_min[mode] * 60)
        self.remaining_sec = self.total_sec
        self.tick.emit(self.remaining_sec, self.total_sec, self.mode, False)

    def update_duration(self, mode: str, minutes: int) -> None:
        if mode not in self.durations_min:
            return
        mins = max(1, min(90, int(minutes)))
        self.durations_min[mode] = mins
        key_map = {
            "focus": "pomo_focus_min",
            "short_break": "pomo_short_min",
            "long_break": "pomo_long_min",
        }
        self.storage.set_setting(key_map[mode], mins)
        if self.mode == mode and not self.is_running:
            self.set_mode(mode)

    def add_minutes(self, minutes: int = 5) -> None:
        delta = int(minutes) * 60
        if delta <= 0:
            return
        if self.is_running:
            rem = max(0, int(math.ceil(self._end_mono - time.monotonic())))
            self.remaining_sec = min(self.MAX_SESSION_SEC, rem + delta)
            self._end_mono = time.monotonic() + self.remaining_sec
        else:
            self.remaining_sec = min(self.MAX_SESSION_SEC, self.remaining_sec + delta)
        self.total_sec = min(self.MAX_SESSION_SEC, max(self.total_sec + delta, self.remaining_sec))
        self.tick.emit(self.remaining_sec, self.total_sec, self.mode, self.is_running)

    def skip_phase(self) -> str:
        self._ensure_current_day()
        next_mode = "short_break" if self.mode == "focus" else "focus"
        self.set_mode(next_mode)
        return next_mode

    def toggle_start_pause(self) -> None:
        if self.is_running:
            self.pause()
        else:
            self.start()

    def start(self) -> None:
        self._ensure_current_day()
        if self.remaining_sec <= 0:
            self.remaining_sec = self.total_sec
        self._end_mono = time.monotonic() + self.remaining_sec
        self.is_running = True
        self._timer.start()
        self.tick.emit(self.remaining_sec, self.total_sec, self.mode, True)

    def pause(self) -> None:
        if self.is_running:
            self.remaining_sec = max(0, int(round(self._end_mono - time.monotonic())))
        self.is_running = False
        self._timer.stop()
        self.tick.emit(self.remaining_sec, self.total_sec, self.mode, False)

    def reset(self) -> None:
        self.set_mode(self.mode)

    def shutdown(self) -> None:
        self.is_running = False
        self._timer.stop()

    def set_linked_task(self, title: str, task_id: Optional[int] = None) -> None:
        self.linked_task = (title or "").strip()
        self.linked_task_id = int(task_id) if task_id is not None else None

    def formatted_time(self) -> str:
        m, s = divmod(max(0, self.remaining_sec), 60)
        return f"{m:02d}:{s:02d}"

    def _complete_linked_task(self) -> None:
        if self.storage.is_closed:
            return
        task_id = self.linked_task_id
        title = self.linked_task
        if task_id is None and title:
            for row in self.storage.list_todos("pending"):
                if str(row.get("title") or "").strip() == title:
                    task_id = int(row["id"])
                    break
        if task_id is None:
            return
        row = self.storage.get_todo(task_id)
        if row is not None and not row.get("completed"):
            if self.storage.set_todo_completed(task_id, True):
                completed_title = str(row.get("title") or title)
                self.linked_task = ""
                self.linked_task_id = None
                self.linked_task_completed.emit(task_id, completed_title)

    def _on_timer(self) -> None:
        if not self.is_running:
            return
        rem = int(math.ceil(self._end_mono - time.monotonic()))
        if rem <= 0:
            self._ensure_current_day()
            self.remaining_sec = 0
            self.is_running = False
            self._timer.stop()
            self._play_chime()
            completed_mode = self.mode
            if completed_mode == "focus":
                self.sessions_today += 1
                if not self.storage.is_closed:
                    self.storage.set_setting("pomo_sessions_today", self.sessions_today)
                    self.storage.set_setting("pomo_sessions_date", self._sessions_date)
                if self.complete_task_on_finish:
                    self._complete_linked_task()
                next_mode = "long_break" if (self.sessions_today % 4 == 0) else "short_break"
            else:
                next_mode = "focus"
            self.tick.emit(0, self.total_sec, completed_mode, False)
            self.session_completed.emit(completed_mode, self.sessions_today)
            self.set_mode(next_mode)
            if completed_mode == "focus" and self.auto_start_break:
                self.start()
            return

        if rem != self.remaining_sec:
            self.remaining_sec = rem
            self.tick.emit(self.remaining_sec, self.total_sec, self.mode, True)

    def _play_chime(self) -> None:
        if self.mute_chime:
            return
        try:
            chime = _ensure_chime_wav()
            winsound.PlaySound(
                str(chime),
                winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT,
            )
        except Exception:
            pass
