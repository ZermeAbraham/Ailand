"""Pestaña Música del Gamer Hub."""

from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QProgressBar, QPushButton, QVBoxLayout, QWidget

from app.services.media_service import MediaSnapshot
from app.themes import ThemeSpec
from app.ui.design_widgets import AuraCoverWidget, ElidedLabel, make_h_divider
from app.ui.gamer_hub.widgets import _FLAT_SECTION_QSS, _fmt_ms, _round_cover


class MediaPage(QWidget):
    """Reproductor multimedia con portada HiDPI, barra de progreso y controles de volumen."""

    def __init__(
        self,
        on_play_pause: Callable[[], None],
        on_prev: Callable[[], None],
        on_next: Callable[[], None],
        on_volume_action: Callable[[str], None],
        on_focus_media_app: Optional[Callable[[], None]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._on_play_pause = on_play_pause
        self._on_prev = on_prev
        self._on_next = on_next
        self._on_volume_action = on_volume_action
        self._on_focus_media_app = on_focus_media_app
        self._aura_primary = QColor("#E0526D")
        self._aura_secondary = QColor("#661026")
        self._is_playing = False
        self._last_art_key: Optional[int] = None
        self._current_art: Optional[QImage] = None

        vl = QVBoxLayout(self)
        vl.setContentsMargins(0, 2, 0, 0)
        vl.setSpacing(10)

        hero = QFrame(self)
        hero.setStyleSheet(_FLAT_SECTION_QSS)
        hl = QHBoxLayout(hero)
        hl.setContentsMargins(8, 8, 8, 8)
        hl.setSpacing(14)

        self.m_cover = AuraCoverWidget(cover_size=104, glow_pad=12, radius=13, parent=hero)
        if self._on_focus_media_app is not None:
            self.m_cover.setCursor(Qt.CursorShape.PointingHandCursor)
            self.m_cover.setToolTip("Clic para abrir reproductor externo")
        hl.addWidget(self.m_cover, 0, Qt.AlignmentFlag.AlignVCenter)

        info = QVBoxLayout()
        info.setSpacing(4)
        self.m_title = ElidedLabel("Sin reproducción", Qt.TextElideMode.ElideRight, hero)
        self.m_title.setStyleSheet("font-size: 18px; font-weight: 700; color: #F5F5F7; background: transparent;")
        self.m_artist = ElidedLabel("Abre Spotify, YouTube o navegador", Qt.TextElideMode.ElideRight, hero)
        self.m_artist.setStyleSheet("font-size: 13px; color: rgba(255,255,255,158); background: transparent;")
        self.m_source_lbl = QLabel("Fuente: Sistema", hero)
        self.m_source_lbl.setStyleSheet("font-size: 11px; color: rgba(255,255,255,108); background: transparent;")

        prog_row = QHBoxLayout()
        prog_row.setSpacing(8)
        self.m_pos_lbl = QLabel("0:00", hero)
        self.m_pos_lbl.setStyleSheet("font-size: 11px; color: rgba(255,255,255,120); background: transparent;")
        self.m_progress = QProgressBar(hero)
        self.m_progress.setRange(0, 1000)
        self.m_progress.setValue(0)
        self.m_progress.setTextVisible(False)
        self.m_progress.setFixedHeight(3)
        self.m_progress.setStyleSheet(
            "QProgressBar { background: rgba(255,255,255,34); border: none; border-radius: 1px; }"
            "QProgressBar::chunk { background: #FFFFFF; border-radius: 1px; }"
        )
        self.m_dur_lbl = QLabel("0:00", hero)
        self.m_dur_lbl.setStyleSheet("font-size: 11px; color: rgba(255,255,255,120); background: transparent;")
        prog_row.addWidget(self.m_pos_lbl)
        prog_row.addWidget(self.m_progress, 1)
        prog_row.addWidget(self.m_dur_lbl)

        info.addStretch()
        info.addWidget(self.m_title)
        info.addWidget(self.m_artist)
        info.addWidget(self.m_source_lbl)
        info.addSpacing(6)
        info.addLayout(prog_row)
        info.addStretch()
        hl.addLayout(info, 1)
        vl.addWidget(hero, 1)
        vl.addWidget(make_h_divider(self, margin_x=2))

        ctrl_card = QFrame(self)
        ctrl_card.setStyleSheet(_FLAT_SECTION_QSS)
        cl = QHBoxLayout(ctrl_card)
        cl.setContentsMargins(8, 6, 8, 4)
        cl.setSpacing(8)

        self.btn_m_prev = QPushButton(ctrl_card)
        self.btn_m_play = QPushButton(ctrl_card)
        self.btn_m_next = QPushButton(ctrl_card)
        self.btn_m_vol_down = QPushButton("Vol -", ctrl_card)
        self.btn_m_mute = QPushButton("Mute", ctrl_card)
        self.btn_m_vol_up = QPushButton("Vol +", ctrl_card)
        self.btn_m_open_app = QPushButton("Abrir App", ctrl_card)

        self.btn_m_prev.setFixedSize(36, 36)
        self.btn_m_play.setFixedSize(42, 42)
        self.btn_m_next.setFixedSize(36, 36)
        for b in (self.btn_m_prev, self.btn_m_play, self.btn_m_next):
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
        for b in (self.btn_m_vol_down, self.btn_m_mute, self.btn_m_vol_up, self.btn_m_open_app):
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.setFixedHeight(30)
            b.setCursor(Qt.CursorShape.PointingHandCursor)

        self.btn_m_prev.clicked.connect(self._on_prev)
        self.btn_m_play.clicked.connect(self._on_play_pause)
        self.btn_m_next.clicked.connect(self._on_next)
        self.btn_m_vol_down.clicked.connect(lambda: self._on_volume_action("down"))
        self.btn_m_mute.clicked.connect(lambda: self._on_volume_action("mute"))
        self.btn_m_vol_up.clicked.connect(lambda: self._on_volume_action("up"))
        self.btn_m_open_app.clicked.connect(self._focus_media_target)

        cl.addWidget(self.btn_m_prev)
        cl.addWidget(self.btn_m_play)
        cl.addWidget(self.btn_m_next)
        cl.addStretch()
        cl.addWidget(self.btn_m_vol_down)
        cl.addWidget(self.btn_m_mute)
        cl.addWidget(self.btn_m_vol_up)
        cl.addWidget(self.btn_m_open_app)
        vl.addWidget(ctrl_card)

    def _focus_media_target(self) -> None:
        if self._on_focus_media_app is not None:
            self._on_focus_media_app()

    def nav_entries(self) -> list[tuple[QPushButton, Callable[[], None]]]:
        return [
            (self.btn_m_prev, self._on_prev),
            (self.btn_m_play, self._on_play_pause),
            (self.btn_m_next, self._on_next),
            (self.btn_m_vol_down, lambda: self._on_volume_action("down")),
            (self.btn_m_mute, lambda: self._on_volume_action("mute")),
            (self.btn_m_vol_up, lambda: self._on_volume_action("up")),
            (self.btn_m_open_app, self._focus_media_target),
        ]

    def set_aura_colors(self, primary: QColor, secondary: Optional[QColor] = None) -> None:
        if primary.isValid():
            self._aura_primary = QColor(primary)
        if secondary is not None and secondary.isValid():
            self._aura_secondary = QColor(secondary)
        self.m_cover.set_aura_colors(self._aura_primary, self._aura_secondary, is_dark=True)

    def update_media(self, snap: MediaSnapshot, artwork: Optional[QImage], theme: ThemeSpec) -> None:
        self._is_playing = bool(snap.is_playing)
        if snap.source == "none":
            self.m_title.setText("Sin reproducción")
            self.m_artist.setText("Abre Spotify, YouTube o navegador")
            self.m_source_lbl.setText("Fuente: Sin señal activa")
            self.update_position(0, 0)
        else:
            self.m_title.setText(snap.title)
            self.m_artist.setText(snap.artist or snap.app_name or "Sistema")
            self.m_source_lbl.setText(f"Fuente: {snap.app_name or snap.source}")

        if theme.id.endswith("_oled_gaming"):
            self.m_cover.set_aura_colors(QColor("#C8CDD8"), QColor("#6B7280"), is_dark=True, glow_strength=0.0)
        elif theme.is_album_aura:
            self.m_cover.set_aura_colors(self._aura_primary, self._aura_secondary, is_dark=True)
        else:
            acc = QColor(theme.accent) if theme.accent != "#FFFFFF" else QColor("#6BA4C8")
            self.m_cover.set_aura_colors(acc, acc.darker(135), is_dark=True, glow_strength=0.45)

        art_key = artwork.cacheKey() if (artwork is not None and not artwork.isNull()) else None
        if art_key != self._last_art_key or (art_key is None and self._current_art is not None):
            self._last_art_key = art_key
            self._current_art = artwork
            self.m_cover.setPixmap(_round_cover(artwork, 104, 13) if (artwork is not None and not artwork.isNull()) else None)

    def update_position(self, pos_ms: int, dur_ms: int) -> None:
        pos = max(0, int(pos_ms))
        dur = max(0, int(dur_ms))
        self.m_pos_lbl.setText(_fmt_ms(pos))
        self.m_dur_lbl.setText(_fmt_ms(dur))
        self.m_progress.setValue(max(0, min(1000, int(round((pos / dur) * 1000)))) if dur > 0 else 0)
