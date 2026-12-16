"""Diálogo ligero de bienvenida / guía rápida para el primer arranque de Ailand."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
)

from app.config import APP_VERSION, resource_path
from app.icons import draw_icon_pixmap
from app.services.system_monitor import is_startup_enabled, set_startup_enabled
from app.storage import StorageManager


class OnboardingDialog(QDialog):
    """Guía rápida de bienvenida con estética oscura de cristal y ajuste de autoarranque."""

    def __init__(self, storage: StorageManager, parent=None) -> None:
        super().__init__(parent)
        self.storage = storage
        self._initial_startup = is_startup_enabled()

        self.setWindowTitle(f"Bienvenido a Ailand v{APP_VERSION}")
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Dialog)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setModal(True)
        self.setFixedWidth(480)

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)

        card = QFrame(self)
        card.setObjectName("OnboardingCard")
        card.setStyleSheet(
            """
            #OnboardingCard {
                background-color: #0D111C;
                border: 1px solid rgba(192, 132, 252, 0.42);
                border-radius: 20px;
                color: #F1F5F9;
                font-family: 'Segoe UI', sans-serif;
            }
            QLabel {
                color: #E2E8F0;
                background: transparent;
            }
            QFrame#TipCard {
                background-color: rgba(255, 255, 255, 0.045);
                border: 1px solid rgba(255, 255, 255, 0.08);
                border-radius: 12px;
            }
            QCheckBox {
                color: #CBD5E1;
                font-size: 12px;
                spacing: 8px;
                padding: 4px 2px;
            }
            QCheckBox::indicator {
                width: 16px;
                height: 16px;
                border-radius: 5px;
                border: 1px solid rgba(255, 255, 255, 0.25);
                background: rgba(255, 255, 255, 0.05);
            }
            QCheckBox::indicator:checked {
                background: #A855F7;
                border-color: #C084FC;
            }
            QPushButton#BtnStart {
                background-color: #9333EA;
                color: #FFFFFF;
                border: 1px solid rgba(216, 180, 254, 0.55);
                border-radius: 11px;
                padding: 9px 22px;
                font-size: 13px;
                font-weight: 600;
            }
            QPushButton#BtnStart:hover {
                background-color: #A855F7;
            }
            QPushButton#BtnClose {
                background: transparent;
                color: #94A3B8;
                border: none;
                font-size: 15px;
                padding: 2px 6px;
            }
            QPushButton#BtnClose:hover {
                color: #FFFFFF;
            }
            """
        )
        card_lay = QVBoxLayout(card)
        card_lay.setContentsMargins(22, 20, 22, 20)
        card_lay.setSpacing(12)

        # Cabecera con ícono de marca
        hdr = QHBoxLayout()
        hdr.setSpacing(12)

        icon_lbl = QLabel(card)
        icon_lbl.setFixedSize(44, 44)
        png_path = resource_path("assets/ailand_256.png")
        if png_path.exists():
            px = QPixmap(str(png_path)).scaled(
                44,
                44,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        else:
            px = draw_icon_pixmap("gemini", size=36, color="#C084FC")
        icon_lbl.setPixmap(px)
        hdr.addWidget(icon_lbl)

        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        lbl_title = QLabel("Bienvenido a Ailand v3.1", card)
        lbl_title.setStyleSheet("font-size: 17px; font-weight: 700; color: #FFFFFF;")
        lbl_sub = QLabel("Tu Dynamic Island ligera siempre a la mano en el borde superior.", card)
        lbl_sub.setStyleSheet("font-size: 12px; color: #94A3B8;")
        title_col.addWidget(lbl_title)
        title_col.addWidget(lbl_sub)
        hdr.addLayout(title_col, 1)

        btn_x = QPushButton("✕", card)
        btn_x.setObjectName("BtnClose")
        btn_x.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_x.clicked.connect(self._on_confirm)
        hdr.addWidget(btn_x, 0, Qt.AlignmentFlag.AlignTop)

        card_lay.addLayout(hdr)

        tips = [
            (
                "home",
                "Píldora y modos (Ctrl+Alt+V)",
                "Pasa el cursor o haz clic en la píldora para expandir. Cambia entre modo Minimalista y Completo.",
            ),
            (
                "upload_drop",
                "Estante inteligente",
                "Arrastra archivos sobre la píldora para guardarlos temporalmente y vuelve a arrastrarlos fuera cuando los necesites.",
            ),
            (
                "music",
                "Modo Bolita tipo vinilo (Ctrl+Alt+B)",
                "Contrae la isla a un disco compacto giratorio con la carátula y aura dinámica de tu música.",
            ),
            (
                "gemini",
                "Gemini rápido y captura (Ctrl+Alt+Espacio)",
                "Abre el chat o conversor rápido al instante, o captura cualquier región con Alt+Shift+S.",
            ),
        ]

        for icon_name, heading, desc in tips:
            tip_box = QFrame(card)
            tip_box.setObjectName("TipCard")
            tl = QHBoxLayout(tip_box)
            tl.setContentsMargins(12, 9, 12, 9)
            tl.setSpacing(10)

            ic = QLabel(tip_box)
            ic.setFixedSize(22, 22)
            ic.setPixmap(draw_icon_pixmap(icon_name, size=20, color="#C084FC"))
            tl.addWidget(ic, 0, Qt.AlignmentFlag.AlignTop)

            txt_col = QVBoxLayout()
            txt_col.setSpacing(2)
            h_lbl = QLabel(heading, tip_box)
            h_lbl.setStyleSheet("font-size: 12.5px; font-weight: 600; color: #F8FAFC;")
            d_lbl = QLabel(desc, tip_box)
            d_lbl.setWordWrap(True)
            d_lbl.setStyleSheet("font-size: 11.5px; color: #94A3B8;")
            txt_col.addWidget(h_lbl)
            txt_col.addWidget(d_lbl)
            tl.addLayout(txt_col, 1)

            card_lay.addWidget(tip_box)

        self.chk_startup = QCheckBox("Iniciar Ailand automáticamente con Windows", card)
        self.chk_startup.setChecked(self._initial_startup)
        card_lay.addWidget(self.chk_startup)

        foot = QHBoxLayout()
        foot.addStretch(1)
        self.btn_start = QPushButton("Comenzar", card)
        self.btn_start.setObjectName("BtnStart")
        self.btn_start.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_start.clicked.connect(self._on_confirm)
        foot.addWidget(self.btn_start)
        card_lay.addLayout(foot)

        root.addWidget(card)

    def _on_confirm(self) -> None:
        self.storage.set_setting("onboarding_done", True)
        desired_startup = bool(self.chk_startup.isChecked())
        if desired_startup != self._initial_startup:
            set_startup_enabled(desired_startup)
        self.accept()
