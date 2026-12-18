"""Definición de los temas oficiales (OLED Obsidian Minimal y Glass Adaptado) y puente a theme_tokens."""

from __future__ import annotations

from dataclasses import dataclass, replace

from app.theme_tokens import (
    DYNAMIC_OLED_TOKENS,
    GLASS_ADAPTED_TOKENS,
    build_qss,
)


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
    "dynamic_oled": ThemeSpec(
        id="dynamic_oled",
        name=DYNAMIC_OLED_TOKENS["name"],
        subtitle=DYNAMIC_OLED_TOKENS["subtitle"],
        is_dark=True,
        is_translucent=False,
        is_album_aura=True,
        window_bg=DYNAMIC_OLED_TOKENS["bg_root_expanded"],
        surface_bg=DYNAMIC_OLED_TOKENS["surface_inner"],
        surface_hover=DYNAMIC_OLED_TOKENS["surface_control_hover"],
        surface_alt=DYNAMIC_OLED_TOKENS["surface_control"],
        border_color=DYNAMIC_OLED_TOKENS["border_root"],
        text_primary=DYNAMIC_OLED_TOKENS["text_primary"],
        text_secondary=DYNAMIC_OLED_TOKENS["text_secondary"],
        text_muted=DYNAMIC_OLED_TOKENS["text_tertiary"],
        accent="#FFFFFF",
        accent_hover="#E8E8ED",
        accent_soft=DYNAMIC_OLED_TOKENS["surface_control"],
        success=DYNAMIC_OLED_TOKENS["prio_low"],
        warning=DYNAMIC_OLED_TOKENS["prio_med"],
        danger=DYNAMIC_OLED_TOKENS["prio_high"],
        pill_bg=DYNAMIC_OLED_TOKENS["bg_root_compact"],
        pill_border=DYNAMIC_OLED_TOKENS["border_root"],
        corner_radius=22,
        card_radius=12,
    ),
    "glass_adapted": ThemeSpec(
        id="glass_adapted",
        name=GLASS_ADAPTED_TOKENS["name"],
        subtitle=GLASS_ADAPTED_TOKENS["subtitle"],
        is_dark=True,
        is_translucent=True,
        is_album_aura=True,
        window_bg=GLASS_ADAPTED_TOKENS["bg_root_expanded"],
        surface_bg=GLASS_ADAPTED_TOKENS["surface_inner"],
        surface_hover=GLASS_ADAPTED_TOKENS["surface_control_hover"],
        surface_alt=GLASS_ADAPTED_TOKENS["surface_control"],
        border_color=GLASS_ADAPTED_TOKENS["border_root"],
        text_primary=GLASS_ADAPTED_TOKENS["text_primary"],
        text_secondary=GLASS_ADAPTED_TOKENS["text_secondary"],
        text_muted=GLASS_ADAPTED_TOKENS["text_tertiary"],
        accent="#FFFFFF",
        accent_hover="#ECECF0",
        accent_soft=GLASS_ADAPTED_TOKENS["surface_control"],
        success=GLASS_ADAPTED_TOKENS["prio_low"],
        warning=GLASS_ADAPTED_TOKENS["prio_med"],
        danger=GLASS_ADAPTED_TOKENS["prio_high"],
        pill_bg=GLASS_ADAPTED_TOKENS["bg_root_compact"],
        pill_border=GLASS_ADAPTED_TOKENS["border_root"],
        corner_radius=22,
        card_radius=12,
    ),
    # Aliases de compatibilidad hacia los 2 temas aprobados
    "oled_dynamic": ThemeSpec(
        id="oled_dynamic",
        name="OLED Obsidian Minimal",
        subtitle="Negro puro (#000000) con cromo neutro y resplandor sutil del álbum",
        is_dark=True,
        is_translucent=False,
        is_album_aura=True,
        window_bg="#000000",
        surface_bg="#0A0A0D",
        surface_hover="rgba(255, 255, 255, 28)",
        surface_alt="rgba(255, 255, 255, 15)",
        border_color="rgba(255, 255, 255, 20)",
        text_primary="#F5F5F7",
        text_secondary="rgba(255, 255, 255, 148)",
        text_muted="rgba(255, 255, 255, 102)",
        accent="#FFFFFF",
        accent_hover="#E8E8ED",
        accent_soft="rgba(255, 255, 255, 15)",
        success="#6FCF97",
        warning="#EAB365",
        danger="#E57373",
        pill_bg="#000000",
        pill_border="rgba(255, 255, 255, 20)",
        corner_radius=22,
        card_radius=12,
    ),
    "album_aura": ThemeSpec(
        id="album_aura",
        name="Glass Adaptado",
        subtitle="Vidrio ahumado de alta opacidad con luz difusa del álbum",
        is_dark=True,
        is_translucent=True,
        is_album_aura=True,
        window_bg="rgba(18, 18, 22, 219)",
        surface_bg="rgba(255, 255, 255, 15)",
        surface_hover="rgba(255, 255, 255, 34)",
        surface_alt="rgba(255, 255, 255, 20)",
        border_color="rgba(255, 255, 255, 36)",
        text_primary="#FFFFFF",
        text_secondary="rgba(255, 255, 255, 173)",
        text_muted="rgba(255, 255, 255, 122)",
        accent="#FFFFFF",
        accent_hover="#ECECF0",
        accent_soft="rgba(255, 255, 255, 20)",
        success="#6FCF97",
        warning="#EAB365",
        danger="#E57373",
        pill_bg="rgba(18, 18, 22, 204)",
        pill_border="rgba(255, 255, 255, 36)",
        corner_radius=22,
        card_radius=12,
    ),
    "liquid_glass": ThemeSpec(
        id="liquid_glass",
        name="Glass Adaptado",
        subtitle="Vidrio ahumado de alta opacidad con DWM blur",
        is_dark=True,
        is_translucent=True,
        is_album_aura=True,
        window_bg="rgba(18, 18, 22, 219)",
        surface_bg="rgba(255, 255, 255, 15)",
        surface_hover="rgba(255, 255, 255, 34)",
        surface_alt="rgba(255, 255, 255, 20)",
        border_color="rgba(255, 255, 255, 36)",
        text_primary="#FFFFFF",
        text_secondary="rgba(255, 255, 255, 173)",
        text_muted="rgba(255, 255, 255, 122)",
        accent="#FFFFFF",
        accent_hover="#ECECF0",
        accent_soft="rgba(255, 255, 255, 20)",
        success="#6FCF97",
        warning="#EAB365",
        danger="#E57373",
        pill_bg="rgba(18, 18, 22, 204)",
        pill_border="rgba(255, 255, 255, 36)",
        corner_radius=22,
        card_radius=12,
    ),
    "obsidian": ThemeSpec(
        id="obsidian",
        name="OLED Obsidian Minimal",
        subtitle="Negro puro (#000000) con cromo neutro",
        is_dark=True,
        is_translucent=False,
        is_album_aura=False,
        window_bg="#000000",
        surface_bg="#0A0A0D",
        surface_hover="rgba(255, 255, 255, 28)",
        surface_alt="rgba(255, 255, 255, 15)",
        border_color="rgba(255, 255, 255, 20)",
        text_primary="#F5F5F7",
        text_secondary="rgba(255, 255, 255, 148)",
        text_muted="rgba(255, 255, 255, 102)",
        accent="#FFFFFF",
        accent_hover="#E8E8ED",
        accent_soft="rgba(255, 255, 255, 15)",
        success="#6FCF97",
        warning="#EAB365",
        danger="#E57373",
        pill_bg="#000000",
        pill_border="rgba(255, 255, 255, 20)",
        corner_radius=22,
        card_radius=12,
    ),
    "minimal_slate": ThemeSpec(
        id="minimal_slate",
        name="OLED Obsidian Minimal",
        subtitle="Negro puro (#000000) con cromo neutro",
        is_dark=True,
        is_translucent=False,
        is_album_aura=False,
        window_bg="#000000",
        surface_bg="#0A0A0D",
        surface_hover="rgba(255, 255, 255, 28)",
        surface_alt="rgba(255, 255, 255, 15)",
        border_color="rgba(255, 255, 255, 20)",
        text_primary="#F5F5F7",
        text_secondary="rgba(255, 255, 255, 148)",
        text_muted="rgba(255, 255, 255, 102)",
        accent="#FFFFFF",
        accent_hover="#E8E8ED",
        accent_soft="rgba(255, 255, 255, 15)",
        success="#6FCF97",
        warning="#EAB365",
        danger="#E57373",
        pill_bg="#000000",
        pill_border="rgba(255, 255, 255, 20)",
        corner_radius=22,
        card_radius=12,
    ),
    "minimal_snow": ThemeSpec(
        id="minimal_snow",
        name="Glass Adaptado",
        subtitle="Vidrio ahumado de alta opacidad",
        is_dark=True,
        is_translucent=True,
        is_album_aura=True,
        window_bg="rgba(18, 18, 22, 219)",
        surface_bg="rgba(255, 255, 255, 15)",
        surface_hover="rgba(255, 255, 255, 34)",
        surface_alt="rgba(255, 255, 255, 20)",
        border_color="rgba(255, 255, 255, 36)",
        text_primary="#FFFFFF",
        text_secondary="rgba(255, 255, 255, 173)",
        text_muted="rgba(255, 255, 255, 122)",
        accent="#FFFFFF",
        accent_hover="#ECECF0",
        accent_soft="rgba(255, 255, 255, 20)",
        success="#6FCF97",
        warning="#EAB365",
        danger="#E57373",
        pill_bg="rgba(18, 18, 22, 204)",
        pill_border="rgba(255, 255, 255, 36)",
        corner_radius=22,
        card_radius=12,
    ),
}


