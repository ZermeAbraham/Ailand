"""Motor contextual ligero de Ailand: detecta actividad en primer plano y sugiere acciones discretas."""

from __future__ import annotations

import ctypes
import logging
import os
import time
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import QObject, Qt, QTimer, Signal

from app.services.win32_common import get_idle_seconds

log = logging.getLogger("ailand.context")

_EVENT_SYSTEM_FOREGROUND = 0x0003
_EVENT_OBJECT_NAMECHANGE = 0x800C
_WINEVENT_OUTOFCONTEXT = 0x0000
_WINEVENT_SKIPOWNPROCESS = 0x0002
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_FG_DEBOUNCE_MS = 420
_IDLE_HYSTERESIS_MS = 8000
_MEETING_CONFIRM_MS = 3500

STUDY_DWELL_SEC = 180.0       # 3 min en estudio/código antes de sugerir Pomodoro
LONG_SESSION_SEC = 3000.0     # 50 min de trabajo activo continuo antes de sugerir descanso
GLOBAL_SUGGESTION_GAP_SEC = 480.0  # 8 min mínimo entre sugerencias por permanencia
IDLE_RESET_SEC = 180.0        # 3 min sin interacción reinicia el contador de sesión larga

COOLDOWNS_SEC: dict[str, float] = {
    "study_pomodoro": 2700.0,       # 45 min
    "long_session_break": 3300.0,   # 55 min
    "meeting_pause_music": 1200.0,  # 20 min
}


@dataclass(frozen=True)
class ActivityContext:
    """Contexto de actividad actual detectado a partir de la ventana en primer plano."""

    kind: str  # "idle" | "study" | "coding" | "creative" | "writing" | "meeting"
    label: str
    icon_name: str
    accent_hex: str
    app_display: str


IDLE_CONTEXT = ActivityContext(
    kind="idle",
    label="",
    icon_name="",
    accent_hex="#E0526D",
    app_display="",
)


@dataclass(frozen=True)
class ContextualSuggestion:
    """Aviso discreto y accionable sugerido por el motor contextual."""

    kind: str  # "study_pomodoro" | "long_session_break" | "meeting_pause_music"
    title: str
    subtitle: str
    category: str
    primary_label: str
    secondary_label: str
    action_id: str  # "start_pomodoro" | "start_break" | "pause_music"


_STUDY_EXES: dict[str, str] = {
    "obsidian.exe": "Obsidian",
    "notion.exe": "Notion",
    "anki.exe": "Anki",
    "onenote.exe": "OneNote",
    "zotero.exe": "Zotero",
    "acrobat.exe": "Acrobat",
    "acrord32.exe": "Acrobat",
    "foxitpdfreader.exe": "Foxit PDF",
    "sumatrapdf.exe": "SumatraPDF",
    "calibre.exe": "Calibre",
    "goodnotes.exe": "Goodnotes",
    "logseq.exe": "Logseq",
}

_CODING_EXES: dict[str, str] = {
    "code.exe": "VS Code",
    "cursor.exe": "Cursor",
    "windsurf.exe": "Windsurf",
    "devenv.exe": "Visual Studio",
    "pycharm64.exe": "PyCharm",
    "idea64.exe": "IntelliJ IDEA",
    "webstorm64.exe": "WebStorm",
    "clion64.exe": "CLion",
    "rider64.exe": "Rider",
    "androidstudio64.exe": "Android Studio",
    "zed.exe": "Zed",
    "sublime_text.exe": "Sublime Text",
    "windowsterminal.exe": "Terminal",
    "wt.exe": "Terminal",
    "postman.exe": "Postman",
    "antigravity.exe": "Antigravity",
}

_CREATIVE_EXES: dict[str, str] = {
    "photoshop.exe": "Photoshop",
    "illustrator.exe": "Illustrator",
    "afterfx.exe": "After Effects",
    "adobe premiere pro.exe": "Premiere Pro",
    "resolve.exe": "DaVinci Resolve",
    "blender.exe": "Blender",
    "figma.exe": "Figma",
    "krita.exe": "Krita",
    "gimp-2.10.exe": "GIMP",
    "inkscape.exe": "Inkscape",
    "capcut.exe": "CapCut",
    "fl64.exe": "FL Studio",
    "ableton live.exe": "Ableton Live",
    "audacity.exe": "Audacity",
    "obs64.exe": "OBS Studio",
}

