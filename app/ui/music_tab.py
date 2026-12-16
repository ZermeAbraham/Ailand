"""Pestaña de Música estilo Big Picture con carátula difuminada de fondo y letras centradas."""

from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import QEasingCurve, QEvent, QPointF, QRectF, Qt, QVariantAnimation, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from app.glass import make_blurred_backdrop
from app.icons import get_icon
from app.services.lyrics_service import LyricLine
from app.services.media_service import MediaSnapshot
from app.themes import ThemeSpec, accent_foreground_color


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
    """Lienzo fluido QPainter para letras centradas vertical y horizontalmente."""

    seek_requested = Signal(int)  # time_ms

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._lines: list[LyricLine] = []
        self._plain_lines: list[str] = []
        self._status_msg = "Sin letras sincronizadas para esta pista."
        self._active_idx = -1
        self._scroll_y = 0.0
        self._line_height = 40.0
        self._theme: Optional[ThemeSpec] = None
        self.setMinimumHeight(240)
        self.setMouseTracking(True)

        self._scroll_anim = QVariantAnimation(self)
        self._scroll_anim.setDuration(240)
        self._scroll_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._scroll_anim.valueChanged.connect(self._on_scroll_val)

    def _on_scroll_val(self, val: float) -> None:
        self._scroll_y = float(val)
        self.update()

    def _center_scroll_for_index(self, idx: int) -> float:
        h = max(1.0, float(self.height()))
        lh = self._line_height
        return idx * lh + lh * 0.5 - h * 0.5

    def set_theme(self, theme: ThemeSpec) -> None:
        self._theme = theme
        self.update()

    def set_lyrics(self, lines: list[LyricLine], plain_lyrics: str = "", status_msg: str = "") -> None:
        self._lines = list(lines)
        self._plain_lines = [r.strip() for r in plain_lyrics.splitlines() if r.strip()] if plain_lyrics else []
        self._status_msg = status_msg or "Sin letras sincronizadas para esta pista."
        self._active_idx = -1
        self._scroll_anim.stop()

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
        self._scroll_anim.stop()
        self._scroll_y = max(min_s, min(max_s, self._scroll_y + delta))
        self.update()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._lines:
            idx = int((event.position().y() + self._scroll_y) // self._line_height)
            if 0 <= idx < len(self._lines):
                self.seek_requested.emit(self._lines[idx].time_ms)
                return
        super().mousePressEvent(event)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        text_primary = QColor(self._theme.text_primary if self._theme else "#F8FBFF")
        text_sec = QColor(self._theme.text_secondary if self._theme else "#CBD5E1")
        text_muted = QColor(self._theme.text_muted if self._theme else "#94A3B8")

        if not self._lines and not self._plain_lines:
            f = QFont("Segoe UI", 13)
            f.setPixelSize(13)
            p.setFont(f)
            p.setPen(text_muted)
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self._status_msg)
            p.end()
            return

        display_list = [l.text for l in self._lines] if self._lines else self._plain_lines
        h = max(1.0, float(self.height()))
        lh = self._line_height
        y_start = -self._scroll_y

        for i, line_txt in enumerate(display_list):
            y = y_start + i * lh
            if y + lh < 0 or y > h:
                continue

            row_rect = QRectF(8.0, y, self.width() - 16.0, lh)
            line_center = y + lh * 0.5
            fade = max(0.18, min(1.0, 1.0 - abs(line_center - h * 0.5) / (h * 0.55)))

            is_active = bool(self._lines) and (i == self._active_idx)
            is_near = bool(self._lines) and (abs(i - self._active_idx) == 1)

            if is_active:
                f = QFont("Segoe UI", 17)
                f.setPixelSize(17)
                f.setBold(True)
                p.setFont(f)
                col = QColor(text_primary)
                col.setAlpha(int(col.alpha() * fade))
                p.setPen(col)
            else:
                f = QFont("Segoe UI", 14 if (is_near or not self._lines) else 13)
                f.setPixelSize(14 if (is_near or not self._lines) else 13)
                p.setFont(f)
                col = QColor(text_sec if (is_near or not self._lines) else text_muted)
                col.setAlpha(int(col.alpha() * fade))
                p.setPen(col)

            elided = p.fontMetrics().elidedText(
                line_txt, Qt.TextElideMode.ElideRight, max(20, int(row_rect.width() - 24))
            )
            p.drawText(row_rect, Qt.AlignmentFlag.AlignCenter, elided)

        p.end()


