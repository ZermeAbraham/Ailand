"""Página Integraciones de Configuración (Gemini, Discord Local RPC, OTP/IMAP)."""

from __future__ import annotations

import threading
from typing import Callable, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QStandardItemModel
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.config import DEFAULT_OTP_PASTE_HOTKEY, OTP_PASTE_HOTKEY_PRESETS, parse_hotkey_spec
from app.icons import get_icon
from app.services.gemini_service import GeminiService
from app.themes import ThemeSpec
from app.ui.settings.widgets import (
    MacSettingsGroup,
    SettingsPageBase,
    section_label,
    toggle_echo,
)
from modules.otp_reader import (
    GMAIL_APP_PASSWORD_URL,
    IMAP_PRESETS,
    IMAP_UNAVAILABLE_PROVIDERS,
    is_imap_provider_available,
    test_imap_connection,
)


class IntegrationsPage(SettingsPageBase):
    """Configuración de Google Gemini API, Discord Local RPC y privacidad/IMAP OTP."""

    _imap_test_done = Signal(bool, str)

    def __init__(
        self,
        gemini: GeminiService,
        modules_state: dict[str, bool],
        on_toast: Callable[[str, str], None],
        on_enable_module: Optional[Callable[[str], None]] = None,
        on_otp_hotkey_updated: Optional[Callable[[str], None]] = None,
        otp_imap_config: Optional[dict] = None,
        on_otp_imap_changed: Optional[Callable[[dict], None]] = None,
        on_otp_imap_cleared: Optional[Callable[[], None]] = None,
        on_otp_imap_test: Optional[Callable[[str, str, int, str, str], tuple[bool, str]]] = None,
        otp_paste_hotkey: str = DEFAULT_OTP_PASTE_HOTKEY,
        on_otp_paste_hotkey_changed: Optional[Callable[[str], tuple[bool, str]]] = None,
        otp_diagnostic: Optional[dict] = None,
        notif_listener_enabled: bool = False,
        on_notif_listener_enabled: Optional[Callable[[bool], None]] = None,
        otp_reader_enabled: bool = False,
        on_otp_reader_enabled: Optional[Callable[[bool], None]] = None,
        otp_allow_any_app: bool = False,
        on_otp_allow_any_app: Optional[Callable[[bool], None]] = None,
        on_recheck_notif_permission: Optional[Callable[[], None]] = None,
        on_test_otp_demo: Optional[Callable[[], None]] = None,
        discord_service=None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.gemini = gemini
        self._modules_state = modules_state
        self._on_toast = on_toast
        self._on_enable_module = on_enable_module
        self._on_otp_hotkey_updated = on_otp_hotkey_updated
        self._discord_service = discord_service
        self._otp_imap_config: dict = dict(otp_imap_config or {})
        self._on_otp_imap_changed = on_otp_imap_changed
        self._on_otp_imap_cleared = on_otp_imap_cleared
        self._on_otp_imap_test = on_otp_imap_test
        self._otp_paste_hotkey = (otp_paste_hotkey or DEFAULT_OTP_PASTE_HOTKEY).strip()
        self._on_otp_paste_hotkey_changed = on_otp_paste_hotkey_changed
        self._otp_diagnostic: dict = dict(otp_diagnostic or {})
        self._notif_listener_enabled = bool(notif_listener_enabled)
        self._on_notif_listener_enabled = on_notif_listener_enabled
        self._otp_reader_enabled = bool(otp_reader_enabled)
        self._on_otp_reader_enabled = on_otp_reader_enabled
        self._otp_allow_any_app = bool(otp_allow_any_app)
        self._on_otp_allow_any_app = on_otp_allow_any_app
        self._on_recheck_notif_permission = on_recheck_notif_permission
        self._on_test_otp_demo = on_test_otp_demo
        self._imap_testing = False
        self._imap_test_done.connect(self._on_imap_test_finished)

        vl = QVBoxLayout(self)
        vl.setContentsMargins(0, 2, 6, 8)
        vl.setSpacing(10)

        self._build_gemini_group(vl)
        self._build_discord_group(vl)
        self._build_otp_privacy_group(vl)
        self._build_otp_imap_group(vl)
        self._build_otp_diagnostic_group(vl)

        vl.addStretch()
        self._update_integrations_summary()

    def _build_gemini_group(self, vl: QVBoxLayout) -> None:
        self.gemini_disabled_banner = QFrame()
        self.gemini_disabled_banner.setObjectName("MacBanner")
        bl = QHBoxLayout(self.gemini_disabled_banner)
        bl.setContentsMargins(14, 10, 14, 10)
        bl.setSpacing(10)
        b_msg = QLabel("El módulo Gemini API está desactivado actualmente.")
        b_msg.setObjectName("MacRowSub")
        btn_enable_gem = QPushButton("Activar módulo")
        btn_enable_gem.setObjectName("AccentBtn")
        btn_enable_gem.clicked.connect(
            lambda: self._on_enable_module("gemini") if self._on_enable_module else None
        )
        bl.addWidget(b_msg, 1)
        bl.addWidget(btn_enable_gem)
        self.gemini_disabled_banner.setVisible(not self._modules_state.get("gemini", True))
        vl.addWidget(self.gemini_disabled_banner)

        vl.addWidget(section_label("Google Gemini API"))
        gi = MacSettingsGroup()

        self.int_status_badge = QLabel()
        self.int_status_badge.setObjectName("Badge")
        gi.add_row(
            "Estado de la clave",
            self.int_status_badge,
            "Se guarda cifrada localmente con Windows DPAPI en tu PC",
        )

        key_wrap = QWidget()
        kw = QHBoxLayout(key_wrap)
        kw.setContentsMargins(4, 8, 4, 8)
        kw.setSpacing(8)
        k_lbl = QLabel("API Key:")
        k_lbl.setObjectName("MacRowTitle")
        self.key_in = QLineEdit()
        self.key_in.setEchoMode(QLineEdit.EchoMode.Password)
        self.key_in.setPlaceholderText("Pega tu clave de Google AI Studio...")
        self.key_in.setText(self.gemini.get_api_key())
        self.btn_eye_key = QPushButton()
        self.btn_eye_key.setObjectName("GhostBtn")
        self.btn_eye_key.setFixedSize(28, 28)
        self.btn_eye_key.setToolTip("Mostrar / ocultar clave")
        self.btn_eye_key.clicked.connect(lambda: toggle_echo(self.key_in))
        btn_save_key = QPushButton("Guardar")
        btn_save_key.setObjectName("AccentBtn")
        btn_save_key.clicked.connect(self._save_gemini_key)
        kw.addWidget(k_lbl)
        kw.addWidget(self.key_in, 1)
        kw.addWidget(self.btn_eye_key)
        kw.addWidget(btn_save_key)
        gi.add_custom_row(key_wrap)
        vl.addWidget(gi)

    def _build_discord_group(self, vl: QVBoxLayout) -> None:
        if self._discord_service is None:
            return
        cfg = self._discord_service.get_config()
        vl.addWidget(section_label("Discord (Local RPC — Voz en juegos)"))
        gd = MacSettingsGroup()

        self._discord_enabled_sw = self._make_switch(
            bool(cfg.get("enabled", False)),
            lambda v: self._discord_service.save_config(enabled=bool(v)),
        )
        gd.add_row(
            "Activar integración Discord",
            self._discord_enabled_sw,
            "Atajo global en juego o escritorio: Ctrl + Alt + D (Mute, Ensordecer, Colgar). 0% CPU en reposo.",
        )

        id_wrap = QWidget()
        idl = QHBoxLayout(id_wrap)
        idl.setContentsMargins(4, 8, 4, 8)
        idl.setSpacing(8)
        id_lbl = QLabel("Client ID:")
        id_lbl.setObjectName("MacRowTitle")
        self.discord_client_id_in = QLineEdit()
        self.discord_client_id_in.setPlaceholderText("ID de tu app en Discord Developer Portal")
        self.discord_client_id_in.setText(str(cfg.get("client_id") or ""))
        idl.addWidget(id_lbl)
        idl.addWidget(self.discord_client_id_in, 1)
        gd.add_custom_row(id_wrap)

        sec_wrap = QWidget()
        sl = QHBoxLayout(sec_wrap)
        sl.setContentsMargins(4, 8, 4, 8)
        sl.setSpacing(8)
        sec_lbl = QLabel("Client Secret:")
        sec_lbl.setObjectName("MacRowTitle")
        self.discord_secret_in = QLineEdit()
        self.discord_secret_in.setEchoMode(QLineEdit.EchoMode.Password)
        self.discord_secret_in.setPlaceholderText(
            "Guardado con DPAPI (escribe para cambiarlo)"
            if cfg.get("has_secret")
            else "Se cifra localmente con Windows DPAPI"
        )
        self.btn_eye_discord = QPushButton()
        self.btn_eye_discord.setObjectName("GhostBtn")
        self.btn_eye_discord.setFixedSize(28, 28)
        self.btn_eye_discord.clicked.connect(lambda: toggle_echo(self.discord_secret_in))
        self.btn_discord_connect = QPushButton("Conectar y cargar canales")
        self.btn_discord_connect.setObjectName("ChipBtn")
        self.btn_discord_connect.clicked.connect(self._on_discord_connect_clicked)
        sl.addWidget(sec_lbl)
        sl.addWidget(self.discord_secret_in, 1)
        sl.addWidget(self.btn_eye_discord)
        sl.addWidget(self.btn_discord_connect)
        gd.add_custom_row(sec_wrap)

        ch_wrap = QWidget()
        chl = QHBoxLayout(ch_wrap)
        chl.setContentsMargins(4, 8, 4, 8)
        chl.setSpacing(8)
        ch_lbl = QLabel("Canal objetivo:")
        ch_lbl.setObjectName("MacRowTitle")
        self.discord_channel_combo = QComboBox()
        cur_cid = str(cfg.get("target_channel_id") or "")
        cur_gid = str(cfg.get("target_guild_id") or "")
        cur_g = str(cfg.get("target_guild_name") or "")
        cur_c = str(cfg.get("target_channel_name") or "")
        if cur_cid:
            disp = f"{cur_g} · {cur_c}".strip(" ·") or cur_cid
            self.discord_channel_combo.addItem(disp, (cur_g, cur_gid, cur_cid, cur_c))
        else:
            self.discord_channel_combo.addItem("Sin seleccionar (conecta primero)", ("", "", "", ""))
        self.discord_channel_combo.currentIndexChanged.connect(self._on_discord_channel_picked)
        chl.addWidget(ch_lbl)
        chl.addWidget(self.discord_channel_combo, 1)
        gd.add_custom_row(ch_wrap)

        url_wrap = QWidget()
        ul = QHBoxLayout(url_wrap)
        ul.setContentsMargins(4, 8, 4, 8)
        ul.setSpacing(8)
        u_lbl = QLabel("Enlace respaldo:")
        u_lbl.setObjectName("MacRowTitle")
        self.discord_url_in = QLineEdit()
        self.discord_url_in.setPlaceholderText("https://discord.com/channels/... (opcional)")
        self.discord_url_in.setText(str(cfg.get("channel_url") or ""))
        self.discord_url_in.editingFinished.connect(
            lambda: self._discord_service.save_config(channel_url=self.discord_url_in.text())
        )
        ul.addWidget(u_lbl)
        ul.addWidget(self.discord_url_in, 1)
        gd.add_custom_row(url_wrap)

        games_wrap = QWidget()
        gl = QHBoxLayout(games_wrap)
        gl.setContentsMargins(4, 8, 4, 8)
        gl.setSpacing(8)
        g_lbl = QLabel("Juegos aviso:")
        g_lbl.setObjectName("MacRowTitle")
        self.discord_games_in = QLineEdit()
        self.discord_games_in.setPlaceholderText("cs2.exe, valorant, rocketleague.exe")
        self.discord_games_in.setText(", ".join(cfg.get("trigger_games") or []))
        btn_save_dgames = QPushButton("Guardar")
        btn_save_dgames.setObjectName("ChipBtn")
        btn_save_dgames.clicked.connect(self._save_discord_settings_ui)
        gl.addWidget(g_lbl)
        gl.addWidget(self.discord_games_in, 1)
        gl.addWidget(btn_save_dgames)
        gd.add_custom_row(games_wrap)

        self._discord_start_sw = self._make_switch(
            bool(cfg.get("ask_on_game_start", True)),
            lambda v: self._discord_service.save_config(ask_on_game_start=bool(v)),
        )
        gd.add_row(
            "Preguntar al abrir juego (10s)",
            self._discord_start_sw,
            "Mantiene la isla visible 10 s mostrando [Unirme] / [Ahora no] antes de ocultarla",
        )

        self._discord_exit_sw = self._make_switch(
            bool(cfg.get("ask_on_game_exit", True)),
            lambda v: self._discord_service.save_config(ask_on_game_exit=bool(v)),
        )
        gd.add_row(
            "Preguntar si colgar al cerrar juego",
            self._discord_exit_sw,
            "Al cerrar el juego pregunta [Colgar] / [Quedarme] si sigues en llamada",
        )

        from app.services.discord_service import (
            is_discord_windows_startup_enabled,
            set_discord_windows_startup_enabled,
        )

        def _toggle_discord_only_from_ailand(only_from_ailand: bool) -> None:
            ok = set_discord_windows_startup_enabled(not bool(only_from_ailand))
            if not ok:
                self._discord_no_autostart_sw.blockSignals(True)
                self._discord_no_autostart_sw.setChecked(not bool(only_from_ailand))
                self._discord_no_autostart_sw.blockSignals(False)
                self._on_toast("Discord", "No se pudo actualizar el inicio automático en Windows.")
                return
            msg = (
                "Discord ya no iniciará con Windows (ábrelo desde Ailand)."
                if only_from_ailand
                else "Inicio automático de Discord restaurado."
            )
            self._on_toast("Discord", msg)

        self._discord_no_autostart_sw = self._make_switch(
            not is_discord_windows_startup_enabled(),
            _toggle_discord_only_from_ailand,
        )
        gd.add_row(
            "Abrir Discord solo desde Ailand",
            self._discord_no_autostart_sw,
            "Desactiva el inicio automático de Discord con Windows para no tenerlo en segundo plano",
        )

        self._discord_close_after_sw = self._make_switch(
            bool(cfg.get("close_after_call", False)),
            lambda v: self._discord_service.save_config(close_after_call=bool(v)),
        )
        gd.add_row(
            "Cerrar Discord al colgar (si lo abrió Ailand)",
            self._discord_close_after_sw,
            "Al desconectarte de voz, cierra Discord automáticamente para liberar RAM",
        )

        self.discord_status_lbl = QLabel(
            "Credenciales locales cifradas con DPAPI (no se suben a GitHub ni se borran al actualizar). "
            "Para autorizar, mantén Discord de escritorio abierto y configura Redirect URI: http://127.0.0.1 "
            "en Discord Developer Portal → OAuth2."
        )
        self.discord_status_lbl.setObjectName("MacRowSub")
        self.discord_status_lbl.setWordWrap(True)
        gd.add_custom_row(self.discord_status_lbl)

        self._discord_service.channels_loaded.connect(self._on_discord_channels_loaded)
        self._discord_service.action_finished.connect(self._on_discord_action_feedback)
        vl.addWidget(gd)

    def _build_otp_privacy_group(self, vl: QVBoxLayout) -> None:
        vl.addWidget(section_label("Privacidad: Notificaciones y Códigos OTP (2FA)"))
        go = MacSettingsGroup()
        self._notif_listener_sw = self._make_switch(
            self._notif_listener_enabled,
            self._handle_notif_listener_toggle,
        )
        go.add_row(
            "Leer notificaciones de Windows",
            self._notif_listener_sw,
            "Desactivado por defecto. Lee avisos de Windows en tiempo real en RAM para mostrarlos en la isla (requiere permiso de Windows).",
        )

        self._otp_reader_sw = self._make_switch(
            self._otp_reader_enabled,
            self._handle_otp_reader_toggle,
        )
        go.add_row(
            "Detectar códigos OTP (2FA) en RAM",
            self._otp_reader_sw,
            "Desactivado por defecto. Extrae códigos de verificación en RAM por 30s sin guardarlos en BD ni en el historial Win+V.",
        )

        self._otp_any_app_sw = self._make_switch(
            self._otp_allow_any_app,
            self._handle_otp_allow_any_app_toggle,
        )
        go.add_row(
            "Aceptar OTP de cualquier app de notificaciones",
            self._otp_any_app_sw,
            "Desactivado por defecto (lista permitida estricta). Actívalo si tu app de banco/SMS/2FA aparece como 'No' en Diagnóstico.",
        )

        self.otp_win_badge = QLabel("Activo" if self._otp_reader_enabled else "Desactivado")
        self.otp_win_badge.setObjectName("Badge")
        go.add_row(
            "Estado del lector OTP",
            self.otp_win_badge,
            "Qué sale de tu equipo: nada de notificaciones/OTP; solo salen consultas explícitas a Gemini, Clima, Divisas, Letras y GitHub Releases.",
        )

        hk_box = QWidget()
        hkl = QHBoxLayout(hk_box)
        hkl.setContentsMargins(0, 0, 0, 0)
        hkl.setSpacing(6)
        self.otp_hotkey_combo = QComboBox()
        self.otp_hotkey_combo.setEditable(True)
        self.otp_hotkey_combo.setMinimumWidth(165)
        for preset in OTP_PASTE_HOTKEY_PRESETS:
            self.otp_hotkey_combo.addItem(preset)
        self.otp_hotkey_combo.setCurrentText(self._otp_paste_hotkey)
        self.btn_save_otp_hotkey = QPushButton("Aplicar")
        self.btn_save_otp_hotkey.setObjectName("ChipBtn")
        self.btn_save_otp_hotkey.clicked.connect(self._save_otp_paste_hotkey)
        hkl.addWidget(self.otp_hotkey_combo)
        hkl.addWidget(self.btn_save_otp_hotkey)
        go.add_row(
            "Atajo global para pegar OTP",
            hk_box,
            "Pega el código activo en la ventana actual sin usar Win+V (también puedes pulsar sobre la isla).",
        )
        vl.addWidget(go)

    def _build_otp_imap_group(self, vl: QVBoxLayout) -> None:
        vl.addWidget(section_label("Correo OTP en tiempo real (IMAP IDLE)"))
        gm = MacSettingsGroup()

        imap_cfg = self._otp_imap_config
        cur_prov = str(imap_cfg.get("provider") or "gmail").strip().lower()
        if cur_prov not in IMAP_PRESETS or cur_prov in IMAP_UNAVAILABLE_PROVIDERS:
            cur_prov = "gmail"

        self.imap_provider_combo = QComboBox()
        for pid, (plabel, _phost) in IMAP_PRESETS.items():
            self.imap_provider_combo.addItem(plabel, pid)
        model = self.imap_provider_combo.model()
        if isinstance(model, QStandardItemModel):
            for idx in range(self.imap_provider_combo.count()):
                pid = str(self.imap_provider_combo.itemData(idx) or "")
                if pid in IMAP_UNAVAILABLE_PROVIDERS:
                    item = model.item(idx)
                    if item is not None:
                        item.setEnabled(False)
        pidx = self.imap_provider_combo.findData(cur_prov)
        if pidx >= 0:
            self.imap_provider_combo.setCurrentIndex(pidx)
        self.imap_provider_combo.currentIndexChanged.connect(self._on_imap_provider_changed)
        gm.add_row(
            "Proveedor de correo",
            self.imap_provider_combo,
            "Conexión persistente IMAP IDLE (< 10s, sin cliente abierto, sin marcar como leído).",
        )

        self._imap_server_row_widget = QWidget()
        srw = QHBoxLayout(self._imap_server_row_widget)
        srw.setContentsMargins(4, 8, 4, 8)
        srw.setSpacing(8)
        s_lbl = QLabel("Servidor:")
        s_lbl.setObjectName("MacRowTitle")
        self.imap_host_in = QLineEdit()
        self.imap_host_in.setPlaceholderText("imap.tu-dominio.com")
        preset_host = IMAP_PRESETS.get(cur_prov, ("", ""))[1]
        self.imap_host_in.setText(str(imap_cfg.get("host") or preset_host))
        p_lbl = QLabel("Puerto:")
        p_lbl.setObjectName("MacRowTitle")
        self.imap_port_in = QLineEdit()
        self.imap_port_in.setFixedWidth(64)
        self.imap_port_in.setPlaceholderText("993")
        self.imap_port_in.setText(str(imap_cfg.get("port") or 993))
        srw.addWidget(s_lbl)
        srw.addWidget(self.imap_host_in, 1)
        srw.addWidget(p_lbl)
        srw.addWidget(self.imap_port_in)
        gm.add_custom_row(self._imap_server_row_widget)

        email_wrap = QWidget()
        ew = QHBoxLayout(email_wrap)
        ew.setContentsMargins(4, 8, 4, 8)
        ew.setSpacing(8)
        e_lbl = QLabel("Correo:")
        e_lbl.setObjectName("MacRowTitle")
        self.imap_email_in = QLineEdit()
        self.imap_email_in.setPlaceholderText("tu_correo@gmail.com")
        self.imap_email_in.setText(str(imap_cfg.get("email") or ""))
        ew.addWidget(e_lbl)
        ew.addWidget(self.imap_email_in, 1)
        gm.add_custom_row(email_wrap)

        pass_wrap = QWidget()
        pw = QHBoxLayout(pass_wrap)
        pw.setContentsMargins(4, 8, 4, 8)
        pw.setSpacing(8)
        pass_lbl = QLabel("Contraseña app:")
        pass_lbl.setObjectName("MacRowTitle")
        self.imap_pass_in = QLineEdit()
        self.imap_pass_in.setEchoMode(QLineEdit.EchoMode.Password)
        self._imap_has_saved_password = bool(imap_cfg.get("has_password", False))
        self.imap_pass_in.setPlaceholderText(
            "Guardada con DPAPI (escribe para cambiarla)"
            if self._imap_has_saved_password
            else "Contraseña de aplicación de 16 caracteres"
        )
        self.btn_eye_imap = QPushButton()
        self.btn_eye_imap.setObjectName("GhostBtn")
        self.btn_eye_imap.setFixedSize(28, 28)
        self.btn_eye_imap.setToolTip("Mostrar / ocultar contraseña")
        self.btn_eye_imap.clicked.connect(lambda: toggle_echo(self.imap_pass_in))
        pw.addWidget(pass_lbl)
        pw.addWidget(self.imap_pass_in, 1)
        pw.addWidget(self.btn_eye_imap)
        gm.add_custom_row(pass_wrap)

        help_wrap = QWidget()
        hw = QVBoxLayout(help_wrap)
        hw.setContentsMargins(4, 8, 4, 8)
        hw.setSpacing(4)
        self.imap_help_lbl = QLabel(
            f'Gmail requiere <b>Verificación en 2 pasos</b> activa y una '
            f'<a href="{GMAIL_APP_PASSWORD_URL}">Contraseña de aplicación de Gmail</a>. '
            "Las cuentas de trabajo o escuela (Google Workspace) pueden bloquear esta opción. "
            "Se cifra localmente con Windows DPAPI y nunca se guarda en logs."
        )
        self.imap_help_lbl.setObjectName("MacRowSub")
        self.imap_help_lbl.setWordWrap(True)
        self.imap_help_lbl.setOpenExternalLinks(True)
        self.imap_help_lbl.setTextFormat(Qt.TextFormat.RichText)
        hw.addWidget(self.imap_help_lbl)
        gm.add_custom_row(help_wrap)

        act_wrap = QWidget()
        aw = QHBoxLayout(act_wrap)
        aw.setContentsMargins(4, 8, 4, 8)
        aw.setSpacing(8)
        status_init = str(imap_cfg.get("status_text") or "Sin cuenta configurada")
        self.otp_imap_status_lbl = QLabel(status_init)
        self.otp_imap_status_lbl.setObjectName("MacRowSub")
        self.otp_imap_status_lbl.setWordWrap(True)

        self.btn_imap_test = QPushButton("Probar conexión")
        self.btn_imap_test.setObjectName("ChipBtn")
        self.btn_imap_test.clicked.connect(self._test_imap_connection_ui)

        self.btn_imap_save = QPushButton("Guardar")
        self.btn_imap_save.setObjectName("AccentBtn")
        self.btn_imap_save.clicked.connect(self._save_imap_config)

        self.btn_imap_clear = QPushButton("Borrar cuenta")
        self.btn_imap_clear.setObjectName("ChipBtn")
        self.btn_imap_clear.clicked.connect(self._clear_imap_config)

        aw.addWidget(self.otp_imap_status_lbl, 1)
        aw.addWidget(self.btn_imap_test)
        aw.addWidget(self.btn_imap_save)
        aw.addWidget(self.btn_imap_clear)
        gm.add_custom_row(act_wrap)

        self._on_imap_provider_changed()
        vl.addWidget(gm)

    def _build_otp_diagnostic_group(self, vl: QVBoxLayout) -> None:
        vl.addWidget(section_label("Diagnóstico OTP (Enlace Móvil / Web — sin contenido)"))
        gd = MacSettingsGroup()
        self.diag_perm_lbl = QLabel("—")
        self.diag_perm_lbl.setObjectName("Badge")
        gd.add_row(
            "Permiso de notificaciones Windows",
            self.diag_perm_lbl,
            "Se activa en Configuración de Windows → Privacidad → Notificaciones.",
        )
        self.diag_app_lbl = QLabel("—")
        self.diag_app_lbl.setObjectName("MacRowSub")
        gd.add_row("Última app de origen", self.diag_app_lbl)
        self.diag_allow_lbl = QLabel("—")
        self.diag_allow_lbl.setObjectName("Badge")
        gd.add_row("Pasó lista permitida", self.diag_allow_lbl)
        self.diag_outcome_lbl = QLabel("Sin eventos aún")
        self.diag_outcome_lbl.setObjectName("MacRowSub")
        self.diag_outcome_lbl.setWordWrap(True)
        gd.add_row(
            "Resultado del análisis",
            self.diag_outcome_lbl,
            "Solo muestra estado técnico; nunca guarda asuntos, mensajes ni códigos.",
        )
        diag_btn_wrap = QWidget()
        dbw = QHBoxLayout(diag_btn_wrap)
        dbw.setContentsMargins(4, 8, 4, 8)
        dbw.setSpacing(8)
        self.btn_recheck_notif = QPushButton("Reverificar permiso Windows")
        self.btn_recheck_notif.setObjectName("ChipBtn")
        self.btn_recheck_notif.clicked.connect(
            lambda: self._on_recheck_notif_permission() if self._on_recheck_notif_permission else None
        )
        self.btn_test_otp_demo = QPushButton("Probar código OTP")
        self.btn_test_otp_demo.setObjectName("ChipBtn")
        self.btn_test_otp_demo.clicked.connect(
            lambda: self._on_test_otp_demo() if self._on_test_otp_demo else None
        )
        dbw.addWidget(self.btn_recheck_notif)
        dbw.addWidget(self.btn_test_otp_demo)
        dbw.addStretch()
        gd.add_custom_row(diag_btn_wrap)
        vl.addWidget(gd)
        self.update_otp_diagnostic(self._otp_diagnostic)

    def set_gemini_module_enabled(self, enabled: bool) -> None:
        self.gemini_disabled_banner.setVisible(not bool(enabled))

    def _save_gemini_key(self) -> None:
        self.gemini.set_api_key(self.key_in.text())
        if self._modules_state.get("gemini", True):
            self.gemini.refresh_available_models(force=True)
        self._update_integrations_summary()
        self._on_toast("Gemini API", "Clave guardada localmente.")

    def _update_integrations_summary(self) -> None:
        has_key = bool(self.gemini.get_api_key())
        self.int_status_badge.setText("Configurada" if has_key else "Pendiente")

    def _save_discord_settings_ui(self) -> None:
        if self._discord_service is None:
            return
        from app.services.discord_service import parse_discord_channel_url

        raw_url = self.discord_url_in.text().strip()
        if raw_url and parse_discord_channel_url(raw_url) == ("", ""):
            if hasattr(self, "discord_status_lbl"):
                self.discord_status_lbl.setText("Enlace de canal inválido. Usa https://discord.com/channels/<guild>/<channel>")
            self._on_toast("Discord", "Enlace de canal inválido.")
            return
        games = [g.strip() for g in self.discord_games_in.text().split(",") if g.strip()]
        self._discord_service.save_config(
            client_id=self.discord_client_id_in.text().strip(),
            client_secret=self.discord_secret_in.text().strip() or None,
            channel_url=raw_url,
            trigger_games=games,
        )
        if self.discord_secret_in.text().strip():
            self.discord_secret_in.clear()
            self.discord_secret_in.setPlaceholderText("Guardado con DPAPI (escribe para cambiarlo)")
        self._on_toast("Discord", "Configuración guardada localmente.")

    def _on_discord_connect_clicked(self) -> None:
        if self._discord_service is None:
            return
        self._save_discord_settings_ui()
        if hasattr(self, "btn_discord_connect"):
            self.btn_discord_connect.setEnabled(False)
            self.btn_discord_connect.setText("Conectando...")
        self.discord_status_lbl.setText("Conectando con Discord Local RPC...")
        self._discord_service.authorize_and_load_channels_async()

    def _on_discord_channels_loaded(self, channels: list) -> None:
        if not hasattr(self, "discord_channel_combo"):
            return
        self.discord_channel_combo.blockSignals(True)
        self.discord_channel_combo.clear()
        best_idx = 0
        cfg = self._discord_service.get_config() if self._discord_service else {}
        saved_cid = str(cfg.get("target_channel_id") or "")
        for idx, ch in enumerate(channels):
            gid = str(ch.get("guild_id") or "")
            gname = str(ch.get("guild_name") or "")
            cid = str(ch.get("channel_id") or "")
            cname = str(ch.get("channel_name") or "")
            self.discord_channel_combo.addItem(f"{gname} · {cname}", (gname, gid, cid, cname))
            if (saved_cid and cid == saved_cid) or (not saved_cid and "pordos" in gname.lower()):
                best_idx = idx
        if self.discord_channel_combo.count() > 0:
            self.discord_channel_combo.setCurrentIndex(best_idx)
            self._on_discord_channel_picked(best_idx)
        self.discord_channel_combo.blockSignals(False)

    def _on_discord_channel_picked(self, _idx: int) -> None:
        if self._discord_service is None or not hasattr(self, "discord_channel_combo"):
            return
        data = self.discord_channel_combo.currentData()
        if isinstance(data, tuple) and len(data) == 4:
            gname, gid, cid, cname = data
            self._discord_service.save_config(
                target_guild_name=str(gname),
                target_guild_id=str(gid),
                target_channel_id=str(cid),
                target_channel_name=str(cname),
            )
        elif isinstance(data, tuple) and len(data) == 3:
            gname, cid, cname = data
            self._discord_service.save_config(
                target_guild_name=str(gname),
                target_channel_id=str(cid),
                target_channel_name=str(cname),
            )

    def _on_discord_action_feedback(self, ok: bool, msg: str, _state: object) -> None:
        if hasattr(self, "btn_discord_connect"):
            self.btn_discord_connect.setEnabled(True)
            self.btn_discord_connect.setText("Conectar y cargar canales")
        if hasattr(self, "discord_status_lbl"):
            self.discord_status_lbl.setText(msg if msg else ("Conectado" if ok else "Error"))

    def _handle_notif_listener_toggle(self, enabled: bool) -> None:
        self._notif_listener_enabled = bool(enabled)
        if self._on_notif_listener_enabled is not None:
            self._on_notif_listener_enabled(self._notif_listener_enabled)

    def _handle_otp_reader_toggle(self, enabled: bool) -> None:
        self._otp_reader_enabled = bool(enabled)
        self.otp_win_badge.setText("Activo" if self._otp_reader_enabled else "Desactivado")
        if self._on_otp_reader_enabled is not None:
            self._on_otp_reader_enabled(self._otp_reader_enabled)

    def _handle_otp_allow_any_app_toggle(self, enabled: bool) -> None:
        self._otp_allow_any_app = bool(enabled)
        if self._on_otp_allow_any_app is not None:
            self._on_otp_allow_any_app(self._otp_allow_any_app)

    def sync_privacy_switches(self, notif_enabled: bool, otp_enabled: bool) -> None:
        self._notif_listener_enabled = bool(notif_enabled)
        self._otp_reader_enabled = bool(otp_enabled)
        if hasattr(self, "_notif_listener_sw"):
            self._notif_listener_sw.set_checked_silent(self._notif_listener_enabled)
        if hasattr(self, "_otp_reader_sw"):
            self._otp_reader_sw.set_checked_silent(self._otp_reader_enabled)
        if hasattr(self, "otp_win_badge"):
            self.otp_win_badge.setText("Activo" if self._otp_reader_enabled else "Desactivado")

    def _save_otp_paste_hotkey(self) -> None:
        raw = self.otp_hotkey_combo.currentText().strip()
        if self._on_otp_paste_hotkey_changed is not None:
            ok, msg = self._on_otp_paste_hotkey_changed(raw)
            if ok:
                parsed = parse_hotkey_spec(raw)
                canonical = parsed[2] if parsed is not None else "Desactivado"
                self._otp_paste_hotkey = canonical
                self.otp_hotkey_combo.setCurrentText(canonical)
                if self._on_otp_hotkey_updated is not None:
                    self._on_otp_hotkey_updated(canonical)
            else:
                self.otp_hotkey_combo.setCurrentText(self._otp_paste_hotkey)
            self._on_toast("Atajo OTP", msg)

    def _current_imap_provider_and_host(self) -> tuple[str, str, int]:
        prov = str(self.imap_provider_combo.currentData() or "gmail").strip().lower()
        preset_host = IMAP_PRESETS.get(prov, ("", ""))[1]
        host = self.imap_host_in.text().strip() if prov == "custom" else preset_host
        try:
            port = max(1, min(65535, int(self.imap_port_in.text().strip() or "993")))
        except ValueError:
            port = 993
        return prov, host, port

    def _on_imap_provider_changed(self) -> None:
        if not hasattr(self, "imap_provider_combo"):
            return
        prov = str(self.imap_provider_combo.currentData() or "gmail").strip().lower()
        is_custom = prov == "custom"
        self._imap_server_row_widget.setVisible(is_custom)
        if not is_custom:
            preset_host = IMAP_PRESETS.get(prov, ("", ""))[1]
            self.imap_host_in.setText(preset_host)
            self.imap_port_in.setText("993")

    def set_imap_status(self, text: str, _connected: bool = False) -> None:
        if hasattr(self, "otp_imap_status_lbl"):
            self.otp_imap_status_lbl.setText(str(text or "").strip())

    def update_otp_diagnostic(self, diag: dict) -> None:
        self._otp_diagnostic = dict(diag or {})
        if not hasattr(self, "diag_perm_lbl"):
            return
        perm = str(self._otp_diagnostic.get("permission") or "Desactivado")
        app_src = str(self._otp_diagnostic.get("source_app") or "—")
        allowed = self._otp_diagnostic.get("allowed_source")
        if allowed is True:
            allow_txt = "Sí"
        elif allowed is False:
            allow_txt = "No"
        else:
            allow_txt = "—"
        outcome = str(self._otp_diagnostic.get("outcome") or "Sin eventos aún")
        ts = str(self._otp_diagnostic.get("timestamp") or "")
        self.diag_perm_lbl.setText(perm)
        self.diag_app_lbl.setText(f"{app_src} ({ts})" if ts and app_src != "—" else app_src)
        self.diag_allow_lbl.setText(allow_txt)
        self.diag_outcome_lbl.setText(outcome)

    def _test_imap_connection_ui(self) -> None:
        if self._imap_testing:
            return
        prov, host, port = self._current_imap_provider_and_host()
        ok_prov, prov_err = is_imap_provider_available(prov, host)
        if not ok_prov:
            self.set_imap_status(prov_err, False)
            return
        email_addr = self.imap_email_in.text().strip()
        pwd = self.imap_pass_in.text().strip()
        if not host or not email_addr or (not pwd and not self._imap_has_saved_password):
            self.set_imap_status("Completa correo y contraseña de aplicación para probar.", False)
            return
        self._imap_testing = True
        self.btn_imap_test.setEnabled(False)
        self.set_imap_status("Probando conexión IMAP...", False)

        def _worker() -> None:
            try:
                if self._on_otp_imap_test is not None:
                    ok, msg = self._on_otp_imap_test(prov, host, port, email_addr, pwd)
                else:
                    ok, msg = test_imap_connection(host, email_addr, pwd, port=port, provider=prov)
            except Exception as exc:
                ok, msg = False, f"Error probando conexión IMAP: {exc}"
            try:
                self._imap_test_done.emit(bool(ok), str(msg))
            except RuntimeError:
                pass

        threading.Thread(target=_worker, daemon=True).start()

    def _on_imap_test_finished(self, ok: bool, msg: str) -> None:
        self._imap_testing = False
        if hasattr(self, "btn_imap_test"):
            self.btn_imap_test.setEnabled(True)
        self.set_imap_status(msg, ok)

    def _save_imap_config(self) -> None:
        prov, host, port = self._current_imap_provider_and_host()
        ok_prov, prov_err = is_imap_provider_available(prov, host)
        if not ok_prov:
            self.set_imap_status(prov_err, False)
            self._on_toast("Correo OTP", prov_err)
            return
        email_addr = self.imap_email_in.text().strip()
        pwd = self.imap_pass_in.text().strip()
        if not host or not email_addr or (not pwd and not self._imap_has_saved_password):
            self.set_imap_status("Completa correo y contraseña de aplicación.", False)
            return
        keep_existing = bool(not pwd and self._imap_has_saved_password)
        payload = {
            "enabled": True,
            "provider": prov,
            "host": host,
            "port": port,
            "email": email_addr,
            "password": pwd,
            "keep_existing_password": keep_existing,
        }
        if self._on_otp_imap_changed is not None:
            saved = self._on_otp_imap_changed(payload)
            if saved is False:
                self.set_imap_status("No se pudo guardar la cuenta (error de cifrado DPAPI).", False)
                self._on_toast("Correo OTP (IMAP)", "Error cifrando contraseña con DPAPI.")
                return
        self._imap_has_saved_password = True
        self.imap_pass_in.clear()
        self.imap_pass_in.setPlaceholderText("Guardada con DPAPI (escribe para cambiarla)")
        self._on_toast("Correo OTP (IMAP)", "Cuenta guardada cifrada con DPAPI.")

    def _clear_imap_config(self) -> None:
        self._imap_has_saved_password = False
        self.imap_email_in.clear()
        self.imap_pass_in.clear()
        self.imap_pass_in.setPlaceholderText("Contraseña de aplicación de 16 caracteres")
        self.set_imap_status("Sin cuenta configurada", False)
        if self._on_otp_imap_cleared is not None:
            self._on_otp_imap_cleared()
        elif self._on_otp_imap_changed is not None:
            self._on_otp_imap_changed(
                {"enabled": False, "provider": "gmail", "host": "", "port": 993, "email": "", "password": ""}
            )
        self._on_toast("Correo OTP (IMAP)", "Cuenta eliminada.")

    def apply_theme(self, theme: ThemeSpec) -> None:
        self.apply_theme_controls(theme)
        self.btn_eye_key.setIcon(get_icon("eye", 14, theme.text_secondary))
        if hasattr(self, "btn_eye_imap"):
            self.btn_eye_imap.setIcon(get_icon("eye", 14, theme.text_secondary))
        if hasattr(self, "btn_eye_discord"):
            self.btn_eye_discord.setIcon(get_icon("eye", 14, theme.text_secondary))

    def cleanup(self) -> None:
        ds = getattr(self, "_discord_service", None)
        if ds is not None:
            for sig, slot in (
                (ds.channels_loaded, self._on_discord_channels_loaded),
                (ds.action_finished, self._on_discord_action_feedback),
            ):
                try:
                    sig.disconnect(slot)
                except (RuntimeError, TypeError):
                    pass
