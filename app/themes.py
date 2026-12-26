"""Definición de los 6 temas visuales (Glass Adaptado / Aura del Álbum, OLED Obsidian Minimal, Cristal Translúcido, Obsidian, Grafito y Claro) y QSS unificado sin bordes anidados."""

from __future__ import annotations

from dataclasses import dataclass, replace
import functools
import re
import sys

from PySide6.QtGui import QColor

UI_FONT_FAMILY = (
    "Segoe UI Variable"
    if (sys.platform == "win32" and getattr(sys.getwindowsversion(), "build", 0) >= 22000)
    else "Segoe UI"
)

# Acentos semánticos unificados en toda la aplicación (cromo siempre neutro)
SEMANTIC_PROGRESS = "#6BA4C8"  # Azul pizarra suave para progreso y tareas hechas
SEMANTIC_HIGH = "#E57373"      # Coral suave (prioridad Alta / temperatura crítica)
SEMANTIC_MEDIUM = "#EAB365"    # Ámbar suave (prioridad Media / advertencia)
SEMANTIC_LOW = "#6FCF97"       # Verde salvia suave (prioridad Baja / óptima)

_CSS_RGBA_RE = re.compile(
    r"^\s*rgba?\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})(?:\s*,\s*([0-9]*\.?[0-9]+))?\s*\)\s*$",
    re.IGNORECASE,
)


@functools.lru_cache(maxsize=256)
def _parse_css_rgba_cached(raw: str, fallback: str) -> tuple[int, int, int, int]:
    if not raw:
        c = QColor(fallback)
        return c.red(), c.green(), c.blue(), c.alpha()
    m = _CSS_RGBA_RE.match(raw)
    if m:
        r = max(0, min(255, int(m.group(1))))
        g = max(0, min(255, int(m.group(2))))
        b = max(0, min(255, int(m.group(3))))
        a_str = m.group(4)
        if a_str is None:
            a = 255
        elif "." in a_str:
            a_f = float(a_str)
            a = max(0, min(255, int(round(a_f * 255.0))))
        else:
            a_i = int(a_str)
            a = max(0, min(255, a_i))
        return r, g, b, a
    c = QColor(raw)
    if not c.isValid():
        c = QColor(fallback)
    return c.red(), c.green(), c.blue(), c.alpha()


def parse_css_color(value: str | QColor, fallback: str = "#F5F5F7") -> QColor:
    """Convierte '#hex', 'rgb(r,g,b)' o 'rgba(r,g,b,a)' (alfa 0..255 o 0..1) a QColor válido."""
    if isinstance(value, QColor):
        return QColor(value) if value.isValid() else QColor(fallback)
    raw = str(value or "").strip()
    return QColor(*_parse_css_rgba_cached(raw, fallback))


