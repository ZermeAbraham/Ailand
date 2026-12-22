from __future__ import annotations

import ctypes
import math
import time
from ctypes import wintypes
from typing import Optional

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QCursor,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)
from PySide6.QtWidgets import QWidget

from app.themes import ThemeSpec, parse_css_color

IDLE_SLEEP_SEC = 180.0


class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("dwTime", wintypes.DWORD),
    ]


_user32_idle = ctypes.WinDLL("user32", use_last_error=False)
_kernel32_idle = ctypes.WinDLL("kernel32", use_last_error=False)
_user32_idle.GetLastInputInfo.argtypes = [ctypes.POINTER(_LASTINPUTINFO)]
_user32_idle.GetLastInputInfo.restype = wintypes.BOOL
_kernel32_idle.GetTickCount64.argtypes = []
_kernel32_idle.GetTickCount64.restype = ctypes.c_uint64


def get_idle_seconds() -> float:
    """Devuelve segundos sin actividad de mouse o teclado en Windows."""
    try:
        lii = _LASTINPUTINFO()
        lii.cbSize = ctypes.sizeof(_LASTINPUTINFO)
        if not _user32_idle.GetLastInputInfo(ctypes.byref(lii)):
            return 0.0
        tick_now = int(_kernel32_idle.GetTickCount64()) & 0xFFFFFFFF
        elapsed_ms = (tick_now - int(lii.dwTime)) & 0xFFFFFFFF
        return max(0.0, elapsed_ms / 1000.0)
    except Exception:
        return 0.0


def _clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, val))


