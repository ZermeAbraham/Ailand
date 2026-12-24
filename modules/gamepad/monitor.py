"""Orquestador Qt GamepadMonitor unificado (Sony HID + XInput + HID genérico + Audio BT)."""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from typing import Optional

from PySide6.QtCore import QObject, Qt, QTimer, Signal, Slot

from modules.gamepad.battery_bt import (
    _ERROR_SUCCESS,
    _XINPUT_STATE,
    _XUSER_MAX_COUNT,
    _query_bluetooth_audio_batteries,
    _query_connected_bluetooth_devices,
    _read_xinput_battery,
    _xinput_get_state,
    _xinput_set_vibration,
    is_xinput_available,
)
from modules.gamepad.controller_parser import (
    _GUIDE_DEBOUNCE_SEC,
    _UnifiedInput,
    _clamp_motor,
    _parse_xinput_state,
)
from modules.gamepad.hid_io import (
    _DeviceChangeListener,
    _GenericHidDevice,
    _SonyHidDevice,
    _discover_xinput_friendly_devices,
    _enumerate_hid_controllers,
)

log = logging.getLogger("ailand.gamepad_monitor")

ACTIVE_POLL_MS = 50
BATTERY_IDLE_POLL_MS = 2000
NO_CONTROLLER_CHECK_MS = 750
BT_AUDIO_POLL_MS = 10_000
HOTPLUG_DEBOUNCE_MS = 350
XINPUT_SCAN_INTERVAL_SEC = 0.50
HID_LIVENESS_INTERVAL_SEC = 1.50

COMBO_HOLD_MS = 500
NAV_REPEAT_DELAY_MS = 380
NAV_REPEAT_INTERVAL_MS = 140


@dataclass
class _NavState:
    combo_hold_start: Optional[float] = None
    combo_latched: bool = False
    prev_confirm: bool = False
    prev_back: bool = False
    prev_tab_prev: bool = False
    prev_tab_next: bool = False
    prev_guide: bool = False
    active_dir: Optional[str] = None
    dir_next_repeat: float = 0.0
    suppress_nav_until_release: bool = False


