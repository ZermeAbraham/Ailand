"""Interfaz Minimalista limpia (524x188) con Inicio estilo OLED/Glass sin cajas y aura reactiva del álbum."""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import QEasingCurve, QEvent, QPointF, QRectF, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPainterPath, QPen, QPixmap, QRadialGradient
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from app.config import ANIM_DROP_BURST_MS
from app.icons import draw_file_type_pixmap, draw_icon_pixmap, get_icon, wmo_to_icon_name
from app.services.media_service import MediaSnapshot
from app.services.pomodoro_service import PomodoroService
from app.services.shelf_ocr_service import ShelfItem, ShelfOcrService
from app.storage import StorageManager
from app.themes import SEMANTIC_PROGRESS, THEMES, ThemeSpec, accent_foreground_color, build_stylesheet
from app.ui.design_widgets import ElidedLabel, MinimalCheckBox, make_hairline_sep
from app.ui.mascot import MascotWidget
from app.ui.motion import SlidingNavCapsule, fade_widget, spring_drop_pop
from app.ui.shelf_tab import _DraggableShelfCard, _fmt_size
from app.ui.thumbs import load_thumb


def _round_mini_cover(img: QImage, size: int, radius: int = 10) -> QPixmap:
    src = QPixmap.fromImage(img).scaled(
        size, size, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation
    )
    out = QPixmap(size, size)
    out.fill(Qt.GlobalColor.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    clip = QPainterPath()
    clip.addRoundedRect(0, 0, size, size, radius, radius)
    p.setClipPath(clip)
    p.drawPixmap((size - src.width()) // 2, (size - src.height()) // 2, src)
    p.end()
    return out


def _round_tile_pixmap(px: QPixmap, size: int, radius: int = 10) -> QPixmap:
    if px.isNull():
        return px
    scaled = px.scaled(
        size, size, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation
    )
    out = QPixmap(size, size)
    out.fill(Qt.GlobalColor.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    clip = QPainterPath()
    clip.addRoundedRect(0, 0, size, size, radius, radius)
    p.setClipPath(clip)
    p.drawPixmap((size - scaled.width()) // 2, (size - scaled.height()) // 2, scaled)
    p.end()
    return out


class _AuraCoverWidget(QWidget):
    """Portada redondeada con halo radial difuminado reactivo al color del álbum (puro QPainter, 0% CPU en reposo)."""

    def __init__(self, cover_size: int = 80, glow_pad: int = 12, radius: int = 12, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._cover_size = int(cover_size)
        self._glow_pad = int(glow_pad)
        self._radius = int(radius)
        total = self._cover_size + self._glow_pad * 2
        self.setFixedSize(total, total)
        self._pixmap: Optional[QPixmap] = None
        self._primary = QColor("#C084FC")
        self._secondary = QColor("#38BDF8")
        self._is_dark = True

    def setPixmap(self, px: Optional[QPixmap]) -> None:
        self._pixmap = px if (px is not None and not px.isNull()) else None
        self.update()

    def set_aura_colors(self, primary: QColor, secondary: Optional[QColor] = None, is_dark: Optional[bool] = None) -> None:
        if primary.isValid():
            self._primary = QColor(primary)
        if secondary is not None and secondary.isValid():
            self._secondary = QColor(secondary)
        else:
            self._secondary = QColor(self._primary).darker(125)
        if is_dark is not None:
            self._is_dark = bool(is_dark)
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        pad = float(self._glow_pad)
        sz = float(self._cover_size)
        cover_rect = QRectF(pad, pad, sz, sz)
        center = cover_rect.center()

        # Halo radial suave detrás de la carátula con el color del álbum
        c1 = self._primary
        c2 = self._secondary
        outer_alpha = 114 if self._is_dark else 48
        mid_alpha = 48 if self._is_dark else 20
        glow1 = QRadialGradient(center, sz * 0.5 + pad * 0.96)
        glow1.setColorAt(0.0, QColor(c1.red(), c1.green(), c1.blue(), outer_alpha))
        glow1.setColorAt(0.58, QColor(c1.red(), c1.green(), c1.blue(), mid_alpha))
        glow1.setColorAt(1.0, QColor(c1.red(), c1.green(), c1.blue(), 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.fillRect(self.rect(), glow1)

        sec_center = QPointF(center.x() + sz * 0.14, center.y() + sz * 0.16)
        glow2 = QRadialGradient(sec_center, sz * 0.48 + pad * 0.75)
        glow2.setColorAt(0.0, QColor(c2.red(), c2.green(), c2.blue(), 44 if self._is_dark else 20))
        glow2.setColorAt(1.0, QColor(c2.red(), c2.green(), c2.blue(), 0))
        p.fillRect(self.rect(), glow2)

        # Portada redondeada
        clip = QPainterPath()
        clip.addRoundedRect(cover_rect, float(self._radius), float(self._radius))
        p.save()
        p.setClipPath(clip)
        if self._pixmap is not None and not self._pixmap.isNull():
            px_w = self._pixmap.width() / max(1.0, self._pixmap.devicePixelRatio())
            px_h = self._pixmap.height() / max(1.0, self._pixmap.devicePixelRatio())
            dx = cover_rect.left() + (sz - px_w) * 0.5
            dy = cover_rect.top() + (sz - px_h) * 0.5
            p.drawPixmap(QPointF(dx, dy), self._pixmap)
        else:
            bg = QColor(255, 255, 255, 16) if self._is_dark else QColor(20, 24, 33, 18)
            p.fillRect(cover_rect, bg)
            ico = draw_icon_pixmap("music", size=28, color=c1.name())
            p.drawPixmap(int(center.x() - 14), int(center.y() - 14), ico)
        p.restore()

        # Borde hairline sutil sobre la carátula
        rim = QColor(255, 255, 255, 22) if self._is_dark else QColor(20, 24, 33, 24)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(rim, 1.0))
        p.drawRoundedRect(cover_rect.adjusted(0.5, 0.5, -0.5, -0.5), float(self._radius), float(self._radius))
        p.end()


class _MinimalDropOverlay(QWidget):
    """Capa transparente sobre el Estante: oscurece + ilumina donde pasa el archivo y expande onda al soltar."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._drag_active = False
        self._burst_progress = 0.0
        self._burst_active = False
        self._accent = QColor("#5AC8FA")
        self._target_pos = QPointF(-1.0, -1.0)
        self._smooth_pos = QPointF(-1.0, -1.0)
        self._burst_origin = QPointF(-1.0, -1.0)

        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._on_tick)

        self._burst_anim = QVariantAnimation(self)
        self._burst_anim.setDuration(ANIM_DROP_BURST_MS)
        self._burst_anim.setStartValue(0.0)
        self._burst_anim.setEndValue(1.0)
        self._burst_anim.setEasingCurve(QEasingCurve.Type.Linear)
        self._burst_anim.valueChanged.connect(self._on_burst_tick)
        self._burst_anim.finished.connect(self._on_burst_done)

    def set_accent(self, color_hex: str) -> None:
        c = QColor(color_hex)
        if c.isValid():
            self._accent = c

    def set_drag_pos(self, pos: QPointF) -> None:
        self._target_pos = QPointF(pos)
        if self._smooth_pos.x() < 0:
            self._smooth_pos = QPointF(pos)
        if self._drag_active:
            self.update()

    def set_drag_active(self, active: bool) -> None:
        active = bool(active)
        if active == self._drag_active:
            return
        self._drag_active = active
        if active:
            if self._smooth_pos.x() < 0:
                self._smooth_pos = QPointF(self.width() * 0.5, self.height() * 0.5)
                self._target_pos = QPointF(self._smooth_pos)
            if not self._timer.isActive():
                self._timer.start()
        else:
            if self._timer.isActive():
                self._timer.stop()
        self.update()

    def trigger_drop_burst(self, pos: Optional[QPointF] = None) -> None:
        self._drag_active = False
        if self._timer.isActive():
            self._timer.stop()
        if pos is not None and pos.x() >= 0 and pos.y() >= 0:
            self._burst_origin = QPointF(pos)
        elif self._smooth_pos.x() >= 0:
            self._burst_origin = QPointF(self._smooth_pos)
        else:
            self._burst_origin = QPointF(self.width() * 0.5, self.height() * 0.5)
        self._burst_active = True
        self._burst_progress = 0.0
        self._burst_anim.stop()
        self._burst_anim.start()
        self.update()

    def is_visual_active(self) -> bool:
        return self._drag_active or self._burst_active

    def _on_tick(self) -> None:
        if self._target_pos.x() >= 0:
            dx = self._target_pos.x() - self._smooth_pos.x()
            dy = self._target_pos.y() - self._smooth_pos.y()
            self._smooth_pos = QPointF(
                self._smooth_pos.x() + dx * 0.28,
                self._smooth_pos.y() + dy * 0.28,
            )
        self.update()

    def _on_burst_tick(self, val: float) -> None:
        self._burst_progress = float(val)
        self.update()

    def _on_burst_done(self) -> None:
        self._burst_active = False
        self._burst_progress = 0.0
        self.update()

    def paintEvent(self, _event) -> None:
        if not self._drag_active and not self._burst_active:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        rect = QRectF(self.rect()).adjusted(2.0, 2.0, -2.0, -2.0)
        clip = QPainterPath()
        clip.addRoundedRect(rect, 12.0, 12.0)
        p.setClipPath(clip)
        acc = self._accent

        if self._drag_active:
            p.fillRect(rect, QColor(6, 9, 16, 178))
            spot = self._smooth_pos if self._smooth_pos.x() >= 0 else rect.center()
            sx = max(rect.left(), min(rect.right(), spot.x()))
            sy = max(rect.top(), min(rect.bottom(), spot.y()))
            grad = QRadialGradient(QPointF(sx, sy), max(72.0, rect.width() * 0.38))
            grad.setColorAt(0.0, QColor(acc.red(), acc.green(), acc.blue(), 155))
            grad.setColorAt(0.55, QColor(acc.red(), acc.green(), acc.blue(), 58))
            grad.setColorAt(1.0, QColor(0, 0, 0, 0))
            p.fillRect(rect, grad)

            ico = draw_icon_pixmap("upload_drop", size=24, color="#FFFFFF")
            p.setOpacity(0.88)
            p.drawPixmap(int(rect.center().x() - 12), int(rect.center().y() - 12), ico)

        elif self._burst_active:
            t = self._burst_progress
            k = spring_drop_pop(t)
            fade = max(0.0, 1.0 - t)
            origin = self._burst_origin if self._burst_origin.x() >= 0 else rect.center()
            ox = max(rect.left(), min(rect.right(), origin.x()))
            oy = max(rect.top(), min(rect.bottom(), origin.y()))

            max_r = max(rect.width(), rect.height()) * 0.58
            r1 = 10.0 + max_r * k
            r2 = 4.0 + max_r * 0.68 * k

            glow = QRadialGradient(QPointF(ox, oy), max(16.0, r1))
            glow.setColorAt(0.0, QColor(acc.red(), acc.green(), acc.blue(), int(72 * fade)))
            glow.setColorAt(0.65, QColor(acc.red(), acc.green(), acc.blue(), int(24 * fade)))
            glow.setColorAt(1.0, QColor(0, 0, 0, 0))
            p.fillRect(rect, glow)

            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(acc.red(), acc.green(), acc.blue(), int(215 * fade)), 2.4 * fade + 0.8))
            p.drawEllipse(QPointF(ox, oy), r1, r1)

            p.setPen(QPen(QColor(255, 255, 255, int(140 * fade)), 1.4 * fade + 0.5))
            p.drawEllipse(QPointF(ox, oy), r2, r2)

        p.end()


class _DesktopShelfTile(_DraggableShelfCard):
    """Icono grande estilo acceso directo de escritorio con nombre debajo y drag-out nativo."""

    def __init__(
        self,
        item: ShelfItem,
        on_drag_state: Optional[Callable[[bool], None]],
        on_open_file: Callable[[str], None],
        on_remove: Callable[[str], None],
        on_open_full: Callable[[], None],
        on_clear_all: Callable[[], None],
        icon_color: str,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(item, on_drag_state=on_drag_state, parent=parent)
        self.setObjectName("DesktopTile")
        self.setFixedSize(82, 84)
        self._on_open_file = on_open_file
        self._on_remove = on_remove
        self._on_open_full = on_open_full
        self._on_clear_all = on_clear_all

        p_obj = Path(item.path)
        size_part = ""
        if p_obj.exists():
            try:
                size_part = _fmt_size(p_obj.stat().st_size)
            except OSError:
                size_part = ""
        self.setToolTip(f"{item.name} ({size_part})" if size_part else item.name)

        vl = QVBoxLayout(self)
        vl.setContentsMargins(6, 7, 6, 5)
        vl.setSpacing(4)

        ico_lbl = QLabel()
        ico_lbl.setFixedSize(44, 44)
        ico_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        if item.kind == "image" and p_obj.exists():
            px = _round_tile_pixmap(load_thumb(item.path, 44, 44, expand=True), 44, 10)
            if px.isNull():
                px = draw_file_type_pixmap(p_obj.suffix, 42)
            ico_lbl.setPixmap(px)
        else:
            ico_lbl.setPixmap(draw_file_type_pixmap(p_obj.suffix, 42))
        vl.addWidget(ico_lbl, 0, Qt.AlignmentFlag.AlignHCenter)

        name_lbl = QLabel()
        name_lbl.setObjectName("TileCaption")
        name_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        name_lbl.setFixedHeight(16)
        f_cap = QFont("Segoe UI", 10)
        f_cap.setPixelSize(10)
        f_cap.setWeight(QFont.Weight.DemiBold)
        name_lbl.setFont(f_cap)
        elided_name = name_lbl.fontMetrics().elidedText(
            item.name, Qt.TextElideMode.ElideMiddle, self.width() - 12
        )
        name_lbl.setText(elided_name)
        vl.addWidget(name_lbl)

        btn_x = QPushButton("×", self)
        btn_x.setObjectName("TileCloseBtn")
        btn_x.setFixedSize(16, 16)
        btn_x.move(self.width() - 19, 3)
        btn_x.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_x.setToolTip("Quitar del Estante")
        btn_x.clicked.connect(lambda _=False, iid=item.id: self._on_remove(iid))
        btn_x.raise_()

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._on_open_file(self._item_path)
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def contextMenuEvent(self, event) -> None:
        menu = QMenu(self)
        menu.addAction("Abrir archivo", lambda: self._on_open_file(self._item_path))
        menu.addAction("Quitar del Estante", lambda: self._on_remove(self._item.id))
        menu.addSeparator()
        menu.addAction("Abrir Estante completo", self._on_open_full)
        menu.addAction("Vaciar Estante", self._on_clear_all)
        menu.exec(event.globalPos())


class _ShelfPageContainer(QWidget):
    """Contenedor del Estante minimalista que mantiene el overlay alineado al tamaño real."""

    def __init__(self, overlay: _MinimalDropOverlay, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._overlay = overlay

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._overlay.setGeometry(self.rect())
        self._overlay.raise_()


class MinimalHubWidget(QWidget):
    """Hub minimalista (524x188) con vista Inicio limpia sin tarjetas encajonadas y aura reactiva del álbum."""

    SUBTABS = ("home", "music", "todos", "shelf")

    def __init__(
        self,
        storage: StorageManager,
        pomodoro: PomodoroService,
        on_play_pause: Callable[[], None],
        on_prev: Callable[[], None],
        on_next: Callable[[], None],
        on_seek: Callable[[int], None],
        on_open_quick_gemini: Callable[[], None],
        on_snip_region: Optional[Callable[[], None]] = None,
        on_open_settings: Optional[Callable[[], None]] = None,
        on_open_full_tab: Optional[Callable[[str], None]] = None,
        on_toggle_ui_mode: Optional[Callable[[], None]] = None,
        on_enter_orb: Optional[Callable[[], None]] = None,
        on_changed_todos: Optional[Callable[[], None]] = None,
        shelf_ocr: Optional[ShelfOcrService] = None,
        on_drag_state: Optional[Callable[[bool], None]] = None,
        on_copy_recent_clip: Optional[Callable[[], None]] = None,
        on_dismiss_recent_clip: Optional[Callable[[], None]] = None,
        on_clip_to_shelf: Optional[Callable[[], None]] = None,
        on_focus_media_app: Optional[Callable[[], None]] = None,
        on_toast: Optional[Callable[[str, str], None]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.storage = storage
        self.pomo = pomodoro
        self.shelf = shelf_ocr
        self._on_seek = on_seek
        self._on_snip_region = on_snip_region
        self._on_open_full_tab = on_open_full_tab or (lambda _t: None)
        self._on_changed_todos = on_changed_todos or (lambda: None)
        self._on_drag_state = on_drag_state
        self._on_copy_recent_clip = on_copy_recent_clip
        self._on_dismiss_recent_clip = on_dismiss_recent_clip
        self._on_clip_to_shelf = on_clip_to_shelf
        self._on_focus_media_app = on_focus_media_app
        self._on_toast = on_toast
        self._robot_name = "Ailo"
        self._theme: Optional[ThemeSpec] = None
        self._current_subtab = "home"
        self._duration_ms = 0
        self._seeking = False
        self._h_seeking = False
        self._last_art_key: Optional[int] = None
        self._current_art: Optional[QImage] = None
        self._drag_active = False
        self._recent_clip: Optional[dict] = None
        self._tab_fade_anim: Optional[QVariantAnimation] = None
        self._gemini_enabled = True
        self._pomodoro_enabled = True
        self._shelf_enabled = True
        self._weather_enabled = True
        self._aura_primary = QColor("#C084FC")
        self._aura_secondary = QColor("#38BDF8")

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 10, 16, 12)
        root.setSpacing(8)

        # ── Barra superior minimalista (texto + punto activo + 4 iconos limpios) ──
        nav_row = QHBoxLayout()
        nav_row.setContentsMargins(4, 0, 2, 0)
        nav_row.setSpacing(6)

        self.nav_capsule = SlidingNavCapsule()
        self.nav_capsule.set_indicator_style("dot")
        self.nav_capsule.setFixedHeight(28)
        cap = QHBoxLayout(self.nav_capsule)
        cap.setContentsMargins(0, 0, 0, 0)
        cap.setSpacing(14)

        self._nav_btns: dict[str, QPushButton] = {}
        for tid, lbl in (
            ("home", "Inicio"),
            ("music", "Música"),
            ("todos", "Tareas"),
            ("shelf", "Estante"),
        ):
            b = QPushButton(lbl)
            b.setObjectName("NavBtn")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setProperty("active", tid == "home")
            b.clicked.connect(lambda _=False, t=tid: self.switch_subtab(t))
            self._nav_btns[tid] = b
            cap.addWidget(b)
        self._nav_btns["shelf"].setVisible(False)
        cap.addStretch()
        self.nav_capsule.set_active_button(self._nav_btns["home"], animate=False)
        nav_row.addWidget(self.nav_capsule, 1)

        self.btn_gem = QPushButton()
        self.btn_gem.setObjectName("TopIconBtn")
        self.btn_gem.setFixedSize(26, 26)
        self.btn_gem.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_gem.setToolTip("Consulta rápida / Conversor (Ctrl+Alt+Espacio)")
        self.btn_gem.clicked.connect(on_open_quick_gemini)

        self.btn_orb = QPushButton()
        self.btn_orb.setObjectName("TopIconBtn")
        self.btn_orb.setFixedSize(26, 26)
        self.btn_orb.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_orb.setToolTip("Modo Bolita (Ctrl+Alt+S)")
        self.btn_orb.clicked.connect(on_enter_orb)

        self.btn_cfg = QPushButton()
        self.btn_cfg.setObjectName("TopIconBtn")
        self.btn_cfg.setFixedSize(26, 26)
        self.btn_cfg.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_cfg.setToolTip("Abrir Configuración")
        self.btn_cfg.clicked.connect(on_open_settings)

        self.btn_full = QPushButton()
        self.btn_full.setObjectName("TopIconBtn")
        self.btn_full.setFixedSize(26, 26)
        self.btn_full.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_full.setToolTip("Cambiar a Interfaz Completa (Ctrl+Alt+V)")
        self.btn_full.clicked.connect(on_toggle_ui_mode)

        for b in (self.btn_gem, self.btn_orb, self.btn_cfg, self.btn_full):
            nav_row.addWidget(b)
        root.addLayout(nav_row)

        # ── Stack minimalista (4 sub-vistas: Estante inteligente dinámico) ───
        self.stack = QStackedWidget()
        self._sub_indices: dict[str, int] = {}

        self._build_home_page(on_play_pause, on_prev, on_next, on_open_quick_gemini)
        self._build_music_page(on_play_pause, on_prev, on_next)
        self._build_todos_page()
        self._build_shelf_page()

        root.addWidget(self.stack, 1)

    @staticmethod
    def _make_home_divider() -> QWidget:
        wrap = QWidget()
        wrap.setFixedWidth(1)
        vl = QVBoxLayout(wrap)
        vl.setContentsMargins(0, 12, 0, 12)
        vl.setSpacing(0)
        line = QFrame()
        line.setObjectName("HomeDivider")
        line.setFixedWidth(1)
        vl.addWidget(line, 1)
        return wrap

    def _build_home_page(self, on_play, on_prev, on_next, on_gem) -> None:
        self.home_stack = QStackedWidget()

        # ── Vista 0: Con música activa (sin tarjetas encajonadas, 1 divisor sutil) ──
        w_music = QWidget()
        hm = QHBoxLayout(w_music)
        hm.setContentsMargins(0, 2, 0, 2)
        hm.setSpacing(12)

        # Bloque izquierdo: Portada con aura + Título/Artista/Progreso/Controles
        left_pane = QWidget()
        ml = QHBoxLayout(left_pane)
        ml.setContentsMargins(0, 0, 4, 0)
        ml.setSpacing(10)

        self.h_cover = _AuraCoverWidget(cover_size=80, glow_pad=12, radius=12)
        if self._on_focus_media_app is not None:
            self.h_cover.setCursor(Qt.CursorShape.PointingHandCursor)
            self.h_cover.setToolTip("Clic para enfocar app de música")
            self.h_cover.installEventFilter(self)
        ml.addWidget(self.h_cover, 0, Qt.AlignmentFlag.AlignVCenter)

        info = QVBoxLayout()
        info.setContentsMargins(0, 2, 0, 2)
        info.setSpacing(2)
        info.addStretch()

        self.h_title = QLabel("Sin reproducción")
        self.h_title.setObjectName("HomeSongTitle")
        self.h_title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.h_title.setCursor(Qt.CursorShape.PointingHandCursor)
        self.h_title.setToolTip("Abrir pestaña de música")
        self.h_title.installEventFilter(self)

        self.h_artist = QLabel("Spotify / Navegador")
        self.h_artist.setObjectName("HomeSongArtist")
        self.h_artist.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.h_artist.setCursor(Qt.CursorShape.PointingHandCursor)
        self.h_artist.installEventFilter(self)

        self.h_slider = QSlider(Qt.Orientation.Horizontal)
        self.h_slider.setObjectName("HomeProgressSlider")
        self.h_slider.setRange(0, 1000)
        self.h_slider.setFixedHeight(14)
        self.h_slider.setCursor(Qt.CursorShape.PointingHandCursor)
        self.h_slider.sliderPressed.connect(lambda: setattr(self, "_h_seeking", True))
        self.h_slider.sliderReleased.connect(self._on_home_seek_released)

        ctrl = QHBoxLayout()
        ctrl.setContentsMargins(0, 2, 0, 0)
        ctrl.setSpacing(10)
        self.h_prev = QPushButton()
        self.h_prev.setObjectName("HomeMediaIconBtn")
        self.h_prev.setFixedSize(26, 26)
        self.h_prev.setCursor(Qt.CursorShape.PointingHandCursor)
        self.h_prev.clicked.connect(on_prev)

        self.h_play = QPushButton()
        self.h_play.setObjectName("HomePlayBtn")
        self.h_play.setFixedSize(34, 34)
        self.h_play.setCursor(Qt.CursorShape.PointingHandCursor)
        self.h_play.clicked.connect(on_play)

        self.h_next = QPushButton()
        self.h_next.setObjectName("HomeMediaIconBtn")
        self.h_next.setFixedSize(26, 26)
        self.h_next.setCursor(Qt.CursorShape.PointingHandCursor)
        self.h_next.clicked.connect(on_next)

        ctrl.addWidget(self.h_prev)
        ctrl.addWidget(self.h_play)
        ctrl.addWidget(self.h_next)
        ctrl.addStretch()

        info.addWidget(self.h_title)
        info.addWidget(self.h_artist)
        info.addSpacing(7)
        info.addWidget(self.h_slider)
        info.addSpacing(7)
        info.addLayout(ctrl)
        info.addStretch()
        ml.addLayout(info, 1)
        hm.addWidget(left_pane, 17)

        # Divisor vertical sutil
        hm.addWidget(self._make_home_divider())

        # Bloque derecho: Clima limpio + cápsula notificaciones + cápsula tareas
        right_pane = QWidget()
        rl = QVBoxLayout(right_pane)
        rl.setContentsMargins(4, 4, 2, 4)
        rl.setSpacing(10)
        rl.addStretch()

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(6)

        self.h_weather_box = QWidget()
        self.h_weather_box.setCursor(Qt.CursorShape.PointingHandCursor)
        self.h_weather_box.setToolTip("Ver pronóstico completo")
        self.h_weather_box.installEventFilter(self)
        wb_lay = QHBoxLayout(self.h_weather_box)
        wb_lay.setContentsMargins(0, 0, 0, 0)
        wb_lay.setSpacing(7)
        self.h_w_icon = QLabel()
        self.h_w_icon.setFixedSize(22, 22)
        self.h_w_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.h_w_temp = QLabel("--°")
        self.h_w_temp.setObjectName("HomeWeatherTemp")
        wb_lay.addWidget(self.h_w_icon)
        wb_lay.addWidget(self.h_w_temp)

        self.btn_h_notifs = QPushButton(" 0")
        self.btn_h_notifs.setObjectName("HomePillBtn")
        self.btn_h_notifs.setFixedHeight(28)
        self.btn_h_notifs.setMinimumWidth(52)
        self.btn_h_notifs.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_h_notifs.setToolTip("Notificaciones")
        self.btn_h_notifs.clicked.connect(lambda: self._on_open_full_tab("notifications"))

        top.addWidget(self.h_weather_box)
        top.addStretch()
        top.addWidget(self.btn_h_notifs)
        rl.addLayout(top)

        self.btn_h_event = QPushButton("Sin tareas pendientes")
        self.btn_h_event.setObjectName("HomeTaskPill")
        self.btn_h_event.setFixedHeight(30)
        self.btn_h_event.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_h_event.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.btn_h_event.clicked.connect(lambda: self.switch_subtab("todos"))
        rl.addWidget(self.btn_h_event)

        # Chip compacto de portapapeles reciente en vista con música (5 min)
        self.h_clip_row = QWidget()
        self.h_clip_row.setVisible(False)
        hcl = QHBoxLayout(self.h_clip_row)
        hcl.setContentsMargins(0, 0, 0, 0)
        hcl.setSpacing(4)
        self.btn_h_clip = QPushButton("Clip")
        self.btn_h_clip.setObjectName("MiniActionChip")
        self.btn_h_clip.setFixedHeight(20)
        self.btn_h_clip.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.btn_h_clip.clicked.connect(self._handle_copy_recent_clip)
        self.btn_h_clip_x = QPushButton("×")
        self.btn_h_clip_x.setObjectName("TopIconBtn")
        self.btn_h_clip_x.setFixedSize(18, 18)
        self.btn_h_clip_x.clicked.connect(self._handle_dismiss_recent_clip)
        hcl.addWidget(self.btn_h_clip, 1)
        hcl.addWidget(self.btn_h_clip_x)
        rl.addWidget(self.h_clip_row)

        rl.addStretch()
        hm.addWidget(right_pane, 11)
        self.home_stack.addWidget(w_music)

        # ── Vista 1: Sin música (mismo lenguaje minimalista sin cajas encajonadas) ──
        w_idle = QWidget()
        hi = QHBoxLayout(w_idle)
        hi.setContentsMargins(4, 2, 2, 2)
        hi.setSpacing(12)

        c_pane = QWidget()
        cl = QVBoxLayout(c_pane)
        cl.setContentsMargins(2, 4, 4, 4)
        cl.setSpacing(4)

        top_i = QHBoxLayout()
        self.i_clock = QLabel(datetime.now().strftime("%H:%M"))
        self.i_clock.setObjectName("HomeIdleClock")
        self.i_w_icon = QLabel()
        self.i_w_icon.setFixedSize(20, 20)
        self.i_w_temp = QLabel("--°")
        self.i_w_temp.setObjectName("HomeIdleTemp")
        top_i.addWidget(self.i_clock)
        top_i.addStretch()
        top_i.addWidget(self.i_w_icon)
        top_i.addWidget(self.i_w_temp)
        cl.addLayout(top_i)

        self.i_tasks_lbl = QLabel("0 tareas pendientes")
        self.i_tasks_lbl.setObjectName("HomeSongArtist")

        idle_mid = QHBoxLayout()
        idle_mid.setContentsMargins(0, 0, 0, 0)
        idle_mid.setSpacing(8)
        self.mascot = MascotWidget(next(iter(THEMES.values())), size=48, robot_name=self._robot_name, parent=c_pane)
        self.mascot.clicked.connect(self._on_mascot_clicked)
        idle_mid.addWidget(self.mascot)
        idle_mid.addWidget(self.i_tasks_lbl, 1)
        cl.addLayout(idle_mid)

        # Banner efímero de Portapapeles Reciente en Inicio minimalista (5 min)
        self.i_clip_bar = QFrame()
        self.i_clip_bar.setObjectName("HomeClipBar")
        self.i_clip_bar.setFixedHeight(26)
        self.i_clip_bar.setVisible(False)
        icl = QHBoxLayout(self.i_clip_bar)
        icl.setContentsMargins(8, 2, 5, 2)
        icl.setSpacing(4)
        self.btn_i_clip = QPushButton("Copiado recientemente")
        self.btn_i_clip.setObjectName("MiniClipLink")
        self.btn_i_clip.setFixedHeight(20)
        self.btn_i_clip.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.btn_i_clip.clicked.connect(self._handle_copy_recent_clip)
        self.btn_i_clip_shelf = QPushButton("+Est")
        self.btn_i_clip_shelf.setObjectName("MiniActionChip")
        self.btn_i_clip_shelf.setFixedHeight(20)
        self.btn_i_clip_shelf.setToolTip("Guardar en Estante")
        self.btn_i_clip_shelf.clicked.connect(self._handle_clip_to_shelf)
        self.btn_i_clip_x = QPushButton("×")
        self.btn_i_clip_x.setObjectName("TileCloseBtn")
        self.btn_i_clip_x.setFixedSize(18, 18)
        self.btn_i_clip_x.setToolTip("Quitar de Inicio (permanece en Portapapeles)")
        self.btn_i_clip_x.clicked.connect(self._handle_dismiss_recent_clip)
        icl.addWidget(self.btn_i_clip, 1)
        icl.addWidget(self.btn_i_clip_shelf)
        icl.addWidget(self.btn_i_clip_x)
        cl.addWidget(self.i_clip_bar)
        hi.addWidget(c_pane, 17)

        hi.addWidget(self._make_home_divider())

        self.a_card = QWidget()
        al = QVBoxLayout(self.a_card)
        al.setContentsMargins(4, 4, 2, 4)
        al.setSpacing(8)
        al.addStretch()

        self.b_gem = QPushButton("Gemini")
        self.b_gem.setObjectName("HomePrimaryPill")
        self.b_gem.setFixedHeight(32)
        self.b_gem.setCursor(Qt.CursorShape.PointingHandCursor)
        self.b_gem.clicked.connect(on_gem)

        row_b = QHBoxLayout()
        row_b.setSpacing(8)
        self.btn_i_pomo = QPushButton("25:00")
        self.btn_i_pomo.setObjectName("HomePillBtn")
        self.btn_i_pomo.setFixedHeight(30)
        self.btn_i_pomo.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_i_pomo.clicked.connect(self.pomo.toggle_start_pause)

        self.b_snip_idle = QPushButton("Captura")
        self.b_snip_idle.setObjectName("HomePillBtn")
        self.b_snip_idle.setFixedHeight(30)
        self.b_snip_idle.setCursor(Qt.CursorShape.PointingHandCursor)
        if self._on_snip_region is not None:
            self.b_snip_idle.clicked.connect(self._on_snip_region)
        else:
            self.b_snip_idle.clicked.connect(lambda: self._on_open_full_tab("clipboard"))
        row_b.addWidget(self.btn_i_pomo, 1)
        row_b.addWidget(self.b_snip_idle, 1)

        al.addWidget(self.b_gem)
        al.addLayout(row_b)
        al.addStretch()
        hi.addWidget(self.a_card, 11)
        self.home_stack.addWidget(w_idle)
        self.home_stack.setCurrentIndex(1)

        self._sub_indices["home"] = self.stack.addWidget(self.home_stack)

    def _build_music_page(self, on_play, on_prev, on_next) -> None:
        """Vista Música compacta sin bordes ni franjas, integrada sobre el fondo raíz con aura difusa."""
        wrap = QWidget()
        wrap.setAutoFillBackground(False)
        wrap.setStyleSheet("background: transparent; border: none;")
        hl = QHBoxLayout(wrap)
        hl.setContentsMargins(2, 2, 6, 2)
        hl.setSpacing(14)

        self.m_cover = _AuraCoverWidget(cover_size=88, glow_pad=10, radius=13)
        if self._on_focus_media_app is not None:
            self.m_cover.setCursor(Qt.CursorShape.PointingHandCursor)
            self.m_cover.setToolTip("Clic para enfocar app de música")
            self.m_cover.installEventFilter(self)
        hl.addWidget(self.m_cover, 0, Qt.AlignmentFlag.AlignVCenter)

        col = QVBoxLayout()
        col.setContentsMargins(0, 4, 0, 4)
        col.setSpacing(2)
        col.addStretch()
        self.m_title = ElidedLabel("Sin reproducción")
        self.m_title.setObjectName("HomeSongTitle")
        self.m_title.setAutoFillBackground(False)
        self.m_title.setStyleSheet("background: transparent; border: none;")
        self.m_artist = ElidedLabel("Spotify / Navegador")
        self.m_artist.setObjectName("HomeSongArtist")
        self.m_artist.setAutoFillBackground(False)
        self.m_artist.setStyleSheet("background: transparent; border: none;")
        col.addWidget(self.m_title)
        col.addWidget(self.m_artist)
        col.addSpacing(8)

        self.m_slider = QSlider(Qt.Orientation.Horizontal)
        self.m_slider.setObjectName("HomeProgressSlider")
        self.m_slider.setRange(0, 1000)
        self.m_slider.setFixedHeight(14)
        self.m_slider.setCursor(Qt.CursorShape.PointingHandCursor)
        self.m_slider.sliderPressed.connect(lambda: setattr(self, "_seeking", True))
        self.m_slider.sliderReleased.connect(self._on_music_seek_released)
        col.addWidget(self.m_slider)
        col.addSpacing(4)

        ctrl = QHBoxLayout()
        ctrl.setSpacing(10)
        self.m_pos = QLabel("0:00")
        self.m_pos.setObjectName("Muted")
        self.m_prev = QPushButton()
        self.m_prev.setObjectName("HomeMediaIconBtn")
        self.m_prev.setFixedSize(28, 28)
        self.m_prev.setCursor(Qt.CursorShape.PointingHandCursor)
        self.m_prev.clicked.connect(on_prev)
        self.m_play = QPushButton()
        self.m_play.setObjectName("HomePlayBtnLarge")
        self.m_play.setFixedSize(36, 36)
        self.m_play.setCursor(Qt.CursorShape.PointingHandCursor)
        self.m_play.clicked.connect(on_play)
        self.m_next = QPushButton()
        self.m_next.setObjectName("HomeMediaIconBtn")
        self.m_next.setFixedSize(28, 28)
        self.m_next.setCursor(Qt.CursorShape.PointingHandCursor)
        self.m_next.clicked.connect(on_next)
        self.m_dur = QLabel("0:00")
        self.m_dur.setObjectName("Muted")

        ctrl.addWidget(self.m_pos)
        ctrl.addStretch()
        ctrl.addWidget(self.m_prev)
        ctrl.addWidget(self.m_play)
        ctrl.addWidget(self.m_next)
        ctrl.addStretch()
        ctrl.addWidget(self.m_dur)
        col.addLayout(ctrl)
        col.addStretch()

        hl.addLayout(col, 1)
        self._sub_indices["music"] = self.stack.addWidget(wrap)

    def _build_todos_page(self) -> None:
        w = QWidget()
        w.setStyleSheet("background: transparent;")
        vl = QVBoxLayout(w)
        vl.setContentsMargins(2, 2, 2, 0)
        vl.setSpacing(6)

        input_bar = QFrame()
        input_bar.setObjectName("UnifiedInput")
        input_bar.setFixedHeight(36)
        add_row = QHBoxLayout(input_bar)
        add_row.setContentsMargins(12, 4, 5, 4)
        add_row.setSpacing(6)

        self.t_in = QLineEdit()
        self.t_in.setObjectName("InlineField")
        self.t_in.setPlaceholderText("Nueva tarea...")
        self.t_in.returnPressed.connect(self._add_todo)

        self.t_btn_add = QPushButton()
        self.t_btn_add.setObjectName("MiniPlusBtn")
        self.t_btn_add.setFixedSize(26, 26)
        self.t_btn_add.setCursor(Qt.CursorShape.PointingHandCursor)
        self.t_btn_add.setToolTip("Agregar tarea")
        self.t_btn_add.clicked.connect(self._add_todo)

        add_row.addWidget(self.t_in, 1)
        add_row.addWidget(self.t_btn_add)
        vl.addWidget(input_bar)

        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.t_cont = QWidget()
        self.t_cont.setStyleSheet("background: transparent;")
        self.t_lay = QVBoxLayout(self.t_cont)
        self.t_lay.setContentsMargins(2, 0, 6, 4)
        self.t_lay.setSpacing(0)
        self.t_lay.addStretch()
        sc.setWidget(self.t_cont)
        vl.addWidget(sc, 1)
        self._sub_indices["todos"] = self.stack.addWidget(w)

    def _build_shelf_page(self) -> None:
        """Vista minimalista estilo accesos directos de escritorio con overlay de spotlight y onda al soltar."""
        self.drop_overlay = _MinimalDropOverlay()
        self.shelf_page = _ShelfPageContainer(self.drop_overlay)
        self.drop_overlay.setParent(self.shelf_page)

        lv = QVBoxLayout(self.shelf_page)
        lv.setContentsMargins(0, 0, 0, 0)
        lv.setSpacing(4)

        hdr = QHBoxLayout()
        hdr.setSpacing(6)
        self.s_hdr_lbl = QLabel("Estante rápido • Arrastra hacia fuera")
        self.s_hdr_lbl.setObjectName("Muted")
        hdr.addWidget(self.s_hdr_lbl, 1)

        btn_full_shelf = QPushButton("Completo")
        btn_full_shelf.setObjectName("MiniActionChip")
        btn_full_shelf.setFixedHeight(20)
        btn_full_shelf.clicked.connect(lambda: self._on_open_full_tab("shelf"))
        btn_clear_shelf = QPushButton("Vaciar")
        btn_clear_shelf.setObjectName("MiniActionChip")
        btn_clear_shelf.setFixedHeight(20)
        btn_clear_shelf.clicked.connect(self._clear_shelf)
        hdr.addWidget(btn_full_shelf)
        hdr.addWidget(btn_clear_shelf)
        lv.addLayout(hdr)

        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.s_cont = QWidget()
        self.s_lay = QHBoxLayout(self.s_cont)
        self.s_lay.setContentsMargins(2, 0, 2, 2)
        self.s_lay.setSpacing(6)
        self.s_lay.addStretch()
        sc.setWidget(self.s_cont)
        lv.addWidget(sc, 1)

        self.drop_overlay.raise_()
        self._sub_indices["shelf"] = self.stack.addWidget(self.shelf_page)

    def _clear_shelf(self) -> None:
        if self.shelf is not None:
            self.shelf.clear_all()
        self.refresh_shelf()

    def visible_subtabs(self) -> tuple[str, ...]:
        has_items = bool(self.shelf is not None and self.shelf.items)
        if self._shelf_enabled and (has_items or self._drag_active or self._current_subtab == "shelf"):
            return self.SUBTABS
        return ("home", "music", "todos")

    def set_robot_name(self, name: str) -> None:
        clean = (name or "").strip()[:24] or "Ailo"
        self._robot_name = clean
        self.mascot.set_name(clean)

    def set_aura_colors(self, primary: QColor, secondary: Optional[QColor] = None) -> None:
        if primary.isValid():
            self._aura_primary = QColor(primary)
        if secondary is not None and secondary.isValid():
            self._aura_secondary = QColor(secondary)
        is_dark = self._theme.is_dark if self._theme is not None else True
        self.h_cover.set_aura_colors(self._aura_primary, self._aura_secondary, is_dark=is_dark)
        if hasattr(self, 'm_cover') and isinstance(self.m_cover, _AuraCoverWidget):
            self.m_cover.set_aura_colors(self._aura_primary, self._aura_secondary, is_dark=is_dark)

    def _on_mascot_clicked(self) -> None:
        if self._on_toast is not None:
            self._on_toast(self._robot_name, "¡Listo para ayudarte!")

    def set_modules_state(self, gemini: bool, pomodoro: bool, shelf: bool, weather: bool) -> None:
        self._gemini_enabled = bool(gemini)
        self._pomodoro_enabled = bool(pomodoro)
        self._shelf_enabled = bool(shelf)
        self._weather_enabled = bool(weather)

        self.h_weather_box.setVisible(self._weather_enabled)
        self.h_w_icon.setVisible(self._weather_enabled)
        self.h_w_temp.setVisible(self._weather_enabled)
        self.i_w_icon.setVisible(self._weather_enabled)
        self.i_w_temp.setVisible(self._weather_enabled)

        self.btn_i_pomo.setVisible(self._pomodoro_enabled)
        self.b_gem.setVisible(self._gemini_enabled)
        self.btn_gem.setVisible(self._gemini_enabled)
        self.btn_i_clip_shelf.setVisible(self._shelf_enabled)

        if not self._shelf_enabled and self._current_subtab == "shelf":
            self.switch_subtab("home", animate=False)
        self._update_shelf_nav_visibility()

    def set_drag_pos(self, pos: QPointF) -> None:
        self.drop_overlay.set_drag_pos(pos)

    def set_drag_active(self, active: bool) -> None:
        self._drag_active = bool(active)
        self._update_shelf_nav_visibility()
        self.drop_overlay.setGeometry(self.shelf_page.rect())
        self.drop_overlay.raise_()
        self.drop_overlay.set_drag_active(self._drag_active)

    def trigger_drop_burst(self, pos: Optional[QPointF] = None) -> None:
        self._drag_active = False
        self.refresh_shelf()
        self.drop_overlay.setGeometry(self.shelf_page.rect())
        self.drop_overlay.raise_()
        self.drop_overlay.trigger_drop_burst(pos)

    def _update_shelf_nav_visibility(self) -> None:
        count = len(self.shelf.items) if self.shelf is not None else 0
        show = bool(
            self._shelf_enabled and (count > 0 or self._drag_active or self._current_subtab == "shelf")
        )
        btn = self._nav_btns.get("shelf")
        if btn is not None:
            btn.setText(f"Estante · {count}" if count > 0 else "Estante")
            btn.setVisible(show)
        QTimer.singleShot(0, self.nav_capsule.sync_to_active)

    def refresh_shelf(self) -> None:
        while self.s_lay.count() > 1:
            it = self.s_lay.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

        items = self.shelf.items if self.shelf is not None else []
        self._update_shelf_nav_visibility()
        self.s_hdr_lbl.setText(
            f"{len(items)} archivo(s) • Arrastra o doble clic para abrir"
            if items
            else "Arrastra archivos aquí"
        )
        if not items:
            lbl = QLabel("Arrastra archivos o imágenes aquí para tenerlos a mano.")
            lbl.setObjectName("Muted")
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.s_lay.insertWidget(0, lbl, 1)
            return

        icon_col = self._theme.text_secondary if self._theme else "#C2C7D6"
        for idx, item in enumerate(items):
            tile = _DesktopShelfTile(
                item=item,
                on_drag_state=self._on_drag_state,
                on_open_file=self._open_shelf_file,
                on_remove=self._remove_shelf_item,
                on_open_full=lambda: self._on_open_full_tab("shelf"),
                on_clear_all=self._clear_shelf,
                icon_color=icon_col,
            )
            self.s_lay.insertWidget(idx, tile)
        self.drop_overlay.raise_()

    def _remove_shelf_item(self, item_id: str) -> None:
        if self.shelf is not None:
            self.shelf.remove_item(item_id)
        self.refresh_shelf()

    @staticmethod
    def _open_shelf_file(path: str) -> None:
        try:
            os.startfile(path)
        except Exception:
            pass

    def _handle_copy_recent_clip(self) -> None:
        if self._on_copy_recent_clip is not None:
            self._on_copy_recent_clip()

    def _handle_dismiss_recent_clip(self) -> None:
        if self._on_dismiss_recent_clip is not None:
            self._on_dismiss_recent_clip()

    def _handle_clip_to_shelf(self) -> None:
        if self._on_clip_to_shelf is not None:
            self._on_clip_to_shelf()

    def set_recent_clip(self, clip: Optional[dict], animate: bool = True) -> None:
        """Muestra u oculta el último elemento copiado (efímero 5 min) en Inicio minimalista."""
        self._recent_clip = dict(clip) if clip else None
        if not clip:
            self.i_clip_bar.setVisible(False)
            self.h_clip_row.setVisible(False)
            return

        kind = clip.get("item_type", "text")
        if kind == "image":
            preview = str(clip.get("content_text") or "Imagen copiada")
        else:
            one_line = " ".join(str(clip.get("content_text") or "").split())
            preview = one_line if len(one_line) <= 28 else (one_line[:25].rstrip() + "…")

        full_i = f"Clip: {preview}"
        w_i = max(80, (self.btn_i_clip.width() or 160) - 14)
        self.btn_i_clip.setText(self.btn_i_clip.fontMetrics().elidedText(full_i, Qt.TextElideMode.ElideRight, w_i))
        self.btn_i_clip.setToolTip(full_i)
        full_h = f"Clip: {preview}"
        w_h = max(60, (self.btn_h_clip.width() or 126) - 18)
        self.btn_h_clip.setText(self.btn_h_clip.fontMetrics().elidedText(full_h, Qt.TextElideMode.ElideRight, w_h))
        self.btn_h_clip.setToolTip(full_h)
        self.i_clip_bar.setVisible(True)
        self.h_clip_row.setVisible(True)
        if animate and self.isVisible() and self._current_subtab == "home":
            target = self.i_clip_bar if self.home_stack.currentIndex() == 1 else self.h_clip_row
            fade_widget(self, target, 0.0, 1.0, 180)

    def switch_subtab(self, tid: str, animate: bool = True) -> None:
        if tid not in self._sub_indices:
            return
        changed = self._current_subtab != tid
        self._current_subtab = tid
        self.stack.setCurrentIndex(self._sub_indices[tid])
        for k, btn in self._nav_btns.items():
            btn.setProperty("active", k == tid)
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        if tid == "todos":
            self.refresh_todos()
        elif tid == "shelf":
            self.refresh_shelf()
        self._update_shelf_nav_visibility()
        self.nav_capsule.set_active_button(self._nav_btns.get(tid), animate=animate)
        if animate and changed and self.isVisible():
            if self._tab_fade_anim is not None:
                try:
                    self._tab_fade_anim.stop()
                except RuntimeError:
                    pass
            w = self.stack.currentWidget()
            if w is not None:
                self._tab_fade_anim = fade_widget(self, w, 0.25, 1.0, 125)

    def eventFilter(self, obj, event) -> bool:
        if (
            self._on_focus_media_app is not None
            and event.type() == QEvent.Type.MouseButtonPress
            and event.button() == Qt.MouseButton.LeftButton
            and obj in (getattr(self, "h_cover", None), getattr(self, "m_cover", None))
        ):
            self._on_focus_media_app()
            return True
        if (
            event.type() == QEvent.Type.MouseButtonPress
            and event.button() == Qt.MouseButton.LeftButton
            and obj in (getattr(self, "h_title", None), getattr(self, "h_artist", None))
        ):
            self.switch_subtab("music")
            return True
        if (
            event.type() == QEvent.Type.MouseButtonPress
            and event.button() == Qt.MouseButton.LeftButton
            and obj is getattr(self, "h_weather_box", None)
        ):
            self._on_open_full_tab("weather")
            return True
        return super().eventFilter(obj, event)

    def current_subtab(self) -> str:
        return self._current_subtab

    def step_subtab(self, delta: int) -> None:
        tabs = self.visible_subtabs()
        idx = tabs.index(self._current_subtab) if self._current_subtab in tabs else 0
        nxt = tabs[(idx + delta) % len(tabs)]
        self.switch_subtab(nxt)

    @staticmethod
    def minimal_qss_overrides(theme: ThemeSpec, font_scale: float = 1.0) -> str:
        """Estilos minimalistas limpios para la barra superior con punto activo y la vista Inicio sin cajas."""
        is_dark = theme.is_dark
        nav_inactive = "rgba(255, 255, 255, 138)" if is_dark else "rgba(20, 24, 33, 140)"
        nav_active = "#FFFFFF" if is_dark else "#141821"
        divider_col = "rgba(255, 255, 255, 22)" if is_dark else "rgba(20, 24, 33, 24)"
        pill_bg = "rgba(255, 255, 255, 11)" if is_dark else "rgba(20, 24, 33, 12)"
        pill_hover = "rgba(255, 255, 255, 22)" if is_dark else "rgba(20, 24, 33, 22)"
        play_bg = "#FFFFFF" if is_dark else "#141821"
        play_hover = "#E8ECF4" if is_dark else "#242B3A"
        play_fg = "#090A0E" if is_dark else "#FFFFFF"
        slider_track = "rgba(255, 255, 255, 42)" if is_dark else "rgba(20, 24, 33, 40)"
        slider_fill = "#FFFFFF" if is_dark else "#141821"
        slider_knob = "#E5E9F0" if is_dark else "#141821"
        artist_col = "rgba(255, 255, 255, 145)" if is_dark else theme.text_muted
        task_txt = "rgba(255, 255, 255, 195)" if is_dark else theme.text_secondary

        return f"""
        QFrame#NavCapsule {{
            background-color: transparent;
            border: none;
            border-radius: 0px;
        }}
        QPushButton#NavBtn {{
            background-color: transparent;
            border: none;
            border-radius: 12px;
            padding: {'2px 10px 3px 10px' if theme.is_translucent else '1px 3px 7px 3px'};
            font-size: 13px;
            font-weight: 500;
            color: {nav_inactive};
        }}
        QPushButton#NavBtn:hover {{
            background-color: transparent;
            color: {nav_active};
        }}
        QPushButton#NavBtn[active="true"] {{
            background-color: transparent;
            border: none;
            font-weight: 600;
            color: {nav_active};
        }}
        QPushButton#TopIconBtn {{
            background-color: transparent;
            border: none;
            border-radius: 13px;
            padding: 0px;
        }}
        QPushButton#TopIconBtn:hover {{
            background-color: {pill_bg};
        }}
        QFrame#HomeDivider {{
            background-color: {divider_col};
            border: none;
        }}
        QLabel#HomeSongTitle {{
            font-size: 16px;
            font-weight: 700;
            color: {nav_active};
        }}
        QLabel#HomeSongArtist {{
            font-size: 13px;
            font-weight: 400;
            color: {artist_col};
        }}
        QLabel#HomeWeatherTemp {{
            font-size: 24px;
            font-weight: 400;
            color: {nav_active};
        }}
        QLabel#HomeIdleClock {{
            font-size: 26px;
            font-weight: 700;
            color: {nav_active};
        }}
        QLabel#HomeIdleTemp {{
            font-size: 18px;
            font-weight: 500;
            color: {nav_active};
        }}
        QSlider#HomeProgressSlider::groove:horizontal {{
            height: 2px;
            border-radius: 1px;
            background: {slider_track};
        }}
        QSlider#HomeProgressSlider::sub-page:horizontal {{
            height: 2px;
            border-radius: 1px;
            background: {slider_fill};
        }}
        QSlider#HomeProgressSlider::handle:horizontal {{
            width: 8px;
            height: 8px;
            margin: -3px 0;
            border-radius: 4px;
            background: {slider_knob};
            border: none;
        }}
        QPushButton#HomeMediaIconBtn {{
            background-color: transparent;
            border: none;
            border-radius: 13px;
            padding: 0px;
        }}
        QPushButton#HomeMediaIconBtn:hover {{
            background-color: {pill_bg};
        }}
        QPushButton#HomePlayBtn {{
            background-color: {play_bg};
            color: {play_fg};
            border: none;
            border-radius: 17px;
            padding: 0px;
        }}
        QPushButton#HomePlayBtn:hover {{
            background-color: {play_hover};
        }}
        QPushButton#HomePlayBtnLarge {{
            background-color: {play_bg};
            color: {play_fg};
            border: none;
            border-radius: 18px;
            padding: 0px;
        }}
        QPushButton#HomePlayBtnLarge:hover {{
            background-color: {play_hover};
        }}
        QPushButton#MiniPlusBtn {{
            background-color: {play_bg};
            color: {play_fg};
            border: none;
            border-radius: 13px;
            padding: 0px;
        }}
        QPushButton#MiniPlusBtn:hover {{
            background-color: {play_hover};
        }}
        QPushButton#HomePillBtn {{
            background-color: {'rgba(255, 255, 255, 18)' if is_dark else 'rgba(20, 24, 33, 12)'};
            border: none;
            border-radius: 14px;
            padding: 2px 11px;
            font-size: 12px;
            font-weight: 500;
            color: {nav_active};
        }}
        QPushButton#HomePillBtn:hover {{
            background-color: {pill_hover};
        }}
        QPushButton#HomeTaskPill {{
            background-color: {'rgba(255, 255, 255, 16)' if is_dark else 'rgba(20, 24, 33, 12)'};
            border: none;
            border-radius: 15px;
            padding: 2px 12px;
            font-size: 12px;
            font-weight: 400;
            text-align: left;
            color: {task_txt};
        }}
        QPushButton#HomeTaskPill:hover {{
            background-color: {pill_hover};
            color: {nav_active};
        }}
        QPushButton#HomePrimaryPill {{
            background-color: {play_bg};
            color: {play_fg};
            border: none;
            border-radius: 16px;
            padding: 4px 12px;
            font-size: 12px;
            font-weight: 700;
        }}
        QPushButton#HomePrimaryPill:hover {{
            background-color: {play_hover};
        }}
        QFrame#HomeClipBar {{
            background-color: {'rgba(255, 255, 255, 16)' if is_dark else 'rgba(20, 24, 33, 12)'};
            border: none;
            border-radius: 13px;
        }}
        QFrame#Card {{
            border-radius: 14px;
        }}
        QFrame#CardAlt {{
            border-radius: 10px;
        }}
        QPushButton#ChipBtn {{
            border-radius: 9px;
            padding: 2px 7px;
            font-size: 11px;
        }}
        QPushButton#MiniActionChip {{
            background-color: {'rgba(255, 255, 255, 16)' if is_dark else 'rgba(20, 24, 33, 12)'};
            border: none;
            border-radius: 10px;
            text-align: left;
            padding: 1px 7px;
            font-size: 10px;
            font-weight: 600;
            color: {theme.text_secondary};
        }}
        QPushButton#MiniActionChip:hover {{
            background-color: {pill_hover};
            border-color: {theme.accent};
            color: {theme.text_primary};
        }}
        QPushButton#MiniClipLink {{
            background-color: transparent;
            border: 1px solid transparent;
            border-radius: 7px;
            padding: 1px 4px;
            font-size: 11px;
            font-weight: 500;
            text-align: left;
            color: {theme.text_primary};
        }}
        QPushButton#MiniClipLink:hover {{
            background-color: {pill_hover};
        }}
        QFrame#DesktopTile {{
            background-color: {'rgba(255, 255, 255, 12)' if is_dark else theme.surface_alt};
            border: none;
            border-radius: 12px;
        }}
        QFrame#DesktopTile:hover {{
            background-color: {theme.surface_hover};
            border-color: {theme.accent};
        }}
        QLabel#TileCaption {{
            font-size: 10px;
            font-weight: 600;
            color: {theme.text_primary};
        }}
        QPushButton#TileCloseBtn {{
            background-color: {'rgba(255, 255, 255, 22)' if is_dark else 'rgba(20, 24, 33, 18)'};
            border: none;
            border-radius: 8px;
            padding: 0px;
            font-size: 11px;
            font-weight: 700;
            color: {theme.text_secondary};
        }}
        QPushButton#TileCloseBtn:hover {{
            background-color: {theme.accent};
            border-color: {theme.accent};
            color: {accent_foreground_color(theme)};
        }}
        """

    def apply_theme(self, theme: ThemeSpec, pinned: bool = False, font_scale: float = 1.0) -> None:
        self._theme = theme
        self.setStyleSheet(
            build_stylesheet(theme, font_scale) + "\n" + self.minimal_qss_overrides(theme, font_scale)
        )
        on_acc = accent_foreground_color(theme)
        top_ico_col = "#D4D8E0" if theme.is_dark else "#4B5563"
        play_ico_col = "#0A0A0D" if theme.is_dark else "#FFFFFF"
        media_ico_col = "#F5F5F7" if theme.is_dark else "#141821"
        bell_col = "#E8ECF2" if theme.is_dark else "#1F2937"

        self.drop_overlay.set_accent(theme.accent)
        self.btn_gem.setIcon(get_icon("gemini", 14, top_ico_col))
        self.btn_orb.setIcon(get_icon("target", 14, top_ico_col))
        self.btn_cfg.setIcon(get_icon("gear", 14, top_ico_col))
        self.btn_full.setIcon(get_icon("expand_out", 14, top_ico_col))
        self.btn_h_notifs.setIcon(get_icon("bell", 13, bell_col))

        self.h_prev.setIcon(get_icon("prev", 14, media_ico_col))
        self.h_next.setIcon(get_icon("next", 14, media_ico_col))
        self.h_play.setIcon(get_icon("play", 15, play_ico_col))

        self.m_prev.setIcon(get_icon("prev", 15, media_ico_col))
        self.m_next.setIcon(get_icon("next", 15, media_ico_col))
        self.m_play.setIcon(get_icon("play", 16, on_acc))
        if hasattr(self, "t_btn_add"):
            self.t_btn_add.setIcon(get_icon("plus", 14, play_ico_col))

        if not theme.is_album_aura:
            acc_col = QColor(theme.accent)
            self.h_cover.set_aura_colors(acc_col, acc_col.darker(135), is_dark=theme.is_dark)
            self.m_cover.set_aura_colors(acc_col, acc_col.darker(135), is_dark=theme.is_dark)
        else:
            self.h_cover.set_aura_colors(self._aura_primary, self._aura_secondary, is_dark=theme.is_dark)
            self.m_cover.set_aura_colors(self._aura_primary, self._aura_secondary, is_dark=theme.is_dark)

        dot_col = "#FFFFFF" if theme.is_dark else "#141821"
        self.nav_capsule.set_indicator_style("pill" if theme.is_translucent else "dot")
        self.nav_capsule.set_colors(theme.accent, is_dark=theme.is_dark, radius=12.0, dot_color=dot_col)
        self.mascot.set_theme(theme)
        for b in self._nav_btns.values():
            b.style().unpolish(b)
            b.style().polish(b)
        self.refresh_todos()
        self.refresh_shelf()
        QTimer.singleShot(0, self.nav_capsule.sync_to_active)

    def update_media(self, snap: MediaSnapshot, artwork: Optional[QImage], _lyric: str, theme: ThemeSpec) -> None:
        self._theme = theme
        has_media = snap.source != "none"
        self.mascot.set_playing(bool(has_media and snap.is_playing), theme.accent)
        self.home_stack.setCurrentIndex(0 if has_media else 1)
        self.i_clock.setText(datetime.now().strftime("%H:%M"))

        on_acc = accent_foreground_color(theme)
        play_ico_col = "#090A0E" if theme.is_dark else "#FFFFFF"

        self.h_title.setText(snap.title[:22] + ("…" if len(snap.title) > 22 else ""))
        self.h_artist.setText((snap.artist or snap.app_name or "Música")[:24])
        self.m_title.setText(snap.title)
        self.m_artist.setText(snap.artist or snap.app_name or "Música")

        ico_name = "pause" if snap.is_playing else "play"
        self.h_play.setIcon(get_icon(ico_name, 15, play_ico_col))
        self.m_play.setIcon(get_icon(ico_name, 15, on_acc))

        if theme.is_album_aura:
            self.h_cover.set_aura_colors(self._aura_primary, self._aura_secondary, is_dark=theme.is_dark)
            self.m_cover.set_aura_colors(self._aura_primary, self._aura_secondary, is_dark=theme.is_dark)
        else:
            acc = QColor(theme.accent)
            self.h_cover.set_aura_colors(acc, acc.darker(135), is_dark=theme.is_dark)
            self.m_cover.set_aura_colors(acc, acc.darker(135), is_dark=theme.is_dark)

        key = artwork.cacheKey() if (artwork is not None and not artwork.isNull()) else None
        if key != self._last_art_key or (key is None and self._current_art is not None):
            self._last_art_key = key
            self._current_art = artwork
            if artwork is not None and not artwork.isNull():
                self.h_cover.setPixmap(_round_mini_cover(artwork, 80, 12))
                self.m_cover.setPixmap(_round_mini_cover(artwork, 88, 13))
            else:
                self.h_cover.setPixmap(None)
                self.m_cover.setPixmap(None)

    def update_position(self, pos_ms: int, dur_ms: int) -> None:
        self._duration_ms = max(0, dur_ms)
        pm, ps = divmod(max(0, pos_ms // 1000), 60)
        dm, ds = divmod(max(0, dur_ms // 1000), 60)
        self.m_pos.setText(f"{pm}:{ps:02d}")
        self.m_dur.setText(f"{dm}:{ds:02d}")
        if dur_ms > 0:
            val = max(0, min(1000, int((pos_ms / dur_ms) * 1000)))
            if not self._seeking:
                self.m_slider.setValue(val)
            if not self._h_seeking:
                self.h_slider.setValue(val)
        else:
            if not self._seeking:
                self.m_slider.setValue(0)
            if not self._h_seeking:
                self.h_slider.setValue(0)

    def _on_home_seek_released(self) -> None:
        self._h_seeking = False
        if self._duration_ms > 0:
            self._on_seek(int((self.h_slider.value() / 1000.0) * self._duration_ms))

    def _on_music_seek_released(self) -> None:
        self._seeking = False
        if self._duration_ms > 0:
            self._on_seek(int((self.m_slider.value() / 1000.0) * self._duration_ms))

    def update_weather(self, weather: dict, theme: ThemeSpec) -> None:
        if not weather or weather.get("error"):
            self.h_w_temp.setText("--°")
            self.i_w_temp.setText("--°")
            return
        t_txt = f"{weather.get('temp', '--')}°"
        self.h_w_temp.setText(t_txt)
        self.i_w_temp.setText(t_txt)
        ico = wmo_to_icon_name(int(weather.get("code", 0)), bool(weather.get("is_day", True)))
        ico_col = "#FFFFFF" if theme.is_dark else theme.text_primary
        self.h_w_icon.setPixmap(get_icon(ico, 21, ico_col).pixmap(21, 21))
        self.i_w_icon.setPixmap(get_icon(ico, 19, ico_col).pixmap(19, 19))

    def update_notifications_count(self, unread: int) -> None:
        self.btn_h_notifs.setText(f" {unread}")

    def update_pomodoro(self, rem_sec: int, _is_running: bool) -> None:
        m, s = divmod(max(0, rem_sec), 60)
        self.btn_i_pomo.setText(f"{m:02d}:{s:02d}")

    def update_todos_summary(self) -> None:
        done, total = self.storage.todo_counts()
        pending = max(0, total - done)
        lbl = f"{pending} tarea{'s' if pending != 1 else ''} pendiente{'s' if pending != 1 else ''}"
        self.i_tasks_lbl.setText(lbl)

        pending_rows = self.storage.list_todos("pending")
        if pending_rows:
            first_title = " ".join(str(pending_rows[0].get("title") or "").split())
            if len(first_title) > 16:
                first_title = first_title[:15].rstrip() + "…"
            self.btn_h_event.setText(f"{pending} tarea{'s' if pending != 1 else ''} • {first_title}")
            self.btn_h_event.setToolTip(f"{lbl}: {pending_rows[0].get('title', '')}")
        else:
            self.btn_h_event.setText("Sin tareas pendientes")
            self.btn_h_event.setToolTip("Abrir lista de tareas")

    def _add_todo(self) -> None:
        txt = self.t_in.text().strip()
        if not txt:
            return
        self.storage.add_todo(txt, "media")
        self.t_in.clear()
        self.refresh_todos()
        self._on_changed_todos()

    def refresh_todos(self) -> None:
        while self.t_lay.count() > 1:
            it = self.t_lay.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        rows = self.storage.list_todos("all")[:10]
        if not rows:
            lbl = QLabel("Sin actividades pendientes.")
            lbl.setObjectName("Muted")
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.t_lay.insertWidget(0, lbl)
            return
        is_dark = self._theme.is_dark if self._theme else True
        del_c = "rgba(255, 255, 255, 118)" if is_dark else "#6E778B"
        ins = 0
        for idx, r in enumerate(rows):
            if idx > 0:
                sep = make_hairline_sep()
                self.t_lay.insertWidget(ins, sep)
                ins += 1
            row = QFrame()
            row.setObjectName("FlatRow")
            row.setFixedHeight(36)
            hl = QHBoxLayout(row)
            hl.setContentsMargins(6, 2, 4, 2)
            hl.setSpacing(8)
            chk = MinimalCheckBox(str(r["title"]))
            chk.set_theme_mode(is_dark, SEMANTIC_PROGRESS)
            chk.setChecked(bool(r["completed"]))
            chk.clicked.connect(lambda _=False, tid=r["id"]: (self.storage.toggle_todo(tid), self.refresh_todos(), self._on_changed_todos()))
            b_del = QPushButton()
            b_del.setObjectName("GhostBtn")
            b_del.setFixedSize(24, 24)
            b_del.setCursor(Qt.CursorShape.PointingHandCursor)
            b_del.setIcon(get_icon("trash", 13, del_c))
            b_del.clicked.connect(lambda _=False, tid=r["id"]: (self.storage.delete_todo(tid), self.refresh_todos(), self._on_changed_todos()))
            hl.addWidget(chk, 1)
            hl.addWidget(b_del)
            self.t_lay.insertWidget(ins, row)
            ins += 1