_WRITING_EXES: dict[str, str] = {
    "winword.exe": "Word",
    "powerpnt.exe": "PowerPoint",
    "excel.exe": "Excel",
    "soffice.bin": "LibreOffice",
    "notepad++.exe": "Notepad++",
    "typora.exe": "Typora",
    "scrivener.exe": "Scrivener",
}

_MEETING_EXES: dict[str, str] = {
    "zoom.exe": "Zoom",
    "teams.exe": "Teams",
    "ms-teams.exe": "Teams",
    "webex.exe": "Webex",
}

_BROWSER_EXES: dict[str, str] = {
    "chrome.exe": "Chrome",
    "msedge.exe": "Edge",
    "firefox.exe": "Firefox",
    "brave.exe": "Brave",
    "opera.exe": "Opera",
    "opera_gx.exe": "Opera GX",
    "vivaldi.exe": "Vivaldi",
    "arc.exe": "Arc",
}

_MEETING_KEYWORDS: tuple[str, ...] = (
    "google meet",
    "meet.google",
    "zoom meeting",
    "microsoft teams",
    "huddle",
)
_STUDY_KEYWORDS: tuple[str, ...] = (
    "wikipedia",
    "coursera",
    "udemy",
    "edx",
    "khan academy",
    "scholar",
    "arxiv",
    "canvas",
    "moodle",
    "classroom",
    "notion",
    "quizlet",
    "duolingo",
    "overleaf",
    "platzi",
    "apuntes",
    "tesis",
    ".pdf",
)
_CODING_KEYWORDS: tuple[str, ...] = (
    "github",
    "gitlab",
    "stackoverflow",
    "localhost",
    "mdn",
    "leetcode",
    "docs.python",
)
_CREATIVE_KEYWORDS: tuple[str, ...] = (
    "figma",
    "canva",
    "photopea",
    "excalidraw",
    "miro",
)
_WRITING_KEYWORDS: tuple[str, ...] = (
    "google docs",
    "documentos de google",
    "google sheets",
)


def classify_foreground_activity(exe_name: str, window_title: str = "") -> ActivityContext:
    """Clasifica de forma pura el contexto activo a partir del ejecutable y título (solo en RAM)."""
    low_exe = (exe_name or "").strip().lower()
    if not low_exe:
        return IDLE_CONTEXT

    if low_exe in _MEETING_EXES:
        return ActivityContext("meeting", "En llamada", "video", "#F59E0B", _MEETING_EXES[low_exe])
    if low_exe in _STUDY_EXES:
        return ActivityContext("study", "Estudio", "book", "#E0526D", _STUDY_EXES[low_exe])
    if low_exe in _CODING_EXES:
        return ActivityContext("coding", "Código", "code", "#6BA4C8", _CODING_EXES[low_exe])
    if low_exe in _CREATIVE_EXES:
        return ActivityContext("creative", "Diseño", "palette", "#C084FC", _CREATIVE_EXES[low_exe])
    if low_exe in _WRITING_EXES:
        return ActivityContext("writing", "Notas", "edit", "#6FCF97", _WRITING_EXES[low_exe])

    if low_exe in _BROWSER_EXES:
        low_title = (window_title or "").strip().lower()
        app_lbl = _BROWSER_EXES[low_exe]
        if low_title:
            if any(k in low_title for k in _MEETING_KEYWORDS):
                return ActivityContext("meeting", "En llamada", "video", "#F59E0B", app_lbl)
            if any(k in low_title for k in _STUDY_KEYWORDS):
                return ActivityContext("study", "Estudio", "book", "#E0526D", app_lbl)
            if any(k in low_title for k in _CODING_KEYWORDS):
                return ActivityContext("coding", "Código", "code", "#6BA4C8", app_lbl)
            if any(k in low_title for k in _CREATIVE_KEYWORDS):
                return ActivityContext("creative", "Diseño", "palette", "#C084FC", app_lbl)
            if any(k in low_title for k in _WRITING_KEYWORDS):
                return ActivityContext("writing", "Notas", "edit", "#6FCF97", app_lbl)

    return IDLE_CONTEXT


