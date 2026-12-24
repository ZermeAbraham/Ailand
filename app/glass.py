"""Renderizado de Cristal Translúcido en tiempo real y Aura dinámica del álbum."""

from __future__ import annotations

import colorsys
import math
from dataclasses import dataclass
from typing import Callable, Optional

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)

from app.themes import ThemeSpec, parse_css_color

# ── Parámetros afinables del fondo difuminado reactivo a la música ──────────
AURA_BASS_WEIGHT = 1.00          # Peso de graves (~20–200 Hz) en latido y expansión
AURA_MID_WEIGHT = 0.92           # Peso de medios (~200–2000 Hz) en presencia y deriva
AURA_HIGH_WEIGHT = 0.72          # Peso de agudos (~2000–8000 Hz) en matiz sutil
AURA_ATTACK_BASS = 0.56          # Ataque ágil para captar pulso de bombo/bajo
AURA_DECAY_BASS = 0.14           # Decaimiento exponencial suave de graves
AURA_ATTACK_MID = 0.40           # Ataque orgánico para voces/guitarras/sintetizadores
AURA_DECAY_MID = 0.11            # Decaimiento lento de medios
AURA_ATTACK_HIGH = 0.34          # Ataque delicado de agudos (evita efecto estrobo)
AURA_DECAY_HIGH = 0.13           # Decaimiento suave de agudos
AURA_MIN_OPACITY = 0.22          # Presencia ambiental serena en pausa/silencio
AURA_MAX_OPACITY = 0.82          # Tope de opacidad para proteger contraste del texto blanco
AURA_RADIUS_BASE = 0.38          # Radio base del foco principal (fracción del ancho)
AURA_RADIUS_EXPANSION = 0.24     # Expansión máxima del radio al pulso de graves
AURA_DRIFT_SPEED = 0.42          # Velocidad base de deriva horizontal orgánica
AURA_DRIFT_SPAN = 0.16           # Desplazamiento horizontal máximo de focos secundarios
AURA_BORDER_BASS_BOOST = 0.38    # Modulación sutil del brillo del borde fino con graves/agudos
DEFAULT_MUSIC_AURA_INTENSITY = 0.35

# Paleta base inspirada en Nectar (Joji): obsidian oscuro con tonos vino/carmesí
DEFAULT_NECTAR_PRIMARY = QColor(168, 28, 52)      # #A81C34
DEFAULT_NECTAR_SECONDARY = QColor(102, 16, 38)    # #661026
DEFAULT_NECTAR_TERTIARY = QColor(204, 48, 78)     # #CC304E
DEFAULT_NECTAR_ACCENT = "#E0526D"
DEFAULT_NECTAR_ACCENT_HOVER = "#F0758C"


@dataclass
class AlbumAuraState:
    primary: QColor
    secondary: QColor
    accent_hex: str
    wash_pixmap: Optional[QPixmap] = None
    tertiary: Optional[QColor] = None


def _derive_harmonic_tone(base: QColor, hue_shift: float, sat_scale: float, val_scale: float) -> QColor:
    h, s, v = colorsys.rgb_to_hsv(base.red() / 255.0, base.green() / 255.0, base.blue() / 255.0)
    nh = (h + hue_shift) % 1.0
    ns = max(0.38, min(0.92, s * sat_scale))
    nv = max(0.45, min(0.94, v * val_scale))
    nr, ng, nb = colorsys.hsv_to_rgb(nh, ns, nv)
    return QColor(int(nr * 255), int(ng * 255), int(nb * 255))


