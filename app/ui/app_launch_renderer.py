"""Renderizador 2D puro (QPainter, 0 shaders) para animaciones de apertura de aplicaciones y efecto TV CRT."""

from __future__ import annotations

import math
from typing import Optional

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)

from app.icons import draw_icon_pixmap
from app.themes import ThemeSpec, parse_css_color


def _fs(base: int, font_scale: float) -> int:
    return max(8, int(round(base * font_scale)))


def _ease_out_cubic(t: float) -> float:
    u = max(0.0, min(1.0, float(t)))
    return 1.0 - (1.0 - u) ** 3


def _ease_in_cubic(t: float) -> float:
    u = max(0.0, min(1.0, float(t)))
    return u * u * u


def _ease_in_out_cubic(t: float) -> float:
    u = max(0.0, min(1.0, float(t)))
    return 4.0 * u * u * u if u < 0.5 else 1.0 - ((-2.0 * u + 2.0) ** 3) / 2.0


def _ease_out_back_soft(t: float) -> float:
    u = max(0.0, min(1.0, float(t)))
    c1 = 1.15
    c3 = c1 + 1.0
    return 1.0 + c3 * ((u - 1.0) ** 3) + c1 * ((u - 1.0) ** 2)


def _lerp_qrect(a: QRectF, b: QRectF, k: float) -> QRectF:
    ac = a.center()
    bc = b.center()
    cx = ac.x() + (bc.x() - ac.x()) * k
    cy = ac.y() + (bc.y() - ac.y()) * k
    w = max(8.0, a.width() + (b.width() - a.width()) * k)
    h = max(4.0, a.height() + (b.height() - a.height()) * k)
    return QRectF(cx - w * 0.5, cy - h * 0.5, w, h)


def _crt_off_frame(
    off_u: float,
    rect: QRectF,
    *,
    fade_content_fast: bool = False,
) -> dict[str, object]:
    """Calcula un colapso TV CRT puro (vertical -> línea fosforescente -> destello central -> 0)."""
    u = max(0.0, min(1.0, float(off_u)))
    if u < 0.56:
        v = _ease_in_cubic(u / 0.56)
        sx = 1.0 + 0.07 * v
        sy = max(0.05, 1.0 - 0.95 * v)
        flash_a = 0.25 + 0.75 * v
        flash_w = 1.0
    else:
        h = _ease_out_cubic((u - 0.56) / 0.44)
        sx = max(0.02, 1.07 * (1.0 - h))
        sy = 0.05
        flash_a = max(0.0, 1.0 - h * 1.15)
        flash_w = max(0.05, 1.0 - h * 0.95)
    return {
        "stage": "crt_off",
        "draw_rect": QRectF(rect),
        "radius": rect.height() * 0.5,
        "scale_x": sx,
        "scale_y": sy,
        "flash_alpha": flash_a,
        "flash_width_ratio": flash_w,
        "logo_angle": 0.0,
        "logo_scale": 1.0,
        "logo_alpha": 0.0 if fade_content_fast else max(0.0, 1.0 - u * 1.5),
        "orbit_alpha": 0.0,
        "orbit_deg": 0.0,
        "text_alpha": 0.0 if fade_content_fast else max(0.0, 1.0 - u * 1.8),
        "text_slide_x": 0.0,
        "glow_alpha": max(0.0, 1.0 - u * 1.1),
        "pulse_ring": 0.0,
        "show_normal_content": False,
        "normal_opacity": 0.0,
        "launch_opacity": max(0.0, 1.0 - max(0.0, (u - 0.52) / 0.48)),
        "sweep_phase": 1.0,
    }