class PlayerHeroPanel(QWidget):
    """Panel estilo Steam Big Picture con carátula grande centrada y fondo difuminado del álbum."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._theme: Optional[ThemeSpec] = None
        self._backdrop: Optional[QPixmap] = None
        self._scaled_cache: Optional[QPixmap] = None
        self._scaled_cache_key: tuple[int, int, int] = (0, 0, 0)
        self.cover_lbl: Optional[QLabel] = None

    def set_theme(self, theme: ThemeSpec) -> None:
        self._theme = theme
        self.update()

    def set_backdrop(self, backdrop: Optional[QPixmap]) -> None:
        self._backdrop = backdrop
        self._scaled_cache = None
        self._scaled_cache_key = (0, 0, 0)
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        radius = float(self._theme.card_radius if self._theme else 15)
        clip = QPainterPath()
        clip.addRoundedRect(rect, radius, radius)

        p.save()
        p.setClipPath(clip)

        bg_col = QColor(self._theme.surface_alt if self._theme else "#0B0E18")
        p.fillRect(rect, bg_col)

        if self._backdrop is not None and not self._backdrop.isNull():
            w, h = max(1, self.width()), max(1, self.height())
            key = (self._backdrop.cacheKey(), w, h)
            if self._scaled_cache is None or self._scaled_cache_key != key:
                self._scaled_cache = self._backdrop.scaled(
                    w,
                    h,
                    Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                    Qt.TransformationMode.SmoothTransformation,
                )
                self._scaled_cache_key = key
            px = self._scaled_cache
            if px is not None and not px.isNull():
                p.drawPixmap((w - px.width()) // 2, (h - px.height()) // 2, px)

        # Oscurecimiento vertical para legibilidad + viñeta radial
        v_grad = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        v_grad.setColorAt(0.0, QColor(0, 0, 0, 70))
        v_grad.setColorAt(1.0, QColor(0, 0, 0, 175))
        p.fillRect(rect, v_grad)

        vignette = QRadialGradient(
            QPointF(rect.center().x(), rect.center().y() - rect.height() * 0.08),
            max(rect.width(), rect.height()) * 0.68,
        )
        vignette.setColorAt(0.0, QColor(0, 0, 0, 0))
        vignette.setColorAt(1.0, QColor(0, 0, 0, 95))
        p.fillRect(rect, vignette)

        # Sombra suave detrás de la carátula centrada
        if self.cover_lbl is not None and self.cover_lbl.isVisible():
            cg = QRectF(self.cover_lbl.geometry())
            for step, alpha in ((10, 8), (7, 16), (4, 28), (2, 40)):
                sr = cg.adjusted(-step, -step + 3, step, step + 3)
                sp = QPainterPath()
                sp.addRoundedRect(sr, 16 + step * 0.5, 16 + step * 0.5)
                p.fillPath(sp, QColor(0, 0, 0, alpha))

        p.restore()

        border_col = QColor(self._theme.border_color if self._theme else "rgba(255,255,255,34)")
        p.setPen(QPen(border_col, 1.0))
        p.drawRoundedRect(rect, radius, radius)
        p.end()


class MusicTab(QWidget):
    """Vista de reproducción estilo Big Picture con letras sincronizadas centradas."""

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
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._on_seek = on_seek
        self._on_import_lrc = on_import_lrc
        self._on_dialog_state = on_dialog_state
        self._on_toggle_lyrics = on_toggle_lyrics
        self._on_focus_media_app = on_focus_media_app
        self._duration_ms = 0
        self._seeking = False
        self._show_lyrics = bool(show_lyrics)
        self._cover_size = 168 if self._show_lyrics else 184
        self._last_art_key: Optional[int] = None
        self._current_art: Optional[QImage] = None
        self._raw_title = "Sin reproducción"
        self._theme: Optional[ThemeSpec] = None

        root = QHBoxLayout(self)
        root.setContentsMargins(2, 2, 2, 2)
        root.setSpacing(12)

        # ── Panel Hero: Reproductor centrado estilo Steam Big Picture ────────
        self.hero = PlayerHeroPanel()
        self.hero.setMaximumWidth(400 if self._show_lyrics else 16777215)
        hl = QVBoxLayout(self.hero)
        hl.setContentsMargins(16, 12, 16, 14)
        hl.setSpacing(6)

        # Fila superior: fuente SMTC a la izquierda + botón Letras a la derecha
        top_row = QHBoxLayout()
        top_row.setSpacing(6)
        self.source_badge = QLabel("En espera")
        self.source_badge.setObjectName("Badge")
        if self._on_focus_media_app is not None:
            self.source_badge.setCursor(Qt.CursorShape.PointingHandCursor)
            self.source_badge.setToolTip("Clic para enfocar app de música")
            self.source_badge.installEventFilter(self)
        self.btn_lyrics_toggle = QPushButton("Letras")
        self.btn_lyrics_toggle.setObjectName("ChipBtn")
        self.btn_lyrics_toggle.setCheckable(True)
        self.btn_lyrics_toggle.setChecked(self._show_lyrics)
        self.btn_lyrics_toggle.setProperty("active", self._show_lyrics)
        self.btn_lyrics_toggle.clicked.connect(self._on_lyrics_btn_clicked)
        top_row.addWidget(self.source_badge)
        top_row.addStretch()
        top_row.addWidget(self.btn_lyrics_toggle)
        hl.addLayout(top_row)

        # Columna central (máx. 380px) para centrar todo cuando se oculten las letras
        center_wrap = QWidget()
        center_wrap.setMaximumWidth(380)
        center_wrap.setStyleSheet("background: transparent;")
        cl = QVBoxLayout(center_wrap)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(5)

        self.cover_lbl = QLabel()
        self.cover_lbl.setFixedSize(self._cover_size, self._cover_size)
        self.cover_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        if self._on_focus_media_app is not None:
            self.cover_lbl.setCursor(Qt.CursorShape.PointingHandCursor)
            self.cover_lbl.setToolTip("Clic para enfocar app de música")
            self.cover_lbl.installEventFilter(self)
        self.hero.cover_lbl = self.cover_lbl
        cl.addWidget(self.cover_lbl, 0, Qt.AlignmentFlag.AlignHCenter)

        self.title_lbl = QLabel("Sin reproducción")
        self.title_lbl.setObjectName("TitleMd")
        self.title_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.title_lbl.setStyleSheet("font-size: 16px; font-weight: 700;")

        self.artist_lbl = QLabel("Abre Spotify, YouTube o tu navegador")
        self.artist_lbl.setObjectName("Subtitle")
        self.artist_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        cl.addWidget(self.title_lbl)
        cl.addWidget(self.artist_lbl)

        self.seek_slider = QSlider(Qt.Orientation.Horizontal)
        self.seek_slider.setRange(0, 1000)
        self.seek_slider.sliderPressed.connect(self._on_slider_pressed)
        self.seek_slider.sliderReleased.connect(self._on_slider_released)
        cl.addWidget(self.seek_slider)

        time_row = QHBoxLayout()
        self.pos_lbl = QLabel("0:00")
        self.pos_lbl.setObjectName("Muted")
        self.dur_lbl = QLabel("0:00")
        self.dur_lbl.setObjectName("Muted")
        time_row.addWidget(self.pos_lbl)
        time_row.addStretch()
        time_row.addWidget(self.dur_lbl)
        cl.addLayout(time_row)

        ctrl_row = QHBoxLayout()
        ctrl_row.setSpacing(12)
        ctrl_row.addStretch()
        self.btn_prev = QPushButton()
        self.btn_prev.setObjectName("GhostBtn")
        self.btn_prev.setFixedSize(36, 36)
        self.btn_prev.clicked.connect(on_prev)

        self.btn_play = QPushButton()
        self.btn_play.setObjectName("AccentBtn")
        self.btn_play.setFixedSize(48, 48)
        self.btn_play.setStyleSheet("border-radius: 24px;")
        self.btn_play.clicked.connect(on_play_pause)

        self.btn_next = QPushButton()
        self.btn_next.setObjectName("GhostBtn")
        self.btn_next.setFixedSize(36, 36)
        self.btn_next.clicked.connect(on_next)

        ctrl_row.addWidget(self.btn_prev)
        ctrl_row.addWidget(self.btn_play)
        ctrl_row.addWidget(self.btn_next)
        ctrl_row.addStretch()
        cl.addLayout(ctrl_row)

        vol_row = QHBoxLayout()
        vol_row.setSpacing(6)
        vol_row.addStretch()
        self.btn_vol_down = QPushButton()
        self.btn_vol_down.setObjectName("GhostBtn")
        self.btn_vol_down.setFixedSize(26, 26)
        self.btn_vol_down.setToolTip("Bajar volumen del sistema")
        self.btn_vol_down.clicked.connect(lambda: on_volume_action("down"))

        self.btn_vol_mute = QPushButton()
        self.btn_vol_mute.setObjectName("GhostBtn")
        self.btn_vol_mute.setFixedSize(26, 26)
        self.btn_vol_mute.setToolTip("Silenciar volumen del sistema")
        self.btn_vol_mute.clicked.connect(lambda: on_volume_action("mute"))

        self.btn_vol_up = QPushButton()
        self.btn_vol_up.setObjectName("GhostBtn")
        self.btn_vol_up.setFixedSize(26, 26)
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

        # ── Columna Derecha: Letras Sincronizadas Centradas ──────────────────
        self.lyrics_card = QFrame()
        self.lyrics_card.setObjectName("Card")
        rl = QVBoxLayout(self.lyrics_card)
        rl.setContentsMargins(12, 10, 12, 10)
        rl.setSpacing(6)

        l_hdr = QHBoxLayout()
        l_title = QLabel("Letras")
        l_title.setObjectName("TitleMd")
        self.lyrics_status_lbl = QLabel("Listo")
        self.lyrics_status_lbl.setObjectName("Muted")
        l_hdr.addWidget(l_title)
        l_hdr.addStretch()
        l_hdr.addWidget(self.lyrics_status_lbl)
        rl.addLayout(l_hdr)

        self.lyrics_widget = SyncedLyricsWidget()
        self.lyrics_widget.seek_requested.connect(on_seek)
        rl.addWidget(self.lyrics_widget, 1)

        offset_row = QHBoxLayout()
        self.offset_lbl = QLabel("Sincronización: 0.0s")
        self.offset_lbl.setObjectName("Muted")
        btn_minus = QPushButton("-0.5s")
        btn_minus.setObjectName("ChipBtn")
        btn_minus.clicked.connect(lambda: on_offset_delta(-500))
        btn_plus = QPushButton("+0.5s")
        btn_plus.setObjectName("ChipBtn")
        btn_plus.clicked.connect(lambda: on_offset_delta(500))
        btn_lrc = QPushButton("Cargar .lrc")
        btn_lrc.setObjectName("ChipBtn")
        btn_lrc.clicked.connect(self._pick_lrc_file)
        offset_row.addWidget(self.offset_lbl)
        offset_row.addStretch()
        offset_row.addWidget(btn_minus)
        offset_row.addWidget(btn_plus)
        offset_row.addWidget(btn_lrc)
        rl.addLayout(offset_row)

        root.addWidget(self.lyrics_card, 1)
        self.lyrics_card.setVisible(self._show_lyrics)

    def _on_lyrics_btn_clicked(self) -> None:
        self._on_toggle_lyrics(not self._show_lyrics)

    def set_lyrics_visible(self, visible: bool) -> None:
        self._show_lyrics = bool(visible)
        self.lyrics_card.setVisible(self._show_lyrics)
        self.hero.setMaximumWidth(400 if self._show_lyrics else 16777215)
        if isinstance(self.layout(), QHBoxLayout):
            self.layout().setStretchFactor(self.hero, 0 if self._show_lyrics else 1)

        new_size = 168 if self._show_lyrics else 184
        if new_size != self._cover_size:
            self._cover_size = new_size
            self.cover_lbl.setFixedSize(new_size, new_size)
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
            accent = self._theme.accent if self._theme else "#C084FC"
            self.cover_lbl.setPixmap(get_icon("music", 48, accent).pixmap(48, 48))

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

    def eventFilter(self, obj, event) -> bool:
        if (
            self._on_focus_media_app is not None
            and event.type() == QEvent.Type.MouseButtonPress
            and event.button() == Qt.MouseButton.LeftButton
            and obj in (getattr(self, "cover_lbl", None), getattr(self, "source_badge", None))
        ):
            self._on_focus_media_app()
            return True
        return super().eventFilter(obj, event)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._update_elided_title()

    def _update_elided_title(self) -> None:
        avail = max(180, min(360, self.hero.width() - 40))
        elided = self.title_lbl.fontMetrics().elidedText(
            self._raw_title, Qt.TextElideMode.ElideRight, avail
        )
        self.title_lbl.setText(elided)

    def apply_theme(self, theme: ThemeSpec) -> None:
        self._theme = theme
        btn_on_accent = accent_foreground_color(theme)
        self.btn_prev.setIcon(get_icon("prev", 16, theme.text_primary))
        self.btn_next.setIcon(get_icon("next", 16, theme.text_primary))
        self.btn_play.setIcon(get_icon("play", 20, btn_on_accent))
        self.btn_vol_down.setIcon(get_icon("vol_down", 14, theme.text_secondary))
        self.btn_vol_mute.setIcon(get_icon("vol_mute", 14, theme.text_secondary))
        self.btn_vol_up.setIcon(get_icon("vol_up", 14, theme.text_secondary))
        lyr_col = btn_on_accent if self._show_lyrics else theme.text_secondary
        self.btn_lyrics_toggle.setIcon(get_icon("lyrics", 13, lyr_col))
        self.cover_lbl.setStyleSheet(
            f"background-color: rgba(10, 14, 24, 110); border-radius: 16px; border: 1px solid {theme.border_color};"
        )
        self._refresh_cover_pixmap()
        self.lyrics_widget.set_theme(theme)
        self.hero.set_theme(theme)

    def update_state(self, snap: MediaSnapshot, artwork: Optional[QImage], theme: ThemeSpec) -> None:
        self._theme = theme
        self._raw_title = snap.title
        self._update_elided_title()
        self.artist_lbl.setText(snap.artist or "Abre Spotify, YouTube o tu navegador")
        src_text = "En espera" if snap.source == "none" else (snap.app_name or "Sistema")
        self.source_badge.setText(src_text)

        btn_on_accent = accent_foreground_color(theme)
        self.btn_play.setIcon(get_icon("pause" if snap.is_playing else "play", 20, btn_on_accent))

        art_key = artwork.cacheKey() if (artwork is not None and not artwork.isNull()) else None
        if art_key != self._last_art_key:
            self._last_art_key = art_key
            self._current_art = artwork
            self._refresh_cover_pixmap()
            self.hero.set_backdrop(make_blurred_backdrop(artwork) if art_key is not None else None)
        elif art_key is None and self._current_art is not None:
            self._current_art = None
            self._refresh_cover_pixmap()
            self.hero.set_backdrop(None)

    def update_position(self, pos_ms: int, dur_ms: int) -> None:
        self._duration_ms = max(0, dur_ms)
        self.pos_lbl.setText(_fmt_ms(pos_ms))
        self.dur_lbl.setText(_fmt_ms(dur_ms))
        if not self._seeking and dur_ms > 0:
            val = int((pos_ms / dur_ms) * 1000)
            self.seek_slider.setValue(max(0, min(1000, val)))

    def update_lyrics_view(
        self, lines: list[LyricLine], plain_lyrics: str, offset_ms: int, source_label: str
    ) -> None:
        self.lyrics_status_lbl.setText(source_label)
        self.offset_lbl.setText(f"Sincronización: {offset_ms / 1000.0:+.1f}s")
        self.lyrics_widget.set_lyrics(lines, plain_lyrics, source_label)
