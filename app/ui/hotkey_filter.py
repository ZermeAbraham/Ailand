"""Filtro nativo de eventos Windows para hotkeys globales (WM_HOTKEY) y reanudación de energía."""

from __future__ import annotations

from ctypes import wintypes

from PySide6.QtCore import QAbstractNativeEventFilter, QTimer

from app.config import (
    HOTKEY_ID_DISP_1,
    HOTKEY_ID_DISP_2,
    HOTKEY_ID_DISP_3,
    HOTKEY_ID_DISP_4,
    HOTKEY_ID_DISP_5,
    HOTKEY_ID_DISCORD_HUD,
    HOTKEY_ID_GEMINI_QUICK,
    HOTKEY_ID_HDR_TOGGLE,
    HOTKEY_ID_ORB_MODE,
    HOTKEY_ID_OTP_PASTE,
    HOTKEY_ID_PERF_OVERLAY,
    HOTKEY_ID_SCREENSHOT,
    HOTKEY_ID_UI_MODE,
)

_HOTKEY_TO_DISPLAY_SLOT: dict[int, int] = {
    HOTKEY_ID_DISP_1: 0,
    HOTKEY_ID_DISP_2: 1,
    HOTKEY_ID_DISP_3: 2,
    HOTKEY_ID_DISP_4: 3,
    HOTKEY_ID_DISP_5: 4,
}


class GlobalHotkeyFilter(QAbstractNativeEventFilter):
    """Captura WM_HOTKEY en Windows para Ailand y perfiles de monitores (Ctrl+Alt+Shift+1..5)."""

    def __init__(
        self,
        on_screenshot_hotkey,
        on_gemini_quick=None,
        on_toggle_ui_mode=None,
        on_toggle_orb=None,
        on_switch_display_profile=None,
        on_toggle_perf_overlay=None,
        on_toggle_hdr=None,
        on_power_resume=None,
        on_paste_otp=None,
        on_toggle_discord_hud=None,
    ) -> None:
        super().__init__()
        self._on_shot = on_screenshot_hotkey
        self._on_gemini_quick = on_gemini_quick
        self._on_toggle_ui_mode = on_toggle_ui_mode
        self._on_toggle_orb = on_toggle_orb
        self._on_switch_display_profile = on_switch_display_profile
        self._on_toggle_perf_overlay = on_toggle_perf_overlay
        self._on_toggle_hdr = on_toggle_hdr
        self._on_power_resume = on_power_resume
        self._on_paste_otp = on_paste_otp
        self._on_toggle_discord_hud = on_toggle_discord_hud

    def nativeEventFilter(self, eventType, message):
        if eventType in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == 0x0218 and int(msg.wParam) in (7, 18):  # WM_POWERBROADCAST (Resume)
                if self._on_power_resume is not None:
                    QTimer.singleShot(250, self._on_power_resume)
            if msg.message == 0x0312:  # WM_HOTKEY
                if msg.wParam == HOTKEY_ID_SCREENSHOT:
                    QTimer.singleShot(0, self._on_shot)
                    return True, 0
                if msg.wParam == HOTKEY_ID_GEMINI_QUICK and self._on_gemini_quick is not None:
                    QTimer.singleShot(0, self._on_gemini_quick)
                    return True, 0
                if msg.wParam == HOTKEY_ID_UI_MODE and self._on_toggle_ui_mode is not None:
                    QTimer.singleShot(0, self._on_toggle_ui_mode)
                    return True, 0
                if msg.wParam == HOTKEY_ID_ORB_MODE and self._on_toggle_orb is not None:
                    QTimer.singleShot(0, self._on_toggle_orb)
                    return True, 0
                if msg.wParam == HOTKEY_ID_PERF_OVERLAY and self._on_toggle_perf_overlay is not None:
                    QTimer.singleShot(0, self._on_toggle_perf_overlay)
                    return True, 0
                if msg.wParam == HOTKEY_ID_HDR_TOGGLE and self._on_toggle_hdr is not None:
                    QTimer.singleShot(0, lambda: self._on_toggle_hdr(None))
                    return True, 0
                if msg.wParam == HOTKEY_ID_OTP_PASTE and self._on_paste_otp is not None:
                    QTimer.singleShot(0, self._on_paste_otp)
                    return True, 0
                if msg.wParam == HOTKEY_ID_DISCORD_HUD and self._on_toggle_discord_hud is not None:
                    QTimer.singleShot(0, self._on_toggle_discord_hud)
                    return True, 0
                slot_idx = _HOTKEY_TO_DISPLAY_SLOT.get(int(msg.wParam))
                if slot_idx is not None and self._on_switch_display_profile is not None:
                    QTimer.singleShot(0, lambda idx=slot_idx: self._on_switch_display_profile(idx))
                    return True, 0
        return False, 0
