"""Medidor de espectro y pico de audio del sistema vía WASAPI Loopback + FFT pura en Python (0 dependencias)."""

from __future__ import annotations

import ctypes
import math
import struct
import time
import uuid
from ctypes import POINTER, Structure, byref, c_float, c_int64, c_long, c_uint32, c_ulong, c_void_p, wintypes
from typing import Optional


class _GUID(Structure):
    _fields_ = [
        ("Data1", c_ulong),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def from_str(cls, s: str) -> "_GUID":
        return cls.from_buffer_copy(uuid.UUID(s).bytes_le)


class _WAVEFORMATEX(Structure):
    _fields_ = [
        ("wFormatTag", wintypes.WORD),
        ("nChannels", wintypes.WORD),
        ("nSamplesPerSec", wintypes.DWORD),
        ("nAvgBytesPerSec", wintypes.DWORD),
        ("nBlockAlign", wintypes.WORD),
        ("wBitsPerSample", wintypes.WORD),
        ("cbSize", wintypes.WORD),
    ]


class _WAVEFORMATEXTENSIBLE(Structure):
    _fields_ = [
        ("Format", _WAVEFORMATEX),
        ("wValidBitsPerSample", wintypes.WORD),
        ("dwChannelMask", wintypes.DWORD),
        ("SubFormat", _GUID),
    ]


_CLSID_MMDeviceEnumerator = _GUID.from_str("{BCDE0395-E52F-467C-8E3D-C4579291692E}")
_IID_IMMDeviceEnumerator = _GUID.from_str("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
_IID_IAudioMeterInformation = _GUID.from_str("{C02216F6-8C67-4B5B-9D00-D008E73E0064}")
_IID_IAudioClient = _GUID.from_str("{1CB9AD4C-DBFA-4c32-B178-C2F568A703B2}")
_IID_IAudioCaptureClient = _GUID.from_str("{C8ADBD64-E71E-48a0-A4DE-185C395CD317}")
_KSDATAFORMAT_SUBTYPE_IEEE_FLOAT = _GUID.from_str("{00000003-0000-0010-8000-00aa00389b71}")

_COINIT_APARTMENTTHREADED = 0x2
_CLSCTX_ALL = 23
_AUDCLNT_SHAREMODE_SHARED = 0
_AUDCLNT_STREAMFLAGS_LOOPBACK = 0x00020000
_AUDCLNT_BUFFERFLAGS_SILENT = 0x2
_WAVE_FORMAT_PCM = 1
_WAVE_FORMAT_IEEE_FLOAT = 3
_WAVE_FORMAT_EXTENSIBLE = 0xFFFE

_FFT_N = 256
_TARGET_SAMPLE_RATE = 16000
_NUM_BANDS = 8
_HANN_WIN = [0.5 * (1.0 - math.cos(2.0 * math.pi * i / (_FFT_N - 1))) for i in range(_FFT_N)]
_BIT_REV = [int(f"{i:08b}"[::-1], 2) for i in range(_FFT_N)]
_TWIDDLE_COS: list[list[float]] = []
_TWIDDLE_SIN: list[list[float]] = []
_size = 2
while _size <= _FFT_N:
    half = _size // 2
    _TWIDDLE_COS.append([math.cos(-2.0 * math.pi * k / _size) for k in range(half)])
    _TWIDDLE_SIN.append([math.sin(-2.0 * math.pi * k / _size) for k in range(half)])
    _size *= 2

# Rangos de bins (sobre ~16000 Hz efectivo tras diezmado -> 62.5 Hz/bin) para 8 bandas musicales (62.5 Hz - 8000 Hz)
_BAND_BIN_RANGES: tuple[tuple[int, int], ...] = (
    (1, 2),     # Sub-bass / Kick (~62–125 Hz)
    (2, 4),     # Bass (~125–250 Hz)
    (4, 8),     # Low-mid (~250–500 Hz)
    (8, 16),    # Mid / Vocals (~500–1000 Hz)
    (16, 32),   # Upper-mid / Guitars & Synths (~1000–2000 Hz)
    (32, 56),   # Presence (~2000–3500 Hz)
    (56, 88),   # Brilliance (~3500–5500 Hz)
    (88, 127),  # Air / Hi-hat shimmer (~5500–7938 Hz)
)


def _compute_8bands_from_samples(samples: list[float]) -> list[float]:
    """FFT Radix-2 de 256 puntos en Python puro -> 8 bandas RMS normalizadas (62.5 Hz - 8 kHz)."""
    if len(samples) < _FFT_N:
        return [0.0] * _NUM_BANDS

    re = [samples[_BIT_REV[i]] * _HANN_WIN[_BIT_REV[i]] for i in range(_FFT_N)]
    im = [0.0] * _FFT_N

    stage = 0
    size = 2
    while size <= _FFT_N:
        half = size // 2
        w_cos = _TWIDDLE_COS[stage]
        w_sin = _TWIDDLE_SIN[stage]
        for start in range(0, _FFT_N, size):
            for k in range(half):
                idx1 = start + k
                idx2 = idx1 + half
                tr = re[idx2] * w_cos[k] - im[idx2] * w_sin[k]
                ti = re[idx2] * w_sin[k] + im[idx2] * w_cos[k]
                re[idx2] = re[idx1] - tr
                im[idx2] = im[idx1] - ti
                re[idx1] += tr
                im[idx1] += ti
        stage += 1
        size *= 2

    norm = 2.0 / _FFT_N
    mags = [math.hypot(re[i], im[i]) * norm for i in range(_FFT_N // 2)]
    bands: list[float] = []
    # Ponderación suave hacia medios/agudos para compensar caída 1/f en 62.5 Hz - 8 kHz
    weights = (0.95, 1.08, 1.18, 1.32, 1.50, 1.72, 1.95, 2.20)
    for b_idx, (lo, hi) in enumerate(_BAND_BIN_RANGES):
        acc_sq = 0.0
        cnt = max(1, hi - lo)
        for k in range(lo, hi):
            if k < len(mags):
                mv = mags[k]
                acc_sq += mv * mv
        val = math.sqrt(acc_sq / cnt) * weights[b_idx]
        bands.append(val)
    return bands


def _release_com(ptr: c_void_p) -> None:
    if ptr is not None and ptr.value:
        try:
            vt = ctypes.cast(ctypes.cast(ptr, POINTER(c_void_p))[0], POINTER(c_void_p))
            release_fn = ctypes.WINFUNCTYPE(c_ulong, c_void_p)(vt[2])
            release_fn(ptr)
        except Exception:
            pass
        ptr.value = None


def _get_default_endpoint(ole32) -> tuple[c_void_p, str]:
    p_enum = c_void_p()
    p_dev = c_void_p()
    dev_id = ""
    try:
        hr = ole32.CoCreateInstance(
            byref(_CLSID_MMDeviceEnumerator),
            None,
            _CLSCTX_ALL,
            byref(_IID_IMMDeviceEnumerator),
            byref(p_enum),
        )
        if hr != 0 or not p_enum.value:
            return c_void_p(), ""
        vt_enum = ctypes.cast(ctypes.cast(p_enum, POINTER(c_void_p))[0], POINTER(c_void_p))
        get_default = ctypes.WINFUNCTYPE(c_long, c_void_p, c_uint32, c_uint32, POINTER(c_void_p))(vt_enum[4])
        if get_default(p_enum, 0, 0, byref(p_dev)) != 0 or not p_dev.value:
            return c_void_p(), ""
        vt_dev = ctypes.cast(ctypes.cast(p_dev, POINTER(c_void_p))[0], POINTER(c_void_p))
        id_ptr = wintypes.LPWSTR()
        get_id = ctypes.WINFUNCTYPE(c_long, c_void_p, POINTER(wintypes.LPWSTR))(vt_dev[5])
        if get_id(p_dev, byref(id_ptr)) == 0 and id_ptr.value:
            dev_id = str(id_ptr.value)
            ole32.CoTaskMemFree(id_ptr)
        out = p_dev
        p_dev = c_void_p()
        return out, dev_id
    except Exception:
        return c_void_p(), ""
    finally:
        _release_com(p_dev)
        _release_com(p_enum)


class AudioMeterService:
    """Captura espectro WASAPI Loopback (8 bandas + beat + pico con AGC) con fallback a IAudioMeterInformation."""

    def __init__(self) -> None:
        self._meter = c_void_p()
        self._get_peak_fn = None

        self._audio_client = c_void_p()
        self._capture_client = c_void_p()
        self._get_next_pkt_fn = None
        self._get_buf_fn = None
        self._rel_buf_fn = None
        self._stop_client_fn = None

        self._com_inited = False
        self._com_should_uninit = False
        self._last_init_try = 0.0
        self._last_loopback_try = 0.0
        self._last_endpoint_check = 0.0
        self._endpoint_id = ""

        self._channels = 2
        self._sample_rate = 48000
        self._bits = 32
        self._is_float = True
        self._block_align = 8
        self._downsample_step = 3
        self._ds_counter = 0
        self._ds_accum = 0.0

        self._ring: list[float] = [0.0] * _FFT_N
        self._ring_idx = 0
        self._agc_ref = 0.14
        self._bass_avg = 0.0
        self._trio_agc = [0.10, 0.08, 0.06]
        self._trio_bands: tuple[float, float, float] = (0.0, 0.0, 0.0)

    @property
    def trio_bands(self) -> tuple[float, float, float]:
        """Energías normalizadas adaptativas (bass, mid, high) en [0.0, 1.0]."""
        return self._trio_bands

    def _ensure_com(self) -> Optional[object]:
        try:
            ole32 = ctypes.windll.ole32
            if not self._com_inited:
                hr = int(ole32.CoInitializeEx(None, _COINIT_APARTMENTTHREADED))
                # S_OK (0) / S_FALSE (1): este servicio debe balancear con CoUninitialize() en shutdown().
                # RPC_E_CHANGED_MODE (-2147417850 / 0x80010106): COM ya está inicializado en otro modo.
                if hr in (0, 1):
                    self._com_should_uninit = True
                    self._com_inited = True
                elif (hr & 0xFFFFFFFF) == 0x80010106:
                    self._com_should_uninit = False
                    self._com_inited = True
                else:
                    return None
            return ole32
        except Exception:
            return None

    def _ensure_meter(self) -> bool:
        if self._meter and self._meter.value and self._get_peak_fn is not None:
            return True
        now = time.monotonic()
        if (now - self._last_init_try) < 4.0:
            return False
        self._last_init_try = now

        ole32 = self._ensure_com()
        if ole32 is None:
            return False

        p_dev, dev_id = _get_default_endpoint(ole32)
        p_meter = c_void_p()
        try:
            if not p_dev.value:
                return False
            vt_dev = ctypes.cast(ctypes.cast(p_dev, POINTER(c_void_p))[0], POINTER(c_void_p))
            activate = ctypes.WINFUNCTYPE(
                c_long, c_void_p, POINTER(_GUID), c_uint32, c_void_p, POINTER(c_void_p)
            )(vt_dev[3])
            if activate(p_dev, byref(_IID_IAudioMeterInformation), _CLSCTX_ALL, None, byref(p_meter)) != 0:
                return False
            if not p_meter.value:
                return False

            vt_meter = ctypes.cast(ctypes.cast(p_meter, POINTER(c_void_p))[0], POINTER(c_void_p))
            self._get_peak_fn = ctypes.WINFUNCTYPE(c_long, c_void_p, POINTER(c_float))(vt_meter[3])
            self._meter = p_meter
            if not self._endpoint_id:
                self._endpoint_id = dev_id
            p_meter = c_void_p()
            return True
        except Exception:
            return False
        finally:
            _release_com(p_meter)
            _release_com(p_dev)

    def _ensure_loopback(self) -> bool:
        now = time.monotonic()
        if self._capture_client and self._capture_client.value and self._get_buf_fn is not None:
            if (now - self._last_endpoint_check) >= 2.5:
                self._last_endpoint_check = now
                ole32 = self._ensure_com()
                if ole32 is not None:
                    p_dev, dev_id = _get_default_endpoint(ole32)
                    _release_com(p_dev)
                    if dev_id and self._endpoint_id and dev_id != self._endpoint_id:
                        self.release()
                    else:
                        return True
            else:
                return True

        if (now - self._last_loopback_try) < 3.0:
            return False
        self._last_loopback_try = now

        ole32 = self._ensure_com()
        if ole32 is None:
            return False

        p_dev, dev_id = _get_default_endpoint(ole32)
        p_ac = c_void_p()
        p_cap = c_void_p()
        p_fmt = c_void_p()
        try:
            if not p_dev.value:
                return False
            vt_dev = ctypes.cast(ctypes.cast(p_dev, POINTER(c_void_p))[0], POINTER(c_void_p))
            activate = ctypes.WINFUNCTYPE(
                c_long, c_void_p, POINTER(_GUID), c_uint32, c_void_p, POINTER(c_void_p)
            )(vt_dev[3])
            if activate(p_dev, byref(_IID_IAudioClient), _CLSCTX_ALL, None, byref(p_ac)) != 0 or not p_ac.value:
                return False

            vt_ac = ctypes.cast(ctypes.cast(p_ac, POINTER(c_void_p))[0], POINTER(c_void_p))
            get_mix_fmt = ctypes.WINFUNCTYPE(c_long, c_void_p, POINTER(c_void_p))(vt_ac[8])
            if get_mix_fmt(p_ac, byref(p_fmt)) != 0 or not p_fmt.value:
                return False

            wf = ctypes.cast(p_fmt, POINTER(_WAVEFORMATEX)).contents
            self._channels = max(1, int(wf.nChannels))
            self._sample_rate = max(8000, int(wf.nSamplesPerSec))
            self._bits = int(wf.wBitsPerSample)
            self._block_align = max(1, int(wf.nBlockAlign))
            self._downsample_step = max(1, self._sample_rate // _TARGET_SAMPLE_RATE)
            self._ds_counter = 0
            self._ds_accum = 0.0

            tag = int(wf.wFormatTag)
            if tag == _WAVE_FORMAT_IEEE_FLOAT:
                self._is_float = True
            elif tag == _WAVE_FORMAT_PCM:
                self._is_float = False
            elif tag == _WAVE_FORMAT_EXTENSIBLE:
                wfx = ctypes.cast(p_fmt, POINTER(_WAVEFORMATEXTENSIBLE)).contents
                self._is_float = bytes(wfx.SubFormat) == bytes(_KSDATAFORMAT_SUBTYPE_IEEE_FLOAT)
            else:
                self._is_float = self._bits == 32

            init_fn = ctypes.WINFUNCTYPE(
                c_long, c_void_p, c_uint32, c_uint32, c_int64, c_int64, c_void_p, c_void_p
            )(vt_ac[3])
            hr = init_fn(
                p_ac,
                _AUDCLNT_SHAREMODE_SHARED,
                _AUDCLNT_STREAMFLAGS_LOOPBACK,
                1_000_000,  # 100 ms buffer en unidades de 100 ns
                0,
                p_fmt,
                None,
            )
            if hr != 0:
                return False

            get_svc = ctypes.WINFUNCTYPE(c_long, c_void_p, POINTER(_GUID), POINTER(c_void_p))(vt_ac[14])
            if get_svc(p_ac, byref(_IID_IAudioCaptureClient), byref(p_cap)) != 0 or not p_cap.value:
                return False

            start_fn = ctypes.WINFUNCTYPE(c_long, c_void_p)(vt_ac[10])
            if start_fn(p_ac) != 0:
                return False
            self._stop_client_fn = ctypes.WINFUNCTYPE(c_long, c_void_p)(vt_ac[11])

            vt_cap = ctypes.cast(ctypes.cast(p_cap, POINTER(c_void_p))[0], POINTER(c_void_p))
            self._get_buf_fn = ctypes.WINFUNCTYPE(
                c_long,
                c_void_p,
                POINTER(c_void_p),
                POINTER(c_uint32),
                POINTER(c_ulong),
                POINTER(c_int64),
                POINTER(c_int64),
            )(vt_cap[3])
            self._rel_buf_fn = ctypes.WINFUNCTYPE(c_long, c_void_p, c_uint32)(vt_cap[4])
            self._get_next_pkt_fn = ctypes.WINFUNCTYPE(c_long, c_void_p, POINTER(c_uint32))(vt_cap[5])

            self._audio_client = p_ac
            self._capture_client = p_cap
            self._endpoint_id = dev_id
            self._last_endpoint_check = now
            p_ac = c_void_p()
            p_cap = c_void_p()
            return True
        except Exception:
            return False
        finally:
            if p_fmt.value:
                try:
                    ole32.CoTaskMemFree(p_fmt)
                except Exception:
                    pass
            _release_com(p_cap)
            _release_com(p_ac)
            _release_com(p_dev)

    def _release_loopback(self) -> None:
        if self._audio_client and self._audio_client.value and self._stop_client_fn is not None:
            try:
                self._stop_client_fn(self._audio_client)
            except Exception:
                pass
        self._stop_client_fn = None
        self._get_next_pkt_fn = None
        self._get_buf_fn = None
        self._rel_buf_fn = None
        _release_com(self._capture_client)
        _release_com(self._audio_client)

    def sample_peak(self) -> float:
        """Devuelve el pico instantáneo normalizado [0.0, 1.0]."""
        if not self._ensure_meter():
            return 0.0
        try:
            peak = c_float(0.0)
            hr = self._get_peak_fn(self._meter, byref(peak))
            if hr != 0:
                self.release()
                return 0.0
            return max(0.0, min(1.0, float(peak.value)))
        except Exception:
            self.release()
            return 0.0

    def sample_spectrum(self) -> tuple[float, list[float], float]:
        """Lee audio del sistema en tiempo real: (peak, bands[8], beat_energy) todos en [0.0, 1.0]."""
        raw_peak = 0.0
        got_samples = False

        if self._ensure_loopback():
            try:
                pkt_frames = c_uint32(0)
                packets_read = 0
                while packets_read < 16:
                    hr = self._get_next_pkt_fn(self._capture_client, byref(pkt_frames))
                    if hr != 0:
                        self._release_loopback()
                        break
                    if pkt_frames.value == 0:
                        break
                    p_data = c_void_p()
                    n_frames = c_uint32(0)
                    flags = c_ulong(0)
                    hr = self._get_buf_fn(
                        self._capture_client,
                        byref(p_data),
                        byref(n_frames),
                        byref(flags),
                        None,
                        None,
                    )
                    if hr != 0:
                        self._release_loopback()
                        break
                    frames = int(n_frames.value)
                    silent = bool(flags.value & _AUDCLNT_BUFFERFLAGS_SILENT)
                    try:
                        if silent or not p_data.value or frames <= 0:
                            for _ in range(max(1, frames // self._downsample_step)):
                                self._ring[self._ring_idx] = 0.0
                                self._ring_idx = (self._ring_idx + 1) % _FFT_N
                        elif self._is_float and self._bits == 32:
                            total_bytes = frames * self._block_align
                            raw = ctypes.string_at(p_data.value, total_bytes)
                            ch = self._channels
                            step = self._downsample_step
                            n_floats = frames * ch
                            vals = struct.unpack_from(f"<{n_floats}f", raw, 0)
                            for f_idx in range(frames):
                                base = f_idx * ch
                                mono = (vals[base] + vals[base + 1]) * 0.5 if ch >= 2 else vals[base]
                                a_m = abs(mono)
                                if a_m > raw_peak:
                                    raw_peak = a_m
                                self._ds_accum += mono
                                self._ds_counter += 1
                                if self._ds_counter >= step:
                                    self._ring[self._ring_idx] = self._ds_accum / step
                                    self._ring_idx = (self._ring_idx + 1) % _FFT_N
                                    self._ds_counter = 0
                                    self._ds_accum = 0.0
                            got_samples = True
                        elif not self._is_float and self._bits == 16:
                            total_bytes = frames * self._block_align
                            raw = ctypes.string_at(p_data.value, total_bytes)
                            ch = self._channels
                            step = self._downsample_step
                            vals = struct.unpack_from(f"<{frames * ch}h", raw, 0)
                            inv = 1.0 / 32768.0
                            for f_idx in range(frames):
                                base = f_idx * ch
                                mono = ((vals[base] + vals[base + 1]) * 0.5 if ch >= 2 else vals[base]) * inv
                                a_m = abs(mono)
                                if a_m > raw_peak:
                                    raw_peak = a_m
                                self._ds_accum += mono
                                self._ds_counter += 1
                                if self._ds_counter >= step:
                                    self._ring[self._ring_idx] = self._ds_accum / step
                                    self._ring_idx = (self._ring_idx + 1) % _FFT_N
                                    self._ds_counter = 0
                                    self._ds_accum = 0.0
                            got_samples = True
                    finally:
                        self._rel_buf_fn(self._capture_client, n_frames)
                    packets_read += 1
            except Exception:
                self._release_loopback()

        meter_peak = self.sample_peak()
        eff_raw = max(raw_peak, meter_peak)

        # Puerta de ruido estricta: silencio real -> 0.0 inmediato
        if eff_raw < 0.0025:
            self._agc_ref = max(0.06, self._agc_ref * 0.96)
            self._bass_avg *= 0.70
            floors = (0.06, 0.05, 0.04)
            for i in range(3):
                self._trio_agc[i] = max(floors[i], self._trio_agc[i] * 0.97)
            self._trio_bands = (0.0, 0.0, 0.0)
            return 0.0, [0.0] * _NUM_BANDS, 0.0

        # Auto-Gain Control adaptativo: responde igual de vivo a volumen 15% o 100%
        if eff_raw > self._agc_ref:
            self._agc_ref += (eff_raw - self._agc_ref) * 0.45
        else:
            self._agc_ref += (max(0.06, eff_raw) - self._agc_ref) * 0.035

        gain = 1.0 / max(0.06, self._agc_ref)
        norm_peak = max(0.0, min(1.0, (eff_raw * gain) ** 0.78))

        if got_samples or any(abs(v) > 1e-4 for v in self._ring):
            ordered = self._ring[self._ring_idx :] + self._ring[: self._ring_idx]
            raw_bands = _compute_8bands_from_samples(ordered)
            bands = [max(0.0, min(1.0, (b * gain * 2.4) ** 0.75)) for b in raw_bands]
            raw_trio = (
                max(raw_bands[0], raw_bands[1] * 0.92),
                raw_bands[2] * 0.30 + raw_bands[3] * 0.40 + raw_bands[4] * 0.30,
                raw_bands[5] * 0.40 + raw_bands[6] * 0.35 + raw_bands[7] * 0.25,
            )
            trio_floors = (0.05, 0.04, 0.03)
            trio_out: list[float] = []
            for i in range(3):
                rv = raw_trio[i]
                ref = self._trio_agc[i]
                if rv > ref:
                    ref += (rv - ref) * 0.32
                else:
                    ref += (max(trio_floors[i], rv) - ref) * 0.025
                self._trio_agc[i] = max(trio_floors[i], ref)
                trio_out.append(max(0.0, min(1.0, (rv / self._trio_agc[i]) ** 0.80)))
            self._trio_bands = (trio_out[0], trio_out[1], trio_out[2])
        else:
            # Fallback si solo está disponible el medidor de picos
            bands = [
                norm_peak * w
                for w in (0.95, 1.0, 0.88, 0.78, 0.72, 0.66, 0.58, 0.50)
            ]
            self._trio_bands = (
                min(1.0, norm_peak * 0.95),
                min(1.0, norm_peak * 0.72),
                min(1.0, norm_peak * 0.48),
            )

        bass = (bands[0] + bands[1]) * 0.5
        onset = max(0.0, bass - self._bass_avg)
        self._bass_avg += (bass - self._bass_avg) * 0.25
        beat_energy = max(0.0, min(1.0, onset * 2.6 + max(0.0, bass - 0.55) * 0.55))

        return norm_peak, bands, beat_energy

    def release(self) -> None:
        self._release_loopback()
        self._get_peak_fn = None
        _release_com(self._meter)
        self._endpoint_id = ""

    def shutdown(self) -> None:
        self.release()
        if self._com_should_uninit:
            try:
                ctypes.windll.ole32.CoUninitialize()
            except Exception:
                pass
        self._com_should_uninit = False
        self._com_inited = False