def get_theme(theme_id: str, dynamic_accent: str = "") -> ThemeSpec:
    base = THEMES.get(theme_id, THEMES["dynamic_oled"])
    # En los temas unificados (dynamic_oled / glass_adapted), el cromo permanece neutro;
    # solo se preserva el override directo cuando se invoca el legacy id "oled_dynamic" con dynamic_accent explícito.
    if base.id == "oled_dynamic" and dynamic_accent:
        from PySide6.QtGui import QColor

        c = QColor(dynamic_accent)
        if c.isValid():
            lighter = c.lighter(118).name()
            soft = f"rgba({c.red()}, {c.green()}, {c.blue()}, 54)"
            return replace(base, accent=c.name(), accent_hover=lighter, accent_soft=soft)
    return base


def make_oled_gaming_theme(base: ThemeSpec) -> ThemeSpec:
    """Devuelve variante estricta OLED Obsidian Minimal (#000000 opaco, sin blur ni glow) para Modo Gamer."""
    return replace(
        THEMES["dynamic_oled"],
        id=f"{base.id}_oled_gaming",
        is_dark=True,
        is_translucent=False,
        is_album_aura=False,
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


def build_stylesheet(
    theme: ThemeSpec,
    font_scale: float = 1.0,
    surface_mode: str = "expanded",
) -> str:
    """Delega al generador QSS centralizado basado en theme_tokens."""
    return build_qss(theme, surface_mode=surface_mode, font_scale=font_scale)
