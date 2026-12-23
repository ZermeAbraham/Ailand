"""Controlador de geometría, motor de morph 60fps, snapshots de transición, nieve y pipeline de pintado."""

from __future__ import annotations

import logging
import math
import random
import time
from typing import TYPE_CHECKING, Optional

from PySide6.QtCore import (
    QEasingCurve,
    QObject,
    QPointF,
    QPropertyAnimation,
    QRect,
    QRectF,
    QTimer,
    QVariantAnimation,
    Qt,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QGuiApplication,
    QPainter,
    QPainterPath,
    QPixmap,
)
from PySide6.QtWidgets import QGraphicsOpacityEffect, QWidget

from app.config import (
    ANIM_COLLAPSE_MS,
    ANIM_EXPAND_MS,
    ANIM_MICRO_ENTER_MS,
    ANIM_MICRO_EXIT_MS,
    ANIM_ORB_ENTER_MS,
    ANIM_ORB_EXIT_MS,
    ANIM_PILL_GLIDE_MS,
    ANIM_TAB_FADE_MS,
    COMPACT_IDLE_H,
    COMPACT_IDLE_W,
    COMPACT_PILL_H,
    COMPACT_PILL_LYRIC_H,
    COMPACT_PILL_MAX_W,
    COMPACT_PILL_MINI_W,
    COMPACT_PILL_MIN_W,
    EXPANDED_HUB_H,
    EXPANDED_HUB_W,
    EXPANDED_HWND_H,
    EXPANDED_HWND_W,
    FLOAT_TOP_MARGIN,
    FULLSCREEN_MICRO_H,
    FULLSCREEN_MICRO_W,
    GAME_BAR_H,
    GAME_BAR_W,
    MINIMAL_HUB_H,
    MINIMAL_HUB_W,
    MINIMAL_HWND_H,
    MINIMAL_HWND_W,
    NOTCH_TOP_MARGIN,
    ORB_DIAMETER,
    QUICK_ASK_W,
    TOAST_PILL_H,
    TOAST_PILL_W,
    VRAM_ALERT_H,
    VRAM_ALERT_W,
    WINDOW_SHADOW_MARGIN,
)
from app.themes import ThemeSpec
from app.ui.app_launch_renderer import (
    compute_app_launch_frame,
    paint_app_launch_pill,
)
from app.ui.compact_pill import (
    paint_compact_pill_content,
    paint_fullscreen_micro,
    paint_orb_content,
    resolve_compact_lyric_text,
)
from app.ui.motion import (
    lerp_rect_clamped,
    spring_expand,
    spring_game_open,
    spring_micro,
    spring_orb_bounce,
)

if TYPE_CHECKING:
    from app.ui.island_window import IslandWindow

log = logging.getLogger("ailand.morph")