def blend_high_contrast_icon_color(
    base_hex: str,
    accent_hex: str,
    mix: float = 0.34,
    min_luma: float = 0.72,
) -> str:
    """Mezcla blanco/base con un color de acento asegurando luminancia alta legible en fondos oscuros."""
    base = parse_css_color(base_hex, "#EDF1F7")
    acc = parse_css_color(accent_hex, "#FFFFFF")
    t = max(0.0, min(1.0, float(mix)))
    r = int(round(base.red() * (1.0 - t) + acc.red() * t))
    g = int(round(base.green() * (1.0 - t) + acc.green() * t))
    b = int(round(base.blue() * (1.0 - t) + acc.blue() * t))
    c = QColor(max(0, min(255, r)), max(0, min(255, g)), max(0, min(255, b)))
    target = max(0.0, min(0.95, float(min_luma)))
    # Subir luminancia suavemente hacia blanco si el color del álbum es muy oscuro
    for _ in range(12):
        if _relative_luminance(c) >= target:
            break
        c = QColor(
            min(255, int(round(c.red() + (255 - c.red()) * 0.22))),
            min(255, int(round(c.green() + (255 - c.green()) * 0.22))),
            min(255, int(round(c.blue() + (255 - c.blue()) * 0.22))),
        )
    return c.name()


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
        name="Glass Adaptado",
        subtitle="Obsidian oscuro con tonos vino Nectar por defecto y aura adaptativa del álbum",
        is_dark=True,
        is_translucent=True,
        is_album_aura=True,
        window_bg="rgba(14, 9, 12, 228)",
        surface_bg="rgba(255, 255, 255, 14)",
        surface_hover="rgba(255, 255, 255, 30)",
        surface_alt="rgba(255, 255, 255, 18)",
        border_color="rgba(255, 255, 255, 26)",
        text_primary="#FFFFFF",
        text_secondary="rgba(255, 255, 255, 178)",
        text_muted="rgba(255, 255, 255, 122)",
        accent="#E0526D",
        accent_hover="#F0758C",
        accent_soft="rgba(168, 28, 52, 46)",
        success="#6FCF97",
        warning="#EAB365",
        danger="#E57373",
        pill_bg="rgba(2, 1, 2, 248)",
        pill_border="rgba(255, 255, 255, 58)",
        corner_radius=22,
        card_radius=14,
    ),
    "oled_dynamic": ThemeSpec(
        id="oled_dynamic",
        name="OLED Dinámico",
        subtitle="Negro puro (#000000) minimalista sin bordes internos y resplandor difuso del álbum",
        is_dark=True,
        is_translucent=False,
        is_album_aura=True,
        window_bg="#000000",
        surface_bg="#0A0A0D",
        surface_hover="#1A1A20",
        surface_alt="#111114",
        border_color="rgba(255, 255, 255, 22)",
        text_primary="#F5F5F7",
        text_secondary="rgba(255, 255, 255, 158)",
        text_muted="rgba(255, 255, 255, 108)",
        accent="#E0526D",
        accent_hover="#F0758C",
        accent_soft="rgba(168, 28, 52, 38)",
        success="#6FCF97",
        warning="#EAB365",
        danger="#E57373",
        pill_bg="#000000",
        pill_border="rgba(255, 255, 255, 42)",
        corner_radius=22,
        card_radius=14,
    ),
    "liquid_glass": ThemeSpec(
        id="liquid_glass",
        name="Cristal Translúcido",
        subtitle="Vidrio oscuro ahumado neutro de alta legibilidad sin tinte del álbum",
        is_dark=True,
        is_translucent=True,
        is_album_aura=False,
        window_bg="rgba(18, 18, 22, 218)",
        surface_bg="rgba(255, 255, 255, 14)",
        surface_hover="rgba(255, 255, 255, 30)",
        surface_alt="rgba(255, 255, 255, 18)",
        border_color="rgba(255, 255, 255, 26)",
        text_primary="#FFFFFF",
        text_secondary="rgba(255, 255, 255, 178)",
        text_muted="rgba(255, 255, 255, 122)",
        accent="#6BA4C8",
        accent_hover="#88BBD9",
        accent_soft="rgba(255, 255, 255, 22)",
        success="#6FCF97",
        warning="#EAB365",
        danger="#E57373",
        pill_bg="rgba(12, 16, 26, 196)",
        pill_border="rgba(255, 255, 255, 58)",
        corner_radius=22,
        card_radius=14,
    ),
    "obsidian": ThemeSpec(
        id="obsidian",
        name="Nusa Obsidian",
        subtitle="Carbón profundo mate sin ruido visual con acento discreto",
        is_dark=True,
        is_translucent=False,
        is_album_aura=False,
        window_bg="#09090D",
        surface_bg="#111116",
        surface_hover="#1D1F2A",
        surface_alt="#16161C",
        border_color="rgba(255, 255, 255, 22)",
        text_primary="#F5F6FA",
        text_secondary="#BFC4D4",
        text_muted="#82889B",
        accent="#7C5CFF",
        accent_hover="#947AFF",
        accent_soft="rgba(255, 255, 255, 18)",
        success="#6FCF97",
        warning="#EAB365",
        danger="#E57373",
        pill_bg="#07070A",
        pill_border="rgba(255, 255, 255, 36)",
        corner_radius=22,
        card_radius=14,
    ),
    "minimal_slate": ThemeSpec(
        id="minimal_slate",
        name="Minimal Grafito",
        subtitle="Tonos grafito mate con jerarquía tonal suave y sin bordes duros",
        is_dark=True,
        is_translucent=False,
        is_album_aura=False,
        window_bg="#16181F",
        surface_bg="#1E212B",
        surface_hover="#2A2E3B",
        surface_alt="#232732",
        border_color="rgba(255, 255, 255, 24)",
        text_primary="#EEF2F7",
        text_secondary="#B8C0CF",
        text_muted="#80899C",
        accent="#6FCF97",
        accent_hover="#86DCA8",
        accent_soft="rgba(255, 255, 255, 20)",
        success="#6FCF97",
        warning="#EAB365",
        danger="#E57373",
        pill_bg="#16181F",
        pill_border="rgba(255, 255, 255, 38)",
        corner_radius=22,
        card_radius=13,
    ),
    "minimal_snow": ThemeSpec(
        id="minimal_snow",
        name="Minimal Claro",
        subtitle="Estética minimalista luminosa con tarjetas suaves y tipografía nítida",
        is_dark=False,
        is_translucent=False,
        is_album_aura=False,
        window_bg="#F3F5F9",
        surface_bg="#FFFFFF",
        surface_hover="#E9ECF4",
        surface_alt="#E9EDF5",
        border_color="rgba(20, 24, 33, 22)",
        text_primary="#141821",
        text_secondary="#3E4656",
        text_muted="#6E778B",
        accent="#2563EB",
        accent_hover="#3B82F6",
        accent_soft="rgba(20, 24, 33, 14)",
        success="#16A34A",
        warning="#D97706",
        danger="#DC2626",
        pill_bg="#F8FAFC",
        pill_border="rgba(20, 24, 33, 30)",
        corner_radius=22,
        card_radius=13,
    ),
}


