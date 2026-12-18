"""Design tokens centralizados (OLED Obsidian Minimal y Glass Adaptado) y DWM blur para Windows 11."""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes
from typing import Any, Optional

DYNAMIC_OLED_TOKENS: dict[str, Any] = {
    "id": "dynamic_oled",
    "name": "OLED Obsidian Minimal",
    "subtitle": "Negro puro (#000000), cromo neutro y resplandor difuso sutil del álbum",
    "bg_root_compact": "#000000",
    "bg_root_expanded": "#000000",
    "bg_root_window": "#000000",
    "border_root": "rgba(255, 255, 255, 20)",
    "border_root_top": "rgba(255, 255, 255, 28)",
    "surface_inner": "#0A0A0D",
    "surface_list": "transparent",
    "surface_control": "rgba(255, 255, 255, 15)",
    "surface_control_hover": "rgba(255, 255, 255, 28)",
    "border_inner": "none",
    "tab_active_bg": "transparent",
    "tab_mode": "dot",
    "divider": "rgba(255, 255, 255, 20)",
    "text_primary": "#F5F5F7",
    "text_secondary": "rgba(255, 255, 255, 148)",
    "text_tertiary": "rgba(255, 255, 255, 102)",
    "btn_primary_bg": "#FFFFFF",
    "btn_primary_fg": "#000000",
    "btn_primary_hover": "#E8E8ED",
    "switch_on_track": "#FFFFFF",
    "switch_on_thumb": "#0A0A0D",
    "switch_off_track": "rgba(255, 255, 255, 36)",
    "switch_off_thumb": "rgba(255, 255, 255, 184)",
    "accent_semantic": "#6BA4C8",
    "prio_high": "#E57373",
    "prio_med": "#EAB365",
    "prio_low": "#6FCF97",
    "accent_glow_alpha": 0.20,
    "backdrop_blur": False,
    "popup_bg": "#0C0C10",
    "corner_radius": 22,
    "window_radius": 18,
    "card_radius": 12,
}

GLASS_ADAPTED_TOKENS: dict[str, Any] = {
    "id": "glass_adapted",
    "name": "Glass Adaptado",
    "subtitle": "Vidrio ahumado de alta opacidad (80-86%) con DWM blur y borde especular",
    "bg_root_compact": "rgba(18, 18, 22, 204)",
    "bg_root_expanded": "rgba(18, 18, 22, 219)",
    "bg_root_window": "rgba(18, 18, 22, 222)",
    "border_root": "rgba(255, 255, 255, 36)",
    "border_root_top": "rgba(255, 255, 255, 58)",
    "surface_inner": "rgba(255, 255, 255, 15)",
    "surface_list": "transparent",
    "surface_control": "rgba(255, 255, 255, 20)",
    "surface_control_hover": "rgba(255, 255, 255, 34)",
    "border_inner": "none",
    "tab_active_bg": "rgba(255, 255, 255, 31)",
    "tab_mode": "pill",
    "divider": "rgba(255, 255, 255, 26)",
    "text_primary": "#FFFFFF",
    "text_secondary": "rgba(255, 255, 255, 173)",
    "text_tertiary": "rgba(255, 255, 255, 122)",
    "btn_primary_bg": "#FFFFFF",
    "btn_primary_fg": "#141418",
    "btn_primary_hover": "#ECECF0",
    "switch_on_track": "#FFFFFF",
    "switch_on_thumb": "#141418",
    "switch_off_track": "rgba(255, 255, 255, 41)",
    "switch_off_thumb": "rgba(255, 255, 255, 199)",
    "accent_semantic": "#6BA4C8",
    "prio_high": "#E57373",
    "prio_med": "#EAB365",
    "prio_low": "#6FCF97",
    "accent_glow_alpha": 0.24,
    "backdrop_blur": True,
    "popup_bg": "rgba(20, 20, 26, 242)",
    "corner_radius": 22,
    "window_radius": 18,
    "card_radius": 12,
}

THEME_TOKENS: dict[str, dict[str, Any]] = {
    "dynamic_oled": DYNAMIC_OLED_TOKENS,
    "glass_adapted": GLASS_ADAPTED_TOKENS,
}

