"""Fachada compatible de monitoreo de controles respaldada por modules/gamepad/."""

from __future__ import annotations

import logging
import signal
import sys

from PySide6.QtCore import QCoreApplication, QTimer

from modules.gamepad.battery_bt import (
    _bt_path_is_disconnected as _bt_path_is_disconnected,
    _clean_audio_device_name as _clean_audio_device_name,
    _connected_bt_macs_map as _connected_bt_macs_map,
    _find_xinput_slot as _find_xinput_slot,
    _query_bluetooth_audio_batteries as _query_bluetooth_audio_batteries,
    _query_connected_bluetooth_devices as _query_connected_bluetooth_devices,
    _read_xinput_battery as _read_xinput_battery,
    _xinput_get_state as _xinput_get_state,
    _xinput_set_vibration as _xinput_set_vibration,
    is_xinput_available as is_xinput_available,
)
from modules.gamepad.controller_parser import (
    DUALSENSE_STICK_THRESHOLD as DUALSENSE_STICK_THRESHOLD,
    XINPUT_STICK_THRESHOLD as XINPUT_STICK_THRESHOLD,
    _GUIDE_DEBOUNCE_SEC as _GUIDE_DEBOUNCE_SEC,
    _XINPUT_GAMEPAD as _XINPUT_GAMEPAD,
    _XINPUT_GAMEPAD_GUIDE as _XINPUT_GAMEPAD_GUIDE,
    _UnifiedInput as _UnifiedInput,
    _clamp_motor as _clamp_motor,
    _decode_dualsense_battery as _decode_dualsense_battery,
    _decode_dualshock4_battery as _decode_dualshock4_battery,
    _decode_sony_stick_and_buttons as _decode_sony_stick_and_buttons,
    _hat_to_direction as _hat_to_direction,
    _normalize_byte_axis as _normalize_byte_axis,
    _parse_xinput_state as _parse_xinput_state,
    build_dualshock4_rumble_report as build_dualshock4_rumble_report,
    build_dualsense_rumble_report as build_dualsense_rumble_report,
    is_raw_consumer_home_report as is_raw_consumer_home_report,
    parse_dualshock4_report as parse_dualshock4_report,
    parse_dualsense_report as parse_dualsense_report,
    parse_generic_hid_report as parse_generic_hid_report,
)
from modules.gamepad.hid_io import (
    DUALSENSE_PIDS as DUALSENSE_PIDS,
    GAMESIR_DONGLE_PIDS as GAMESIR_DONGLE_PIDS,
    GAMESIR_VID as GAMESIR_VID,
    SONY_HID_PIDS as SONY_HID_PIDS,
    SONY_VID as SONY_VID,
    XINPUT_FRIENDLY_BY_VID_PID as XINPUT_FRIENDLY_BY_VID_PID,
    _DeviceChangeListener as _DeviceChangeListener,
    _GenericHidDevice as _GenericHidDevice,
    _SonyHidDevice as _SonyHidDevice,
    _discover_xinput_friendly_devices as _discover_xinput_friendly_devices,
    _enumerate_hid_controllers as _enumerate_hid_controllers,
    _enumerate_sony_hid_devices as _enumerate_sony_hid_devices,
    _read_hid_product_name as _read_hid_product_name,
)
from modules.gamepad.monitor import (
    ACTIVE_POLL_MS as ACTIVE_POLL_MS,
    BATTERY_IDLE_POLL_MS as BATTERY_IDLE_POLL_MS,
    BT_AUDIO_POLL_MS as BT_AUDIO_POLL_MS,
    COMBO_HOLD_MS as COMBO_HOLD_MS,
    HID_LIVENESS_INTERVAL_SEC as HID_LIVENESS_INTERVAL_SEC,
    HOTPLUG_DEBOUNCE_MS as HOTPLUG_DEBOUNCE_MS,
    NAV_REPEAT_DELAY_MS as NAV_REPEAT_DELAY_MS,
    NAV_REPEAT_INTERVAL_MS as NAV_REPEAT_INTERVAL_MS,
    NO_CONTROLLER_CHECK_MS as NO_CONTROLLER_CHECK_MS,
    XINPUT_SCAN_INTERVAL_SEC as XINPUT_SCAN_INTERVAL_SEC,
    GamepadMonitor as GamepadMonitor,
    _NavState as _NavState,
)


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    app = QCoreApplication(sys.argv)
    monitor = GamepadMonitor()

    def _on_controller_changed(label: str) -> None:
        if label:
            print(
                f"[SIGNAL controller_changed] Conectado(s): {label} "
                f"(sondeo={monitor.current_poll_interval_ms} ms)"
            )
        else:
            print(
                f"[SIGNAL controller_changed] Sin control activo "
                f"(sondeo={monitor.current_poll_interval_ms} ms)"
            )

    def _on_combo() -> None:
        new_mode = not monitor.navigation_mode
        monitor.set_navigation_mode(new_mode)
        print(
            f"[SIGNAL combo_triggered] Isla {'EXPANDIDA (navegación ON)' if new_mode else 'CONTRAÍDA (navegación OFF)'}"
        )

    def _on_dpad(action: str) -> None:
        print(f"[SIGNAL dpad_action] '{action}'")

    def _on_batteries(payload: dict) -> None:
        ctrls = payload.get("controllers") or (
            [payload["controller"]] if payload.get("controller") else []
        )
        audio = payload.get("audio")
        if ctrls:
            ctrl_parts = []
            for c in ctrls:
                pct = f"{c['percent']}%" if c.get("percent") is not None else "N/D"
                tr = f" {c['transport']}" if c.get("transport") else ""
                ctrl_parts.append(f"{c['name']}{tr}: {pct} (cargando={c.get('charging', False)})")
            ctrl_txt = " | ".join(ctrl_parts)
        else:
            ctrl_txt = "ninguno"
        audio_txt = f"{audio['name']} -> {audio['percent']}%" if audio else "ninguno"
        print(f"[SIGNAL batteries_updated] Controles: [{ctrl_txt}] | Audífonos BT: {audio_txt}")

    monitor.controller_changed.connect(_on_controller_changed)
    monitor.combo_triggered.connect(_on_combo)
    monitor.dpad_action.connect(_on_dpad)
    monitor.batteries_updated.connect(_on_batteries)
    app.aboutToQuit.connect(monitor.stop)

    signal.signal(signal.SIGINT, lambda *_: app.quit())
    sig_pump = QTimer()
    sig_pump.setInterval(250)
    sig_pump.timeout.connect(lambda: None)
    sig_pump.start()

    monitor.start()
    print("=== Ailand GamepadMonitor (Módulo 2: DualSense/DS4 HID + XInput + Audio BT) ===")
    print(f"Controles detectados: {monitor.active_controller_name or 'Ninguno'}")
    print(
        f"WM_DEVICECHANGE activo: {monitor.hotplug_active} | "
        f"Sondeo control: {monitor.current_poll_interval_ms} ms | "
        f"Audio BT: {monitor.bt_audio_poll_interval_ms} ms"
    )
    monitor.get_batteries()
    print("Mantén Create/Share + Options (o botón PS) 500 ms para abrir/cerrar navegación.")
    print("Con navegación abierta, prueba D-Pad / Stick / Cruz(A) / Círculo(B). Ctrl+C para salir.")

    sys.exit(app.exec())
