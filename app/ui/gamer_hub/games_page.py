"""Pestaña Juegos del Gamer Hub."""

from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget

from app.icons import get_icon
from app.ui.design_widgets import ElidedLabel
from app.ui.gamer_hub.widgets import _round_cover_rect


class GamesPage(QWidget):
    """Galería horizontal de juegos detectados con navegación D-Pad y acceso a Playnite."""

    def __init__(
        self,
        on_launch_game: Optional[Callable[[object], None]] = None,
        on_open_playnite: Optional[Callable[[], None]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._on_launch_game = on_launch_game
        self._on_open_playnite = on_open_playnite
        self._games_entries: list = []
        self._game_card_btns: set[QPushButton] = set()
        self._nav_entries: list[tuple[QPushButton, Callable[[], None]]] = []

        vl = QVBoxLayout(self)
        vl.setContentsMargins(0, 2, 0, 0)
        vl.setSpacing(8)

        hdr = QHBoxLayout()
        hdr.setSpacing(8)
        t_lbl = QLabel("Tus juegos (Steam / Epic)", self)
        t_lbl.setStyleSheet("font-size: 14px; font-weight: 600; color: #F5F5F7; background: transparent;")
        self.games_sub_lbl = QLabel("Selecciona para abrir al instante", self)
        self.games_sub_lbl.setStyleSheet("color: rgba(255,255,255,118); font-size: 11px; background: transparent;")

        self.btn_playnite = QPushButton("Playnite", self)
        self.btn_playnite.setFixedHeight(26)
        self.btn_playnite.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_playnite.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_playnite.setToolTip("Abrir o enfocar Playnite")
        if self._on_open_playnite is not None:
            self.btn_playnite.clicked.connect(self._on_open_playnite)
        else:
            self.btn_playnite.setVisible(False)

        hdr.addWidget(t_lbl)
        hdr.addStretch()
        hdr.addWidget(self.games_sub_lbl)
        hdr.addWidget(self.btn_playnite)
        vl.addLayout(hdr)

        self.games_scroll = QScrollArea(self)
        self.games_scroll.setWidgetResizable(True)
        self.games_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.games_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.games_scroll.setStyleSheet(
            "QScrollArea { background: transparent; border: none; }"
            "QScrollBar:horizontal { height: 3px; background: transparent; margin: 4px 2px 0 2px; }"
            "QScrollBar::handle:horizontal { background: rgba(255,255,255,62); border-radius: 1px; min-width: 36px; }"
            "QScrollBar::handle:horizontal:hover { background: rgba(255,255,255,110); }"
            "QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal, "
            "QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal { width: 0px; background: transparent; }"
        )
        self._games_container = QWidget(self.games_scroll)
        self._games_container.setStyleSheet("background: transparent;")
        self._games_lay = QHBoxLayout(self._games_container)
        self._games_lay.setContentsMargins(2, 2, 2, 8)
        self._games_lay.setSpacing(10)
        self._games_lay.addStretch()
        self.games_scroll.setWidget(self._games_container)
        vl.addWidget(self.games_scroll, 1)

        self.set_games([])

    def nav_entries(self) -> list[tuple[QPushButton, Callable[[], None]]]:
        return self._nav_entries

    def set_games(self, games: list) -> bool:
        new_entries = list(games or [])
        if self._games_lay.count() > 1 and new_entries == self._games_entries:
            return False
        self._games_entries = new_entries
        self._game_card_btns.clear()
        while self._games_lay.count() > 1:
            it = self._games_lay.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

        nav_list: list[tuple[QPushButton, Callable[[], None]]] = []
        if not self._games_entries:
            empty_lbl = QLabel(
                "No se detectaron juegos instalados de Steam.\nPuedes abrir Playnite desde el botón superior.",
                self._games_container,
            )
            empty_lbl.setObjectName("Muted")
            empty_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self._games_lay.insertWidget(0, empty_lbl, 1)
            self.games_sub_lbl.setText("0 juegos")
        else:
            self.games_sub_lbl.setText(f"Top {len(self._games_entries)} • [A] Jugar")
            for entry in self._games_entries:
                title = str(getattr(entry, "title", "Juego"))
                pt_lbl = str(getattr(entry, "playtime_label", ""))
                cover_path = str(getattr(entry, "cover_path", "") or "")

                btn = QPushButton(self._games_container)
                btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
                btn.setCursor(Qt.CursorShape.PointingHandCursor)
                btn.setFixedSize(128, 198)
                btn.setToolTip(f"Jugar {title} ({pt_lbl})")
                self._game_card_btns.add(btn)

                card_lay = QVBoxLayout(btn)
                card_lay.setContentsMargins(7, 7, 7, 8)
                card_lay.setSpacing(5)

                cover_lbl = QLabel(btn)
                cover_lbl.setFixedSize(114, 138)
                cover_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
                cover_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
                loaded_pm = QPixmap()
                if cover_path:
                    img = QImage(cover_path)
                    if not img.isNull():
                        loaded_pm = _round_cover_rect(img, 114, 138, 10)
                if not loaded_pm.isNull():
                    cover_lbl.setPixmap(loaded_pm)
                else:
                    cover_lbl.setStyleSheet("background: rgba(255,255,255,10); border-radius: 10px;")
                    cover_lbl.setPixmap(get_icon("gamepad", 32, "#C8CDD8").pixmap(32, 32))

                name_lbl = ElidedLabel(title, Qt.TextElideMode.ElideRight, btn)
                name_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
                name_lbl.setStyleSheet("font-size: 12px; font-weight: 600; color: #F5F5F7; background: transparent;")
                name_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

                meta_lbl = QLabel(pt_lbl, btn)
                meta_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
                meta_lbl.setStyleSheet("font-size: 11px; color: rgba(255,255,255,118); background: transparent;")
                meta_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

                card_lay.addWidget(cover_lbl)
                card_lay.addWidget(name_lbl)
                card_lay.addWidget(meta_lbl)

                cb = lambda _e=entry: (self._on_launch_game(_e) if self._on_launch_game else None)
                btn.clicked.connect(lambda _=False, f=cb: f())
                self._games_lay.insertWidget(max(0, self._games_lay.count() - 1), btn)
                nav_list.append((btn, cb))

        if self._on_open_playnite is not None:
            nav_list.append((self.btn_playnite, self._on_open_playnite))
        self._games_lay.invalidate()
        self._games_lay.activate()
        self._games_container.adjustSize()
        self._nav_entries = nav_list
        return True