def _blink_openness(now_mono: float) -> float:
    """Calcula la apertura de los ojos (0.08 cerrado .. 1.0 abierto) de forma determinista."""
    cycle = 4.6
    t = now_mono % cycle
    if 0.0 <= t < 0.16:
        u = t / 0.16
        return max(0.08, 1.0 - math.sin(u * math.pi) * 0.92)
    if int(now_mono // cycle) % 3 == 1 and 0.24 <= t < 0.39:
        u = (t - 0.24) / 0.15
        return max(0.10, 1.0 - math.sin(u * math.pi) * 0.90)
    return 1.0


def _normalized_gaze(
    center_global: Optional[QPointF],
    cursor_global: Optional[QPointF],
    now_mono: float,
    max_dist: float = 280.0,
) -> tuple[float, float]:
    """Devuelve mirada normalizada (-1..1, -1..1) siguiendo el cursor o mirando suave."""
    if center_global is not None and cursor_global is not None:
        dx = cursor_global.x() - center_global.x()
        dy = cursor_global.y() - center_global.y()
        dist = math.hypot(dx, dy)
        if 4.0 <= dist <= max_dist * 2.2:
            scale = min(1.0, dist / max_dist)
            return _clamp((dx / dist) * scale, -1.0, 1.0), _clamp((dy / dist) * scale, -1.0, 1.0)
    gx = math.sin(now_mono * 0.72) * 0.32
    gy = math.cos(now_mono * 0.51) * 0.16
    return gx, gy


def _paint_single_expressive_eye(
    p: QPainter,
    ex: float,
    cy: float,
    base_w: float,
    base_h: float,
    openness: float,
    gx: float,
    gy: float,
    accent: QColor,
    scale: float,
    mood: str,
    is_hover: bool,
) -> None:
    """Dibuja un ojo altamente expresivo (sin boca) con iris, doble catchlight y estados."""
    if mood == "sleep":
        # Ojo dormido: párpado curvo relajado hacia abajo + tenue halo calmado
        sleep_glow = QColor(accent)
        sleep_glow.setAlpha(30)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(sleep_glow)
        p.drawEllipse(QPointF(ex, cy + 1.0 * scale), base_w * 0.85, base_w * 0.50)

        pen = QPen(QColor("#CBD5E1"), max(1.4, 1.9 * scale), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        sp = QPainterPath()
        sp.moveTo(ex - base_w * 0.52, cy - 0.5 * scale)
        sp.quadTo(ex, cy + 3.8 * scale, ex + base_w * 0.52, cy - 0.5 * scale)
        p.drawPath(sp)
        return

    eye_h = max(2.0 * scale, base_h * openness)
    er = QRectF(ex - base_w * 0.5, cy - eye_h * 0.5, base_w, eye_h)

    glow = QColor(accent)
    glow.setAlpha(72 if is_hover else 42)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(glow)
    p.drawRoundedRect(er.adjusted(-2.2 * scale, -2.0 * scale, 2.2 * scale, 2.0 * scale), base_w * 0.72, base_w * 0.72)

    if openness < 0.24 or mood == "happy":
        arc_pen = QPen(QColor("#F8FAFF"), max(1.6, 2.1 * scale), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        p.setPen(arc_pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        arc_path = QPainterPath()
        arc_path.moveTo(ex - base_w * 0.50, cy + 1.2 * scale)
        ctrl_y = cy - (3.8 if (is_hover or mood == "happy") else 2.2) * scale
        arc_path.quadTo(ex, ctrl_y, ex + base_w * 0.50, cy + 1.2 * scale)
        p.drawPath(arc_path)
        return

    # Iris con degradado luminoso profundo
    grad = QLinearGradient(er.topLeft(), er.bottomLeft())
    grad.setColorAt(0.0, QColor("#FFFFFF"))
    grad.setColorAt(0.55, QColor("#E2EFFF"))
    grad.setColorAt(1.0, accent.lighter(128))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(grad)
    rad = min(base_w * 0.48, eye_h * 0.48)
    p.drawRoundedRect(er, rad, rad)

    # Pupila interior sutil orientada al cursor
    if openness > 0.48:
        pw = base_w * 0.50
        ph = eye_h * 0.52
        px = ex + gx * 0.95 * scale
        py = cy + gy * 0.75 * scale
        iris_col = QColor(accent).darker(145)
        iris_col.setAlpha(115)
        p.setBrush(iris_col)
        p.drawRoundedRect(QRectF(px - pw * 0.5, py - ph * 0.5, pw, ph), pw * 0.45, ph * 0.45)

        # Doble brillo especular (catchlight principal + secundario)
        hl_r = 1.65 * scale
        hx = ex - base_w * 0.16 + gx * 0.85 * scale
        hy = cy - eye_h * 0.24 + gy * 0.65 * scale
        p.setBrush(QColor(255, 255, 255, 245))
        p.drawEllipse(QPointF(hx, hy), hl_r, hl_r)

        p.setBrush(QColor(255, 255, 255, 190))
        p.drawEllipse(
            QPointF(ex + base_w * 0.18 + gx * 0.5 * scale, cy + eye_h * 0.18 + gy * 0.4 * scale),
            0.95 * scale,
            0.95 * scale,
        )


def paint_expressive_eyes(
    p: QPainter,
    pill_rect: QRectF,
    theme: ThemeSpec,
    now_mono: float,
    cursor_global: Optional[QPointF] = None,
    pill_center_global: Optional[QPointF] = None,
    is_hover: bool = False,
    mood: str = "idle",
    accent_color: Optional[QColor] = None,
    eye_blink: Optional[float] = None,
    eye_gaze: Optional[tuple[float, float]] = None,
) -> None:
    """Dibuja ojos expresivos (sin sonrisa) con modo dormido zZ dentro de la píldora compacta."""
    openness = (
        max(0.08, 1.0 - max(0.0, min(1.0, float(eye_blink))) * 0.90)
        if eye_blink is not None
        else _blink_openness(now_mono)
    )
    if eye_gaze is not None:
        gx = _clamp(float(eye_gaze[0]), -1.0, 1.0)
        gy = _clamp(float(eye_gaze[1]), -1.0, 1.0)
    else:
        gx, gy = _normalized_gaze(pill_center_global, cursor_global, now_mono)

    accent = QColor(accent_color) if accent_color is not None else QColor(theme.accent)
    scale = _clamp(min(pill_rect.width() / 24.0, pill_rect.height() / 13.5), 0.72, 1.8)
    breath = math.sin(now_mono * (1.2 if mood == "sleep" else 2.2)) * 0.35 * scale
    cx = pill_rect.center().x() + (0.0 if mood == "sleep" else gx * 1.9 * scale)
    cy = pill_rect.center().y() + (0.0 if mood == "sleep" else gy * 1.1 * scale) + breath
    eye_gap = 4.2 * scale
    base_w = (7.4 if is_hover else 6.6) * scale
    base_h = (10.8 if is_hover else 9.8) * scale

    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    for sign in (-1.0, 1.0):
        ex = cx + sign * (eye_gap * 0.5 + base_w * 0.5)
        _paint_single_expressive_eye(
            p,
            ex=ex,
            cy=cy,
            base_w=base_w,
            base_h=base_h,
            openness=openness,
            gx=gx,
            gy=gy,
            accent=accent,
            scale=scale,
            mood=mood,
            is_hover=is_hover,
        )

    if mood == "sleep":
        drift = (now_mono * 0.8) % 1.0
        f_z = QFont("Segoe UI", 8)
        f_z.setPixelSize(max(7, int(round(8 * scale))))
        f_z.setBold(True)
        p.setFont(f_z)
        z_col = QColor(accent.lighter(145))
        z_col.setAlpha(int(210 * (1.0 - drift * 0.75)))
        p.setPen(z_col)
        p.drawText(QPointF(cx + base_w * 0.9, cy - (2.5 + drift * 5.0) * scale), "z")

    p.restore()


def paint_full_mascot(
    p: QPainter,
    bounds: QRectF,
    theme: ThemeSpec,
    phase: float,
    blink_open: float = 1.0,
    gaze_x: float = 0.0,
    gaze_y: float = 0.0,
    mood: str = "idle",
    accent_color: Optional[QColor] = None,
    is_playing: bool = False,
    hover_t: float = 0.0,
    cheer_t: float = 0.0,
) -> None:
    """Renderiza el compañero animado completo de Ailand (ojos expresivos sin boca, zZ al dormir)."""
    sleeping = mood == "sleep"
    accent = QColor(accent_color) if accent_color is not None else parse_css_color(theme.accent, "#C084FC")
    accent_soft = accent.lighter(135)
    body_top = parse_css_color(theme.surface_hover, "#27272F").lighter(118 if theme.is_dark else 103)
    body_bot = parse_css_color(theme.surface_alt, "#18181D")
    outline_col = QColor(accent)
    outline_col.setAlpha(110 if sleeping else 170)

    cx = bounds.center().x()
    cy = bounds.center().y()
    size = max(36.0, min(bounds.width(), bounds.height()))
    s = size / 96.0

    bob_speed = 1.35 if sleeping else (6.2 if is_playing else 2.6)
    bob_amp = (1.1 if sleeping else (3.4 if is_playing else 2.4)) * s
    cheer_lift = math.sin(cheer_t * math.pi) * 7.5 * s if (cheer_t > 0.0 and not sleeping) else 0.0
    bob_y = math.sin(phase * bob_speed) * bob_amp + (3.2 * s if sleeping else 0.0) - cheer_lift
    tilt_deg = (3.5 if sleeping else math.sin(phase * (3.1 if is_playing else 1.4)) * (3.6 if is_playing else 1.8))

    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    aura_rad = 42.0 * s
    aura_g = QRadialGradient(QPointF(cx, cy - 2.0 * s), aura_rad)
    c_mid = QColor(accent)
    c_mid.setAlpha(20 if sleeping else int(44 + 28 * hover_t + (18 if is_playing else 0)))
    c_end = QColor(accent)
    c_end.setAlpha(0)
    aura_g.setColorAt(0.0, c_mid)
    aura_g.setColorAt(1.0, c_end)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(aura_g)
    p.drawEllipse(QPointF(cx, cy - 2.0 * s), aura_rad, aura_rad)

    shadow_scale = _clamp(1.0 - (-bob_y) / (26.0 * s), 0.72, 1.12)
    shadow_col = QColor(0, 0, 0, int((75 if theme.is_dark else 38) * shadow_scale))
    p.setBrush(shadow_col)
    p.drawEllipse(
        QRectF(
            cx - 19.0 * s * shadow_scale,
            bounds.bottom() - 10.5 * s,
            38.0 * s * shadow_scale,
            6.0 * s * shadow_scale,
        )
    )

    p.translate(cx, cy + bob_y)
    p.rotate(tilt_deg)

    # Antena superior
    ant_sway = (4.0 * s if sleeping else math.sin(phase * (4.8 if is_playing else 2.2)) * 2.5 * s)
    ant_pen = QPen(outline_col, max(1.6, 2.2 * s), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
    p.setPen(ant_pen)
    p.drawLine(QPointF(0.0, -24.0 * s), QPointF(ant_sway, -34.0 * s))
    bulb_r = (3.4 if sleeping else (4.2 + (0.9 * abs(math.sin(phase * 6.0)) if is_playing else 0.0))) * s
    bulb_g = QRadialGradient(QPointF(ant_sway - 1.0 * s, -35.5 * s), bulb_r * 1.8)
    bulb_g.setColorAt(0.0, QColor("#CBD5E1" if sleeping else "#FFFFFF"))
    bulb_g.setColorAt(0.45, accent if sleeping else accent_soft)
    bulb_g.setColorAt(1.0, accent)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(bulb_g)
    p.drawEllipse(QPointF(ant_sway, -35.5 * s), bulb_r, bulb_r)

    # Cuerpo compacto
    body_rect = QRectF(-16.5 * s, 9.0 * s, 33.0 * s, 21.0 * s)
    body_g = QLinearGradient(body_rect.topLeft(), body_rect.bottomLeft())
    body_g.setColorAt(0.0, body_top)
    body_g.setColorAt(1.0, body_bot)
    p.setBrush(body_g)
    p.setPen(QPen(outline_col, max(1.1, 1.35 * s)))
    p.drawRoundedRect(body_rect, 11.0 * s, 11.0 * s)

    chest_r = 4.0 * s
    chest_c = QColor(accent)
    chest_c.setAlpha(95 if sleeping else int(175 + 65 * math.sin(phase * 3.5)))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(chest_c)
    p.drawEllipse(QPointF(0.0, 19.5 * s), chest_r, chest_r)

    # Manitas flotantes
    l_wave = (1.5 * s if sleeping else math.sin(phase * (6.2 if is_playing else 2.8)) * (4.5 if (is_playing or hover_t > 0.3 or cheer_t > 0.0) else 1.8) * s)
    r_wave = (1.5 * s if sleeping else math.sin(phase * (6.2 if is_playing else 2.8) + 1.2) * (4.5 if is_playing else 1.8) * s)
    p.setBrush(QColor(body_top))
    p.setPen(QPen(outline_col, max(1.0, 1.2 * s)))
    p.drawEllipse(QRectF(-25.5 * s, 11.5 * s + l_wave, 7.6 * s, 9.2 * s))
    p.drawEllipse(QRectF(17.9 * s, 11.5 * s - r_wave, 7.6 * s, 9.2 * s))

    if is_playing:
        p.setBrush(QColor(accent))
        p.setPen(QPen(QColor("#FFFFFF"), max(1.0, 1.0 * s)))
        p.drawRoundedRect(QRectF(-27.0 * s, -17.0 * s, 6.0 * s, 16.0 * s), 3.0 * s, 3.0 * s)
        p.drawRoundedRect(QRectF(21.0 * s, -17.0 * s, 6.0 * s, 16.0 * s), 3.0 * s, 3.0 * s)

    # Cabeza redondeada principal
    head_rect = QRectF(-23.5 * s, -24.5 * s, 47.0 * s, 35.0 * s)
    head_g = QLinearGradient(head_rect.topLeft(), head_rect.bottomLeft())
    head_g.setColorAt(0.0, body_top.lighter(108))
    head_g.setColorAt(1.0, body_bot)
    p.setBrush(head_g)
    p.setPen(QPen(outline_col, max(1.2, 1.5 * s)))
    p.drawRoundedRect(head_rect, 15.5 * s, 15.5 * s)

    # Visor OLED negro profundo (centrado completamente en los ojos, sin boca)
    visor_rect = QRectF(-18.5 * s, -18.5 * s, 37.0 * s, 23.0 * s)
    visor_g = QLinearGradient(visor_rect.topLeft(), visor_rect.bottomLeft())
    visor_g.setColorAt(0.0, QColor("#0E1320"))
    visor_g.setColorAt(1.0, QColor("#05070D"))
    p.setBrush(visor_g)
    p.setPen(QPen(QColor(255, 255, 255, 36), max(0.8, 1.0 * s)))
    p.drawRoundedRect(visor_rect, 11.0 * s, 11.0 * s)

    gx_off = 0.0 if sleeping else gaze_x * 2.8 * s
    gy_off = 0.0 if sleeping else gaze_y * 1.8 * s
    eye_cy = visor_rect.center().y() + gy_off
    eye_gap = 7.4 * s
    eye_w = (7.8 if hover_t > 0.2 else 7.2) * s
    eye_h = 11.4 * s

    eff_mood = "happy" if (not sleeping and cheer_t > 0.15) else mood
    for sign in (-1.0, 1.0):
        ex = sign * (eye_gap * 0.5 + eye_w * 0.5) + gx_off
        _paint_single_expressive_eye(
            p,
            ex=ex,
            cy=eye_cy,
            base_w=eye_w,
            base_h=eye_h,
            openness=blink_open,
            gx=gaze_x,
            gy=gaze_y,
            accent=accent_soft,
            scale=s,
            mood=eff_mood,
            is_hover=(hover_t > 0.25),
        )

    # Mejillas suaves sin sonrisa
    blush = QColor(accent_soft)
    blush.setAlpha(32 if sleeping else int(62 + 55 * max(hover_t, cheer_t)))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(blush)
    p.drawEllipse(QPointF(-12.2 * s + gx_off * 0.35, -0.5 * s), 2.5 * s, 1.4 * s)
    p.drawEllipse(QPointF(12.2 * s + gx_off * 0.35, -0.5 * s), 2.5 * s, 1.4 * s)

    # "Zzz" flotantes cuando el usuario lleva tiempo inactivo y la mascota se duerme
    if sleeping:
        f_z = QFont("Segoe UI", 10)
        f_z.setBold(True)
        for i, glyph in enumerate(("z", "Z")):
            t_loop = (phase * 0.45 + i * 0.45) % 1.0
            f_z.setPixelSize(max(8, int(round((9 + i * 3) * s))))
            p.setFont(f_z)
            zc = QColor(accent_soft)
            zc.setAlpha(int(225 * (1.0 - t_loop * 0.85)))
            p.setPen(zc)
            zx = (18.0 + i * 6.0 + math.sin(phase * 1.8 + i) * 2.5) * s
            zy = (-24.0 - t_loop * 14.0) * s
            p.drawText(QPointF(zx, zy), glyph)

    p.restore()


class MascotWidget(QWidget):
    """Widget animado del compañero Ailand; se duerme tras inactividad y pausa su timer si se oculta."""

    clicked = Signal()

    def __init__(
        self,
        theme: ThemeSpec,
        size: int = 86,
        idle_sleep_sec: float = IDLE_SLEEP_SEC,
        robot_name: str = "Ailo",
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._theme = theme
        self._size = max(44, int(size))
        self._idle_sleep_sec = max(5.0, float(idle_sleep_sec))
        self._name = (robot_name or "").strip() or "Ailo"
        self._mood = "idle"
        self._manual_mood: Optional[str] = None
        self._is_playing = False
        self._accent_override: Optional[QColor] = None
        self._paused = False
        self._animations_enabled = True
        self._hover = False
        self._hover_t = 0.0
        self._cheer_until = 0.0
        self._start_mono = time.monotonic()
        self._last_cursor_pos = QCursor.pos()
        self._last_blink_active = False

        self.setFixedSize(self._size, self._size)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMouseTracking(True)
        self.setToolTip(f"{self._name} • Clic para saludar")

        self._timer = QTimer(self)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self._on_tick)

    @property
    def is_sleeping(self) -> bool:
        return (self._manual_mood or self._mood) == "sleep"

    @property
    def robot_name(self) -> str:
        return self._name

    def set_name(self, name: str) -> None:
        clean = (name or "").strip()[:24] or "Ailo"
        self._name = clean
        self.setToolTip(f"{self._name} • Clic para saludar")

    def set_theme(self, theme: ThemeSpec) -> None:
        self._theme = theme
        self.update()

    def set_mood(self, mood: str) -> None:
        clean = (mood or "idle").strip().lower()
        self._manual_mood = clean if clean == "sleep" else None
        self._mood = clean
        self._sync_timer_interval()
        self.update()

    def set_sleeping(self, sleeping: bool) -> None:
        self.set_mood("sleep" if sleeping else "idle")

    def set_playing(self, playing: bool, accent_hex: Optional[str] = None) -> None:
        self._is_playing = bool(playing)
        if accent_hex:
            c = QColor(accent_hex)
            self._accent_override = c if c.isValid() else None
        else:
            self._accent_override = None
        self.update()

    def set_paused(self, paused: bool) -> None:
        self._paused = bool(paused)
        self._sync_timer()

    def set_animations_enabled(self, enabled: bool) -> None:
        self._animations_enabled = bool(enabled)
        if not self._animations_enabled:
            self._hover_t = 0.0
            self._cheer_until = 0.0
            self._last_blink_active = False
        self._sync_timer()
        self.update()

    def trigger_cheer(self) -> None:
        self._manual_mood = None
        self._mood = "idle"
        if self._animations_enabled:
            self._cheer_until = time.monotonic() + 0.65
        self._sync_timer_interval()
        self.update()

    def _has_active_animation(self, now: Optional[float] = None) -> bool:
        ref = time.monotonic() if now is None else now
        return bool(
            self._is_playing
            or self._hover
            or self._hover_t > 0.005
            or self._cheer_until > ref
            or self._last_blink_active
        )

    def _sync_timer_interval(self) -> None:
        if not self._animations_enabled:
            return
        if self.is_sleeping:
            desired = 120
        elif self._has_active_animation():
            desired = 42
        else:
            desired = 250
        if self._timer.interval() != desired:
            self._timer.setInterval(desired)

    def _sync_timer(self) -> None:
        should_run = self.isVisible() and not self._paused and self._animations_enabled
        if should_run:
            self._sync_timer_interval()
            if not self._timer.isActive():
                self._timer.start()
        elif self._timer.isActive():
            self._timer.stop()

    def _on_tick(self) -> None:
        if not self._animations_enabled:
            self._timer.stop()
            return
        now = time.monotonic()
        changed = False

        prev_hover = self._hover_t
        if self._hover and self._hover_t < 1.0:
            self._hover_t = min(1.0, self._hover_t + 0.14)
        elif not self._hover and self._hover_t > 0.0:
            self._hover_t = max(0.0, self._hover_t - 0.10)
        if abs(self._hover_t - prev_hover) > 0.001:
            changed = True

        if self._manual_mood is None:
            idle_s = get_idle_seconds()
            target_mood = "sleep" if (idle_s >= self._idle_sleep_sec and not self._is_playing) else "idle"
            if target_mood != self._mood:
                self._mood = target_mood
                changed = True

        cur_pos = QCursor.pos()
        cursor_moved = cur_pos != self._last_cursor_pos
        if cursor_moved:
            self._last_cursor_pos = cur_pos
            changed = True

        blink_now = False if self.is_sleeping else (_blink_openness(now) < 0.99)
        if blink_now or self._last_blink_active:
            changed = True
        self._last_blink_active = blink_now

        if self._is_playing or self._cheer_until > now or self.is_sleeping:
            changed = True

        desired = 120 if self.is_sleeping else (42 if (cursor_moved or self._has_active_animation(now)) else 250)
        if self._timer.interval() != desired:
            self._timer.setInterval(desired)

        if changed:
            self.update()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._sync_timer()

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self._sync_timer()

    def enterEvent(self, event) -> None:
        self._hover = True
        if self._manual_mood == "sleep":
            self._manual_mood = None
        self._sync_timer_interval()
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hover = False
        self._sync_timer_interval()
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.trigger_cheer()
            self.clicked.emit()
            event.accept()
            return
        super().mousePressEvent(event)

    def paintEvent(self, _event) -> None:
        eff_mood = self._manual_mood or self._mood
        if self._animations_enabled:
            now = time.monotonic()
            phase = now - self._start_mono
            blink_open = _blink_openness(now)
            center_global = QPointF(self.mapToGlobal(self.rect().center()))
            cur = QCursor.pos()
            gx, gy = _normalized_gaze(center_global, QPointF(cur), now, max_dist=320.0)
            cheer_t = 0.0
            if self._cheer_until > now:
                cheer_t = _clamp(1.0 - (self._cheer_until - now) / 0.65, 0.0, 1.0)
        else:
            phase = 0.0
            blink_open = 1.0
            gx, gy = 0.0, 0.0
            cheer_t = 0.0

        p = QPainter(self)
        paint_full_mascot(
            p,
            QRectF(self.rect()).adjusted(2.0, 2.0, -2.0, -2.0),
            theme=self._theme,
            phase=phase,
            blink_open=blink_open,
            gaze_x=gx,
            gaze_y=gy,
            mood=eff_mood,
            accent_color=self._accent_override,
            is_playing=self._is_playing,
            hover_t=self._hover_t,
            cheer_t=cheer_t,
        )
        p.end()