_LEGACY_TO_CANONICAL: dict[str, str] = {
    "dynamic_oled": "dynamic_oled",
    "oled_dynamic": "dynamic_oled",
    "obsidian": "dynamic_oled",
    "minimal_slate": "dynamic_oled",
    "glass_adapted": "glass_adapted",
    "album_aura": "glass_adapted",
    "liquid_glass": "glass_adapted",
}


def canonical_theme_id(theme_id: str) -> str:
    clean = (theme_id or "").strip().lower()
    return _LEGACY_TO_CANONICAL.get(clean, "dynamic_oled")


def resolve_tokens(theme_or_id: Any) -> dict[str, Any]:
    """Devuelve el diccionario de tokens para un id de tema o ThemeSpec."""
    if isinstance(theme_or_id, dict) and "bg_root_expanded" in theme_or_id:
        return theme_or_id
    tid = getattr(theme_or_id, "id", None) if not isinstance(theme_or_id, str) else theme_or_id
    if isinstance(tid, str) and tid.endswith("_oled_gaming"):
        return DYNAMIC_OLED_TOKENS
    if tid is None and hasattr(theme_or_id, "is_translucent"):
        return GLASS_ADAPTED_TOKENS if getattr(theme_or_id, "is_translucent") else DYNAMIC_OLED_TOKENS
    return THEME_TOKENS[canonical_theme_id(str(tid or "dynamic_oled"))]


def _fs(px: int, scale: float) -> int:
    return max(9, int(round(px * scale)))


