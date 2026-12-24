"""Página Apariencia de Configuración."""

from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from app.themes import FONT_SCALE_LABELS, FONT_SCALES, THEMES, ThemeSpec, normalize_theme_id
from app.ui.settings.widgets import (
    MacSettingsGroup,
    SettingsPageBase,
    section_label,
    swatch_css,
)


class AppearancePage(SettingsPageBase):
    """Temas visuales, modo de interfaz, tipografía y efectos de la píldora."""

    def __init__(
        self,
        current_theme_id: str,
        ui_mode: str,
        font_scale_key: str,
        glass_opacity: int,
        show_lyrics: bool,
        audio_reactive_waves: bool,
        on_theme_selected: Callable[[str], None],
        on_ui_mode: Callable[[str], None],
        on_font_scale: Callable[[str], None],
        on_glass_opacity: Callable[[int], None],
        on_show_lyrics: Callable[[bool], None],
        on_audio_waves: Callable[[bool], None],
        music_aura_intensity: int = 35,
        on_music_aura_intensity: Optional[Callable[[int], None]] = None,
        show_home_diagnostics: bool = True,
        on_show_home_diagnostics: Optional[Callable[[bool], None]] = None,
        app_launch_animations: bool = True,
        on_app_launch_animations: Optional[Callable[[bool], None]] = None,
        app_launch_return_style: str = "crt",
        on_app_launch_return_style: Optional[Callable[[str], None]] = None,
        on_preview_app_launch: Optional[Callable[[str], None]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._current_theme_id = normalize_theme_id(current_theme_id)
        self._on_theme_selected = on_theme_selected
        self._music_aura_intensity = max(0, min(100, int(music_aura_intensity)))
        self._on_music_aura_intensity = on_music_aura_intensity
        self._show_home_diagnostics = bool(show_home_diagnostics)
        self._on_show_home_diagnostics = on_show_home_diagnostics
        self._app_launch_animations = bool(app_launch_animations)
        self._on_app_launch_animations = on_app_launch_animations
        self._app_launch_return_style = (
            "smooth" if str(app_launch_return_style).strip().lower() == "smooth" else "crt"
        )
        self._on_app_launch_return_style = on_app_launch_return_style
        self._on_preview_app_launch = on_preview_app_launch

        vl = QVBoxLayout(self)
        vl.setContentsMargins(0, 2, 6, 8)
        vl.setSpacing(10)

        vl.addWidget(section_label("Tema Visual"))
        themes_group = MacSettingsGroup()
        themes_wrap = QWidget()
        th_lay = QHBoxLayout(themes_wrap)
        th_lay.setContentsMargins(12, 12, 12, 12)
        th_lay.setSpacing(8)
        self._theme_cards: dict[str, QPushButton] = {}
        for tid in ("album_aura", "oled_dynamic", "liquid_glass", "obsidian", "minimal_slate", "minimal_snow"):
            spec = THEMES[tid]
            card_btn = QPushButton()
            card_btn.setObjectName("MacThemeTile")
            card_btn.setProperty("active", tid == self._current_theme_id)
            card_btn.setToolTip(spec.subtitle)
            card_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            card_btn.setMinimumHeight(74)
            card_btn.clicked.connect(lambda _=False, t=tid: self._choose_theme(t))

            cl = QVBoxLayout(card_btn)
            cl.setContentsMargins(8, 8, 8, 8)
            cl.setSpacing(6)
            sw = QFrame()
            sw.setFixedHeight(24)
            sw.setStyleSheet(swatch_css(spec))
            lbl = QLabel(spec.name)
            lbl.setObjectName("MacThemeName")
            lbl.setWordWrap(True)
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            cl.addWidget(sw)
            cl.addWidget(lbl)

            self._theme_cards[tid] = card_btn
            th_lay.addWidget(card_btn, 1)
        themes_group.add_custom_row(themes_wrap)
        vl.addWidget(themes_group)

        vl.addWidget(section_label("Interfaz y Tipografía"))
        g_ui = MacSettingsGroup()
        self._ui_seg = self._make_seg(
            [("full", "Completa"), ("minimal", "Minimalista")], ui_mode, on_ui_mode
        )
        g_ui.add_row("Modo de interfaz", self._ui_seg, "Atajo global: Ctrl+Alt+V")

        self._font_seg = self._make_seg(
            [(k, FONT_SCALE_LABELS[k]) for k in FONT_SCALES], font_scale_key, on_font_scale
        )
        g_ui.add_row("Tamaño de fuente", self._font_seg)
        self._home_diag_sw = self._make_switch(
            self._show_home_diagnostics,
            self._handle_home_diagnostics_toggle,
        )
        g_ui.add_row(
            "Mostrar diagnóstico de proceso en Inicio",
            self._home_diag_sw,
            "Muestra Ailand • PID • MB • CPU al pie del inicio",
        )
        vl.addWidget(g_ui)

        vl.addWidget(section_label("Píldora y Efectos"))
        g_fx = MacSettingsGroup()
        self._lyrics_sw = self._make_switch(show_lyrics, on_show_lyrics)
        g_fx.add_row("Letras dinámicas en píldora", self._lyrics_sw, "Muestra la letra sincronizada al reproducir")

        self._waves_sw = self._make_switch(audio_reactive_waves, on_audio_waves)
        g_fx.add_row("Ondas reactivas al audio", self._waves_sw, "Pulso WASAPI en tiempo real mientras suena música")

        aura_box = QWidget()
        aul = QHBoxLayout(aura_box)
        aul.setContentsMargins(0, 0, 0, 0)
        aul.setSpacing(8)
        self.music_intensity_slider = QSlider(Qt.Orientation.Horizontal)
        self.music_intensity_slider.setRange(0, 100)
        self.music_intensity_slider.setFixedWidth(160)
        self.music_intensity_slider.setValue(self._music_aura_intensity)
        self.music_intensity_lbl = QLabel(f"{self._music_aura_intensity}%")
        self.music_intensity_lbl.setObjectName("MacRowSub")
        self.music_intensity_lbl.setFixedWidth(34)
        self.music_intensity_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.music_intensity_slider.valueChanged.connect(
            lambda v: (
                self.music_intensity_lbl.setText(f"{v}%"),
                self._on_music_aura_intensity(v) if self._on_music_aura_intensity else None,
            )
        )
        aul.addWidget(self.music_intensity_slider)
        aul.addWidget(self.music_intensity_lbl)
        g_fx.add_row(
            "Intensidad del efecto musical",
            aura_box,
            "Controla el brillo difuminado y las ondas inferiores (35% = discreto)",
        )

        self._app_launch_sw = self._make_switch(
            self._app_launch_animations,
            lambda v: self._on_app_launch_animations(v) if self._on_app_launch_animations else None,
        )
        g_fx.add_row(
            "Animaciones al abrir aplicaciones y juegos",
            self._app_launch_sw,
            "Pulso breve en apps ligeras; giro y píldora en apps pesadas/juegos (0% CPU en reposo)",
        )

        lr_box = QWidget()
        lrl = QHBoxLayout(lr_box)
        lrl.setContentsMargins(0, 0, 0, 0)
        lrl.setSpacing(8)
        self._app_launch_ret_seg = self._make_seg(
            [("crt", "TV CRT"), ("smooth", "Suave")],
            self._app_launch_return_style,
            lambda v: self._on_app_launch_return_style(str(v)) if self._on_app_launch_return_style else None,
        )
        lrl.addWidget(self._app_launch_ret_seg)
        if self._on_preview_app_launch is not None:
            self.btn_test_app_launch = QPushButton("Probar")
            self.btn_test_app_launch.setObjectName("ChipBtn")
            self.btn_test_app_launch.setToolTip("Probar animación de apertura de Discord en la isla")
            self.btn_test_app_launch.clicked.connect(lambda: self._on_preview_app_launch("discord"))
            lrl.addWidget(self.btn_test_app_launch)
        g_fx.add_row(
            "Cierre de animación de apertura",
            lr_box,
            "TV CRT apaga con línea fosforescente (juegos/fullscreen se quedan ocultos)",
        )

        op_box = QWidget()
        op_lay = QHBoxLayout(op_box)
        op_lay.setContentsMargins(0, 0, 0, 0)
        op_lay.setSpacing(8)
        self.glass_slider = QSlider(Qt.Orientation.Horizontal)
        self.glass_slider.setRange(20, 90)
        self.glass_slider.setFixedWidth(160)
        self.glass_slider.setValue(glass_opacity)
        self.glass_val_lbl = QLabel(f"{glass_opacity}%")
        self.glass_val_lbl.setObjectName("MacRowSub")
        self.glass_val_lbl.setFixedWidth(34)
        self.glass_val_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.glass_slider.valueChanged.connect(
            lambda v: (self.glass_val_lbl.setText(f"{v}%"), on_glass_opacity(v))
        )
        op_lay.addWidget(self.glass_slider)
        op_lay.addWidget(self.glass_val_lbl)
        g_fx.add_row("Opacidad del cristal", op_box)
        vl.addWidget(g_fx)

        vl.addStretch()

    def _choose_theme(self, theme_id: str) -> None:
        canon = normalize_theme_id(theme_id)
        self._current_theme_id = canon
        for tid, btn in self._theme_cards.items():
            btn.setProperty("active", tid == canon)
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        self._on_theme_selected(canon)

    def _handle_home_diagnostics_toggle(self, enabled: bool) -> None:
        self._show_home_diagnostics = bool(enabled)
        if self._on_show_home_diagnostics is not None:
            self._on_show_home_diagnostics(self._show_home_diagnostics)

    def set_show_lyrics_state(self, show_lyrics: bool) -> None:
        self._lyrics_sw.set_checked_silent(bool(show_lyrics))

    def set_ui_mode_state(self, ui_mode: str) -> None:
        self._ui_seg.set_active(ui_mode)

    def apply_theme(self, theme: ThemeSpec, active_theme_id: Optional[str] = None) -> None:
        target_id = normalize_theme_id(active_theme_id or self._current_theme_id)
        self._current_theme_id = target_id
        self.apply_theme_controls(theme)
        for tid, btn in self._theme_cards.items():
            btn.setProperty("active", tid == target_id)
            btn.style().unpolish(btn)
            btn.style().polish(btn)
