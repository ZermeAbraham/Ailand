"""Definición de los 5 temas visuales (Aura del Álbum, Liquid Glass Real, Obsidian, Grafito y Claro) y QSS."""

from __future__ import annotations

from dataclasses import dataclass, replace


@dataclass(frozen=True)
class ThemeSpec:
    id: str
    name: str
    subtitle: str
    is_dark: bool
    is_translucent: bool
    is_album_aura: bool
    window_bg: str
    surface_bg: str
    surface_hover: str
    surface_alt: str
    border_color: str
    text_primary: str
    text_secondary: str
    text_muted: str
    accent: str
    accent_hover: str
    accent_soft: str
    success: str
    warning: str
    danger: str
    pill_bg: str
    pill_border: str
    corner_radius: int
    card_radius: int


THEMES: dict[str, ThemeSpec] = {
    "album_aura": ThemeSpec(
        id="album_aura",
        name="Aura del Álbum",
        subtitle="El color del álbum tiñe la píldora, Inicio y Música; el resto usa cristal sobrio",
        is_dark=True,
        is_translucent=True,
        is_album_aura=True,
        window_bg="rgba(14, 16, 26, 178)",
        surface_bg="rgba(10, 13, 22, 108)",
        surface_hover="rgba(255, 255, 255, 28)",
        surface_alt="rgba(8, 10, 18, 128)",
        border_color="rgba(255, 255, 255, 34)",
        text_primary="#F8FAFC",
        text_secondary="#DCE4F2",
        text_muted="#A5B3C9",
        accent="#C084FC",
        accent_hover="#D8B4FE",
        accent_soft="rgba(192, 132, 252, 54)",
        success="#34D399",
        warning="#FBBF24",
        danger="#FB7185",
        pill_bg="rgba(12, 15, 24, 198)",
        pill_border="rgba(255, 255, 255, 62)",
        corner_radius=26,
        card_radius=15,
    ),
    "oled_dynamic": ThemeSpec(
        id="oled_dynamic",
        name="OLED Dinámico",
        subtitle="Negro puro absoluto (#000000) que apaga píxeles OLED con acentos y bordes del álbum",
        is_dark=True,
        is_translucent=False,
        is_album_aura=True,
        window_bg="#000000",
        surface_bg="#070709",
        surface_hover="#14141B",
        surface_alt="#0C0C10",
        border_color="rgba(255, 255, 255, 30)",
        text_primary="#F8FAFC",
        text_secondary="#CBD5E1",
        text_muted="#8A94A6",
        accent="#C084FC",
        accent_hover="#D8B4FE",
        accent_soft="rgba(192, 132, 252, 48)",
        success="#34D399",
        warning="#FBBF24",
        danger="#FB7185",
        pill_bg="#000000",
        pill_border="rgba(192, 132, 252, 125)",
        corner_radius=26,
        card_radius=15,
    ),
    "liquid_glass": ThemeSpec(
        id="liquid_glass",
        name="Cristal Translúcido",
        subtitle="Vidrio ahumado en tiempo real sin fondo congelado, borde fino y contraste nítido",
        is_dark=True,
        is_translucent=True,
        is_album_aura=False,
        window_bg="rgba(12, 16, 26, 182)",
        surface_bg="rgba(8, 12, 22, 102)",
        surface_hover="rgba(255, 255, 255, 26)",
        surface_alt="rgba(6, 10, 18, 126)",
        border_color="rgba(255, 255, 255, 30)",
        text_primary="#F8FBFF",
        text_secondary="#D5E3F5",
        text_muted="#9DB3CC",
        accent="#5AC8FA",
        accent_hover="#7ED7FF",
        accent_soft="rgba(90, 200, 250, 52)",
        success="#34D399",
        warning="#FBBF24",
        danger="#FB7185",
        pill_bg="rgba(12, 16, 26, 196)",
        pill_border="rgba(255, 255, 255, 58)",
        corner_radius=26,
        card_radius=15,
    ),
    "obsidian": ThemeSpec(
        id="obsidian",
        name="Nusa Obsidian",
        subtitle="Negro OLED profundo estilo Dynamic Island con acento violeta vibrante",
        is_dark=True,
        is_translucent=False,
        is_album_aura=False,
        window_bg="#09090D",
        surface_bg="#14151D",
        surface_hover="#1D1F2B",
        surface_alt="#0F1016",
        border_color="#252838",
        text_primary="#F5F6FA",
        text_secondary="#C2C7D6",
        text_muted="#7E8499",
        accent="#7C5CFF",
        accent_hover="#947AFF",
        accent_soft="rgba(124, 92, 255, 45)",
        success="#22C55E",
        warning="#F59E0B",
        danger="#EF4444",
        pill_bg="#07070A",
        pill_border="#282B3B",
        corner_radius=26,
        card_radius=14,
    ),
    "minimal_slate": ThemeSpec(
        id="minimal_slate",
        name="Minimal Grafito",
        subtitle="Diseño limpio y sereno en tonos grafito mate con contraste equilibrado",
        is_dark=True,
        is_translucent=False,
        is_album_aura=False,
        window_bg="#181B22",
        surface_bg="#21252F",
        surface_hover="#2A303D",
        surface_alt="#1C2029",
        border_color="#303645",
        text_primary="#EEF2F7",
        text_secondary="#B8C0CF",
        text_muted="#7D8698",
        accent="#34D399",
        accent_hover="#4ADE80",
        accent_soft="rgba(52, 211, 153, 42)",
        success="#34D399",
        warning="#FBBF24",
        danger="#F87171",
        pill_bg="#181B22",
        pill_border="#343B4C",
        corner_radius=24,
        card_radius=12,
    ),
    "minimal_snow": ThemeSpec(
        id="minimal_snow",
        name="Minimal Claro",
        subtitle="Estética minimalista luminosa con tarjetas blancas y tipografía nítida",
        is_dark=False,
        is_translucent=False,
        is_album_aura=False,
        window_bg="#F3F5F9",
        surface_bg="#FFFFFF",
        surface_hover="#EBEEF5",
        surface_alt="#E9EDF5",
        border_color="#D7DCE8",
        text_primary="#141821",
        text_secondary="#3E4656",
        text_muted="#6E778B",
        accent="#2563EB",
        accent_hover="#3B82F6",
        accent_soft="rgba(37, 99, 235, 28)",
        success="#16A34A",
        warning="#D97706",
        danger="#DC2626",
        pill_bg="#F8FAFC",
        pill_border="#CFD6E4",
        corner_radius=24,
        card_radius=12,
    ),
}


