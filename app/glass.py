"""Renderizado de Cristal Translúcido en tiempo real y Aura dinámica del álbum."""

from __future__ import annotations

import colorsys
import io
import math
from dataclasses import dataclass
from typing import Optional

from PIL import Image, ImageEnhance, ImageFilter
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

from app.themes import ThemeSpec


@dataclass
class AlbumAuraState:
    primary: QColor
    secondary: QColor
    accent_hex: str
    wash_pixmap: Optional[QPixmap] = None


def _qimage_to_pil(image: QImage) -> Optional[Image.Image]:
    if image.isNull():
        return None
    qimg = image.convertToFormat(QImage.Format.Format_RGBA8888)
    if qimg.isNull():
        return None
    raw = bytes(qimg.constBits())
    return Image.frombytes(
        "RGBA",
        (qimg.width(), qimg.height()),
        raw,
        "raw",
        "RGBA",
        qimg.bytesPerLine(),
        1,
    )


def _pil_to_qpixmap(img: Image.Image) -> QPixmap:
    rgba = img.convert("RGBA")
    data = rgba.tobytes("raw", "RGBA")
    qimg = QImage(data, rgba.width, rgba.height, rgba.width * 4, QImage.Format.Format_RGBA8888)
    return QPixmap.fromImage(qimg.copy())


def _boost_color(r: int, g: int, b: int, min_sat: float = 0.45, min_val: float = 0.58) -> QColor:
    h, s, v = colorsys.rgb_to_hsv(r / 255.0, g / 255.0, b / 255.0)
    s = max(min_sat, min(0.95, s * 1.25))
    v = max(min_val, min(0.96, v * 1.15))
    nr, ng, nb = colorsys.hsv_to_rgb(h, s, v)
    return QColor(int(nr * 255), int(ng * 255), int(nb * 255))


def extract_album_palette_and_wash(image: Optional[QImage]) -> AlbumAuraState:
    """Extrae 2 colores dominantes, acento legible y textura difuminada de la carátula del álbum."""
    if image is None or image.isNull():
        return AlbumAuraState(
            primary=QColor(110, 74, 210),
            secondary=QColor(46, 155, 224),
            accent_hex="#C084FC",
            wash_pixmap=None,
        )

    pil = _qimage_to_pil(image)
    if pil is None:
        return AlbumAuraState(
            primary=QColor(110, 74, 210),
            secondary=QColor(46, 155, 224),
            accent_hex="#C084FC",
            wash_pixmap=None,
        )

    # Cuantización rápida de paleta en miniatura 48x48
    tiny = pil.convert("RGB").resize((48, 48), Image.Resampling.BILINEAR)
    quant = tiny.quantize(colors=6, method=Image.Quantize.MEDIANCUT)
    palette = quant.getpalette() or []
    counts = sorted(quant.getcolors() or [], reverse=True)

    extracted: list[tuple[int, int, int]] = []
    for _cnt, idx in counts:
        base = idx * 3
        if base + 2 < len(palette):
            r, g, b = palette[base], palette[base + 1], palette[base + 2]
            # Evitar negros casi puros o blancos puros como color dominante principal
            if (r + g + b) > 55 and (r + g + b) < 710:
                extracted.append((r, g, b))

    if not extracted:
        extracted = [(124, 92, 255), (56, 189, 248)]

    c1 = _boost_color(*extracted[0], min_sat=0.45, min_val=0.62)
    c2_raw = extracted[1] if len(extracted) > 1 else extracted[0]
    c2 = _boost_color(*c2_raw, min_sat=0.38, min_val=0.52)

    # Acento legible sobre fondo oscuro
    ah, asat, aval = colorsys.rgb_to_hsv(c1.red() / 255.0, c1.green() / 255.0, c1.blue() / 255.0)
    ar, ag, ab = colorsys.hsv_to_rgb(ah, max(0.45, min(0.85, asat)), max(0.82, min(0.98, aval + 0.16)))
    accent_col = QColor(int(ar * 255), int(ag * 255), int(ab * 255))

    # Textura difuminada artística del álbum (wash)
    wash_base = pil.resize((120, 72), Image.Resampling.BILINEAR)
    wash_blur = wash_base.filter(ImageFilter.GaussianBlur(radius=16))
    wash_vivid = ImageEnhance.Color(wash_blur).enhance(1.38)
    wash_dark = ImageEnhance.Brightness(wash_vivid).enhance(0.68)
    wash_px = _pil_to_qpixmap(wash_dark)

    return AlbumAuraState(
        primary=c1,
        secondary=c2,
        accent_hex=accent_col.name(),
        wash_pixmap=wash_px,
    )


