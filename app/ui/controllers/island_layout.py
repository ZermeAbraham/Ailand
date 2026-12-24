"""Cálculos puros de geometría del escenario y caché acotada de QFontMetricsF."""

from __future__ import annotations

from PySide6.QtCore import QRect, QRectF
from PySide6.QtGui import QFont, QFontMetricsF

from app.config import (
    COMPACT_IDLE_H,
    COMPACT_PILL_H,
    COMPACT_PILL_LYRIC_H,
    COMPACT_PILL_MAX_W,
    EXPANDED_HUB_H,
    EXPANDED_HUB_W,
    EXPANDED_HWND_H,
    EXPANDED_HWND_W,
    FLOAT_TOP_MARGIN,
    FULLSCREEN_MICRO_H,
    FULLSCREEN_MICRO_W,
    GAME_BAR_H,
    GAME_BAR_W,
    MINIMAL_HUB_H,
    MINIMAL_HUB_W,
    MINIMAL_HWND_H,
    MINIMAL_HWND_W,
    NOTCH_TOP_MARGIN,
    ORB_DIAMETER,
    QUICK_ASK_W,
    TOAST_PILL_H,
    TOAST_PILL_W,
    VRAM_ALERT_H,
    VRAM_ALERT_W,
    WINDOW_SHADOW_MARGIN,
)

_FONT_METRICS_CACHE_MAX = 64
_FONT_METRICS_CACHE: dict[tuple[str, int, int, bool], tuple[QFont, QFontMetricsF]] = {}


def get_cached_font_metrics(
    family: str,
    pixel_size: int,
    weight: QFont.Weight = QFont.Weight.Normal,
    bold: bool = False,
) -> tuple[QFont, QFontMetricsF]:
    """Devuelve (QFont, QFontMetricsF) reutilizables con caché acotada."""
    px = max(1, int(pixel_size))
    key = (str(family), px, int(weight), bool(bold))
    cached = _FONT_METRICS_CACHE.get(key)
    if cached is not None:
        return cached
    f = QFont(family, px)
    f.setPixelSize(px)
    if bold:
        f.setBold(True)
    elif weight != QFont.Weight.Normal:
        f.setWeight(weight)
    entry = (f, QFontMetricsF(f))
    if len(_FONT_METRICS_CACHE) >= _FONT_METRICS_CACHE_MAX:
        _FONT_METRICS_CACHE.pop(next(iter(_FONT_METRICS_CACHE)), None)
    _FONT_METRICS_CACHE[key] = entry
    return entry


def clear_font_metrics_cache() -> None:
    """Limpia la caché global de QFontMetricsF."""
    _FONT_METRICS_CACHE.clear()


def font_metrics_cache_size() -> int:
    """Cantidad de entradas activas en la caché global de QFontMetricsF."""
    return len(_FONT_METRICS_CACHE)


def compute_stage_size(ui_mode: str, font_scale: float) -> tuple[int, int]:
    """Tamaño fijo del HWND escenario por modo UI; evita resize DWM al expandir/contraer."""
    qa_stage_h = int(round(308 * max(1.0, float(font_scale)))) + WINDOW_SHADOW_MARGIN * 2
    gb_stage_h = GAME_BAR_H + WINDOW_SHADOW_MARGIN * 2
    if ui_mode == "minimal":
        sw = max(
            COMPACT_PILL_MAX_W + WINDOW_SHADOW_MARGIN * 2,
            MINIMAL_HWND_W,
            QUICK_ASK_W + WINDOW_SHADOW_MARGIN * 2,
            GAME_BAR_W + WINDOW_SHADOW_MARGIN * 2,
            VRAM_ALERT_W + WINDOW_SHADOW_MARGIN * 2,
        )
        sh = max(MINIMAL_HWND_H, qa_stage_h, gb_stage_h)
        return sw, sh
    sw = max(
        EXPANDED_HWND_W,
        COMPACT_PILL_MAX_W + WINDOW_SHADOW_MARGIN * 2,
        GAME_BAR_W + WINDOW_SHADOW_MARGIN * 2,
        VRAM_ALERT_W + WINDOW_SHADOW_MARGIN * 2,
    )
    sh = max(EXPANDED_HWND_H, qa_stage_h, gb_stage_h)
    return sw, sh


def compute_window_geometry_for_state(
    *,
    state: str,
    ui_mode: str,
    screen_geom: QRect,
    x_offset: int,
    is_notch_mode: bool,
    font_scale: float,
    compact_width: int,
    is_lyric_compact: bool,
    has_active_download: bool,
    media_source: str,
    pomodoro_running: bool,
    quick_ask_height: int,
    toast_actions_count: int,
    gaming_mode_active: bool,
    oled_pixel_shift: tuple[int, int],
) -> tuple[QRect, QRectF]:
    """Calcula `(hwnd_rect, pill_rect)` puro para cualquier estado de la isla."""
    top_y = screen_geom.top() + (NOTCH_TOP_MARGIN if is_notch_mode else FLOAT_TOP_MARGIN)
    hw, hh = compute_stage_size(ui_mode, font_scale)
    top_pad = 0 if is_notch_mode else 6

    if state == "expanded":
        if ui_mode == "minimal":
            pw, ph = MINIMAL_HUB_W, MINIMAL_HUB_H + top_pad
        else:
            pw, ph = EXPANDED_HUB_W, EXPANDED_HUB_H + top_pad
    elif state == "quick_ask":
        pw, ph = QUICK_ASK_W, int(quick_ask_height) + top_pad
    elif state == "game_bar":
        pw, ph = GAME_BAR_W, GAME_BAR_H + top_pad
    elif state == "vram_alert":
        pw, ph = VRAM_ALERT_W, VRAM_ALERT_H + top_pad
    elif state == "toast":
        if toast_actions_count >= 3:
            pw, ph = 524, TOAST_PILL_H
        elif toast_actions_count >= 2:
            pw, ph = 484, TOAST_PILL_H
        elif toast_actions_count == 1:
            pw, ph = 464, TOAST_PILL_H
        else:
            pw, ph = TOAST_PILL_W, TOAST_PILL_H
    elif state == "orb":
        pw, ph = ORB_DIAMETER, ORB_DIAMETER
    elif state == "fullscreen_micro":
        pw, ph = FULLSCREEN_MICRO_W, FULLSCREEN_MICRO_H
    else:
        pw = int(compact_width)
        if is_lyric_compact:
            ph = COMPACT_PILL_LYRIC_H
        elif has_active_download:
            ph = COMPACT_PILL_H
        elif media_source == "none" and not pomodoro_running:
            ph = COMPACT_IDLE_H
        else:
            ph = COMPACT_PILL_H

    cx = screen_geom.center().x() + int(x_offset)
    wx = max(screen_geom.left() + 4, min(screen_geom.right() - hw - 4, cx - hw // 2))
    wy = top_y
    hwnd_rect = QRect(wx, wy, hw, hh)
    shift_x, shift_y = oled_pixel_shift if gaming_mode_active else (0, 0)
    pill_x = max(2.0, min(float(hw - pw - 2), (hw - pw) / 2.0 + float(shift_x)))
    base_y = 2.0 if state == "fullscreen_micro" else float(top_pad)
    pill_y = max(0.0, min(float(hh - ph - 2), base_y + float(shift_y)))
    pill_rect = QRectF(pill_x, pill_y, pw, ph)
    return hwnd_rect, pill_rect