def _read_foreground_exe_and_title(own_hwnd: int = 0) -> tuple[str, str]:
    """Lee el nombre del ejecutable y título en primer plano vía ctypes sin persistir nada."""
    try:
        u32 = ctypes.windll.user32
        k32 = ctypes.windll.kernel32
        hwnd = int(u32.GetForegroundWindow() or 0)
        if not hwnd or hwnd == own_hwnd:
            return "", ""

        title_len = int(u32.GetWindowTextLengthW(hwnd) or 0)
        title = ""
        if 0 < title_len < 512:
            t_buf = ctypes.create_unicode_buffer(title_len + 1)
            u32.GetWindowTextW(hwnd, t_buf, title_len + 1)
            title = t_buf.value or ""

        pid = wintypes.DWORD(0)
        u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if int(pid.value or 0) == os.getpid():
            return "", ""
        exe_name = ""
        if pid.value:
            h_proc = k32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid.value))
            if h_proc:
                try:
                    sz = wintypes.DWORD(512)
                    p_buf = ctypes.create_unicode_buffer(512)
                    if k32.QueryFullProcessImageNameW(h_proc, 0, p_buf, ctypes.byref(sz)):
                        exe_name = Path(p_buf.value).name.lower()
                finally:
                    k32.CloseHandle(h_proc)
        return exe_name, title
    except Exception:
        return "", ""