def compute_app_launch_frame(
    progress: float,
    mode: str,
    return_style: str,
    start_rect: QRectF,
    badge_rect: QRectF,
    expanded_rect: QRectF,
    end_rect: QRectF,
    exit_mode: str = "normal",
) -> dict[str, object]:
    """Calcula el estado geométrico y visual 2D de la animación de apertura de app (0 shaders).

    exit_mode:
      - "normal": retorno normal a la píldora compacta (CRT off+on o suave).
      - "crt_hide": animación completa seguida de apagado CRT sin crt_on (para ocultar).
      - "crt_only_hide": solo colapso CRT rápido desde start_rect (al cerrar el aviso de Discord).
      - "discord_handoff": giro + expansión + hold limpio en expanded_rect (sin volver a compacto).
      - "hold_until_done": giro + expansión + pulso continuo sin saltos hasta finalizar la operación.
      - "micro": giro + expansión + hold + encogimiento directo hacia end_rect (fullscreen_micro).
    """
    t = max(0.0, min(1.0, float(progress)))
    ex = (exit_mode or "normal").strip().lower()
    use_crt = (return_style or "crt").strip().lower() != "smooth"

    if ex == "crt_only_hide":
        return _crt_off_frame(t, start_rect, fade_content_fast=True)

    if mode == "pulse" and ex == "normal":
        if t < 0.22:
            u = _ease_out_back_soft(t / 0.22)
            rect = _lerp_qrect(start_rect, expanded_rect, u)
            return {
                "stage": "pulse_in",
                "draw_rect": rect,
                "radius": rect.height() * 0.5,
                "scale_x": 1.0,
                "scale_y": 1.0,
                "flash_alpha": 0.0,
                "flash_width_ratio": 0.0,
                "logo_angle": -14.0 * (1.0 - min(1.0, u)),
                "logo_scale": 0.65 + 0.35 * min(1.0, u),
                "logo_alpha": min(1.0, (t / 0.22) * 1.35),
                "orbit_alpha": 0.0,
                "orbit_deg": 0.0,
                "text_alpha": max(0.0, min(1.0, (t - 0.06) / 0.16)),
                "text_slide_x": 8.0 * (1.0 - min(1.0, max(0.0, (t - 0.06) / 0.16))),
                "glow_alpha": min(1.0, t / 0.22),
                "pulse_ring": max(0.0, 1.0 - (t / 0.22)),
                "show_normal_content": t < 0.09,
                "normal_opacity": max(0.0, 1.0 - t / 0.09),
                "launch_opacity": min(1.0, t / 0.14),
                "sweep_phase": t,
            }
        if t < 0.76:
            hold_u = (t - 0.22) / 0.54
            return {
                "stage": "pulse_hold",
                "draw_rect": QRectF(expanded_rect),
                "radius": expanded_rect.height() * 0.5,
                "scale_x": 1.0,
                "scale_y": 1.0,
                "flash_alpha": 0.0,
                "flash_width_ratio": 0.0,
                "logo_angle": 0.0,
                "logo_scale": 1.0,
                "logo_alpha": 1.0,
                "orbit_alpha": 0.0,
                "orbit_deg": 0.0,
                "text_alpha": 1.0,
                "text_slide_x": 0.0,
                "glow_alpha": 1.0 - 0.22 * hold_u,
                "pulse_ring": 0.0,
                "show_normal_content": False,
                "normal_opacity": 0.0,
                "launch_opacity": 1.0,
                "sweep_phase": hold_u,
            }
        u = _ease_out_cubic((t - 0.76) / 0.24)
        rect = _lerp_qrect(expanded_rect, end_rect, u)
        return {
            "stage": "pulse_out",
            "draw_rect": rect,
            "radius": rect.height() * 0.5,
            "scale_x": 1.0,
            "scale_y": 1.0,
            "flash_alpha": 0.0,
            "flash_width_ratio": 0.0,
            "logo_angle": 0.0,
            "logo_scale": 1.0 - 0.18 * u,
            "logo_alpha": max(0.0, 1.0 - u * 1.65),
            "orbit_alpha": 0.0,
            "orbit_deg": 0.0,
            "text_alpha": max(0.0, 1.0 - u * 1.9),
            "text_slide_x": -6.0 * u,
            "glow_alpha": max(0.0, 1.0 - u * 1.4),
            "pulse_ring": 0.0,
            "show_normal_content": u >= 0.42,
            "normal_opacity": max(0.0, min(1.0, (u - 0.42) / 0.58)),
            "launch_opacity": max(0.0, 1.0 - u * 1.55),
            "sweep_phase": 1.0,
        }

    # ── Modo Completo ("full") ──
    if ex == "discord_handoff":
        spin_end, exp_end = 0.36, 0.54
    elif ex == "hold_until_done":
        spin_end, exp_end = 0.36, 0.56
    else:
        spin_end, exp_end = 0.34, 0.50

    if t < spin_end:
        u = t / spin_end
        morph_k = _ease_out_cubic(min(1.0, u / 0.34))
        rect = _lerp_qrect(start_rect, badge_rect, morph_k)
        spin_u = _ease_in_out_cubic(max(0.0, (u - 0.06) / 0.94))
        return {
            "stage": "spin",
            "draw_rect": rect,
            "radius": min(rect.width(), rect.height()) * 0.5,
            "scale_x": 1.0,
            "scale_y": 1.0,
            "flash_alpha": 0.0,
            "flash_width_ratio": 0.0,
            "logo_angle": 360.0 * spin_u,
            "logo_scale": 0.52 + 0.48 * _ease_out_cubic(min(1.0, u / 0.40)),
            "logo_alpha": min(1.0, u / 0.25),
            "orbit_alpha": math.sin(min(1.0, u) * math.pi) * 0.95,
            "orbit_deg": 540.0 * u,
            "text_alpha": 0.0,
            "text_slide_x": 12.0,
            "glow_alpha": 0.45 + 0.45 * math.sin(u * math.pi),
            "pulse_ring": max(0.0, 1.0 - u * 2.4) if u < 0.42 else 0.0,
            "show_normal_content": u < 0.22,
            "normal_opacity": max(0.0, 1.0 - u / 0.22),
            "launch_opacity": min(1.0, u / 0.24),
            "sweep_phase": 0.0,
        }

    if t < exp_end:
        u = (t - spin_end) / (exp_end - spin_end)
        k = _ease_out_back_soft(u)
        rect = _lerp_qrect(badge_rect, expanded_rect, k)
        txt_u = _ease_out_cubic(max(0.0, (u - 0.28) / 0.72))
        return {
            "stage": "expand",
            "draw_rect": rect,
            "radius": rect.height() * 0.5,
            "scale_x": 1.0,
            "scale_y": 1.0,
            "flash_alpha": 0.0,
            "flash_width_ratio": 0.0,
            "logo_angle": 0.0,
            "logo_scale": 1.0,
            "logo_alpha": 1.0,
            "orbit_alpha": max(0.0, 1.0 - u * 2.2) * 0.45,
            "orbit_deg": 540.0 + u * 90.0,
            "text_alpha": txt_u,
            "text_slide_x": 12.0 * (1.0 - txt_u),
            "glow_alpha": 0.72 + 0.28 * min(1.0, u),
            "pulse_ring": 0.0,
            "show_normal_content": False,
            "normal_opacity": 0.0,
            "launch_opacity": 1.0,
            "sweep_phase": u * 0.25,
        }

    if ex == "hold_until_done":
        hold_u = (t - exp_end) / max(0.001, 1.0 - exp_end)
        wave = 0.5 - 0.5 * math.cos(hold_u * math.pi * 2.0)
        return {
            "stage": "hold",
            "draw_rect": QRectF(expanded_rect),
            "radius": expanded_rect.height() * 0.5,
            "scale_x": 1.0,
            "scale_y": 1.0,
            "flash_alpha": 0.0,
            "flash_width_ratio": 0.0,
            "logo_angle": 0.0,
            "logo_scale": 1.0,
            "logo_alpha": 1.0,
            "orbit_alpha": 0.0,
            "orbit_deg": 0.0,
            "text_alpha": 1.0,
            "text_slide_x": 0.0,
            "glow_alpha": 0.76 + 0.24 * wave,
            "pulse_ring": 0.0,
            "show_normal_content": False,
            "normal_opacity": 0.0,
            "launch_opacity": 1.0,
            "sweep_phase": wave,
        }

    if ex == "discord_handoff":
        hold_u = (t - exp_end) / max(0.001, 1.0 - exp_end)
        return {
            "stage": "hold",
            "draw_rect": QRectF(expanded_rect),
            "radius": expanded_rect.height() * 0.5,
            "scale_x": 1.0,
            "scale_y": 1.0,
            "flash_alpha": 0.0,
            "flash_width_ratio": 0.0,
            "logo_angle": 0.0,
            "logo_scale": 1.0,
            "logo_alpha": 1.0,
            "orbit_alpha": 0.0,
            "orbit_deg": 0.0,
            "text_alpha": 1.0,
            "text_slide_x": 0.0,
            "glow_alpha": 0.92 + 0.08 * math.sin(hold_u * math.pi * 2.0),
            "pulse_ring": 0.0,
            "show_normal_content": False,
            "normal_opacity": 0.0,
            "launch_opacity": 1.0,
            "sweep_phase": 0.25 + hold_u * 0.75,
        }

    if t < 0.78:
        hold_u = (t - 0.50) / 0.28
        return {
            "stage": "hold",
            "draw_rect": QRectF(expanded_rect),
            "radius": expanded_rect.height() * 0.5,
            "scale_x": 1.0,
            "scale_y": 1.0,
            "flash_alpha": 0.0,
            "flash_width_ratio": 0.0,
            "logo_angle": 0.0,
            "logo_scale": 1.0,
            "logo_alpha": 1.0,
            "orbit_alpha": 0.0,
            "orbit_deg": 0.0,
            "text_alpha": 1.0,
            "text_slide_x": 0.0,
            "glow_alpha": 0.92 + 0.08 * math.sin(hold_u * math.pi * 2.0),
            "pulse_ring": 0.0,
            "show_normal_content": False,
            "normal_opacity": 0.0,
            "launch_opacity": 1.0,
            "sweep_phase": 0.25 + hold_u * 0.75,
        }

    # Fase 4: Salida (0.78 -> 1.00)
    ret_u = (t - 0.78) / 0.22

    if ex == "crt_hide":
        return _crt_off_frame(ret_u, expanded_rect, fade_content_fast=False)

    if ex == "micro":
        k = _ease_out_cubic(ret_u)
        rect = _lerp_qrect(expanded_rect, end_rect, k)
        return {
            "stage": "smooth_out",
            "draw_rect": rect,
            "radius": rect.height() * 0.5,
            "scale_x": 1.0,
            "scale_y": 1.0,
            "flash_alpha": 0.0,
            "flash_width_ratio": 0.0,
            "logo_angle": 0.0,
            "logo_scale": 1.0 - 0.18 * k,
            "logo_alpha": max(0.0, 1.0 - k * 1.8),
            "orbit_alpha": 0.0,
            "orbit_deg": 0.0,
            "text_alpha": max(0.0, 1.0 - k * 2.2),
            "text_slide_x": -8.0 * k,
            "glow_alpha": max(0.0, 1.0 - k * 1.5),
            "pulse_ring": 0.0,
            "show_normal_content": False,
            "normal_opacity": 0.0,
            "launch_opacity": max(0.0, 1.0 - k * 0.85),
            "sweep_phase": 1.0,
        }

    if not use_crt:
        k = _ease_out_cubic(ret_u)
        rect = _lerp_qrect(expanded_rect, end_rect, k)
        return {
            "stage": "smooth_out",
            "draw_rect": rect,
            "radius": rect.height() * 0.5,
            "scale_x": 1.0,
            "scale_y": 1.0,
            "flash_alpha": 0.0,
            "flash_width_ratio": 0.0,
            "logo_angle": 0.0,
            "logo_scale": 1.0 - 0.15 * k,
            "logo_alpha": max(0.0, 1.0 - k * 1.75),
            "orbit_alpha": 0.0,
            "orbit_deg": 0.0,
            "text_alpha": max(0.0, 1.0 - k * 2.0),
            "text_slide_x": -8.0 * k,
            "glow_alpha": max(0.0, 1.0 - k * 1.4),
            "pulse_ring": 0.0,
            "show_normal_content": k >= 0.42,
            "normal_opacity": max(0.0, min(1.0, (k - 0.42) / 0.58)),
            "launch_opacity": max(0.0, 1.0 - k * 1.7),
            "sweep_phase": 1.0,
        }

    # Efecto TV CRT normal: Apagado (0.0 -> 0.50) + Encendido en estado normal (0.50 -> 1.0)
    if ret_u < 0.50:
        return _crt_off_frame(ret_u / 0.50, expanded_rect, fade_content_fast=False)

    on_u = (ret_u - 0.50) / 0.50
    if on_u < 0.36:
        h = _ease_out_cubic(on_u / 0.36)
        sx = 0.06 + 0.96 * h
        sy = 0.06
        flash_a = 0.95 * (1.0 - 0.25 * h)
        flash_w = sx
    else:
        v = _ease_out_cubic((on_u - 0.36) / 0.64)
        sx = 1.02 - 0.02 * v
        sy = 0.06 + 0.94 * v
        flash_a = max(0.0, 0.72 * (1.0 - v * 1.25))
        flash_w = 1.0
    return {
        "stage": "crt_on",
        "draw_rect": QRectF(end_rect),
        "radius": min(end_rect.height() * 0.5, 22.0),
        "scale_x": sx,
        "scale_y": sy,
        "flash_alpha": flash_a,
        "flash_width_ratio": flash_w,
        "logo_angle": 0.0,
        "logo_scale": 1.0,
        "logo_alpha": 0.0,
        "orbit_alpha": 0.0,
        "orbit_deg": 0.0,
        "text_alpha": 0.0,
        "text_slide_x": 0.0,
        "glow_alpha": 0.0,
        "pulse_ring": 0.0,
        "show_normal_content": True,
        "normal_opacity": min(1.0, on_u / 0.30),
        "launch_opacity": 0.0,
        "sweep_phase": 1.0,
    }


