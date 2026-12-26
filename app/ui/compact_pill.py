"""Renderizador de la píldora compacta, letras estilo Nusa, ondas reactivas al audio, Modo Bolita y Toast Peek."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Callable, Optional

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)

from app.icons import draw_icon_pixmap, wmo_to_icon_name
from app.services.media_service import MediaSnapshot
from app.services.weather_service import WeatherService
from app.themes import ThemeSpec, parse_css_color
from app.ui.controllers.island_layout import get_cached_font_metrics


def resolve_compact_lyric_text(media: MediaSnapshot, active_lyric: str) -> str:
    """Devuelve el texto real a mostrar en la píldora musical sin reducirla por '♪' instrumental."""
    clean = (active_lyric or "").strip()
    if clean and clean != "♪":
        return clean
    if media.artist:
        return f"{media.title} — {media.artist}"
    return media.title or "Reproduciendo"


def _fs(px: int, font_scale: float) -> int:
    return max(9, int(round(px * max(0.85, min(1.35, font_scale)))))


def compute_idle_left_zone_width(
    context_label: str = "",
    font_scale: float = 1.0,
    gaming_mode: bool = False,
    pending_todos: int = 0,
) -> float:
    """Ancho exacto del bloque izquierdo en modo reposo (chip contextual / badge / gema)."""
    if gaming_mode:
        return 11.0
    ctx_clean = (context_label or "").strip()
    if ctx_clean:
        _f_ctx, fm_ctx = get_cached_font_metrics("Segoe UI", _fs(11, font_scale), weight=QFont.Weight.DemiBold)
        lbl_w = float(fm_ctx.horizontalAdvance(ctx_clean))
        chip_w = min(98.0, 22.0 + lbl_w + 8.0)
        return chip_w + 8.0
    if pending_todos > 0:
        return 19.0
    return 13.0


_WAVE_STEPS = 48
_WAVE_T: tuple[float, ...] = tuple(i / _WAVE_STEPS for i in range(_WAVE_STEPS + 1))
_WAVE_ENVELOPE: tuple[float, ...] = tuple(
    math.sin(math.pi * t) ** 0.6 for t in _WAVE_T
)


def _paint_bottom_waves(
    painter: QPainter,
    pill_rect: QRectF,
    radius: float,
    c1: QColor,
    c2: QColor,
    phase: float,
    level: float,
    audio_peak: float = 0.0,
    audio_bands: Optional[tuple[float, ...] | list[float]] = None,
    beat_energy: float = 0.0,
    intensity: float = 0.35,
) -> None:
    """Dibuja dos ondas senoidales muy bajas y discretas del color del álbum en el borde inferior."""
    eff_int = max(0.0, min(1.0, float(intensity)))
    if eff_int <= 0.01 or level <= 0.005:
        return

    painter.save()
    clip = QPainterPath()
    clip.addRoundedRect(pill_rect, radius, radius)
    painter.setClipPath(clip)

    left = pill_rect.left()
    width = pill_rect.width()
    bottom = pill_rect.bottom()
    steps = _WAVE_STEPS
    int_scale = 0.45 + 0.95 * eff_int

    layers = (
        (c2, 1.15 * int_scale, 1.6, 0.85, min(92, int(44 * int_scale)), 1.7),
        (c1, 1.45 * int_scale, 2.2, -1.10, min(116, int(60 * int_scale)), 1.0),
    )
    for col, amp, freq, speed, alpha, offset in layers:
        path = QPainterPath()
        path.moveTo(left, bottom)
        min_y = bottom
        freq_tau = freq * 2.0 * math.pi
        phase_term = phase * speed
        amp_level = amp * level
        base_y = bottom - offset * level
        for i in range(steps + 1):
            t = _WAVE_T[i]
            x = left + width * t
            env = _WAVE_ENVELOPE[i]
            wave = 0.55 + 0.45 * math.sin(phase_term + t * freq_tau)
            y = base_y - amp_level * env * wave
            if y < min_y:
                min_y = y
            path.lineTo(QPointF(x, y))
        path.lineTo(pill_rect.right(), bottom)
        path.closeSubpath()

        grad = QLinearGradient(QPointF(left, min_y), QPointF(left, bottom))
        grad.setColorAt(0.0, QColor(col.red(), col.green(), col.blue(), int(alpha * 0.35)))
        grad.setColorAt(1.0, QColor(col.red(), col.green(), col.blue(), alpha))
        painter.fillPath(path, grad)

    painter.restore()


def paint_orb_content(
    painter: QPainter,
    orb_rect: QRectF,
    theme: ThemeSpec,
    media: MediaSnapshot,
    artwork: Optional[QImage],
    unread_notifs: int = 0,
    aura_colors: Optional[tuple[QColor, QColor]] = None,
    drag_hover: bool = False,
    hover_glow: float = 0.0,
    anim_phase: float = 0.0,
    pulse_ring: float = 0.0,
    spin_angle: float = 0.0,
) -> None:
    """Pinta el Modo Bolita estilizado (vinilo giratorio con carátula y anillo aura)."""
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

    c1, c2 = aura_colors if aura_colors else (QColor(theme.accent), QColor(theme.accent_hover))

    # Sombra suave
    for i in range(1, 4):
        grow = i * 1.6
        sr = orb_rect.adjusted(-grow, -grow * 0.3 + 1.5, grow, grow + 1.5)
        sp = QPainterPath()
        sp.addEllipse(sr)
        painter.fillPath(sp, QColor(0, 0, 0, max(4, 24 - i * 6)))

    clip = QPainterPath()
    clip.addEllipse(orb_rect)
    painter.setClipPath(clip)

    is_pure_oled = bool(not theme.is_translucent and theme.is_album_aura)
    if drag_hover:
        pulse = 0.72 + 0.28 * math.sin(anim_phase * 2.6)
        painter.fillRect(orb_rect, QColor(c1.red(), c1.green(), c1.blue(), int(205 + 35 * pulse)))
        dy = math.sin(anim_phase * 3.0) * 2.0
        px = draw_icon_pixmap("upload_drop", size=18, color="#FFFFFF")
        painter.drawPixmap(int(orb_rect.center().x() - 9), int(orb_rect.center().y() - 9 + dy), px)
    elif media.source != "none":
        # Base oscura de disco de vinilo
        painter.fillRect(orb_rect, QColor(0, 0, 0, 255) if is_pure_oled else QColor(11, 13, 19, 246))

        center = orb_rect.center()
        inner = orb_rect.adjusted(2.2, 2.2, -2.2, -2.2)

        painter.save()
        painter.translate(center)
        painter.rotate(spin_angle)
        painter.translate(-center)

        inner_clip = QPainterPath()
        inner_clip.addEllipse(inner)
        painter.setClipPath(inner_clip, Qt.ClipOperation.IntersectClip)

        if artwork is not None and not artwork.isNull():
            painter.drawImage(inner, artwork)
        else:
            disc_bg = QRadialGradient(center, inner.width() * 0.65)
            disc_bg.setColorAt(0.0, QColor(c1.red(), c1.green(), c1.blue(), 190))
            disc_bg.setColorAt(0.58, QColor(c2.red(), c2.green(), c2.blue(), 120))
            disc_bg.setColorAt(1.0, QColor(0, 0, 0, 255) if is_pure_oled else QColor(14, 17, 25, 245))
            painter.fillRect(inner, disc_bg)
            px = draw_icon_pixmap("music", size=15, color="#FFFFFF")
            painter.drawPixmap(int(center.x() - 7.5), int(center.y() - 7.5), px)

        # Surcos sutiles del vinilo
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(255, 255, 255, 26), 0.75))
        painter.drawEllipse(inner.adjusted(2.5, 2.5, -2.5, -2.5))
        painter.setPen(QPen(QColor(0, 0, 0, 65), 0.75))
        painter.drawEllipse(inner.adjusted(5.8, 5.8, -5.8, -5.8))

        painter.restore()

        # Reflejo diagonal fijo para sensación de disco real girando
        sheen = QLinearGradient(orb_rect.topLeft(), orb_rect.bottomRight())
        sheen.setColorAt(0.0, QColor(255, 255, 255, 42))
        sheen.setColorAt(0.38, QColor(255, 255, 255, 8))
        sheen.setColorAt(0.55, QColor(255, 255, 255, 0))
        sheen.setColorAt(0.75, QColor(255, 255, 255, 24))
        sheen.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.fillRect(orb_rect, sheen)

        if not media.is_playing:
            painter.fillRect(orb_rect, QColor(0, 0, 0, 72))

        # Eje central metálico del vinilo
        spindle = QRectF(center.x() - 2.6, center.y() - 2.6, 5.2, 5.2)
        painter.setPen(QPen(QColor(255, 255, 255, 160), 1.0))
        painter.setBrush(QColor(10, 12, 18, 245))
        painter.drawEllipse(spindle)
    else:
        if is_pure_oled:
            painter.fillRect(orb_rect, QColor(0, 0, 0, 255))
        else:
            bg = QRadialGradient(orb_rect.center(), orb_rect.width() * 0.65)
            bg.setColorAt(0.0, QColor(28, 32, 48, 242))
            bg.setColorAt(1.0, QColor(8, 10, 16, 248))
            painter.fillRect(orb_rect, bg)
        px = draw_icon_pixmap("gemini", size=16, color=c1.name())
        painter.drawPixmap(int(orb_rect.center().x() - 8), int(orb_rect.center().y() - 8), px)

    painter.setClipping(False)
    glow = max(0.0, min(1.0, float(hover_glow)))
    if glow > 0.01:
        g_rect = orb_rect.adjusted(-2.2, -2.2, 2.2, 2.2)
        g_col = QColor(c1)
        g_col.setAlpha(int(120 * glow))
        painter.setPen(QPen(g_col, 2.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(g_rect)

    pr = max(0.0, min(1.0, float(pulse_ring)))
    if pr > 0.01:
        spread = (1.0 - pr) * 7.0
        p_rect = orb_rect.adjusted(-spread, -spread, spread, spread)
        p_col = QColor(c1)
        p_col.setAlpha(int(165 * pr))
        painter.setPen(QPen(p_col, 1.8 * pr + 0.6))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(p_rect)

    ring_grad = QLinearGradient(orb_rect.topLeft(), orb_rect.bottomRight())
    ring_grad.setColorAt(0.0, c1 if (media.is_playing or glow > 0.2) else QColor(255, 255, 255, 110))
    ring_grad.setColorAt(1.0, c2 if (media.is_playing or glow > 0.2) else QColor(255, 255, 255, 55))
    painter.setPen(QPen(ring_grad, 1.8 if (media.is_playing or glow > 0.2) else 1.2))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawEllipse(orb_rect.adjusted(0.8, 0.8, -0.8, -0.8))

    if unread_notifs > 0:
        dot = QRectF(orb_rect.right() - 9.0, orb_rect.top() + 1.0, 8.0, 8.0)
        painter.setPen(QPen(QColor("#090B10"), 1.4))
        painter.setBrush(QColor(theme.warning))
        painter.drawEllipse(dot)

    painter.restore()


def paint_fullscreen_micro(
    painter: QPainter,
    rect: QRectF,
    theme: ThemeSpec,
    opacity: float = 1.0,
) -> None:
    """Pinta una micro-barra sutil de ~6px en apps de pantalla completa."""
    op = max(0.0, min(1.0, float(opacity)))
    if op <= 0.01:
        return
    painter.save()
    painter.setOpacity(op)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    r = rect.height() / 2.0
    painter.setPen(QPen(QColor(255, 255, 255, 65), 0.8))
    painter.setBrush(QColor(18, 22, 32, 130))
    painter.drawRoundedRect(rect, r, r)
    accent = QColor(theme.accent)
    accent.setAlpha(155)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(accent)
    w = rect.width() * 0.36
    painter.drawRoundedRect(QRectF(rect.center().x() - w / 2.0, rect.top() + 1.5, w, rect.height() - 3.0), 1.5, 1.5)
    painter.restore()


@dataclass(frozen=True)
class ToastAction:
    """Botón de acción discreto dentro de una notificación toast."""

    id: str
    label: str
    primary: bool = True
    callback: Optional[Callable[[], None]] = None


def _is_light_color(col: QColor) -> bool:
    lum = (0.299 * col.red() + 0.587 * col.green() + 0.114 * col.blue()) / 255.0
    return lum >= 0.58


def compute_toast_action_rects(
    pill_rect: QRectF,
    actions: Sequence[ToastAction],
    font_scale: float = 1.0,
) -> list[QRectF]:
    """Calcula rectángulos alineados a la derecha para los botones de acción del toast."""
    if not actions:
        return []
    inner = pill_rect.adjusted(12.0, 4.0, -12.0, -4.0)
    _f, fm = get_cached_font_metrics("Segoe UI", _fs(11, font_scale), bold=True)

    bh = 26.0
    gap = 6.0
    by = inner.center().y() - bh / 2.0
    widths = [max(44.0, math.ceil(fm.horizontalAdvance(a.label)) + 20.0) for a in actions]

    rects: list[QRectF] = []
    right_x = inner.right()
    for w in reversed(widths):
        x = right_x - w
        rects.append(QRectF(x, by, w, bh))
        right_x = x - gap
    rects.reverse()
    return rects


_TOAST_CATEGORY_STYLE: dict[str, tuple[str, str]] = {
    "bluetooth": ("#38BDF8", "bluetooth"),
    "gamepad": ("#22C55E", "gamepad"),
    "gamer": ("#22C55E", "gamepad"),
    "display": ("#A855F7", "monitor"),
    "tv": ("#A855F7", "tv"),
    "alert": ("#F59E0B", "alert"),
    "warning": ("#EF4444", "alert"),
    "music": ("#E0526D", "music"),
    "clipboard": ("#5AC8FA", "clipboard"),
    "otp": ("#F59E0B", "clipboard"),
    "shelf": ("#34D399", "shelf"),
    "screenshot": ("#E0526D", "screenshot"),
    "download": ("#34D399", "download"),
    "context_focus": ("#E0526D", "pomodoro"),
    "context_break": ("#6FCF97", "coffee"),
    "context_meeting": ("#F59E0B", "video"),
    "context_study": ("#E0526D", "book"),
    "context_code": ("#6BA4C8", "code"),
    "discord": ("#5865F2", "headphones"),
    "info": ("#E0526D", "bell"),
}


def paint_compact_pill_content(
    painter: QPainter,
    pill_rect: QRectF,
    theme: ThemeSpec,
    media: MediaSnapshot,
    artwork: Optional[QImage],
    active_lyric: str,
    weather: dict,
    pomo_running: bool,
    pomo_text: str,
    pomo_progress: float,
    next_event_title: str,
    anim_phase: float,
    toast_title: str = "",
    toast_subtitle: str = "",
    unread_notifs: int = 0,
    show_lyrics: bool = True,
    wave_colors: Optional[tuple[QColor, QColor]] = None,
    wave_level: float = 0.0,
    audio_peak: float = 0.0,
    radius: float = 19.0,
    font_scale: float = 1.0,
    drag_hover: bool = False,
    lyric_alpha: float = 1.0,
    shelf_count: int = 0,
    clip_pulse: float = 0.0,
    drag_pos_x: float = -1.0,
    eye_gaze: tuple[float, float] = (0.0, 0.0),
    eye_blink: float = 0.0,
    gaming_mode: bool = False,
    eye_mood: str = "normal",
    toast_category: str = "info",
    toast_badge: str = "",
    toast_progress: float = 1.0,
    download_info: Optional[object] = None,
    audio_bands: Optional[tuple[float, ...] | list[float]] = None,
    beat_energy: float = 0.0,
    audio_intensity: float = 0.35,
    toast_actions: Optional[Sequence[ToastAction]] = None,
    toast_hovered_idx: int = -1,
    context_label: str = "",
    context_icon: str = "",
    context_accent: str = "",
    pending_todos: int = 0,
) -> None:
    """Dibuja el contenido nítido dentro de la píldora compacta, letras estilo Nusa o Toast Peek."""
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

    pad_x = 10.0 if (pill_rect.width() <= 130.0 and not toast_title) else 12.0
    inner = pill_rect.adjusted(pad_x, 4.0, -pad_x, -4.0)
    text_primary = parse_css_color(theme.text_primary, "#FFFFFF")
    text_secondary = parse_css_color(theme.text_secondary, "#CBD5E1")
    accent = parse_css_color(theme.accent, "#E0526D")

    # Modo Drag-Over al arrastrar archivos sobre la píldora (fondo oscuro + foco de color sin líneas punteadas)
    if drag_hover:
        clip = QPainterPath()
        clip.addRoundedRect(pill_rect, radius, radius)
        painter.setClipPath(clip)
        painter.fillRect(pill_rect, QColor(6, 9, 16, 175))
        spot_x = drag_pos_x if drag_pos_x >= pill_rect.left() and drag_pos_x <= pill_rect.right() else pill_rect.center().x()
        glow = QRadialGradient(QPointF(spot_x, pill_rect.center().y()), pill_rect.width() * 0.55)
        glow.setColorAt(0.0, QColor(accent.red(), accent.green(), accent.blue(), 148))
        glow.setColorAt(0.65, QColor(accent.red(), accent.green(), accent.blue(), 42))
        glow.setColorAt(1.0, QColor(0, 0, 0, 0))
        painter.fillRect(pill_rect, glow)
        painter.setClipping(False)

        icon_px = draw_icon_pixmap("upload_drop", size=17, color="#FFFFFF")
        cy = inner.center().y()
        painter.drawPixmap(int(inner.left() + 4), int(cy - 8.5), icon_px)
        f_drop = QFont("Segoe UI", 12)
        f_drop.setPixelSize(_fs(12, font_scale))
        f_drop.setBold(True)
        painter.setFont(f_drop)
        painter.setPen(QColor("#FFFFFF"))
        painter.drawText(
            inner.adjusted(26, 0, -4, 0),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignCenter,
            "Suelta para guardar en Estante",
        )
        painter.restore()
        return

    # Modo Toast Peek estilizado (notificación por categoría con icono, glow y barra de tiempo)
    if toast_title:
        cat_hex, icon_name = _TOAST_CATEGORY_STYLE.get(
            (toast_category or "info").lower(),
            (theme.accent, "bell"),
        )
        cat_col = QColor(cat_hex if toast_category != "info" else theme.accent)

        clip = QPainterPath()
        clip.addRoundedRect(pill_rect, radius, radius)
        painter.save()
        painter.setClipPath(clip)

        # Halo radial suave a la izquierda con el color de la categoría
        glow = QRadialGradient(QPointF(pill_rect.left() + 26.0, pill_rect.center().y()), pill_rect.width() * 0.42)
        glow.setColorAt(0.0, QColor(cat_col.red(), cat_col.green(), cat_col.blue(), 68))
        glow.setColorAt(0.65, QColor(cat_col.red(), cat_col.green(), cat_col.blue(), 16))
        glow.setColorAt(1.0, QColor(0, 0, 0, 0))
        painter.fillRect(pill_rect, glow)

        # Barra fina inferior de progreso
        tp = max(0.0, min(1.0, float(toast_progress)))
        if tp > 0.01:
            bar_h = 2.2
            bar_w = max(0.0, (pill_rect.width() - 28.0) * tp)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(cat_col.red(), cat_col.green(), cat_col.blue(), 175))
            painter.drawRoundedRect(
                QRectF(pill_rect.left() + 14.0, pill_rect.bottom() - bar_h - 1.5, bar_w, bar_h),
                1.1,
                1.1,
            )
        painter.restore()

        badge_size = 30.0
        bx = inner.left()
        by = inner.center().y() - badge_size / 2.0
        painter.setPen(QPen(QColor(cat_col.red(), cat_col.green(), cat_col.blue(), 120), 1.0))
        painter.setBrush(QColor(cat_col.red(), cat_col.green(), cat_col.blue(), 44))
        painter.drawEllipse(QRectF(bx, by, badge_size, badge_size))
        ico_px = draw_icon_pixmap(icon_name, size=16, color=cat_col.lighter(130).name())
        painter.drawPixmap(int(bx + (badge_size - 16) / 2.0), int(by + (badge_size - 16) / 2.0), ico_px)

        right_badge_w = 0.0
        clean_badge = (toast_badge or "").strip()
        if toast_actions:
            act_rects = compute_toast_action_rects(pill_rect, toast_actions, font_scale)
            f_act = QFont("Segoe UI", 11)
            f_act.setPixelSize(_fs(11, font_scale))
            f_act.setBold(True)
            painter.setFont(f_act)
            for idx, (act, a_rect) in enumerate(zip(toast_actions, act_rects)):
                is_hov = idx == toast_hovered_idx
                if act.primary:
                    fill_col = cat_col.lighter(118) if is_hov else QColor(cat_col)
                    fill_col.setAlpha(235 if is_hov else 210)
                    painter.setPen(QPen(cat_col.lighter(140), 1.0))
                    painter.setBrush(fill_col)
                    painter.drawRoundedRect(a_rect, a_rect.height() / 2.0, a_rect.height() / 2.0)
                    painter.setPen(QColor("#090B10") if _is_light_color(fill_col) else QColor("#FFFFFF"))
                else:
                    painter.setPen(QPen(QColor(255, 255, 255, 92 if is_hov else 54), 1.0))
                    painter.setBrush(QColor(255, 255, 255, 38 if is_hov else 18))
                    painter.drawRoundedRect(a_rect, a_rect.height() / 2.0, a_rect.height() / 2.0)
                    painter.setPen(QColor("#F8FAFC"))
                painter.drawText(a_rect, Qt.AlignmentFlag.AlignCenter, act.label)
            if act_rects:
                right_badge_w = max(0.0, inner.right() - act_rects[0].left()) + 8.0
        elif clean_badge:
            is_otp_action = (toast_category or "").lower() == "otp"
            f_b = QFont("Segoe UI", 11 if is_otp_action else 10)
            f_b.setPixelSize(_fs(11 if is_otp_action else 10, font_scale))
            f_b.setBold(True)
            painter.setFont(f_b)
            bw = float(painter.fontMetrics().horizontalAdvance(clean_badge) + (22 if is_otp_action else 16))
            bh = 25.0 if is_otp_action else 22.0
            b_rect = QRectF(inner.right() - bw, inner.center().y() - bh / 2.0, bw, bh)
            if is_otp_action:
                painter.setPen(QPen(cat_col.lighter(135), 1.1))
                painter.setBrush(QColor(cat_col.red(), cat_col.green(), cat_col.blue(), 195))
                painter.drawRoundedRect(b_rect, bh / 2.0, bh / 2.0)
                painter.setPen(QColor("#090B10"))
            else:
                painter.setPen(QPen(QColor(cat_col.red(), cat_col.green(), cat_col.blue(), 145), 1.0))
                painter.setBrush(QColor(cat_col.red(), cat_col.green(), cat_col.blue(), 42))
                painter.drawRoundedRect(b_rect, bh / 2.0, bh / 2.0)
                painter.setPen(QColor("#F8FAFC"))
            painter.drawText(b_rect, Qt.AlignmentFlag.AlignCenter, clean_badge)
            right_badge_w = bw + 8.0

        txt_x = bx + badge_size + 10.0
        txt_w = max(40.0, inner.right() - txt_x - right_badge_w)
        t_rect = QRectF(txt_x, inner.top() + 2.0, txt_w, 19.0)
        s_rect = QRectF(txt_x, inner.top() + 21.0, txt_w, 16.0)

        f_title = QFont("Segoe UI", 12)
        f_title.setPixelSize(_fs(12, font_scale))
        f_title.setBold(True)
        painter.setFont(f_title)
        painter.setPen(text_primary)
        elided_t = painter.fontMetrics().elidedText(toast_title, Qt.TextElideMode.ElideRight, int(t_rect.width()))
        painter.drawText(t_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided_t)

        if toast_subtitle:
            f_sub = QFont("Segoe UI", 11)
            f_sub.setPixelSize(_fs(11, font_scale))
            painter.setFont(f_sub)
            painter.setPen(text_secondary)
            elided_s = painter.fontMetrics().elidedText(
                toast_subtitle, Qt.TextElideMode.ElideRight, int(s_rect.width())
            )
            painter.drawText(s_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided_s)

        painter.restore()
        return

    is_lyric_style = bool(show_lyrics and media.source != "none")

    # Ondas inferiores ultra-discretas (el protagonismo rítmico vive en el difuminado inferior)
    eff_int = max(0.0, min(1.0, float(audio_intensity)))
    if media.source != "none" and wave_level > 0.01 and eff_int > 0.01:
        c1, c2 = wave_colors if wave_colors is not None else (accent, accent.darker(135))
        eff_level = wave_level * (0.18 + 0.38 * eff_int)
        _paint_bottom_waves(
            painter,
            pill_rect,
            radius,
            c1,
            c2,
            anim_phase,
            eff_level,
            audio_peak=audio_peak,
            audio_bands=audio_bands,
            beat_energy=beat_energy,
            intensity=eff_int,
        )

    # ── Modo Letras estilo Nusa (siempre consistente al reproducir con letras activas) ──
    if is_lyric_style:
        art_size = 26.0
        cy = inner.center().y()
        art_rect = QRectF(pill_rect.left() + 8.0, cy - art_size / 2.0, art_size, art_size)
        if artwork is not None and not artwork.isNull():
            clip = QPainterPath()
            clip.addEllipse(art_rect)
            painter.save()
            painter.setClipPath(clip)
            painter.drawImage(art_rect, artwork)
            painter.restore()
        else:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(accent.red(), accent.green(), accent.blue(), 64))
            painter.drawEllipse(art_rect)
            px = draw_icon_pixmap("music", size=14, color="#FFFFFF")
            painter.drawPixmap(int(art_rect.center().x() - 7), int(art_rect.center().y() - 7), px)

        right_pad = 16.0
        if unread_notifs > 0:
            bass_drv = float(audio_bands[0]) if (audio_bands and len(audio_bands) >= 1) else float(audio_peak)
            dot_pulse = (
                max(0.0, min(1.0, float(beat_energy) * 0.60 + bass_drv * 0.25 + float(audio_peak) * 0.15))
                if media.is_playing
                else 0.0
            )
            dot_cx = pill_rect.right() - 11.0
            warn_col = QColor(theme.warning)
            if dot_pulse > 0.03:
                halo_r = 6.5 + dot_pulse * 3.0
                halo = QRadialGradient(QPointF(dot_cx, cy), halo_r)
                halo.setColorAt(0.0, QColor(warn_col.red(), warn_col.green(), warn_col.blue(), int(58 * dot_pulse)))
                halo.setColorAt(1.0, QColor(warn_col.red(), warn_col.green(), warn_col.blue(), 0))
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(halo)
                painter.drawEllipse(QPointF(dot_cx, cy), halo_r, halo_r)
            dot_size = 6.0 + dot_pulse * 0.85
            dot_r = QRectF(dot_cx - dot_size / 2.0, cy - dot_size / 2.0, dot_size, dot_size)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(warn_col.lighter(100 + int(18 * dot_pulse)))
            painter.drawEllipse(dot_r)
            right_pad = 24.0

        text_rect = QRectF(
            art_rect.right() + 10.0,
            pill_rect.top() + 2.0,
            max(40.0, pill_rect.right() - (art_rect.right() + 10.0) - right_pad),
            pill_rect.height() - 4.0,
        )
        display_txt = resolve_compact_lyric_text(media, active_lyric)
        f_lyr = QFont("Segoe UI", 13)
        f_lyr.setPixelSize(_fs(13, font_scale))
        f_lyr.setWeight(QFont.Weight.DemiBold)
        painter.setFont(f_lyr)
        txt_col = QColor(255, 255, 255, int(255 * max(0.15, min(1.0, lyric_alpha))))
        painter.setPen(txt_col)
        elided_l = painter.fontMetrics().elidedText(
            display_txt, Qt.TextElideMode.ElideRight, int(text_rect.width())
        )
        painter.drawText(
            text_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided_l
        )
        painter.restore()
        return

    # ── Modo Descarga Activa (Línea de tiempo para Steam / Chrome) ──
    if download_info is not None and getattr(download_info, "active", False) and not gaming_mode:
        cy = inner.center().y() - 1.5
        dl_src = str(getattr(download_info, "source", "chrome"))
        dl_done = bool(getattr(download_info, "completed", False))
        dl_col = QColor("#34D399" if dl_done else ("#38BDF8" if dl_src == "steam" else "#34D399"))
        dl_px = draw_icon_pixmap("download", size=14, color=dl_col.name())
        painter.drawPixmap(int(inner.left()), int(cy - 7), dl_px)

        prog = getattr(download_info, "progress", None)
        dl_mb = float(getattr(download_info, "downloaded_mb", 0.0) or 0.0)
        spd = float(getattr(download_info, "speed_mbps", 0.0) or 0.0)
        if dl_done:
            right_txt = "100% OK"
        elif prog is not None:
            pct_i = int(round(max(0.0, min(1.0, float(prog))) * 100))
            right_txt = f"{pct_i}% · {spd:.1f}/s" if spd > 0.05 else f"{pct_i}%"
        elif spd > 0.05:
            right_txt = f"{dl_mb:.1f} MB · {spd:.1f} MB/s"
        else:
            right_txt = f"{dl_mb:.1f} MB"

        f_dl = QFont("Segoe UI", 11)
        f_dl.setPixelSize(_fs(11, font_scale))
        f_dl.setBold(True)
        painter.setFont(f_dl)
        rw = float(painter.fontMetrics().horizontalAdvance(right_txt) + 6)

        painter.setPen(dl_col)
        painter.drawText(
            QRectF(inner.right() - rw, inner.top(), rw, inner.height() - 4.0),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
            right_txt,
        )

        name_txt = str(getattr(download_info, "name", "Descargando"))
        name_rect = QRectF(inner.left() + 19.0, inner.top(), max(40.0, inner.width() - 24.0 - rw), inner.height() - 4.0)
        painter.setPen(text_primary)
        elided_n = painter.fontMetrics().elidedText(name_txt, Qt.TextElideMode.ElideRight, int(name_rect.width()))
        painter.drawText(name_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided_n)

        # Línea de tiempo en el borde inferior de la píldora
        bar_rect = QRectF(inner.left() + 2.0, pill_rect.bottom() - 5.0, max(20.0, inner.width() - 4.0), 3.0)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(255, 255, 255, 34))
        painter.drawRoundedRect(bar_rect, 1.5, 1.5)
        painter.setBrush(dl_col)
        if prog is not None:
            fill_w = max(4.0, bar_rect.width() * max(0.0, min(1.0, float(prog))))
            painter.drawRoundedRect(QRectF(bar_rect.left(), bar_rect.top(), fill_w, bar_rect.height()), 1.5, 1.5)
        else:
            seg_w = max(24.0, bar_rect.width() * 0.28)
            sweep = (math.sin(anim_phase * 1.4) + 1.0) * 0.5
            seg_x = bar_rect.left() + sweep * (bar_rect.width() - seg_w)
            painter.drawRoundedRect(QRectF(seg_x, bar_rect.top(), seg_w, bar_rect.height()), 1.5, 1.5)

        painter.restore()
        return

    # ── Modo Compacto en Reposo Contextual (badge/gema vino + hora + clima) ──
    if media.source == "none" and not pomo_running:
        cy = inner.center().y()
        cp = max(0.0, min(1.0, float(clip_pulse)))
        if cp > 0.01:
            ring_col = QColor(accent)
            ring_col.setAlpha(int(120 * cp))
            clip = QPainterPath()
            clip.addRoundedRect(pill_rect, radius, radius)
            painter.save()
            painter.setClipPath(clip)
            painter.setPen(QPen(ring_col, 2.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(pill_rect.adjusted(1.0, 1.0, -1.0, -1.0), radius, radius)
            painter.restore()

        now_str = datetime.now().strftime("%H:%M")
        f_t = QFont("Segoe UI", 12)
        f_t.setPixelSize(_fs(12, font_scale))
        f_t.setBold(True)
        painter.setFont(f_t)
        fm = painter.fontMetrics()
        time_w = float(fm.horizontalAdvance(now_str) + 2)

        has_weather = bool(weather and "temp" in weather)
        ctx_clean = (context_label or "").strip()
        left_cluster_w = 0.0

        if gaming_mode:
            dot_x = inner.left() + 3.0 if has_weather else (inner.center().x() - (time_w + 10.0) / 2.0)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#C2591A"))
            painter.drawEllipse(QRectF(dot_x, cy - 2.5, 5.0, 5.0))
            left_cluster_w = 11.0
        elif ctx_clean:
            ctx_col = parse_css_color(context_accent or accent.name(), "#E0526D")
            f_ctx = QFont("Segoe UI", 11)
            f_ctx.setPixelSize(_fs(11, font_scale))
            f_ctx.setWeight(QFont.Weight.DemiBold)
            painter.setFont(f_ctx)
            lbl_w = float(painter.fontMetrics().horizontalAdvance(ctx_clean))
            chip_w = min(98.0, 22.0 + lbl_w + 8.0)
            chip_h = 20.0
            chip_r = QRectF(inner.left(), cy - chip_h / 2.0, chip_w, chip_h)
            painter.setPen(QPen(QColor(ctx_col.red(), ctx_col.green(), ctx_col.blue(), 110), 1.0))
            painter.setBrush(QColor(ctx_col.red(), ctx_col.green(), ctx_col.blue(), 36))
            painter.drawRoundedRect(chip_r, chip_h / 2.0, chip_h / 2.0)
            ico_px = draw_icon_pixmap(context_icon or "book", size=12, color=ctx_col.lighter(135).name())
            painter.drawPixmap(int(chip_r.left() + 6.0), int(cy - 6.0), ico_px)
            painter.setPen(QColor("#F8FAFC"))
            txt_r = QRectF(chip_r.left() + 21.0, chip_r.top(), max(12.0, chip_r.width() - 26.0), chip_h)
            elided_ctx = painter.fontMetrics().elidedText(ctx_clean, Qt.TextElideMode.ElideRight, int(txt_r.width()))
            painter.drawText(txt_r, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided_ctx)
            left_cluster_w = chip_w + 8.0
            painter.setFont(f_t)
        elif pending_todos > 0:
            wine_col = parse_css_color(accent.name(), "#E0526D")
            count_txt = str(pending_todos) if pending_todos <= 9 else "9+"
            badge_d = 16.0
            badge_r = QRectF(inner.left(), cy - badge_d / 2.0, badge_d, badge_d)
            painter.setPen(QPen(QColor(wine_col.red(), wine_col.green(), wine_col.blue(), 135), 1.0))
            painter.setBrush(QColor(wine_col.red(), wine_col.green(), wine_col.blue(), 52))
            painter.drawEllipse(badge_r)
            f_cnt = QFont("Segoe UI", 9)
            f_cnt.setPixelSize(9)
            f_cnt.setBold(True)
            painter.setFont(f_cnt)
            painter.setPen(QColor("#FFFFFF"))
            painter.drawText(badge_r, Qt.AlignmentFlag.AlignCenter, count_txt)
            left_cluster_w = 19.0
            painter.setFont(f_t)
        else:
            gem_col = parse_css_color(accent.name(), "#E0526D")
            gx = inner.left() + 5.5
            halo = QRadialGradient(QPointF(gx, cy), 8.0)
            halo.setColorAt(0.0, QColor(gem_col.red(), gem_col.green(), gem_col.blue(), 115))
            halo.setColorAt(1.0, QColor(gem_col.red(), gem_col.green(), gem_col.blue(), 0))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(halo)
            painter.drawEllipse(QPointF(gx, cy), 8.0, 8.0)
            painter.setBrush(gem_col.lighter(115))
            painter.drawEllipse(QRectF(gx - 2.6, cy - 2.6, 5.2, 5.2))
            left_cluster_w = 13.0

        right_w = 0.0
        if unread_notifs > 0:
            nd_x = inner.right() - 6.0
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(theme.warning))
            painter.drawEllipse(QRectF(nd_x - 3.0, cy - 3.0, 6.0, 6.0))
            right_w += 11.0

        if has_weather:
            temp_str = WeatherService.format_temp(
                weather.get("temp"), str(weather.get("unit") or "C"), with_unit=False
            )
            tw = float(fm.horizontalAdvance(temp_str) + 2)
            icon_name = wmo_to_icon_name(int(weather.get("code", 0)), bool(weather.get("is_day", True)))
            icon_px = draw_icon_pixmap(icon_name, size=14, color=theme.text_primary)
            rx = inner.right() - right_w - tw - 17.0
            painter.drawPixmap(int(rx), int(cy - 7.0), icon_px)
            painter.setPen(text_primary)
            painter.drawText(
                QRectF(rx + 17.0, inner.top(), tw, inner.height()),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                temp_str,
            )
            right_w += tw + 22.0

        painter.setPen(text_primary)
        avail_left = inner.left() + left_cluster_w
        avail_right = inner.right() - right_w
        if avail_right - avail_left >= time_w:
            tx = (avail_left + avail_right - time_w) * 0.5
        else:
            tx = avail_left
        painter.drawText(
            QRectF(tx, inner.top(), time_w, inner.height()),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignCenter,
            now_str,
        )

        painter.restore()
        return

    # ── Lado Izquierdo (Carátula / Anillo Pomodoro / Punto) ──
    left_x = inner.left()
    cy = inner.center().y()
    consumed_left = 0.0

    if media.source != "none" and (media.is_playing or not show_lyrics):
        art_size = 24.0
        art_rect = QRectF(left_x, cy - art_size / 2.0, art_size, art_size)
        if artwork is not None and not artwork.isNull():
            clip = QPainterPath()
            clip.addRoundedRect(art_rect, 6.0, 6.0)
            painter.save()
            painter.setClipPath(clip)
            painter.drawImage(art_rect, artwork)
            painter.restore()
        else:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(accent.red(), accent.green(), accent.blue(), 45))
            painter.drawRoundedRect(art_rect, 6.0, 6.0)
            px = draw_icon_pixmap("music", size=14, color=theme.accent)
            painter.drawPixmap(
                int(art_rect.center().x() - 7), int(art_rect.center().y() - 7), px
            )
        consumed_left = art_size + 10.0

    elif pomo_running:
        ring_size = 22.0
        ring_rect = QRectF(left_x, cy - ring_size / 2.0, ring_size, ring_size)
        painter.setPen(QPen(parse_css_color(theme.border_color, "#FFFFFF"), 2.5))
        painter.drawEllipse(ring_rect)
        painter.setPen(QPen(accent, 2.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        span = int(-360 * 16 * max(0.0, min(1.0, pomo_progress)))
        painter.drawArc(ring_rect, 90 * 16, span)
        consumed_left = ring_size + 8.0

    else:
        dot_rect = QRectF(left_x + 2, cy - 4, 8, 8)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(theme.warning if unread_notifs > 0 else theme.accent))
        painter.drawEllipse(dot_rect)
        consumed_left = 16.0

    # ── Lado Derecho (Indicador de notificación + Clima) ──
    right_w = 0.0
    if unread_notifs > 0:
        bell_px = draw_icon_pixmap("bell", size=14, color=theme.warning)
        bell_x = inner.right() - 15.0
        painter.drawPixmap(int(bell_x), int(cy - 7), bell_px)
        right_w += 20.0

    if weather and "temp" in weather:
        temp_str = WeatherService.format_temp(
            weather.get("temp"), str(weather.get("unit") or "C"), with_unit=False
        )
        f_w = QFont("Segoe UI", 12)
        f_w.setPixelSize(_fs(12, font_scale))
        f_w.setBold(True)
        painter.setFont(f_w)
        fm = painter.fontMetrics()
        tw = fm.horizontalAdvance(temp_str)
        icon_name = wmo_to_icon_name(int(weather.get("code", 0)), bool(weather.get("is_day", True)))
        icon_px = draw_icon_pixmap(icon_name, size=16, color=theme.text_primary)
        w_block = 18.0 + 4.0 + tw
        rx = inner.right() - right_w - w_block
        right_w += w_block
        painter.drawPixmap(int(rx), int(cy - 8), icon_px)
        painter.setPen(text_primary)
        painter.drawText(
            QRectF(rx + 20, inner.top(), tw + 2, inner.height()),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            temp_str,
        )

    # ── Centro (Canción / Pomodoro / Hora + Próxima cita) ──
    center_rect = QRectF(
        inner.left() + consumed_left,
        inner.top(),
        max(40.0, inner.width() - consumed_left - right_w - 8.0),
        inner.height(),
    )

    if media.source != "none" and (media.is_playing or not show_lyrics):
        center_text = f"{media.title} — {media.artist}" if show_lyrics else media.title
        f_c = QFont("Segoe UI", 12)
        f_c.setPixelSize(_fs(11 if not show_lyrics else 12, font_scale))
        f_c.setBold(True)
        painter.setFont(f_c)
        painter.setPen(text_primary)
        elided = painter.fontMetrics().elidedText(
            center_text, Qt.TextElideMode.ElideRight, int(center_rect.width())
        )
        painter.drawText(
            center_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignHCenter, elided
        )

    elif pomo_running:
        center_text = f"Enfoque {pomo_text}"
        f_c = QFont("Segoe UI", 12)
        f_c.setPixelSize(_fs(12, font_scale))
        f_c.setBold(True)
        painter.setFont(f_c)
        painter.setPen(text_primary)
        painter.drawText(center_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, center_text)

    else:
        now_str = datetime.now().strftime("%H:%M")
        main_label = f"{now_str}  •  {next_event_title}" if next_event_title else f"{now_str}  •  Ailand"
        f_c = QFont("Segoe UI", 12)
        f_c.setPixelSize(_fs(12, font_scale))
        f_c.setBold(True)
        painter.setFont(f_c)
        painter.setPen(text_primary)
        elided = painter.fontMetrics().elidedText(
            main_label, Qt.TextElideMode.ElideRight, int(center_rect.width())
        )
        painter.drawText(center_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided)

    painter.restore()
