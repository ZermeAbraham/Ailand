"""Interfaz Minimalista ultra-compacta (428x162) sin reducir fuentes y adaptativa si no hay música."""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import QEasingCurve, QEvent, QPointF, QRectF, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPainterPath, QPen, QPixmap, QRadialGradient
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QProgressBar,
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
from app.theme_tokens import resolve_tokens
from app.themes import THEMES, ThemeSpec, build_stylesheet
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
            # Fondo más oscuro redondeado iluminado por el foco de color donde pasa el archivo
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
            # Solo onda expansiva luminosa al soltar (sin mensaje ni insignia)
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
    """Hub ultra-compacto (428x162) con tipografía legible, Estante inteligente y vista Inicio adaptativa."""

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
        self._last_art_key: Optional[int] = None
        self._current_art: Optional[QImage] = None
        self._drag_active = False
        self._recent_clip: Optional[dict] = None
        self._tab_fade_anim: Optional[QVariantAnimation] = None
        self._gemini_enabled = True
        self._pomodoro_enabled = True
        self._shelf_enabled = True
        self._weather_enabled = True

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 6, 10, 8)
        root.setSpacing(6)

        # ── Micro barra superior limpia (4 pestañas + 4 acciones) ────────────
        nav_row = QHBoxLayout()
        nav_row.setSpacing(4)

        self.nav_capsule = SlidingNavCapsule()
        self.nav_capsule.setFixedHeight(28)
        cap = QHBoxLayout(self.nav_capsule)
        cap.setContentsMargins(3, 3, 3, 3)
        cap.setSpacing(2)

        self._nav_btns: dict[str, QPushButton] = {}
        for tid, lbl in (
            ("home", "Inicio"),
            ("music", "Música"),
            ("todos", "Tareas"),
            ("shelf", "Estante"),
        ):
            b = QPushButton(lbl)
            b.setObjectName("NavBtn")
            b.setProperty("active", tid == "home")
            b.clicked.connect(lambda _=False, t=tid: self.switch_subtab(t))
            self._nav_btns[tid] = b
            cap.addWidget(b)
        self._nav_btns["shelf"].setVisible(False)
        self.nav_capsule.set_active_button(self._nav_btns["home"], animate=False)
        nav_row.addWidget(self.nav_capsule, 1)

        self.btn_gem = QPushButton()
        self.btn_gem.setObjectName("GhostBtn")
        self.btn_gem.setFixedSize(24, 24)
        self.btn_gem.setToolTip("Consulta rápida / Conversor (Ctrl+Alt+Espacio)")
        self.btn_gem.clicked.connect(on_open_quick_gemini)

        self.btn_orb = QPushButton()
        self.btn_orb.setObjectName("GhostBtn")
        self.btn_orb.setFixedSize(24, 24)
        self.btn_orb.setToolTip("Modo Bolita (Ctrl+Alt+S)")
        self.btn_orb.clicked.connect(on_enter_orb)

        self.btn_cfg = QPushButton()
        self.btn_cfg.setObjectName("GhostBtn")
        self.btn_cfg.setFixedSize(24, 24)
        self.btn_cfg.setToolTip("Abrir Configuración")
        self.btn_cfg.clicked.connect(on_open_settings)

        self.btn_full = QPushButton()
        self.btn_full.setObjectName("GhostBtn")
        self.btn_full.setFixedSize(24, 24)
        self.btn_full.setToolTip("Cambiar a Interfaz Completa (Ctrl+Alt+V)")
        self.btn_full.clicked.connect(on_toggle_ui_mode)

        for b in (self.btn_gem, self.btn_orb, self.btn_cfg, self.btn_full):
            nav_row.addWidget(b)
        root.addLayout(nav_row)

        # ── Stack minimalista (5 sub-vistas: Estante inteligente dinámico) ───
        self.stack = QStackedWidget()
        self._sub_indices: dict[str, int] = {}

        self._build_home_page(on_play_pause, on_prev, on_next, on_open_quick_gemini)
        self._build_music_page(on_play_pause, on_prev, on_next)
        self._build_todos_page()
        self._build_shelf_page()

        root.addWidget(self.stack, 1)

    def _build_home_page(self, on_play, on_prev, on_next, on_gem) -> None:
        self.home_stack = QStackedWidget()

        # Vista 0: Con música activa (2 zonas planas separadas por espacio + divisor vertical 1px)
        w_music = QWidget()
        hm = QHBoxLayout(w_music)
        hm.setContentsMargins(2, 2, 2, 2)
        hm.setSpacing(10)

        m_card = QWidget()
        ml = QHBoxLayout(m_card)
        ml.setContentsMargins(6, 4, 6, 4)
        ml.setSpacing(10)

        self.h_cover = QLabel()
        self.h_cover.setFixedSize(56, 56)
        self.h_cover.setAlignment(Qt.AlignmentFlag.AlignCenter)
        if self._on_focus_media_app is not None:
            self.h_cover.setCursor(Qt.CursorShape.PointingHandCursor)
            self.h_cover.setToolTip("Clic para enfocar app de música")
            self.h_cover.installEventFilter(self)
        ml.addWidget(self.h_cover)

        ctrl = QHBoxLayout()
        ctrl.setSpacing(4)
        self.h_prev = QPushButton()
        self.h_prev.setObjectName("GhostBtn")
        self.h_prev.setFixedSize(22, 22)
        self.h_prev.clicked.connect(on_prev)
        self.h_play = QPushButton()
        self.h_play.setObjectName("AccentBtn")
        self.h_play.setFixedSize(26, 26)
        self.h_play.setStyleSheet("padding: 0px; border-radius: 13px;")
        self.h_play.clicked.connect(on_play)
        self.h_next = QPushButton()
        self.h_next.setObjectName("GhostBtn")
        self.h_next.setFixedSize(22, 22)
        self.h_next.clicked.connect(on_next)
        ctrl.addWidget(self.h_prev)
        ctrl.addWidget(self.h_play)
        ctrl.addWidget(self.h_next)
        ctrl.addStretch()

        info = QVBoxLayout()
        info.setSpacing(3)
        info.addStretch()
        self.h_title = QLabel("Sin reproducción")
        self.h_title.setObjectName("TitleMd")
        self.h_title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.h_title.setCursor(Qt.CursorShape.PointingHandCursor)
        self.h_title.setToolTip("Abrir pestaña de música")
        self.h_title.installEventFilter(self)
        self.h_artist = QLabel("Spotify / Navegador")
        self.h_artist.setObjectName("Muted")
        self.h_artist.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.h_artist.setCursor(Qt.CursorShape.PointingHandCursor)
        self.h_artist.installEventFilter(self)

        self.h_progress = QProgressBar()
        self.h_progress.setRange(0, 1000)
        self.h_progress.setValue(0)
        self.h_progress.setTextVisible(False)
        self.h_progress.setFixedHeight(3)
        self.h_progress.setStyleSheet(
            "QProgressBar { background: rgba(255,255,255,34); border: none; border-radius: 1.5px; }"
            "QProgressBar::chunk { background: #FFFFFF; border-radius: 1.5px; }"
        )

        info.addWidget(self.h_title)
        info.addWidget(self.h_artist)
        info.addWidget(self.h_progress)
        info.addLayout(ctrl)
        info.addStretch()
        ml.addLayout(info, 1)
        hm.addWidget(m_card, 3)

        v_div = QFrame()
        v_div.setObjectName("Divider")
        v_div.setFixedWidth(1)
        hm.addWidget(v_div)

        r_card = QWidget()
        rl = QVBoxLayout(r_card)
        rl.setContentsMargins(6, 4, 6, 4)
        rl.setSpacing(6)
        top = QHBoxLayout()
        self.h_w_icon = QLabel()
        self.h_w_icon.setFixedSize(18, 18)
        self.h_w_temp = QLabel("--°")
        self.h_w_temp.setStyleSheet("font-size: 18px; font-weight: 700; background: transparent;")
        self.btn_h_notifs = QPushButton("0")
        self.btn_h_notifs.setObjectName("ChipBtn")
        self.btn_h_notifs.setFixedHeight(22)
        self.btn_h_notifs.setToolTip("Notificaciones")
        self.btn_h_notifs.clicked.connect(lambda: self._on_open_full_tab("notifications"))
        top.addWidget(self.h_w_icon)
        top.addWidget(self.h_w_temp)
        top.addStretch()
        top.addWidget(self.btn_h_notifs)
        rl.addLayout(top)
        self.btn_h_event = QPushButton("0 tareas")
        self.btn_h_event.setObjectName("ChipBtn")
        self.btn_h_event.setFixedHeight(24)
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
        self.btn_h_clip_x.setObjectName("GhostBtn")
        self.btn_h_clip_x.setFixedSize(18, 18)
        self.btn_h_clip_x.clicked.connect(self._handle_dismiss_recent_clip)
        hcl.addWidget(self.btn_h_clip, 1)
        hcl.addWidget(self.btn_h_clip_x)
        rl.addWidget(self.h_clip_row)
        hm.addWidget(r_card, 2)
        self.home_stack.addWidget(w_music)

        # Vista 1: Sin música (reloj + clima + resumen útil + acciones rápidas)
        w_idle = QWidget()
        hi = QHBoxLayout(w_idle)
        hi.setContentsMargins(0, 0, 0, 0)
        hi.setSpacing(8)

        c_card = QFrame()
        c_card.setObjectName("Card")
        cl = QVBoxLayout(c_card)
        cl.setContentsMargins(12, 8, 12, 8)
        cl.setSpacing(3)
        top_i = QHBoxLayout()
        self.i_clock = QLabel(datetime.now().strftime("%H:%M"))
        self.i_clock.setStyleSheet("font-size: 22px; font-weight: 700;")
        self.i_w_icon = QLabel()
        self.i_w_icon.setFixedSize(20, 20)
        self.i_w_temp = QLabel("--°")
        self.i_w_temp.setObjectName("TitleMd")
        top_i.addWidget(self.i_clock)
        top_i.addStretch()
        top_i.addWidget(self.i_w_icon)
        top_i.addWidget(self.i_w_temp)
        cl.addLayout(top_i)

        self.i_tasks_lbl = QLabel("0 tareas pendientes")
        self.i_tasks_lbl.setObjectName("Subtitle")

        idle_mid = QHBoxLayout()
        idle_mid.setContentsMargins(0, 0, 0, 0)
        idle_mid.setSpacing(6)
        self.mascot = MascotWidget(next(iter(THEMES.values())), size=48, robot_name=self._robot_name, parent=c_card)
        self.mascot.clicked.connect(self._on_mascot_clicked)
        idle_mid.addWidget(self.mascot)
        idle_mid.addWidget(self.i_tasks_lbl, 1)
        cl.addLayout(idle_mid)

        # Banner efímero de Portapapeles Reciente en Inicio minimalista (5 min)
        self.i_clip_bar = QFrame()
        self.i_clip_bar.setObjectName("CardAlt")
        self.i_clip_bar.setFixedHeight(26)
        self.i_clip_bar.setVisible(False)
        icl = QHBoxLayout(self.i_clip_bar)
        icl.setContentsMargins(6, 2, 4, 2)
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
        hi.addWidget(c_card, 3)

        self.a_card = QFrame()
        self.a_card.setObjectName("Card")
        al = QVBoxLayout(self.a_card)
        al.setContentsMargins(10, 8, 10, 8)
        al.setSpacing(6)
        self.b_gem = QPushButton("Gemini")
        self.b_gem.setObjectName("AccentBtn")
        self.b_gem.clicked.connect(on_gem)
        row_b = QHBoxLayout()
        row_b.setSpacing(6)
        self.btn_i_pomo = QPushButton("25:00")
        self.btn_i_pomo.setObjectName("ChipBtn")
        self.btn_i_pomo.clicked.connect(self.pomo.toggle_start_pause)
        self.b_snip_idle = QPushButton("Captura")
        self.b_snip_idle.setObjectName("ChipBtn")
        if self._on_snip_region is not None:
            self.b_snip_idle.clicked.connect(self._on_snip_region)
        else:
            self.b_snip_idle.clicked.connect(lambda: self._on_open_full_tab("clipboard"))
        row_b.addWidget(self.btn_i_pomo, 1)
        row_b.addWidget(self.b_snip_idle, 1)
        al.addWidget(self.b_gem)
        al.addLayout(row_b)
        hi.addWidget(self.a_card, 2)
        self.home_stack.addWidget(w_idle)
        self.home_stack.setCurrentIndex(1)

        self._sub_indices["home"] = self.stack.addWidget(self.home_stack)

    def _build_music_page(self, on_play, on_prev, on_next) -> None:
        """Widget reproductor compacto unificado y monocromático."""
        card = QWidget()
        hl = QHBoxLayout(card)
        hl.setContentsMargins(8, 6, 8, 6)
        hl.setSpacing(12)

        self.m_cover = QLabel()
        self.m_cover.setFixedSize(78, 78)
        self.m_cover.setAlignment(Qt.AlignmentFlag.AlignCenter)
        if self._on_focus_media_app is not None:
            self.m_cover.setCursor(Qt.CursorShape.PointingHandCursor)
            self.m_cover.setToolTip("Clic para enfocar app de música")
            self.m_cover.installEventFilter(self)
        hl.addWidget(self.m_cover)

        col = QVBoxLayout()
        col.setSpacing(4)
        self.m_title = QLabel("Sin reproducción")
        self.m_title.setObjectName("TitleMd")
        self.m_artist = QLabel("Spotify / Navegador")
        self.m_artist.setObjectName("Muted")
        col.addWidget(self.m_title)
        col.addWidget(self.m_artist)

        self.m_slider = QSlider(Qt.Orientation.Horizontal)
        self.m_slider.setRange(0, 1000)
        self.m_slider.sliderPressed.connect(lambda: setattr(self, "_seeking", True))
        self.m_slider.sliderReleased.connect(self._on_music_seek_released)
        col.addWidget(self.m_slider)

        ctrl = QHBoxLayout()
        ctrl.setSpacing(8)
        self.m_pos = QLabel("0:00")
        self.m_pos.setObjectName("Muted")
        self.m_prev = QPushButton()
        self.m_prev.setObjectName("GhostBtn")
        self.m_prev.setFixedSize(26, 26)
        self.m_prev.clicked.connect(on_prev)
        self.m_play = QPushButton()
        self.m_play.setObjectName("AccentBtn")
        self.m_play.setFixedSize(32, 32)
        self.m_play.setStyleSheet("padding: 0px; border-radius: 16px;")
        self.m_play.clicked.connect(on_play)
        self.m_next = QPushButton()
        self.m_next.setObjectName("GhostBtn")
        self.m_next.setFixedSize(26, 26)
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

        hl.addLayout(col, 1)
        self._sub_indices["music"] = self.stack.addWidget(card)

    def _build_todos_page(self) -> None:
        w = QWidget()
        vl = QVBoxLayout(w)
        vl.setContentsMargins(0, 0, 0, 0)
        vl.setSpacing(5)

        add_row = QHBoxLayout()
        self.t_in = QLineEdit()
        self.t_in.setPlaceholderText("Nueva tarea...")
        self.t_in.returnPressed.connect(self._add_todo)
        b_add = QPushButton("Agregar")
        b_add.setObjectName("AccentBtn")
        b_add.clicked.connect(self._add_todo)
        add_row.addWidget(self.t_in, 1)
        add_row.addWidget(b_add)
        vl.addLayout(add_row)

        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.t_cont = QWidget()
        self.t_lay = QVBoxLayout(self.t_cont)
        self.t_lay.setContentsMargins(0, 0, 4, 0)
        self.t_lay.setSpacing(4)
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

    def _on_mascot_clicked(self) -> None:
        if self._on_toast is not None:
            self._on_toast(self._robot_name, "¡Listo para ayudarte!")

    def set_modules_state(self, gemini: bool, pomodoro: bool, shelf: bool, weather: bool) -> None:
        self._gemini_enabled = bool(gemini)
        self._pomodoro_enabled = bool(pomodoro)
        self._shelf_enabled = bool(shelf)
        self._weather_enabled = bool(weather)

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

        self.btn_i_clip.setText(f"Clip: {preview}")
        self.btn_h_clip.setText(f"Clip: {preview[:14]}{'…' if len(preview) > 14 else ''}")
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
        """Overrides compactos sin bordes internos anidados y con radios concéntricos."""
        tk = resolve_tokens(theme)
        return f"""
        QFrame#NavCapsule {{
            background-color: transparent;
            border: none;
        }}
        QPushButton#NavBtn {{
            border-radius: 999px;
            padding: 2px 8px;
            font-size: 11px;
        }}
        QFrame#Card {{
            border-radius: 12px;
        }}
        QFrame#CardAlt {{
            border-radius: 10px;
        }}
        QPushButton#ChipBtn {{
            border-radius: 999px;
            padding: 2px 8px;
            font-size: 11px;
        }}
        QPushButton#MiniActionChip {{
            background-color: {tk["surface_control"]};
            border: none;
            border-radius: 999px;
            padding: 1px 8px;
            font-size: 10px;
            font-weight: 600;
            color: {tk["text_secondary"]};
        }}
        QPushButton#MiniActionChip:hover {{
            background-color: {tk["surface_control_hover"]};
            color: {tk["text_primary"]};
        }}
        QPushButton#MiniClipLink {{
            background-color: transparent;
            border: none;
            border-radius: 7px;
            padding: 1px 4px;
            font-size: 11px;
            font-weight: 600;
            text-align: left;
            color: {tk["text_primary"]};
        }}
        QPushButton#MiniClipLink:hover {{
            background-color: {tk["surface_control"]};
        }}
        QFrame#DesktopTile {{
            background-color: {tk["surface_control"]};
            border: none;
            border-radius: 12px;
        }}
        QFrame#DesktopTile:hover {{
            background-color: {tk["surface_control_hover"]};
        }}
        QLabel#TileCaption {{
            font-size: 10px;
            font-weight: 600;
            color: {tk["text_primary"]};
        }}
        QPushButton#TileCloseBtn {{
            background-color: {tk["surface_inner"]};
            border: none;
            border-radius: 8px;
            padding: 0px;
            font-size: 11px;
            font-weight: 700;
            color: {tk["text_secondary"]};
        }}
        QPushButton#TileCloseBtn:hover {{
            background-color: {tk["btn_primary_bg"]};
            color: {tk["btn_primary_fg"]};
        }}
        """

    def apply_theme(self, theme: ThemeSpec, pinned: bool = False, font_scale: float = 1.0) -> None:
        self._theme = theme
        tk = resolve_tokens(theme)
        self.setStyleSheet(
            build_stylesheet(theme, font_scale) + "\n" + self.minimal_qss_overrides(theme, font_scale)
        )
        btn_fg = str(tk["btn_primary_fg"])
        txt_p = str(tk["text_primary"])
        txt_s = str(tk["text_secondary"])
        self.drop_overlay.set_accent("#FFFFFF")
        self.btn_gem.setIcon(get_icon("gemini", 13, txt_s))
        self.btn_orb.setIcon(get_icon("orb", 13, txt_s))
        self.btn_cfg.setIcon(get_icon("gear", 13, txt_s))
        self.btn_full.setIcon(get_icon("expand_out", 13, txt_s))
        self.btn_h_notifs.setIcon(get_icon("bell", 12, txt_s))

        self.h_prev.setIcon(get_icon("prev", 13, txt_p))
        self.h_next.setIcon(get_icon("next", 13, txt_p))
        self.m_prev.setIcon(get_icon("prev", 14, txt_p))
        self.m_next.setIcon(get_icon("next", 14, txt_p))
        self.h_play.setIcon(get_icon("play", 13, btn_fg))
        self.m_play.setIcon(get_icon("play", 15, btn_fg))

        self.nav_capsule.set_colors(
            "#FFFFFF",
            is_dark=True,
            radius=999.0,
            indicator_mode=str(tk.get("tab_mode", "dot")),
        )
        self.mascot.set_theme(theme)
        for b in self._nav_btns.values():
            b.style().unpolish(b)
            b.style().polish(b)
        self.refresh_todos()
        self.refresh_shelf()
        QTimer.singleShot(0, self.nav_capsule.sync_to_active)

    def update_media(self, snap: MediaSnapshot, artwork: Optional[QImage], _lyric: str, theme: ThemeSpec) -> None:
        self._theme = theme
        tk = resolve_tokens(theme)
        has_media = snap.source != "none"
        self.mascot.set_playing(bool(has_media and snap.is_playing), "#FFFFFF")
        self.home_stack.setCurrentIndex(0 if has_media else 1)
        self.i_clock.setText(datetime.now().strftime("%H:%M"))

        btn_fg = str(tk["btn_primary_fg"])
        self.h_title.setText(self.h_title.fontMetrics().elidedText(snap.title, Qt.TextElideMode.ElideRight, 145))
        self.h_artist.setText(
            self.h_artist.fontMetrics().elidedText(snap.artist or snap.app_name or "Música", Qt.TextElideMode.ElideRight, 145)
        )
        self.m_title.setText(self.m_title.fontMetrics().elidedText(snap.title, Qt.TextElideMode.ElideRight, 260))
        self.m_artist.setText(
            self.m_artist.fontMetrics().elidedText(snap.artist or snap.app_name or "Música", Qt.TextElideMode.ElideRight, 260)
        )

        ico_name = "pause" if snap.is_playing else "play"
        self.h_play.setIcon(get_icon(ico_name, 13, btn_fg))
        self.m_play.setIcon(get_icon(ico_name, 15, btn_fg))

        key = artwork.cacheKey() if (artwork is not None and not artwork.isNull()) else None
        if key != self._last_art_key or (key is None and self._current_art is not None):
            self._last_art_key = key
            self._current_art = artwork
            if artwork is not None and not artwork.isNull():
                self.h_cover.setPixmap(_round_mini_cover(artwork, 54, 10))
                self.m_cover.setPixmap(_round_mini_cover(artwork, 76, 12))
            else:
                self.h_cover.setPixmap(get_icon("music", 22, str(tk["text_secondary"])).pixmap(22, 22))
                self.m_cover.setPixmap(get_icon("music", 30, str(tk["text_secondary"])).pixmap(30, 30))

    def update_position(self, pos_ms: int, dur_ms: int) -> None:
        self._duration_ms = max(0, dur_ms)
        pm, ps = divmod(max(0, pos_ms // 1000), 60)
        dm, ds = divmod(max(0, dur_ms // 1000), 60)
        self.m_pos.setText(f"{pm}:{ps:02d}")
        self.m_dur.setText(f"{dm}:{ds:02d}")
        val = max(0, min(1000, int((pos_ms / dur_ms) * 1000))) if dur_ms > 0 else 0
        self.h_progress.setValue(val)
        if not self._seeking:
            self.m_slider.setValue(val)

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
        px = get_icon(ico, 19, theme.text_primary).pixmap(19, 19)
        self.h_w_icon.setPixmap(px)
        self.i_w_icon.setPixmap(px)

    def update_notifications_count(self, unread: int) -> None:
        self.btn_h_notifs.setText(f"{unread}")

    def update_pomodoro(self, rem_sec: int, _is_running: bool) -> None:
        m, s = divmod(max(0, rem_sec), 60)
        self.btn_i_pomo.setText(f"{m:02d}:{s:02d}")

    def update_todos_summary(self) -> None:
        done, total = self.storage.todo_counts()
        pending = max(0, total - done)
        lbl = f"{pending} tarea{'s' if pending != 1 else ''} pendiente{'s' if pending != 1 else ''}"
        self.i_tasks_lbl.setText(lbl)
        self.btn_h_event.setText(f"{pending} tareas" if pending else "Sin tareas")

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
        del_c = self._theme.text_muted if self._theme else "#9499AD"
        for idx, r in enumerate(rows):
            row = QFrame()
            row.setObjectName("FlatRow")
            hl = QHBoxLayout(row)
            hl.setContentsMargins(8, 4, 6, 4)
            chk = QCheckBox(r["title"][:34])
            chk.setChecked(bool(r["completed"]))
            chk.clicked.connect(lambda _=False, tid=r["id"]: (self.storage.toggle_todo(tid), self.refresh_todos(), self._on_changed_todos()))
            b_del = QPushButton()
            b_del.setObjectName("GhostBtn")
            b_del.setFixedSize(22, 22)
            b_del.setIcon(get_icon("trash", 12, del_c))
            b_del.clicked.connect(lambda _=False, tid=r["id"]: (self.storage.delete_todo(tid), self.refresh_todos(), self._on_changed_todos()))
            hl.addWidget(chk, 1)
            hl.addWidget(b_del)
            self.t_lay.insertWidget(idx, row)