def build_qss(
    theme: Any,
    surface_mode: str = "expanded",
    font_scale: float = 1.0,
) -> str:
    """Genera QSS unificado y monocromático sin bordes anidados ('border soup')."""
    tk = resolve_tokens(theme)
    scale = max(0.82, min(1.40, float(font_scale)))
    mode = (surface_mode or "expanded").strip().lower()
    is_glass = tk["id"] == "glass_adapted"

    scroll_handle = "rgba(255, 255, 255, 48)"
    scroll_hover = "rgba(255, 255, 255, 92)"
    seg_active_bg = tk["btn_primary_bg"]
    seg_active_fg = tk["btn_primary_fg"]
    tab_pill_bg = tk["tab_active_bg"] if is_glass else "transparent"
    check_border = "rgba(255, 255, 255, 76)"
    check_hover = "rgba(255, 255, 255, 130)"
    surface_ctrl = tk["surface_control"]
    surface_ctrl_hover = tk["surface_control_hover"]
    divider = tk["divider"]

    base_qss = f"""
    QWidget {{
        font-family: "Segoe UI Variable", "Segoe UI", sans-serif;
        font-size: {_fs(13, scale)}px;
        color: {tk["text_primary"]};
        background: transparent;
    }}

    QFrame#Card {{
        background-color: {tk["surface_inner"]};
        border: none;
        border-radius: {tk["card_radius"]}px;
    }}

    QFrame#CardAlt {{
        background-color: {surface_ctrl};
        border: none;
        border-radius: {tk["card_radius"]}px;
    }}

    QFrame#FlatRow {{
        background-color: transparent;
        border: none;
        border-radius: 8px;
    }}
    QFrame#FlatRow:hover {{
        background-color: {surface_ctrl};
    }}

    QFrame#Divider, QFrame#MacRowSep {{
        background-color: {divider};
        border: none;
    }}

    QFrame#NavCapsule {{
        background-color: transparent;
        border: none;
    }}

    QFrame#TodoCaptureBar {{
        background-color: {surface_ctrl};
        border: none;
        border-radius: 12px;
    }}

    QLabel#TitleLg {{
        font-size: {_fs(16, scale)}px;
        font-weight: 700;
        color: {tk["text_primary"]};
        background: transparent;
        border: none;
    }}

    QLabel#TitleMd {{
        font-size: {_fs(14, scale)}px;
        font-weight: 600;
        color: {tk["text_primary"]};
        background: transparent;
        border: none;
    }}

    QLabel#Subtitle {{
        font-size: {_fs(12, scale)}px;
        color: {tk["text_secondary"]};
        background: transparent;
        border: none;
    }}

    QLabel#Muted {{
        font-size: {_fs(11, scale)}px;
        color: {tk["text_tertiary"]};
        background: transparent;
        border: none;
    }}

    QLabel#Badge {{
        font-size: {_fs(11, scale)}px;
        font-weight: 600;
        color: {tk["text_secondary"]};
        background-color: {surface_ctrl};
        border: none;
        border-radius: 999px;
        padding: 2px 9px;
    }}

    QPushButton {{
        background-color: {surface_ctrl};
        color: {tk["text_primary"]};
        border: none;
        border-radius: 10px;
        padding: 6px 12px;
        font-size: {_fs(12, scale)}px;
        font-weight: 600;
    }}
    QPushButton:hover {{
        background-color: {surface_ctrl_hover};
        color: {tk["text_primary"]};
    }}
    QPushButton:pressed {{
        padding-top: 7px;
        padding-bottom: 5px;
    }}
    QPushButton:disabled {{
        color: {tk["text_tertiary"]};
        background-color: rgba(255, 255, 255, 8);
    }}

    QPushButton#AccentBtn {{
        background-color: {tk["btn_primary_bg"]};
        color: {tk["btn_primary_fg"]};
        border: none;
        border-radius: 999px;
        padding: 6px 14px;
        font-weight: 700;
    }}
    QPushButton#AccentBtn:hover {{
        background-color: {tk["btn_primary_hover"]};
        color: {tk["btn_primary_fg"]};
    }}

    QPushButton#GhostBtn {{
        background-color: transparent;
        border: none;
        border-radius: 999px;
        padding: 4px 7px;
        color: {tk["text_secondary"]};
    }}
    QPushButton#GhostBtn:hover {{
        background-color: {surface_ctrl};
        color: {tk["text_primary"]};
    }}

    QPushButton#NavBtn {{
        background-color: transparent;
        border: none;
        border-radius: 999px;
        padding: 5px 10px;
        font-size: {_fs(12, min(scale, 1.08))}px;
        font-weight: 500;
        color: {tk["text_secondary"]};
    }}
    QPushButton#NavBtn:hover {{
        color: {tk["text_primary"]};
        background-color: rgba(255, 255, 255, 10);
    }}
    QPushButton#NavBtn[active="true"] {{
        background-color: {tab_pill_bg};
        color: {tk["text_primary"]};
        font-weight: 600;
    }}
    QPushButton#NavBtn[active="true"]:hover {{
        background-color: {tab_pill_bg};
        color: {tk["text_primary"]};
    }}

    QPushButton#ChipBtn {{
        background-color: {surface_ctrl};
        border: none;
        border-radius: 999px;
        padding: 4px 11px;
        font-size: {_fs(11, scale)}px;
        font-weight: 500;
        color: {tk["text_secondary"]};
    }}
    QPushButton#ChipBtn:hover {{
        background-color: {surface_ctrl_hover};
        color: {tk["text_primary"]};
    }}
    QPushButton#ChipBtn[active="true"] {{
        background-color: {tk["btn_primary_bg"]};
        color: {tk["btn_primary_fg"]};
        font-weight: 700;
    }}
    QPushButton#ChipBtn[active="true"]:hover {{
        background-color: {tk["btn_primary_hover"]};
        color: {tk["btn_primary_fg"]};
    }}

    QPushButton#FilterTabBtn {{
        background-color: transparent;
        border: none;
        border-radius: 999px;
        padding: 4px 10px;
        font-size: {_fs(11, scale)}px;
        font-weight: 500;
        color: {tk["text_secondary"]};
    }}
    QPushButton#FilterTabBtn:hover {{
        color: {tk["text_primary"]};
        background-color: rgba(255, 255, 255, 10);
    }}
    QPushButton#FilterTabBtn[active="true"] {{
        background-color: {tab_pill_bg};
        color: {tk["text_primary"]};
        font-weight: 600;
    }}

    QCheckBox {{
        spacing: 8px;
        color: {tk["text_primary"]};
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
        border-color: {check_hover};
    }}
    QCheckBox::indicator:checked {{
        background-color: {tk["accent_semantic"]};
        border-color: {tk["accent_semantic"]};
    }}

    QMenu {{
        background-color: {tk["popup_bg"]};
        color: {tk["text_primary"]};
        border: 1px solid {tk["border_root"]};
        border-radius: 12px;
        padding: 6px;
    }}
    QMenu::item {{
        padding: 7px 14px;
        border-radius: 8px;
        color: {tk["text_primary"]};
        font-size: {_fs(12, scale)}px;
    }}
    QMenu::item:selected {{
        background-color: {surface_ctrl_hover};
        color: {tk["text_primary"]};
    }}
    QMenu::separator {{
        height: 1px;
        background: {divider};
        margin: 4px 8px;
    }}

    QToolTip {{
        background-color: {tk["popup_bg"]};
        color: {tk["text_primary"]};
        border: 1px solid {tk["border_root"]};
        border-radius: 8px;
        padding: 5px 9px;
        font-size: {_fs(11, scale)}px;
    }}

    QLineEdit, QTextEdit, QPlainTextEdit, QComboBox, QSpinBox, QTimeEdit, QDateEdit, QListWidget {{
        background-color: {surface_ctrl};
        color: {tk["text_primary"]};
        border: none;
        border-radius: 10px;
        padding: 6px 10px;
        font-size: {_fs(12, scale)}px;
        selection-background-color: rgba(255, 255, 255, 52);
        selection-color: {tk["text_primary"]};
    }}
    QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus,
    QComboBox:focus, QSpinBox:focus, QTimeEdit:focus, QDateEdit:focus {{
        background-color: {surface_ctrl_hover};
    }}
    QComboBox::drop-down {{
        border: none;
        width: 20px;
        background: transparent;
    }}
    QComboBox::down-arrow, QSpinBox::down-arrow, QTimeEdit::down-arrow, QDateEdit::down-arrow {{
        width: 0px;
        height: 0px;
        border-left: 4px solid transparent;
        border-right: 4px solid transparent;
        border-top: 5px solid {tk["text_secondary"]};
    }}
    QSpinBox::up-arrow, QTimeEdit::up-arrow {{
        width: 0px;
        height: 0px;
        border-left: 4px solid transparent;
        border-right: 4px solid transparent;
        border-bottom: 5px solid {tk["text_secondary"]};
    }}
    QSpinBox::up-button, QSpinBox::down-button,
    QTimeEdit::up-button, QTimeEdit::down-button, QDateEdit::drop-down {{
        subcontrol-origin: border;
        width: 18px;
        border: none;
        background: transparent;
    }}
    QSpinBox::up-button, QTimeEdit::up-button {{
        subcontrol-position: top right;
    }}
    QSpinBox::down-button, QTimeEdit::down-button {{
        subcontrol-position: bottom right;
    }}
    QComboBox QAbstractItemView {{
        background-color: {tk["popup_bg"]};
        color: {tk["text_primary"]};
        border: 1px solid {tk["border_root"]};
        border-radius: 10px;
        padding: 4px;
        selection-background-color: {surface_ctrl_hover};
        selection-color: {tk["text_primary"]};
        font-size: {_fs(12, scale)}px;
    }}

    QSlider::groove:horizontal {{
        height: 3px;
        border-radius: 1.5px;
        background: rgba(255, 255, 255, 42);
    }}
    QSlider::sub-page:horizontal {{
        height: 3px;
        border-radius: 1.5px;
        background: #FFFFFF;
    }}
    QSlider::handle:horizontal {{
        width: 8px;
        height: 8px;
        margin: -2.5px 0;
        border-radius: 4px;
        background: #FFFFFF;
        border: none;
    }}
    QSlider::handle:horizontal:hover {{
        width: 10px;
        height: 10px;
        margin: -3.5px 0;
        border-radius: 5px;
    }}

    QProgressBar {{
        background-color: rgba(255, 255, 255, 26);
        border: none;
        border-radius: 2px;
        height: 4px;
        text-align: center;
    }}
    QProgressBar::chunk {{
        background-color: {tk["accent_semantic"]};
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
        width: 0px;
        height: 0px;
        background: transparent;
        border: none;
    }}
    QScrollBar:horizontal {{
        height: 3px;
        background: transparent;
        margin: 0 2px;
    }}
    QScrollBar::handle:horizontal {{
        background: {scroll_handle};
        border-radius: 1.5px;
        min-width: 28px;
    }}
    QScrollBar::handle:horizontal:hover {{
        background: {scroll_hover};
    }}
    QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
    QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
        width: 0px;
        height: 0px;
        background: transparent;
        border: none;
    }}
    """

    if mode == "window":
        base_qss += f"""
        QLabel#SettingsAppTitle {{
            font-size: {_fs(14, scale)}px;
            font-weight: 700;
            color: {tk["text_primary"]};
            background: transparent;
        }}
        QLabel#SettingsAppSub, QLabel#MacSidebarSub {{
            font-size: {_fs(11, scale)}px;
            color: {tk["text_tertiary"]};
            background: transparent;
        }}
        QLabel#MacSectionHdr {{
            font-size: {_fs(10, scale)}px;
            font-weight: 700;
            letter-spacing: 0.7px;
            color: {tk["text_tertiary"]};
            background: transparent;
        }}
        QLabel#MacRowTitle {{
            font-size: {_fs(13, scale)}px;
            font-weight: 600;
            color: {tk["text_primary"]};
            background: transparent;
        }}
        QLabel#MacRowSub {{
            font-size: {_fs(11, scale)}px;
            color: {tk["text_secondary"]};
            background: transparent;
        }}
        QFrame#MacGroup {{
            background-color: transparent;
            border: none;
        }}
        QFrame#MacSegBox {{
            background-color: {surface_ctrl};
            border: none;
            border-radius: 999px;
        }}
        QPushButton#MacSegBtn {{
            background-color: transparent;
            border: none;
            border-radius: 999px;
            padding: 5px 12px;
            font-size: {_fs(11, scale)}px;
            font-weight: 500;
            color: {tk["text_secondary"]};
        }}
        QPushButton#MacSegBtn:hover {{
            color: {tk["text_primary"]};
        }}
        QPushButton#MacSegBtn[active="true"] {{
            background-color: {seg_active_bg};
            color: {seg_active_fg};
            font-weight: 700;
        }}
        QPushButton#MacThemeTile {{
            background-color: {tk["surface_inner"]};
            border: 1px solid rgba(255, 255, 255, 16);
            border-radius: 12px;
            padding: 0px;
        }}
        QPushButton#MacThemeTile:hover {{
            background-color: {surface_ctrl};
            border: 1px solid rgba(255, 255, 255, 48);
        }}
        QPushButton#MacThemeTile[active="true"] {{
            background-color: {surface_ctrl};
            border: 1.5px solid #FFFFFF;
        }}
        QLabel#MacThemeName {{
            font-size: {_fs(12, scale)}px;
            font-weight: 600;
            color: {tk["text_primary"]};
            background: transparent;
        }}
        QFrame#MacBanner {{
            background-color: {surface_ctrl};
            border: none;
            border-radius: 12px;
        }}
        QLabel#MacKeycap {{
            background-color: {surface_ctrl};
            border: none;
            border-radius: 6px;
            padding: 3px 8px;
            font-size: {_fs(11, scale)}px;
            font-weight: 600;
            color: {tk["text_secondary"]};
        }}
        """
    else:
        base_qss += f"""
        QLabel#MacKeycap {{
            background-color: {surface_ctrl};
            border: none;
            border-radius: 6px;
            padding: 2px 7px;
            font-size: {_fs(10, scale)}px;
            font-weight: 600;
            color: {tk["text_secondary"]};
        }}
        """

    return base_qss


