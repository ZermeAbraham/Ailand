"""Página Sistema de Configuración (atajos, telemetría y actualizaciones)."""

from __future__ import annotations

import subprocess
from typing import Callable, Optional

from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from app.config import APP_VERSION, DEFAULT_OTP_PASTE_HOTKEY
from app.services.telemetry_service import ProcessTelemetry
from app.ui.settings.widgets import MacSettingsGroup, SettingsPageBase, section_label


class SystemPage(SettingsPageBase):
    """Atajos de teclado, métricas del proceso y actualizaciones de GitHub."""

    def __init__(
        self,
        on_toast: Callable[[str, str], None],
        otp_paste_hotkey: str = DEFAULT_OTP_PASTE_HOTKEY,
        on_check_updates: Optional[Callable[[], None]] = None,
        on_install_update: Optional[Callable[[], None]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._on_toast = on_toast
        self._on_check_updates = on_check_updates
        self._on_install_update = on_install_update

        vl = QVBoxLayout(self)
        vl.setContentsMargins(0, 2, 6, 8)
        vl.setSpacing(10)

        vl.addWidget(section_label("Atajos de teclado"))
        gs = MacSettingsGroup()
        for action_txt, key_txt in (
            ("Consulta rápida Gemini / Conversor", "Ctrl + Alt + Espacio"),
            ("Alternar interfaz Completa / Minimalista", "Ctrl + Alt + V"),
            ("Modo Bolita (vinilo compacto)", "Ctrl + Alt + S"),
            ("Overlay de rendimiento (anti-Adrenalin)", "Ctrl + Alt + O"),
            ("Capturar región de pantalla", "Alt + Shift + S"),
            ("Perfiles de pantalla guardados (1..5)", "Ctrl + Alt + Shift + 1..5"),
            ("Alternar HDR en monitores activos", "Ctrl + Alt + Shift + H"),
            ("Cambiar pestaña / Mover barra", "Rueda / Alt + Arrastrar"),
        ):
            cap = QLabel(key_txt)
            cap.setObjectName("MacKeycap")
            gs.add_row(action_txt, cap)
        self.sys_otp_hotkey_cap = QLabel((otp_paste_hotkey or DEFAULT_OTP_PASTE_HOTKEY).strip())
        self.sys_otp_hotkey_cap.setObjectName("MacKeycap")
        gs.add_row("Pegar código OTP activo", self.sys_otp_hotkey_cap)
        vl.addWidget(gs)

        vl.addWidget(section_label("Consumo del proceso"))
        gp = MacSettingsGroup()
        self.proc_detail_lbl = QLabel("Midiendo telemetría...")
        self.proc_detail_lbl.setObjectName("MacRowSub")
        self.proc_detail_lbl.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)

        btns_box = QWidget()
        bl = QHBoxLayout(btns_box)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(6)
        btn_ps = QPushButton("Copiar cmd")
        btn_ps.setObjectName("ChipBtn")
        btn_ps.clicked.connect(self._copy_ps_cmd)
        btn_tm = QPushButton("TaskMgr")
        btn_tm.setObjectName("ChipBtn")
        btn_tm.clicked.connect(self._open_taskmgr)
        bl.addWidget(btn_ps)
        bl.addWidget(btn_tm)

        gp.add_row("Proceso activo", btns_box)
        p_info_wrap = QWidget()
        pil = QHBoxLayout(p_info_wrap)
        pil.setContentsMargins(4, 8, 4, 8)
        pil.addWidget(self.proc_detail_lbl, 1)
        gp.add_custom_row(p_info_wrap)
        vl.addWidget(gp)

        vl.addWidget(section_label("Actualizaciones (GitHub)"))
        gu = MacSettingsGroup()
        self.upd_status_lbl = QLabel(f"Versión actual: Ailand v{APP_VERSION}")
        self.upd_status_lbl.setObjectName("MacRowSub")
        self.upd_status_lbl.setWordWrap(True)

        upd_btns = QWidget()
        ubl = QHBoxLayout(upd_btns)
        ubl.setContentsMargins(0, 0, 0, 0)
        ubl.setSpacing(6)
        self.btn_upd_check = QPushButton("Buscar actualizaciones")
        self.btn_upd_check.setObjectName("ChipBtn")
        self.btn_upd_check.clicked.connect(
            lambda: self._on_check_updates() if self._on_check_updates else None
        )
        self.btn_upd_install = QPushButton("Descargar e instalar")
        self.btn_upd_install.setObjectName("AccentBtn")
        self.btn_upd_install.setEnabled(False)
        self.btn_upd_install.setVisible(False)
        self.btn_upd_install.clicked.connect(
            lambda: self._on_install_update() if self._on_install_update else None
        )
        ubl.addWidget(self.btn_upd_check)
        ubl.addWidget(self.btn_upd_install)
        gu.add_row(f"Ailand v{APP_VERSION}", upd_btns)

        u_info_wrap = QWidget()
        uil = QVBoxLayout(u_info_wrap)
        uil.setContentsMargins(4, 8, 4, 8)
        uil.setSpacing(6)
        uil.addWidget(self.upd_status_lbl)
        self.upd_progress = QProgressBar()
        self.upd_progress.setRange(0, 100)
        self.upd_progress.setValue(0)
        self.upd_progress.setFixedHeight(6)
        self.upd_progress.setTextVisible(False)
        self.upd_progress.setVisible(False)
        uil.addWidget(self.upd_progress)
        gu.add_custom_row(u_info_wrap)
        vl.addWidget(gu)

        vl.addStretch()

    def set_otp_hotkey_label(self, text: str) -> None:
        self.sys_otp_hotkey_cap.setText(text)

    def update_process_metrics(
        self, pid: int, name: str, ram_mb: float, cpu_pct: float, private_mb: float = 0.0
    ) -> None:
        self.proc_detail_lbl.setText(
            f"{name} (PID {pid})  •  Privada: {private_mb:.1f} MB  •  Working Set: {ram_mb:.1f} MB  •  CPU: {cpu_pct:.1f}%"
        )

    def set_update_status(
        self,
        text: str,
        has_update: bool = False,
        downloading: bool = False,
        progress: int = 0,
    ) -> None:
        self.upd_status_lbl.setText(text)
        self.btn_upd_check.setEnabled(not downloading)
        self.btn_upd_install.setVisible(bool(has_update or downloading))
        self.btn_upd_install.setEnabled(bool(has_update and not downloading))
        self.upd_progress.setVisible(bool(downloading))
        if downloading:
            self.upd_progress.setValue(max(0, min(100, int(progress))))

    def _copy_ps_cmd(self) -> None:
        cb = QGuiApplication.clipboard()
        if cb is not None:
            cb.setText(ProcessTelemetry.powershell_measure_command())
            self._on_toast("PowerShell copiado", "Comando de medición listo en portapapeles")

    @staticmethod
    def _open_taskmgr() -> None:
        try:
            subprocess.Popen(["taskmgr.exe"])
        except Exception:
            pass
