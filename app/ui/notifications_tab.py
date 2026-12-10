"""Pestaña Centro de Notificaciones en Tiempo Real con modo No Molestar y prueba en vivo."""

from __future__ import annotations

import os
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from app.icons import get_icon
from app.services.notification_service import NotificationService
from app.themes import ThemeSpec, accent_foreground_color


class NotificationsTab(QWidget):
    """Centro de notificaciones en tiempo real dentro de la Dynamic Island."""

    def __init__(self, notif_service: NotificationService, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.notifs = notif_service
        self._theme: Optional[ThemeSpec] = None

        root = QVBoxLayout(self)
        root.setContentsMargins(2, 2, 2, 2)
        root.setSpacing(8)

        # Barra superior de controles
        ctrl_card = QFrame()
        ctrl_card.setObjectName("Card")
        cl = QHBoxLayout(ctrl_card)
        cl.setContentsMargins(10, 8, 10, 8)
        cl.setSpacing(8)

        self.chk_dnd = QCheckBox("No molestar")
        self.chk_dnd.setChecked(self.notifs.dnd_enabled)
        self.chk_dnd.toggled.connect(self.notifs.set_dnd)

        self.chk_track = QCheckBox("Cambio de canción")
        self.chk_track.setChecked(self.notifs.notify_track_change)
        self.chk_track.toggled.connect(self.notifs.set_notify_track_change)

        self.chk_outlook = QCheckBox("Alertas Outlook")
        self.chk_outlook.setChecked(self.notifs.notify_outlook)
        self.chk_outlook.toggled.connect(self.notifs.set_notify_outlook)

        self.btn_test = QPushButton("Probar en vivo")
        self.btn_test.setObjectName("AccentBtn")
        self.btn_test.clicked.connect(self.notifs.send_test_notification)

        btn_perms = QPushButton("Permisos Windows")
        btn_perms.setObjectName("ChipBtn")
        btn_perms.clicked.connect(self._open_win_notif_settings)

        btn_clear = QPushButton("Limpiar")
        btn_clear.setObjectName("ChipBtn")
        btn_clear.clicked.connect(self.notifs.clear_all)

        cl.addWidget(self.chk_dnd)
        cl.addWidget(self.chk_track)
        cl.addWidget(self.chk_outlook)
        cl.addStretch()
        cl.addWidget(self.btn_test)
        cl.addWidget(btn_perms)
        cl.addWidget(btn_clear)
        root.addWidget(ctrl_card)

        self.status_lbl = QLabel(self.notifs.listener_status_text)
        self.status_lbl.setObjectName("Muted")
        root.addWidget(self.status_lbl)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list_container = QWidget()
        self.list_layout = QVBoxLayout(self.list_container)
        self.list_layout.setContentsMargins(0, 0, 4, 0)
        self.list_layout.setSpacing(6)
        self.list_layout.addStretch()
        scroll.setWidget(self.list_container)
        root.addWidget(scroll, 1)

        self.refresh()

    def apply_theme(self, theme: ThemeSpec) -> None:
        self._theme = theme
        btn_col = accent_foreground_color(theme)
        self.btn_test.setIcon(get_icon("bell", 14, btn_col))
        self.refresh()

    def set_listener_status(self, text: str, _connected: bool) -> None:
        self.status_lbl.setText(text)

    @staticmethod
    def _open_win_notif_settings() -> None:
        try:
            os.startfile("ms-settings:notifications")
        except Exception:
            pass

    def refresh(self) -> None:
        while self.list_layout.count() > 1:
            it = self.list_layout.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

        if not self.notifs.items:
            empty = QLabel(
                "Sin notificaciones recientes. Las alertas en tiempo real de Windows, Outlook, "
                "canciones y batería aparecerán aquí."
            )
            empty.setObjectName("Muted")
            empty.setWordWrap(True)
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setMinimumHeight(120)
            self.list_layout.insertWidget(0, empty)
            return

        for idx, item in enumerate(self.notifs.items):
            card = QFrame()
            card.setObjectName("CardAlt")
            hl = QHBoxLayout(card)
            hl.setContentsMargins(10, 8, 10, 8)
            hl.setSpacing(10)

            src_badge = QLabel(item.source_app[:16])
            src_badge.setObjectName("Badge")
            hl.addWidget(src_badge)

            col = QVBoxLayout()
            col.setSpacing(1)
            t_lbl = QLabel(item.title)
            t_lbl.setObjectName("TitleMd")
            t_lbl.setWordWrap(True)
            col.addWidget(t_lbl)
            if item.body:
                b_lbl = QLabel(item.body)
                b_lbl.setObjectName("Subtitle")
                b_lbl.setWordWrap(True)
                col.addWidget(b_lbl)
            hl.addLayout(col, 1)

            time_lbl = QLabel(item.timestamp_str)
            time_lbl.setObjectName("Muted")
            hl.addWidget(time_lbl)

            self.list_layout.insertWidget(idx, card)
