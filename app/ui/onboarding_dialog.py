"""Diálogo interactivo y omitible de bienvenida / configuración inicial para Ailand."""

from __future__ import annotations

import logging
import threading
from typing import Callable, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPixmap, QStandardItemModel
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from app.config import APP_VERSION, resource_path
from app.crypto import dpapi_decrypt_b64, dpapi_encrypt_b64
from app.icons import draw_icon_pixmap
from app.services.converter_service import SUPPORTED_CURRENCIES, detect_system_currency
from app.services.system_monitor import is_startup_enabled, set_startup_enabled
from app.services.weather_service import default_city_from_locale
from app.storage import StorageManager
from app.themes import UI_FONT_FAMILY
from modules.display_audio import list_displays
from modules.otp_reader import (
    GMAIL_APP_PASSWORD_URL,
    IMAP_PRESETS,
    IMAP_UNAVAILABLE_PROVIDERS,
    is_imap_provider_available,
    test_imap_connection,
)

log = logging.getLogger("ailand.onboarding")


class OnboardingDialog(QDialog):
    """Asistente inicial de 5 pasos (todos opcionales y omitibles)."""

    _imap_test_done = Signal(bool, str)

    def __init__(
        self,
        storage: StorageManager,
        weather=None,
        converter=None,
        gemini=None,
        display_audio=None,
        on_privacy_changed: Optional[Callable[[bool, bool], None]] = None,
        on_otp_imap_changed: Optional[Callable[[dict], None]] = None,
        on_otp_imap_cleared: Optional[Callable[[], None]] = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.storage = storage
        self._weather = weather
        self._converter = converter
        self._gemini = gemini
        self._display_audio = display_audio
        self._on_privacy_changed = on_privacy_changed
        self._on_otp_imap_changed = on_otp_imap_changed
        self._on_otp_imap_cleared = on_otp_imap_cleared
        self._imap_testing = False
        self._imap_cleared = False
        self._imap_test_done.connect(self._on_ob_imap_test_finished)
        self._initial_startup = is_startup_enabled()
        self._selected_city: Optional[dict] = None

        self.setWindowTitle(f"Bienvenido a Ailand v{APP_VERSION}")
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Dialog)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setModal(True)
        self.setFixedWidth(520)

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)

        card = QFrame(self)
        card.setObjectName("OnboardingCard")
        card.setStyleSheet(
            """
            #OnboardingCard {
                background-color: #050507;
                border: 1px solid rgba(255, 255, 255, 0.12);
                border-radius: 20px;
                color: #F5F5F7;
                font-family: "__UI_FONT__";
            }
            QLabel {
                color: #E5E7EE;
                background: transparent;
            }
            QFrame#TipCard {
                background-color: #0D0D11;
                border: none;
                border-radius: 13px;
            }
            QLineEdit, QComboBox, QListWidget {
                background-color: rgba(255, 255, 255, 0.07);
                color: #F5F5F7;
                border: none;
                border-radius: 9px;
                padding: 6px 10px;
                font-size: 12px;
            }
            QCheckBox {
                color: #D4D8E0;
                font-size: 12px;
                spacing: 8px;
                padding: 4px 2px;
            }
            QCheckBox::indicator {
                width: 16px;
                height: 16px;
                border-radius: 5px;
                border: 1.5px solid rgba(255, 255, 255, 0.30);
                background: transparent;
            }
            QCheckBox::indicator:checked {
                background: #6BA4C8;
                border-color: #6BA4C8;
            }
            QPushButton#BtnStart {
                background-color: #FFFFFF;
                color: #0A0A0D;
                border: none;
                border-radius: 12px;
                padding: 8px 18px;
                font-size: 12.5px;
                font-weight: 700;
            }
            QPushButton#BtnStart:hover {
                background-color: #E5E7EE;
            }
            QPushButton#BtnSec {
                background-color: rgba(255, 255, 255, 0.08);
                color: #F5F5F7;
                border: none;
                border-radius: 11px;
                padding: 7px 14px;
                font-size: 12px;
                font-weight: 600;
            }
            QPushButton#BtnSec:hover {
                background-color: rgba(255, 255, 255, 0.14);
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
            """.replace("__UI_FONT__", UI_FONT_FAMILY)
        )
        card_lay = QVBoxLayout(card)
        card_lay.setContentsMargins(22, 18, 22, 18)
        card_lay.setSpacing(12)

        # Cabecera
        hdr = QHBoxLayout()
        hdr.setSpacing(12)

        icon_lbl = QLabel(card)
        icon_lbl.setFixedSize(42, 42)
        png_path = resource_path("assets/ailand_256.png")
        if png_path.exists():
            px = QPixmap(str(png_path)).scaled(
                42,
                42,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        else:
            px = draw_icon_pixmap("gemini", size=34, color="#E5E7EE")
        icon_lbl.setPixmap(px)
        hdr.addWidget(icon_lbl)

        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        lbl_title = QLabel(f"Bienvenido a Ailand v{APP_VERSION}", card)
        lbl_title.setStyleSheet("font-size: 16.5px; font-weight: 700; color: #FFFFFF;")
        self.step_sub_lbl = QLabel("Paso 1 de 5 • Todo es opcional", card)
        self.step_sub_lbl.setStyleSheet("font-size: 12px; color: #94A3B8;")
        title_col.addWidget(lbl_title)
        title_col.addWidget(self.step_sub_lbl)
        hdr.addLayout(title_col, 1)

        btn_x = QPushButton("×", card)
        btn_x.setObjectName("BtnClose")
        btn_x.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_x.clicked.connect(self.skip_onboarding)
        hdr.addWidget(btn_x, 0, Qt.AlignmentFlag.AlignTop)
        card_lay.addLayout(hdr)

        # Páginas del asistente
        self.stack = QStackedWidget(card)
        self._build_step_welcome(card)
        self._build_step_region(card)
        self._build_step_gemini(card)
        self._build_step_displays(card)
        self._build_step_privacy(card)
        card_lay.addWidget(self.stack, 1)

        # Pie de navegación
        foot = QHBoxLayout()
        foot.setSpacing(8)
        self.btn_skip = QPushButton("Omitir", card)
        self.btn_skip.setObjectName("BtnSec")
        self.btn_skip.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_skip.clicked.connect(self.skip_onboarding)

        self.btn_prev = QPushButton("Anterior", card)
        self.btn_prev.setObjectName("BtnSec")
        self.btn_prev.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_prev.clicked.connect(self._go_prev)

        self.btn_next = QPushButton("Siguiente", card)
        self.btn_next.setObjectName("BtnStart")
        self.btn_next.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_next.clicked.connect(self._go_next)

        self.btn_start = QPushButton("Comenzar", card)
        self.btn_start.setObjectName("BtnStart")
        self.btn_start.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_start.clicked.connect(self._on_confirm)

        foot.addWidget(self.btn_skip)
        foot.addStretch(1)
        foot.addWidget(self.btn_prev)
        foot.addWidget(self.btn_next)
        foot.addWidget(self.btn_start)
        card_lay.addLayout(foot)

        root.addWidget(card)
        self._sync_step_ui()

    def _build_step_welcome(self, parent: QWidget) -> None:
        page = QWidget(parent)
        vl = QVBoxLayout(page)
        vl.setContentsMargins(0, 0, 0, 0)
        vl.setSpacing(9)

        tips = [
            ("home", "Píldora y modos (Ctrl+Alt+V)", "Pasa el cursor o haz clic para expandir entre Minimalista y Completo."),
            ("upload_drop", "Estante inteligente", "Arrastra archivos hacia/desde la píldora para guardarlos temporalmente."),
            ("music", "Modo Bolita (Ctrl+Alt+S)", "Contrae la isla a un disco compacto con el aura discreta de tu música."),
            ("gemini", "Spotlight rápido (Ctrl+Alt+Espacio)", "Conversor local sin conexión, calculadora y Gemini opcional."),
        ]
        for icon_name, heading, desc in tips:
            tip_box = QFrame(page)
            tip_box.setObjectName("TipCard")
            tl = QHBoxLayout(tip_box)
            tl.setContentsMargins(12, 8, 12, 8)
            tl.setSpacing(10)
            ic = QLabel(tip_box)
            ic.setFixedSize(20, 20)
            ic.setPixmap(draw_icon_pixmap(icon_name, size=18, color="#E5E7EE"))
            tl.addWidget(ic, 0, Qt.AlignmentFlag.AlignTop)
            txt_col = QVBoxLayout()
            txt_col.setSpacing(1)
            h_lbl = QLabel(heading, tip_box)
            h_lbl.setStyleSheet("font-size: 12.5px; font-weight: 600; color: #F8FAFC;")
            d_lbl = QLabel(desc, tip_box)
            d_lbl.setWordWrap(True)
            d_lbl.setStyleSheet("font-size: 11.5px; color: #94A3B8;")
            txt_col.addWidget(h_lbl)
            txt_col.addWidget(d_lbl)
            tl.addLayout(txt_col, 1)
            vl.addWidget(tip_box)

        self.chk_startup = QCheckBox("Iniciar Ailand automáticamente con Windows", page)
        self.chk_startup.setChecked(self._initial_startup)
        vl.addWidget(self.chk_startup)
        vl.addStretch()
        self.stack.addWidget(page)

    def _build_step_region(self, parent: QWidget) -> None:
        page = QWidget(parent)
        vl = QVBoxLayout(page)
        vl.setContentsMargins(0, 4, 0, 0)
        vl.setSpacing(10)

        box = QFrame(page)
        box.setObjectName("TipCard")
        bl = QVBoxLayout(box)
        bl.setContentsMargins(12, 10, 12, 10)
        bl.setSpacing(8)

        lbl = QLabel("Ciudad para el Clima (opcional)", box)
        lbl.setStyleSheet("font-size: 13px; font-weight: 600;")
        bl.addWidget(lbl)

        cur_city = self.storage.get_setting("weather_city")
        fallback_city = cur_city if isinstance(cur_city, dict) else default_city_from_locale()
        self.city_status_lbl = QLabel(
            f"Ciudad actual/respaldo: {fallback_city.get('name', '')} ({fallback_city.get('region', '')})",
            box,
        )
        self.city_status_lbl.setStyleSheet("font-size: 11.5px; color: #94A3B8;")
        self.city_status_lbl.setWordWrap(True)
        bl.addWidget(self.city_status_lbl)

        srow = QHBoxLayout()
        self.city_search_in = QLineEdit(box)
        self.city_search_in.setPlaceholderText("Buscar ciudad (ej. Madrid, Bogotá, Austin)...")
        self.city_search_in.returnPressed.connect(self._search_city)
        self.btn_city_search = QPushButton("Buscar", box)
        self.btn_city_search.setObjectName("BtnSec")
        self.btn_city_search.clicked.connect(self._search_city)
        srow.addWidget(self.city_search_in, 1)
        srow.addWidget(self.btn_city_search)
        bl.addLayout(srow)

        self.city_results = QListWidget(box)
        self.city_results.setMaximumHeight(92)
        self.city_results.setVisible(False)
        self.city_results.itemClicked.connect(self._pick_city)
        bl.addWidget(self.city_results)
        vl.addWidget(box)

        cur_box = QFrame(page)
        cur_box.setObjectName("TipCard")
        cl = QHBoxLayout(cur_box)
        cl.setContentsMargins(12, 10, 12, 10)
        cl.setSpacing(10)
        cl_lbl = QLabel("Moneda predeterminada:", cur_box)
        cl_lbl.setStyleSheet("font-size: 12.5px; font-weight: 600;")
        self.currency_combo = QComboBox(cur_box)
        for code in SUPPORTED_CURRENCIES:
            self.currency_combo.addItem(code, code)
        def_cur = (
            self._converter.get_default_currency()
            if self._converter is not None
            else (str(self.storage.get_setting("default_currency", "") or "").upper() or detect_system_currency())
        )
        cidx = self.currency_combo.findData(def_cur)
        if cidx >= 0:
            self.currency_combo.setCurrentIndex(cidx)
        cl.addWidget(cl_lbl)
        cl.addStretch()
        cl.addWidget(self.currency_combo)
        vl.addWidget(cur_box)
        vl.addStretch()
        self.stack.addWidget(page)

        if self._weather is not None:
            try:
                self._weather.search_results_ready.connect(self._on_city_results)
            except Exception:
                pass

    def _build_step_gemini(self, parent: QWidget) -> None:
        page = QWidget(parent)
        vl = QVBoxLayout(page)
        vl.setContentsMargins(0, 4, 0, 0)
        vl.setSpacing(10)

        box = QFrame(page)
        box.setObjectName("TipCard")
        bl = QVBoxLayout(box)
        bl.setContentsMargins(12, 12, 12, 12)
        bl.setSpacing(8)
        t = QLabel("Clave de Google Gemini API (opcional)", box)
        t.setStyleSheet("font-size: 13px; font-weight: 600;")
        d = QLabel(
            "Si tienes una API key gratuita de Google AI Studio, pégala aquí. "
            "Se guardará cifrada localmente con Windows DPAPI en tu PC. Sin clave, el conversor y calculadora locales siguen funcionando.",
            box,
        )
        d.setWordWrap(True)
        d.setStyleSheet("font-size: 11.5px; color: #94A3B8;")
        self.ob_gemini_in = QLineEdit(box)
        self.ob_gemini_in.setEchoMode(QLineEdit.EchoMode.Password)
        self.ob_gemini_in.setPlaceholderText("Pega tu API key aquí o déjalo vacío para omitir...")
        if self._gemini is not None:
            cur = self._gemini.get_api_key()
            if cur:
                self.ob_gemini_in.setText(cur)
        bl.addWidget(t)
        bl.addWidget(d)
        bl.addWidget(self.ob_gemini_in)
        vl.addWidget(box)
        vl.addStretch()
        self.stack.addWidget(page)

    def _build_step_displays(self, parent: QWidget) -> None:
        page = QWidget(parent)
        vl = QVBoxLayout(page)
        vl.setContentsMargins(0, 4, 0, 0)
        vl.setSpacing(10)

        box = QFrame(page)
        box.setObjectName("TipCard")
        bl = QVBoxLayout(box)
        bl.setContentsMargins(12, 12, 12, 12)
        bl.setSpacing(8)
        t = QLabel("Guardar primer perfil de pantalla y audio (opcional)", box)
        t.setStyleSheet("font-size: 13px; font-weight: 600;")
        try:
            active_mons = [d for d in list_displays() if d.get("active")]
            mon_desc = (
                f"{len(active_mons)} monitor(es) activo(s): "
                + ", ".join(str(m.get("name") or "Monitor") for m in active_mons[:3])
                if active_mons
                else "No se detectaron monitores activos."
            )
        except Exception:
            mon_desc = "Puedes guardar perfiles luego desde Configuración → Pantallas."
        self.ob_disp_info = QLabel(mon_desc, box)
        self.ob_disp_info.setWordWrap(True)
        self.ob_disp_info.setStyleSheet("font-size: 11.5px; color: #94A3B8;")

        row = QHBoxLayout()
        self.ob_prof_name_in = QLineEdit(box)
        self.ob_prof_name_in.setPlaceholderText("Nombre del perfil (ej. Escritorio, TV)...")
        self.btn_ob_save_prof = QPushButton("Guardar disposición actual", box)
        self.btn_ob_save_prof.setObjectName("BtnSec")
        self.btn_ob_save_prof.clicked.connect(self._save_first_profile)
        row.addWidget(self.ob_prof_name_in, 1)
        row.addWidget(self.btn_ob_save_prof)

        self.ob_prof_status = QLabel("", box)
        self.ob_prof_status.setStyleSheet("font-size: 11.5px; color: #6BA4C8;")

        bl.addWidget(t)
        bl.addWidget(self.ob_disp_info)
        bl.addLayout(row)
        bl.addWidget(self.ob_prof_status)
        vl.addWidget(box)
        vl.addStretch()
        self.stack.addWidget(page)

    def _build_step_privacy(self, parent: QWidget) -> None:
        scroll = QScrollArea(parent)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        scroll.viewport().setAutoFillBackground(False)

        page = QWidget()
        page.setStyleSheet("background: transparent;")
        vl = QVBoxLayout(page)
        vl.setContentsMargins(0, 2, 4, 2)
        vl.setSpacing(8)

        box = QFrame(page)
        box.setObjectName("TipCard")
        bl = QVBoxLayout(box)
        bl.setContentsMargins(12, 10, 12, 10)
        bl.setSpacing(6)
        t = QLabel("Privacidad: lectura de notificaciones y códigos OTP", box)
        t.setStyleSheet("font-size: 13px; font-weight: 600;")
        d = QLabel(
            "Ambas funciones están desactivadas por defecto. Si las activas, Ailand lee los avisos en RAM "
            "para mostrarlos en la isla o detectar códigos 2FA sin guardarlos en disco ni enviarlos a terceros.",
            box,
        )
        d.setWordWrap(True)
        d.setStyleSheet("font-size: 11px; color: #94A3B8;")

        self.chk_notif_optin = QCheckBox("Activar lector de notificaciones de Windows", box)
        self.chk_notif_optin.setChecked(bool(self.storage.get_setting("notif_listener_enabled", False)))

        self.chk_otp_optin = QCheckBox("Activar detección de códigos OTP (2FA) en RAM", box)
        self.chk_otp_optin.setChecked(bool(self.storage.get_setting("otp_reader_enabled", False)))

        bl.addWidget(t)
        bl.addWidget(d)
        bl.addWidget(self.chk_notif_optin)
        bl.addWidget(self.chk_otp_optin)
        vl.addWidget(box)

        imap_box = QFrame(page)
        imap_box.setObjectName("TipCard")
        il = QVBoxLayout(imap_box)
        il.setContentsMargins(12, 10, 12, 10)
        il.setSpacing(6)
        it_lbl = QLabel("Correo OTP por IMAP IDLE (opcional y omitible)", imap_box)
        it_lbl.setStyleSheet("font-size: 12.5px; font-weight: 600;")
        il.addWidget(it_lbl)

        cur_prov = str(self.storage.get_setting("otp_imap_provider", "gmail") or "gmail").strip().lower()
        if cur_prov not in IMAP_PRESETS or cur_prov in IMAP_UNAVAILABLE_PROVIDERS:
            cur_prov = "gmail"

        prov_row = QHBoxLayout()
        prov_lbl = QLabel("Proveedor:", imap_box)
        prov_lbl.setStyleSheet("font-size: 11.5px;")
        self.ob_imap_provider = QComboBox(imap_box)
        for pid, (plabel, _phost) in IMAP_PRESETS.items():
            self.ob_imap_provider.addItem(plabel, pid)
        model = self.ob_imap_provider.model()
        if isinstance(model, QStandardItemModel):
            for idx in range(self.ob_imap_provider.count()):
                pid = str(self.ob_imap_provider.itemData(idx) or "")
                if pid in IMAP_UNAVAILABLE_PROVIDERS:
                    item = model.item(idx)
                    if item is not None:
                        item.setEnabled(False)
        pidx = self.ob_imap_provider.findData(cur_prov)
        if pidx >= 0:
            self.ob_imap_provider.setCurrentIndex(pidx)
        self.ob_imap_provider.currentIndexChanged.connect(self._on_ob_imap_provider_changed)
        prov_row.addWidget(prov_lbl)
        prov_row.addWidget(self.ob_imap_provider, 1)
        il.addLayout(prov_row)

        self.ob_imap_custom_row = QWidget(imap_box)
        cr = QHBoxLayout(self.ob_imap_custom_row)
        cr.setContentsMargins(0, 0, 0, 0)
        cr.setSpacing(6)
        self.ob_imap_host = QLineEdit(self.ob_imap_custom_row)
        self.ob_imap_host.setPlaceholderText("imap.servidor.com")
        self.ob_imap_host.setText(str(self.storage.get_setting("otp_imap_host", "") or ""))
        self.ob_imap_port = QLineEdit(self.ob_imap_custom_row)
        self.ob_imap_port.setFixedWidth(56)
        self.ob_imap_port.setText(str(self.storage.get_setting("otp_imap_port", 993) or 993))
        cr.addWidget(self.ob_imap_host, 1)
        cr.addWidget(self.ob_imap_port)
        il.addWidget(self.ob_imap_custom_row)

        self.ob_imap_email = QLineEdit(imap_box)
        self.ob_imap_email.setPlaceholderText("Correo electrónico (opcional)")
        self.ob_imap_email.setText(str(self.storage.get_setting("otp_imap_email", "") or ""))
        self.ob_imap_email.textChanged.connect(lambda _t: setattr(self, "_imap_cleared", False))
        il.addWidget(self.ob_imap_email)

        pw_row = QHBoxLayout()
        pw_row.setSpacing(6)
        self.ob_imap_pass = QLineEdit(imap_box)
        self.ob_imap_pass.setEchoMode(QLineEdit.EchoMode.Password)
        self._ob_has_saved_pwd = bool(self.storage.get_setting("otp_imap_password_dpapi", ""))
        self.ob_imap_pass.setPlaceholderText(
            "Guardada con DPAPI (escribe para cambiarla)"
            if self._ob_has_saved_pwd
            else "Contraseña de aplicación (opcional)"
        )
        self.ob_imap_pass.textChanged.connect(lambda _t: setattr(self, "_imap_cleared", False))
        btn_ob_eye = QPushButton("Ver", imap_box)
        btn_ob_eye.setObjectName("BtnSec")
        btn_ob_eye.clicked.connect(
            lambda: self.ob_imap_pass.setEchoMode(
                QLineEdit.EchoMode.Normal
                if self.ob_imap_pass.echoMode() == QLineEdit.EchoMode.Password
                else QLineEdit.EchoMode.Password
            )
        )
        pw_row.addWidget(self.ob_imap_pass, 1)
        pw_row.addWidget(btn_ob_eye)
        il.addLayout(pw_row)

        help_lbl = QLabel(
            f'Gmail exige <b>Verificación en 2 pasos</b> y '
            f'<a style="color:#C084FC;" href="{GMAIL_APP_PASSWORD_URL}">Contraseña de aplicación</a>. '
            "Cuentas de trabajo/escuela pueden bloquearla. Se guarda con Windows DPAPI.",
            imap_box,
        )
        help_lbl.setWordWrap(True)
        help_lbl.setOpenExternalLinks(True)
        help_lbl.setTextFormat(Qt.TextFormat.RichText)
        help_lbl.setStyleSheet("font-size: 10.5px; color: #94A3B8;")
        il.addWidget(help_lbl)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(6)
        self.btn_ob_imap_test = QPushButton("Probar conexión", imap_box)
        self.btn_ob_imap_test.setObjectName("BtnSec")
        self.btn_ob_imap_test.clicked.connect(self._test_ob_imap)
        self.btn_ob_imap_clear = QPushButton("Borrar cuenta", imap_box)
        self.btn_ob_imap_clear.setObjectName("BtnSec")
        self.btn_ob_imap_clear.clicked.connect(self._clear_ob_imap)
        btn_row.addWidget(self.btn_ob_imap_test)
        btn_row.addWidget(self.btn_ob_imap_clear)
        btn_row.addStretch()
        il.addLayout(btn_row)

        self.ob_imap_status = QLabel(
            "Cuenta guardada" if self._ob_has_saved_pwd else "Opcional • Sin cuenta configurada",
            imap_box,
        )
        self.ob_imap_status.setWordWrap(True)
        self.ob_imap_status.setStyleSheet("font-size: 11px; color: #6BA4C8;")
        il.addWidget(self.ob_imap_status)

        self._on_ob_imap_provider_changed()
        vl.addWidget(imap_box)
        vl.addStretch()
        scroll.setWidget(page)
        self.stack.addWidget(scroll)

    def _sync_step_ui(self) -> None:
        idx = self.stack.currentIndex()
        total = self.stack.count()
        titles = (
            "Bienvenida",
            "Ubicación y moneda",
            "Gemini API (opcional)",
            "Perfiles de pantalla",
            "Privacidad y OTP",
        )
        label = titles[idx] if idx < len(titles) else ""
        self.step_sub_lbl.setText(f"Paso {idx + 1} de {total} • {label}")
        self.btn_prev.setVisible(idx > 0)
        self.btn_next.setVisible(idx < total - 1)
        self.btn_start.setVisible(idx == total - 1)

    def _go_prev(self) -> None:
        idx = self.stack.currentIndex()
        if idx > 0:
            self.stack.setCurrentIndex(idx - 1)
            self._sync_step_ui()

    def _go_next(self) -> None:
        idx = self.stack.currentIndex()
        if idx + 1 < self.stack.count():
            self.stack.setCurrentIndex(idx + 1)
            self._sync_step_ui()

    def _search_city(self) -> None:
        q = self.city_search_in.text().strip()
        if not q or self._weather is None:
            return
        self.city_status_lbl.setText("Buscando...")
        self._weather.search_cities(q)

    def _on_city_results(self, results: list) -> None:
        self.city_results.clear()
        if not results:
            self.city_results.setVisible(False)
            self.city_status_lbl.setText("Sin resultados para esa búsqueda.")
            return
        for r in results:
            item = QListWidgetItem(f"{r['name']} — {r['region']}")
            item.setData(Qt.ItemDataRole.UserRole, r)
            self.city_results.addItem(item)
        self.city_results.setVisible(True)

    def _pick_city(self, item: QListWidgetItem) -> None:
        data = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(data, dict):
            return
        self._selected_city = dict(data)
        self.city_status_lbl.setText(f"Seleccionada: {data['name']} ({data['region']})")
        self.city_results.setVisible(False)

    def _save_first_profile(self) -> None:
        if self._display_audio is None:
            self.ob_prof_status.setText("Abre Configuración → Pantallas para guardar perfiles.")
            return
        name = self.ob_prof_name_in.text().strip() or "Escritorio"
        entry = self._display_audio.capture_profile(name)
        self.ob_prof_status.setText(
            f"Perfil «{entry.get('name')}» guardado ({len(entry.get('monitors') or [])} monitor(es))."
        )

    def skip_onboarding(self) -> None:
        """Omite el asistente sin modificar configuraciones opcionales."""
        self.storage.set_setting("onboarding_done", True)
        self.reject()

    def _current_ob_imap_fields(self) -> tuple[str, str, int]:
        prov = str(self.ob_imap_provider.currentData() or "gmail").strip().lower()
        preset_host = IMAP_PRESETS.get(prov, ("", ""))[1]
        host = self.ob_imap_host.text().strip() if prov == "custom" else preset_host
        try:
            port = max(1, min(65535, int(self.ob_imap_port.text().strip() or "993")))
        except ValueError:
            port = 993
        return prov, host, port

    def _on_ob_imap_provider_changed(self) -> None:
        if not hasattr(self, "ob_imap_provider"):
            return
        prov = str(self.ob_imap_provider.currentData() or "gmail").strip().lower()
        is_custom = prov == "custom"
        self.ob_imap_custom_row.setVisible(is_custom)
        if not is_custom:
            self.ob_imap_host.setText(IMAP_PRESETS.get(prov, ("", ""))[1])
            self.ob_imap_port.setText("993")

    def _test_ob_imap(self) -> None:
        if self._imap_testing:
            return
        prov, host, port = self._current_ob_imap_fields()
        ok_prov, prov_err = is_imap_provider_available(prov, host)
        if not ok_prov:
            self.ob_imap_status.setText(prov_err)
            return
        email_addr = self.ob_imap_email.text().strip()
        pwd = self.ob_imap_pass.text().strip()
        if not pwd and self._ob_has_saved_pwd:
            blob = str(self.storage.get_setting("otp_imap_password_dpapi", "") or "")
            pwd = dpapi_decrypt_b64(blob) if blob else ""
        if not host or not email_addr or not pwd:
            self.ob_imap_status.setText("Escribe correo y contraseña de aplicación para probar.")
            return
        self._imap_testing = True
        self.btn_ob_imap_test.setEnabled(False)
        self.ob_imap_status.setText("Probando conexión...")

        def _worker() -> None:
            ok, msg = test_imap_connection(host, email_addr, pwd, port=port, provider=prov)
            try:
                self._imap_test_done.emit(bool(ok), str(msg))
            except RuntimeError:
                pass

        threading.Thread(target=_worker, daemon=True).start()

    def _on_ob_imap_test_finished(self, _ok: bool, msg: str) -> None:
        self._imap_testing = False
        if hasattr(self, "btn_ob_imap_test"):
            self.btn_ob_imap_test.setEnabled(True)
        if hasattr(self, "ob_imap_status"):
            self.ob_imap_status.setText(msg)

    def _clear_ob_imap(self) -> None:
        self._imap_cleared = True
        self._ob_has_saved_pwd = False
        self.ob_imap_email.clear()
        self.ob_imap_pass.clear()
        self.ob_imap_pass.setPlaceholderText("Contraseña de aplicación (opcional)")
        self.ob_imap_status.setText("Cuenta borrada")
        if self._on_otp_imap_cleared is not None:
            self._on_otp_imap_cleared()
        else:
            self.storage.set_setting("otp_imap_enabled", False)
            self.storage.set_setting("otp_imap_host", "")
            self.storage.set_setting("otp_imap_email", "")
            self.storage.set_setting("otp_imap_password_dpapi", "")

    def _on_confirm(self) -> None:
        self.storage.set_setting("onboarding_done", True)
        desired_startup = bool(self.chk_startup.isChecked())
        if desired_startup != self._initial_startup:
            set_startup_enabled(desired_startup)

        if self._selected_city is not None:
            if self._weather is not None:
                self._weather.set_city(
                    self._selected_city["name"],
                    self._selected_city["region"],
                    self._selected_city["latitude"],
                    self._selected_city["longitude"],
                )
            else:
                self.storage.set_setting("weather_city", self._selected_city)

        cur = str(self.currency_combo.currentData() or "").strip().upper()
        if cur:
            if self._converter is not None:
                self._converter.set_default_currency(cur)
            else:
                self.storage.set_setting("default_currency", cur)

        key_txt = self.ob_gemini_in.text().strip()
        if key_txt and self._gemini is not None:
            self._gemini.set_api_key(key_txt)

        notif_opt = bool(self.chk_notif_optin.isChecked())
        otp_opt = bool(self.chk_otp_optin.isChecked())
        prov, host, port = self._current_ob_imap_fields()
        imap_email = self.ob_imap_email.text().strip()
        imap_pwd = self.ob_imap_pass.text().strip()
        has_imap_creds = bool(host and imap_email and (imap_pwd or self._ob_has_saved_pwd))
        if has_imap_creds and not self._imap_cleared and is_imap_provider_available(prov, host)[0]:
            otp_opt = True

        if self._on_privacy_changed is not None:
            self._on_privacy_changed(notif_opt, otp_opt)
        else:
            self.storage.set_setting("notif_listener_enabled", notif_opt)
            self.storage.set_setting("otp_reader_enabled", otp_opt)

        if has_imap_creds and not self._imap_cleared and is_imap_provider_available(prov, host)[0]:
            payload = {
                "enabled": True,
                "provider": prov,
                "host": host,
                "port": port,
                "email": imap_email,
                "password": imap_pwd,
                "keep_existing_password": bool(not imap_pwd and self._ob_has_saved_pwd),
            }
            if self._on_otp_imap_changed is not None:
                self._on_otp_imap_changed(payload)
            else:
                if imap_pwd:
                    enc = dpapi_encrypt_b64(imap_pwd, description="AilandImapAppPassword")
                    if not enc:
                        log.warning("Fallo cifrado DPAPI en onboarding para contraseña IMAP.")
                        self.accept()
                        return
                    self.storage.set_setting("otp_imap_password_dpapi", enc)
                self.storage.set_setting("otp_imap_enabled", True)
                self.storage.set_setting("otp_imap_provider", prov)
                self.storage.set_setting("otp_imap_host", host)
                self.storage.set_setting("otp_imap_port", port)
                self.storage.set_setting("otp_imap_email", imap_email)

        self.accept()