def paint_crt_phosphor_line(
    painter: QPainter,
    rect: QRectF,
    accent: QColor,
    flash_alpha: float,
    width_ratio: float = 1.0,
) -> None:
    """Dibuja la línea horizontal fosforescente y destello central del efecto CRT (puro QPainter)."""
    fa = max(0.0, min(1.0, float(flash_alpha)))
    if fa <= 0.01:
        return
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    cy = rect.center().y()
    cx = rect.center().x()
    line_w = max(8.0, rect.width() * max(0.04, min(1.06, float(width_ratio))))
    x0 = cx - line_w * 0.5

    halo_h = 8.0
    halo = QLinearGradient(QPointF(cx, cy - halo_h), QPointF(cx, cy + halo_h))
    halo.setColorAt(0.0, QColor(accent.red(), accent.green(), accent.blue(), 0))
    halo.setColorAt(0.5, QColor(accent.red(), accent.green(), accent.blue(), int(150 * fa)))
    halo.setColorAt(1.0, QColor(accent.red(), accent.green(), accent.blue(), 0))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(halo)
    painter.drawRoundedRect(QRectF(x0, cy - halo_h * 0.5, line_w, halo_h), 4.0, 4.0)

    core = QLinearGradient(QPointF(x0, cy), QPointF(x0 + line_w, cy))
    core.setColorAt(0.0, QColor(255, 255, 255, int(40 * fa)))
    core.setColorAt(0.2, QColor(255, 255, 255, int(235 * fa)))
    core.setColorAt(0.5, QColor(255, 255, 255, int(255 * fa)))
    core.setColorAt(0.8, QColor(255, 255, 255, int(235 * fa)))
    core.setColorAt(1.0, QColor(255, 255, 255, int(40 * fa)))
    painter.setBrush(core)
    painter.drawRoundedRect(QRectF(x0, cy - 1.1, line_w, 2.2), 1.1, 1.1)

    if width_ratio <= 0.35:
        spark_r = 5.5 * fa + 2.0
        spark = QRadialGradient(QPointF(cx, cy), spark_r)
        spark.setColorAt(0.0, QColor(255, 255, 255, int(255 * fa)))
        spark.setColorAt(0.55, QColor(accent.red(), accent.green(), accent.blue(), int(165 * fa)))
        spark.setColorAt(1.0, QColor(0, 0, 0, 0))
        painter.setBrush(spark)
        painter.drawEllipse(QPointF(cx, cy), spark_r, spark_r)
    painter.restore()


