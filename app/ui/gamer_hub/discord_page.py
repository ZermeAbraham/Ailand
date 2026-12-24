"""Pestaña Discord del Gamer Hub."""

from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from app.themes import SEMANTIC_HIGH, SEMANTIC_LOW, SEMANTIC_MEDIUM
from app.ui.design_widgets import ElidedLabel, make_h_divider


class DiscordPage(QWidget):
    """Estado en vivo de voz en Discord y botones de control rápido."""

    def __init__(
        self,
        on_discord_join: Optional[Callable[[], None]] = None,
        on_discord_mute: Optional[Callable[[], None]] = None,
        on_discord_deafen: Optional[Callable[[], None]] = None,
        on_discord_leave: Optional[Callable[[], None]] = None,
        on_discord_refresh: Optional[Callable[[], None]] = None,
        on_open_discord_settings: Optional[Callable[[], None]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._on_discord_join = on_discord_join
        self._on_discord_mute = on_discord_mute
        self._on_discord_deafen = on_discord_deafen
        self._on_discord_leave = on_discord_leave
        self._on_discord_refresh = on_discord_refresh
        self._on_open_discord_settings = on_open_discord_settings
        self._discord_enabled = False
        self._discord_in_call = False
        self._discord_muted = False
        self._discord_deafened = False

        vl = QVBoxLayout(self)
        vl.setContentsMargins(4, 4, 4, 2)
        vl.setSpacing(8)

        status_row = QHBoxLayout()
        status_row.setSpacing(10)
        self.disc_dot = QLabel(self)
        self.disc_dot.setFixedSize(10, 10)
        self.disc_dot.setStyleSheet("background-color: rgba(255,255,255,70); border-radius: 5px;")
        status_row.addWidget(self.disc_dot, 0, Qt.AlignmentFlag.AlignVCenter)

        info_col = QVBoxLayout()
        info_col.setSpacing(2)
        self.disc_title_lbl = ElidedLabel("Discord Voz", Qt.TextElideMode.ElideRight, self)
        self.disc_title_lbl.setStyleSheet("font-size: 16px; font-weight: 700; color: #F5F5F7; background: transparent;")
        self.disc_sub_lbl = ElidedLabel("Desconectado • Local RPC bajo demanda", Qt.TextElideMode.ElideRight, self)
        self.disc_sub_lbl.setStyleSheet("font-size: 12px; color: rgba(255,255,255,140); background: transparent;")
        info_col.addWidget(self.disc_title_lbl)
        info_col.addWidget(self.disc_sub_lbl)
        status_row.addLayout(info_col, 1)

        badge_css = (
            "background: rgba(255,255,255,14); color: rgba(255,255,255,190); "
            "border-radius: 9px; padding: 3px 9px; font-size: 11px; font-weight: 600;"
        )
        self.disc_mic_badge = QLabel("Mic activo", self)
        self.disc_mic_badge.setStyleSheet(badge_css)
        self.disc_audio_badge = QLabel("Audio OK", self)
        self.disc_audio_badge.setStyleSheet(badge_css)
        status_row.addWidget(self.disc_mic_badge)
        status_row.addWidget(self.disc_audio_badge)
        vl.addLayout(status_row)
        vl.addWidget(make_h_divider(self, margin_x=2))

        self.disc_hint_lbl = QLabel("Usa Ctrl+Alt+D en cualquier momento para controlar tu llamada sobre el juego.", self)
        self.disc_hint_lbl.setObjectName("Muted")
        self.disc_hint_lbl.setWordWrap(True)
        vl.addWidget(self.disc_hint_lbl)
        vl.addStretch(1)
        vl.addWidget(make_h_divider(self, margin_x=2))

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        self.btn_disc_join = QPushButton("Unirme", self)
        self.btn_disc_mute = QPushButton("Mute", self)
        self.btn_disc_deaf = QPushButton("Sordo", self)
        self.btn_disc_deafen = self.btn_disc_deaf
        self.btn_disc_leave = QPushButton("Colgar", self)
        self.btn_disc_refresh = QPushButton("Actualizar", self)
        self.btn_disc_settings = QPushButton("Ajustes", self)

        for b in (
            self.btn_disc_join, self.btn_disc_mute, self.btn_disc_deaf,
            self.btn_disc_leave, self.btn_disc_refresh, self.btn_disc_settings,
        ):
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.setFixedHeight(32)
            b.setCursor(Qt.CursorShape.PointingHandCursor)

        self._act_join = lambda: (self.disc_sub_lbl.setText("Conectando a voz..."), self._on_discord_join() if self._on_discord_join else None)
        self._act_mute = lambda: (self.disc_sub_lbl.setText("Cambiando micrófono..."), self._on_discord_mute() if self._on_discord_mute else None)
        self._act_deaf = lambda: (self.disc_sub_lbl.setText("Cambiando audio..."), self._on_discord_deafen() if self._on_discord_deafen else None)
        self._act_leave = lambda: (self.disc_sub_lbl.setText("Desconectando..."), self._on_discord_leave() if self._on_discord_leave else None)
        self._act_refresh = lambda: (self.disc_sub_lbl.setText("Actualizando estado..."), self._on_discord_refresh() if self._on_discord_refresh else None)
        self._act_settings = lambda: (self._on_open_discord_settings() if self._on_open_discord_settings else None)

        self.btn_disc_join.clicked.connect(self._act_join)
        self.btn_disc_mute.clicked.connect(self._act_mute)
        self.btn_disc_deaf.clicked.connect(self._act_deaf)
        self.btn_disc_leave.clicked.connect(self._act_leave)
        self.btn_disc_refresh.clicked.connect(self._act_refresh)
        self.btn_disc_settings.clicked.connect(self._act_settings)

        btn_row.addWidget(self.btn_disc_join, 1)
        for b in (self.btn_disc_mute, self.btn_disc_deaf, self.btn_disc_leave, self.btn_disc_refresh, self.btn_disc_settings):
            btn_row.addWidget(b)
        vl.addLayout(btn_row)

    def nav_entries(self) -> list[tuple[QPushButton, Callable[[], None]]]:
        return [
            (self.btn_disc_join, self._act_join),
            (self.btn_disc_mute, self._act_mute),
            (self.btn_disc_deaf, self._act_deaf),
            (self.btn_disc_leave, self._act_leave),
            (self.btn_disc_refresh, self._act_refresh),
            (self.btn_disc_settings, self._act_settings),
        ]

    def update_discord_state(
        self,
        state: object,
        target_name: str = "",
        enabled: bool = False,
        message: str = "",
    ) -> None:
        self._discord_enabled = bool(enabled)
        connected = bool(getattr(state, "connected", False))
        in_call = bool(getattr(state, "in_call", False))
        muted = bool(getattr(state, "muted", False))
        deafened = bool(getattr(state, "deafened", False))
        ch_name = str(getattr(state, "channel_name", "") or "")
        g_name = str(getattr(state, "guild_name", "") or "")
        self._discord_in_call = in_call
        self._discord_muted = muted
        self._discord_deafened = deafened

        target = target_name or "Discord"
        if in_call:
            display_ch = f"{g_name} · {ch_name}" if (g_name and ch_name) else (ch_name or target)
            self.disc_title_lbl.setText(f"En llamada · {display_ch}")
            self.disc_sub_lbl.setText(message or "Conectado por Discord Local RPC")
            self.disc_dot.setStyleSheet(f"background-color: {SEMANTIC_LOW}; border-radius: 5px;")
        elif connected:
            self.disc_title_lbl.setText(f"Discord listo · {target}")
            self.disc_sub_lbl.setText(message or "Canal objetivo preparado • Pulsa [Unirme]")
            self.disc_dot.setStyleSheet("background-color: #6BA4C8; border-radius: 5px;")
        elif enabled:
            self.disc_title_lbl.setText(f"Discord · {target}")
            self.disc_sub_lbl.setText(message or "Sin conexión RPC activa • Pulsa Actualizar o Unirme")
            self.disc_dot.setStyleSheet(f"background-color: {SEMANTIC_MEDIUM}; border-radius: 5px;")
        else:
            self.disc_title_lbl.setText("Discord desactivado")
            self.disc_sub_lbl.setText(message or "Configúralo en Ajustes → Integraciones → Discord")
            self.disc_dot.setStyleSheet("background-color: rgba(255,255,255,70); border-radius: 5px;")

        self.btn_disc_join.setText("Unirme" if (connected or in_call) else "Abrir y unir")
        self.btn_disc_mute.setText("Desmutear" if muted else "Mute")
        self.btn_disc_deaf.setText("Activar" if deafened else "Sordo")
        self.disc_mic_badge.setText("Mic mutado" if muted else "Mic activo")
        self.disc_audio_badge.setText("Ensordecido" if deafened else "Audio OK")
        self.disc_mic_badge.setStyleSheet(
            f"background: {'rgba(229,115,115,32)' if muted else 'rgba(255,255,255,14)'}; "
            f"color: {SEMANTIC_HIGH if muted else 'rgba(255,255,255,190)'}; "
            "border-radius: 9px; padding: 3px 9px; font-size: 11px; font-weight: 600;"
        )
        self.disc_audio_badge.setStyleSheet(
            f"background: {'rgba(229,115,115,32)' if deafened else 'rgba(255,255,255,14)'}; "
            f"color: {SEMANTIC_HIGH if deafened else 'rgba(255,255,255,190)'}; "
            "border-radius: 9px; padding: 3px 9px; font-size: 11px; font-weight: 600;"
        )
        for btn in (self.btn_disc_join, self.btn_disc_mute, self.btn_disc_deaf, self.btn_disc_leave):
            btn.setEnabled(bool(enabled))