# ---------------------------------------------------------------------------
# DWM Acrylic / Blur Behind para Windows 11 (solo Glass Adaptado)
# ---------------------------------------------------------------------------

_DWM_BB_ENABLE = 0x00000001
_DWM_BB_BLURREGION = 0x00000002
_DWMWA_WINDOW_CORNER_PREFERENCE = 33
_DWMWCP_ROUND = 2


class _DWM_BLURBEHIND(ctypes.Structure):
    _fields_ = [
        ("dwFlags", wintypes.DWORD),
        ("fEnable", wintypes.BOOL),
        ("hRgnBlur", wintypes.HRGN),
        ("fTransitionOnMaximized", wintypes.BOOL),
    ]


class _ACCENT_POLICY(ctypes.Structure):
    _fields_ = [
        ("AccentState", ctypes.c_int),
        ("AccentFlags", ctypes.c_int),
        ("GradientColor", wintypes.DWORD),
        ("AnimationId", ctypes.c_int),
    ]


class _WINCOMPATTRDATA(ctypes.Structure):
    _fields_ = [
        ("Attribute", ctypes.c_int),
        ("Data", ctypes.c_void_p),
        ("SizeOfData", ctypes.c_size_t),
    ]


def apply_dwm_blur(
    hwnd: int,
    enable: bool,
    clip_rect: Optional[tuple[int, int, int, int, int]] = None,
) -> None:
    """Activa/desactiva blur nativo en Windows 11 sin bloquear offscreen ni ensuciar márgenes."""
    if sys.platform != "win32" or not hwnd:
        return
    try:
        dwmapi = ctypes.windll.dwmapi
        gdi32 = ctypes.windll.gdi32
        user32 = ctypes.windll.user32
    except Exception:
        return

    # 1) Si se pasa clip_rect (x, y, w, h, radius_px), usar DwmEnableBlurBehindWindow con HRGN
    #    para que los márgenes transparentes de IslandWindow nunca reciban blur cuadrado.
    if clip_rect is not None:
        hrgn = None
        try:
            bb = _DWM_BLURBEHIND()
            if enable:
                x, y, w, h, rad = clip_rect
                if w > 4 and h > 4:
                    dia = max(2, int(rad * 2))
                    hrgn = gdi32.CreateRoundRectRgn(int(x), int(y), int(x + w + 1), int(y + h + 1), dia, dia)
                    bb.dwFlags = _DWM_BB_ENABLE | _DWM_BB_BLURREGION
                    bb.fEnable = True
                    bb.hRgnBlur = hrgn
                else:
                    bb.dwFlags = _DWM_BB_ENABLE
                    bb.fEnable = False
                    bb.hRgnBlur = None
            else:
                bb.dwFlags = _DWM_BB_ENABLE
                bb.fEnable = False
                bb.hRgnBlur = None
            dwmapi.DwmEnableBlurBehindWindow(wintypes.HWND(hwnd), ctypes.byref(bb))
        except Exception:
            pass
        finally:
            if hrgn:
                try:
                    gdi32.DeleteObject(hrgn)
                except Exception:
                    pass
        return

    # 2) Para ventanas rectangulares completas (ej. SettingsWindow), activar esquinas redondeadas Win11
    #    y SetWindowCompositionAttribute Acrylic.
    try:
        pref = ctypes.c_int(_DWMWCP_ROUND)
        dwmapi.DwmSetWindowAttribute(
            wintypes.HWND(hwnd),
            _DWMWA_WINDOW_CORNER_PREFERENCE,
            ctypes.byref(pref),
            ctypes.sizeof(pref),
        )
    except Exception:
        pass

    try:
        accent = _ACCENT_POLICY()
        # 4 = ACCENT_ENABLE_ACRYLICBLURBEHIND, 0 = ACCENT_DISABLED
        accent.AccentState = 4 if enable else 0
        accent.AccentFlags = 2 if enable else 0
        # ABGR: 0xDC161212 (~86% opaco en tono #121216)
        accent.GradientColor = 0xDC161212 if enable else 0
        data = _WINCOMPATTRDATA()
        data.Attribute = 19  # WCA_ACCENT_POLICY
        data.Data = ctypes.addressof(accent)
        data.SizeOfData = ctypes.sizeof(accent)
        user32.SetWindowCompositionAttribute(wintypes.HWND(hwnd), ctypes.byref(data))
    except Exception:
        pass