def get_theme(theme_id: str, dynamic_accent: str = "") -> ThemeSpec:
    base = THEMES.get(theme_id, THEMES["album_aura"])
    if base.is_album_aura and dynamic_accent:
        from PySide6.QtGui import QColor

        c = QColor(dynamic_accent)
        if c.isValid():
            lighter = c.lighter(118).name()
            soft = f"rgba({c.red()}, {c.green()}, {c.blue()}, 54)"
            return replace(base, accent=c.name(), accent_hover=lighter, accent_soft=soft)
    return base


def make_oled_gaming_theme(base: ThemeSpec) -> ThemeSpec:
    """Devuelve variante OLED ámbar/rojo tenue para jugar a oscuras sin quemar píxeles."""
    return replace(
        base,
        id=f"{base.id}_oled_gaming",
        is_dark=True,
        is_translucent=False,
        is_album_aura=False,
        window_bg="#050404",
        surface_bg="#0C0807",
        surface_hover="#1A100C",
        surface_alt="#080504",
        border_color="rgba(194, 89, 26, 72)",
        text_primary="#E6C9A8",
        text_secondary="#B89472",
        text_muted="#7D6249",
        accent="#C2591A",
        accent_hover="#D97706",
        accent_soft="rgba(194, 89, 26, 48)",
        success="#B45309",
        warning="#D97706",
        danger="#B91C1C",
        pill_bg="#050404",
        pill_border="rgba(194, 89, 26, 95)",
    )


FONT_SCALES: dict[str, float] = {
    "small": 0.90,
    "normal": 1.00,
    "large": 1.14,
    "xlarge": 1.26,
}

FONT_SCALE_LABELS: dict[str, str] = {
    "small": "Pequeña",
    "normal": "Normal",
    "large": "Grande",
    "xlarge": "Extra",
}


def _fs(px: int, scale: float) -> int:
    return max(9, int(round(px * scale)))


def _relative_luminance(c) -> float:
    def _lin(ch: int) -> float:
        s = ch / 255.0
        return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4

    return 0.2126 * _lin(c.red()) + 0.7152 * _lin(c.green()) + 0.0722 * _lin(c.blue())


def accent_foreground_color(theme: ThemeSpec) -> str:
    """Devuelve #0B0F19 o #FFFFFF según la luminancia relativa WCAG del color de acento."""
    from PySide6.QtGui import QColor

    acc = QColor(theme.accent)
    if not acc.isValid():
        return "#FFFFFF"
    return "#0B0F19" if _relative_luminance(acc) > 0.36 else "#FFFFFF"