class ContextService(QObject):
    """Observa el foco de Windows con impacto mínimo y emite contexto + avisos discretos."""

    context_changed = Signal(object)      # ActivityContext
    suggestion_ready = Signal(object)     # ContextualSuggestion

    def __init__(
        self,
        own_hwnd_provider: Optional[Callable[[], int]] = None,
        state_provider: Optional[Callable[[], dict]] = None,
        foreground_monitor=None,
        parent: Optional[QObject] = None,
    ) -> None:
        super().__init__(parent)
        self._own_hwnd_provider = own_hwnd_provider
        self._state_provider = state_provider
        self._foreground_monitor = foreground_monitor
        self._pending_shared_fg: Optional[tuple[str, str]] = None
        if self._foreground_monitor is not None and hasattr(self._foreground_monitor, "foreground_changed"):
            self._foreground_monitor.foreground_changed.connect(self._on_shared_foreground_snapshot)

        self._enabled = True
        self._suggestions_enabled = True
        self._suspended = False
        self._stopped = False

        self._hook_handle: int = 0
        self._name_hook_handle: int = 0
        self._win_event_cb = None
        self._name_event_cb = None

        self._current_context: ActivityContext = IDLE_CONTEXT
        self._context_started_mono: float = time.monotonic()
        self._active_work_started_mono: Optional[float] = None
        self._last_any_suggestion_mono: float = -1e9
        self._cooldown_until: dict[str, float] = {}
        self._pending_meeting_ctx: Optional[ActivityContext] = None

        self._dwell_timer = QTimer(self)
        self._dwell_timer.setTimerType(Qt.TimerType.VeryCoarseTimer)
        self._dwell_timer.setInterval(15_000)
        self._dwell_timer.timeout.connect(self._on_dwell_tick)

        self._fg_debounce_timer = QTimer(self)
        self._fg_debounce_timer.setSingleShot(True)
        self._fg_debounce_timer.setInterval(_FG_DEBOUNCE_MS)
        self._fg_debounce_timer.timeout.connect(self._poll_foreground)

        self._idle_hysteresis_timer = QTimer(self)
        self._idle_hysteresis_timer.setSingleShot(True)
        self._idle_hysteresis_timer.setInterval(_IDLE_HYSTERESIS_MS)
        self._idle_hysteresis_timer.timeout.connect(self._commit_idle_reset)

        self._meeting_confirm_timer = QTimer(self)
        self._meeting_confirm_timer.setSingleShot(True)
        self._meeting_confirm_timer.setInterval(_MEETING_CONFIRM_MS)
        self._meeting_confirm_timer.timeout.connect(self._emit_confirmed_meeting_suggestion)

    @property
    def current_context(self) -> ActivityContext:
        return self._current_context

    def _get_own_hwnd(self) -> int:
        if self._own_hwnd_provider is None:
            return 0
        try:
            return int(self._own_hwnd_provider() or 0)
        except Exception:
            return 0

    def _get_runtime_state(self) -> dict:
        if self._state_provider is None:
            return {
                "pomodoro_running": False,
                "pomodoro_enabled": True,
                "media_playing": False,
                "can_suggest": True,
            }
        try:
            return dict(self._state_provider() or {})
        except Exception:
            return {
                "pomodoro_running": False,
                "pomodoro_enabled": True,
                "media_playing": False,
                "can_suggest": True,
            }

    def configure(self, enabled: bool, suggestions_enabled: bool) -> None:
        self._enabled = bool(enabled)
        self._suggestions_enabled = bool(suggestions_enabled)
        self._sync_running_state()

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)
        if not self._enabled and self._current_context != IDLE_CONTEXT:
            self._current_context = IDLE_CONTEXT
            self.context_changed.emit(IDLE_CONTEXT)
        self._sync_running_state()

    def set_suggestions_enabled(self, enabled: bool) -> None:
        self._suggestions_enabled = bool(enabled)
        self._sync_running_state()

    def set_suspended(self, suspended: bool) -> None:
        was_suspended = self._suspended
        self._suspended = bool(suspended)
        self._sync_running_state()
        if was_suspended and not self._suspended and not self._stopped:
            try:
                QTimer.singleShot(200, self, self._poll_foreground)
            except RuntimeError:
                pass

    def start(self) -> None:
        self._stopped = False
        self._sync_running_state()

    def stop(self) -> None:
        self._stopped = True
        self._dwell_timer.stop()
        self._fg_debounce_timer.stop()
        self._idle_hysteresis_timer.stop()
        self._meeting_confirm_timer.stop()
        self._pending_meeting_ctx = None
        self._pending_shared_fg = None
        self._uninstall_hook()
        if self._foreground_monitor is not None and hasattr(self._foreground_monitor, "foreground_changed"):
            try:
                self._foreground_monitor.foreground_changed.disconnect(self._on_shared_foreground_snapshot)
            except (RuntimeError, TypeError):
                pass

    def _sync_running_state(self) -> None:
        want = (self._enabled or self._suggestions_enabled) and not self._suspended and not self._stopped
        if want:
            self._install_hook()
            if self._suggestions_enabled:
                if not self._dwell_timer.isActive():
                    self._dwell_timer.start()
            elif self._dwell_timer.isActive():
                self._dwell_timer.stop()
        else:
            self._dwell_timer.stop()
            self._fg_debounce_timer.stop()
            self._idle_hysteresis_timer.stop()
            self._meeting_confirm_timer.stop()
            self._pending_meeting_ctx = None
            self._uninstall_hook()

    def _schedule_fg_poll(self) -> None:
        if self._stopped or self._suspended:
            return
        try:
            self._fg_debounce_timer.start()
        except RuntimeError:
            pass

    def _on_shared_foreground_snapshot(self, snap: object) -> None:
        if self._stopped or self._suspended:
            return
        exe_name = str(getattr(snap, "exe_name", "") or "").strip().lower()
        if not exe_name:
            return
        title = str(getattr(snap, "window_title", "") or "")
        self._pending_shared_fg = (exe_name, title)
        self._schedule_fg_poll()

    def _install_hook(self) -> None:
        if self._foreground_monitor is not None:
            if hasattr(self._foreground_monitor, "set_foreground_consumer_active"):
                self._foreground_monitor.set_foreground_consumer_active(True)
            if self._name_hook_handle:
                return
            try:
                cb_type = ctypes.WINFUNCTYPE(
                    None,
                    wintypes.HANDLE,
                    wintypes.DWORD,
                    wintypes.HWND,
                    wintypes.LONG,
                    wintypes.LONG,
                    wintypes.DWORD,
                    wintypes.DWORD,
                )

                def _on_name(_hook, _ev, hwnd, id_obj, id_child, _tid, _ms) -> None:
                    if self._stopped or self._suspended or not self._name_hook_handle:
                        return
                    if int(id_obj) != 0 or int(id_child) != 0:
                        return
                    try:
                        fg = int(ctypes.windll.user32.GetForegroundWindow() or 0)
                        if fg and int(hwnd or 0) == fg:
                            self._pending_shared_fg = None
                            self._schedule_fg_poll()
                    except Exception:
                        pass

                self._name_event_cb = cb_type(_on_name)
                nhook = ctypes.windll.user32.SetWinEventHook(
                    _EVENT_OBJECT_NAMECHANGE,
                    _EVENT_OBJECT_NAMECHANGE,
                    0,
                    self._name_event_cb,
                    0,
                    0,
                    _WINEVENT_OUTOFCONTEXT | _WINEVENT_SKIPOWNPROCESS,
                )
                self._name_hook_handle = int(nhook or 0)
            except Exception as exc:
                log.debug("ContextService name hook no disponible: %s", exc)
                self._name_hook_handle = 0
                self._name_event_cb = None
            return

        if self._hook_handle:
            return
        try:
            cb_type = ctypes.WINFUNCTYPE(
                None,
                wintypes.HANDLE,
                wintypes.DWORD,
                wintypes.HWND,
                wintypes.LONG,
                wintypes.LONG,
                wintypes.DWORD,
                wintypes.DWORD,
            )

            def _on_fg(_hook, _ev, _hwnd, _id_obj, _id_child, _tid, _ms) -> None:
                if self._stopped or self._suspended or not self._hook_handle:
                    return
                self._schedule_fg_poll()

            def _on_name(_hook, _ev, hwnd, id_obj, id_child, _tid, _ms) -> None:
                if self._stopped or self._suspended or not self._name_hook_handle:
                    return
                if int(id_obj) != 0 or int(id_child) != 0:
                    return
                try:
                    fg = int(ctypes.windll.user32.GetForegroundWindow() or 0)
                    if fg and int(hwnd or 0) == fg:
                        self._schedule_fg_poll()
                except Exception:
                    pass

            self._win_event_cb = cb_type(_on_fg)
            hook = ctypes.windll.user32.SetWinEventHook(
                _EVENT_SYSTEM_FOREGROUND,
                _EVENT_SYSTEM_FOREGROUND,
                0,
                self._win_event_cb,
                0,
                0,
                _WINEVENT_OUTOFCONTEXT | _WINEVENT_SKIPOWNPROCESS,
            )
            self._hook_handle = int(hook or 0)

            self._name_event_cb = cb_type(_on_name)
            nhook = ctypes.windll.user32.SetWinEventHook(
                _EVENT_OBJECT_NAMECHANGE,
                _EVENT_OBJECT_NAMECHANGE,
                0,
                self._name_event_cb,
                0,
                0,
                _WINEVENT_OUTOFCONTEXT | _WINEVENT_SKIPOWNPROCESS,
            )
            self._name_hook_handle = int(nhook or 0)
        except Exception as exc:
            log.debug("ContextService hook no disponible: %s", exc)
            self._uninstall_hook()

    def _uninstall_hook(self) -> None:
        if self._foreground_monitor is not None and hasattr(self._foreground_monitor, "set_foreground_consumer_active"):
            self._foreground_monitor.set_foreground_consumer_active(False)
        if self._hook_handle:
            try:
                ctypes.windll.user32.UnhookWinEvent(wintypes.HANDLE(self._hook_handle))
            except Exception:
                pass
            self._hook_handle = 0
            self._win_event_cb = None
        if self._name_hook_handle:
            try:
                ctypes.windll.user32.UnhookWinEvent(wintypes.HANDLE(self._name_hook_handle))
            except Exception:
                pass
            self._name_hook_handle = 0
            self._name_event_cb = None

    def _commit_idle_reset(self) -> None:
        if self._current_context.kind == "idle":
            self._active_work_started_mono = None

    def _emit_confirmed_meeting_suggestion(self) -> None:
        if self._stopped or self._suspended or not self._suggestions_enabled:
            return
        ctx = self._pending_meeting_ctx
        self._pending_meeting_ctx = None
        if ctx is None or self._current_context.kind != "meeting":
            return
        st = self._get_runtime_state()
        if not bool(st.get("can_suggest", True)) or not bool(st.get("media_playing", False)):
            return
        now = time.monotonic()
        if self._is_on_cooldown("meeting_pause_music", now):
            return
        sugg = ContextualSuggestion(
            kind="meeting_pause_music",
            title=f"Llamada en {ctx.app_display}",
            subtitle="¿Pausar la música ahora?",
            category="context_meeting",
            primary_label="Pausar",
            secondary_label="Ignorar",
            action_id="pause_music",
        )
        self._mark_emitted(sugg.kind, now, counts_for_global_gap=False)
        self.suggestion_ready.emit(sugg)

    def _poll_foreground(self) -> None:
        if self._stopped or self._suspended:
            return
        if self._pending_shared_fg is not None:
            exe_name, title = self._pending_shared_fg
            self._pending_shared_fg = None
        elif self._foreground_monitor is not None and hasattr(self._foreground_monitor, "sample_foreground_now"):
            snap = self._foreground_monitor.sample_foreground_now(include_title=True)
            exe_name = str(getattr(snap, "exe_name", "") or "")
            title = str(getattr(snap, "window_title", "") or "")
        else:
            exe_name, title = _read_foreground_exe_and_title(self._get_own_hwnd())
        if not exe_name:
            return
        st = self._get_runtime_state()
        ctx = self.process_foreground(
            exe_name=exe_name,
            window_title=title,
            media_playing=bool(st.get("media_playing", False)),
            pomodoro_running=bool(st.get("pomodoro_running", False)),
            can_suggest=bool(st.get("can_suggest", True)),
            _from_live_poll=True,
        )
        if (
            self._suggestions_enabled
            and bool(st.get("can_suggest", True))
            and ctx.kind == "meeting"
            and bool(st.get("media_playing", False))
            and not self._is_on_cooldown("meeting_pause_music", time.monotonic())
        ):
            self._pending_meeting_ctx = ctx
            if not self._meeting_confirm_timer.isActive():
                self._meeting_confirm_timer.start()
        elif ctx.kind != "meeting":
            self._pending_meeting_ctx = None
            self._meeting_confirm_timer.stop()

    def _on_dwell_tick(self) -> None:
        if self._stopped or self._suspended or not self._suggestions_enabled:
            return
        st = self._get_runtime_state()
        if not bool(st.get("can_suggest", True)):
            return
        self.evaluate_dwell(
            pomodoro_running=bool(st.get("pomodoro_running", False)),
            pomodoro_enabled=bool(st.get("pomodoro_enabled", True)),
            media_playing=bool(st.get("media_playing", False)),
        )

    def _is_on_cooldown(self, kind: str, now_mono: float) -> bool:
        return now_mono < self._cooldown_until.get(kind, -1e9)

    def dismiss_suggestion(self, kind: str, now_mono: Optional[float] = None) -> None:
        now = time.monotonic() if now_mono is None else float(now_mono)
        cd = COOLDOWNS_SEC.get(kind, 1800.0)
        self._cooldown_until[kind] = now + cd

    def _mark_emitted(self, kind: str, now_mono: float, counts_for_global_gap: bool = True) -> None:
        cd = COOLDOWNS_SEC.get(kind, 1800.0)
        self._cooldown_until[kind] = now_mono + cd
        if counts_for_global_gap:
            self._last_any_suggestion_mono = now_mono

    def process_foreground(
        self,
        exe_name: str,
        window_title: str = "",
        now_mono: Optional[float] = None,
        media_playing: bool = False,
        pomodoro_running: bool = False,
        can_suggest: bool = True,
        _from_live_poll: bool = False,
    ) -> ActivityContext:
        """Actualiza contexto a partir de una app en foco y evalúa sugerencias inmediatas."""
        now = time.monotonic() if now_mono is None else float(now_mono)
        ctx = classify_foreground_activity(exe_name, window_title)

        if ctx.kind != self._current_context.kind or ctx.app_display != self._current_context.app_display:
            kind_changed = ctx.kind != self._current_context.kind
            self._current_context = ctx
            if kind_changed:
                self._context_started_mono = now
            if ctx.kind in ("study", "coding", "creative", "writing"):
                self._idle_hysteresis_timer.stop()
                if self._active_work_started_mono is None:
                    self._active_work_started_mono = now
            elif ctx.kind == "idle":
                if _from_live_poll:
                    if not self._idle_hysteresis_timer.isActive():
                        self._idle_hysteresis_timer.start()
                else:
                    self._active_work_started_mono = None
            if self._enabled:
                self.context_changed.emit(ctx)

        if (
            not _from_live_poll
            and self._suggestions_enabled
            and can_suggest
            and ctx.kind == "meeting"
            and media_playing
            and not self._is_on_cooldown("meeting_pause_music", now)
        ):
            sugg = ContextualSuggestion(
                kind="meeting_pause_music",
                title=f"Llamada en {ctx.app_display}",
                subtitle="¿Pausar la música ahora?",
                category="context_meeting",
                primary_label="Pausar",
                secondary_label="Ignorar",
                action_id="pause_music",
            )
            self._mark_emitted(sugg.kind, now, counts_for_global_gap=False)
            self.suggestion_ready.emit(sugg)

        return ctx

    def evaluate_dwell(
        self,
        now_mono: Optional[float] = None,
        idle_sec: Optional[float] = None,
        pomodoro_running: bool = False,
        pomodoro_enabled: bool = True,
        media_playing: bool = False,
    ) -> Optional[ContextualSuggestion]:
        """Evalúa tiempo continuo de estudio o sesión larga respetando cooldowns anti-spam."""
        now = time.monotonic() if now_mono is None else float(now_mono)
        user_idle = float(get_idle_seconds() if idle_sec is None else idle_sec)

        if user_idle >= IDLE_RESET_SEC:
            self._active_work_started_mono = None
            return None

        if (now - self._last_any_suggestion_mono) < GLOBAL_SUGGESTION_GAP_SEC:
            return None

        ctx = self._current_context
        dwell = now - self._context_started_mono

        # 1) Descanso tras sesión continua larga de trabajo activo (50 min)
        if (
            self._active_work_started_mono is not None
            and (now - self._active_work_started_mono) >= LONG_SESSION_SEC
            and not pomodoro_running
            and not self._is_on_cooldown("long_session_break", now)
        ):
            mins = max(50, int((now - self._active_work_started_mono) // 60))
            sugg = ContextualSuggestion(
                kind="long_session_break",
                title=f"{mins} min seguidos activo",
                subtitle="Tómate un respiro de 5 min",
                category="context_break",
                primary_label="Descanso 5m",
                secondary_label="Luego",
                action_id="start_break",
            )
            self._active_work_started_mono = now
            self._mark_emitted(sugg.kind, now, counts_for_global_gap=True)
            self.suggestion_ready.emit(sugg)
            return sugg

        # 2) Sugerencia de Pomodoro al llevar 3+ min estudiando o programando
        if (
            pomodoro_enabled
            and not pomodoro_running
            and ctx.kind in ("study", "coding")
            and dwell >= STUDY_DWELL_SEC
            and not self._is_on_cooldown("study_pomodoro", now)
        ):
            app_txt = ctx.app_display or ctx.label
            if ctx.kind == "study":
                title = "Sesión de estudio detectada"
                sub = f"{app_txt} • ¿Activar enfoque 25 min?"
                cat = "context_study"
            else:
                title = "En modo código"
                sub = f"{app_txt} • ¿Iniciar bloque de 25 min?"
                cat = "context_code"
            sugg = ContextualSuggestion(
                kind="study_pomodoro",
                title=title,
                subtitle=sub,
                category=cat,
                primary_label="Iniciar 25m",
                secondary_label="Ahora no",
                action_id="start_pomodoro",
            )
            self._mark_emitted(sugg.kind, now, counts_for_global_gap=True)
            self.suggestion_ready.emit(sugg)
            return sugg

        return None