def paint_app_launch_pill(
    painter: QPainter,
    frame: dict[str, object],
    event: object,
    theme: ThemeSpec,
    font_scale: float = 1.0,
    icon_pixmap: Optional[QPixmap] = None,
) -> None:
    """Dibuja la cápsula de lanzamiento (giro, píldora de marca, pulso o cierre CRT) sin I/O de disco."""
    launch_op = max(0.0, min(1.0, float(frame.get("launch_opacity", 1.0))))
    rect: QRectF = frame["draw_rect"]  # type: ignore[assignment]
    radius = float(frame.get("radius", rect.height() * 0.5))
    sx = float(frame.get("scale_x", 1.0))
    sy = float(frame.get("scale_y", 1.0))
    accent = parse_css_color(getattr(event, "accent_hex", "") or theme.accent, "#5865F2")
    accent2 = parse_css_color(
        getattr(event, "accent_secondary", "") or accent.lighter(120).name(),
        accent.name(),
    )
    stage = str(frame.get("stage", "hold"))
    mode = str(getattr(event, "mode", "full"))

    if launch_op > 0.01:
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.setOpacity(launch_op)

        center = rect.center()
        if abs(sx - 1.0) > 0.002 or abs(sy - 1.0) > 0.002:
            painter.translate(center)
            painter.scale(sx, sy)
            painter.translate(-center)

        pr = max(0.0, min(1.0, float(frame.get("pulse_ring", 0.0))))
        if pr > 0.01:
            spread = (1.0 - pr) * 7.5
            p_rect = rect.adjusted(-spread, -spread * 0.55, spread, spread * 0.55)
            p_col = QColor(accent.red(), accent.green(), accent.blue(), int(170 * pr))
            painter.setPen(QPen(p_col, 1.8 * pr + 0.6))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(p_rect, radius + spread * 0.5, radius + spread * 0.5)

        for i in range(1, 4):
            grow = i * 1.6
            s_path = QPainterPath()
            s_path.addRoundedRect(
                rect.adjusted(-grow, -grow * 0.25 + 1.5, grow, grow + 1.5),
                radius + grow * 0.45,
                radius + grow * 0.45,
            )
            painter.fillPath(s_path, QColor(0, 0, 0, max(4, 24 - i * 6)))

        clip = QPainterPath()
        clip.addRoundedRect(rect, radius, radius)
        painter.save()
        painter.setClipPath(clip)

        base_grad = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        base_grad.setColorAt(0.0, QColor(8, 9, 14, 248))
        base_grad.setColorAt(1.0, QColor(3, 4, 7, 252))
        painter.fillRect(rect, base_grad)

        glow_a = max(0.0, min(1.0, float(frame.get("glow_alpha", 0.8))))
        if glow_a > 0.01:
            gx = rect.center().x() if stage == "spin" else (rect.left() + 26.0)
            g_rad = max(rect.width() * (0.72 if stage == "spin" else 0.58), 36.0)
            glow = QRadialGradient(QPointF(gx, rect.center().y()), g_rad)
            glow.setColorAt(0.0, QColor(accent.red(), accent.green(), accent.blue(), int(118 * glow_a)))
            glow.setColorAt(0.55, QColor(accent2.red(), accent2.green(), accent2.blue(), int(38 * glow_a)))
            glow.setColorAt(1.0, QColor(0, 0, 0, 0))
            painter.fillRect(rect, glow)

        if mode == "full" and stage in ("expand", "hold"):
            sweep = max(0.0, min(1.0, float(frame.get("sweep_phase", 0.0))))
            bar_w = max(24.0, (rect.width() - 32.0) * 0.30)
            bar_x = rect.left() + 16.0 + sweep * max(0.0, rect.width() - 32.0 - bar_w)
            bar_grad = QLinearGradient(QPointF(bar_x, rect.bottom()), QPointF(bar_x + bar_w, rect.bottom()))
            bar_grad.setColorAt(0.0, QColor(accent.red(), accent.green(), accent.blue(), 0))
            bar_grad.setColorAt(0.5, QColor(accent2.red(), accent2.green(), accent2.blue(), 205))
            bar_grad.setColorAt(1.0, QColor(accent.red(), accent.green(), accent.blue(), 0))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(bar_grad)
            painter.drawRoundedRect(QRectF(bar_x, rect.bottom() - 2.6, bar_w, 2.0), 1.0, 1.0)

        logo_alpha = max(0.0, min(1.0, float(frame.get("logo_alpha", 1.0))))
        if logo_alpha > 0.01:
            is_centered = stage == "spin" or rect.width() <= 68.0
            ico_cx = rect.center().x() if is_centered else (rect.left() + (24.0 if mode == "full" else 20.0))
            ico_cy = rect.center().y()

            orbit_a = max(0.0, min(1.0, float(frame.get("orbit_alpha", 0.0))))
            if orbit_a > 0.01:
                arc_r = min(rect.width(), rect.height()) * 0.5 - 3.5
                arc_rect = QRectF(ico_cx - arc_r, ico_cy - arc_r, arc_r * 2.0, arc_r * 2.0)
                arc_pen = QPen(
                    QColor(accent2.red(), accent2.green(), accent2.blue(), int(220 * orbit_a)),
                    2.0,
                    Qt.PenStyle.SolidLine,
                    Qt.PenCapStyle.RoundCap,
                )
                painter.setPen(arc_pen)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                start_deg = int(-float(frame.get("orbit_deg", 0.0)) * 16)
                painter.drawArc(arc_rect, start_deg, -110 * 16)

            if not is_centered:
                badge_r = 14.0 if mode == "full" else 11.5
                painter.setPen(QPen(QColor(accent.red(), accent.green(), accent.blue(), 125), 1.0))
                painter.setBrush(QColor(accent.red(), accent.green(), accent.blue(), 46))
                painter.drawEllipse(QPointF(ico_cx, ico_cy), badge_r, badge_r)

            ico_size = 24 if is_centered else (18 if mode == "full" else 16)
            if icon_pixmap is not None and not icon_pixmap.isNull():
                px = icon_pixmap
            else:
                draw_name = str(getattr(event, "icon_name", "") or "") or "monitor"
                ico_col = "#FFFFFF" if is_centered else accent.lighter(135).name()
                px = draw_icon_pixmap(draw_name, size=ico_size, color=ico_col)

            painter.save()
            painter.setOpacity(launch_op * logo_alpha)
            painter.translate(ico_cx, ico_cy)
            l_scale = max(0.1, float(frame.get("logo_scale", 1.0)))
            l_angle = float(frame.get("logo_angle", 0.0))
            if abs(l_angle) > 0.05:
                painter.rotate(l_angle)
            if abs(l_scale - 1.0) > 0.005:
                painter.scale(l_scale, l_scale)
            painter.drawPixmap(
                QRectF(-ico_size * 0.5, -ico_size * 0.5, float(ico_size), float(ico_size)),
                px,
                QRectF(0.0, 0.0, float(px.width()), float(px.height())),
            )
            painter.restore()

        text_alpha = max(0.0, min(1.0, float(frame.get("text_alpha", 0.0))))
        disp_name = str(getattr(event, "display_name", "") or "")
        if text_alpha > 0.02 and rect.width() > 96.0 and disp_name:
            slide_x = float(frame.get("text_slide_x", 0.0))
            txt_left = rect.left() + (46.0 if mode == "full" else 38.0) + slide_x
            txt_w = max(24.0, rect.right() - txt_left - 14.0)
            sub_txt = str(getattr(event, "subtitle", "") or "")

            painter.save()
            painter.setOpacity(launch_op * text_alpha)
            if mode == "full":
                f_t = QFont("Segoe UI", 12)
                f_t.setPixelSize(_fs(12, font_scale))
                f_t.setBold(True)
                painter.setFont(f_t)
                painter.setPen(QColor("#FFFFFF"))
                t_rect = QRectF(txt_left, rect.top() + 5.0, txt_w, 18.0)
                elided_t = painter.fontMetrics().elidedText(
                    disp_name, Qt.TextElideMode.ElideRight, int(t_rect.width())
                )
                painter.drawText(t_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided_t)

                if sub_txt:
                    f_s = QFont("Segoe UI", 10)
                    f_s.setPixelSize(_fs(10, font_scale))
                    painter.setFont(f_s)
                    painter.setPen(
                        QColor(
                            accent2.lighter(130).red(),
                            accent2.lighter(130).green(),
                            accent2.lighter(130).blue(),
                            220,
                        )
                    )
                    s_rect = QRectF(txt_left, rect.top() + 22.0, txt_w, 15.0)
                    elided_s = painter.fontMetrics().elidedText(
                        sub_txt, Qt.TextElideMode.ElideRight, int(s_rect.width())
                    )
                    painter.drawText(s_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided_s)
            else:
                f_p = QFont("Segoe UI", 12)
                f_p.setPixelSize(_fs(12, font_scale))
                f_p.setWeight(QFont.Weight.DemiBold)
                painter.setFont(f_p)
                painter.setPen(QColor("#FFFFFF"))
                p_rect = QRectF(txt_left, rect.top() + 2.0, txt_w, rect.height() - 4.0)
                elided_p = painter.fontMetrics().elidedText(
                    disp_name, Qt.TextElideMode.ElideRight, int(p_rect.width())
                )
                painter.drawText(p_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided_p)
            painter.restore()

        painter.restore()

        rim = QLinearGradient(rect.topLeft(), rect.bottomRight())
        rim.setColorAt(0.0, QColor(accent.lighter(135).red(), accent.lighter(135).green(), accent.lighter(135).blue(), 195))
        rim.setColorAt(0.5, QColor(255, 255, 255, 48))
        rim.setColorAt(1.0, QColor(accent2.red(), accent2.green(), accent2.blue(), 160))
        painter.setPen(QPen(rim, 1.25))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(rect.adjusted(0.6, 0.6, -0.6, -0.6), radius, radius)

        painter.restore()

    flash_a = float(frame.get("flash_alpha", 0.0))
    if flash_a > 0.01:
        paint_crt_phosphor_line(
            painter,
            rect,
            accent,
            flash_a,
            width_ratio=float(frame.get("flash_width_ratio", 1.0)),
        )
