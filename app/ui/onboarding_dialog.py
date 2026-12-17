"""Diálogo interactivo y omitible de bienvenida / configuración inicial para Ailand."""

from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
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
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from app.config import APP_VERSION, resource_path
from app.icons import draw_icon_pixmap
from app.services.converter_service import SUPPORTED_CURRENCIES, detect_system_currency
from app.services.system_monitor import is_startup_enabled, set_startup_enabled
from app.services.weather_service import default_city_from_locale
from app.storage import StorageManager
from modules.display_audio import list_displays


class OnboardingDialog(QDialog):
    """Asistente inicial de 5 pasos (todos opcionales y omitibles)."""

    def __init__(
        self,
        storage: StorageManager,
        weather=None,
        converter=None,
        gemini=None,
        display_audio=None,
        on_privacy_changed: Optional[Callable[[bool, bool], None]] = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.storage = storage
        self._weather = weather
        self._converter = converter
        self._gemini = gemini
        self._display_audio = display_audio
        self._on_privacy_changed = on_privacy_changed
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
            QLineEdit, QComboBox, QListWidget {
                background-color: rgba(255, 255, 255, 0.06);
                color: #F8FAFC;
                border: 1px solid rgba(255, 255, 255, 0.14);
                border-radius: 8px;
                padding: 6px 10px;
                font-size: 12px;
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
                padding: 8px 18px;
                font-size: 12.5px;
                font-weight: 600;
            }
            QPushButton#BtnStart:hover {
                background-color: #A855F7;
            }
            QPushButton#BtnSec {
                background-color: rgba(255, 255, 255, 0.07);
                color: #E2E8F0;
                border: 1px solid rgba(255, 255, 255, 0.14);
                border-radius: 10px;
                padding: 7px 14px;
                font-size: 12px;
            }
            QPushButton#BtnSec:hover {
                background-color: rgba(255, 255, 255, 0.13);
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
            px = draw_icon_pixmap("gemini", size=34, color="#C084FC")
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

        btn_x = QPushButton("✕", card)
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
            ic.setPixmap(draw_icon_pixmap(icon_name, size=18, color="#C084FC"))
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
        self.ob_prof_status.setStyleSheet("font-size: 11.5px; color: #C084FC;")

        bl.addWidget(t)
        bl.addWidget(self.ob_disp_info)
        bl.addLayout(row)
        bl.addWidget(self.ob_prof_status)
        vl.addWidget(box)
        vl.addStretch()
        self.stack.addWidget(page)

    def _build_step_privacy(self, parent: QWidget) -> None:
        page = QWidget(parent)
        vl = QVBoxLayout(page)
        vl.setContentsMargins(0, 4, 0, 0)
        vl.setSpacing(10)

        box = QFrame(page)
        box.setObjectName("TipCard")
        bl = QVBoxLayout(box)
        bl.setContentsMargins(12, 12, 12, 12)
        bl.setSpacing(8)
        t = QLabel("Privacidad: lectura de notificaciones y códigos OTP", box)
        t.setStyleSheet("font-size: 13px; font-weight: 600;")
        d = QLabel(
            "Ambas funciones están desactivadas por defecto. Si las activas, Ailand lee los avisos en RAM "
            "para mostrarlos en la isla o detectar códigos 2FA sin guardarlos en disco ni enviarlos a terceros.",
            box,
        )
        d.setWordWrap(True)
        d.setStyleSheet("font-size: 11.5px; color: #94A3B8;")

        self.chk_notif_optin = QCheckBox("Activar lector de notificaciones de Windows", box)
        self.chk_notif_optin.setChecked(bool(self.storage.get_setting("notif_listener_enabled", False)))

        self.chk_otp_optin = QCheckBox("Activar detección de códigos OTP (2FA) en RAM", box)
        self.chk_otp_optin.setChecked(bool(self.storage.get_setting("otp_reader_enabled", False)))

        bl.addWidget(t)
        bl.addWidget(d)
        bl.addWidget(self.chk_notif_optin)
        bl.addWidget(self.chk_otp_optin)
        vl.addWidget(box)
        vl.addStretch()
        self.stack.addWidget(page)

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
        if self._on_privacy_changed is not None:
            self._on_privacy_changed(notif_opt, otp_opt)
        else:
            self.storage.set_setting("notif_listener_enabled", notif_opt)
            self.storage.set_setting("otp_reader_enabled", otp_opt)

        self.accept()
