"""Pestaña Centro de Notificaciones en Tiempo Real con modo No Molestar y prueba en vivo."""

from __future__ import annotations

import os
from typing import Callable, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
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
from app.themes import SEMANTIC_PROGRESS, ThemeSpec, accent_foreground_color
from app.ui.design_widgets import MinimalCheckBox, make_h_divider, make_hairline_sep


class NotificationsTab(QWidget):
    """Centro de notificaciones en tiempo real dentro de la Dynamic Island."""

    def __init__(
        self,
        notif_service: NotificationService,
        on_open_integrations: Optional[Callable[[], None]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.notifs = notif_service
        self._on_open_integrations = on_open_integrations
        self._theme: Optional[ThemeSpec] = None

        root = QVBoxLayout(self)
        root.setContentsMargins(2, 2, 2, 2)
        root.setSpacing(8)

        # Barra superior de controles (plana OLED)
        ctrl_card = QFrame()
        ctrl_card.setStyleSheet("background: transparent; border: none;")
        cl = QHBoxLayout(ctrl_card)
        cl.setContentsMargins(4, 4, 4, 4)
        cl.setSpacing(8)

        self.chk_dnd = MinimalCheckBox("No molestar")
        self.chk_dnd.setChecked(self.notifs.dnd_enabled)
        self.chk_dnd.toggled.connect(self.notifs.set_dnd)

        self.chk_track = MinimalCheckBox("Cambio de canción")
        self.chk_track.setChecked(self.notifs.notify_track_change)
        self.chk_track.toggled.connect(self.notifs.set_notify_track_change)

        self.btn_test = QPushButton("Probar")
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
        cl.addStretch()
        cl.addWidget(self.btn_test)
        cl.addWidget(btn_perms)
        cl.addWidget(btn_clear)
        root.addWidget(ctrl_card)
        root.addWidget(make_h_divider(margin_x=2))

        self.perm_guide_banner = QFrame(self)
        self.perm_guide_banner.setStyleSheet(
            "QFrame { background: transparent; border: none; border-bottom: 1px solid rgba(255,255,255,18); }"
        )
        pgl = QHBoxLayout(self.perm_guide_banner)
        pgl.setContentsMargins(6, 6, 6, 6)
        pgl.setSpacing(8)
        pg_lbl = QLabel(
            "Para leer notificaciones externas de Windows: actívalo en Configuración → Integraciones "
            "y concede acceso en Windows → Privacidad y seguridad → Notificaciones."
        )
        pg_lbl.setObjectName("Muted")
        pg_lbl.setWordWrap(True)
        pgl.addWidget(pg_lbl, 1)
        if self._on_open_integrations is not None:
            btn_int = QPushButton("Ir a Integraciones")
            btn_int.setObjectName("ChipBtn")
            btn_int.clicked.connect(self._on_open_integrations)
            pgl.addWidget(btn_int)
        btn_win_perm = QPushButton("Abrir permisos")
        btn_win_perm.setObjectName("ChipBtn")
        btn_win_perm.clicked.connect(self._open_win_notif_settings)
        pgl.addWidget(btn_win_perm)
        root.addWidget(self.perm_guide_banner)
        self.perm_guide_banner.setVisible(not self.notifs.listener_connected)

        self.status_lbl = QLabel(self.notifs.listener_status_text)
        self.status_lbl.setObjectName("Muted")
        root.addWidget(self.status_lbl)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list_container = QWidget()
        self.list_layout = QVBoxLayout(self.list_container)
        self.list_layout.setContentsMargins(0, 0, 4, 0)
        self.list_layout.setSpacing(0)
        self.list_layout.addStretch()
        scroll.setWidget(self.list_container)
        root.addWidget(scroll, 1)

        self.refresh()

    def apply_theme(self, theme: ThemeSpec) -> None:
        self._theme = theme
        btn_col = accent_foreground_color(theme)
        self.btn_test.setIcon(get_icon("bell", 14, btn_col))
        self.chk_dnd.set_theme_mode(theme.is_dark, SEMANTIC_PROGRESS)
        self.chk_track.set_theme_mode(theme.is_dark, SEMANTIC_PROGRESS)
        self.refresh()

    def set_listener_status(self, text: str, connected: bool) -> None:
        self.status_lbl.setText(text)
        self.perm_guide_banner.setVisible(not bool(connected))

    @staticmethod
    def _open_win_notif_settings() -> None:
        for uri in ("ms-settings:privacy-notifications", "ms-settings:notifications"):
            try:
                os.startfile(uri)
                return
            except Exception:
                continue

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
                "Sin notificaciones recientes. Las alertas en tiempo real de Windows, Bluetooth, "
                "canciones y sistema aparecerán aquí."
            )
            empty.setObjectName("Muted")
            empty.setWordWrap(True)
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setMinimumHeight(120)
            self.list_layout.insertWidget(0, empty)
            return

        ins = 0
        for idx, item in enumerate(self.notifs.items):
            if idx > 0:
                self.list_layout.insertWidget(ins, make_hairline_sep())
                ins += 1
            card = QFrame()
            card.setObjectName("FlatRow")
            hl = QHBoxLayout(card)
            hl.setContentsMargins(8, 8, 8, 8)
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

            self.list_layout.insertWidget(ins, card)
            ins += 1
