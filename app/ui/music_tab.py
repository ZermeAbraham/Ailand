"""Pestaña Música + Letras en un único canvas unificado (OLED / Glass Adaptado), sin franjas ni bordes."""

from __future__ import annotations

import time
from typing import Callable, Optional

from PySide6.QtCore import QEasingCurve, QEvent, QPointF, QRectF, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import (
    QAction,
    QColor,
    QFont,
    QGuiApplication,
    QImage,
    QPainter,
    QPainterPath,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from app.icons import get_icon
from app.services.lyrics_service import LyricLine
from app.services.media_service import MediaSnapshot
from app.themes import ThemeSpec, accent_foreground_color, build_stylesheet, parse_css_color
from app.ui.design_widgets import AuraCoverWidget, ElidedLabel


def _fmt_ms(ms: int) -> str:
    sec = max(0, int(ms // 1000))
    m, s = divmod(sec, 60)
    return f"{m}:{s:02d}"


def _round_cover_pixmap(img: QImage, size: int, radius: int = 16) -> QPixmap:
    px = QPixmap.fromImage(img).scaled(
        size, size, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation
    )
    out = QPixmap(size, size)
    out.fill(Qt.GlobalColor.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    clip = QPainterPath()
    clip.addRoundedRect(0, 0, size, size, radius, radius)
    p.setClipPath(clip)
    p.drawPixmap((size - px.width()) // 2, (size - px.height()) // 2, px)
    p.end()
    return out


class SyncedLyricsWidget(QWidget):
    """Lienzo fluido QPainter para letras centradas con degradado vertical y halo sutil tras el verso activo."""

    seek_requested = Signal(int)
    manual_scroll_changed = Signal(bool)

    _MANUAL_SCROLL_PAUSE_MS = 4000

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setAutoFillBackground(False)
        self.setStyleSheet("background: transparent; border: none;")
        self._lines: list[LyricLine] = []
        self._plain_lines: list[str] = []
        self._status_msg = "Sin letras sincronizadas para esta pista."
        self._active_idx = -1
        self._scroll_y = 0.0
        self._line_height = 42.0
        self._theme: Optional[ThemeSpec] = None
        self._aura_primary = QColor("#E0526D")
        self._manual_scroll_until = 0.0
        self.setMinimumHeight(240)
        self.setMouseTracking(True)

        self._scroll_anim = QVariantAnimation(self)
        self._scroll_anim.setDuration(240)
        self._scroll_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._scroll_anim.valueChanged.connect(self._on_scroll_val)

        self._manual_resume_timer = QTimer(self)
        self._manual_resume_timer.setSingleShot(True)
        self._manual_resume_timer.setInterval(self._MANUAL_SCROLL_PAUSE_MS)
        self._manual_resume_timer.timeout.connect(self.resume_auto_scroll)

    def is_manual_scroll_active(self) -> bool:
        return time.monotonic() < self._manual_scroll_until

    def resume_auto_scroll(self) -> None:
        was_manual = self._manual_scroll_until > 0.0 or self._manual_resume_timer.isActive()
        self._manual_resume_timer.stop()
        self._manual_scroll_until = 0.0
        if was_manual:
            self.manual_scroll_changed.emit(False)
        if self._lines and self._active_idx >= 0:
            target = self._center_scroll_for_index(self._active_idx)
            self._scroll_anim.stop()
            self._scroll_anim.setStartValue(self._scroll_y)
            self._scroll_anim.setEndValue(target)
            self._scroll_anim.start()
        else:
            self.update()

    def get_copyable_text(self, current_only: bool = False) -> str:
        if current_only and self._lines and 0 <= self._active_idx < len(self._lines):
            txt = self._lines[self._active_idx].text.strip()
            return "" if txt == "♪" else txt
        if self._lines:
            return "\n".join(line.text for line in self._lines if line.text and line.text != "♪")
        if self._plain_lines:
            return "\n".join(self._plain_lines)
        return ""

    def cleanup(self) -> None:
        self._manual_resume_timer.stop()
        self._scroll_anim.stop()

    def _on_scroll_val(self, val: float) -> None:
        self._scroll_y = float(val)
        self.update()

    def _center_scroll_for_index(self, idx: int) -> float:
        h = max(1.0, float(self.height()))
        return idx * self._line_height + self._line_height * 0.5 - h * 0.5

    def set_theme(self, theme: ThemeSpec) -> None:
        self._theme = theme
        self.update()

    def set_aura_color(self, color: QColor) -> None:
        if color.isValid():
            self._aura_primary = QColor(color)
            self.update()

    def set_lyrics(self, lines: list[LyricLine], plain_lyrics: str = "", status_msg: str = "") -> None:
        self._lines = list(lines)
        self._plain_lines = [r.strip() for r in plain_lyrics.splitlines() if r.strip()] if plain_lyrics else []
        self._status_msg = status_msg or "Sin letras sincronizadas para esta pista."
        self._active_idx = -1
        self._scroll_anim.stop()
        was_manual = self._manual_scroll_until > 0.0 or self._manual_resume_timer.isActive()
        self._manual_resume_timer.stop()
        self._manual_scroll_until = 0.0
        if was_manual:
            self.manual_scroll_changed.emit(False)

        h = max(1.0, float(self.height()))
        lh = self._line_height
        if self._lines:
            self._scroll_y = self._center_scroll_for_index(0)
        elif self._plain_lines:
            n = len(self._plain_lines)
            self._scroll_y = -(h - n * lh) / 2.0 if (n * lh <= h) else -20.0
        else:
            self._scroll_y = 0.0
        self.update()

    def set_active_index(self, idx: int) -> None:
        if idx == self._active_idx:
            return
        self._active_idx = idx
        if self.is_manual_scroll_active():
            self.update()
            return
        if self._lines and idx >= 0:
            target = self._center_scroll_for_index(idx)
            self._scroll_anim.stop()
            self._scroll_anim.setStartValue(self._scroll_y)
            self._scroll_anim.setEndValue(target)
            self._scroll_anim.start()
        else:
            self.update()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self._lines:
            idx = self._active_idx if self._active_idx >= 0 else 0
            self._scroll_anim.stop()
            self._scroll_y = self._center_scroll_for_index(idx)
        elif self._plain_lines:
            h = max(1.0, float(self.height()))
            n = len(self._plain_lines)
            self._scroll_y = -(h - n * self._line_height) / 2.0 if (n * self._line_height <= h) else -20.0

    def wheelEvent(self, event) -> None:
        items_count = len(self._lines) if self._lines else len(self._plain_lines)
        if items_count <= 0:
            return
        h = max(1.0, float(self.height()))
        lh = self._line_height
        min_s = lh * 0.5 - h * 0.5
        max_s = max(min_s, (items_count - 1) * lh + lh * 0.5 - h * 0.5)
        delta = -event.angleDelta().y() * 0.45
        was_manual = self.is_manual_scroll_active()
        self._manual_scroll_until = time.monotonic() + (self._MANUAL_SCROLL_PAUSE_MS / 1000.0)
        self._manual_resume_timer.start(self._MANUAL_SCROLL_PAUSE_MS)
        if not was_manual:
            self.manual_scroll_changed.emit(True)
        self._scroll_anim.stop()
        self._scroll_y = max(min_s, min(max_s, self._scroll_y + delta))
        self.update()
        event.accept()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._lines:
            idx = int((event.position().y() + self._scroll_y) // self._line_height)
            if 0 <= idx < len(self._lines):
                self.resume_auto_scroll()
                self.seek_requested.emit(self._lines[idx].time_ms)
                return
        super().mousePressEvent(event)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

            is_dark = self._theme.is_dark if self._theme else True
            text_primary = QColor("#FFFFFF" if is_dark else "#141821")
            text_sec = QColor(255, 255, 255, 165) if is_dark else QColor(20, 24, 33, 165)
            text_muted = QColor(255, 255, 255, 96) if is_dark else QColor(20, 24, 33, 98)

            if not self._lines and not self._plain_lines:
                f = QFont("Segoe UI Variable", 13)
                f.setPixelSize(13)
                p.setFont(f)
                p.setPen(text_muted)
                p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self._status_msg)
                return

            display_list = ["• • •" if l.text == "♪" else l.text for l in self._lines] if self._lines else self._plain_lines
            h = max(1.0, float(self.height()))
            lh = self._line_height
            y_start = -self._scroll_y

            for i, line_txt in enumerate(display_list):
                y = y_start + i * lh
                if y + lh < 0 or y > h:
                    continue

                row_rect = QRectF(8.0, y, self.width() - 16.0, lh)
                line_center = y + lh * 0.5
                dist_norm = abs(line_center - h * 0.5) / (h * 0.52)
                fade = max(0.08, min(1.0, max(0.0, 1.0 - dist_norm) ** 1.35))

                is_active = bool(self._lines) and (i == self._active_idx)
                is_near = bool(self._lines) and (abs(i - self._active_idx) == 1)

                if is_active:
                    f = QFont("Segoe UI Variable", 19)
                    f.setPixelSize(19)
                    f.setBold(True)
                    p.setFont(f)

                    # Halo ambiental difuso detrás del verso activo con el color del álbum
                    ac = self._aura_primary
                    if is_dark:
                        tw = float(p.fontMetrics().horizontalAdvance(line_txt))
                        rx = max(120.0, min(row_rect.width() * 0.48, tw * 0.58 + 36.0))
                        p.save()
                        p.translate(row_rect.center())
                        p.scale(1.0, 0.28)
                        halo = QRadialGradient(QPointF(0.0, 0.0), rx)
                        halo.setColorAt(0.0, QColor(ac.red(), ac.green(), ac.blue(), int(54 * fade)))
                        halo.setColorAt(0.60, QColor(ac.red(), ac.green(), ac.blue(), int(20 * fade)))
                        halo.setColorAt(1.0, QColor(0, 0, 0, 0))
                        p.setPen(Qt.PenStyle.NoPen)
                        p.setBrush(halo)
                        p.drawEllipse(QPointF(0.0, 0.0), rx, rx)
                        p.restore()

                    col = QColor(text_primary)
                    col.setAlpha(int(col.alpha() * fade))
                    p.setPen(col)
                    if p.fontMetrics().horizontalAdvance(line_txt) > max(20, int(row_rect.width() - 20)):
                        f_wrap = QFont("Segoe UI Variable", 16)
                        f_wrap.setPixelSize(16)
                        f_wrap.setBold(True)
                        p.setFont(f_wrap)
                        p.drawText(
                            row_rect.adjusted(6.0, -4.0, -6.0, 4.0),
                            Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                            line_txt,
                        )
                    else:
                        p.drawText(row_rect, Qt.AlignmentFlag.AlignCenter, line_txt)
                else:
                    f = QFont("Segoe UI Variable", 14 if (is_near or not self._lines) else 13)
                    f.setPixelSize(14 if (is_near or not self._lines) else 13)
                    p.setFont(f)
                    col = QColor(text_sec if (is_near or not self._lines) else text_muted)
                    col.setAlpha(int(col.alpha() * fade))
                    p.setPen(col)
                    elided = p.fontMetrics().elidedText(
                        line_txt, Qt.TextElideMode.ElideRight, max(20, int(row_rect.width() - 20))
                    )
                    p.drawText(row_rect, Qt.AlignmentFlag.AlignCenter, elided)
        finally:
            p.end()


class PlayerHeroPanel(QWidget):
    """Columna izquierda completamente transparente sobre el canvas unificado (sin costura ni franja)."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setAutoFillBackground(False)
        self.setObjectName("PlayerHeroPanel")
        self._theme: Optional[ThemeSpec] = None
        self._backdrop: Optional[QPixmap] = None
        self.cover_lbl: Optional[QWidget] = None

    def set_theme(self, theme: ThemeSpec) -> None:
        self._theme = theme
        self.update()

    def set_backdrop(self, backdrop: Optional[QPixmap]) -> None:
        self._backdrop = backdrop
        self.update()


class MusicTab(QWidget):
    """Vista de reproducción y letras sincronizadas sobre una única superficie continua sin bordes."""

    def __init__(
        self,
        on_play_pause: Callable[[], None],
        on_prev: Callable[[], None],
        on_next: Callable[[], None],
        on_seek: Callable[[int], None],
        on_volume_action: Callable[[str], None],
        on_offset_delta: Callable[[int], None],
        on_import_lrc: Callable[[str], None],
        on_dialog_state: Callable[[bool], None],
        on_toggle_lyrics: Callable[[bool], None],
        show_lyrics: bool = True,
        on_focus_media_app: Optional[Callable[[], None]] = None,
        on_refetch_lyrics: Optional[Callable[[], None]] = None,
        on_reset_offset: Optional[Callable[[], None]] = None,
        on_copy_lyrics: Optional[Callable[[str], None]] = None,
        on_select_session: Optional[Callable[[str], None]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setAutoFillBackground(False)
        self.setObjectName("MusicTabRoot")
        self._on_seek = on_seek
        self._on_offset_delta = on_offset_delta
        self._on_import_lrc = on_import_lrc
        self._on_dialog_state = on_dialog_state
        self._on_toggle_lyrics = on_toggle_lyrics
        self._on_focus_media_app = on_focus_media_app
        self._on_refetch_lyrics = on_refetch_lyrics
        self._on_reset_offset = on_reset_offset
        self._on_copy_lyrics = on_copy_lyrics
        self._on_select_session = on_select_session
        self._available_sessions: list[dict] = []
        self._source_app_text = "En espera"
        self._offset_ms = 0
        self._duration_ms = 0
        self._seeking = False
        self._show_lyrics = bool(show_lyrics)
        self._cover_size = 166 if self._show_lyrics else 192
        self._last_art_key: Optional[int] = None
        self._current_art: Optional[QImage] = None
        self._raw_title = "Sin reproducción"
        self._theme: Optional[ThemeSpec] = None
        self._aura_primary = QColor("#E0526D")
        self._aura_secondary = QColor("#661026")

        root = QHBoxLayout(self)
        root.setContentsMargins(6, 4, 6, 4)
        root.setSpacing(12)

        # ── Columna Izquierda (~36%): Reproductor transparente ───────────────
        self.hero = PlayerHeroPanel()
        self.hero.setMaximumWidth(316 if self._show_lyrics else 16777215)
        hl = QVBoxLayout(self.hero)
        hl.setContentsMargins(4, 2, 4, 4)
        hl.setSpacing(6)

        top_row = QHBoxLayout()
        top_row.setSpacing(6)
        self.source_badge = QLabel("En espera")
        self.source_badge.setObjectName("Badge")
        self.source_badge.setStyleSheet("padding: 3px 10px; border-radius: 11px;")
        if self._on_focus_media_app is not None or self._on_select_session is not None:
            self.source_badge.setCursor(Qt.CursorShape.PointingHandCursor)
            self.source_badge.setToolTip("Clic para enfocar app de música")
            self.source_badge.installEventFilter(self)

        self.btn_open_app = QPushButton("Abrir app")
        self.btn_open_app.setObjectName("ChipBtn")
        self.btn_open_app.setFixedHeight(26)
        self.btn_open_app.setStyleSheet("padding: 2px 10px; border-radius: 13px;")
        self.btn_open_app.setCursor(Qt.CursorShape.PointingHandCursor)
        if self._on_focus_media_app is not None:
            self.btn_open_app.clicked.connect(self._on_focus_media_app)
        else:
            self.btn_open_app.setVisible(False)

        self.btn_lyrics_toggle = QPushButton("Letras")
        self.btn_lyrics_toggle.setObjectName("AccentBtn" if self._show_lyrics else "ChipBtn")
        self.btn_lyrics_toggle.setFixedHeight(26)
        self.btn_lyrics_toggle.setStyleSheet("padding: 2px 11px; border-radius: 13px;")
        self.btn_lyrics_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_lyrics_toggle.setCheckable(True)
        self.btn_lyrics_toggle.setChecked(self._show_lyrics)
        self.btn_lyrics_toggle.setProperty("active", self._show_lyrics)
        self.btn_lyrics_toggle.clicked.connect(self._on_lyrics_btn_clicked)

        top_row.addWidget(self.source_badge)
        top_row.addStretch()
        top_row.addWidget(self.btn_open_app)
        top_row.addWidget(self.btn_lyrics_toggle)
        hl.addLayout(top_row)

        center_wrap = QWidget()
        center_wrap.setObjectName("PlayerCenterWrap")
        center_wrap.setMaximumWidth(360)
        center_wrap.setAutoFillBackground(False)
        center_wrap.setStyleSheet("QWidget#PlayerCenterWrap { background: transparent; border: none; }")
        cl = QVBoxLayout(center_wrap)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(4)

        self.cover_lbl = AuraCoverWidget(cover_size=self._cover_size, glow_pad=16, radius=16)
        if self._on_focus_media_app is not None:
            self.cover_lbl.setCursor(Qt.CursorShape.PointingHandCursor)
            self.cover_lbl.setToolTip("Clic para enfocar app de música")
            self.cover_lbl.installEventFilter(self)
        self.hero.cover_lbl = self.cover_lbl
        cl.addWidget(self.cover_lbl, 0, Qt.AlignmentFlag.AlignHCenter)

        self.title_lbl = ElidedLabel("Sin reproducción")
        self.title_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.title_lbl.setAutoFillBackground(False)
        self.title_lbl.setStyleSheet("font-size: 17px; font-weight: 700; background: transparent; border: none;")

        self.artist_lbl = ElidedLabel("Abre Spotify, YouTube o tu navegador")
        self.artist_lbl.setObjectName("Subtitle")
        self.artist_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.artist_lbl.setAutoFillBackground(False)
        self.artist_lbl.setStyleSheet("background: transparent; border: none;")
        cl.addWidget(self.title_lbl)
        cl.addWidget(self.artist_lbl)

        cl.addSpacing(4)
        self.seek_slider = QSlider(Qt.Orientation.Horizontal)
        self.seek_slider.setRange(0, 1000)
        self.seek_slider.setFixedHeight(14)
        self.seek_slider.setCursor(Qt.CursorShape.PointingHandCursor)
        self.seek_slider.sliderPressed.connect(self._on_slider_pressed)
        self.seek_slider.sliderReleased.connect(self._on_slider_released)
        cl.addWidget(self.seek_slider)

        time_row = QHBoxLayout()
        self.pos_lbl = QLabel("0:00")
        self.pos_lbl.setObjectName("Muted")
        self.pos_lbl.setStyleSheet("background: transparent; border: none;")
        self.dur_lbl = QLabel("0:00")
        self.dur_lbl.setObjectName("Muted")
        self.dur_lbl.setStyleSheet("background: transparent; border: none;")
        time_row.addWidget(self.pos_lbl)
        time_row.addStretch()
        time_row.addWidget(self.dur_lbl)
        cl.addLayout(time_row)

        ctrl_row = QHBoxLayout()
        ctrl_row.setSpacing(14)
        ctrl_row.addStretch()
        self.btn_prev = QPushButton()
        self.btn_prev.setObjectName("GhostBtn")
        self.btn_prev.setFixedSize(34, 34)
        self.btn_prev.setStyleSheet("border-radius: 17px; padding: 0px;")
        self.btn_prev.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_prev.clicked.connect(on_prev)

        self.btn_play = QPushButton()
        self.btn_play.setObjectName("AccentBtn")
        self.btn_play.setFixedSize(44, 44)
        self.btn_play.setStyleSheet("border-radius: 22px; padding: 0px;")
        self.btn_play.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_play.clicked.connect(on_play_pause)

        self.btn_next = QPushButton()
        self.btn_next.setObjectName("GhostBtn")
        self.btn_next.setFixedSize(34, 34)
        self.btn_next.setStyleSheet("border-radius: 17px; padding: 0px;")
        self.btn_next.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_next.clicked.connect(on_next)

        ctrl_row.addWidget(self.btn_prev)
        ctrl_row.addWidget(self.btn_play)
        ctrl_row.addWidget(self.btn_next)
        ctrl_row.addStretch()
        cl.addLayout(ctrl_row)

        vol_row = QHBoxLayout()
        vol_row.setSpacing(8)
        vol_row.addStretch()
        self.btn_vol_down = QPushButton()
        self.btn_vol_down.setObjectName("GhostBtn")
        self.btn_vol_down.setFixedSize(26, 26)
        self.btn_vol_down.setStyleSheet("border-radius: 13px; padding: 0px;")
        self.btn_vol_down.setToolTip("Bajar volumen del sistema")
        self.btn_vol_down.clicked.connect(lambda: on_volume_action("down"))

        self.btn_vol_mute = QPushButton()
        self.btn_vol_mute.setObjectName("GhostBtn")
        self.btn_vol_mute.setFixedSize(26, 26)
        self.btn_vol_mute.setStyleSheet("border-radius: 13px; padding: 0px;")
        self.btn_vol_mute.setToolTip("Silenciar volumen del sistema")
        self.btn_vol_mute.clicked.connect(lambda: on_volume_action("mute"))

        self.btn_vol_up = QPushButton()
        self.btn_vol_up.setObjectName("GhostBtn")
        self.btn_vol_up.setFixedSize(26, 26)
        self.btn_vol_up.setStyleSheet("border-radius: 13px; padding: 0px;")
        self.btn_vol_up.setToolTip("Subir volumen del sistema")
        self.btn_vol_up.clicked.connect(lambda: on_volume_action("up"))

        vol_row.addWidget(self.btn_vol_down)
        vol_row.addWidget(self.btn_vol_mute)
        vol_row.addWidget(self.btn_vol_up)
        vol_row.addStretch()
        cl.addLayout(vol_row)

        hl.addStretch()
        hl.addWidget(center_wrap, 0, Qt.AlignmentFlag.AlignHCenter)
        hl.addStretch()

        root.addWidget(self.hero, 0 if self._show_lyrics else 1)

        # ── Divisor vertical hairline único ──────────────────────────────────
        self.v_divider = QFrame(self)
        self.v_divider.setObjectName("HairlineSep")
        self.v_divider.setFixedWidth(1)
        root.addWidget(self.v_divider)
        self.v_divider.setVisible(self._show_lyrics)

        # ── Columna Derecha (~64%): Letras transparentes sobre el mismo fondo ──
        self.lyrics_card = QFrame(self)
        self.lyrics_card.setAutoFillBackground(False)
        self.lyrics_card.setStyleSheet("QFrame { background: transparent; border: none; }")
        rl = QVBoxLayout(self.lyrics_card)
        rl.setContentsMargins(12, 2, 4, 4)
        rl.setSpacing(6)

        l_hdr = QHBoxLayout()
        l_hdr.setSpacing(5)
        l_title = QLabel("Letras")
        l_title.setObjectName("TitleMd")
        l_title.setStyleSheet("background: transparent; border: none;")
        self.lyrics_status_lbl = QLabel("Listo")
        self.lyrics_status_lbl.setObjectName("Muted")
        self.lyrics_status_lbl.setStyleSheet("background: transparent; border: none;")
        self.btn_resume_scroll = QPushButton("Volver")
        self.btn_resume_scroll.setObjectName("ChipBtn")
        self.btn_resume_scroll.setFixedHeight(22)
        self.btn_resume_scroll.setStyleSheet("padding: 1px 8px; border-radius: 11px; font-size: 11px;")
        self.btn_resume_scroll.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_resume_scroll.setToolTip("Volver al verso activo")
        self.btn_resume_scroll.setVisible(False)
        self.btn_copy_lyrics = QPushButton()
        self.btn_copy_lyrics.setObjectName("GhostBtn")
        self.btn_copy_lyrics.setFixedSize(24, 24)
        self.btn_copy_lyrics.setStyleSheet("border-radius: 12px; padding: 0px;")
        self.btn_copy_lyrics.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_copy_lyrics.setToolTip("Copiar letra (Shift+clic: verso actual)")
        self.btn_copy_lyrics.clicked.connect(self._copy_lyrics_clicked)
        self.btn_refetch_lyrics = QPushButton()
        self.btn_refetch_lyrics.setObjectName("GhostBtn")
        self.btn_refetch_lyrics.setFixedSize(24, 24)
        self.btn_refetch_lyrics.setStyleSheet("border-radius: 12px; padding: 0px;")
        self.btn_refetch_lyrics.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_refetch_lyrics.setToolTip("Rebuscar letra en LRCLIB")
        self.btn_refetch_lyrics.clicked.connect(self._refetch_lyrics_clicked)
        l_hdr.addWidget(l_title)
        l_hdr.addWidget(self.btn_resume_scroll)
        l_hdr.addStretch()
        l_hdr.addWidget(self.lyrics_status_lbl)
        l_hdr.addWidget(self.btn_copy_lyrics)
        l_hdr.addWidget(self.btn_refetch_lyrics)
        rl.addLayout(l_hdr)

        self.lyrics_widget = SyncedLyricsWidget()
        self.lyrics_widget.seek_requested.connect(on_seek)
        self.lyrics_widget.manual_scroll_changed.connect(self.btn_resume_scroll.setVisible)
        self.btn_resume_scroll.clicked.connect(self.lyrics_widget.resume_auto_scroll)
        rl.addWidget(self.lyrics_widget, 1)

        offset_row = QHBoxLayout()
        offset_row.setSpacing(4)
        self.offset_lbl = QLabel("Sincronización: 0.0s")
        self.offset_lbl.setObjectName("Muted")
        self.offset_lbl.setStyleSheet("background: transparent; border: none; font-size: 11px;")
        chip_qss = "padding: 2px 7px; border-radius: 11px; font-size: 11px;"
        btn_minus = QPushButton("-0.5s")
        btn_minus.setObjectName("ChipBtn")
        btn_minus.setFixedHeight(23)
        btn_minus.setStyleSheet(chip_qss)
        btn_minus.clicked.connect(lambda: on_offset_delta(-500))
        btn_minus_fine = QPushButton("-0.1s")
        btn_minus_fine.setObjectName("ChipBtn")
        btn_minus_fine.setFixedHeight(23)
        btn_minus_fine.setStyleSheet(chip_qss)
        btn_minus_fine.clicked.connect(lambda: on_offset_delta(-100))
        self.btn_offset_reset = QPushButton("0.0s")
        self.btn_offset_reset.setObjectName("ChipBtn")
        self.btn_offset_reset.setFixedHeight(23)
        self.btn_offset_reset.setStyleSheet(chip_qss)
        self.btn_offset_reset.setToolTip("Restablecer sincronización")
        self.btn_offset_reset.setVisible(False)
        self.btn_offset_reset.clicked.connect(self._reset_offset_clicked)
        btn_plus_fine = QPushButton("+0.1s")
        btn_plus_fine.setObjectName("ChipBtn")
        btn_plus_fine.setFixedHeight(23)
        btn_plus_fine.setStyleSheet(chip_qss)
        btn_plus_fine.clicked.connect(lambda: on_offset_delta(100))
        btn_plus = QPushButton("+0.5s")
        btn_plus.setObjectName("ChipBtn")
        btn_plus.setFixedHeight(23)
        btn_plus.setStyleSheet(chip_qss)
        btn_plus.clicked.connect(lambda: on_offset_delta(500))
        btn_lrc = QPushButton("Cargar .lrc")
        btn_lrc.setObjectName("ChipBtn")
        btn_lrc.setFixedHeight(23)
        btn_lrc.setStyleSheet(chip_qss)
        btn_lrc.clicked.connect(self._pick_lrc_file)
        offset_row.addWidget(self.offset_lbl)
        offset_row.addStretch()
        offset_row.addWidget(btn_minus)
        offset_row.addWidget(btn_minus_fine)
        offset_row.addWidget(self.btn_offset_reset)
        offset_row.addWidget(btn_plus_fine)
        offset_row.addWidget(btn_plus)
        offset_row.addWidget(btn_lrc)
        rl.addLayout(offset_row)

        root.addWidget(self.lyrics_card, 1)
        self.lyrics_card.setVisible(self._show_lyrics)

    def set_aura_colors(self, primary: QColor, secondary: Optional[QColor] = None) -> None:
        if primary.isValid():
            self._aura_primary = QColor(primary)
        if secondary is not None and secondary.isValid():
            self._aura_secondary = QColor(secondary)
        is_dark = self._theme.is_dark if self._theme is not None else True
        self.cover_lbl.set_aura_colors(self._aura_primary, self._aura_secondary, is_dark=is_dark)
        self.lyrics_widget.set_aura_color(self._aura_primary)

    def _on_lyrics_btn_clicked(self) -> None:
        self._on_toggle_lyrics(not self._show_lyrics)

    def set_lyrics_visible(self, visible: bool) -> None:
        self._show_lyrics = bool(visible)
        self.lyrics_card.setVisible(self._show_lyrics)
        self.v_divider.setVisible(self._show_lyrics)
        self.hero.setMaximumWidth(316 if self._show_lyrics else 16777215)
        if isinstance(self.layout(), QHBoxLayout):
            self.layout().setStretchFactor(self.hero, 0 if self._show_lyrics else 1)

        new_size = 166 if self._show_lyrics else 192
        if new_size != self._cover_size:
            self._cover_size = new_size
            self.cover_lbl.set_cover_size(new_size, 16)
            self._refresh_cover_pixmap()

        self.btn_lyrics_toggle.blockSignals(True)
        self.btn_lyrics_toggle.setChecked(self._show_lyrics)
        self.btn_lyrics_toggle.setObjectName("AccentBtn" if self._show_lyrics else "ChipBtn")
        self.btn_lyrics_toggle.setProperty("active", self._show_lyrics)
        self.btn_lyrics_toggle.style().unpolish(self.btn_lyrics_toggle)
        self.btn_lyrics_toggle.style().polish(self.btn_lyrics_toggle)
        self.btn_lyrics_toggle.blockSignals(False)
        if self._theme is not None:
            col = accent_foreground_color(self._theme) if self._show_lyrics else self._theme.text_secondary
            self.btn_lyrics_toggle.setIcon(get_icon("lyrics", 13, col))
        self.hero.update()

    def _refresh_cover_pixmap(self) -> None:
        if self._current_art is not None and not self._current_art.isNull():
            self.cover_lbl.setPixmap(_round_cover_pixmap(self._current_art, self._cover_size, 16))
        else:
            self.cover_lbl.setPixmap(None)

    def _pick_lrc_file(self) -> None:
        self._on_dialog_state(True)
        try:
            path, _ = QFileDialog.getOpenFileName(
                self,
                "Importar archivo de letras .lrc",
                "",
                "Subtítulos LRC (*.lrc);;Todos (*.*)",
            )
        finally:
            self._on_dialog_state(False)
        if path:
            self._on_import_lrc(path)

    def _on_slider_pressed(self) -> None:
        self._seeking = True

    def _on_slider_released(self) -> None:
        self._seeking = False
        if self._duration_ms > 0:
            target = int((self.seek_slider.value() / 1000.0) * self._duration_ms)
            self._on_seek(target)

    def _copy_lyrics_clicked(self) -> None:
        current_only = bool(QGuiApplication.keyboardModifiers() & Qt.KeyboardModifier.ShiftModifier)
        text = self.lyrics_widget.get_copyable_text(current_only=current_only)
        if not text:
            return
        cb = QGuiApplication.clipboard()
        if cb is not None:
            cb.setText(text)
        if self._on_copy_lyrics is not None:
            self._on_copy_lyrics(text)

    def _refetch_lyrics_clicked(self) -> None:
        if self._on_refetch_lyrics is not None:
            self._on_refetch_lyrics()

    def _reset_offset_clicked(self) -> None:
        if self._on_reset_offset is not None:
            self._on_reset_offset()
        elif self._offset_ms != 0:
            self._on_offset_delta(-self._offset_ms)

    def _refresh_source_badge(self) -> None:
        has_multi = len(self._available_sessions) > 1 and self._on_select_session is not None
        if has_multi:
            self.source_badge.setText(f"{self._source_app_text} ▼")
            self.source_badge.setToolTip("Clic para cambiar fuente de audio")
        else:
            self.source_badge.setText(self._source_app_text)
            self.source_badge.setToolTip("Clic para enfocar app de música")

    def set_available_sessions(self, sessions: list[dict]) -> None:
        self._available_sessions = [dict(s) for s in sessions] if sessions else []
        self._refresh_source_badge()

    def _open_session_menu(self) -> None:
        if self._on_select_session is None:
            return
        menu = QMenu(self)
        if self._theme is not None:
            menu.setStyleSheet(build_stylesheet(self._theme))
        act_auto = QAction("Automática (Windows)", menu)
        act_auto.setCheckable(True)
        act_auto.setChecked(False)
        act_auto.triggered.connect(lambda: self._on_select_session(""))
        menu.addAction(act_auto)
        menu.addSeparator()
        for sess in self._available_sessions:
            aumid = str(sess.get("aumid") or "")
            label = str(sess.get("app_name") or aumid or "Reproductor")
            if sess.get("is_playing"):
                label = f"{label} ►"
            act = QAction(label, menu)
            act.setCheckable(True)
            act.setChecked(bool(sess.get("is_current")))
            act.triggered.connect(lambda _=False, a=aumid: self._on_select_session(a))
            menu.addAction(act)
        if self._on_focus_media_app is not None:
            menu.addSeparator()
            act_open = QAction("Abrir reproductor actual", menu)
            act_open.triggered.connect(self._on_focus_media_app)
            menu.addAction(act_open)
        self._on_dialog_state(True)
        try:
            pos = self.source_badge.mapToGlobal(self.source_badge.rect().bottomLeft())
            menu.exec(pos)
        finally:
            self._on_dialog_state(False)

    def eventFilter(self, obj, event) -> bool:
        if (
            event.type() == QEvent.Type.MouseButtonPress
            and event.button() == Qt.MouseButton.LeftButton
        ):
            if obj is getattr(self, "source_badge", None):
                if len(self._available_sessions) > 1 and self._on_select_session is not None:
                    self._open_session_menu()
                    return True
                if self._on_focus_media_app is not None:
                    self._on_focus_media_app()
                    return True
            elif obj is getattr(self, "cover_lbl", None) and self._on_focus_media_app is not None:
                self._on_focus_media_app()
                return True
        return super().eventFilter(obj, event)

    def apply_theme(self, theme: ThemeSpec) -> None:
        self._theme = theme
        is_dark = theme.is_dark
        btn_on_accent = accent_foreground_color(theme)
        fg_main = "#F5F5F7" if is_dark else "#141821"
        fg_sec = "#D8DDE8" if is_dark else "#4B5563"
        self.btn_prev.setIcon(get_icon("prev", 16, fg_main))
        self.btn_next.setIcon(get_icon("next", 16, fg_main))
        self.btn_play.setIcon(get_icon("play", 19, btn_on_accent))
        self.btn_vol_down.setIcon(get_icon("vol_down", 14, fg_sec))
        self.btn_vol_mute.setIcon(get_icon("vol_mute", 14, fg_sec))
        self.btn_vol_up.setIcon(get_icon("vol_up", 14, fg_sec))
        self.btn_open_app.setIcon(get_icon("expand_out", 12, fg_main))
        self.btn_copy_lyrics.setIcon(get_icon("copy", 13, fg_sec))
        self.btn_refetch_lyrics.setIcon(get_icon("refresh", 13, fg_sec))
        lyr_col = btn_on_accent if self._show_lyrics else fg_main
        self.btn_lyrics_toggle.setIcon(get_icon("lyrics", 13, lyr_col))

        if theme.is_album_aura:
            self.cover_lbl.set_aura_colors(self._aura_primary, self._aura_secondary, is_dark=is_dark)
            self.lyrics_widget.set_aura_color(self._aura_primary)
        else:
            acc = parse_css_color(theme.accent, "#E0526D")
            self.cover_lbl.set_aura_colors(acc, acc.darker(135), is_dark=is_dark)
            self.lyrics_widget.set_aura_color(acc)
        self._refresh_cover_pixmap()
        self.lyrics_widget.set_theme(theme)
        self.hero.set_theme(theme)

    def update_state(self, snap: MediaSnapshot, artwork: Optional[QImage], theme: ThemeSpec) -> None:
        self._theme = theme
        self._raw_title = snap.title
        self.title_lbl.setText(snap.title)
        self.artist_lbl.setText(snap.artist or "Abre Spotify, YouTube o tu navegador")
        self._source_app_text = "En espera" if snap.source == "none" else (snap.app_name or "Sistema")
        self._refresh_source_badge()

        btn_on_accent = accent_foreground_color(theme)
        self.btn_play.setIcon(get_icon("pause" if snap.is_playing else "play", 19, btn_on_accent))

        if theme.is_album_aura:
            self.cover_lbl.set_aura_colors(self._aura_primary, self._aura_secondary, is_dark=theme.is_dark)
        else:
            acc = parse_css_color(theme.accent, "#E0526D")
            self.cover_lbl.set_aura_colors(acc, acc.darker(135), is_dark=theme.is_dark)

        art_key = artwork.cacheKey() if (artwork is not None and not artwork.isNull()) else None
        if art_key != self._last_art_key:
            self._last_art_key = art_key
            self._current_art = artwork
            self._refresh_cover_pixmap()
        elif art_key is None and self._current_art is not None:
            self._current_art = None
            self._refresh_cover_pixmap()

    def update_position(self, pos_ms: int, dur_ms: int) -> None:
        self._duration_ms = max(0, dur_ms)
        self.pos_lbl.setText(_fmt_ms(pos_ms))
        self.dur_lbl.setText(_fmt_ms(dur_ms))
        if not self._seeking and dur_ms > 0:
            val = int((pos_ms / dur_ms) * 1000)
            self.seek_slider.setValue(max(0, min(1000, val)))

    def update_offset_display(self, offset_ms: int) -> None:
        self._offset_ms = int(offset_ms)
        self.offset_lbl.setText(f"Sincronización: {self._offset_ms / 1000.0:+.1f}s")
        self.btn_offset_reset.setVisible(self._offset_ms != 0)

    def update_lyrics_view(
        self, lines: list[LyricLine], plain_lyrics: str, offset_ms: int, source_label: str
    ) -> None:
        self.lyrics_status_lbl.setText(source_label)
        self.update_offset_display(offset_ms)
        self.lyrics_widget.set_lyrics(lines, plain_lyrics, source_label)

    def cleanup(self) -> None:
        """Detiene animaciones y timers internos antes de destruir MusicTab."""
        if hasattr(self, "lyrics_widget") and self.lyrics_widget is not None:
            self.lyrics_widget.cleanup()
