"""Servicio Pomodoro con temporizador monotónico sin deriva, tareas vinculadas y campana WAV."""

from __future__ import annotations

import math
import struct
import time
import wave
import winsound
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

    MODE_LABELS = {
        "focus": "Enfoque",
        "short_break": "Descanso Corto",
        "long_break": "Descanso Largo",
    }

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
        self.sessions_today = int(storage.get_setting("pomo_sessions_today", 0))
        self._end_mono = 0.0

        self._timer = QTimer(self)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self._on_timer)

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

    def toggle_start_pause(self) -> None:
        if self.is_running:
            self.pause()
        else:
            self.start()

    def start(self) -> None:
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

    def set_linked_task(self, title: str) -> None:
        self.linked_task = title.strip()

    def formatted_time(self) -> str:
        m, s = divmod(max(0, self.remaining_sec), 60)
        return f"{m:02d}:{s:02d}"

    def _on_timer(self) -> None:
        if not self.is_running:
            return
        rem = int(math.ceil(self._end_mono - time.monotonic()))
        if rem <= 0:
            self.remaining_sec = 0
            self.is_running = False
            self._timer.stop()
            self._play_chime()
            completed_mode = self.mode
            if completed_mode == "focus":
                self.sessions_today += 1
                self.storage.set_setting("pomo_sessions_today", self.sessions_today)
                next_mode = "long_break" if (self.sessions_today % 4 == 0) else "short_break"
            else:
                next_mode = "focus"
            self.tick.emit(0, self.total_sec, completed_mode, False)
            self.session_completed.emit(completed_mode, self.sessions_today)
            self.set_mode(next_mode)
            return

        if rem != self.remaining_sec:
            self.remaining_sec = rem
            self.tick.emit(self.remaining_sec, self.total_sec, self.mode, True)

    def _play_chime(self) -> None:
        try:
            chime = _ensure_chime_wav()
            winsound.PlaySound(
                str(chime),
                winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT,
            )
        except Exception:
            pass