def build_stylesheet(theme: ThemeSpec, font_scale: float = 1.0) -> str:
    """Genera el QSS global del panel expandido con contraste garantizado y escala de fuente."""
    scale = max(0.82, min(1.4, float(font_scale)))
    scroll_handle = "rgba(255,255,255,68)" if theme.is_dark else "rgba(20,24,33,55)"
    scroll_hover = "rgba(255,255,255,115)" if theme.is_dark else "rgba(20,24,33,95)"
    btn_text_on_accent = accent_foreground_color(theme)
    popup_bg = "#141926" if theme.is_dark else theme.window_bg
    check_bg = theme.surface_alt
    check_border = theme.border_color

    return f"""
    QWidget {{
        font-family: "Segoe UI Variable", "Segoe UI", sans-serif;
        font-size: {_fs(13, scale)}px;
        color: {theme.text_primary};
        background: transparent;
    }}

    QFrame#Card {{
        background-color: {theme.surface_bg};
        border: 1px solid {theme.border_color};
        border-radius: {theme.card_radius}px;
    }}

    QFrame#CardAlt {{
        background-color: {theme.surface_alt};
        border: 1px solid {theme.border_color};
        border-radius: {theme.card_radius}px;
    }}

    QFrame#NavCapsule {{
        background-color: {theme.surface_alt};
        border: 1px solid {theme.border_color};
        border-radius: 15px;
    }}

    QLabel#TitleLg {{
        font-size: {_fs(16, scale)}px;
        font-weight: 700;
        color: {theme.text_primary};
    }}

    QLabel#TitleMd {{
        font-size: {_fs(14, scale)}px;
        font-weight: 600;
        color: {theme.text_primary};
    }}

    QLabel#Subtitle {{
        font-size: {_fs(12, scale)}px;
        color: {theme.text_secondary};
    }}

    QLabel#Muted {{
        font-size: {_fs(11, scale)}px;
        color: {theme.text_muted};
    }}

    QLabel#Badge {{
        font-size: {_fs(11, scale)}px;
        font-weight: 600;
        color: {theme.accent};
        background-color: {theme.accent_soft};
        border-radius: 8px;
        padding: 2px 8px;
    }}

    QPushButton {{
        background-color: {theme.surface_bg};
        color: {theme.text_primary};
        border: 1px solid {theme.border_color};
        border-radius: 10px;
        padding: 6px 12px;
        font-size: {_fs(12, scale)}px;
        font-weight: 600;
    }}
    QPushButton:hover {{
        background-color: {theme.surface_hover};
        border-color: {theme.accent};
        color: {theme.text_primary};
    }}
    QPushButton:pressed {{
        padding-top: 7px;
        padding-bottom: 5px;
    }}

    QPushButton#AccentBtn {{
        background-color: {theme.accent};
        color: {btn_text_on_accent};
        border: 1px solid {theme.accent};
        font-weight: 700;
    }}
    QPushButton#AccentBtn:hover {{
        background-color: {theme.accent_hover};
        border-color: {theme.accent_hover};
        color: {btn_text_on_accent};
    }}

    QPushButton#GhostBtn {{
        background-color: transparent;
        border: 1px solid transparent;
        border-radius: 9px;
        padding: 5px 8px;
        color: {theme.text_primary};
    }}
    QPushButton#GhostBtn:hover {{
        background-color: {theme.surface_hover};
        border-color: {theme.border_color};
        color: {theme.text_primary};
    }}

    QPushButton#NavBtn {{
        background-color: transparent;
        border: 1px solid transparent;
        border-radius: 11px;
        padding: 5px 4px;
        font-size: {_fs(11, min(scale, 1.08))}px;
        font-weight: 600;
        color: {theme.text_secondary};
    }}
    QPushButton#NavBtn:hover {{
        background-color: {theme.surface_hover};
        color: {theme.text_primary};
    }}
    QPushButton#NavBtn[active="true"] {{
        background-color: transparent;
        border: 1px solid transparent;
        color: {theme.text_primary};
    }}
    QPushButton#NavBtn[active="true"]:hover {{
        background-color: transparent;
        border: 1px solid transparent;
        color: {theme.text_primary};
    }}

    QPushButton#ChipBtn {{
        background-color: {theme.surface_alt};
        border: 1px solid {theme.border_color};
        border-radius: 11px;
        padding: 4px 10px;
        font-size: {_fs(11, scale)}px;
        color: {theme.text_secondary};
    }}
    QPushButton#ChipBtn:hover {{
        background-color: {theme.surface_hover};
        border-color: {theme.accent};
        color: {theme.text_primary};
    }}
    QPushButton#ChipBtn[active="true"] {{
        background-color: {theme.accent};
        border-color: {theme.accent};
        color: {btn_text_on_accent};
        font-weight: 700;
    }}
    QPushButton#ChipBtn[active="true"]:hover {{
        background-color: {theme.accent_hover};
        border-color: {theme.accent_hover};
        color: {btn_text_on_accent};
    }}

    QCheckBox {{
        spacing: 8px;
        color: {theme.text_primary};
        font-size: {_fs(12, scale)}px;
        background: transparent;
    }}
    QCheckBox::indicator {{
        width: 16px;
        height: 16px;
        border-radius: 5px;
        border: 1.5px solid {check_border};
        background-color: {check_bg};
    }}
    QCheckBox::indicator:hover {{
        border-color: {theme.accent};
    }}
    QCheckBox::indicator:checked {{
        background-color: {theme.accent};
        border-color: {theme.accent};
    }}

    QMenu {{
        background-color: {popup_bg};
        color: {theme.text_primary};
        border: 1px solid {theme.border_color};
        border-radius: 12px;
        padding: 6px;
    }}
    QMenu::item {{
        padding: 7px 14px;
        border-radius: 8px;
        color: {theme.text_primary};
        font-size: {_fs(12, scale)}px;
    }}
    QMenu::item:selected {{
        background-color: {theme.accent};
        color: {btn_text_on_accent};
    }}

    QLineEdit, QTextEdit, QPlainTextEdit, QComboBox, QSpinBox, QTimeEdit, QDateEdit {{
        background-color: {theme.surface_alt};
        color: {theme.text_primary};
        border: 1px solid {theme.border_color};
        border-radius: 10px;
        padding: 6px 10px;
        font-size: {_fs(12, scale)}px;
        selection-background-color: {theme.accent};
        selection-color: {btn_text_on_accent};
    }}
    QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus,
    QComboBox:focus, QSpinBox:focus, QTimeEdit:focus, QDateEdit:focus {{
        border: 1px solid {theme.accent};
    }}
    QSpinBox::up-button, QSpinBox::down-button,
    QTimeEdit::up-button, QTimeEdit::down-button {{
        subcontrol-origin: border;
        width: 18px;
        border-left: 1px solid {theme.border_color};
        background-color: {theme.surface_bg};
    }}
    QSpinBox::up-button, QTimeEdit::up-button {{
        subcontrol-position: top right;
        border-top-right-radius: 9px;
    }}
    QSpinBox::down-button, QTimeEdit::down-button {{
        subcontrol-position: bottom right;
        border-bottom-right-radius: 9px;
    }}
    QSpinBox::up-arrow, QTimeEdit::up-arrow {{
        width: 0px;
        height: 0px;
        border-left: 4px solid transparent;
        border-right: 4px solid transparent;
        border-bottom: 5px solid {theme.text_secondary};
    }}
    QSpinBox::down-arrow, QTimeEdit::down-arrow, QDateEdit::down-arrow {{
        width: 0px;
        height: 0px;
        border-left: 4px solid transparent;
        border-right: 4px solid transparent;
        border-top: 5px solid {theme.text_secondary};
    }}
    QSpinBox::up-button:hover, QSpinBox::down-button:hover,
    QTimeEdit::up-button:hover, QTimeEdit::down-button:hover,
    QDateEdit::drop-down:hover {{
        background-color: {theme.surface_hover};
    }}
    QDateEdit::drop-down {{
        subcontrol-origin: padding;
        subcontrol-position: top right;
        width: 22px;
        border-left: 1px solid {theme.border_color};
        border-top-right-radius: 9px;
        border-bottom-right-radius: 9px;
        background-color: {theme.surface_bg};
    }}
    QComboBox QAbstractItemView {{
        background-color: {popup_bg};
        color: {theme.text_primary};
        border: 1px solid {theme.border_color};
        selection-background-color: {theme.accent};
        selection-color: {btn_text_on_accent};
        font-size: {_fs(12, scale)}px;
    }}

    QSlider::groove:horizontal {{
        height: 5px;
        border-radius: 2px;
        background: {theme.border_color};
    }}
    QSlider::sub-page:horizontal {{
        height: 5px;
        border-radius: 2px;
        background: {theme.accent};
    }}
    QSlider::handle:horizontal {{
        width: 13px;
        height: 13px;
        margin: -4px 0;
        border-radius: 6px;
        background: {theme.text_primary};
        border: 2px solid {theme.accent};
    }}

    QProgressBar {{
        background-color: {theme.surface_alt};
        border: 1px solid {theme.border_color};
        border-radius: 5px;
        height: 8px;
        text-align: center;
    }}
    QProgressBar::chunk {{
        background-color: {theme.accent};
        border-radius: 4px;
    }}

    QScrollArea {{
        border: none;
        background: transparent;
    }}
    QScrollBar:vertical {{
        width: 6px;
        background: transparent;
        margin: 2px 0;
    }}
    QScrollBar::handle:vertical {{
        background: {scroll_handle};
        border-radius: 3px;
        min-height: 24px;
    }}
    QScrollBar::handle:vertical:hover {{
        background: {scroll_hover};
    }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
        height: 0px;
        background: transparent;
    }}
    """