class GamepadMonitor(QObject):
    """Monitor unificado Sony HID (DualSense/DS4) + XInput (4 slots) + HID genérico + Audio BT."""

    combo_triggered = Signal()
    dpad_action = Signal(str)
    right_stick_scroll = Signal(float, float)
    batteries_updated = Signal(dict)
    controller_changed = Signal(str)
    controller_event = Signal(str, str, int)  # ("connected"|"disconnected", display_name, total_count)
    bluetooth_device_changed = Signal(bool, dict)
    _async_audio_ready = Signal(object)

    @staticmethod
    def is_standard_gamepad_caps(usage_page: int, usage: int) -> bool:
        """Filtra HID estándar de gamepad/joystick (evita nodos de espera/control de consumo)."""
        return int(usage_page) == 0x01 and int(usage) in (0x04, 0x05)

    def __init__(
        self,
        active_poll_ms: int = ACTIVE_POLL_MS,
        idle_battery_poll_ms: int = BATTERY_IDLE_POLL_MS,
        no_controller_check_ms: int = NO_CONTROLLER_CHECK_MS,
        bt_audio_poll_ms: int = BT_AUDIO_POLL_MS,
        combo_hold_ms: int = COMBO_HOLD_MS,
        parent: Optional[QObject] = None,
    ) -> None:
        super().__init__(parent)
        self._active_poll_ms = max(16, int(active_poll_ms))
        self._idle_battery_poll_ms = max(250, int(idle_battery_poll_ms))
        self._no_controller_check_ms = max(250, int(no_controller_check_ms))
        self._bt_audio_poll_ms = max(5000, int(bt_audio_poll_ms))
        self._combo_hold_sec = max(0.1, combo_hold_ms / 1000.0)
        self._nav_repeat_delay_sec = NAV_REPEAT_DELAY_MS / 1000.0
        self._nav_repeat_interval_sec = NAV_REPEAT_INTERVAL_MS / 1000.0

        self._navigation_mode = False
        self._idle_mode = False
        self._haptics_enabled = True
        self._haptic_seq_id = 0
        self._sony_devices: dict[str, _SonyHidDevice] = {}
        self._generic_hid_devices: dict[str, _GenericHidDevice] = {}
        self._xinput_slots: dict[int, dict[str, object]] = {}
        self._nav_states: dict[str, _NavState] = {}
        self._controller_batteries: dict[str, dict[str, object]] = {}
        self._primary_controller_key: Optional[str] = None

        self._active_label = ""
        self._active_controller_snapshot: dict[str, str] = {}
        self._last_audio_battery: Optional[dict[str, object]] = None
        self._bt_devices_by_key: dict[str, dict[str, object]] = {}
        self._bt_baseline_ready = False
        self._last_xinput_bat_read = 0.0
        self._last_xinput_scan_mono = 0.0
        self._last_hid_liveness_mono = 0.0
        self._last_guide_trigger_mono = 0.0

        self._audio_lock = threading.Lock()
        self._audio_query_running = False

        self._hotplug_listener = _DeviceChangeListener(
            self._on_win32_device_change,
            on_guide_pressed=self._on_raw_guide_pressed,
        )
        self._hotplug_debounce = QTimer(self)
        self._hotplug_debounce.setSingleShot(True)
        self._hotplug_debounce.setInterval(HOTPLUG_DEBOUNCE_MS)
        self._hotplug_debounce.timeout.connect(self._handle_hotplug_event)

        self._poll_timer = QTimer(self)
        self._poll_timer.timeout.connect(self._on_poll_tick)

        self._bt_audio_timer = QTimer(self)
        self._bt_audio_timer.setTimerType(Qt.TimerType.VeryCoarseTimer)
        self._bt_audio_timer.setInterval(self._bt_audio_poll_ms)
        self._bt_audio_timer.timeout.connect(self.request_audio_battery_async)

        self._async_audio_ready.connect(
            self._on_audio_battery_result,
            Qt.ConnectionType.QueuedConnection,
        )

    @property
    def is_running(self) -> bool:
        return self._poll_timer.isActive()

    @property
    def navigation_mode(self) -> bool:
        return self._navigation_mode

    @property
    def idle_mode(self) -> bool:
        return self._idle_mode

    @property
    def active_controller_name(self) -> str:
        return self._active_label

    @property
    def connected_controllers(self) -> list[str]:
        names: list[str] = [dev.display_name for dev in self._sony_devices.values()]
        for slot in sorted(self._xinput_slots.keys()):
            info = self._xinput_slots[slot]
            names.append(str(info.get("display_name") or f"XInput #{slot + 1}"))
        names.extend(dev.display_name for dev in self._generic_hid_devices.values())
        return names

    @property
    def connected_bluetooth_devices(self) -> list[dict[str, object]]:
        return [dict(v) for v in self._bt_devices_by_key.values()]

    @property
    def current_poll_interval_ms(self) -> int:
        return self._poll_timer.interval()

    @property
    def bt_audio_poll_interval_ms(self) -> int:
        return self._bt_audio_timer.interval()

    @property
    def hotplug_active(self) -> bool:
        return self._hotplug_listener.active

    @Slot()
    def start(self) -> bool:
        """Inicia WM_DEVICECHANGE, escaneo inicial y temporizadores adaptativos."""
        if not self._hotplug_listener.start():
            log.warning("No se pudo registrar WM_DEVICECHANGE; se usará verificación periódica.")

        self._rescan_controllers()
        self._bt_audio_timer.start(self._bt_audio_poll_ms)
        self.request_audio_battery_async()
        self._update_poll_timer()
        return True

    @Slot()
    def stop(self) -> None:
        """Cierra handles HID, ventana WM_DEVICECHANGE y temporizadores."""
        self._haptic_seq_id += 1
        self.set_rumble(0.0, 0.0)
        self._poll_timer.stop()
        self._bt_audio_timer.stop()
        self._hotplug_debounce.stop()
        self._close_all_sony_devices()
        self._close_all_generic_devices()
        self._xinput_slots.clear()
        self._active_label = ""
        self._active_controller_snapshot.clear()
        self._nav_states.clear()
        self._controller_batteries.clear()
        self._bt_devices_by_key.clear()
        self._bt_baseline_ready = False
        self._primary_controller_key = None
        self._last_guide_trigger_mono = 0.0
        self._hotplug_listener.stop()

    @property
    def haptics_enabled(self) -> bool:
        return self._haptics_enabled

    def set_haptics_enabled(self, enabled: bool) -> None:
        self._haptics_enabled = bool(enabled)
        if not self._haptics_enabled:
            self._haptic_seq_id += 1
            self.set_rumble(0.0, 0.0)

    def set_rumble(self, left: float, right: float) -> None:
        """Aplica vibración directa (0.0..1.0) a todos los controles XInput y Sony HID activos."""
        lv = _clamp_motor(left)
        rv = _clamp_motor(right)
        for slot in list(self._xinput_slots.keys()):
            _xinput_set_vibration(slot, lv, rv)
        for dev in list(self._sony_devices.values()):
            dev.set_vibration(lv, rv)

    def trigger_haptic(self, pattern: str = "nav") -> None:
        """Dispara pulsos hápticos breves (0% CPU en reposo) sin bloquear la interfaz."""
        if not self._haptics_enabled or not self._has_active_controller():
            return
        pat = (pattern or "nav").strip().lower()
        steps_map: dict[str, tuple[tuple[int, float, float], ...]] = {
            "open": (
                (0, 0.44, 0.60),
                (55, 0.0, 0.0),
                (80, 0.18, 0.32),
                (120, 0.0, 0.0),
            ),
            "close": ((0, 0.22, 0.14), (40, 0.0, 0.0)),
            "nav": ((0, 0.0, 0.24), (22, 0.0, 0.0)),
            "tab": ((0, 0.14, 0.36), (32, 0.0, 0.0)),
            "confirm": ((0, 0.32, 0.48), (48, 0.0, 0.0)),
            "toggle": ((0, 0.26, 0.54), (42, 0.0, 0.0)),
            "alert": (
                (0, 0.45, 0.45),
                (55, 0.0, 0.0),
                (105, 0.45, 0.45),
                (160, 0.0, 0.0),
            ),
        }
        steps = steps_map.get(pat, steps_map["nav"])
        self._haptic_seq_id += 1
        seq_id = self._haptic_seq_id
        for delay_ms, l_val, r_val in steps:
            if delay_ms <= 0:
                self.set_rumble(l_val, r_val)
            else:
                QTimer.singleShot(
                    delay_ms,
                    self,
                    lambda sid=seq_id, lv=l_val, rv=r_val: (
                        self.set_rumble(lv, rv) if sid == self._haptic_seq_id else None
                    ),
                )

    def _on_raw_guide_pressed(self) -> None:
        now = time.monotonic()
        if (now - self._last_guide_trigger_mono) < _GUIDE_DEBOUNCE_SEC:
            return
        self._last_guide_trigger_mono = now
        try:
            QTimer.singleShot(0, self, self.combo_triggered.emit)
        except RuntimeError:
            pass

    @Slot(bool)
    def set_navigation_mode(self, enabled: bool) -> None:
        """Habilita o deshabilita dpad_action (solo activo con la isla expandida)."""
        enabled_bool = bool(enabled)
        if self._navigation_mode == enabled_bool:
            return
        self._navigation_mode = enabled_bool
        for st in self._nav_states.values():
            st.active_dir = None
            st.dir_next_repeat = 0.0
            st.prev_confirm = False
            st.prev_back = False
            st.prev_tab_prev = False
            st.prev_tab_next = False
            st.suppress_nav_until_release = enabled_bool

    @Slot(bool)
    def set_idle_mode(self, enabled: bool) -> None:
        """Alterna entre sondeo activo (50 ms) y reposo solo-batería (2000 ms)."""
        enabled_bool = bool(enabled)
        if self._idle_mode == enabled_bool:
            return
        self._idle_mode = enabled_bool
        self._update_poll_timer()

    @Slot()
    def get_batteries(self) -> dict[str, object]:
        """Consulta inmediata de controles activos + audífonos Bluetooth y emite baterías."""
        self._refresh_controller_batteries_sync()
        audio_list = _query_bluetooth_audio_batteries()
        self._last_audio_battery = audio_list[0] if audio_list else None
        payload = self._build_batteries_payload()
        self.batteries_updated.emit(payload)
        return payload

    @Slot()
    def request_audio_battery_async(self) -> None:
        """Consulta PnP de batería de audífonos Bluetooth en hilo secundario."""
        with self._audio_lock:
            if self._audio_query_running:
                return
            self._audio_query_running = True

        def _worker() -> None:
            try:
                audio_list = _query_bluetooth_audio_batteries()
                bt_devices = _query_connected_bluetooth_devices()
                primary = audio_list[0] if audio_list else None
                try:
                    self._async_audio_ready.emit((primary, bt_devices))
                except RuntimeError:
                    pass
            finally:
                with self._audio_lock:
                    self._audio_query_running = False

        threading.Thread(target=_worker, name="ailand-bt-audio-pnp", daemon=True).start()

    def _on_win32_device_change(self) -> None:
        try:
            QTimer.singleShot(0, self, self._hotplug_debounce.start)
        except Exception:
            pass

    @Slot()
    def _handle_hotplug_event(self) -> None:
        self._rescan_controllers()
        self.request_audio_battery_async()
        self._update_poll_timer()

    def _close_all_sony_devices(self) -> None:
        for dev in self._sony_devices.values():
            dev.close()
        self._sony_devices.clear()

    def _close_all_generic_devices(self) -> None:
        for dev in self._generic_hid_devices.values():
            dev.close()
        self._generic_hid_devices.clear()

    def _remove_sony_device(self, key: str) -> None:
        dev = self._sony_devices.pop(key, None)
        if dev is not None:
            dev.close()
        self._nav_states.pop(key, None)
        self._controller_batteries.pop(key, None)
        if self._primary_controller_key == key:
            self._primary_controller_key = None

    def _remove_generic_device(self, key: str) -> None:
        dev = self._generic_hid_devices.pop(key, None)
        if dev is not None:
            dev.close()
        self._nav_states.pop(key, None)
        self._controller_batteries.pop(key, None)
        if self._primary_controller_key == key:
            self._primary_controller_key = None

    def _remove_xinput_slot(self, slot: int) -> None:
        x_key = f"xinput_{slot}"
        self._xinput_slots.pop(slot, None)
        self._nav_states.pop(x_key, None)
        self._controller_batteries.pop(x_key, None)
        if self._primary_controller_key == x_key:
            self._primary_controller_key = None

    def _has_active_controller(self) -> bool:
        return bool(self._sony_devices or self._xinput_slots or self._generic_hid_devices)

    def _pick_primary_key(self) -> Optional[str]:
        active_keys: list[str] = (
            list(self._sony_devices.keys())
            + [f"xinput_{s}" for s in sorted(self._xinput_slots.keys())]
            + list(self._generic_hid_devices.keys())
        )
        if self._primary_controller_key in active_keys:
            return self._primary_controller_key
        for key, dev in self._sony_devices.items():
            if dev.family == "dualsense":
                return key
        return active_keys[0] if active_keys else None

    def _current_controller_map(self) -> dict[str, str]:
        cmap: dict[str, str] = {}
        for key, dev in self._sony_devices.items():
            cmap[key] = dev.display_name
        for slot in sorted(self._xinput_slots.keys()):
            info = self._xinput_slots[slot]
            cmap[f"xinput_{slot}"] = str(info.get("display_name") or f"XInput #{slot + 1}")
        for key, dev in self._generic_hid_devices.items():
            cmap[key] = dev.display_name
        return cmap

    def _rescan_controllers(self) -> None:
        """Sincroniza simultáneamente controles Sony HID, los 4 slots XInput y HID genéricos."""
        prev_map = dict(self._active_controller_snapshot)
        prev_label = self._active_label

        alive_sony_keys = {k for k, d in self._sony_devices.items() if d.is_alive()}
        alive_gen_keys = {k for k, d in self._generic_hid_devices.items() if d.is_alive()}
        present_sony, new_sony, present_gen, new_gen = _enumerate_hid_controllers(
            alive_sony_keys, alive_gen_keys
        )

        for key in list(self._sony_devices.keys()):
            if key not in present_sony:
                self._remove_sony_device(key)
        for dev in new_sony:
            self._sony_devices[dev.key] = dev
            self._nav_states[dev.key] = _NavState(
                suppress_nav_until_release=self._navigation_mode
            )

        for key in list(self._generic_hid_devices.keys()):
            if key not in present_gen:
                self._remove_generic_device(key)
        for dev in new_gen:
            self._generic_hid_devices[dev.key] = dev
            self._nav_states[dev.key] = _NavState(
                suppress_nav_until_release=self._navigation_mode
            )

        active_x_slots: list[int] = []
        if is_xinput_available():
            st = _XINPUT_STATE()
            for slot in range(_XUSER_MAX_COUNT):
                if _xinput_get_state(slot, st) == _ERROR_SUCCESS:
                    active_x_slots.append(slot)

        for old_slot in list(self._xinput_slots.keys()):
            if old_slot not in active_x_slots:
                self._remove_xinput_slot(old_slot)

        if active_x_slots:
            friendly_list = _discover_xinput_friendly_devices()
            for idx_s, slot in enumerate(active_x_slots):
                x_key = f"xinput_{slot}"
                existing = self._xinput_slots.get(slot)
                if existing is None:
                    if idx_s < len(friendly_list):
                        short_name, transport = friendly_list[idx_s]
                    elif len(friendly_list) == 1:
                        short_name, transport = friendly_list[0]
                    else:
                        short_name, transport = (f"XInput #{slot + 1}", "XInput")
                    display_name = (
                        f"{short_name} ({transport})" if short_name != f"XInput #{slot + 1}" else short_name
                    )
                    self._xinput_slots[slot] = {
                        "key": x_key,
                        "slot": slot,
                        "name": short_name,
                        "transport": transport,
                        "display_name": display_name,
                    }
                    self._nav_states.setdefault(
                        x_key,
                        _NavState(suppress_nav_until_release=self._navigation_mode),
                    )

        self._primary_controller_key = self._pick_primary_key()
        new_map = self._current_controller_map()
        new_label = " + ".join(new_map.values())
        self._active_controller_snapshot = new_map
        self._active_label = new_label

        if not new_map:
            self._nav_states.clear()
            self._controller_batteries.clear()

        if new_map != prev_map:
            self._refresh_controller_batteries_sync()
            total = len(new_map)
            for k, disp in new_map.items():
                if k not in prev_map:
                    self.controller_event.emit("connected", disp, total)
            for k, disp in prev_map.items():
                if k not in new_map:
                    self.controller_event.emit("disconnected", disp, total)
            if prev_label != new_label:
                self.controller_changed.emit(new_label)
            self.batteries_updated.emit(self._build_batteries_payload())
        elif prev_label != new_label:
            self.controller_changed.emit(new_label)

    def _target_poll_interval_ms(self) -> int:
        if not self._has_active_controller():
            return self._no_controller_check_ms
        if self._idle_mode:
            return self._idle_battery_poll_ms
        return self._active_poll_ms

    def _update_poll_timer(self) -> None:
        target_ms = self._target_poll_interval_ms()
        timer_type = (
            Qt.TimerType.PreciseTimer
            if target_ms <= self._active_poll_ms
            else Qt.TimerType.CoarseTimer
        )
        self._poll_timer.setTimerType(timer_type)
        if not self._poll_timer.isActive() or self._poll_timer.interval() != target_ms:
            self._poll_timer.start(target_ms)

    @Slot()
    def _on_poll_tick(self) -> None:
        now = time.monotonic()
        needs_rescan = False

        if self._sony_devices:
            for key, dev in list(self._sony_devices.items()):
                inp = dev.poll_input(wait_ms=0)
                if dev.disconnected:
                    needs_rescan = True
                    continue
                if inp is not None:
                    self._process_unified_input(
                        key=key,
                        inp=inp,
                        controller_name=dev.short_name,
                        transport=dev.transport,
                        now=now,
                    )

        if self._generic_hid_devices:
            for key, dev in list(self._generic_hid_devices.items()):
                inp = dev.poll_input(wait_ms=0)
                if dev.disconnected:
                    needs_rescan = True
                    continue
                if inp is not None:
                    self._process_unified_input(
                        key=key,
                        inp=inp,
                        controller_name=dev.short_name,
                        transport=dev.transport,
                        now=now,
                    )

        if self._xinput_slots:
            read_bat_now = (now - self._last_xinput_bat_read) >= 2.0
            if read_bat_now:
                self._last_xinput_bat_read = now
            for slot, info in list(self._xinput_slots.items()):
                state = _XINPUT_STATE()
                if _xinput_get_state(slot, state) != _ERROR_SUCCESS:
                    needs_rescan = True
                    continue
                x_key = str(info["key"])
                short_name = str(info["name"])
                transport = str(info["transport"])
                prev_x_bat = self._controller_batteries.get(x_key)
                bat_pct: Optional[int] = (
                    int(prev_x_bat["percent"])
                    if prev_x_bat and prev_x_bat.get("percent") is not None
                    else None
                )
                bat_chg = bool(prev_x_bat and prev_x_bat.get("charging"))
                if read_bat_now:
                    bat_pct, bat_chg = _read_xinput_battery(slot)
                inp = _parse_xinput_state(state.Gamepad, bat_pct, bat_chg)
                self._process_unified_input(
                    key=x_key,
                    inp=inp,
                    controller_name=short_name,
                    transport=transport,
                    now=now,
                )

        if not needs_rescan and is_xinput_available() and (now - self._last_xinput_scan_mono) >= XINPUT_SCAN_INTERVAL_SEC:
            self._last_xinput_scan_mono = now
            st = _XINPUT_STATE()
            for slot in range(_XUSER_MAX_COUNT):
                is_up = _xinput_get_state(slot, st) == _ERROR_SUCCESS
                if is_up != (slot in self._xinput_slots):
                    needs_rescan = True
                    break

        if not needs_rescan and (self._sony_devices or self._generic_hid_devices):
            if (now - self._last_hid_liveness_mono) >= HID_LIVENESS_INTERVAL_SEC:
                self._last_hid_liveness_mono = now
                for dev in list(self._sony_devices.values()) + list(self._generic_hid_devices.values()):
                    if not dev.is_alive():
                        needs_rescan = True
                        break

        if not self._has_active_controller() and not self._hotplug_listener.active:
            needs_rescan = True

        if needs_rescan:
            self._rescan_controllers()
            self._update_poll_timer()

    def _process_unified_input(
        self,
        key: str,
        inp: _UnifiedInput,
        controller_name: str,
        transport: str,
        now: float,
    ) -> None:
        if inp.battery_percent is not None:
            new_bat = {
                "name": controller_name,
                "percent": inp.battery_percent,
                "charging": bool(inp.battery_charging),
                "transport": transport,
            }
            if self._controller_batteries.get(key) != new_bat:
                self._controller_batteries[key] = new_bat
                self.batteries_updated.emit(self._build_batteries_payload())

        if (
            inp.direction is not None
            or inp.confirm
            or inp.back
            or inp.tab_prev
            or inp.tab_next
            or inp.combo_held
        ):
            self._primary_controller_key = key

        st = self._nav_states.setdefault(key, _NavState())
        if inp.guide_pressed and not st.prev_guide:
            if (now - self._last_guide_trigger_mono) >= _GUIDE_DEBOUNCE_SEC:
                self._last_guide_trigger_mono = now
                st.suppress_nav_until_release = True
                self.combo_triggered.emit()
        st.prev_guide = inp.guide_pressed

        if inp.combo_held:
            if st.combo_hold_start is None:
                st.combo_hold_start = now
            elif not st.combo_latched and (now - st.combo_hold_start) >= self._combo_hold_sec:
                st.combo_latched = True
                self.combo_triggered.emit()
        else:
            st.combo_hold_start = None
            st.combo_latched = False

        if not self._navigation_mode:
            st.active_dir = None
            st.dir_next_repeat = 0.0
            st.prev_confirm = False
            st.prev_back = False
            st.prev_tab_prev = False
            st.prev_tab_next = False
            return

        if st.suppress_nav_until_release:
            if (
                inp.direction is None
                and not inp.confirm
                and not inp.back
                and not inp.tab_prev
                and not inp.tab_next
                and not inp.combo_held
            ):
                st.suppress_nav_until_release = False
            st.prev_confirm = inp.confirm
            st.prev_back = inp.back
            st.prev_tab_prev = inp.tab_prev
            st.prev_tab_next = inp.tab_next
            return

        if inp.combo_held:
            st.active_dir = None
            st.dir_next_repeat = 0.0
            st.prev_confirm = inp.confirm
            st.prev_back = inp.back
            st.prev_tab_prev = inp.tab_prev
            st.prev_tab_next = inp.tab_next
            return

        if inp.direction is None:
            st.active_dir = None
            st.dir_next_repeat = 0.0
        elif inp.direction != st.active_dir:
            st.active_dir = inp.direction
            st.dir_next_repeat = now + self._nav_repeat_delay_sec
            self.dpad_action.emit(inp.direction)
        elif now >= st.dir_next_repeat:
            st.dir_next_repeat = now + self._nav_repeat_interval_sec
            self.dpad_action.emit(inp.direction)

        if abs(inp.rstick_x) > 0.25 or abs(inp.rstick_y) > 0.25:
            self.right_stick_scroll.emit(float(inp.rstick_x), float(inp.rstick_y))

        if inp.tab_prev and not st.prev_tab_prev:
            self.dpad_action.emit("tab_prev")
        if inp.tab_next and not st.prev_tab_next:
            self.dpad_action.emit("tab_next")
        if inp.confirm and not st.prev_confirm:
            self.dpad_action.emit("confirm")
        if inp.back and not st.prev_back:
            self.dpad_action.emit("back")

        st.prev_confirm = inp.confirm
        st.prev_back = inp.back
        st.prev_tab_prev = inp.tab_prev
        st.prev_tab_next = inp.tab_next

    def _refresh_controller_batteries_sync(self) -> None:
        active_keys: set[str] = set()

        for key, dev in list(self._sony_devices.items()):
            active_keys.add(key)
            wait_ms = 0 if dev.last_input is not None else 60
            inp = dev.poll_input(wait_ms=wait_ms)
            if inp is not None and inp.battery_percent is not None:
                self._controller_batteries[key] = {
                    "name": dev.short_name,
                    "percent": inp.battery_percent,
                    "charging": bool(inp.battery_charging),
                    "transport": dev.transport,
                }
            elif key not in self._controller_batteries:
                self._controller_batteries[key] = {
                    "name": dev.short_name,
                    "percent": None,
                    "charging": False,
                    "transport": dev.transport,
                }

        for slot, info in list(self._xinput_slots.items()):
            x_key = str(info["key"])
            active_keys.add(x_key)
            pct, chg = _read_xinput_battery(slot)
            self._controller_batteries[x_key] = {
                "name": str(info["name"]),
                "percent": pct,
                "charging": chg,
                "transport": str(info["transport"]),
            }

        for key, dev in list(self._generic_hid_devices.items()):
            active_keys.add(key)
            if key not in self._controller_batteries:
                self._controller_batteries[key] = {
                    "name": dev.short_name,
                    "percent": None,
                    "charging": False,
                    "transport": dev.transport,
                }

        for k in list(self._controller_batteries.keys()):
            if k not in active_keys:
                self._controller_batteries.pop(k, None)

    @Slot(object)
    def _on_audio_battery_result(self, result: object) -> None:
        if isinstance(result, tuple) and len(result) == 2:
            audio_info, bt_devices = result
        else:
            audio_info, bt_devices = result, None

        parsed = dict(audio_info) if isinstance(audio_info, dict) else None
        changed = parsed != self._last_audio_battery
        self._last_audio_battery = parsed

        if isinstance(bt_devices, list):
            new_map = {str(d["key"]): dict(d) for d in bt_devices if isinstance(d, dict) and d.get("key")}
            if new_map != self._bt_devices_by_key:
                changed = True
            if self._bt_baseline_ready:
                for k, dev in new_map.items():
                    if k not in self._bt_devices_by_key:
                        self.bluetooth_device_changed.emit(True, dict(dev))
                for k, old_dev in self._bt_devices_by_key.items():
                    if k not in new_map:
                        self.bluetooth_device_changed.emit(False, dict(old_dev))
            self._bt_devices_by_key = new_map
            self._bt_baseline_ready = True

        if changed:
            self.batteries_updated.emit(self._build_batteries_payload())

    def _build_batteries_payload(self) -> dict[str, object]:
        controllers_list: list[dict[str, object]] = []
        by_key: dict[str, dict[str, object]] = {}

        for key, dev in self._sony_devices.items():
            cached = self._controller_batteries.get(key) or {}
            entry = {
                "key": key,
                "name": dev.short_name,
                "percent": cached.get("percent"),
                "charging": bool(cached.get("charging", False)),
                "transport": dev.transport,
            }
            controllers_list.append(entry)
            by_key[key] = entry

        for slot in sorted(self._xinput_slots.keys()):
            info = self._xinput_slots[slot]
            x_key = str(info["key"])
            cached = self._controller_batteries.get(x_key) or {}
            entry = {
                "key": x_key,
                "name": str(info["name"]),
                "percent": cached.get("percent"),
                "charging": bool(cached.get("charging", False)),
                "transport": str(info["transport"]),
            }
            controllers_list.append(entry)
            by_key[x_key] = entry

        for key, dev in self._generic_hid_devices.items():
            cached = self._controller_batteries.get(key) or {}
            entry = {
                "key": key,
                "name": dev.short_name,
                "percent": cached.get("percent"),
                "charging": bool(cached.get("charging", False)),
                "transport": dev.transport,
            }
            controllers_list.append(entry)
            by_key[key] = entry

        primary: Optional[dict[str, object]] = None
        if self._primary_controller_key and self._primary_controller_key in by_key:
            p = by_key[self._primary_controller_key]
            primary = {
                "name": p["name"],
                "percent": p["percent"],
                "charging": p["charging"],
                "transport": p["transport"],
            }
        elif controllers_list:
            p = controllers_list[0]
            primary = {
                "name": p["name"],
                "percent": p["percent"],
                "charging": p["charging"],
                "transport": p["transport"],
            }

        return {
            "controller": primary,
            "controllers": controllers_list,
            "audio": dict(self._last_audio_battery) if self._last_audio_battery else None,
            "bluetooth_devices": self.connected_bluetooth_devices,
        }