def make_blurred_backdrop(image: Optional[QImage]) -> Optional[QPixmap]:
    """Genera un fondo pequeño difuminado (72x72) de la carátula para el reproductor estilo Big Picture."""
    if image is None or image.isNull():
        return None
    pil = _qimage_to_pil(image)
    if pil is None:
        return None
    base = pil.convert("RGBA").resize((72, 72), Image.Resampling.BILINEAR)
    blurred = base.filter(ImageFilter.GaussianBlur(radius=7))
    vivid = ImageEnhance.Color(blurred).enhance(1.25)
    dark = ImageEnhance.Brightness(vivid).enhance(0.62)
    return _pil_to_qpixmap(dark)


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
        self._aura_primary = QColor(110, 74, 210)
        self._aura_secondary = QColor(46, 155, 224)
        self._aura_wash: Optional[QPixmap] = None
        self._hover_glow: float = 0.0
        self._shell_cache: dict[tuple, QPixmap] = {}
        self._shell_last_key: Optional[tuple] = None
        self._shell_cache_pad: float = 12.0

    def set_album_aura(
        self,
        primary: QColor,
        secondary: QColor,
        wash_pixmap: Optional[QPixmap],
    ) -> None:
        new_p = QColor(primary)
        new_s = QColor(secondary)
        same_wash = (
            (self._aura_wash is None and wash_pixmap is None)
            or (
                self._aura_wash is not None
                and wash_pixmap is not None
                and self._aura_wash.cacheKey() == wash_pixmap.cacheKey()
            )
        )
        if new_p == self._aura_primary and new_s == self._aura_secondary and same_wash:
            return
        self._aura_primary = new_p
        self._aura_secondary = new_s
        self._aura_wash = wash_pixmap
        self._shell_cache.clear()
        self._shell_last_key = None

    def set_hover_glow(self, strength: float) -> None:
        self._hover_glow = max(0.0, min(1.0, float(strength)))

    def aura_colors(self) -> tuple[QColor, QColor]:
        return QColor(self._aura_primary), QColor(self._aura_secondary)

    def clear(self) -> None:
        self._aura_wash = None
        self._shell_cache.clear()
        self._shell_last_key = None

    @staticmethod
    def _paint_glass_tint(painter: QPainter, rect: QRectF, base_alpha: int) -> None:
        tint = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        tint.setColorAt(0.0, QColor(14, 19, 31, base_alpha))
        tint.setColorAt(1.0, QColor(8, 12, 21, min(240, base_alpha + 16)))
        painter.fillRect(rect, tint)

        prism = QRadialGradient(
            QPointF(rect.right() - rect.width() * 0.15, rect.top() + rect.height() * 0.12),
            rect.width() * 0.55,
        )
        prism.setColorAt(0.0, QColor(90, 200, 250, 24))
        prism.setColorAt(1.0, QColor(0, 0, 0, 0))
        painter.fillRect(rect, prism)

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
    ) -> None:
        """Dibuja el cuerpo redondeado de la isla con caché en estado estable y efectos activos."""
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        oled_mix = max(0.0, min(1.0, float(oled_mix)))
        aura_strength = max(0.0, min(1.0, float(aura_strength)))
        can_cache = (
            self._hover_glow <= 0.01
            and drop_burst <= 0.005
            and clip_pulse <= 0.005
            and rect.width() >= 20
            and rect.height() >= 10
            and rect.width() <= 640
            and rect.height() <= 280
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
        )

        # Overlay dinámico de hover sobre cuerpo completo
        if is_compact and self._hover_glow > 0.01:
            clip_path = QPainterPath()
            clip_path.addRoundedRect(rect, radius, radius)
            painter.setClipPath(clip_path)
            if oled_mix > 0.5:
                painter.fillRect(rect, QColor(255, 255, 255, int(20 * self._hover_glow)))
            else:
                acc = QColor(theme.accent)
                alpha = int((48 if theme.is_translucent else 40) * self._hover_glow)
                acc.setAlpha(alpha)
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
    ) -> None:
        """Dibuja la capa base del cuerpo de la isla (sombra, cristal/sólido, OLED y borde)."""
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        # Sombra externa ligera
        shadow_alpha = 22 if (theme.is_dark or oled_mix > 0.25) else 14
        for i in range(1, 5):
            grow = i * 1.9
            s_rect = rect.adjusted(-grow, -grow * 0.35 + 2.0, grow, grow + 2.0)
            s_path = QPainterPath()
            s_path.addRoundedRect(s_rect, radius + grow * 0.5, radius + grow * 0.5)
            painter.fillPath(s_path, QColor(0, 0, 0, max(3, shadow_alpha - i * 4)))

        clip_path = QPainterPath()
        clip_path.addRoundedRect(rect, radius, radius)

        if oled_mix < 0.999:
            if theme.is_translucent:
                painter.setClipPath(clip_path)

                base_alpha = int(max(138, min(236, 120 + glass_opacity * 124)))
                if is_compact:
                    base_alpha = min(238, base_alpha + 22)

                if theme.is_album_aura:
                    if aura_strength < 0.999:
                        self._paint_glass_tint(painter, rect, base_alpha)

                    if aura_strength > 0.001:
                        painter.setOpacity(aura_strength)
                        base_grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
                        p_col = QColor(
                            max(10, self._aura_primary.red() // 4),
                            max(12, self._aura_primary.green() // 4),
                            max(20, self._aura_primary.blue() // 4),
                            base_alpha,
                        )
                        s_col = QColor(
                            max(8, self._aura_secondary.red() // 5),
                            max(10, self._aura_secondary.green() // 5),
                            max(18, self._aura_secondary.blue() // 5),
                            min(242, base_alpha + 12),
                        )
                        base_grad.setColorAt(0.0, p_col)
                        base_grad.setColorAt(1.0, s_col)
                        painter.fillRect(rect, base_grad)

                        if self._aura_wash is not None and not self._aura_wash.isNull():
                            painter.setOpacity(aura_strength * (0.32 if not is_compact else 0.40))
                            painter.drawPixmap(rect.toRect(), self._aura_wash)
                            painter.setOpacity(aura_strength)

                        g1 = QRadialGradient(
                            QPointF(rect.left() + rect.width() * 0.18, rect.top() + rect.height() * 0.25),
                            rect.width() * 0.65,
                        )
                        c1_glow = QColor(self._aura_primary)
                        c1_glow.setAlpha(68 if not is_compact else 86)
                        g1.setColorAt(0.0, c1_glow)
                        g1.setColorAt(1.0, QColor(0, 0, 0, 0))
                        painter.fillRect(rect, g1)

                        g2 = QRadialGradient(
                            QPointF(rect.right() - rect.width() * 0.16, rect.bottom() - rect.height() * 0.20),
                            rect.width() * 0.60,
                        )
                        c2_glow = QColor(self._aura_secondary)
                        c2_glow.setAlpha(52 if not is_compact else 70)
                        g2.setColorAt(0.0, c2_glow)
                        g2.setColorAt(1.0, QColor(0, 0, 0, 0))
                        painter.fillRect(rect, g2)
                        painter.setOpacity(1.0)
                else:
                    self._paint_glass_tint(painter, rect, base_alpha)

                top_rim = QLinearGradient(rect.topLeft(), QPointF(rect.left(), rect.top() + 3.0))
                top_rim.setColorAt(0.0, QColor(255, 255, 255, 34))
                top_rim.setColorAt(1.0, QColor(255, 255, 255, 0))
                painter.fillRect(QRectF(rect.left(), rect.top(), rect.width(), 3.0), top_rim)

                painter.setClipping(False)

                spec = QLinearGradient(rect.topLeft(), rect.bottomRight())
                if theme.is_album_aura and aura_strength >= 0.5:
                    c_edge = QColor(self._aura_primary).lighter(145)
                    c_edge.setAlpha(int(135 * (1.0 - oled_mix)))
                    spec.setColorAt(0.0, c_edge)
                    spec.setColorAt(0.5, QColor(255, 255, 255, int(42 * (1.0 - oled_mix))))
                    c_edge2 = QColor(self._aura_secondary).lighter(140)
                    c_edge2.setAlpha(int(115 * (1.0 - oled_mix)))
                    spec.setColorAt(1.0, c_edge2)
                else:
                    spec.setColorAt(0.0, QColor(255, 255, 255, int(108 * (1.0 - oled_mix))))
                    spec.setColorAt(0.5, QColor(255, 255, 255, int(28 * (1.0 - oled_mix))))
                    spec.setColorAt(1.0, QColor(145, 215, 255, int(72 * (1.0 - oled_mix))))
                painter.setPen(QPen(spec, 1.15))
                painter.drawRoundedRect(rect.adjusted(0.6, 0.6, -0.6, -0.6), radius, radius)
            else:
                bg_color = QColor(theme.pill_bg if is_compact else theme.window_bg)
                painter.fillPath(clip_path, bg_color)

                border_col = QColor(theme.pill_border if is_compact else theme.border_color)
                border_col.setAlpha(int(border_col.alpha() * (1.0 - oled_mix)))
                painter.setPen(QPen(border_col, 1.15))
                painter.drawRoundedRect(rect.adjusted(0.6, 0.6, -0.6, -0.6), radius, radius)

        # Capa OLED con resplandor inferior del álbum mezclada suavemente por oled_mix
        if oled_mix > 0.001 and is_compact:
            painter.save()
            painter.setOpacity(oled_mix)
            painter.setClipPath(clip_path)
            p_col = QColor(self._aura_primary)
            s_col = QColor(self._aura_secondary)
            bg_grad = QLinearGradient(rect.topLeft(), rect.bottomLeft())
            bg_grad.setColorAt(0.0, QColor(5, 5, 7, 248))
            bg_grad.setColorAt(0.55, QColor(8, 7, 10, 246))
            bg_grad.setColorAt(
                1.0,
                QColor(
                    min(120, max(16, int(p_col.red() * 0.36))),
                    min(120, max(10, int(p_col.green() * 0.30))),
                    min(120, max(12, int(p_col.blue() * 0.30))),
                    246,
                ),
            )
            painter.fillRect(rect, bg_grad)

            glow = QRadialGradient(
                QPointF(rect.right() - rect.width() * 0.18, rect.bottom() + 4.0),
                rect.width() * 0.65,
            )
            glow.setColorAt(0.0, QColor(s_col.red(), s_col.green(), s_col.blue(), 46))
            glow.setColorAt(1.0, QColor(0, 0, 0, 0))
            painter.fillRect(rect, glow)

            painter.setClipping(False)
            edge_grad = QLinearGradient(rect.topLeft(), rect.bottomLeft())
            edge_grad.setColorAt(0.0, QColor(255, 255, 255, 34))
            edge_grad.setColorAt(
                1.0,
                QColor(
                    min(255, p_col.red() + 40),
                    min(255, p_col.green() + 40),
                    min(255, p_col.blue() + 40),
                    78,
                ),
            )
            painter.setPen(QPen(edge_grad, 1.05))
            painter.drawRoundedRect(rect.adjusted(0.6, 0.6, -0.6, -0.6), radius, radius)
            painter.restore()

        painter.restore()
