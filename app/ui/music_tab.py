"""Pestaña de Música y Letras con superficie unificada, resplandor difuso y sin franjas de fondo."""

from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import QEasingCurve, QEvent, QRectF, Qt, QVariantAnimation, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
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
    QPushButton,
    QSizePolicy,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from app.glass import extract_album_palette_and_wash, make_radial_glow_pixmap
from app.icons import get_icon
from app.services.lyrics_service import LyricLine
from app.services.media_service import MediaSnapshot
from app.theme_tokens import resolve_tokens
from app.themes import ThemeSpec


def _fmt_ms(ms: int) -> str:
    sec = max(0, int(ms // 1000))
    m, s = divmod(sec, 60)
    return f"{m}:{s:02d}"


def _round_cover_pixmap(img: QImage, size: int, radius: int = 12) -> QPixmap:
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
    """Lienzo fluido QPainter para letras centradas con halo difuso en verso activo."""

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
        self._glow_color: QColor = QColor("#FFFFFF")
        self._glow_alpha: float = 0.20
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAutoFillBackground(False)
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
        tk = resolve_tokens(theme)
        self._glow_alpha = float(tk.get("accent_glow_alpha", 0.20))
        self.update()

    def set_album_color(self, color: Optional[QColor]) -> None:
        if color is not None and color.isValid():
            self._glow_color = QColor(color)
        else:
            self._glow_color = QColor("#FFFFFF")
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

        tk = resolve_tokens(self._theme) if self._theme else resolve_tokens("dynamic_oled")
        text_sec = QColor(tk["text_secondary"])
        text_muted = QColor(tk["text_tertiary"])

        if not self._lines and not self._plain_lines:
            f = QFont("Segoe UI Variable", 13)
            f.setPixelSize(13)
            p.setFont(f)
            p.setPen(text_muted)
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self._status_msg)
            p.end()
            return

        display_list = [ln.text for ln in self._lines] if self._lines else self._plain_lines
        h = max(1.0, float(self.height()))
        lh = self._line_height
        y_start = -self._scroll_y

        for i, line_txt in enumerate(display_list):
            y = y_start + i * lh
            if y + lh < 0 or y > h:
                continue

            row_rect = QRectF(8.0, y, self.width() - 16.0, lh)
            line_center = y + lh * 0.5
            fade = max(0.14, min(1.0, 1.0 - abs(line_center - h * 0.5) / (h * 0.52)))

            is_active = bool(self._lines) and (i == self._active_idx)
            is_near = bool(self._lines) and (abs(i - self._active_idx) == 1)

            if is_active:
                # Halo difuso sutil del color del álbum detrás del verso activo
                halo_alpha = int(255 * self._glow_alpha * 0.72 * fade)
                if halo_alpha > 2:
                    halo = QRadialGradient(row_rect.center(), max(80.0, row_rect.width() * 0.44))
                    gc = self._glow_color
                    halo.setColorAt(0.0, QColor(gc.red(), gc.green(), gc.blue(), halo_alpha))
                    halo.setColorAt(0.55, QColor(gc.red(), gc.green(), gc.blue(), int(halo_alpha * 0.35)))
                    halo.setColorAt(1.0, QColor(0, 0, 0, 0))
                    p.fillRect(row_rect.adjusted(-20.0, -14.0, 20.0, 14.0), halo)

                f = QFont("Segoe UI Variable", 17)
                f.setPixelSize(17)
                f.setBold(True)
                p.setFont(f)
                col = QColor("#FFFFFF")
                col.setAlpha(int(255 * fade))
                p.setPen(col)
            else:
                f = QFont("Segoe UI Variable", 14 if (is_near or not self._lines) else 13)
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
    """Panel transparente del reproductor: solo dibuja el resplandor difuso 64x64 detrás de la portada."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._theme: Optional[ThemeSpec] = None
        self._glow_px: Optional[QPixmap] = None
        self._glow_alpha: float = 0.20
        self.cover_lbl: Optional[QLabel] = None
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAutoFillBackground(False)
        self.setStyleSheet("background: transparent; border: none;")

    def set_theme(self, theme: ThemeSpec) -> None:
        self._theme = theme
        tk = resolve_tokens(theme)
        self._glow_alpha = float(tk.get("accent_glow_alpha", 0.20))
        self.update()

    def set_glow_color(self, color: Optional[QColor]) -> None:
        if color is not None and color.isValid():
            self._glow_px = make_radial_glow_pixmap(color, size=64, peak_alpha=0.92)
        else:
            self._glow_px = None
        self.update()

    def paintEvent(self, _event) -> None:
        if self._glow_px is None or self._glow_px.isNull() or self.cover_lbl is None:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        p.setOpacity(self._glow_alpha)
        cg = self.cover_lbl.mapTo(self, self.cover_lbl.rect().center())
        r = max(92.0, self.cover_lbl.width() * 0.92)
        p.drawPixmap(
            QRectF(cg.x() - r, cg.y() - r, r * 2.0, r * 2.0),
            self._glow_px,
            QRectF(self._glow_px.rect()),
        )
        p.end()


class MusicTab(QWidget):
    """Vista unificada de Música y Letras sobre una sola superficie continua."""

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
        self._cover_size = 168 if self._show_lyrics else 188
        self._last_art_key: Optional[int] = None
        self._current_art: Optional[QImage] = None
        self._raw_title = "Sin reproducción"
        self._theme: Optional[ThemeSpec] = None

        self.setAutoFillBackground(False)
        self.setStyleSheet("background: transparent; border: none;")

        root = QHBoxLayout(self)
        root.setContentsMargins(4, 2, 4, 2)
        root.setSpacing(14)

        # ── Columna Izquierda (~35%): Reproductor limpio sin caja negra propia ─
        self.hero = PlayerHeroPanel()
        self.hero.setMaximumWidth(315 if self._show_lyrics else 16777215)
        hl = QVBoxLayout(self.hero)
        hl.setContentsMargins(8, 6, 8, 6)
        hl.setSpacing(6)

        top_row = QHBoxLayout()
        top_row.setSpacing(6)
        self.source_badge = QLabel("En espera")
        self.source_badge.setObjectName("Badge")
        if self._on_focus_media_app is not None:
            self.source_badge.setCursor(Qt.CursorShape.PointingHandCursor)
            self.source_badge.setToolTip("Clic para enfocar app de música")
            self.source_badge.installEventFilter(self)

        self.btn_open_app = QPushButton("Abrir app")
        self.btn_open_app.setObjectName("ChipBtn")
        self.btn_open_app.setCursor(Qt.CursorShape.PointingHandCursor)
        if self._on_focus_media_app is not None:
            self.btn_open_app.clicked.connect(self._on_focus_media_app)
        else:
            self.btn_open_app.setVisible(False)

        self.btn_lyrics_toggle = QPushButton("Letras")
        self.btn_lyrics_toggle.setObjectName("ChipBtn")
        self.btn_lyrics_toggle.setCheckable(True)
        self.btn_lyrics_toggle.setChecked(self._show_lyrics)
        self.btn_lyrics_toggle.setProperty("active", self._show_lyrics)
        self.btn_lyrics_toggle.clicked.connect(self._on_lyrics_btn_clicked)

        top_row.addWidget(self.source_badge)
        top_row.addWidget(self.btn_open_app)
        top_row.addStretch()
        top_row.addWidget(self.btn_lyrics_toggle)
        hl.addLayout(top_row)

        center_wrap = QWidget()
        center_wrap.setMaximumWidth(360)
        center_wrap.setAutoFillBackground(False)
        center_wrap.setStyleSheet("background: transparent; border: none;")
        cl = QVBoxLayout(center_wrap)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(6)

        self.cover_lbl = QLabel()
        self.cover_lbl.setFixedSize(self._cover_size, self._cover_size)
        self.cover_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.cover_lbl.setAutoFillBackground(False)
        self.cover_lbl.setStyleSheet("background: transparent; border: none; border-radius: 12px;")
        if self._on_focus_media_app is not None:
            self.cover_lbl.setCursor(Qt.CursorShape.PointingHandCursor)
            self.cover_lbl.setToolTip("Clic para enfocar app de música")
            self.cover_lbl.installEventFilter(self)
        self.hero.cover_lbl = self.cover_lbl
        cl.addWidget(self.cover_lbl, 0, Qt.AlignmentFlag.AlignHCenter)

        self.title_lbl = QLabel("Sin reproducción")
        self.title_lbl.setObjectName("TitleMd")
        self.title_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.title_lbl.setAutoFillBackground(False)
        self.title_lbl.setStyleSheet("font-size: 16px; font-weight: 700; background: transparent; border: none;")

        self.artist_lbl = QLabel("Abre Spotify, YouTube o tu navegador")
        self.artist_lbl.setObjectName("Subtitle")
        self.artist_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.artist_lbl.setAutoFillBackground(False)
        self.artist_lbl.setStyleSheet("background: transparent; border: none;")
        self.artist_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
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
        self.pos_lbl.setAutoFillBackground(False)
        self.pos_lbl.setStyleSheet("background: transparent; border: none;")
        self.dur_lbl = QLabel("0:00")
        self.dur_lbl.setObjectName("Muted")
        self.dur_lbl.setAutoFillBackground(False)
        self.dur_lbl.setStyleSheet("background: transparent; border: none;")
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
        self.btn_play.setFixedSize(46, 46)
        self.btn_play.setStyleSheet("padding: 0px; border-radius: 23px;")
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

        # Divisor vertical fino de 1px compartiendo el mismo lienzo continuo
        self.col_divider = QFrame()
        self.col_divider.setObjectName("Divider")
        self.col_divider.setFixedWidth(1)
        self.col_divider.setVisible(self._show_lyrics)
        root.addWidget(self.col_divider)

        # ── Columna Derecha (~65%): Letras sobre la misma superficie ────────
        self.lyrics_card = QWidget()
        self.lyrics_card.setAutoFillBackground(False)
        self.lyrics_card.setStyleSheet("background: transparent; border: none;")
        rl = QVBoxLayout(self.lyrics_card)
        rl.setContentsMargins(6, 6, 8, 6)
        rl.setSpacing(6)

        l_hdr = QHBoxLayout()
        l_title = QLabel("Letras")
        l_title.setObjectName("TitleMd")
        self.lyrics_status_lbl = QLabel("Sincronizada")
        self.lyrics_status_lbl.setObjectName("Muted")
        l_hdr.addWidget(l_title)
        l_hdr.addStretch()
        l_hdr.addWidget(self.lyrics_status_lbl)
        rl.addLayout(l_hdr)

        self.lyrics_widget = SyncedLyricsWidget()
        self.lyrics_widget.seek_requested.connect(on_seek)
        rl.addWidget(self.lyrics_widget, 1)

        offset_row = QHBoxLayout()
        offset_row.setSpacing(6)
        self.offset_lbl = QLabel("Sincronización: +0.0s")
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
        self.col_divider.setVisible(self._show_lyrics)
        self.hero.setMaximumWidth(315 if self._show_lyrics else 16777215)
        if isinstance(self.layout(), QHBoxLayout):
            self.layout().setStretchFactor(self.hero, 0 if self._show_lyrics else 1)

        new_size = 168 if self._show_lyrics else 188
        if new_size != self._cover_size:
            self._cover_size = new_size
            self.cover_lbl.setFixedSize(new_size, new_size)
            self._refresh_cover_pixmap()

        self.btn_lyrics_toggle.blockSignals(True)
        self.btn_lyrics_toggle.setChecked(self._show_lyrics)
        self.btn_lyrics_toggle.setProperty("active", self._show_lyrics)
        self.btn_lyrics_toggle.style().unpolish(self.btn_lyrics_toggle)
        self.btn_lyrics_toggle.style().polish(self.btn_lyrics_toggle)
        self.btn_lyrics_toggle.blockSignals(False)

        tk = resolve_tokens(self._theme) if self._theme is not None else resolve_tokens("dynamic_oled")
        col = str(tk["btn_primary_fg"]) if self._show_lyrics else str(tk["text_secondary"])
        self.btn_lyrics_toggle.setIcon(get_icon("lyrics", 13, col))
        self.hero.update()

    def _refresh_cover_pixmap(self) -> None:
        if self._current_art is not None and not self._current_art.isNull():
            self.cover_lbl.setPixmap(_round_cover_pixmap(self._current_art, self._cover_size, 12))
        else:
            tk = resolve_tokens(self._theme) if self._theme else resolve_tokens("dynamic_oled")
            self.cover_lbl.setPixmap(get_icon("music", 46, str(tk["text_secondary"])).pixmap(46, 46))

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
        avail = max(160, min(320, self.hero.width() - 32))
        elided = self.title_lbl.fontMetrics().elidedText(
            self._raw_title, Qt.TextElideMode.ElideRight, avail
        )
        self.title_lbl.setText(elided)

    def apply_theme(self, theme: ThemeSpec) -> None:
        self._theme = theme
        tk = resolve_tokens(theme)
        btn_fg = str(tk["btn_primary_fg"])
        txt_p = str(tk["text_primary"])
        txt_s = str(tk["text_secondary"])

        self.btn_prev.setIcon(get_icon("prev", 16, txt_p))
        self.btn_next.setIcon(get_icon("next", 16, txt_p))
        self.btn_play.setIcon(get_icon("play", 18, btn_fg))
        self.btn_open_app.setIcon(get_icon("external_link", 12, txt_s))
        self.btn_vol_down.setIcon(get_icon("vol_down", 14, txt_s))
        self.btn_vol_mute.setIcon(get_icon("vol_mute", 14, txt_s))
        self.btn_vol_up.setIcon(get_icon("vol_up", 14, txt_s))
        lyr_col = btn_fg if self._show_lyrics else txt_s
        self.btn_lyrics_toggle.setIcon(get_icon("lyrics", 13, lyr_col))
        self.cover_lbl.setStyleSheet("background: transparent; border: none; border-radius: 12px;")
        self._refresh_cover_pixmap()
        self.lyrics_widget.set_theme(theme)
        self.hero.set_theme(theme)

    def update_state(self, snap: MediaSnapshot, artwork: Optional[QImage], theme: ThemeSpec) -> None:
        self._theme = theme
        tk = resolve_tokens(theme)
        self._raw_title = snap.title
        self._update_elided_title()
        art_txt = snap.artist or "Abre Spotify, YouTube o tu navegador"
        self.artist_lbl.setText(
            self.artist_lbl.fontMetrics().elidedText(art_txt, Qt.TextElideMode.ElideRight, 260)
        )
        src_text = "En espera" if snap.source == "none" else (snap.app_name or "Sistema")
        self.source_badge.setText(src_text)

        self.btn_play.setIcon(get_icon("pause" if snap.is_playing else "play", 18, str(tk["btn_primary_fg"])))

        art_key = artwork.cacheKey() if (artwork is not None and not artwork.isNull()) else None
        if art_key != self._last_art_key:
            self._last_art_key = art_key
            self._current_art = artwork
            self._refresh_cover_pixmap()
            if art_key is not None and artwork is not None:
                aura = extract_album_palette_and_wash(artwork)
                self.hero.set_glow_color(aura.primary)
                self.lyrics_widget.set_album_color(aura.primary)
            else:
                self.hero.set_glow_color(None)
                self.lyrics_widget.set_album_color(None)
        elif art_key is None and self._current_art is not None:
            self._current_art = None
            self._refresh_cover_pixmap()
            self.hero.set_glow_color(None)
            self.lyrics_widget.set_album_color(None)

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