class MorphRenderer(QObject):
    """Gestiona geometría dinámica, transiciones morph/fade, snapshots offscreen, nieve y QPainter."""

    def __init__(self, window: IslandWindow) -> None:
        super().__init__(window)
        self._win = window
        storage = window.storage

        self.current_rect = QRectF()
        self.last_painted_rect = QRectF()
        self.start_rect = QRectF()
        self.target_rect = QRectF()
        self.collapse_snapshot: Optional[QPixmap] = None
        self.collapse_snapshot_rect = QRectF()
        self.expand_snapshot: Optional[QPixmap] = None
        self.expand_snapshot_rect = QRectF()
        self.morph_kind: str = ""
        self.morph_progress: float = 1.0
        self.raw_morph_progress: float = 1.0
        self.overlap_fade_started: bool = False
        self.compact_resizing: bool = False
        self.active_tab_fade_anim: Optional[QVariantAnimation] = None
        self.active_fade_target: Optional[QWidget] = None
        self.last_collapse_mono: float = 0.0
        self.pre_fs_state: Optional[str] = None

        # Efecto Nieve (cero memoria y cero CPU cuando está desactivado)
        self.snow_effect: bool = bool(storage.get_setting("snow_effect", False))
        self.snow_flakes: list[list[float]] = []

        # Animación principal de morph (propiedad morphProgress en window, padre self)
        self.morph_anim = QPropertyAnimation(window, b"morphProgress", self)
        self.morph_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.morph_anim.setStartValue(0.0)
        self.morph_anim.setEndValue(1.0)
        self.morph_anim.finished.connect(self.on_morph_finished)

        self.snow_timer = QTimer(self)
        self.snow_timer.setInterval(33)
        self.snow_timer.timeout.connect(self.tick_snow)

    # ── Geometría y clipping ──────────────────────────────────────────────────
    def screen_geometry(self) -> QRect:
        w = self._win
        ref = self.visible_global_rect().center() if self.current_rect.width() > 0 else w.frameGeometry().center()
        scr = QGuiApplication.screenAt(ref) or QGuiApplication.primaryScreen()
        return scr.geometry() if scr else QRect(0, 0, 1920, 1080)

    def is_lyric_compact_active(self) -> bool:
        w = self._win
        return bool(w._show_lyrics and w.media.snapshot.source != "none")

    def compact_pill_width(self) -> int:
        w = self._win
        if w._drag_hover_visual:
            return 300
        snap = w.media.snapshot
        if snap.source != "none":
            if not w._show_lyrics:
                if w._active_download is not None and w._active_download.active:
                    return 320
                return COMPACT_PILL_MINI_W
            sample_txt = resolve_compact_lyric_text(snap, w._active_lyric_line)
            f = QFont("Segoe UI", 13)
            f.setPixelSize(max(10, int(round(13 * w._font_scale))))
            f.setWeight(QFont.Weight.DemiBold)
            fm = QFontMetricsF(f, w)
            txt_w = math.ceil(max(fm.horizontalAdvance(sample_txt), fm.boundingRect(sample_txt).width())) + 8
            extra = 24 if w.notifications.unread_count > 0 else 16
            raw_w = 8 + 26 + 10 + txt_w + extra
            bucket_w = ((raw_w + 3) // 4) * 4
            return max(COMPACT_PILL_MIN_W, min(COMPACT_PILL_MAX_W, bucket_w))
        if w._active_download is not None and w._active_download.active:
            return 320
        if w._modules["pomodoro"] and w.pomodoro.is_running:
            return 210
        has_weather = bool(
            w._modules["weather"] and w.weather.current_weather and "temp" in w.weather.current_weather
        )
        ctx_active = bool(w._contextual_mode and w._current_context.kind != "idle" and w._current_context.label)
        if ctx_active:
            from app.ui.compact_pill import compute_idle_left_zone_width

            left_w = compute_idle_left_zone_width(
                context_label=w._current_context.label,
                font_scale=w._font_scale,
                gaming_mode=w._gaming_mode_active,
                pending_todos=w._pending_todos_count,
            )
            f_time = QFont("Segoe UI", 12)
            f_time.setPixelSize(max(9, int(round(12 * w._font_scale))))
            f_time.setBold(True)
            time_w = float(QFontMetricsF(f_time, w).horizontalAdvance("00:00") + 4.0)
            right_w = (54.0 if has_weather else 0.0) + (12.0 if w.notifications.unread_count > 0 else 0.0)
            base_w = int(math.ceil(28.0 + left_w + time_w + right_w + 8.0))
            return max(COMPACT_IDLE_W, min(280, ((base_w + 3) // 4) * 4))
        return COMPACT_IDLE_W if has_weather else 84

    def stage_size(self) -> tuple[int, int]:
        """Tamaño fijo del HWND escenario por modo UI; evita resize DWM al expandir/contraer."""
        w = self._win
        qa_stage_h = int(round(308 * max(1.0, w._font_scale))) + WINDOW_SHADOW_MARGIN * 2
        gb_stage_h = GAME_BAR_H + WINDOW_SHADOW_MARGIN * 2
        if w._ui_mode == "minimal":
            sw = max(
                COMPACT_PILL_MAX_W + WINDOW_SHADOW_MARGIN * 2,
                MINIMAL_HWND_W,
                QUICK_ASK_W + WINDOW_SHADOW_MARGIN * 2,
                GAME_BAR_W + WINDOW_SHADOW_MARGIN * 2,
                VRAM_ALERT_W + WINDOW_SHADOW_MARGIN * 2,
            )
            sh = max(MINIMAL_HWND_H, qa_stage_h, gb_stage_h)
            return sw, sh
        sw = max(
            EXPANDED_HWND_W,
            COMPACT_PILL_MAX_W + WINDOW_SHADOW_MARGIN * 2,
            GAME_BAR_W + WINDOW_SHADOW_MARGIN * 2,
            VRAM_ALERT_W + WINDOW_SHADOW_MARGIN * 2,
        )
        sh = max(EXPANDED_HWND_H, qa_stage_h, gb_stage_h)
        return sw, sh

    def visible_pill_rect(self) -> QRectF:
        return QRectF(self.current_rect)

    def visible_global_rect(self) -> QRect:
        w = self._win
        r = self.current_rect
        return QRect(
            w.x() + int(round(r.x())),
            w.y() + int(round(r.y())),
            max(1, int(round(r.width()))),
            max(1, int(round(r.height()))),
        )

    def prelayout_child_widget(self, widget: Optional[QWidget], target_pill: QRectF) -> None:
        """Pre-dimensiona el widget hijo al tamaño final antes de iniciar la animación."""
        if widget is None:
            return
        top_pad = 0 if self._win._is_notch_mode else 6
        cw = max(40, int(round(target_pill.width())))
        ch = max(36, int(round(target_pill.height())) - top_pad)
        widget.setGeometry(0, top_pad, cw, ch)

    def position_child_widget(self, widget: Optional[QWidget], pill_rect: QRectF) -> None:
        if widget is None:
            return
        w = self._win
        top_pad = 0 if w._is_notch_mode else 6
        host_rect = pill_rect.toAlignedRect()
        w._pill_clip_host.setGeometry(host_rect)
        cw = max(40, int(round(pill_rect.width())))
        ch = max(36, int(round(pill_rect.height())) - top_pad)
        widget.setGeometry(0, top_pad, cw, ch)

    def sync_clip_host_during_morph(self) -> None:
        """Recorta y centra el hijo pre-dimensionado dentro de _pill_clip_host sin relayout."""
        w = self._win
        active = w._active_hub_widget()
        host_rect = self.current_rect.toAlignedRect()
        if active is not None and active.isVisible():
            w._pill_clip_host.setGeometry(host_rect)
            top_pad = 0 if w._is_notch_mode else 6
            dx = (host_rect.width() - active.width()) // 2
            active.move(dx, top_pad)
            if not w._pill_clip_host.isVisible():
                w._pill_clip_host.show()
        else:
            if w._pill_clip_host.isVisible():
                w._pill_clip_host.hide()

    def capture_expand_snapshot(self, hub: Optional[QWidget], target_pill: QRectF) -> None:
        """Renderiza offscreen el hub destino sin mostrarlo en pantalla (elimina flash/lag de morph)."""
        if hub is None:
            self.expand_snapshot = None
            self.expand_snapshot_rect = QRectF()
            return
        self.prelayout_child_widget(hub, target_pill)
        lay = hub.layout()
        if lay is not None:
            lay.activate()
        try:
            px = hub.grab()
        except Exception as exc:
            log.debug("No se pudo capturar snapshot de expansión: %s", exc)
            self.expand_snapshot = None
            self.expand_snapshot_rect = QRectF()
            return
        if px.isNull():
            self.expand_snapshot = None
            self.expand_snapshot_rect = QRectF()
            return
        top_pad = 0 if self._win._is_notch_mode else 6
        self.expand_snapshot = px
        self.expand_snapshot_rect = QRectF(
            target_pill.left(),
            target_pill.top() + float(top_pad),
            float(hub.width()),
            float(hub.height()),
        )

    def capture_collapse_snapshot(self, visible_w: Optional[QWidget]) -> None:
        w = self._win
        if visible_w is not None and visible_w.width() > 10 and visible_w.height() > 10:
            self.collapse_snapshot = visible_w.grab()
            top_left = (
                w._pill_clip_host.mapTo(w, visible_w.pos())
                if visible_w.parentWidget() is w._pill_clip_host
                else visible_w.pos()
            )
            self.collapse_snapshot_rect = QRectF(
                float(top_left.x()),
                float(top_left.y()),
                float(visible_w.width()),
                float(visible_w.height()),
            )
        else:
            self.collapse_snapshot = None
            self.collapse_snapshot_rect = QRectF()

    def hide_all_child_widgets(self) -> None:
        w = self._win
        for child in (
            w._hub_container,
            w._minimal_hub,
            w._quick_ask_widget,
            w._game_bar_widget,
            w._vram_alert_widget,
        ):
            if child is not None:
                child.setVisible(False)
                child.setGraphicsEffect(None)
        w._pill_clip_host.hide()

    def start_morph(self, duration_ms: int, easing: QEasingCurve.Type) -> None:
        self.morph_anim.setDuration(max(1, int(duration_ms)))
        self.morph_anim.setEasingCurve(easing)
        self.morph_anim.setStartValue(0.0)
        self.morph_anim.setEndValue(1.0)
        self.morph_anim.start()

    def window_geometry_for_state(self, state: str) -> tuple[QRect, QRectF]:
        w = self._win
        sgeom = self.screen_geometry()
        top_y = sgeom.top() + (NOTCH_TOP_MARGIN if w._is_notch_mode else FLOAT_TOP_MARGIN)
        hw, hh = self.stage_size()
        top_pad = 0 if w._is_notch_mode else 6

        if state == "expanded":
            if w._ui_mode == "minimal":
                pw, ph = MINIMAL_HUB_W, MINIMAL_HUB_H + top_pad
            else:
                pw, ph = EXPANDED_HUB_W, EXPANDED_HUB_H + top_pad
        elif state == "quick_ask":
            qa_h = w._quick_ask_widget.desired_pill_height() if w._quick_ask_widget else 62
            pw, ph = QUICK_ASK_W, qa_h + top_pad
        elif state == "game_bar":
            pw, ph = GAME_BAR_W, GAME_BAR_H + top_pad
        elif state == "vram_alert":
            pw, ph = VRAM_ALERT_W, VRAM_ALERT_H + top_pad
        elif state == "toast":
            if len(w._toast_actions) >= 3:
                pw, ph = 524, TOAST_PILL_H
            elif len(w._toast_actions) >= 2:
                pw, ph = 484, TOAST_PILL_H
            elif len(w._toast_actions) == 1:
                pw, ph = 464, TOAST_PILL_H
            else:
                pw, ph = TOAST_PILL_W, TOAST_PILL_H
        elif state == "orb":
            pw, ph = ORB_DIAMETER, ORB_DIAMETER
        elif state == "fullscreen_micro":
            pw, ph = FULLSCREEN_MICRO_W, FULLSCREEN_MICRO_H
        else:
            pw = self.compact_pill_width()
            if self.is_lyric_compact_active():
                ph = COMPACT_PILL_LYRIC_H
            elif w._active_download is not None and w._active_download.active:
                ph = COMPACT_PILL_H
            elif w.media.snapshot.source == "none" and not w.pomodoro.is_running:
                ph = COMPACT_IDLE_H
            else:
                ph = COMPACT_PILL_H

        cx = sgeom.center().x() + w._x_offset
        wx = max(sgeom.left() + 4, min(sgeom.right() - hw - 4, cx - hw // 2))
        wy = top_y
        hwnd_rect = QRect(wx, wy, hw, hh)
        shift_x, shift_y = w._oled_pixel_shift if w._gaming_mode_active else (0, 0)
        pill_x = max(2.0, min(float(hw - pw - 2), (hw - pw) / 2.0 + float(shift_x)))
        base_y = 2.0 if state == "fullscreen_micro" else float(top_pad)
        pill_y = max(0.0, min(float(hh - ph - 2), base_y + float(shift_y)))
        pill_rect = QRectF(pill_x, pill_y, pw, ph)
        return hwnd_rect, pill_rect

    def atomic_set_geometry(
        self,
        hwnd_rect: QRect,
        current_rect: QRectF,
        start_rect: Optional[QRectF] = None,
        target_rect: Optional[QRectF] = None,
    ) -> None:
        w = self._win
        self.current_rect = QRectF(current_rect)
        if start_rect is not None:
            self.start_rect = QRectF(start_rect)
        if target_rect is not None:
            self.target_rect = QRectF(target_rect)

        if w.geometry() == hwnd_rect:
            w.update()
            return

        w.setGeometry(hwnd_rect)
        if w.isVisible():
            w.repaint()

    def position_window_for_state(self, state: str, snap_rect: bool = True) -> None:
        hwnd_rect, pill_rect = self.window_geometry_for_state(state)
        if snap_rect:
            self.atomic_set_geometry(hwnd_rect, pill_rect, pill_rect, pill_rect)
        else:
            self.atomic_set_geometry(hwnd_rect, self.current_rect)

    def refresh_compact_geometry(self) -> None:
        w = self._win
        if w._shutdown_done:
            return
        if w._state != "compact" or self.current_rect.width() <= 0:
            return
        if self.morph_anim.state() == QPropertyAnimation.State.Running and not self.compact_resizing:
            return
        hwnd_rect, new_pill = self.window_geometry_for_state("compact")
        cur_target_w = self.target_rect.width() if self.compact_resizing else self.current_rect.width()
        if abs(new_pill.width() - cur_target_w) >= 2.0 or abs(new_pill.height() - self.current_rect.height()) > 1.5:
            start_rect = QRectF(self.current_rect)
            self.morph_anim.stop()
            self.compact_resizing = True
            self.morph_kind = "compact_resize"
            self.raw_morph_progress = 0.0
            self.overlap_fade_started = False
            self.atomic_set_geometry(hwnd_rect, start_rect, start_rect, new_pill)
            self.start_morph(ANIM_PILL_GLIDE_MS, QEasingCurve.Type.OutCubic)

    def stop_active_fade(self) -> None:
        if self.active_tab_fade_anim is not None:
            try:
                self.active_tab_fade_anim.stop()
                self.active_tab_fade_anim.deleteLater()
            except RuntimeError:
                pass
            self.active_tab_fade_anim = None
        if self.active_fade_target is not None:
            try:
                self.active_fade_target.setGraphicsEffect(None)
            except RuntimeError:
                pass
            self.active_fade_target = None

    # ── Transiciones principales ──────────────────────────────────────────────
    def expand(self, tab_id: Optional[str] = None) -> None:
        w = self._win
        if w._paused_for_game:
            # Auto-recuperación si la isla quedó visible tras cerrarse el juego sin limpiar estado
            if w.isVisible() and not w.sys_monitor.is_active_game_process_alive(w.gaming.active_game_pid):
                w._paused_for_game = False
                w._gaming_mode_active = False
                w.gaming.sync_gaming_opacity()
            else:
                return
        w._hover_glow_anim.stop()
        w._glass.set_hover_glow(0.0)
        if w._gamer_hub_mode and tab_id is None and w._state != "expanded":
            w.open_game_bar()
            return
        w.vram_guard.set_live_hud(w._perf_overlay_enabled)
        if w._ui_mode == "full":
            created_full = w._hub_container is None
            w._ensure_full_hub()
            if created_full:
                w._sync_full_hub_state()
            w.switch_tab(tab_id or w._current_tab_id, animate=False)
        elif w._ui_mode == "minimal":
            w._ensure_minimal_hub()
            if tab_id:
                sub = tab_id if tab_id in w._minimal_hub.SUBTABS else "home"
                w._minimal_hub.switch_subtab(sub)

        if w._state == "expanded" and self.morph_anim.state() != QPropertyAnimation.State.Running:
            return
        w._reset_transient_overlay_state(clear_toast_text=True, reset_outside_ticks=True)
        w.gamepad_monitor.set_navigation_mode(False)
        if w._quick_ask_widget is not None:
            w._quick_ask_widget.setVisible(False)
        if w._game_bar_widget is not None:
            w._game_bar_widget.setVisible(False)
        if w._vram_alert_widget is not None:
            w._vram_alert_widget.setVisible(False)

        hwnd_rect, target_pill = self.window_geometry_for_state("expanded")
        start_rect = QRectF(self.current_rect)
        w.app_launch.cancel(restore_compact=False)
        self.morph_anim.stop()
        w._state = "expanded"
        self.morph_kind = "expand"
        self.raw_morph_progress = 0.0
        self.overlap_fade_started = False

        hub = w._ensure_minimal_hub() if w._ui_mode == "minimal" else w._ensure_full_hub()
        hub.setVisible(False)
        w._pill_clip_host.hide()
        if w._ui_mode == "minimal":
            w._sync_minimal_hub_state()
        self.capture_expand_snapshot(hub, target_pill)

        self.atomic_set_geometry(hwnd_rect, start_rect, start_rect, target_pill)
        w._animate_aura_mix()
        w._animate_oled_mix()
        self.update_snow_state()
        w._update_pulse_rate()

        self.start_morph(ANIM_EXPAND_MS, QEasingCurve.Type.OutCubic)
        w.activateWindow()
        w._sample_telemetry()
        w._telemetry_timer.start()

    def collapse(self) -> None:
        w = self._win
        if w._state in ("compact", "orb", "fullscreen_micro") and self.morph_anim.state() != QPropertyAnimation.State.Running:
            return
        self.last_collapse_mono = time.monotonic()
        w.app_launch.cancel(restore_compact=False)
        w._hover_glow_anim.stop()
        w._glass.set_hover_glow(0.0)
        w._hotkey_guard = False
        self.compact_resizing = False
        self.stop_active_fade()
        w._hover_timer.stop()
        w._leave_watch_timer.stop()
        w._telemetry_timer.stop()
        w._vram_alert_timer.stop()
        w.vram_guard.set_live_hud(w._perf_overlay_enabled)
        w.gamepad_monitor.set_navigation_mode(False)

        visible_w = next(
            (
                child
                for child in (
                    w._quick_ask_widget,
                    w._game_bar_widget,
                    w._vram_alert_widget,
                    w._minimal_hub,
                    w._hub_container,
                )
                if child is not None and child.isVisible()
            ),
            None,
        )
        self.capture_collapse_snapshot(visible_w)
        self.hide_all_child_widgets()
        w._toast_timer.stop()
        w._toast_title = ""
        w._toast_subtitle = ""
        w._toast_category = "info"
        w._toast_badge = ""
        w._outside_ticks = 0

        hwnd_rect, target_pill = self.window_geometry_for_state("compact")
        start_rect = QRectF(self.current_rect)
        self.morph_anim.stop()
        self.morph_kind = "collapse"
        self.raw_morph_progress = 0.0
        self.overlap_fade_started = False
        w._state = "compact"
        self.atomic_set_geometry(hwnd_rect, start_rect, start_rect, target_pill)
        w._sync_gamer_isolation()
        w._animate_aura_mix()
        if w._is_oled_music_compact():
            # Evita destello del color del álbum durante el colapso a píldora musical OLED
            w._oled_mix_anim.stop()
            w._oled_mix = 1.0
        else:
            w._animate_oled_mix()
        self.update_snow_state()
        w._update_pulse_rate()
        w._sync_gaming_opacity()
        self.start_morph(ANIM_COLLAPSE_MS, QEasingCurve.Type.OutCubic)

    def enter_orb_mode(self) -> None:
        w = self._win
        if w._state == "orb" and self.morph_anim.state() != QVariantAnimation.State.Running:
            return
        self.stop_active_fade()
        w.app_launch.cancel(restore_compact=False)
        w._hover_glow_anim.stop()
        w._glass.set_hover_glow(0.0)
        self.morph_anim.stop()
        self.compact_resizing = False
        w._hover_timer.stop()
        w._leave_watch_timer.stop()
        w._telemetry_timer.stop()
        w._toast_timer.stop()
        w._toast_title = ""
        w._toast_subtitle = ""

        visible_w = next(
            (
                child
                for child in (
                    w._quick_ask_widget,
                    w._game_bar_widget,
                    w._vram_alert_widget,
                    w._minimal_hub,
                    w._hub_container,
                )
                if child is not None and child.isVisible()
            ),
            None,
        )
        self.capture_collapse_snapshot(visible_w)
        self.hide_all_child_widgets()

        hwnd_rect, target_pill = self.window_geometry_for_state("orb")
        start_rect = QRectF(self.current_rect) if self.current_rect.width() > 0 else QRectF(target_pill)
        w._state = "orb"
        self.morph_kind = "to_orb"
        self.raw_morph_progress = 0.0
        self.overlap_fade_started = False
        w._orb_spin_last_mono = time.monotonic()
        self.update_snow_state()
        w._update_pulse_rate()
        self.atomic_set_geometry(hwnd_rect, start_rect, start_rect, target_pill)
        self.start_morph(ANIM_ORB_ENTER_MS, QEasingCurve.Type.Linear)
        w.update()

    def exit_orb_mode(self) -> None:
        w = self._win
        if w._state != "orb":
            return
        self.collapse_snapshot = None
        self.collapse_snapshot_rect = QRectF()
        hwnd_rect, target_pill = self.window_geometry_for_state("compact")
        start_rect = QRectF(self.current_rect) if self.current_rect.width() > 0 else QRectF(target_pill)
        self.morph_anim.stop()
        w._state = "compact"
        self.morph_kind = "from_orb"
        self.raw_morph_progress = 0.0
        self.overlap_fade_started = False
        self.atomic_set_geometry(hwnd_rect, start_rect, start_rect, target_pill)
        w._animate_oled_mix()
        w._update_pulse_rate()
        self.start_morph(ANIM_ORB_EXIT_MS, QEasingCurve.Type.OutCubic)
        w.update()

    def toggle_orb_mode(self) -> None:
        if self._win._state == "orb":
            self.exit_orb_mode()
        else:
            self.enter_orb_mode()

    def _finish_enter_fullscreen_micro(self) -> None:
        w = self._win
        if w._shutdown_done or w._paused_for_game or w._gaming_mode_active:
            return
        if self.pre_fs_state is None:
            self.pre_fs_state = "compact"
        visible_w = next(
            (
                child
                for child in (
                    w._quick_ask_widget,
                    w._game_bar_widget,
                    w._vram_alert_widget,
                    w._minimal_hub,
                    w._hub_container,
                )
                if child is not None and child.isVisible()
            ),
            None,
        )
        self.capture_collapse_snapshot(visible_w)
        self.hide_all_child_widgets()
        w._hover_timer.stop()
        w._leave_watch_timer.stop()
        w._telemetry_timer.stop()

        hwnd_rect, target_pill = self.window_geometry_for_state("fullscreen_micro")
        start_rect = QRectF(self.current_rect) if self.current_rect.width() > 0 else QRectF(target_pill)
        self.morph_anim.stop()
        self.compact_resizing = False
        w._state = "fullscreen_micro"
        self.morph_kind = "to_micro"
        self.raw_morph_progress = 0.0
        self.overlap_fade_started = False
        self.update_snow_state()
        w._update_pulse_rate()
        self.atomic_set_geometry(hwnd_rect, start_rect, start_rect, target_pill)
        self.start_morph(ANIM_MICRO_ENTER_MS, QEasingCurve.Type.OutCubic)
        w.update()

    def on_fullscreen_changed(self, is_fs: bool) -> None:
        w = self._win
        if (
            w._paused_for_game
            or w._gaming_mode_active
            or w._state in ("game_bar", "vram_alert")
            or w._fullscreen_behavior == "off"
        ):
            return
        if is_fs:
            if self.pre_fs_state is None:
                self.pre_fs_state = w._state if w._state in ("compact", "orb") else "compact"
            if w._state == "app_launch" and w.app_launch.active_event is not None:
                if w._fullscreen_behavior == "hide":
                    w.app_launch.upgrade_active_game_exit("crt_hide", on_complete=w.hide)
                    return
                if w._fullscreen_behavior == "micro":
                    _hw, micro_rect = self.window_geometry_for_state("fullscreen_micro")
                    w.app_launch.upgrade_active_game_exit(
                        "micro",
                        target_rect=micro_rect,
                        on_complete=self._finish_enter_fullscreen_micro,
                    )
                    return
            if w._state == "compact" and w.app_launch.animations_enabled and w._fullscreen_behavior in ("hide", "micro"):
                from app.services.app_launch_service import read_foreground_app_info

                fg_exe, fg_path, fg_title = read_foreground_app_info(int(w.winId()))
                if fg_exe:
                    if w._fullscreen_behavior == "hide":
                        if w.app_launch.trigger_for_fullscreen(
                            fg_exe, fg_path, fg_title, exit_mode="crt_hide", on_complete=w.hide
                        ):
                            return
                    else:
                        _hw, micro_rect = self.window_geometry_for_state("fullscreen_micro")
                        if w.app_launch.trigger_for_fullscreen(
                            fg_exe,
                            fg_path,
                            fg_title,
                            exit_mode="micro",
                            target_rect=micro_rect,
                            on_complete=self._finish_enter_fullscreen_micro,
                        ):
                            return
            if w._fullscreen_behavior == "hide":
                w.hide()
            elif w._fullscreen_behavior == "micro":
                self._finish_enter_fullscreen_micro()
        else:
            if w._state == "app_launch" and w.app_launch.exit_mode in ("crt_hide", "micro"):
                w.app_launch.cancel(restore_compact=True)
            restore = self.pre_fs_state or "compact"
            self.pre_fs_state = None
            if not w.isVisible():
                w.show()
            if w._state == "fullscreen_micro":
                self.collapse_snapshot = None
                self.collapse_snapshot_rect = QRectF()
                hwnd_rect, target_pill = self.window_geometry_for_state(restore)
                start_rect = QRectF(self.current_rect) if self.current_rect.width() > 0 else QRectF(target_pill)
                self.morph_anim.stop()
                self.compact_resizing = False
                w._post_micro_state = restore
                w._state = restore
                self.morph_kind = "from_micro"
                self.raw_morph_progress = 0.0
                self.overlap_fade_started = False
                self.atomic_set_geometry(hwnd_rect, start_rect, start_rect, target_pill)
                w._animate_oled_mix()
                w._update_pulse_rate()
                self.start_morph(ANIM_MICRO_EXIT_MS, QEasingCurve.Type.OutCubic)
                w.update()

    # ── Nieve ─────────────────────────────────────────────────────────────────
    def set_snow_effect(self, enabled: bool) -> None:
        w = self._win
        self.snow_effect = bool(enabled)
        w.storage.set_setting("snow_effect", self.snow_effect)
        self.update_snow_state()
        w.update()

    def update_snow_state(self) -> None:
        w = self._win
        active = bool(self.snow_effect and w._state == "expanded" and not w._paused_for_game)
        if active:
            if not self.snow_flakes:
                fw = max(180.0, float(self.current_rect.width() or EXPANDED_HUB_W))
                fh = max(100.0, float(self.current_rect.height() or EXPANDED_HUB_H))
                self.snow_flakes = [
                    [
                        random.uniform(16.0, fw - 16.0),
                        random.uniform(12.0, fh - 12.0),
                        random.uniform(1.4, 3.0),
                        random.uniform(0.55, 1.35),
                        random.uniform(-0.35, 0.35),
                        random.uniform(75.0, 175.0),
                    ]
                    for _ in range(26)
                ]
            if not self.snow_timer.isActive():
                self.snow_timer.start()
        else:
            if self.snow_timer.isActive():
                self.snow_timer.stop()
            if self.snow_flakes:
                self.snow_flakes.clear()

    def tick_snow(self) -> None:
        w = self._win
        if not self.snow_effect or w._state != "expanded" or w._paused_for_game:
            self.update_snow_state()
            return
        fw = max(180.0, float(self.current_rect.width()))
        fh = max(100.0, float(self.current_rect.height()))
        for f in self.snow_flakes:
            f[0] += f[4]
            f[1] += f[3]
            if f[1] > fh + 6.0:
                f[1] = 6.0
                f[0] = random.uniform(16.0, fw - 16.0)
            if f[0] < 12.0:
                f[0] = fw - 14.0
            elif f[0] > fw - 12.0:
                f[0] = 14.0
        w.update()

    # ── Motor de animación morph y fade ───────────────────────────────────────
    def maybe_start_overlap_fade(self) -> None:
        w = self._win
        if self.overlap_fade_started:
            return
        if w._state not in ("expanded", "quick_ask", "game_bar", "vram_alert"):
            return
        if self.morph_kind not in ("expand", "quick_ask", "game_bar", "vram_alert", "mode_switch"):
            return
        dur = max(1, self.morph_anim.duration())
        raw_t = (
            min(1.0, float(self.morph_anim.currentTime()) / float(dur))
            if self.morph_anim.state() == QPropertyAnimation.State.Running
            else self.raw_morph_progress
        )
        if raw_t < 0.28 and self.raw_morph_progress < 0.28:
            return
        # El cross-fade corre en paint_surface sobre expand_snapshot (sin QGraphicsOpacityEffect ni flash)
        self.overlap_fade_started = True

    def on_morph_tick(self, value: float) -> None:
        w = self._win
        t = max(0.0, min(1.0, float(value)))
        self.morph_progress = t
        self.raw_morph_progress = t
        kind = self.morph_kind
        if kind == "to_orb":
            k = spring_orb_bounce(t)
        elif kind == "game_bar":
            k = spring_game_open(t)
        elif kind == "expand":
            if self.morph_anim.state() == QPropertyAnimation.State.Running:
                dur = max(1, self.morph_anim.duration())
                raw_t = min(1.0, float(self.morph_anim.currentTime()) / float(dur))
                k = spring_expand(raw_t)
            else:
                k = t
        elif kind in ("to_micro", "from_micro"):
            k = spring_micro(t)
        else:
            # morph_anim ya aplica QEasingCurve.OutCubic (~200 ms); si es invocación directa, mantenemos linealidad segura
            k = t

        bounds = QRectF(0.0, 0.0, float(max(1, w.width())), float(max(1, w.height())))
        self.current_rect = lerp_rect_clamped(self.start_rect, self.target_rect, k, bounds)
        # Llamada a través de la fachada para mantener compatibilidad con spies en tests
        w._maybe_start_overlap_fade()
        w.update()

    def on_morph_finished(self) -> None:
        w = self._win
        was_compact_resize = self.compact_resizing
        finished_kind = self.morph_kind
        self.compact_resizing = False
        self.collapse_snapshot = None
        self.collapse_snapshot_rect = QRectF()
        self.expand_snapshot = None
        self.expand_snapshot_rect = QRectF()
        self.morph_kind = ""
        self.morph_progress = 1.0
        self.raw_morph_progress = 1.0
        self.current_rect = QRectF(self.target_rect)

        if w._state == "expanded":
            hub = w._ensure_minimal_hub() if w._ui_mode == "minimal" else w._ensure_full_hub()
            self.position_child_widget(hub, self.current_rect)
            hub.setGraphicsEffect(None)
            hub.setVisible(True)
            w._pill_clip_host.show()
            if w._ui_mode == "minimal" and hasattr(hub, "nav_capsule"):
                QTimer.singleShot(0, hub.nav_capsule, hub.nav_capsule.sync_to_active)
            elif w._ui_mode == "full" and getattr(w, "nav_capsule", None) is not None:
                QTimer.singleShot(0, w.nav_capsule, w.nav_capsule.sync_to_active)
            w._outside_ticks = 0
            w._leave_watch_timer.start()
        elif w._state == "quick_ask":
            qa = w._ensure_quick_ask_widget()
            self.position_child_widget(qa, self.current_rect)
            qa.setGraphicsEffect(None)
            qa.setVisible(True)
            w._pill_clip_host.show()
            w._outside_ticks = 0
            w._leave_watch_timer.start()
        elif w._state == "game_bar":
            gb = w._ensure_game_bar_widget()
            self.position_child_widget(gb, self.current_rect)
            gb.setGraphicsEffect(None)
            gb.setVisible(True)
            w._pill_clip_host.show()
            gb.setFocus()
        elif w._state == "vram_alert":
            va = w._ensure_vram_alert_widget()
            self.position_child_widget(va, self.current_rect)
            va.setGraphicsEffect(None)
            va.setVisible(True)
            w._pill_clip_host.show()
        elif w._state == "orb":
            w._pill_clip_host.hide()
            if finished_kind == "to_orb":
                w._trigger_orb_pulse()
            QTimer.singleShot(600, w, w._trim_if_compact)
        elif w._state == "compact":
            w._pill_clip_host.hide()
            if w._paused_for_game and w._game_bar_over_paused_game:
                w._game_bar_over_paused_game = False
                w.hide()
                return
            if not was_compact_resize and finished_kind == "collapse":
                self.last_collapse_mono = time.monotonic()
            w._animate_oled_mix()
            _cur_hwnd, cur_pill = self.window_geometry_for_state("compact")
            if (
                abs(cur_pill.width() - self.current_rect.width()) >= 2.0
                or abs(cur_pill.height() - self.current_rect.height()) > 1.5
            ):
                QTimer.singleShot(0, w, w._refresh_compact_geometry)
            QTimer.singleShot(1500, w, w._trim_if_compact)
        self.overlap_fade_started = False
        w._update_pulse_rate()
        w.update()

    def fade_in_widget(self, target: QWidget, duration_ms: int = ANIM_TAB_FADE_MS) -> None:
        self.stop_active_fade()
        effect = QGraphicsOpacityEffect(target)
        effect.setOpacity(0.0)
        target.setGraphicsEffect(effect)
        target.setVisible(True)
        self.active_fade_target = target

        anim = QVariantAnimation(self)
        anim.setDuration(duration_ms)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        def _on_val(v: float) -> None:
            if self.active_tab_fade_anim is anim and target.graphicsEffect() is effect:
                effect.setOpacity(float(v))

        def _cleanup() -> None:
            if self.active_tab_fade_anim is anim:
                self.active_tab_fade_anim = None
                self.active_fade_target = None
                target.setGraphicsEffect(None)
            anim.deleteLater()

        anim.valueChanged.connect(_on_val)
        anim.finished.connect(_cleanup)
        self.active_tab_fade_anim = anim
        anim.start()

    # ── Pipeline de pintado QPainter ──────────────────────────────────────────
    def paint_event(self, event) -> None:
        w = self._win
        p = QPainter(w)
        try:
            anim_running = (
                self.morph_anim.state() == QPropertyAnimation.State.Running
                or bool(self.morph_kind)
                or w._state == "app_launch"
            )
            # Limpiar explícitamente el backing store alfa para impedir ghosting/estelas en morph
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
            if (
                not anim_running
                and self.current_rect == self.last_painted_rect
                and event is not None
                and not event.rect().isEmpty()
            ):
                p.fillRect(event.rect(), Qt.GlobalColor.transparent)
            else:
                p.fillRect(0, 0, w.width(), w.height(), Qt.GlobalColor.transparent)
                self.last_painted_rect = QRectF(self.current_rect)
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
            self.paint_surface(p, w.width(), w.height())
        finally:
            p.end()

    def paint_compact_contents(
        self,
        p: QPainter,
        draw_rect: QRectF,
        pill_theme: ThemeSpec,
        pomo_prog: float,
        wave_cols: tuple[QColor, QColor],
        shelf_cnt: int,
        opacity: float,
        r_val: float,
        toast_t: str = "",
        toast_s: str = "",
    ) -> None:
        w = self._win
        if opacity <= 0.01:
            return
        p.save()
        clip = QPainterPath()
        clip.addRoundedRect(draw_rect, r_val, r_val)
        p.setClipPath(clip)
        p.setOpacity(max(0.0, min(1.0, opacity)))
        toast_prog = 0.0
        if toast_t and w._toast_duration_ms > 0:
            elapsed_ms = (time.monotonic() - w._toast_started_mono) * 1000.0
            toast_prog = max(0.0, min(1.0, 1.0 - elapsed_ms / float(w._toast_duration_ms)))
        paint_compact_pill_content(
            painter=p,
            pill_rect=draw_rect,
            theme=pill_theme,
            media=w.media.snapshot,
            artwork=w.media.artwork,
            active_lyric=w._active_lyric_line,
            weather=w.weather.current_weather if w._modules["weather"] else {},
            pomo_running=bool(w._modules["pomodoro"] and w.pomodoro.is_running),
            pomo_text=w.pomodoro.formatted_time(),
            pomo_progress=pomo_prog,
            next_event_title="",
            anim_phase=w._anim_phase,
            toast_title=toast_t,
            toast_subtitle=toast_s,
            unread_notifs=w.notifications.unread_count,
            show_lyrics=w._show_lyrics,
            wave_colors=wave_cols,
            wave_level=w._wave_level,
            audio_peak=w._audio_peak,
            radius=r_val,
            font_scale=w._font_scale,
            drag_hover=w._drag_hover_visual,
            lyric_alpha=w._lyric_fade,
            shelf_count=shelf_cnt,
            clip_pulse=w._clip_pulse,
            drag_pos_x=w._drag_local_pos.x(),
            gaming_mode=w._gaming_mode_active,
            toast_category=w._toast_category if toast_t else "info",
            toast_badge=w._toast_badge if toast_t else "",
            toast_progress=toast_prog,
            download_info=w._active_download,
            audio_bands=w._audio_bands,
            beat_energy=w._audio_beat,
            audio_intensity=w._music_aura_intensity / 100.0,
            toast_actions=w._toast_actions if toast_t else None,
            toast_hovered_idx=w._toast_hovered_idx if toast_t else -1,
            context_label=w._current_context.label if w._contextual_mode else "",
            context_icon=w._current_context.icon_name if w._contextual_mode else "",
            context_accent=w._current_context.accent_hex if w._contextual_mode else "",
            pending_todos=w._pending_todos_count,
        )
        p.restore()

    def paint_collapse_snapshot_layer(self, p: QPainter, draw_rect: QRectF, opacity: float, r_val: float) -> None:
        if self.collapse_snapshot is None or self.collapse_snapshot.isNull() or opacity <= 0.01:
            return
        p.save()
        clip = QPainterPath()
        clip.addRoundedRect(draw_rect, r_val, r_val)
        p.setClipPath(clip)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        p.setOpacity(max(0.0, min(1.0, opacity)))
        p.drawPixmap(self.collapse_snapshot_rect.topLeft(), self.collapse_snapshot)
        p.restore()

    def paint_expand_snapshot_layer(self, p: QPainter, draw_rect: QRectF, opacity: float, r_val: float) -> None:
        if self.expand_snapshot is None or self.expand_snapshot.isNull() or opacity <= 0.01:
            return
        p.save()
        clip = QPainterPath()
        clip.addRoundedRect(draw_rect, r_val, r_val)
        p.setClipPath(clip)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        p.setOpacity(max(0.0, min(1.0, opacity)))
        top_pad = 0.0 if self._win._is_notch_mode else 6.0
        dx = draw_rect.center().x() - self.expand_snapshot_rect.width() * 0.5
        dy = draw_rect.top() + top_pad
        p.drawPixmap(QPointF(dx, dy), self.expand_snapshot)
        p.restore()

    def paint_special_morph_transition(
        self,
        p: QPainter,
        draw_rect: QRectF,
        pill_theme: ThemeSpec,
        pomo_prog: float,
        wave_cols: tuple[QColor, QColor],
        shelf_cnt: int,
        t_prog: float,
        r_pill: float,
        r_hub: float,
        r_orb: float,
    ) -> bool:
        """Pinta transiciones orb/micro y devuelve True si completó el frame."""
        w = self._win
        if self.morph_kind == "to_orb":
            r_start = r_hub if self.collapse_snapshot is not None else r_pill
            radius = r_start + (r_orb - r_start) * t_prog
            if t_prog < 0.72:
                p.save()
                p.setOpacity(max(0.0, 1.0 - t_prog / 0.72))
                w._glass.paint_island_shell(
                    painter=p,
                    rect=draw_rect,
                    radius=radius,
                    theme=pill_theme,
                    is_compact=True,
                    glass_opacity=w._glass_opacity / 100.0,
                    aura_strength=1.0,
                    oled_mix=w._oled_mix,
                    gaming_oled=w._gaming_mode_active,
                )
                p.restore()
            if t_prog < 0.45:
                fade_out = 1.0 - t_prog / 0.45
                if self.collapse_snapshot is not None:
                    self.paint_collapse_snapshot_layer(p, draw_rect, fade_out, radius)
                else:
                    self.paint_compact_contents(p, draw_rect, pill_theme, pomo_prog, wave_cols, shelf_cnt, fade_out, radius)
            if t_prog >= 0.35:
                p.save()
                p.setOpacity(min(1.0, (t_prog - 0.35) / 0.65))
                paint_orb_content(
                    painter=p,
                    orb_rect=draw_rect,
                    theme=pill_theme,
                    media=w.media.snapshot,
                    artwork=w.media.artwork,
                    unread_notifs=w.notifications.unread_count,
                    aura_colors=w._glass.aura_colors(),
                    drag_hover=w._drag_hover_visual,
                    hover_glow=w._glass._hover_glow,
                    anim_phase=w._anim_phase,
                    pulse_ring=0.0,
                    spin_angle=w._orb_spin_angle,
                )
                p.restore()
            return True

        if self.morph_kind == "from_orb":
            radius = r_orb + (r_pill - r_orb) * t_prog
            if t_prog > 0.25:
                p.save()
                p.setOpacity(min(1.0, (t_prog - 0.25) / 0.75))
                w._glass.paint_island_shell(
                    painter=p,
                    rect=draw_rect,
                    radius=radius,
                    theme=pill_theme,
                    is_compact=True,
                    glass_opacity=w._glass_opacity / 100.0,
                    aura_strength=1.0,
                    oled_mix=w._oled_mix,
                    gaming_oled=w._gaming_mode_active,
                )
                p.restore()
            if t_prog < 0.45:
                p.save()
                p.setOpacity(max(0.0, 1.0 - t_prog / 0.45))
                paint_orb_content(
                    painter=p,
                    orb_rect=draw_rect,
                    theme=pill_theme,
                    media=w.media.snapshot,
                    artwork=w.media.artwork,
                    unread_notifs=w.notifications.unread_count,
                    aura_colors=w._glass.aura_colors(),
                    drag_hover=w._drag_hover_visual,
                    hover_glow=w._glass._hover_glow,
                    anim_phase=w._anim_phase,
                    pulse_ring=0.0,
                    spin_angle=w._orb_spin_angle,
                )
                p.restore()
            if t_prog >= 0.40:
                self.paint_compact_contents(
                    p,
                    draw_rect,
                    pill_theme,
                    pomo_prog,
                    wave_cols,
                    shelf_cnt,
                    min(1.0, (t_prog - 0.40) / 0.60),
                    radius,
                )
            return True

        if self.morph_kind == "to_micro":
            radius = min(draw_rect.height() / 2.0, r_pill)
            if t_prog < 0.75:
                p.save()
                p.setOpacity(max(0.0, 1.0 - t_prog / 0.75))
                w._glass.paint_island_shell(
                    painter=p,
                    rect=draw_rect,
                    radius=radius,
                    theme=pill_theme,
                    is_compact=True,
                    glass_opacity=w._glass_opacity / 100.0,
                    aura_strength=1.0,
                    oled_mix=w._oled_mix,
                    gaming_oled=w._gaming_mode_active,
                )
                p.restore()
            if t_prog < 0.40:
                fade_out = 1.0 - t_prog / 0.40
                if self.collapse_snapshot is not None:
                    self.paint_collapse_snapshot_layer(p, draw_rect, fade_out, radius)
                else:
                    self.paint_compact_contents(p, draw_rect, pill_theme, pomo_prog, wave_cols, shelf_cnt, fade_out, radius)
            if t_prog >= 0.35:
                paint_fullscreen_micro(p, draw_rect, w._theme, opacity=min(1.0, (t_prog - 0.35) / 0.65))
            return True

        if self.morph_kind == "from_micro":
            radius = min(draw_rect.height() / 2.0, 22.0)
            if w._state == "orb":
                if t_prog < 0.35:
                    paint_fullscreen_micro(p, draw_rect, w._theme, opacity=1.0 - t_prog / 0.35)
                if t_prog >= 0.30:
                    p.save()
                    p.setOpacity(min(1.0, (t_prog - 0.30) / 0.70))
                    paint_orb_content(
                        painter=p,
                        orb_rect=draw_rect,
                        theme=pill_theme,
                        media=w.media.snapshot,
                        artwork=w.media.artwork,
                        unread_notifs=w.notifications.unread_count,
                        aura_colors=w._glass.aura_colors(),
                        spin_angle=w._orb_spin_angle,
                    )
                    p.restore()
                return True
            if t_prog > 0.20:
                p.save()
                p.setOpacity(min(1.0, (t_prog - 0.20) / 0.80))
                w._glass.paint_island_shell(
                    painter=p,
                    rect=draw_rect,
                    radius=radius,
                    theme=pill_theme,
                    is_compact=True,
                    glass_opacity=w._glass_opacity / 100.0,
                    aura_strength=1.0,
                    oled_mix=w._oled_mix,
                    gaming_oled=w._gaming_mode_active,
                )
                p.restore()
            if t_prog < 0.35:
                paint_fullscreen_micro(p, draw_rect, w._theme, opacity=1.0 - t_prog / 0.35)
            if t_prog >= 0.35:
                self.paint_compact_contents(
                    p,
                    draw_rect,
                    pill_theme,
                    pomo_prog,
                    wave_cols,
                    shelf_cnt,
                    min(1.0, (t_prog - 0.35) / 0.65),
                    radius,
                )
            return True

        return False

    def paint_surface(self, p: QPainter, surf_w: int, surf_h: int) -> None:
        w = self._win
        anim_running = self.morph_anim.state() == QPropertyAnimation.State.Running
        is_animating = anim_running or bool(self.morph_kind)
        t_prog = self.raw_morph_progress if anim_running else (0.0 if self.morph_kind else 1.0)
        eff_theme = w._effective_theme()
        media_theme = w._media_theme()
        pill_theme = w._pill_theme()

        if w._state == "orb" and not is_animating:
            paint_orb_content(
                painter=p,
                orb_rect=self.current_rect,
                theme=pill_theme,
                media=w.media.snapshot,
                artwork=w.media.artwork,
                unread_notifs=w.notifications.unread_count,
                aura_colors=w._glass.aura_colors(),
                drag_hover=w._drag_hover_visual,
                hover_glow=w._glass._hover_glow,
                anim_phase=w._anim_phase,
                pulse_ring=w._orb_pulse,
                spin_angle=w._orb_spin_angle,
            )
            return

        if w._state == "fullscreen_micro" and not is_animating:
            paint_fullscreen_micro(p, self.current_rect, w._theme)
            return

        if w._state == "app_launch" and w.app_launch.active_event is not None:
            frame = compute_app_launch_frame(
                progress=w.app_launch.progress,
                mode=w.app_launch.active_event.mode,
                return_style=w.app_launch.return_style,
                start_rect=w.app_launch.start_rect,
                badge_rect=w.app_launch.badge_rect,
                expanded_rect=w.app_launch.expanded_rect,
                end_rect=w.app_launch.end_rect,
                exit_mode=w.app_launch.exit_mode,
            )
            if frame.get("show_normal_content") and float(frame.get("normal_opacity", 0.0)) > 0.01:
                pomo_prog_l = (
                    (w.pomodoro.remaining_sec / w.pomodoro.total_sec)
                    if w.pomodoro.total_sec > 0
                    else 0.0
                )
                wave_cols_l = w._glass.aura_colors()
                shelf_cnt_l = len(w.shelf_ocr.items) if w._modules["shelf"] else 0
                n_rect: QRectF = frame["draw_rect"]  # type: ignore[assignment]
                n_rad = min(n_rect.height() * 0.5, 22.0)
                n_sx = float(frame.get("scale_x", 1.0))
                n_sy = float(frame.get("scale_y", 1.0))
                n_op = max(0.0, min(1.0, float(frame.get("normal_opacity", 1.0))))
                p.save()
                p.setOpacity(n_op)
                if abs(n_sx - 1.0) > 0.002 or abs(n_sy - 1.0) > 0.002:
                    nc = n_rect.center()
                    p.translate(nc)
                    p.scale(n_sx, n_sy)
                    p.translate(-nc)
                w._glass.paint_island_shell(
                    painter=p,
                    rect=n_rect,
                    radius=n_rad,
                    theme=pill_theme,
                    is_compact=True,
                    glass_opacity=w._glass_opacity / 100.0,
                    aura_strength=1.0,
                    oled_mix=1.0 if self.is_lyric_compact_active() else 0.0,
                    gaming_oled=False,
                    audio_intensity=w._music_aura_intensity / 100.0,
                )
                self.paint_compact_contents(
                    p, n_rect, pill_theme, pomo_prog_l, wave_cols_l, shelf_cnt_l, 1.0, n_rad
                )
                p.restore()
            paint_app_launch_pill(
                p,
                frame,
                w.app_launch.active_event,
                pill_theme,
                w._font_scale,
                icon_pixmap=w.app_launch.preloaded_icon,
            )
            return

        draw_rect = self.current_rect
        if w._click_pulse > 0.005:
            dx = 2.5 * w._click_pulse
            dy = 1.6 * w._click_pulse
            draw_rect = draw_rect.adjusted(dx, dy, -dx, -dy)
        pomo_prog = (
            (w.pomodoro.remaining_sec / w.pomodoro.total_sec)
            if w.pomodoro.total_sec > 0
            else 0.0
        )
        wave_cols = (
            (QColor(eff_theme.accent), QColor(eff_theme.accent).darker(135))
            if w._gaming_mode_active
            else w._glass.aura_colors()
        )
        shelf_cnt = len(w.shelf_ocr.items) if w._modules["shelf"] else 0

        r_pill = min(draw_rect.height() / 2.0, 22.0)
        r_hub = float(eff_theme.corner_radius)
        r_orb = min(draw_rect.width(), draw_rect.height()) / 2.0

        # Transiciones especiales: Modo Bolita y Pantalla Completa
        if is_animating and self.paint_special_morph_transition(
            p, draw_rect, pill_theme, pomo_prog, wave_cols, shelf_cnt, t_prog, r_pill, r_hub, r_orb
        ):
            return

        is_compact_like = w._state in ("compact", "toast")
        collapsing_non_oled = bool(
            is_animating and self.morph_kind == "collapse" and not w._is_oled_music_compact()
        )
        use_compact_shell = is_compact_like and not collapsing_non_oled
        if w._state == "quick_ask" and not is_animating:
            radius = 24.0
        elif is_animating and self.morph_kind == "expand":
            radius = r_pill + (r_hub - r_pill) * t_prog
        elif is_animating and self.morph_kind == "collapse":
            radius = r_hub + (r_pill - r_hub) * t_prog
        elif is_animating and self.morph_kind in ("quick_ask", "game_bar", "vram_alert"):
            target_r = 24.0 if self.morph_kind == "quick_ask" else 20.0
            radius = r_pill + (target_r - r_pill) * t_prog
        elif is_animating and self.morph_kind == "mode_switch":
            radius = r_hub
        elif w._state in ("game_bar", "vram_alert"):
            radius = 20.0
        elif is_compact_like:
            radius = r_pill
        else:
            radius = r_hub

        is_gaming_surface = bool(
            w._gaming_mode_active
            or w._state in ("game_bar", "vram_alert")
            or (is_animating and self.morph_kind in ("game_bar", "vram_alert"))
        )
        if is_gaming_surface:
            shell_theme = w._oled_gaming_theme()
            shell_aura_strength = 0.0
        elif use_compact_shell:
            # La píldora compacta siempre hereda el estilo de Aura del Álbum
            shell_theme = pill_theme
            shell_aura_strength = 1.0
        else:
            shell_theme = (
                media_theme
                if (w._aura_enabled() and w._aura_strength > 0.001)
                else eff_theme
            )
            shell_aura_strength = w._aura_strength if w._aura_enabled() else 1.0

        aura_reactive = bool(
            use_compact_shell
            and not is_gaming_surface
            and (not is_animating or self.compact_resizing)
            and w.media.snapshot.source != "none"
            and w._audio_reactive_waves
            and (
                w.media.snapshot.is_playing
                or w._aura_bass > 0.006
                or w._aura_mid > 0.006
                or w._aura_high > 0.006
            )
        )
        w._glass.paint_island_shell(
            painter=p,
            rect=draw_rect,
            radius=radius,
            theme=shell_theme,
            is_compact=use_compact_shell,
            glass_opacity=w._glass_opacity / 100.0,
            aura_strength=shell_aura_strength,
            oled_mix=w._oled_mix if (use_compact_shell and not is_gaming_surface) else 0.0,
            drop_burst=w._drop_burst,
            clip_pulse=w._clip_pulse,
            gaming_oled=is_gaming_surface,
            click_pulse=w._click_pulse,
            audio_bass=w._aura_bass,
            audio_mid=w._aura_mid,
            audio_high=w._aura_high,
            audio_phase=w._aura_drift_phase,
            audio_reactive=aura_reactive,
            audio_intensity=w._music_aura_intensity / 100.0,
        )

        # Efecto Nieve opcional (solo cuando está activo y expandido)
        if self.snow_effect and w._state == "expanded" and self.snow_flakes and not is_animating:
            p.save()
            clip = QPainterPath()
            clip.addRoundedRect(draw_rect, radius, radius)
            p.setClipPath(clip)
            p.setPen(Qt.PenStyle.NoPen)
            snow_rgb = (255, 255, 255) if w._theme.is_dark else (120, 150, 210)
            for fx, fy, fr, _vy, _vx, alpha in self.snow_flakes:
                p.setBrush(QColor(snow_rgb[0], snow_rgb[1], snow_rgb[2], int(alpha)))
                p.drawEllipse(QRectF(draw_rect.left() + fx, draw_rect.top() + fy, fr * 2, fr * 2))
            p.restore()

        if is_animating and self.morph_kind == "mode_switch":
            if t_prog < 0.40:
                self.paint_collapse_snapshot_layer(p, draw_rect, 1.0 - t_prog / 0.40, radius)
            if t_prog >= 0.35:
                self.paint_expand_snapshot_layer(p, draw_rect, min(1.0, (t_prog - 0.35) / 0.65), radius)
            return

        if is_animating and self.morph_kind == "collapse":
            if t_prog < 0.42:
                self.paint_collapse_snapshot_layer(p, draw_rect, 1.0 - t_prog / 0.42, radius)
            if t_prog > 0.48:
                self.paint_compact_contents(
                    p,
                    draw_rect,
                    pill_theme,
                    pomo_prog,
                    wave_cols,
                    shelf_cnt,
                    min(1.0, (t_prog - 0.48) / 0.52),
                    radius,
                )
            return

        if is_animating and self.morph_kind in ("expand", "game_bar", "vram_alert", "quick_ask"):
            if t_prog < 0.32:
                self.paint_compact_contents(
                    p,
                    draw_rect,
                    pill_theme,
                    pomo_prog,
                    wave_cols,
                    shelf_cnt,
                    1.0 - t_prog / 0.32,
                    radius,
                )
            if t_prog >= 0.28:
                self.paint_expand_snapshot_layer(p, draw_rect, min(1.0, (t_prog - 0.28) / 0.72), radius)
            return

        if is_animating and self.morph_kind == "toast":
            fade_a = max(0.0, min(1.0, (t_prog - 0.15) / 0.85))
            if fade_a > 0.01:
                self.paint_compact_contents(
                    p,
                    draw_rect,
                    pill_theme,
                    pomo_prog,
                    wave_cols,
                    shelf_cnt,
                    fade_a,
                    radius,
                    toast_t=w._toast_title if w._state == "toast" else "",
                    toast_s=w._toast_subtitle if w._state == "toast" else "",
                )
            return

        if is_compact_like and (not is_animating or self.compact_resizing):
            self.paint_compact_contents(
                p,
                draw_rect,
                pill_theme,
                pomo_prog,
                wave_cols,
                shelf_cnt,
                1.0,
                radius,
                toast_t=w._toast_title if w._state == "toast" else "",
                toast_s=w._toast_subtitle if w._state == "toast" else "",
            )

    # ── Ciclo de vida ─────────────────────────────────────────────────────────
    def shutdown(self) -> None:
        self.collapse_snapshot = None
        self.expand_snapshot = None
        self.snow_flakes.clear()
        try:
            self.snow_timer.stop()
        except Exception as exc:
            log.warning("Error deteniendo snow_timer: %s", exc)
        try:
            self.morph_anim.stop()
        except Exception as exc:
            log.warning("Error deteniendo morph_anim: %s", exc)
        try:
            self.stop_active_fade()
        except Exception as exc:
            log.warning("Error en stop_active_fade: %s", exc)