LEGACY_THEME_ALIASES: dict[str, str] = {
    "dynamic_oled": "oled_dynamic",
    "glass_adapted": "album_aura",
}


def normalize_theme_id(theme_id: str) -> str:
    """Normaliza alias heredados (p. ej. v4.3.0) a los IDs canónicos de THEMES."""
    clean = (theme_id or "").strip()
    mapped = LEGACY_THEME_ALIASES.get(clean, clean)
    return mapped if mapped in THEMES else "album_aura"


@functools.lru_cache(maxsize=64)
def get_theme(theme_id: str, dynamic_accent: str = "") -> ThemeSpec:
    canon = normalize_theme_id(theme_id)
    base = THEMES.get(canon, THEMES["album_aura"])
    if base.is_album_aura and dynamic_accent:
        from PySide6.QtGui import QColor

        c = QColor(dynamic_accent)
        if c.isValid():
            lighter = c.lighter(118).name()
            soft = f"rgba({c.red()}, {c.green()}, {c.blue()}, 44)"
            return replace(base, accent=c.name(), accent_hover=lighter, accent_soft=soft)
    return base


@functools.lru_cache(maxsize=16)
def make_oled_gaming_theme(base: ThemeSpec) -> ThemeSpec:
    """Devuelve variante OLED pura negra minimalista para jugar a oscuras sin quemar píxeles."""
    return replace(
        base,
        id=f"{base.id}_oled_gaming",
        is_dark=True,
        is_translucent=False,
        is_album_aura=False,
        window_bg="#000000",
        surface_bg="#0A0A0D",
        surface_hover="#1A1A20",
        surface_alt="#111114",
        border_color="rgba(255, 255, 255, 22)",
        text_primary="#F5F5F7",
        text_secondary="rgba(255, 255, 255, 160)",
        text_muted="rgba(255, 255, 255, 108)",
        accent="#FFFFFF",
        accent_hover="#E5E7EB",
        accent_soft="rgba(255, 255, 255, 20)",
        success="#6FCF97",
        warning="#EAB365",
        danger="#E57373",
        pill_bg="#000000",
        pill_border="rgba(255, 255, 255, 42)",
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


def primary_button_colors(theme: ThemeSpec) -> tuple[str, str, str]:
    """Devuelve (bg, fg, hover_bg) para botones primarios neutros de cromo limpio."""
    if theme.is_dark:
        return "#FFFFFF", "#0A0A0D", "#E5E7EE"
    return "#141821", "#FFFFFF", "#262C3A"


def accent_foreground_color(theme: ThemeSpec) -> str:
    """Devuelve el color de texto/icono sobre AccentBtn (ahora neutro monocromático)."""
    _bg, fg, _hv = primary_button_colors(theme)
    return fg


def build_stylesheet(theme: ThemeSpec, font_scale: float = 1.0) -> str:
    """Genera el QSS global limpio sin bordes anidados ('border soup') y con cromo neutro."""
    scale = max(0.82, min(1.4, float(font_scale)))
    is_dark = theme.is_dark
    btn_bg, btn_fg, btn_hover = primary_button_colors(theme)

    ctrl_bg = "rgba(255, 255, 255, 16)" if is_dark else "rgba(20, 24, 33, 12)"
    ctrl_hover = "rgba(255, 255, 255, 28)" if is_dark else "rgba(20, 24, 33, 22)"
    ghost_hover = "rgba(255, 255, 255, 18)" if is_dark else "rgba(20, 24, 33, 14)"
    badge_bg = "rgba(255, 255, 255, 18)" if is_dark else "rgba(20, 24, 33, 14)"
    badge_fg = "rgba(255, 255, 255, 212)" if is_dark else "#2B3242"
    divider_col = "rgba(255, 255, 255, 20)" if is_dark else "rgba(20, 24, 33, 22)"
    input_focus = "rgba(255, 255, 255, 52)" if is_dark else "rgba(20, 24, 33, 56)"
    scroll_handle = "rgba(255, 255, 255, 52)" if is_dark else "rgba(20, 24, 33, 52)"
    scroll_hover = "rgba(255, 255, 255, 96)" if is_dark else "rgba(20, 24, 33, 92)"
    popup_bg = "#121216" if is_dark else "#FFFFFF"
    popup_border = "rgba(255, 255, 255, 26)" if is_dark else "rgba(20, 24, 33, 24)"
    check_border = "rgba(255, 255, 255, 76)" if is_dark else "rgba(20, 24, 33, 86)"
    slider_track = "rgba(255, 255, 255, 44)" if is_dark else "rgba(20, 24, 33, 44)"
    slider_fill = "#FFFFFF" if is_dark else "#141821"
    prog_bg = "rgba(255, 255, 255, 24)" if is_dark else "rgba(20, 24, 33, 24)"

    return f"""
    QWidget {{
        font-family: "{UI_FONT_FAMILY}";
        font-size: {_fs(13, scale)}px;
        color: {theme.text_primary};
        background: transparent;
    }}

    QToolTip {{
        background-color: {popup_bg};
        color: {theme.text_primary};
        border: 1px solid {popup_border};
        border-radius: 8px;
        padding: 4px 10px;
        font-size: {_fs(11, scale)}px;
    }}

    QFrame#Card {{
        background-color: {theme.surface_bg};
        border: none;
        border-radius: {theme.card_radius}px;
    }}

    QFrame#CardAlt {{
        background-color: {theme.surface_alt};
        border: none;
        border-radius: {max(10, theme.card_radius - 2)}px;
    }}

    QFrame#UnifiedInput {{
        background-color: {ctrl_bg};
        border: none;
        border-radius: 12px;
    }}

    QFrame#HairlineSep {{
        background-color: {divider_col};
        border: none;
    }}

    QFrame#FlatRow {{
        background-color: transparent;
        border: none;
        border-radius: 8px;
    }}
    QFrame#FlatRow:hover {{
        background-color: rgba(255, 255, 255, 10);
    }}

    QFrame#NavCapsule {{
        background-color: transparent;
        border: none;
        border-radius: 0px;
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
        color: {badge_fg};
        background-color: {badge_bg};
        border: none;
        border-radius: 9px;
        padding: 2px 9px;
    }}

    QPushButton {{
        background-color: {ctrl_bg};
        color: {theme.text_primary};
        border: none;
        border-radius: 10px;
        padding: 6px 12px;
        font-size: {_fs(12, scale)}px;
        font-weight: 600;
    }}
    QPushButton:hover {{
        background-color: {ctrl_hover};
        color: {theme.text_primary};
    }}
    QPushButton:pressed {{
        padding-top: 7px;
        padding-bottom: 5px;
    }}
    QPushButton:disabled {{
        color: {theme.text_muted};
    }}

    QPushButton#AccentBtn {{
        background-color: {btn_bg};
        color: {btn_fg};
        border: none;
        border-radius: 11px;
        font-weight: 700;
    }}
    QPushButton#AccentBtn:hover {{
        background-color: {btn_hover};
        color: {btn_fg};
    }}

    QPushButton#GhostBtn {{
        background-color: transparent;
        border: none;
        border-radius: 8px;
        padding: 4px 6px;
        color: {theme.text_secondary};
    }}
    QPushButton#GhostBtn:hover {{
        background-color: {ghost_hover};
        color: {theme.text_primary};
    }}

    QPushButton#NavBtn {{
        background-color: transparent;
        border: none;
        border-radius: 10px;
        padding: 3px 8px 8px 8px;
        font-size: {_fs(12, min(scale, 1.06))}px;
        font-weight: 500;
        color: {theme.text_secondary};
    }}
    QPushButton#NavBtn:hover {{
        background-color: transparent;
        color: {theme.text_primary};
    }}
    QPushButton#NavBtn[active="true"] {{
        background-color: transparent;
        border: none;
        font-weight: 600;
        color: {theme.text_primary};
    }}

    QPushButton#ChipBtn {{
        background-color: {ctrl_bg};
        border: none;
        border-radius: 10px;
        padding: 4px 10px;
        font-size: {_fs(11, scale)}px;
        font-weight: 600;
        color: {theme.text_secondary};
    }}
    QPushButton#ChipBtn:hover {{
        background-color: {ctrl_hover};
        color: {theme.text_primary};
    }}
    QPushButton#ChipBtn[active="true"] {{
        background-color: {btn_bg};
        border: none;
        color: {btn_fg};
        font-weight: 700;
    }}
    QPushButton#ChipBtn[active="true"]:hover {{
        background-color: {btn_hover};
        color: {btn_fg};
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
        background-color: transparent;
    }}
    QCheckBox::indicator:hover {{
        border-color: {theme.text_primary};
    }}
    QCheckBox::indicator:checked {{
        background-color: {SEMANTIC_PROGRESS};
        border-color: {SEMANTIC_PROGRESS};
    }}

    QMenu {{
        background-color: {popup_bg};
        color: {theme.text_primary};
        border: 1px solid {popup_border};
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
        background-color: {ctrl_hover};
        color: {theme.text_primary};
    }}

    QLineEdit, QTextEdit, QPlainTextEdit, QComboBox, QSpinBox, QTimeEdit, QDateEdit {{
        background-color: {ctrl_bg};
        color: {theme.text_primary};
        border: none;
        border-radius: 10px;
        padding: 6px 10px;
        font-size: {_fs(12, scale)}px;
        selection-background-color: {SEMANTIC_PROGRESS};
        selection-color: #FFFFFF;
    }}
    QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus,
    QComboBox:focus, QSpinBox:focus, QTimeEdit:focus, QDateEdit:focus {{
        border: 1px solid {input_focus};
    }}
    QLineEdit#InlineField, QComboBox#InlineCombo {{
        background-color: transparent;
        border: none;
        padding: 4px 4px;
    }}
    QLineEdit#InlineField:focus, QComboBox#InlineCombo:focus {{
        border: none;
    }}
    QComboBox::drop-down {{
        border: none;
        width: 20px;
        background: transparent;
    }}
    QComboBox::down-arrow {{
        width: 0px;
        height: 0px;
        border-left: 4px solid transparent;
        border-right: 4px solid transparent;
        border-top: 4px solid {theme.text_secondary};
        margin-right: 6px;
    }}
    QSpinBox::up-button, QSpinBox::down-button,
    QTimeEdit::up-button, QTimeEdit::down-button {{
        subcontrol-origin: border;
        width: 18px;
        border: none;
        background-color: transparent;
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
        border-bottom: 4px solid {theme.text_secondary};
    }}
    QSpinBox::down-arrow, QTimeEdit::down-arrow, QDateEdit::down-arrow {{
        width: 0px;
        height: 0px;
        border-left: 4px solid transparent;
        border-right: 4px solid transparent;
        border-top: 4px solid {theme.text_secondary};
    }}
    QDateEdit::drop-down {{
        subcontrol-origin: padding;
        subcontrol-position: top right;
        width: 22px;
        border: none;
        background-color: transparent;
    }}
    QComboBox QAbstractItemView {{
        background-color: {popup_bg};
        color: {theme.text_primary};
        border: 1px solid {popup_border};
        border-radius: 8px;
        selection-background-color: {ctrl_hover};
        selection-color: {theme.text_primary};
        font-size: {_fs(12, scale)}px;
        padding: 4px;
    }}

    QListWidget {{
        background-color: {theme.surface_alt};
        border: none;
        border-radius: 10px;
        padding: 4px;
        color: {theme.text_primary};
    }}
    QListWidget::item {{
        padding: 6px 10px;
        border-radius: 7px;
    }}
    QListWidget::item:hover, QListWidget::item:selected {{
        background-color: {ctrl_hover};
        color: {theme.text_primary};
    }}

    QSlider::groove:horizontal {{
        height: 3px;
        border-radius: 1px;
        background: {slider_track};
    }}
    QSlider::sub-page:horizontal {{
        height: 3px;
        border-radius: 1px;
        background: {slider_fill};
    }}
    QSlider::handle:horizontal {{
        width: 10px;
        height: 10px;
        margin: -4px 0;
        border-radius: 5px;
        background: {slider_fill};
        border: none;
    }}

    QProgressBar {{
        background-color: {prog_bg};
        border: none;
        border-radius: 2px;
        height: 4px;
        text-align: center;
    }}
    QProgressBar::chunk {{
        background-color: {SEMANTIC_PROGRESS};
        border-radius: 2px;
    }}

    QScrollArea {{
        border: none;
        background: transparent;
    }}
    QScrollBar:vertical {{
        width: 4px;
        background: transparent;
        margin: 2px 0;
    }}
    QScrollBar::handle:vertical {{
        background: {scroll_handle};
        border-radius: 2px;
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
    QScrollBar:horizontal {{
        height: 3px;
        background: transparent;
        margin: 0 2px;
    }}
    QScrollBar::handle:horizontal {{
        background: {scroll_handle};
        border-radius: 1px;
        min-width: 28px;
    }}
    QScrollBar::handle:horizontal:hover {{
        background: {scroll_hover};
    }}
    QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
    QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
        width: 0px;
        background: transparent;
    }}
    """
