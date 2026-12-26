"""Controlador de letras sincronizadas, audio reactivo FFT, aura de carátula y pulso compacto."""

from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING, Optional

from PySide6.QtCore import QEasingCurve, QObject, QTimer, QVariantAnimation
from PySide6.QtGui import QColor

from app.config import ANIM_AURA_MIX_MS, ANIM_OLED_MIX_MS
from app.glass import (
    AURA_ATTACK_BASS,
    AURA_ATTACK_HIGH,
    AURA_ATTACK_MID,
    AURA_DECAY_BASS,
    AURA_DECAY_HIGH,
    AURA_DECAY_MID,
    AURA_DRIFT_SPEED,
    DEFAULT_NECTAR_PRIMARY,
    DEFAULT_NECTAR_SECONDARY,
    DEFAULT_NECTAR_TERTIARY,
    AlbumAuraState,
    extract_album_palette_and_wash,
    lerp_color,
)
from app.services.lyrics_service import LyricLine, make_cache_key
from app.services.media_service import MediaSnapshot
from app.services.win32_windows import focus_app_by_aumid

if TYPE_CHECKING:
    from app.ui.island_window import IslandWindow

log = logging.getLogger("ailand.media_aura")


class MediaAuraController(QObject):
    """Gestiona reproducción visual, letras sincronizadas, espectro WASAPI, aura y rotación del vinilo."""

    def __init__(self, window: IslandWindow) -> None:
        super().__init__(window)
        self._win = window
        storage = window.storage

        self.dynamic_accent = ""
        self.show_lyrics = bool(storage.get_setting("show_lyrics", True))
        self.audio_reactive_waves = bool(storage.get_setting("audio_reactive_waves", True))
        self.music_aura_intensity = max(0, min(100, int(storage.get_setting("music_aura_intensity", 35))))

        # Transición de mezcla Aura <-> Cristal Sobrio
        self.aura_strength = 1.0
        self.aura_mix_anim = QVariantAnimation(self)
        self.aura_mix_anim.setDuration(ANIM_AURA_MIX_MS)
        self.aura_mix_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.aura_mix_anim.valueChanged.connect(self.on_aura_mix_tick)

        # Transición suave hacia modo OLED en píldora musical + crossfade de letras
        self.oled_mix = 0.0
        self.oled_mix_anim = QVariantAnimation(self)
        self.oled_mix_anim.setDuration(ANIM_OLED_MIX_MS)
        self.oled_mix_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.oled_mix_anim.valueChanged.connect(self.on_oled_mix_tick)

        self.lyric_fade = 1.0
        self.lyric_fade_anim = QVariantAnimation(self)
        self.lyric_fade_anim.setDuration(220)
        self.lyric_fade_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.lyric_fade_anim.valueChanged.connect(self.on_lyric_fade_tick)

        # Transición de colores de Aura del Álbum (base Nectar Wine oscuro)
        self.aura_from_p = QColor(DEFAULT_NECTAR_PRIMARY)
        self.aura_from_s = QColor(DEFAULT_NECTAR_SECONDARY)
        self.aura_from_t = QColor(DEFAULT_NECTAR_TERTIARY)
        self.aura_to_p = QColor(DEFAULT_NECTAR_PRIMARY)
        self.aura_to_s = QColor(DEFAULT_NECTAR_SECONDARY)
        self.aura_to_t = QColor(DEFAULT_NECTAR_TERTIARY)
        self.aura_wash = None
        self.aura_anim = QVariantAnimation(self)
        self.aura_anim.setDuration(550)
        self.aura_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.aura_anim.setStartValue(0.0)
        self.aura_anim.setEndValue(1.0)
        self.aura_anim.valueChanged.connect(self.on_aura_tick)

        # Estado de letras y audio reactivo
        self.active_lyrics: list[LyricLine] = []
        self.active_plain_lyrics: str = ""
        self.lyrics_cache_key: str = ""
        self.lyrics_offset_ms: int = 0
        self.active_lyric_line: str = ""

        self.anim_phase = 0.0
        self.wave_level = 0.0
        self.audio_peak = 0.0
        self.audio_bands: list[float] = [0.0] * 8
        self.audio_beat = 0.0
        self.aura_bass = 0.0
        self.aura_mid = 0.0
        self.aura_high = 0.0
        self.aura_drift_phase = 0.0
        self.orb_spin_angle = 0.0
        self.orb_spin_vel = 0.0
        self.orb_spin_last_mono = time.monotonic()
        self.last_media_source = "none"

        # Timer propio (hijo de self -> visible en window.findChildren(QTimer))
        self.compact_pulse_timer = QTimer(self)
        self.compact_pulse_timer.setInterval(40)
        self.compact_pulse_timer.timeout.connect(self.on_compact_pulse)

    # ── Mezcla Aura / OLED / Crossfade de letras ──────────────────────────────
    def target_aura_strength(self) -> float:
        w = self._win
        if w._gaming_mode_active:
            return 0.0
        if w._state in ("compact", "toast", "orb") or w._aura_enabled():
            return 1.0
        return 0.0

    def animate_aura_mix(self) -> None:
        target = self.target_aura_strength()
        if abs(target - self.aura_strength) <= 0.005:
            self.aura_strength = target
            return
        self.aura_mix_anim.stop()
        self.aura_mix_anim.setStartValue(self.aura_strength)
        self.aura_mix_anim.setEndValue(target)
        self.aura_mix_anim.start()

    def on_aura_mix_tick(self, val: float) -> None:
        self.aura_strength = float(val)
        self._win.update()

    def is_oled_music_compact(self) -> bool:
        w = self._win
        if w._gaming_mode_active:
            return False
        return bool(
            w._state == "compact"
            and self.show_lyrics
            and w.media.snapshot.source != "none"
            and not w._drag_hover_visual
        )

    def animate_oled_mix(self) -> None:
        target = 1.0 if self.is_oled_music_compact() else 0.0
        if abs(target - self.oled_mix) <= 0.005:
            self.oled_mix = target
            return
        self.oled_mix_anim.stop()
        self.oled_mix_anim.setStartValue(self.oled_mix)
        self.oled_mix_anim.setEndValue(target)
        self.oled_mix_anim.start()

    def on_oled_mix_tick(self, val: float) -> None:
        self.oled_mix = float(val)
        self._win.update()

    def on_lyric_fade_tick(self, val: float) -> None:
        self.lyric_fade = float(val)
        if self._win._state == "compact":
            self._win.update()

    # ── Letras sincronizadas ──────────────────────────────────────────────────
    def on_track_changed(self, title: str, artist: str, dur_sec: int, local_path: str) -> None:
        w = self._win
        if not title:
            self.active_lyrics = []
            self.active_plain_lyrics = ""
            self.active_lyric_line = ""
            self.lyrics_cache_key = ""
            if w._hub_container is not None:
                w.music_tab.update_lyrics_view([], "", 0, "Sin reproducción")
            w._refresh_compact_geometry()
            return
        new_key = make_cache_key(title, artist)
        if new_key == self.lyrics_cache_key and self.active_lyrics:
            return
        self.lyrics_cache_key = new_key
        self.active_lyrics = []
        self.active_plain_lyrics = ""
        self.active_lyric_line = ""
        if w._hub_container is not None:
            w.music_tab.update_lyrics_view([], "", 0, "Buscando letra...")
        w._refresh_compact_geometry()
        if not w.media._preview_active:
            w.lyrics.fetch_lyrics(title, artist, dur_sec, local_path)
        if w._state == "compact":
            snap = w.media.snapshot
            # Si estamos en píldora musical compacta, guardamos el historial sin interrumpir con un toast translúcido
            if self.show_lyrics:
                w.notifications.push_notification(
                    snap.app_name or "Música",
                    title,
                    artist or "Reproduciendo ahora",
                    category="music",
                    trigger_toast=False,
                )
            else:
                w.notifications.notify_song_change(title, artist, snap.app_name or "Música")

    def on_lyrics_ready(
        self, cache_key: str, lines: list, plain_lyrics: str, offset_ms: int, source_label: str
    ) -> None:
        w = self._win
        self.lyrics_cache_key = cache_key
        self.active_lyrics = lines
        self.active_plain_lyrics = plain_lyrics
        self.lyrics_offset_ms = offset_ms
        if w._hub_container is not None:
            w.music_tab.update_lyrics_view(lines, plain_lyrics, offset_ms, source_label)
        self.sync_active_lyric_line(w.media.snapshot.position_ms)
        w._refresh_compact_geometry()

    def adjust_lyrics_offset(self, delta_ms: int) -> None:
        w = self._win
        self.lyrics_offset_ms += delta_ms
        w.lyrics.set_offset_ms(self.lyrics_cache_key, self.lyrics_offset_ms)
        if w._hub_container is not None:
            w.music_tab.update_offset_display(self.lyrics_offset_ms)
        self.sync_active_lyric_line(w.media.snapshot.position_ms)

    def reset_lyrics_offset(self) -> None:
        w = self._win
        self.lyrics_offset_ms = 0
        w.lyrics.set_offset_ms(self.lyrics_cache_key, 0)
        if w._hub_container is not None:
            w.music_tab.update_offset_display(0)
        self.sync_active_lyric_line(w.media.snapshot.position_ms)

    def refetch_current_lyrics(self) -> None:
        w = self._win
        snap = w.media.snapshot
        if snap.source == "none" or not snap.title:
            return
        if w._hub_container is not None:
            w.music_tab.lyrics_status_lbl.setText("Rebuscando letra...")
        w.lyrics.fetch_lyrics(
            snap.title,
            snap.artist,
            snap.duration_ms // 1000,
            snap.local_path,
            force_refresh=True,
        )

    def on_copy_lyrics(self, text: str) -> None:
        if text:
            self._win.show_toast("Letra copiada", f"{len(text.splitlines())} línea(s)")

    def on_media_sessions_changed(self, sessions: list) -> None:
        if self._win._hub_container is not None:
            self._win.music_tab.set_available_sessions(sessions)

    def import_lrc_for_current(self, path: str) -> None:
        key = self.lyrics_cache_key or "manual::track"
        self._win.lyrics.import_lrc_file(key, path)

    def sync_active_lyric_line(self, pos_ms: int) -> None:
        w = self._win
        if not self.active_lyrics:
            self.active_lyric_line = ""
            return
        idx = w.lyrics.active_line_index(self.active_lyrics, pos_ms, self.lyrics_offset_ms)
        if w._hub_container is not None:
            w.music_tab.lyrics_widget.set_active_index(idx)
        new_line = self.active_lyrics[idx].text if idx >= 0 else ""
        if new_line != self.active_lyric_line:
            self.active_lyric_line = new_line
            if new_line and w._state == "compact":
                self.lyric_fade_anim.stop()
                self.lyric_fade_anim.setDuration(240)
                self.lyric_fade_anim.setStartValue(0.0)
                self.lyric_fade_anim.setEndValue(1.0)
                self.lyric_fade_anim.start()

    # ── Aura del Álbum y MediaService ─────────────────────────────────────────
    def update_album_aura_from_art(self, art) -> None:
        w = self._win
        aura: AlbumAuraState = extract_album_palette_and_wash(art)
        self.aura_from_p = QColor(self.aura_to_p)
        self.aura_from_s = QColor(self.aura_to_s)
        self.aura_from_t = QColor(self.aura_to_t)
        self.aura_to_p = aura.primary
        self.aura_to_s = aura.secondary
        self.aura_to_t = QColor(aura.tertiary) if aura.tertiary is not None else QColor(aura.secondary)
        self.aura_wash = aura.wash_pixmap
        self.dynamic_accent = aura.accent_hex

        self.aura_anim.stop()
        self.aura_anim.start()

        if w._minimal_hub is not None and w._aura_enabled():
            w._minimal_hub.set_aura_colors(self.aura_to_p, self.aura_to_s)
        if w._hub_container is not None and w._aura_enabled():
            w.home_tab.set_aura_colors(self.aura_to_p, self.aura_to_s)
            w.music_tab.set_aura_colors(self.aura_to_p, self.aura_to_s)
        if w._aura_enabled():
            w._theme = w._window_theme_for(w._theme_id)
            w._apply_theme_everywhere()
            w.update()
        elif w._state in ("compact", "toast", "orb"):
            w.update()

    def on_aura_tick(self, val: float) -> None:
        w = self._win
        t = float(val)
        p_col = lerp_color(self.aura_from_p, self.aura_to_p, t)
        s_col = lerp_color(self.aura_from_s, self.aura_to_s, t)
        t_col = lerp_color(self.aura_from_t, self.aura_to_t, t)
        w._glass.set_album_aura(p_col, s_col, self.aura_wash, tertiary=t_col)
        if w._minimal_hub is not None and w._aura_enabled():
            w._minimal_hub.set_aura_colors(p_col, s_col)
        if w._hub_container is not None and w._aura_enabled():
            w.home_tab.set_aura_colors(p_col, s_col)
            w.music_tab.set_aura_colors(p_col, s_col)
        w.update()

    def on_media_state(self, snap: MediaSnapshot) -> None:
        w = self._win
        mt = w._media_theme()
        if w._hub_container is not None:
            w.home_tab.update_media(snap, w.media.artwork, self.active_lyric_line, mt)
            w.music_tab.update_state(snap, w.media.artwork, mt)
        if w._minimal_hub is not None:
            w._minimal_hub.update_media(snap, w.media.artwork, self.active_lyric_line, mt)
        if w._game_bar_widget is not None:
            w._game_bar_widget.update_media(snap, w.media.artwork, w._oled_gaming_theme())
        if snap.source != self.last_media_source:
            prev_src = self.last_media_source
            self.last_media_source = snap.source
            if snap.source == "none" and prev_src != "none":
                self.update_album_aura_from_art(None)
            self.animate_oled_mix()
            w._refresh_compact_geometry()
        self.update_pulse_rate()
        if w._state == "compact":
            w._refresh_compact_geometry()
            w.update()
        elif w._state == "orb":
            w.update()

    def on_media_art(self, art) -> None:
        w = self._win
        self.update_album_aura_from_art(art)
        snap = w.media.snapshot
        mt = w._media_theme()
        if w._hub_container is not None:
            w.home_tab.update_media(snap, art, self.active_lyric_line, mt)
            w.music_tab.update_state(snap, art, mt)
        if w._minimal_hub is not None:
            w._minimal_hub.update_media(snap, art, self.active_lyric_line, mt)
        if w._game_bar_widget is not None:
            w._game_bar_widget.update_media(snap, art, w._oled_gaming_theme())
        if w._state == "compact":
            w._refresh_compact_geometry()
            w.update()
        elif w._state == "orb":
            w.update()

    def on_media_position(self, pos_ms: int, dur_ms: int) -> None:
        w = self._win
        if w._hub_container is not None:
            w.home_tab.update_position(pos_ms, dur_ms)
            w.music_tab.update_position(pos_ms, dur_ms)
        if w._minimal_hub is not None:
            w._minimal_hub.update_position(pos_ms, dur_ms)
        if w._game_bar_widget is not None:
            w._game_bar_widget.update_position(pos_ms, dur_ms)
        prev_line = self.active_lyric_line
        self.sync_active_lyric_line(pos_ms)
        if self.active_lyric_line != prev_line:
            mt = w._media_theme()
            if w._hub_container is not None:
                w.home_tab.update_media(w.media.snapshot, w.media.artwork, self.active_lyric_line, mt)
            if w._minimal_hub is not None:
                w._minimal_hub.update_media(w.media.snapshot, w.media.artwork, self.active_lyric_line, mt)
            if w._state == "compact":
                w._refresh_compact_geometry()
                w.update()

    # ── Preferencias y foco de app multimedia ─────────────────────────────────
    def set_audio_reactive_waves(self, enabled: bool) -> None:
        w = self._win
        self.audio_reactive_waves = bool(enabled)
        w.storage.set_setting("audio_reactive_waves", self.audio_reactive_waves)
        if not self.audio_reactive_waves:
            self.audio_peak = 0.0
            self.audio_bands = [0.0] * 8
            self.audio_beat = 0.0
            self.aura_bass = 0.0
            self.aura_mid = 0.0
            self.aura_high = 0.0
            w.audio_meter.release()

    def set_music_aura_intensity(self, pct: int) -> None:
        w = self._win
        self.music_aura_intensity = max(0, min(100, int(pct)))
        w.storage.set_setting("music_aura_intensity", self.music_aura_intensity)
        w.update()

    def set_show_lyrics(self, show_lyrics: bool) -> None:
        w = self._win
        self.show_lyrics = bool(show_lyrics)
        w.storage.set_setting("show_lyrics", self.show_lyrics)
        if w._hub_container is not None:
            w.music_tab.set_lyrics_visible(self.show_lyrics)
        if w._settings_window is not None:
            w._settings_window.settings_tab.set_show_lyrics_state(self.show_lyrics)
        self.animate_oled_mix()
        w._refresh_compact_geometry()
        w.update()

    def focus_media_app(self) -> None:
        """Ejecuta pulso táctil (120 ms) y trae al frente la app SMTC cacheada sin consultar WinRT."""
        w = self._win
        w._trigger_click_pulse()
        aumid = w.media.cached_source_aumid
        app_name = w.media.snapshot.app_name
        if not aumid and not app_name:
            return
        QTimer.singleShot(
            45,
            self,
            lambda a=aumid, n=app_name: focus_app_by_aumid(a, fallback_app_name=n),
        )

    # ── Pulso compacto / espectro FFT / vinilo orb ────────────────────────────
    def update_pulse_rate(self) -> None:
        w = self._win
        if w._paused_for_game or w._gaming_mode_active or w._state in ("fullscreen_micro", "app_launch"):
            if self.compact_pulse_timer.isActive():
                self.compact_pulse_timer.stop()
            return
        desired: Optional[int] = None
        if w._drag_hover_visual or w._state == "toast":
            desired = 33
        elif w._state == "orb":
            snap = w.media.snapshot
            spinning = (snap.source != "none" and snap.is_playing) or self.orb_spin_vel > 0.5
            if spinning:
                desired = 33
        elif w._state == "compact":
            if w._active_download is not None and w._active_download.active:
                desired = 40
            snap = w.media.snapshot
            target = 1.0 if snap.is_playing else (0.18 if snap.source != "none" else 0.0)
            has_energy = snap.source != "none" and (
                self.audio_peak > 0.01
                or self.audio_beat > 0.01
                or self.aura_bass > 0.008
                or self.aura_mid > 0.008
                or self.aura_high > 0.008
                or any(b > 0.01 for b in self.audio_bands)
            )
            if snap.is_playing or abs(self.wave_level - target) > 0.01 or has_energy:
                desired = 33 if (snap.is_playing and self.audio_reactive_waves) else 40

        if desired is None:
            if self.compact_pulse_timer.isActive():
                self.compact_pulse_timer.stop()
        else:
            if self.compact_pulse_timer.interval() != desired:
                self.compact_pulse_timer.setInterval(desired)
            if not self.compact_pulse_timer.isActive():
                self.compact_pulse_timer.start()

    def on_compact_pulse(self) -> None:
        w = self._win
        if w._paused_for_game:
            return
        now_mono = time.monotonic()
        snap = w.media.snapshot
        target = 1.0 if snap.is_playing else (0.18 if snap.source != "none" else 0.0)
        self.wave_level += (target - self.wave_level) * 0.18
        if abs(target - self.wave_level) < 0.005:
            self.wave_level = target

        dt = min(0.08, max(0.0, now_mono - self.orb_spin_last_mono))
        self.orb_spin_last_mono = now_mono
        target_vel = 48.0 if (w._state == "orb" and snap.source != "none" and snap.is_playing) else 0.0
        if target_vel > self.orb_spin_vel:
            self.orb_spin_vel += (target_vel - self.orb_spin_vel) * 0.24
        else:
            self.orb_spin_vel += (target_vel - self.orb_spin_vel) * 0.16
            if target_vel == 0.0 and self.orb_spin_vel < 0.4:
                self.orb_spin_vel = 0.0
        orb_spinning = False
        if self.orb_spin_vel > 0.0:
            self.orb_spin_angle = (self.orb_spin_angle + self.orb_spin_vel * dt) % 360.0
            orb_spinning = w._state == "orb"

        if w._state == "compact" and self.audio_reactive_waves and snap.is_playing:
            raw_peak, raw_bands, raw_beat = w.audio_meter.sample_spectrum()
            raw_bass, raw_mid, raw_high = w.audio_meter.trio_bands
            if raw_peak > self.audio_peak:
                self.audio_peak += (raw_peak - self.audio_peak) * 0.72
            else:
                self.audio_peak += (raw_peak - self.audio_peak) * 0.22

            for idx in range(8):
                rb = raw_bands[idx] if idx < len(raw_bands) else 0.0
                cur = self.audio_bands[idx]
                k_atk = 0.74 if rb > cur else 0.24
                self.audio_bands[idx] = cur + (rb - cur) * k_atk

            if raw_beat > self.audio_beat:
                self.audio_beat += (raw_beat - self.audio_beat) * 0.78
            else:
                self.audio_beat += (raw_beat - self.audio_beat) * 0.18

            self.aura_bass += (raw_bass - self.aura_bass) * (
                AURA_ATTACK_BASS if raw_bass > self.aura_bass else AURA_DECAY_BASS
            )
            self.aura_mid += (raw_mid - self.aura_mid) * (
                AURA_ATTACK_MID if raw_mid > self.aura_mid else AURA_DECAY_MID
            )
            self.aura_high += (raw_high - self.aura_high) * (
                AURA_ATTACK_HIGH if raw_high > self.aura_high else AURA_DECAY_HIGH
            )
            self.aura_drift_phase += dt * (AURA_DRIFT_SPEED + self.aura_mid * 0.72 + self.aura_bass * 0.25)
        else:
            self.audio_peak *= 0.72
            self.audio_beat *= 0.70
            self.aura_bass *= 1.0 - AURA_DECAY_BASS
            self.aura_mid *= 1.0 - AURA_DECAY_MID
            self.aura_high *= 1.0 - AURA_DECAY_HIGH
            for idx in range(8):
                self.audio_bands[idx] *= 0.72
                if self.audio_bands[idx] < 0.01:
                    self.audio_bands[idx] = 0.0
            if self.audio_peak < 0.01:
                self.audio_peak = 0.0
            if self.audio_beat < 0.01:
                self.audio_beat = 0.0
            if self.aura_bass < 0.006:
                self.aura_bass = 0.0
            if self.aura_mid < 0.006:
                self.aura_mid = 0.0
            if self.aura_high < 0.006:
                self.aura_high = 0.0
            if not snap.is_playing:
                w.audio_meter.release()

        # Velocidad de fase constante y serena para la línea inferior (el protagonismo rítmico vive en el aura)
        self.anim_phase += dt * 1.05

        self.update_pulse_rate()
        if w._state in ("compact", "toast") or w._drag_hover_visual or orb_spinning:
            w._update_pill_region()

    # ── Ciclo de vida ─────────────────────────────────────────────────────────
    def shutdown(self) -> None:
        try:
            self.compact_pulse_timer.stop()
        except Exception as exc:
            log.warning("Error deteniendo compact_pulse_timer: %s", exc)
        for anim in (
            self.aura_anim,
            self.aura_mix_anim,
            self.oled_mix_anim,
            self.lyric_fade_anim,
        ):
            try:
                anim.stop()
            except Exception as exc:
                log.warning("Error deteniendo animación media_aura: %s", exc)