def _extract_dominant_rgb(image: QImage) -> list[tuple[int, int, int]]:
    """Extrae hasta 3 colores armónicos evitando tonos grisáceos mediante cuantización rápida en QImage."""
    if image.isNull():
        return []
    small = image.scaled(
        32,
        32,
        Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.FastTransformation,
    ).convertToFormat(QImage.Format.Format_RGB888)
    if small.isNull():
        return []

    w, h = small.width(), small.height()
    bpl = small.bytesPerLine()
    buf = bytes(small.constBits())

    buckets: dict[tuple[int, int, int], list[int]] = {}
    for y in range(h):
        row_off = y * bpl
        for x in range(w):
            off = row_off + x * 3
            r = buf[off]
            g = buf[off + 1]
            b = buf[off + 2]
            s = r + g + b
            if 55 < s < 710:
                key = (r >> 4, g >> 4, b >> 4)
                acc = buckets.get(key)
                if acc is None:
                    buckets[key] = [1, r, g, b]
                else:
                    acc[0] += 1
                    acc[1] += r
                    acc[2] += g
                    acc[3] += b

    if not buckets:
        return []

    def _bucket_score(acc: list[int]) -> float:
        cnt = max(1, acc[0])
        ar = acc[1] / cnt
        ag = acc[2] / cnt
        ab = acc[3] / cnt
        mx = max(ar, ag, ab)
        mn = min(ar, ag, ab)
        sat = ((mx - mn) / mx) if mx > 1.0 else 0.0
        return cnt * (0.45 + 1.35 * sat)

    ordered = sorted(buckets.values(), key=_bucket_score, reverse=True)
    c1 = (ordered[0][1] // ordered[0][0], ordered[0][2] // ordered[0][0], ordered[0][3] // ordered[0][0])
    result = [c1]

    for thresh in (2400, 1200):
        for acc in ordered[1:]:
            if len(result) >= 3:
                break
            cand = (acc[1] // acc[0], acc[2] // acc[0], acc[3] // acc[0])
            if all(
                (cand[0] - prev[0]) ** 2 + (cand[1] - prev[1]) ** 2 + (cand[2] - prev[2]) ** 2 > thresh
                for prev in result
            ):
                result.append(cand)
        if len(result) >= 3:
            break

    if len(result) < 2 and len(ordered) > 1:
        acc = ordered[1]
        result.append((acc[1] // acc[0], acc[2] // acc[0], acc[3] // acc[0]))

    return result


def _make_vivid_blur_pixmap(
    image: QImage,
    tiny_w: int,
    tiny_h: int,
    out_w: int,
    out_h: int,
    sat: float,
    bright: float,
) -> Optional[QPixmap]:
    """Genera textura difuminada suave y vívida usando escalado piramidal nativo de Qt."""
    if image.isNull():
        return None
    tiny = image.scaled(
        tiny_w,
        tiny_h,
        Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    ).convertToFormat(QImage.Format.Format_RGBA8888)
    if tiny.isNull():
        return None

    w, h = tiny.width(), tiny.height()
    bpl = tiny.bytesPerLine()
    raw = bytearray(bytes(tiny.constBits()))

    for y in range(h):
        row_off = y * bpl
        for x in range(w):
            off = row_off + x * 4
            r = raw[off]
            g = raw[off + 1]
            b = raw[off + 2]
            gray = 0.299 * r + 0.587 * g + 0.114 * b
            nr = int((gray + (r - gray) * sat) * bright)
            ng = int((gray + (g - gray) * sat) * bright)
            nb = int((gray + (b - gray) * sat) * bright)
            raw[off] = 0 if nr < 0 else (255 if nr > 255 else nr)
            raw[off + 1] = 0 if ng < 0 else (255 if ng > 255 else ng)
            raw[off + 2] = 0 if nb < 0 else (255 if nb > 255 else nb)

    enhanced = QImage(bytes(raw), w, h, bpl, QImage.Format.Format_RGBA8888).copy()
    smooth = enhanced.scaled(
        out_w,
        out_h,
        Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    return QPixmap.fromImage(smooth)


def _boost_color(r: int, g: int, b: int, min_sat: float = 0.45, min_val: float = 0.58) -> QColor:
    h, s, v = colorsys.rgb_to_hsv(r / 255.0, g / 255.0, b / 255.0)
    s = max(min_sat, min(0.95, s * 1.25))
    v = max(min_val, min(0.96, v * 1.15))
    nr, ng, nb = colorsys.hsv_to_rgb(h, s, v)
    return QColor(int(nr * 255), int(ng * 255), int(nb * 255))


def default_nectar_aura_state() -> AlbumAuraState:
    """Devuelve el estado de aura base oscuro con tonos vino (Nectar) cuando no hay música."""
    return AlbumAuraState(
        primary=QColor(DEFAULT_NECTAR_PRIMARY),
        secondary=QColor(DEFAULT_NECTAR_SECONDARY),
        accent_hex=DEFAULT_NECTAR_ACCENT,
        wash_pixmap=None,
        tertiary=QColor(DEFAULT_NECTAR_TERTIARY),
    )


def extract_album_palette_and_wash(image: Optional[QImage]) -> AlbumAuraState:
    """Extrae 3 tonos armónicos, acento legible y textura difuminada de la carátula del álbum."""
    if image is None or image.isNull():
        return default_nectar_aura_state()

    extracted = _extract_dominant_rgb(image)
    if not extracted:
        extracted = [(124, 92, 255), (56, 189, 248)]

    c1 = _boost_color(*extracted[0], min_sat=0.45, min_val=0.58)
    if len(extracted) > 1:
        c2 = _boost_color(*extracted[1], min_sat=0.40, min_val=0.52)
    else:
        c2 = _derive_harmonic_tone(c1, +0.11, 0.92, 0.88)

    if len(extracted) > 2:
        c3 = _boost_color(*extracted[2], min_sat=0.42, min_val=0.50)
    else:
        c3 = _derive_harmonic_tone(c1, -0.10, 0.88, 0.82)

    # Acento legible sobre fondo oscuro
    ah, asat, aval = colorsys.rgb_to_hsv(c1.red() / 255.0, c1.green() / 255.0, c1.blue() / 255.0)
    ar, ag, ab = colorsys.hsv_to_rgb(ah, max(0.45, min(0.85, asat)), max(0.82, min(0.98, aval + 0.16)))
    accent_col = QColor(int(ar * 255), int(ag * 255), int(ab * 255))

    # Textura difuminada artística del álbum (wash)
    wash_px = _make_vivid_blur_pixmap(image, 18, 12, 120, 72, sat=1.38, bright=0.68)

    return AlbumAuraState(
        primary=c1,
        secondary=c2,
        accent_hex=accent_col.name(),
        wash_pixmap=wash_px,
        tertiary=c3,
    )


def make_blurred_backdrop(image: Optional[QImage]) -> Optional[QPixmap]:
    """Genera un fondo pequeño difuminado (72x72) de la carátula para el reproductor estilo Big Picture."""
    if image is None or image.isNull():
        return None
    return _make_vivid_blur_pixmap(image, 16, 16, 72, 72, sat=1.25, bright=0.62)


def lerp_color(a: QColor, b: QColor, t: float) -> QColor:
    t = max(0.0, min(1.0, float(t)))
    return QColor(
        int(a.red() + (b.red() - a.red()) * t),
        int(a.green() + (b.green() - a.green()) * t),
        int(a.blue() + (b.blue() - a.blue()) * t),
        int(a.alpha() + (b.alpha() - a.alpha()) * t),
    )


class LiquidGlassRenderer:
    """Pinta el shell de la Dynamic Island con transparencia real en vivo o acabado sólido."""

    def __init__(self) -> None:
        self._aura_primary = QColor(DEFAULT_NECTAR_PRIMARY)
        self._aura_secondary = QColor(DEFAULT_NECTAR_SECONDARY)
        self._aura_tertiary = QColor(DEFAULT_NECTAR_TERTIARY)
        self._aura_wash: Optional[QPixmap] = None
        self._hover_glow: float = 0.0
        self._shell_cache: dict[tuple, QPixmap] = {}
        self._shell_last_key: Optional[tuple] = None
        self._shell_cache_pad: float = 12.0
        self._path_cache: dict[tuple[float, float, float, float, float], QPainterPath] = {}
        self._shadow_cache: dict[tuple[float, float, float, float, float], tuple[QPainterPath, ...]] = {}
        self._gradient_cache: dict[tuple, object] = {}

    def _palette_hash(self) -> tuple[int, int, int]:
        return (self._aura_primary.rgba(), self._aura_secondary.rgba(), self._aura_tertiary.rgba())

    @staticmethod
    def _rect_key(rect: QRectF) -> tuple[float, float, float, float]:
        return (round(rect.x(), 1), round(rect.y(), 1), round(rect.width(), 1), round(rect.height(), 1))

    def _rounded_path(self, rect: QRectF, radius: float) -> QPainterPath:
        rx, ry, rw, rh = self._rect_key(rect)
        key = (rx, ry, rw, rh, round(float(radius), 1))
        cached = self._path_cache.get(key)
        if cached is not None:
            return cached
        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)
        if len(self._path_cache) >= 32:
            self._path_cache.pop(next(iter(self._path_cache)), None)
        self._path_cache[key] = path
        return path

    def _shadow_paths(self, rect: QRectF, radius: float) -> tuple[QPainterPath, ...]:
        rx, ry, rw, rh = self._rect_key(rect)
        key = (rx, ry, rw, rh, round(float(radius), 1))
        cached = self._shadow_cache.get(key)
        if cached is not None:
            return cached
        paths = []
        for i in range(1, 5):
            grow = i * 1.9
            s_rect = rect.adjusted(-grow, -grow * 0.35 + 2.0, grow, grow + 2.0)
            s_path = QPainterPath()
            s_path.addRoundedRect(s_rect, radius + grow * 0.5, radius + grow * 0.5)
            paths.append(s_path)
        result = tuple(paths)
        if len(self._shadow_cache) >= 16:
            self._shadow_cache.pop(next(iter(self._shadow_cache)), None)
        self._shadow_cache[key] = result
        return result

    def _cached_gradient(self, key: tuple, factory: Callable[[], object]) -> object:
        cached = self._gradient_cache.get(key)
        if cached is not None:
            return cached
        grad = factory()
        if len(self._gradient_cache) >= 32:
            self._gradient_cache.pop(next(iter(self._gradient_cache)), None)
        self._gradient_cache[key] = grad
        return grad

    def set_album_aura(
        self,
        primary: QColor,
        secondary: QColor,
        wash_pixmap: Optional[QPixmap],
        tertiary: Optional[QColor] = None,
    ) -> None:
        new_p = QColor(primary)
        new_s = QColor(secondary)
        new_t = QColor(tertiary) if tertiary is not None else _derive_harmonic_tone(new_p, -0.10, 0.88, 0.82)
        same_wash = (
            (self._aura_wash is None and wash_pixmap is None)
            or (
                self._aura_wash is not None
                and wash_pixmap is not None
                and self._aura_wash.cacheKey() == wash_pixmap.cacheKey()
            )
        )
        if (
            new_p == self._aura_primary
            and new_s == self._aura_secondary
            and new_t == self._aura_tertiary
            and same_wash
        ):
            return
        self._aura_primary = new_p
        self._aura_secondary = new_s
        self._aura_tertiary = new_t
        self._aura_wash = wash_pixmap
        self._shell_cache.clear()
        self._gradient_cache.clear()
        self._shell_last_key = None

    def set_hover_glow(self, strength: float) -> None:
        self._hover_glow = max(0.0, min(1.0, float(strength)))

    def aura_colors(self) -> tuple[QColor, QColor]:
        return QColor(self._aura_primary), QColor(self._aura_secondary)

    def aura_palette(self) -> tuple[QColor, QColor, QColor]:
        return QColor(self._aura_primary), QColor(self._aura_secondary), QColor(self._aura_tertiary)

    def clear(self) -> None:
        self._aura_wash = None
        self._shell_cache.clear()
        self._path_cache.clear()
        self._shadow_cache.clear()
        self._gradient_cache.clear()
        self._shell_last_key = None

    def _paint_glass_tint(self, painter: QPainter, rect: QRectF, base_alpha: int) -> None:
        rk = self._rect_key(rect)

        def _build_tint() -> tuple[QLinearGradient, QRadialGradient]:
            tint = QLinearGradient(rect.topLeft(), rect.bottomLeft())
            tint.setColorAt(0.0, QColor(14, 19, 31, base_alpha))
            tint.setColorAt(1.0, QColor(8, 12, 21, min(240, base_alpha + 16)))
            prism = QRadialGradient(
                QPointF(rect.right() - rect.width() * 0.15, rect.top() + rect.height() * 0.12),
                rect.width() * 0.55,
            )
            prism.setColorAt(0.0, QColor(90, 200, 250, 24))
            prism.setColorAt(1.0, QColor(0, 0, 0, 0))
            return tint, prism

        tint, prism = self._cached_gradient(("glass_tint", rk, base_alpha), _build_tint)  # type: ignore[misc]
        painter.fillRect(rect, tint)
        painter.fillRect(rect, prism)

    @staticmethod
    def _fill_soft_spot(
        painter: QPainter,
        rect: QRectF,
        center: QPointF,
        radius: float,
        color: QColor,
        peak_alpha: int,
    ) -> None:
        if peak_alpha <= 1 or radius <= 1.0:
            return
        grad = QRadialGradient(center, radius)
        r, g, b = color.red(), color.green(), color.blue()
        grad.setColorAt(0.0, QColor(r, g, b, peak_alpha))
        grad.setColorAt(0.36, QColor(r, g, b, int(peak_alpha * 0.62)))
        grad.setColorAt(0.70, QColor(r, g, b, int(peak_alpha * 0.20)))
        grad.setColorAt(1.0, QColor(r, g, b, 0))
        painter.fillRect(rect, grad)

    def _paint_reactive_aura_spots(
        self,
        painter: QPainter,
        rect: QRectF,
        bass: float,
        mid: float,
        high: float,
        phase: float,
        strength: float,
        is_oled_music: bool,
        intensity: float = DEFAULT_MUSIC_AURA_INTENSITY,
    ) -> None:
        """Pinta focos radiales discretos en la franja inferior manteniendo la mitad superior oscura."""
        eff_int = max(0.0, min(1.0, float(intensity)))
        if eff_int <= 0.005:
            return

        w = max(20.0, rect.width())
        h = max(12.0, rect.height())
        b = max(0.0, min(1.0, bass * AURA_BASS_WEIGHT))
        m = max(0.0, min(1.0, mid * AURA_MID_WEIGHT))
        hi = max(0.0, min(1.0, high * AURA_HIGH_WEIGHT))

        # Curva suave: 0.35 (por defecto) resulta discreto y legible; 1.0 amplifica sin saturar
        int_gain = 0.18 + 1.05 * (eff_int ** 0.85)
        drive = min(1.0, b * 0.62 + m * 0.30 + hi * 0.14)
        glow_scale = (
            (AURA_MIN_OPACITY + (AURA_MAX_OPACITY - AURA_MIN_OPACITY) * drive)
            * max(0.0, min(1.0, strength))
            * int_gain
        )
        tone_gain = 1.0 if is_oled_music else 0.88

        c_main = self._aura_primary
        c_left = self._aura_secondary
        c_mid = self._aura_tertiary

        # 1) Foco derecho cálido/primario concentrado en la parte inferior derecha
        main_cx = rect.left() + w * (0.82 - 0.04 * math.sin(phase * 0.65) - m * 0.03)
        main_cy = rect.top() + h * (0.88 + 0.05 * math.cos(phase * 0.45))
        main_r = w * (AURA_RADIUS_BASE + b * AURA_RADIUS_EXPANSION * (0.5 + 0.5 * eff_int))
        main_alpha = min(132, int((46 + 74 * b) * glow_scale * tone_gain))
        self._fill_soft_spot(painter, rect, QPointF(main_cx, main_cy), main_r, c_main, main_alpha)

        # 2) Foco izquierdo frío/ambiente bajo la carátula y borde inferior izquierdo
        left_drift = math.sin(phase * 0.55) * (AURA_DRIFT_SPAN * 0.30 * (0.30 + m))
        left_cx = rect.left() + w * (0.16 + left_drift)
        left_cy = rect.top() + h * 0.90
        left_r = w * (0.36 + m * 0.10 + hi * 0.05)
        left_alpha = min(118, int((44 + 54 * m + 28 * hi) * glow_scale * tone_gain))
        self._fill_soft_spot(painter, rect, QPointF(left_cx, left_cy), left_r, c_left, left_alpha)

        # 3) Foco secundario central muy bajo con deriva lenta ligada a medios
        drift_x = 0.50 + math.sin(phase * 0.85) * (AURA_DRIFT_SPAN * (0.30 + 0.60 * m))
        mid_cx = rect.left() + w * drift_x
        mid_cy = rect.top() + h * (0.96 - 0.06 * math.cos(phase * 0.70))
        mid_r = w * (0.32 + m * 0.12)
        mid_alpha = min(76, int((16 + 56 * m) * glow_scale * tone_gain))
        self._fill_soft_spot(painter, rect, QPointF(mid_cx, mid_cy), mid_r, c_mid, mid_alpha)

        # 4) Matiz sutil de agudos en la franja baja cerca de la carátula (sin iluminar arriba)
        if hi > 0.04:
            hi_col = lerp_color(c_left.lighter(128), c_main.lighter(132), 0.35)
            hi_cx = rect.left() + w * (0.14 + 0.05 * math.sin(phase * 1.05))
            hi_cy = rect.top() + h * 0.72
            hi_r = w * 0.24
            hi_alpha = min(56, int(54 * hi * glow_scale * tone_gain))
            self._fill_soft_spot(painter, rect, QPointF(hi_cx, hi_cy), hi_r, hi_col, hi_alpha)

        # Velo superior oscuro para preservar el contraste limpio estilo Dynamic Island
        def _build_reactive_veil() -> QLinearGradient:
            g = QLinearGradient(rect.topLeft(), QPointF(rect.left(), rect.top() + h * 0.58))
            g.setColorAt(0.0, QColor(7, 9, 14, 155))
            g.setColorAt(0.65, QColor(8, 10, 16, 68))
            g.setColorAt(1.0, QColor(0, 0, 0, 0))
            return g

        top_veil = self._cached_gradient(("reactive_veil", self._rect_key(rect)), _build_reactive_veil)
        painter.fillRect(rect, top_veil)  # type: ignore[arg-type]

    def paint_island_shell(
        self,
        painter: QPainter,
        rect: QRectF,
        radius: float,
        theme: ThemeSpec,
        is_compact: bool = False,
        glass_opacity: float = 0.62,
        aura_strength: float = 1.0,
        oled_mix: float = 0.0,
        drop_burst: float = 0.0,
        clip_pulse: float = 0.0,
        gaming_oled: bool = False,
        click_pulse: float = 0.0,
        audio_bass: float = 0.0,
        audio_mid: float = 0.0,
        audio_high: float = 0.0,
        audio_phase: float = 0.0,
        audio_reactive: bool = False,
        audio_intensity: float = DEFAULT_MUSIC_AURA_INTENSITY,
    ) -> None:
        """Dibuja el cuerpo redondeado de la isla con caché en estado estable y efectos activos."""
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        oled_mix = max(0.0, min(1.0, float(oled_mix)))
        aura_strength = max(0.0, min(1.0, float(aura_strength)))
        audio_intensity = max(0.0, min(1.0, float(audio_intensity)))
        can_cache = (
            self._hover_glow <= 0.01
            and drop_burst <= 0.005
            and clip_pulse <= 0.005
            and click_pulse <= 0.005
            and not audio_reactive
            and rect.width() >= 20
            and rect.height() >= 10
            and rect.width() <= 960
            and rect.height() <= 560
        )

        if can_cache:
            dev = painter.device()
            dpr = max(1.0, float(dev.devicePixelRatioF()) if dev is not None else 1.0)
            pad = self._shell_cache_pad
            key = (
                round(rect.width(), 1),
                round(rect.height(), 1),
                round(radius, 1),
                theme.id,
                theme.accent,
                bool(is_compact),
                round(glass_opacity, 2),
                round(aura_strength, 2),
                round(oled_mix, 2),
                round(audio_intensity, 2),
                bool(gaming_oled),
                round(dpr, 2),
            )
            cached = self._shell_cache.get(key)
            if cached is not None:
                painter.drawPixmap(QPointF(rect.left() - pad, rect.top() - pad), cached)
            elif key == self._shell_last_key:
                pw = max(1, int(math.ceil((rect.width() + 2.0 * pad) * dpr)))
                ph = max(1, int(math.ceil((rect.height() + 2.0 * pad) * dpr)))
                px = QPixmap(pw, ph)
                px.setDevicePixelRatio(dpr)
                px.fill(Qt.GlobalColor.transparent)
                cp = QPainter(px)
                cp.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                cp.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
                local_rect = QRectF(pad, pad, rect.width(), rect.height())
                self._paint_base_shell(
                    cp,
                    local_rect,
                    radius,
                    theme,
                    is_compact=is_compact,
                    glass_opacity=glass_opacity,
                    aura_strength=aura_strength,
                    oled_mix=oled_mix,
                    gaming_oled=gaming_oled,
                    audio_intensity=audio_intensity,
                )
                cp.end()
                if len(self._shell_cache) >= 3:
                    oldest_key = next(iter(self._shell_cache))
                    self._shell_cache.pop(oldest_key, None)
                self._shell_cache[key] = px
                painter.drawPixmap(QPointF(rect.left() - pad, rect.top() - pad), px)
            else:
                self._shell_last_key = key
                self._paint_base_shell(
                    painter,
                    rect,
                    radius,
                    theme,
                    is_compact=is_compact,
                    glass_opacity=glass_opacity,
                    aura_strength=aura_strength,
                    oled_mix=oled_mix,
                    gaming_oled=gaming_oled,
                    audio_intensity=audio_intensity,
                )
            painter.restore()
            return

        self._paint_base_shell(
            painter,
            rect,
            radius,
            theme,
            is_compact=is_compact,
            glass_opacity=glass_opacity,
            aura_strength=aura_strength,
            oled_mix=oled_mix,
            gaming_oled=gaming_oled,
            audio_bass=audio_bass,
            audio_mid=audio_mid,
            audio_high=audio_high,
            audio_phase=audio_phase,
            audio_reactive=audio_reactive,
            audio_intensity=audio_intensity,
        )

        # Overlay dinámico de hover sobre cuerpo completo (brillo neutro suave en modo oscuro)
        if is_compact and self._hover_glow > 0.01:
            clip_path = self._rounded_path(rect, radius)
            painter.setClipPath(clip_path)
            if oled_mix > 0.5 or theme.is_dark:
                painter.fillRect(rect, QColor(255, 255, 255, int(18 * self._hover_glow)))
            else:
                acc = QColor(theme.accent)
                acc.setAlpha(int(24 * self._hover_glow))
                painter.fillRect(rect, acc)
            painter.setClipping(False)

        # Halo expansivo al soltar archivos en el Estante
        burst = max(0.0, min(1.0, float(drop_burst)))
        if burst > 0.005:
            acc = QColor(self._aura_primary if theme.is_album_aura else QColor(theme.accent))
            spread = (1.0 - burst) * 6.5
            alpha = int(175 * burst)
            b_rect = rect.adjusted(-spread, -spread * 0.55, spread, spread * 0.55)
            painter.setClipping(False)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(acc.red(), acc.green(), acc.blue(), alpha), 2.2 * burst + 0.8))
            painter.drawRoundedRect(b_rect, radius + spread * 0.5, radius + spread * 0.5)

        # Pulso luminoso sutil al capturar algo en el portapapeles
        cp_val = max(0.0, min(1.0, float(clip_pulse)))
        if cp_val > 0.005:
            acc = QColor(theme.accent)
            spread = (1.0 - cp_val) * 3.8
            alpha = int(135 * cp_val)
            c_rect = rect.adjusted(-spread, -spread * 0.45, spread, spread * 0.45)
            painter.setClipping(False)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(acc.red(), acc.green(), acc.blue(), alpha), 1.6))
            painter.drawRoundedRect(c_rect, radius + spread * 0.4, radius + spread * 0.4)

        # Micro-pulso táctil al hacer clic en carátula/reproductor
        clk_val = max(0.0, min(1.0, float(click_pulse)))
        if clk_val > 0.005:
            acc = QColor(theme.accent)
            spread = (1.0 - clk_val) * 3.0
            c_rect = rect.adjusted(-spread, -spread * 0.35, spread, spread * 0.35)
            painter.setClipping(False)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(acc.red(), acc.green(), acc.blue(), int(170 * clk_val)), 1.6))
            painter.drawRoundedRect(c_rect, radius + spread * 0.35, radius + spread * 0.35)

        painter.restore()

    def _paint_base_shell(
        self,
        painter: QPainter,
        rect: QRectF,
        radius: float,
        theme: ThemeSpec,
        is_compact: bool = False,
        glass_opacity: float = 0.62,
        aura_strength: float = 1.0,
        oled_mix: float = 0.0,
        gaming_oled: bool = False,
        audio_bass: float = 0.0,
        audio_mid: float = 0.0,
        audio_high: float = 0.0,
        audio_phase: float = 0.0,
        audio_reactive: bool = False,
        audio_intensity: float = DEFAULT_MUSIC_AURA_INTENSITY,
    ) -> None:
        """Dibuja la capa base del cuerpo de la isla (sombra, cristal/sólido, OLED y borde)."""
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        b_drv = max(0.0, min(1.0, float(audio_bass)))
        h_drv = max(0.0, min(1.0, float(audio_high)))
        audio_intensity = max(0.0, min(1.0, float(audio_intensity)))
        edge_boost = 1.0 + (
            AURA_BORDER_BASS_BOOST * (b_drv * 0.75 + h_drv * 0.25) * (0.25 + 0.75 * audio_intensity)
            if audio_reactive and audio_intensity > 0.005
            else 0.0
        )

        clip_path = self._rounded_path(rect, radius)

        if gaming_oled:
            painter.fillPath(clip_path, QColor(0, 0, 0, 255) if not is_compact else QColor(5, 4, 4, 244))
            if not is_compact:
                painter.setPen(QPen(QColor(255, 255, 255, 24), 1.0))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRoundedRect(rect.adjusted(0.6, 0.6, -0.6, -0.6), radius, radius)
            else:
                edge = QLinearGradient(rect.topLeft(), rect.bottomRight())
                edge.setColorAt(0.0, QColor(194, 89, 26, 95))
                edge.setColorAt(1.0, QColor(153, 27, 27, 75))
                painter.setPen(QPen(edge, 1.05))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRoundedRect(rect.adjusted(0.6, 0.6, -0.6, -0.6), radius, radius)
            painter.restore()
            return

        is_idle_wine = self._aura_wash is None and not audio_reactive

        # OLED Dinámico: píldora compacta en negro puro con sutil borde vino; expandido intacto
        if not theme.is_translucent and theme.is_album_aura:
            painter.fillPath(clip_path, QColor(0, 0, 0, 255))
            if not is_compact:
                if aura_strength > 0.01 and audio_intensity > 0.005:
                    painter.save()
                    painter.setClipPath(clip_path)
                    int_gain = 0.42 + 0.78 * (audio_intensity ** 0.85)
                    bass_boost = (1.0 + 0.45 * b_drv) if audio_reactive else 1.0
                    drift = math.sin(audio_phase * 0.55) * rect.width() * 0.03 if audio_reactive else 0.0
                    main_alpha = min(98, int(52 * aura_strength * int_gain * bass_boost))
                    sec_alpha = min(56, int(28 * aura_strength * int_gain))
                    self._fill_soft_spot(
                        painter,
                        rect,
                        QPointF(rect.left() + rect.width() * 0.16 + drift, rect.top() + rect.height() * 0.52),
                        rect.width() * (0.34 + (0.06 * b_drv if audio_reactive else 0.0)),
                        self._aura_primary,
                        main_alpha,
                    )
                    self._fill_soft_spot(
                        painter,
                        rect,
                        QPointF(rect.left() + rect.width() * 0.30 - drift * 0.6, rect.top() + rect.height() * 0.78),
                        rect.width() * 0.28,
                        self._aura_secondary,
                        sec_alpha,
                    )
                    painter.restore()
                painter.setPen(QPen(QColor(255, 255, 255, 22), 1.0))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRoundedRect(rect.adjusted(0.6, 0.6, -0.6, -0.6), radius, radius)
                painter.restore()
                return
            edge = QLinearGradient(rect.topLeft(), rect.bottomRight())
            if is_idle_wine:
                edge.setColorAt(0.0, QColor(168, 36, 62, 68))
                edge.setColorAt(1.0, QColor(96, 16, 36, 46))
                painter.setPen(QPen(edge, 1.05))
            else:
                c1 = QColor(self._aura_primary).lighter(138)
                c1.setAlpha(min(230, int((170 if aura_strength >= 0.4 else 88) * edge_boost)))
                c2 = QColor(self._aura_secondary).lighter(132)
                c2.setAlpha(min(210, int((135 if aura_strength >= 0.4 else 68) * edge_boost)))
                edge.setColorAt(0.0, c1)
                edge.setColorAt(1.0, c2)
                painter.setPen(QPen(edge, 1.3))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(rect.adjusted(0.6, 0.6, -0.6, -0.6), radius, radius)
            painter.restore()
            return

        # Sombra externa ligera
        shadow_alpha = 22 if (theme.is_dark or oled_mix > 0.25) else 14
        for i, s_path in enumerate(self._shadow_paths(rect, radius), start=1):
            painter.fillPath(s_path, QColor(0, 0, 0, max(3, shadow_alpha - i * 4)))

        if oled_mix < 0.999:
            if theme.is_translucent:
                painter.setClipPath(clip_path)

                if is_compact:
                    base_alpha = min(238, int(max(138, min(236, 120 + glass_opacity * 124))) + 22)
                else:
                    # Glass Adaptado expandido: alta opacidad ahumada (~0.82-0.91) para evitar texto legible detrás
                    base_alpha = int(max(210, min(238, 198 + glass_opacity * 38)))

                if theme.is_album_aura:
                    if aura_strength < 0.999:
                        self._paint_glass_tint(painter, rect, base_alpha)

                    if aura_strength > 0.001:
                        painter.setOpacity(aura_strength)
                        if is_compact and is_idle_wine:
                            # Píldora compacta en reposo: negro OLED dominante con dos sutiles destellos vino
                            base_grad = QLinearGradient(rect.topLeft(), rect.bottomLeft())
                            base_grad.setColorAt(0.0, QColor(0, 0, 0, 250))
                            base_grad.setColorAt(1.0, QColor(3, 1, 2, 252))
                            painter.fillRect(rect, base_grad)
                        else:
                            base_grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
                            p_col = QColor(
                                min(255, 12 + self._aura_primary.red() // 7),
                                min(255, 8 + self._aura_primary.green() // 9),
                                min(255, 11 + self._aura_primary.blue() // 8),
                                base_alpha,
                            )
                            s_col = QColor(
                                min(255, 8 + self._aura_secondary.red() // 8),
                                min(255, 6 + self._aura_secondary.green() // 10),
                                min(255, 9 + self._aura_secondary.blue() // 9),
                                min(244, base_alpha + 14),
                            )
                            base_grad.setColorAt(0.0, p_col)
                            base_grad.setColorAt(1.0, s_col)
                            painter.fillRect(rect, base_grad)

                        if not is_compact:
                            # Glass Adaptado expandido: base obsidian ahumada con tinte vino sutil + luz difusa del aura
                            def _build_smoke() -> QLinearGradient:
                                g = QLinearGradient(rect.topLeft(), rect.bottomLeft())
                                g.setColorAt(0.0, QColor(18, 12, 16, base_alpha))
                                g.setColorAt(1.0, QColor(10, 7, 10, min(246, base_alpha + 10)))
                                return g

                            smoke = self._cached_gradient(("smoke", self._rect_key(rect), base_alpha), _build_smoke)
                            painter.fillRect(rect, smoke)  # type: ignore[arg-type]
                            if self._aura_wash is not None and not self._aura_wash.isNull():
                                painter.setOpacity(aura_strength * 0.14)
                                painter.drawPixmap(rect.toRect(), self._aura_wash)
                                painter.setOpacity(aura_strength)
                            if audio_intensity > 0.005:
                                int_gain = 0.48 + 0.72 * (audio_intensity ** 0.85)
                                bass_boost = (1.0 + 0.42 * b_drv) if audio_reactive else 1.0
                                drift = math.sin(audio_phase * 0.55) * rect.width() * 0.035 if audio_reactive else 0.0
                                self._fill_soft_spot(
                                    painter,
                                    rect,
                                    QPointF(rect.left() + rect.width() * 0.16 + drift, rect.top() + rect.height() * 0.48),
                                    rect.width() * (0.40 + (0.06 * b_drv if audio_reactive else 0.0)),
                                    self._aura_primary,
                                    min(116, int(74 * int_gain * bass_boost)),
                                )
                                self._fill_soft_spot(
                                    painter,
                                    rect,
                                    QPointF(rect.left() + rect.width() * 0.48 - drift * 0.5, rect.bottom() - rect.height() * 0.10),
                                    rect.width() * 0.44,
                                    self._aura_secondary,
                                    min(72, int(46 * int_gain)),
                                )
                        else:
                            if self._aura_wash is not None and not self._aura_wash.isNull():
                                painter.setOpacity(aura_strength * 0.36)
                                painter.drawPixmap(rect.toRect(), self._aura_wash)
                                painter.setOpacity(aura_strength)

                            if audio_reactive:
                                self._paint_reactive_aura_spots(
                                    painter,
                                    rect,
                                    audio_bass,
                                    audio_mid,
                                    audio_high,
                                    audio_phase,
                                    strength=aura_strength,
                                    is_oled_music=False,
                                    intensity=audio_intensity,
                                )
                            elif is_idle_wine:
                                self._fill_soft_spot(
                                    painter,
                                    rect,
                                    QPointF(rect.left() + rect.width() * 0.12, rect.bottom()),
                                    rect.width() * 0.24,
                                    QColor(138, 18, 40),
                                    22,
                                )
                                self._fill_soft_spot(
                                    painter,
                                    rect,
                                    QPointF(rect.right() - rect.width() * 0.10, rect.bottom()),
                                    rect.width() * 0.22,
                                    QColor(96, 12, 30),
                                    16,
                                )
                            else:
                                self._fill_soft_spot(
                                    painter,
                                    rect,
                                    QPointF(rect.left() + rect.width() * 0.16, rect.bottom() - rect.height() * 0.16),
                                    rect.width() * 0.58,
                                    self._aura_primary,
                                    104,
                                )
                                self._fill_soft_spot(
                                    painter,
                                    rect,
                                    QPointF(rect.right() - rect.width() * 0.14, rect.bottom() - rect.height() * 0.14),
                                    rect.width() * 0.56,
                                    self._aura_secondary,
                                    86,
                                )
                                self._fill_soft_spot(
                                    painter,
                                    rect,
                                    QPointF(rect.center().x(), rect.bottom() - rect.height() * 0.06),
                                    rect.width() * 0.42,
                                    self._aura_tertiary,
                                    46,
                                )
                                def _build_static_veil() -> QLinearGradient:
                                    g = QLinearGradient(
                                        rect.topLeft(), QPointF(rect.left(), rect.top() + rect.height() * 0.52)
                                    )
                                    g.setColorAt(0.0, QColor(7, 5, 8, 120))
                                    g.setColorAt(1.0, QColor(0, 0, 0, 0))
                                    return g

                                top_veil = self._cached_gradient(
                                    ("static_veil", self._rect_key(rect)), _build_static_veil
                                )
                                painter.fillRect(rect, top_veil)  # type: ignore[arg-type]
                        painter.setOpacity(1.0)
                else:
                    self._paint_glass_tint(painter, rect, base_alpha)

                def _build_top_rim() -> QLinearGradient:
                    g = QLinearGradient(rect.topLeft(), QPointF(rect.left(), rect.top() + 3.0))
                    g.setColorAt(0.0, QColor(255, 255, 255, 34))
                    g.setColorAt(1.0, QColor(255, 255, 255, 0))
                    return g

                top_rim = self._cached_gradient(("top_rim", self._rect_key(rect)), _build_top_rim)
                painter.fillRect(QRectF(rect.left(), rect.top(), rect.width(), 3.0), top_rim)  # type: ignore[arg-type]

                painter.setClipping(False)

                spec = QLinearGradient(rect.topLeft(), rect.bottomRight())
                if not is_compact:
                    # Borde especular fino y neutro estilo vidrio ahumado (sin contornos de neón)
                    spec.setColorAt(0.0, QColor(255, 255, 255, 62))
                    spec.setColorAt(0.45, QColor(255, 255, 255, 20))
                    spec.setColorAt(1.0, QColor(255, 255, 255, 36))
                    painter.setPen(QPen(spec, 1.0))
                elif theme.is_album_aura and aura_strength >= 0.5:
                    if is_idle_wine:
                        spec.setColorAt(0.0, QColor(168, 36, 62, 62))
                        spec.setColorAt(0.5, QColor(255, 255, 255, 18))
                        spec.setColorAt(1.0, QColor(118, 20, 42, 48))
                        painter.setPen(QPen(spec, 1.0))
                    else:
                        c_edge = QColor(self._aura_primary).lighter(142)
                        c_edge.setAlpha(min(220, int(160 * (1.0 - oled_mix) * edge_boost)))
                        spec.setColorAt(0.0, c_edge)
                        spec.setColorAt(0.5, QColor(255, 224, 232, min(96, int(48 * (1.0 - oled_mix) * edge_boost))))
                        c_edge2 = QColor(self._aura_secondary).lighter(148)
                        c_edge2.setAlpha(min(205, int(130 * (1.0 - oled_mix) * edge_boost)))
                        spec.setColorAt(1.0, c_edge2)
                        painter.setPen(QPen(spec, 1.15))
                else:
                    spec.setColorAt(0.0, QColor(255, 255, 255, int(108 * (1.0 - oled_mix))))
                    spec.setColorAt(0.5, QColor(255, 255, 255, int(28 * (1.0 - oled_mix))))
                    spec.setColorAt(1.0, QColor(145, 215, 255, int(72 * (1.0 - oled_mix))))
                    painter.setPen(QPen(spec, 1.15))
                painter.drawRoundedRect(rect.adjusted(0.6, 0.6, -0.6, -0.6), radius, radius)
            else:
                if theme.is_album_aura:
                    # OLED Dinámico: fondo negro puro absoluto (#000000) con borde reactivo del álbum
                    painter.fillPath(clip_path, QColor(0, 0, 0, 255))
                    edge = QLinearGradient(rect.topLeft(), rect.bottomRight())
                    c1 = QColor(self._aura_primary).lighter(135)
                    c1.setAlpha(min(220, int((155 if aura_strength >= 0.4 else 85) * edge_boost)))
                    c2 = QColor(self._aura_secondary).lighter(130)
                    c2.setAlpha(min(195, int((125 if aura_strength >= 0.4 else 65) * edge_boost)))
                    edge.setColorAt(0.0, c1)
                    edge.setColorAt(1.0, c2)
                    painter.setPen(QPen(edge, 1.25))
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                    painter.drawRoundedRect(rect.adjusted(0.6, 0.6, -0.6, -0.6), radius, radius)
                else:
                    bg_color = parse_css_color(theme.pill_bg if is_compact else theme.window_bg, "#121216")
                    painter.fillPath(clip_path, bg_color)

                    border_col = parse_css_color(theme.pill_border if is_compact else theme.border_color, "#FFFFFF")
                    border_col.setAlpha(int(border_col.alpha() * (1.0 - oled_mix)))
                    painter.setPen(QPen(border_col, 1.15))
                    painter.drawRoundedRect(rect.adjusted(0.6, 0.6, -0.6, -0.6), radius, radius)

        # Capa OLED/translúcida musical con parte superior oscura y aura discreta inferior
        if oled_mix > 0.001 and is_compact and not (not theme.is_translucent and theme.is_album_aura):
            painter.save()
            painter.setOpacity(oled_mix)
            painter.setClipPath(clip_path)
            p_col = QColor(self._aura_primary)
            s_col = QColor(self._aura_secondary)

            def _build_oled_bg() -> QLinearGradient:
                g = QLinearGradient(rect.topLeft(), rect.bottomLeft())
                g.setColorAt(0.0, QColor(6, 7, 11, 246))
                g.setColorAt(0.48, QColor(9, 10, 16, 245))
                tint_mix = 0.08 + 0.14 * audio_intensity
                g.setColorAt(
                    1.0,
                    QColor(
                        min(78, int(10 + (p_col.red() * 0.18 + s_col.red() * 0.10) * tint_mix * 2.2)),
                        min(78, int(11 + (p_col.green() * 0.18 + s_col.green() * 0.10) * tint_mix * 2.2)),
                        min(84, int(16 + (p_col.blue() * 0.18 + s_col.blue() * 0.10) * tint_mix * 2.2)),
                        246,
                    ),
                )
                return g

            bg_grad = self._cached_gradient(
                ("oled_bg", self._rect_key(rect), self._palette_hash(), round(audio_intensity, 2)),
                _build_oled_bg,
            )
            painter.fillRect(rect, bg_grad)  # type: ignore[arg-type]

            self._paint_reactive_aura_spots(
                painter,
                rect,
                audio_bass if audio_reactive else 0.0,
                audio_mid if audio_reactive else 0.0,
                audio_high if audio_reactive else 0.0,
                audio_phase if audio_reactive else 0.0,
                strength=1.0,
                is_oled_music=True,
                intensity=audio_intensity,
            )

            painter.setClipping(False)
            top_sheen_alpha = min(54, 30 + (int(14 * h_drv * audio_intensity) if audio_reactive else 0))
            bot_tint_alpha = min(
                128,
                int(48 + 38 * audio_intensity)
                + (int(44 * AURA_BORDER_BASS_BOOST * (b_drv * 0.8 + h_drv * 0.2) * audio_intensity) if audio_reactive else 0),
            )
            edge_grad = QLinearGradient(rect.topLeft(), rect.bottomLeft())
            edge_grad.setColorAt(0.0, QColor(255, 255, 255, top_sheen_alpha))
            edge_grad.setColorAt(
                1.0,
                QColor(
                    min(255, p_col.red() + 40),
                    min(255, p_col.green() + 40),
                    min(255, p_col.blue() + 40),
                    bot_tint_alpha,
                ),
            )
            painter.setPen(QPen(edge_grad, 1.05))
            painter.drawRoundedRect(rect.adjusted(0.6, 0.6, -0.6, -0.6), radius, radius)
            painter.restore()

        painter.restore()
