"""Controlador de Drag & Drop, Estante Flotante y efecto burst al soltar archivos/texto."""

from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from PySide6.QtCore import QPointF, QTimer
from PySide6.QtGui import QGuiApplication

if TYPE_CHECKING:
    from app.ui.island_window import IslandWindow


class DragDropController:
    """Gestiona eventos drag/drop hacia el Estante Flotante, pegado rápido y burbuja de suelta."""

    def __init__(self, window: IslandWindow) -> None:
        self._win = window

    def sync_minimal_drag_pos(self, window_pos: QPointF) -> None:
        w = self._win
        if w._minimal_hub is not None and w._minimal_hub.isVisible():
            mapped = w._minimal_hub.shelf_page.mapFrom(w, window_pos.toPoint())
            w._minimal_hub.set_drag_pos(QPointF(mapped))

    def handle_drag_enter(self, event) -> None:
        w = self._win
        if not w._modules.get("shelf", True) or w._outgoing_drag_active or event.source() is not None:
            event.ignore()
            return
        mime = event.mimeData()
        if mime.hasUrls() or mime.hasImage() or mime.hasText():
            w._drag_drop_in_progress = True
            w._drag_hover_visual = True
            w._drag_local_pos = QPointF(event.position())
            event.acceptProposedAction()
            if w._state in ("compact", "orb", "app_launch"):
                if w._state == "app_launch":
                    w.app_launch.cancel(restore_compact=False)
                if w._state in ("orb", "app_launch"):
                    w._state = "compact"
                w._refresh_compact_geometry()
                w._update_pulse_rate()
                w.update()
                QTimer.singleShot(120, w, w._open_shelf_on_drag)
            elif w._state == "expanded":
                if w._ui_mode == "minimal":
                    hub = w._ensure_minimal_hub()
                    hub.switch_subtab("shelf")
                    hub.set_drag_active(True)
                    self.sync_minimal_drag_pos(w._drag_local_pos)
                else:
                    w.switch_tab("shelf")
                w.update()

    def handle_drag_move(self, event) -> None:
        w = self._win
        if w._outgoing_drag_active or event.source() is not None:
            event.ignore()
            return
        if w._drag_drop_in_progress:
            w._drag_local_pos = QPointF(event.position())
            self.sync_minimal_drag_pos(w._drag_local_pos)
            event.acceptProposedAction()
            w.update()

    def open_shelf_on_drag(self) -> None:
        w = self._win
        if not w._drag_drop_in_progress or w._outgoing_drag_active:
            return
        w._drag_hover_visual = False
        if w._ui_mode == "minimal":
            w.expand("shelf")
            if w._minimal_hub is not None:
                w._minimal_hub.set_drag_active(True)
                self.sync_minimal_drag_pos(w._drag_local_pos)
        else:
            w.expand("shelf")

    def handle_drag_leave(self, _event) -> None:
        w = self._win
        w._drag_drop_in_progress = False
        w._drag_hover_visual = False
        w._drag_local_pos = QPointF(-1.0, -1.0)
        if w._minimal_hub is not None:
            w._minimal_hub.set_drag_active(False)
        if w._state == "compact":
            w._refresh_compact_geometry()
            w._update_pulse_rate()
        w.update()

    def handle_drop(self, event) -> None:
        w = self._win
        if not w._modules.get("shelf", True) or w._outgoing_drag_active or event.source() is not None:
            event.ignore()
            return
        drop_pos = QPointF(event.position())
        w._drag_drop_in_progress = False
        w._drag_hover_visual = False
        w._drag_local_pos = QPointF(-1.0, -1.0)
        if w._minimal_hub is not None:
            w._minimal_hub.set_drag_active(False)
        mime = event.mimeData()
        summary = ""
        if mime.hasUrls():
            paths = [u.toLocalFile() for u in mime.urls() if u.isLocalFile()]
            if paths:
                added = w.shelf_ocr.add_files(paths)
                if added:
                    summary = f"{added} archivo(s) agregado(s)"
        elif mime.hasImage():
            img = mime.imageData()
            if img is not None and w.shelf_ocr.add_image(img) is not None:
                summary = "Imagen agregada al estante"
        elif mime.hasText():
            if w.shelf_ocr.add_text_snippet(mime.text()) is not None:
                summary = "Texto guardado en estante"

        if summary:
            self.trigger_drop_burst(drop_pos)
            if w._ui_mode == "minimal":
                if w._state != "expanded":
                    w.expand("shelf")
                else:
                    w._ensure_minimal_hub().switch_subtab("shelf")
                if w._minimal_hub is not None:
                    local_pos = QPointF(
                        w._minimal_hub.shelf_page.mapFrom(w, drop_pos.toPoint())
                    )
                    w._minimal_hub.trigger_drop_burst(local_pos)
            else:
                w.show_toast("Estante Flotante", summary)
            event.acceptProposedAction()

    def on_drop_burst_tick(self, val: float) -> None:
        w = self._win
        w._drop_burst = float(val)
        w.update()

    def trigger_drop_burst(self, pos: Optional[QPointF] = None) -> None:
        w = self._win
        if pos is not None and pos.x() >= 0 and pos.y() >= 0:
            w._drop_burst_pos = QPointF(pos)
        else:
            w._drop_burst_pos = QPointF(w._current_rect.center())
        w._drop_burst_anim.stop()
        w._drop_burst_anim.start()

    def set_outgoing_drag_state(self, active: bool) -> None:
        w = self._win
        active = bool(active)
        w._outgoing_drag_active = active
        w._suppress_auto_collapse = active
        w.setAcceptDrops(not active)
        w._drag_drop_in_progress = False
        w._drag_hover_visual = False
        w._drag_local_pos = QPointF(-1.0, -1.0)
        if w._minimal_hub is not None:
            w._minimal_hub.set_drag_active(False)
        w.update()

    def on_shelf_changed(self) -> None:
        w = self._win
        if w._minimal_hub is not None:
            w._minimal_hub.refresh_shelf()
        if w._state == "compact":
            w._refresh_compact_geometry()
            w.update()

    def send_recent_clip_to_shelf(self) -> None:
        w = self._win
        if not w._recent_clip:
            return
        kind = w._recent_clip.get("item_type", "text")
        added = False
        if kind == "image":
            img_path = str(w._recent_clip.get("image_path") or "")
            if img_path:
                added = w.shelf_ocr.add_files([img_path]) > 0
        else:
            txt = str(w._recent_clip.get("content_text") or "")
            if txt.strip():
                added = w.shelf_ocr.add_text_snippet(txt) is not None
        if added:
            self.trigger_drop_burst()
            if w._ui_mode == "minimal":
                w._ensure_minimal_hub()
                w._minimal_hub.switch_subtab("shelf")
                w._minimal_hub.trigger_drop_burst()
            else:
                w.show_toast("Estante Flotante", "Guardado desde portapapeles")

    def paste_to_shelf_from_clipboard(self) -> bool:
        w = self._win
        cb = QGuiApplication.clipboard()
        if cb is None:
            return False
        mime = cb.mimeData()
        if mime is None:
            return False
        summary = ""
        if mime.hasUrls():
            paths = [u.toLocalFile() for u in mime.urls() if u.isLocalFile()]
            if paths:
                added = w.shelf_ocr.add_files(paths)
                if added:
                    summary = f"{added} archivo(s) pegado(s)"
        elif mime.hasImage():
            img = cb.image()
            if not img.isNull() and w.shelf_ocr.add_image(img) is not None:
                summary = "Imagen pegada en Estante"
        if not summary:
            return False
        self.trigger_drop_burst(w._current_rect.center())
        if w._ui_mode == "minimal":
            w._ensure_minimal_hub()
            w._minimal_hub.switch_subtab("shelf")
            w._minimal_hub.trigger_drop_burst()
        else:
            w.switch_tab("shelf")
            w.show_toast("Estante Flotante", summary)
        return True
