"""Mini overlay de rendimiento ultra-ligero (Ctrl+Alt+O) en estética OLED Obsidian Minimal."""

from __future__ import annotations

import ctypes
from typing import Optional

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QGuiApplication, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from app.icons import get_icon

_GWL_EXSTYLE = -20
_WS_EX_TRANSPARENT = 0x00000020
_WS_EX_LAYERED = 0x00080000
_WS_EX_TOOLWINDOW = 0x00000080
_WS_EX_NOACTIVATE = 0x08000000


def _temp_color(temp_c: Optional[float], warn_t: float, crit_t: float) -> QColor:
    if temp_c is None:
        return QColor(255, 255, 255, 148)
    t = float(temp_c)
    if t >= crit_t:
        return QColor("#E57373")
    if t >= warn_t:
        return QColor("#EAB365")
    return QColor("#6FCF97")


class PerfOverlayWindow(QWidget):
    """Píldora click-through pintada con un solo QPainter (0 widgets hijos, ~0 MB cuando está cerrada)."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

        self._fps_str = "--"
        self._gpu_pct = 0.0
        self._gpu_temp: Optional[float] = None
        self._gpu_hot: Optional[float] = None
        self._cpu_pct = 0.0
        self._vram_pct = 0.0
        self._ram_pct = 0.0
        self._power_w: Optional[float] = None

        self.resize(440, 32)
        self.reposition()

    def reposition(self) -> None:
        scr = QGuiApplication.primaryScreen()
        if scr is not None:
            g = scr.geometry()
            self.move(g.left() + 14, g.top() + 14)

    def _apply_win32_click_through(self) -> None:
        try:
            hwnd = int(self.winId())
            u32 = ctypes.windll.user32
            ex = int(u32.GetWindowLongW(hwnd, _GWL_EXSTYLE))
            ex |= _WS_EX_TRANSPARENT | _WS_EX_LAYERED | _WS_EX_TOOLWINDOW | _WS_EX_NOACTIVATE
            u32.SetWindowLongW(hwnd, _GWL_EXSTYLE, ex)
        except Exception:
            pass

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._apply_win32_click_through()

    def update_metrics(self, m: dict) -> None:
        if not isinstance(m, dict):
            return
        fps = m.get("fps")
        hz = m.get("refresh_rate_hz")
        if fps is not None:
            self._fps_str = f"{float(fps):.0f} FPS"
        elif hz is not None:
            self._fps_str = f"{float(hz):.0f} Hz"
        else:
            self._fps_str = "--"

        self._gpu_pct = float(m.get("gpu_usage_percent") or 0.0)
        gt = m.get("gpu_temp_c")
        self._gpu_temp = float(gt) if gt is not None else None
        gh = m.get("gpu_hotspot_temp_c")
        self._gpu_hot = float(gh) if gh is not None else None
        self._cpu_pct = float(m.get("cpu_usage_percent") or 0.0)
        self._vram_pct = float(m.get("vram_percent") or 0.0)
        self._ram_pct = float(m.get("ram_percent") or 0.0)
        pw = m.get("gpu_power_w")
        self._power_w = float(pw) if pw is not None else None
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(1.0, 1.0, self.width() - 2.0, self.height() - 2.0)
        clip = QPainterPath()
        clip.addRoundedRect(rect, 15.0, 15.0)
        p.fillPath(clip, QColor(0, 0, 0, 238))
        p.setPen(QPen(QColor(255, 255, 255, 26), 1.0))
        p.drawRoundedRect(rect, 15.0, 15.0)

        f = QFont("Segoe UI Variable", 11)
        f.setPixelSize(11)
        f.setBold(True)
        p.setFont(f)
        fm = p.fontMetrics()

        g_t_str = f"{self._gpu_temp:.0f}°C" if self._gpu_temp is not None else "--°C"
        hot_str = f"/{self._gpu_hot:.0f}°" if self._gpu_hot is not None else ""
        w_str = f"{self._power_w:.0f}W" if self._power_w is not None else ""
        temp_col = _temp_color(self._gpu_hot or self._gpu_temp, 75.0, 88.0)

        x = rect.left() + 12.0
        sep_col = QColor(255, 255, 255, 72)

        def _draw(txt: str, col: QColor) -> None:
            nonlocal x
            w = float(fm.horizontalAdvance(txt))
            if x + w > rect.right() - 8.0:
                return
            p.setPen(col)
            p.drawText(
                QRectF(x, rect.top(), w + 2.0, rect.height()),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                txt,
            )
            x += w + 6.0

        _draw(self._fps_str, QColor("#F5F5F7"))
        _draw("•", sep_col)
        _draw(f"GPU {self._gpu_pct:.0f}%", QColor("#F5F5F7"))

        # Ícono discreto de termómetro para temperatura GPU
        if x + 16.0 < rect.right() - 8.0:
            th_pm = get_icon("thermometer", 12, temp_col.name()).pixmap(12, 12)
            p.drawPixmap(int(x), int(rect.center().y() - 6), th_pm)
            x += 14.0
        _draw(f"{g_t_str}{hot_str}", temp_col)

        _draw("•", sep_col)
        _draw(f"CPU {self._cpu_pct:.0f}%", QColor(255, 255, 255, 196))
        _draw("•", sep_col)
        _draw(f"VR {self._vram_pct:.0f}%  R {self._ram_pct:.0f}%", QColor(255, 255, 255, 173))
        if w_str:
            _draw("•", sep_col)
            _draw(w_str, QColor(255, 255, 255, 173))

        p.end()
