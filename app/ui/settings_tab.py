"""Vista de Configuración rediseñada: Temas desplegables cerrados por defecto, escala de fuente, efectos e integraciones."""

from __future__ import annotations

import subprocess
from typing import Callable, Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from app.icons import get_icon
from app.services.gemini_service import GeminiService
from app.services.outlook_service import OutlookCalendarService
from app.services.system_monitor import is_startup_enabled, set_startup_enabled
from app.services.telemetry_service import ProcessTelemetry
from app.themes import FONT_SCALE_LABELS, FONT_SCALES, THEMES, ThemeSpec


class SettingsTab(QWidget):
    """Panel de configuración accesible desde el icono de engrane."""

    def __init__(
        self,
        gemini: GeminiService,
        outlook: OutlookCalendarService,
        current_theme_id: str,
        ui_mode: str,
        font_scale_key: str,
        is_notch_mode: bool,
        hover_to_open: bool,
        auto_close_on_leave: bool,
        glass_opacity: int,
        show_lyrics: bool,
        snow_effect: bool,
        audio_reactive_waves: bool,
        fullscreen_behavior: str,
        game_mode_action: str,
        clipboard_limits: tuple[int, int],
        on_theme_selected: Callable[[str], None],
        on_ui_mode: Callable[[str], None],
        on_font_scale: Callable[[str], None],
        on_notch_mode: Callable[[bool], None],
        on_hover_mode: Callable[[bool], None],
        on_leave_close_mode: Callable[[bool], None],
        on_glass_opacity: Callable[[int], None],
        on_show_lyrics: Callable[[bool], None],
        on_snow_effect: Callable[[bool], None],
        on_audio_waves: Callable[[bool], None],
        on_fullscreen_behavior: Callable[[str], None],
        on_game_mode_action: Callable[[str], None],
        on_clipboard_limits: Callable[[int, int], None],
        on_dialog_state: Callable[[bool], None],
        on_toast: Callable[[str, str], None],
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.gemini = gemini
        self.outlook = outlook
        self._current_theme_id = current_theme_id
        self._on_theme_selected = on_theme_selected
        self._on_clipboard_limits = on_clipboard_limits
        self._clip_limits = (int(clipboard_limits[0]), int(clipboard_limits[1]))
        self._on_dialog_state = on_dialog_state
        self._on_toast = on_toast
        self._theme: Optional[ThemeSpec] = None
        self._themes_open = False
        self._integrations_open = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        scroll.viewport().setAutoFillBackground(False)

        inner = QWidget()
        inner.setObjectName("SettingsInner")
        inner.setStyleSheet("QWidget#SettingsInner { background: transparent; }")
        root = QVBoxLayout(inner)
        root.setContentsMargins(2, 2, 8, 4)
        root.setSpacing(8)

        # ── 1) Cabecera ──────────────────────────────────────────────────────
        hdr_row = QHBoxLayout()
        hdr = QLabel("Configuración")
        hdr.setObjectName("TitleMd")
        ver = QLabel("Ailand v3.1")
        ver.setObjectName("Muted")
        hdr_row.addWidget(hdr)
        hdr_row.addStretch()
        hdr_row.addWidget(ver)
        root.addLayout(hdr_row)

        # ── 2) Apariencia y Temas (cajón de temas CERRADO por defecto) ───────
        app_card = QFrame()
        app_card.setObjectName("Card")
        al = QVBoxLayout(app_card)
        al.setContentsMargins(12, 10, 12, 10)
        al.setSpacing(8)

        # Cabecera desplegable de Temas
        themes_hdr = QHBoxLayout()
        themes_hdr.setSpacing(8)
        t_lbl = QLabel("Apariencia y Temas")
        t_lbl.setObjectName("TitleMd")
        self.active_theme_swatch = QFrame()
        self.active_theme_swatch.setFixedSize(22, 14)
        self.active_theme_lbl = QLabel(THEMES.get(current_theme_id, THEMES["album_aura"]).name)
        self.active_theme_lbl.setObjectName("Badge")
        self.btn_toggle_themes = QPushButton("Elegir tema")
        self.btn_toggle_themes.setObjectName("ChipBtn")
        self.btn_toggle_themes.clicked.connect(self._toggle_themes_drawer)
        themes_hdr.addWidget(t_lbl)
        themes_hdr.addWidget(self.active_theme_swatch)
        themes_hdr.addWidget(self.active_theme_lbl)
        themes_hdr.addStretch()
        themes_hdr.addWidget(self.btn_toggle_themes)
        al.addLayout(themes_hdr)

        # Cajón desplegable con los 5 temas (oculto por defecto)
        self.themes_drawer = QWidget()
        self.themes_drawer.setVisible(False)
        themes_row = QHBoxLayout(self.themes_drawer)
        themes_row.setContentsMargins(0, 4, 0, 2)
        themes_row.setSpacing(6)
        self._theme_cards: dict[str, tuple[QFrame, QPushButton]] = {}
        order = ["album_aura", "liquid_glass", "obsidian", "minimal_slate", "minimal_snow"]
        for tid in order:
            spec = THEMES[tid]
            card = QFrame()
            card.setObjectName("CardAlt")
            card.setToolTip(spec.subtitle)
            cl = QVBoxLayout(card)
            cl.setContentsMargins(8, 7, 8, 7)
            cl.setSpacing(6)

            top = QHBoxLayout()
            top.setSpacing(6)
            swatch = QFrame()
            swatch.setFixedSize(24, 15)
            swatch.setStyleSheet(self._swatch_css(spec))
            title = QLabel(spec.name)
            title.setObjectName("Subtitle")
            title.setWordWrap(True)
            top.addWidget(swatch)
            top.addWidget(title, 1)
            cl.addLayout(top)

            btn = QPushButton("Activo" if tid == current_theme_id else "Aplicar")
            btn.setObjectName("AccentBtn" if tid == current_theme_id else "ChipBtn")
            btn.clicked.connect(lambda _=False, t=tid: self._choose_theme(t))
            cl.addWidget(btn)

            self._theme_cards[tid] = (card, btn)
            themes_row.addWidget(card, 1)
        al.addWidget(self.themes_drawer)

        # Fila: Modo de Interfaz + Tamaño de Fuente
        row_ui = QHBoxLayout()
        row_ui.setSpacing(6)
        ui_lbl = QLabel("Interfaz:")
        ui_lbl.setObjectName("Subtitle")
        self._ui_btns = self._make_choice_group(
            [("full", "Completa"), ("minimal", "Minimalista")],
            ui_mode,
            on_ui_mode,
        )
        row_ui.addWidget(ui_lbl)
        for b in self._ui_btns.values():
            row_ui.addWidget(b)

        row_ui.addSpacing(12)
        fs_lbl = QLabel("Fuente:")
        fs_lbl.setObjectName("Subtitle")
        self._font_btns = self._make_choice_group(
            [(k, FONT_SCALE_LABELS[k]) for k in FONT_SCALES],
            font_scale_key,
            on_font_scale,
        )
        row_ui.addWidget(fs_lbl)
        for b in self._font_btns.values():
            row_ui.addWidget(b)
        row_ui.addStretch()
        al.addLayout(row_ui)

        # Fila: Efecto Nieve + Ondas con la Música + Opacidad
        row_fx = QHBoxLayout()
        row_fx.setSpacing(6)
        snow_lbl = QLabel("Nieve:")
        snow_lbl.setObjectName("Subtitle")
        self._snow_btns = self._make_choice_group(
            [(False, "Desactivada (0% CPU)"), (True, "Activada")],
            snow_effect,
            on_snow_effect,
        )
        row_fx.addWidget(snow_lbl)
        for b in self._snow_btns.values():
            row_fx.addWidget(b)

        row_fx.addSpacing(12)
        wave_lbl = QLabel("Ondas:")
        wave_lbl.setObjectName("Subtitle")
        self._wave_btns = self._make_choice_group(
            [(True, "Con música"), (False, "Suaves")],
            audio_reactive_waves,
            on_audio_waves,
        )
        row_fx.addWidget(wave_lbl)
        for b in self._wave_btns.values():
            row_fx.addWidget(b)
        row_fx.addStretch()
        al.addLayout(row_fx)

        glass_row = QHBoxLayout()
        gl_lbl = QLabel("Opacidad del Cristal / Aura:")
        gl_lbl.setObjectName("Subtitle")
        self.glass_slider = QSlider(Qt.Orientation.Horizontal)
        self.glass_slider.setRange(20, 90)
        self.glass_slider.setValue(glass_opacity)
        self.glass_val_lbl = QLabel(f"{glass_opacity}%")
        self.glass_val_lbl.setObjectName("Muted")
        self.glass_slider.valueChanged.connect(
            lambda v: (self.glass_val_lbl.setText(f"{v}%"), on_glass_opacity(v))
        )
        glass_row.addWidget(gl_lbl)
        glass_row.addWidget(self.glass_slider, 1)
        glass_row.addWidget(self.glass_val_lbl)
        al.addLayout(glass_row)

        root.addWidget(app_card)

        # ── 3) Comportamiento y Sistema ──────────────────────────────────────
        beh_card = QFrame()
        beh_card.setObjectName("Card")
        ol = QVBoxLayout(beh_card)
        ol.setContentsMargins(12, 10, 12, 10)
        ol.setSpacing(7)

        beh_lbl = QLabel("Comportamiento y Sistema")
        beh_lbl.setObjectName("TitleMd")
        ol.addWidget(beh_lbl)

        row1 = QHBoxLayout()
        row1.setSpacing(6)
        pos_lbl = QLabel("Barra:")
        pos_lbl.setObjectName("Subtitle")
        self._notch_btns = self._make_choice_group(
            [(False, "Flotante"), (True, "Notch")], is_notch_mode, on_notch_mode
        )
        row1.addWidget(pos_lbl)
        for b in self._notch_btns.values():
            row1.addWidget(b)

        row1.addSpacing(10)
        open_lbl = QLabel("Abrir:")
        open_lbl.setObjectName("Subtitle")
        self._hover_btns = self._make_choice_group(
            [(True, "Al pasar cursor"), (False, "Solo clic")], hover_to_open, on_hover_mode
        )
        row1.addWidget(open_lbl)
        for b in self._hover_btns.values():
            row1.addWidget(b)

        row1.addSpacing(10)
        leave_lbl = QLabel("Al salir:")
        leave_lbl.setObjectName("Subtitle")
        self._leave_btns = self._make_choice_group(
            [(True, "Cerrar auto"), (False, "Mantener")], auto_close_on_leave, on_leave_close_mode
        )
        row1.addWidget(leave_lbl)
        for b in self._leave_btns.values():
            row1.addWidget(b)
        row1.addStretch()
        ol.addLayout(row1)

        row2 = QHBoxLayout()
        row2.setSpacing(6)
        lyr_lbl = QLabel("Letras píldora:")
        lyr_lbl.setObjectName("Subtitle")
        self._lyrics_btns = self._make_choice_group(
            [(True, "Dinámicas"), (False, "Píldora mini")], show_lyrics, on_show_lyrics
        )
        row2.addWidget(lyr_lbl)
        for b in self._lyrics_btns.values():
            row2.addWidget(b)

        row2.addSpacing(12)
        win_lbl = QLabel("Iniciar con Windows:")
        win_lbl.setObjectName("Subtitle")
        self._startup_btns = self._make_choice_group(
            [(False, "No"), (True, "Sí")],
            is_startup_enabled(),
            self._on_toggle_startup,
        )
        row2.addWidget(win_lbl)
        for b in self._startup_btns.values():
            row2.addWidget(b)
        row2.addStretch()
        ol.addLayout(row2)

        row3 = QHBoxLayout()
        row3.setSpacing(6)
        fsa_lbl = QLabel("Pantalla completa:")
        fsa_lbl.setObjectName("Subtitle")
        self._fs_btns = self._make_choice_group(
            [("micro", "Micro-barra"), ("hide", "Ocultar"), ("off", "Normal")],
            fullscreen_behavior,
            on_fullscreen_behavior,
        )
        row3.addWidget(fsa_lbl)
        for b in self._fs_btns.values():
            row3.addWidget(b)

        row3.addSpacing(10)
        gm_lbl = QLabel("Juegos pesados:")
        gm_lbl.setObjectName("Subtitle")
        self._game_btns = self._make_choice_group(
            [("suspend_hide", "Pausar y ocultar"), ("quit", "Cerrar app"), ("off", "No")],
            game_mode_action,
            on_game_mode_action,
        )
        row3.addWidget(gm_lbl)
        for b in self._game_btns.values():
            row3.addWidget(b)
        row3.addStretch()
        ol.addLayout(row3)

        row4 = QHBoxLayout()
        row4.setSpacing(6)
        ct_lbl = QLabel("Portapapeles textos:")
        ct_lbl.setObjectName("Subtitle")
        self._clip_txt_btns = self._make_choice_group(
            [(15, "15"), (30, "30"), (50, "50")],
            self._clip_limits[0],
            self._set_clip_max_texts,
        )
        row4.addWidget(ct_lbl)
        for b in self._clip_txt_btns.values():
            row4.addWidget(b)

        row4.addSpacing(12)
        ci_lbl = QLabel("Fotos:")
        ci_lbl.setObjectName("Subtitle")
        self._clip_img_btns = self._make_choice_group(
            [(5, "5"), (10, "10"), (20, "20")],
            self._clip_limits[1],
            self._set_clip_max_images,
        )
        row4.addWidget(ci_lbl)
        for b in self._clip_img_btns.values():
            row4.addWidget(b)
        row4.addStretch()
        ol.addLayout(row4)

        root.addWidget(beh_card)

        # ── 4) Integraciones (API Key Gemini + Outlook ICS ocultos por defecto) ─
        int_card = QFrame()
        int_card.setObjectName("Card")
        il = QVBoxLayout(int_card)
        il.setContentsMargins(12, 10, 12, 10)
        il.setSpacing(8)

        int_hdr = QHBoxLayout()
        int_title = QLabel("Integraciones (Gemini API & Outlook)")
        int_title.setObjectName("TitleMd")
        has_key = bool(self.gemini.get_api_key())
        has_ics = bool(self.outlook.get_ics_url())
        self.int_summary_lbl = QLabel(
            f"API: {'Configurada' if has_key else 'Pendiente'} • ICS: {'Configurado' if has_ics else 'Pendiente'}"
        )
        self.int_summary_lbl.setObjectName("Muted")
        self.btn_toggle_int = QPushButton("Configurar")
        self.btn_toggle_int.setObjectName("ChipBtn")
        self.btn_toggle_int.clicked.connect(self._toggle_integrations_drawer)
        int_hdr.addWidget(int_title)
        int_hdr.addWidget(self.int_summary_lbl)
        int_hdr.addStretch()
        int_hdr.addWidget(self.btn_toggle_int)
        il.addLayout(int_hdr)

        self.int_drawer = QWidget()
        self.int_drawer.setVisible(False)
        idl = QVBoxLayout(self.int_drawer)
        idl.setContentsMargins(0, 4, 0, 2)
        idl.setSpacing(8)

        # Gemini API Key oculta
        g_row = QHBoxLayout()
        g_lbl = QLabel("Gemini API Key:")
        g_lbl.setObjectName("Subtitle")
        g_lbl.setFixedWidth(108)
        self.key_in = QLineEdit()
        self.key_in.setEchoMode(QLineEdit.EchoMode.Password)
        self.key_in.setPlaceholderText("Clave de Google AI Studio...")
        self.key_in.setText(self.gemini.get_api_key())
        self.btn_eye_key = QPushButton()
        self.btn_eye_key.setObjectName("GhostBtn")
        self.btn_eye_key.setFixedSize(28, 28)
        self.btn_eye_key.setToolTip("Mostrar / ocultar clave")
        self.btn_eye_key.clicked.connect(lambda: self._toggle_echo(self.key_in))
        btn_save_key = QPushButton("Guardar")
        btn_save_key.setObjectName("AccentBtn")
        btn_save_key.clicked.connect(self._save_gemini_key)
        g_row.addWidget(g_lbl)
        g_row.addWidget(self.key_in, 1)
        g_row.addWidget(self.btn_eye_key)
        g_row.addWidget(btn_save_key)
        idl.addLayout(g_row)

        # Outlook ICS oculto
        o_row = QHBoxLayout()
        o_lbl = QLabel("Outlook ICS URL:")
        o_lbl.setObjectName("Subtitle")
        o_lbl.setFixedWidth(108)
        self.ics_in = QLineEdit()
        self.ics_in.setEchoMode(QLineEdit.EchoMode.Password)
        self.ics_in.setPlaceholderText("https://outlook.live.com/.../calendar.ics")
        self.ics_in.setText(self.outlook.get_ics_url())
        self.btn_eye_ics = QPushButton()
        self.btn_eye_ics.setObjectName("GhostBtn")
        self.btn_eye_ics.setFixedSize(28, 28)
        self.btn_eye_ics.setToolTip("Mostrar / ocultar enlace ICS")
        self.btn_eye_ics.clicked.connect(lambda: self._toggle_echo(self.ics_in))
        btn_sync_ics = QPushButton("Sincronizar")
        btn_sync_ics.setObjectName("AccentBtn")
        btn_sync_ics.clicked.connect(self._sync_ics_url)
        o_row.addWidget(o_lbl)
        o_row.addWidget(self.ics_in, 1)
        o_row.addWidget(self.btn_eye_ics)
        o_row.addWidget(btn_sync_ics)
        idl.addLayout(o_row)

        o_btns = QHBoxLayout()
        btn_com = QPushButton("Leer Outlook Clásico (PC)")
        btn_com.setObjectName("ChipBtn")
        btn_com.clicked.connect(self.outlook.sync_outlook_com)
        btn_imp = QPushButton("Importar archivo .ics")
        btn_imp.setObjectName("ChipBtn")
        btn_imp.clicked.connect(self._import_ics)
        o_btns.addWidget(btn_com)
        o_btns.addWidget(btn_imp)
        o_btns.addStretch()
        idl.addLayout(o_btns)

        il.addWidget(self.int_drawer)
        root.addWidget(int_card)

        # ── 5) Fila Inferior: Atajos + Consumo del Proceso ───────────────────
        bottom_row = QHBoxLayout()
        bottom_row.setSpacing(8)

        shortcuts_card = QFrame()
        shortcuts_card.setObjectName("Card")
        sl = QVBoxLayout(shortcuts_card)
        sl.setContentsMargins(12, 8, 12, 8)
        sl.setSpacing(4)
        st_title = QLabel("Atajos")
        st_title.setObjectName("TitleMd")
        sl.addWidget(st_title)
        shortcuts_txt = QLabel(
            "Ctrl+Alt+Espacio → Píldora rápida Gemini / Conversor\n"
            "Ctrl+Alt+V → Alternar Completa / Minimalista\n"
            "Ctrl+Alt+B → Modo Bolita  •  Alt+Shift+S → Captura\n"
            "Rueda del mouse → Cambiar pestaña  •  Alt+Arrastrar → Mover"
        )
        shortcuts_txt.setObjectName("Subtitle")
        sl.addWidget(shortcuts_txt, 1)
        bottom_row.addWidget(shortcuts_card, 1)

        proc_card = QFrame()
        proc_card.setObjectName("CardAlt")
        pl = QVBoxLayout(proc_card)
        pl.setContentsMargins(12, 8, 12, 8)
        pl.setSpacing(4)
        pt = QLabel("Consumo del proceso")
        pt.setObjectName("TitleMd")
        self.proc_detail_lbl = QLabel("PID: --\nProceso: --\nRAM: -- MB • CPU: --%")
        self.proc_detail_lbl.setObjectName("Subtitle")
        btn_row = QHBoxLayout()
        btn_ps = QPushButton("Copiar cmd")
        btn_ps.setObjectName("ChipBtn")
        btn_ps.clicked.connect(self._copy_ps_cmd)
        btn_tm = QPushButton("TaskMgr")
        btn_tm.setObjectName("ChipBtn")
        btn_tm.clicked.connect(self._open_taskmgr)
        btn_row.addWidget(btn_ps)
        btn_row.addWidget(btn_tm)
        btn_row.addStretch()
        pl.addWidget(pt)
        pl.addWidget(self.proc_detail_lbl, 1)
        pl.addLayout(btn_row)
        bottom_row.addWidget(proc_card, 1)

        root.addLayout(bottom_row)
        root.addStretch()

        scroll.setWidget(inner)
        outer.addWidget(scroll)
        self._update_active_swatch(current_theme_id)

    @staticmethod
    def _swatch_css(spec: ThemeSpec) -> str:
        if spec.is_album_aura:
            bg_css = "qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #6D28D9, stop:0.5 #EC4899, stop:1 #06B6D4)"
        elif spec.is_translucent:
            bg_css = "#121A2B"
        else:
            bg_css = spec.window_bg
        return f"background: {bg_css}; border: 2px solid {spec.accent}; border-radius: 4px;"

    def _make_choice_group(
        self, options: list[tuple[object, str]], initial_val: object, callback: Callable[[object], None]
    ) -> dict[object, QPushButton]:
        group: dict[object, QPushButton] = {}
        for val, label in options:
            btn = QPushButton(label)
            btn.setObjectName("AccentBtn" if val == initial_val else "ChipBtn")
            btn.setProperty("active", val == initial_val)
            btn.clicked.connect(lambda _=False, v=val, g=group, cb=callback: self._activate_group(g, v, cb))
            group[val] = btn
        return group

    @staticmethod
    def _set_group_active(group: dict[object, QPushButton], active_val: object) -> None:
        for val, btn in group.items():
            is_act = val == active_val
            btn.setObjectName("AccentBtn" if is_act else "ChipBtn")
            btn.setProperty("active", is_act)
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    def _activate_group(
        self, group: dict[object, QPushButton], val: object, callback: Callable[[object], None]
    ) -> None:
        self._set_group_active(group, val)
        callback(val)

    def _toggle_themes_drawer(self) -> None:
        self._themes_open = not self._themes_open
        self.themes_drawer.setVisible(self._themes_open)
        self.btn_toggle_themes.setText("Ocultar temas" if self._themes_open else "Elegir tema")
        self._refresh_chevron_icons()

    def _toggle_integrations_drawer(self) -> None:
        self._integrations_open = not self._integrations_open
        self.int_drawer.setVisible(self._integrations_open)
        self.btn_toggle_int.setText("Ocultar" if self._integrations_open else "Configurar")
        self._refresh_chevron_icons()

    def open_integrations(self) -> None:
        if not self._integrations_open:
            self._toggle_integrations_drawer()

    @staticmethod
    def _toggle_echo(field: QLineEdit) -> None:
        is_pw = field.echoMode() == QLineEdit.EchoMode.Password
        field.setEchoMode(QLineEdit.EchoMode.Normal if is_pw else QLineEdit.EchoMode.Password)

    def _save_gemini_key(self) -> None:
        self.gemini.set_api_key(self.key_in.text())
        self.gemini.refresh_available_models(force=True)
        self._update_integrations_summary()
        self._on_toast("Gemini API", "Clave guardada localmente.")

    def _sync_ics_url(self) -> None:
        self.outlook.sync_ics_url(self.ics_in.text())
        self._update_integrations_summary()
        self._on_toast("Outlook", "Sincronizando calendario ICS...")

    def _import_ics(self) -> None:
        self._on_dialog_state(True)
        try:
            path, _ = QFileDialog.getOpenFileName(
                self, "Importar calendario Outlook (.ics)", "", "iCalendar (*.ics);;Todos (*.*)"
            )
        finally:
            self._on_dialog_state(False)
        if path:
            cnt = self.outlook.import_ics_file(path)
            self._on_toast("Outlook .ics", f"{cnt} eventos importados")

    def _update_integrations_summary(self) -> None:
        has_key = bool(self.gemini.get_api_key())
        has_ics = bool(self.outlook.get_ics_url())
        self.int_summary_lbl.setText(
            f"API: {'Configurada' if has_key else 'Pendiente'} • ICS: {'Configurado' if has_ics else 'Pendiente'}"
        )

    def _set_clip_max_texts(self, max_texts: int) -> None:
        self._clip_limits = (int(max_texts), self._clip_limits[1])
        self._on_clipboard_limits(self._clip_limits[0], self._clip_limits[1])

    def _set_clip_max_images(self, max_images: int) -> None:
        self._clip_limits = (self._clip_limits[0], int(max_images))
        self._on_clipboard_limits(self._clip_limits[0], self._clip_limits[1])

    def _on_toggle_startup(self, enabled: bool) -> None:
        ok = set_startup_enabled(bool(enabled))
        if ok:
            self._on_toast("Inicio con Windows", "Activado" if enabled else "Desactivado")
        else:
            self._set_group_active(self._startup_btns, is_startup_enabled())
            self._on_toast("Inicio con Windows", "No se pudo modificar el registro de usuario.")

    def update_process_metrics(
        self, pid: int, name: str, ram_mb: float, cpu_pct: float, private_mb: float = 0.0
    ) -> None:
        self.proc_detail_lbl.setText(
            f"Proceso: {name}  (PID {pid})\nPrivada: {private_mb:.1f} MB • WS: {ram_mb:.1f} MB\nCPU: {cpu_pct:.1f}%"
        )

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

    def _update_active_swatch(self, theme_id: str) -> None:
        spec = THEMES.get(theme_id, THEMES["album_aura"])
        self.active_theme_swatch.setStyleSheet(self._swatch_css(spec))
        self.active_theme_lbl.setText(spec.name)

    def _choose_theme(self, theme_id: str) -> None:
        self._current_theme_id = theme_id
        self._update_active_swatch(theme_id)
        for tid, (_card, btn) in self._theme_cards.items():
            is_act = tid == theme_id
            btn.setText("Activo" if is_act else "Aplicar")
            btn.setObjectName("AccentBtn" if is_act else "ChipBtn")
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        self._on_theme_selected(theme_id)

    def set_show_lyrics_state(self, show_lyrics: bool) -> None:
        self._set_group_active(self._lyrics_btns, bool(show_lyrics))

    def set_ui_mode_state(self, ui_mode: str) -> None:
        self._set_group_active(self._ui_btns, ui_mode)

    def _refresh_chevron_icons(self) -> None:
        col = self._theme.text_secondary if self._theme else "#C2C7D6"
        self.btn_toggle_themes.setIcon(
            get_icon("chevron_down" if self._themes_open else "chevron_right", 13, col)
        )
        self.btn_toggle_int.setIcon(
            get_icon("chevron_down" if self._integrations_open else "chevron_right", 13, col)
        )

    def apply_theme(self, theme: ThemeSpec, active_theme_id: Optional[str] = None) -> None:
        self._theme = theme
        target_id = active_theme_id or self._current_theme_id
        self._current_theme_id = target_id
        self._update_active_swatch(target_id)
        self.btn_eye_key.setIcon(get_icon("eye", 14, theme.text_secondary))
        self.btn_eye_ics.setIcon(get_icon("eye", 14, theme.text_secondary))
        self._refresh_chevron_icons()

        for tid, (_card, btn) in self._theme_cards.items():
            is_act = tid == target_id
            btn.setText("Activo" if is_act else "Aplicar")
            btn.setObjectName("AccentBtn" if is_act else "ChipBtn")
            btn.style().unpolish(btn)
            btn.style().polish(btn)

        for grp in (
            self._ui_btns,
            self._font_btns,
            self._snow_btns,
            self._wave_btns,
            self._notch_btns,
            self._hover_btns,
            self._leave_btns,
            self._lyrics_btns,
            self._startup_btns,
            self._fs_btns,
            self._game_btns,
            self._clip_txt_btns,
            self._clip_img_btns,
        ):
            for btn in grp.values():
                btn.style().unpolish(btn)
                btn.style().polish(btn)
