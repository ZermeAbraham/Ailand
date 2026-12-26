"""Píldora de consulta rápida Spotlight (Ctrl+Alt+Espacio): conversor local instantáneo + Gemini API."""

from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import QEvent, QTimer, Qt, Signal
from PySide6.QtGui import QAction, QGuiApplication
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from app.icons import draw_file_type_pixmap, get_icon
from app.services.converter_service import ConversionResult, SmartConverterService
from app.services.gemini_service import GeminiService
from app.services.local_search_service import (
    LocalFileMatch,
    LocalFileSearchService,
    open_local_path,
    reveal_local_path,
)
from app.themes import ThemeSpec, accent_foreground_color, build_stylesheet
from app.ui.design_widgets import ElidedLabel
from app.ui.markdown_view import MarkdownMessageWidget

_MAX_PROMPT_HISTORY = 30
_HISTORY_KEY = "quick_ask_prompt_history"


class _ClickableFileRow(QFrame):
    """Fila de resultado de búsqueda local que abre el archivo o carpeta al hacer clic."""

    def __init__(self, on_click: Callable[[], None], parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._on_click = on_click
        self.setObjectName("FlatRow")
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            child = self.childAt(event.position().toPoint())
            if not isinstance(child, QPushButton):
                self._on_click()
                event.accept()
                return
        super().mousePressEvent(event)


class QuickAskWidget(QWidget):
    """Píldora compacta para consultas rápidas sin abrir toda la isla."""

    height_changed = Signal()

    def __init__(
        self,
        gemini: GeminiService,
        converter: SmartConverterService,
        get_context_fn: Callable[[], dict],
        on_open_full_chat: Callable[[], None],
        on_close: Callable[[], None],
        on_toast: Callable[[str, str], None],
        gemini_enabled: bool = True,
        on_open_settings: Optional[Callable[[], None]] = None,
        local_search: Optional[LocalFileSearchService] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.gemini = gemini
        self.converter = converter
        self._local_search = local_search
        self._get_context = get_context_fn
        self._on_open_full_chat = on_open_full_chat
        self._on_close = on_close
        self._on_toast = on_toast
        self._on_open_settings = on_open_settings
        self._theme: Optional[ThemeSpec] = None
        self._font_scale: float = 1.0
        self._last_conv: Optional[ConversionResult] = None
        self._file_matches: list[LocalFileMatch] = []
        self._last_reply: str = ""
        self._is_loading: bool = False
        self._active_request_id: int = 0
        self._cancelled_current: bool = False
        self._gemini_enabled: bool = bool(gemini_enabled)

        self._file_search_timer = QTimer(self)
        self._file_search_timer.setSingleShot(True)
        self._file_search_timer.setInterval(180)
        self._file_search_timer.timeout.connect(self._trigger_file_search)

        self._prompt_history: list[str] = self._load_prompt_history()
        self._history_idx: int = -1
        self._draft_prompt: str = ""
        self._navigating_history: bool = False

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 8, 14, 8)
        root.setSpacing(8)

        # ── Barra principal de entrada ───────────────────────────────────────
        bar = QHBoxLayout()
        bar.setSpacing(6)

        self.spark_lbl = QLabel()
        self.spark_lbl.setFixedSize(20, 20)
        self.spark_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        bar.addWidget(self.spark_lbl)

        self.prompt_in = QLineEdit()
        self.prompt_in.setMinimumHeight(34)
        def_cur = self.converter.get_default_currency().lower()
        sample_conv = f"1usd to {def_cur}=" if def_cur != "usd" else "10eur to usd="
        self.prompt_in.setPlaceholderText(f"Consulta rápida a Gemini o escribe {sample_conv} / 250*1.16=...")
        self.prompt_in.setStyleSheet("border: none; background: transparent; padding: 4px 2px;")
        self.prompt_in.textChanged.connect(self._on_text_changed)
        self.prompt_in.returnPressed.connect(self._on_submit)
        self.prompt_in.installEventFilter(self)
        bar.addWidget(self.prompt_in, 1)

        # Botón compacto tipo web para elegir modelo solo al hacer clic
        self.btn_model = QPushButton(GeminiService.short_model_label(self.gemini.get_model()))
        self.btn_model.setObjectName("ChipBtn")
        self.btn_model.setMinimumHeight(30)
        self.btn_model.setToolTip("Cambiar modelo de Gemini")
        self.btn_model.clicked.connect(self._open_model_menu)
        bar.addWidget(self.btn_model)

        self.btn_send = QPushButton()
        self.btn_send.setObjectName("AccentBtn")
        self.btn_send.setFixedSize(32, 32)
        self.btn_send.setStyleSheet("border-radius: 16px; padding: 0px;")
        self.btn_send.setToolTip("Enviar consulta (Enter)")
        self.btn_send.clicked.connect(self._on_submit)
        bar.addWidget(self.btn_send)

        self.btn_full = QPushButton()
        self.btn_full.setObjectName("GhostBtn")
        self.btn_full.setFixedSize(28, 28)
        self.btn_full.setToolTip("Abrir interfaz completa de Gemini")
        self.btn_full.clicked.connect(self._on_open_full_chat)
        bar.addWidget(self.btn_full)

        self.btn_close = QPushButton()
        self.btn_close.setObjectName("GhostBtn")
        self.btn_close.setFixedSize(28, 28)
        self.btn_close.setToolTip("Cerrar (Esc)")
        self.btn_close.clicked.connect(self._on_close)
        bar.addWidget(self.btn_close)

        root.addLayout(bar)

        # ── Conversor instantáneo local (divisor derivado de ThemeSpec) ──────
        self.conv_card = QFrame()
        self.conv_card.setObjectName("QuickAskSection")
        self.conv_card.setMinimumHeight(46)
        self.conv_card.setVisible(False)
        cl = QHBoxLayout(self.conv_card)
        cl.setContentsMargins(6, 8, 6, 6)
        cl.setSpacing(10)

        self.conv_val_lbl = QLabel("")
        self.conv_val_lbl.setObjectName("TitleLg")
        self.conv_detail_lbl = QLabel("")
        self.conv_detail_lbl.setObjectName("Muted")
        self.btn_copy_conv = QPushButton("Copiar")
        self.btn_copy_conv.setObjectName("ChipBtn")
        self.btn_copy_conv.clicked.connect(self._copy_conversion)

        cl.addWidget(self.conv_val_lbl)
        cl.addWidget(self.conv_detail_lbl, 1)
        cl.addWidget(self.btn_copy_conv)
        root.addWidget(self.conv_card)

        # ── Búsqueda local ligera de archivos/carpetas ──────────────────────
        self.files_card = QFrame()
        self.files_card.setObjectName("QuickAskSection")
        self.files_card.setVisible(False)
        fl = QVBoxLayout(self.files_card)
        fl.setContentsMargins(6, 6, 6, 4)
        fl.setSpacing(3)
        f_hdr = QHBoxLayout()
        f_hdr.setSpacing(6)
        self.files_hdr_lbl = QLabel("Archivos locales")
        self.files_hdr_lbl.setObjectName("Muted")
        self.files_count_lbl = QLabel("")
        self.files_count_lbl.setObjectName("Muted")
        f_hdr.addWidget(self.files_hdr_lbl)
        f_hdr.addStretch()
        f_hdr.addWidget(self.files_count_lbl)
        fl.addLayout(f_hdr)
        self.files_layout = QVBoxLayout()
        self.files_layout.setContentsMargins(0, 0, 0, 0)
        self.files_layout.setSpacing(1)
        fl.addLayout(self.files_layout)
        root.addWidget(self.files_card)

        # ── Respuesta rápida Gemini (divisor derivado de ThemeSpec) ──────────
        self.reply_card = QFrame()
        self.reply_card.setObjectName("QuickAskSection")
        self.reply_card.setMinimumHeight(140)
        self.reply_card.setVisible(False)
        rl = QVBoxLayout(self.reply_card)
        rl.setContentsMargins(6, 8, 6, 4)
        rl.setSpacing(6)

        self.reply_scroll = QScrollArea()
        self.reply_scroll.setWidgetResizable(True)
        self.reply_scroll.setMinimumHeight(88)
        self.reply_scroll.setMaximumHeight(136)
        self.reply_lbl = MarkdownMessageWidget(
            theme=self._theme,
            on_copy_code=self._on_code_copied,
            parent=self.reply_scroll,
        )
        self.reply_scroll.setWidget(self.reply_lbl)
        rl.addWidget(self.reply_scroll)

        foot = QHBoxLayout()
        foot.setSpacing(6)
        self.reply_meta_lbl = QLabel("Gemini")
        self.reply_meta_lbl.setObjectName("Badge")

        self.btn_stop = QPushButton("Detener")
        self.btn_stop.setObjectName("ChipBtn")
        self.btn_stop.setVisible(False)
        self.btn_stop.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_stop.setToolTip("Cancelar respuesta en curso")
        self.btn_stop.clicked.connect(self._cancel_active_request)

        self.btn_copy_reply = QPushButton("Copiar")
        self.btn_copy_reply.setObjectName("ChipBtn")
        self.btn_copy_reply.clicked.connect(self._copy_reply)
        self.btn_expand_chat = QPushButton("Continuar en chat completo")
        self.btn_expand_chat.setObjectName("ChipBtn")
        self.btn_expand_chat.clicked.connect(self._on_open_full_chat)
        foot.addWidget(self.reply_meta_lbl)
        foot.addStretch()
        foot.addWidget(self.btn_stop)
        foot.addWidget(self.btn_copy_reply)
        foot.addWidget(self.btn_expand_chat)
        rl.addLayout(foot)

        root.addWidget(self.reply_card)

        self.gemini.quick_response_ready.connect(self.on_quick_response)
        self.gemini.quick_stream_chunk.connect(self.on_quick_stream_chunk)
        self.gemini.quick_error_occurred.connect(self.on_quick_error)
        self.gemini.model_changed.connect(self._on_model_synced)
        if self._local_search is not None:
            self._local_search.results_ready.connect(self.on_local_search_results)
        self.set_gemini_enabled(self._gemini_enabled)

    def _storage(self):
        st = getattr(self.gemini, "storage", None)
        if st is None or getattr(st, "is_closed", False):
            return None
        return st

    def _load_prompt_history(self) -> list[str]:
        st = self._storage()
        if st is None:
            return []
        try:
            raw = st.get_setting(_HISTORY_KEY, [])
        except Exception:
            return []
        if not isinstance(raw, list):
            return []
        return [str(x) for x in raw if str(x).strip()][-_MAX_PROMPT_HISTORY:]

    def _record_prompt_history(self, prompt: str) -> None:
        clean = prompt.strip()
        if not clean:
            return
        if not self._prompt_history or self._prompt_history[-1] != clean:
            self._prompt_history.append(clean)
            if len(self._prompt_history) > _MAX_PROMPT_HISTORY:
                self._prompt_history = self._prompt_history[-_MAX_PROMPT_HISTORY:]
            st = self._storage()
            if st is not None:
                try:
                    st.set_setting(_HISTORY_KEY, self._prompt_history)
                except Exception:
                    pass
        self._history_idx = -1
        self._draft_prompt = ""

    def eventFilter(self, obj, event) -> bool:
        if obj is self.prompt_in and event.type() == QEvent.Type.KeyPress:
            key = event.key()
            if key == Qt.Key.Key_Up and self._prompt_history:
                if self._history_idx == -1:
                    self._draft_prompt = self.prompt_in.text()
                    self._history_idx = len(self._prompt_history) - 1
                elif self._history_idx > 0:
                    self._history_idx -= 1
                self._navigating_history = True
                self.prompt_in.setText(self._prompt_history[self._history_idx])
                self.prompt_in.setCursorPosition(len(self.prompt_in.text()))
                self._navigating_history = False
                return True
            if key == Qt.Key.Key_Down and self._history_idx >= 0:
                self._navigating_history = True
                if self._history_idx < len(self._prompt_history) - 1:
                    self._history_idx += 1
                    self.prompt_in.setText(self._prompt_history[self._history_idx])
                else:
                    self._history_idx = -1
                    self.prompt_in.setText(self._draft_prompt)
                self.prompt_in.setCursorPosition(len(self.prompt_in.text()))
                self._navigating_history = False
                return True
        return super().eventFilter(obj, event)

    def set_gemini_enabled(self, enabled: bool) -> None:
        self._gemini_enabled = bool(enabled)
        self.btn_model.setVisible(self._gemini_enabled)
        self.btn_full.setVisible(self._gemini_enabled)
        self.btn_expand_chat.setVisible(self._gemini_enabled)
        if self._gemini_enabled:
            def_cur = self.converter.get_default_currency().lower()
            sample_conv = f"1usd to {def_cur}=" if def_cur != "usd" else "10eur to usd="
            self.prompt_in.setPlaceholderText(f"Consulta rápida a Gemini o escribe {sample_conv} / 250*1.16=...")
        else:
            def_cur = self.converter.get_default_currency().lower()
            sample_conv = f"1usd to {def_cur}=" if def_cur != "usd" else "10eur to usd="
            self.prompt_in.setPlaceholderText(f"Conversor y calculadora rápida ({sample_conv}, 250*1.16=)...")
            if not self.reply_card.isHidden() and not self._is_loading:
                prev_h = self.desired_pill_height()
                self.reply_card.setVisible(False)
                self._emit_height_if_changed(prev_h)

    def apply_theme(self, theme: ThemeSpec, font_scale: float = 1.0) -> None:
        self._theme = theme
        self._font_scale = float(font_scale)
        btn_on_accent = accent_foreground_color(theme)
        fg_ico = theme.text_primary
        fg_sec = theme.text_secondary
        divider_css = f"QFrame#QuickAskSection {{ background: transparent; border: none; border-top: 1px solid {theme.border_color}; }}"
        self.conv_card.setStyleSheet(divider_css)
        self.files_card.setStyleSheet(divider_css)
        self.reply_card.setStyleSheet(divider_css)
        self.spark_lbl.setPixmap(get_icon("gemini", 16, fg_ico).pixmap(16, 16))
        self.btn_send.setIcon(get_icon("gemini", 14, btn_on_accent))
        self.btn_full.setIcon(get_icon("expand_out", 14, fg_sec))
        self.btn_close.setIcon(get_icon("close", 14, fg_sec))
        self.btn_model.setIcon(get_icon("chevron_down", 12, fg_sec))
        self.reply_lbl.apply_theme(theme)
        self._on_model_synced(self.gemini.get_model())

    def has_expanded_content(self) -> bool:
        return (
            not self.conv_card.isHidden()
            or not self.files_card.isHidden()
            or not self.reply_card.isHidden()
        )

    def _emit_height_if_changed(self, prev_height: int, force: bool = False) -> None:
        if force or self.desired_pill_height() != prev_height:
            self.height_changed.emit()

    def desired_pill_height(self) -> int:
        s = max(1.0, float(self._font_scale))
        show_conv = not self.conv_card.isHidden()
        show_files = not self.files_card.isHidden()
        show_reply = not self.reply_card.isHidden()
        if show_conv and show_reply:
            return int(round(308 * s))
        if show_reply:
            return int(round(252 * s))
        if show_files:
            base = 92 + min(5, max(1, len(self._file_matches))) * 32
            return int(round(min(270, base) * s))
        if show_conv:
            return int(round(126 * s))
        return int(round(62 * s))

    def prepare_for_open(self) -> None:
        if self.reply_card.isVisible() and not self._last_reply and not self._is_loading:
            self.reply_card.setVisible(False)

    def focus_input(self) -> None:
        self.prompt_in.setFocus()
        self.prompt_in.selectAll()

    def reset_for_open(self) -> None:
        self._on_model_synced(self.gemini.get_model())
        self.height_changed.emit()
        self.focus_input()

    def _on_model_synced(self, model_id: str) -> None:
        self.btn_model.setText(GeminiService.short_model_label(model_id))

    def _open_model_menu(self) -> None:
        self.gemini.refresh_available_models()
        menu = QMenu(self)
        if self._theme is not None:
            menu.setStyleSheet(build_stylesheet(self._theme, self._font_scale))
        current = self.gemini.get_model()
        for mid, short, desc in self.gemini.get_available_models():
            label = f"{short}  —  {desc}" if desc else short
            act = QAction(label, menu)
            act.setCheckable(True)
            act.setChecked(mid == current)
            act.triggered.connect(lambda _=False, m=mid: self.gemini.set_model(m))
            menu.addAction(act)
        pos = self.btn_model.mapToGlobal(self.btn_model.rect().bottomLeft())
        menu.exec(pos)

    def _on_text_changed(self, text: str) -> None:
        if not self._navigating_history:
            self._history_idx = -1
        prev_h = self.desired_pill_height()
        res = self.converter.evaluate(text, require_equals=False)
        if res is not None:
            self._last_conv = res
            self.conv_val_lbl.setText(res.result_text)
            self.conv_detail_lbl.setText(res.detail)
            self.conv_card.setVisible(True)
            self._file_search_timer.stop()
            self._clear_file_results()
        else:
            self._last_conv = None
            self.conv_card.setVisible(False)
            if self._local_search is not None and len(text.strip()) >= 2 and not self._is_loading:
                self._file_search_timer.start()
            else:
                self._file_search_timer.stop()
                self._clear_file_results()
        self._emit_height_if_changed(prev_h)

    def _trigger_file_search(self) -> None:
        if self._local_search is None or self._last_conv is not None or self._is_loading:
            return
        q = self.prompt_in.text().strip()
        if len(q) >= 2:
            self._local_search.search(q)

    def _clear_file_results(self) -> None:
        self._file_matches = []
        while self.files_layout.count():
            it = self.files_layout.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        self.files_card.setVisible(False)

    def on_local_search_results(self, query: str, matches: list) -> None:
        if query != self.prompt_in.text().strip() or self._last_conv is not None or self._is_loading:
            return
        prev_h = self.desired_pill_height()
        prev_reply_vis = not self.reply_card.isHidden()
        self._clear_file_results()
        clean_matches = [m for m in matches if isinstance(m, LocalFileMatch)][:5]
        if not clean_matches:
            self._emit_height_if_changed(prev_h)
            return

        if prev_reply_vis:
            self.reply_card.setVisible(False)
        self._file_matches = clean_matches
        self.files_count_lbl.setText(f"{len(clean_matches)}")
        icon_col = self._theme.text_secondary if self._theme else "rgba(255,255,255,165)"
        row_h = max(30, int(round(30 * max(1.0, self._font_scale))))
        for m in clean_matches:
            row = _ClickableFileRow(lambda p=m.path, n=m.name: self._open_file_match(p, n))
            row.setFixedHeight(row_h)
            hl = QHBoxLayout(row)
            hl.setContentsMargins(6, 2, 4, 2)
            hl.setSpacing(8)

            ico = QLabel()
            ico.setFixedSize(18, 18)
            ico.setPixmap(draw_file_type_pixmap(m.ext, 18))
            name_lbl = ElidedLabel(m.name)
            path_lbl = ElidedLabel(m.parent_label)
            path_lbl.setObjectName("Muted")
            btn_rev = QPushButton()
            btn_rev.setObjectName("GhostBtn")
            btn_rev.setFixedSize(24, 24)
            btn_rev.setStyleSheet("padding: 0px; border-radius: 12px;")
            btn_rev.setToolTip("Mostrar en Explorador")
            btn_rev.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_rev.setIcon(get_icon("folder", 13, icon_col))
            btn_rev.clicked.connect(lambda _=False, p=m.path: self._reveal_file_match(p))

            hl.addWidget(ico)
            hl.addWidget(name_lbl, 2)
            hl.addWidget(path_lbl, 1)
            hl.addWidget(btn_rev)
            self.files_layout.addWidget(row)

        self.files_card.setVisible(True)
        self._emit_height_if_changed(prev_h, force=prev_reply_vis)

    def _open_file_match(self, path: str, name: str) -> None:
        if open_local_path(path):
            self._on_toast("Abriendo", name)
            self._on_close()
        else:
            self._on_toast("No disponible", f"No se pudo abrir {name}")

    def _reveal_file_match(self, path: str) -> None:
        if not reveal_local_path(path):
            self._on_toast("No disponible", "La ruta ya no existe")

    def _cancel_active_request(self) -> None:
        req_id = self._active_request_id
        if req_id > 0:
            self.gemini.cancel_request(req_id)
        self._active_request_id = 0
        self._is_loading = False
        self._cancelled_current = True
        self.btn_stop.setVisible(False)
        self.reply_meta_lbl.setText("Cancelado")
        if not self._last_reply:
            self.reply_lbl.set_markdown("Consulta cancelada.")

    def _on_submit(self) -> None:
        txt = self.prompt_in.text().strip()
        if not txt:
            return
        prev_h = self.desired_pill_height()
        prev_files_vis = not self.files_card.isHidden()
        self._file_search_timer.stop()
        self._clear_file_results()
        self._record_prompt_history(txt)
        # Si es conversión o cálculo directo, copiar el resultado al instante
        if self._last_conv is not None and (
            txt.endswith("=")
            or self._last_conv.kind in ("currency", "unit", "percent", "timezone", "color", "datetime")
        ):
            self._copy_conversion()
            return
        if not self._gemini_enabled:
            self.reply_meta_lbl.setText("Módulo Gemini desactivado")
            self.reply_lbl.set_markdown("El módulo Gemini está desactivado. Puedes activarlo en **Configuración → Módulos**.")
            self.reply_card.setVisible(True)
            self._emit_height_if_changed(prev_h, force=prev_files_vis)
            return
        if not self.gemini.get_api_key():
            self.reply_meta_lbl.setText("API Key pendiente")
            self.reply_lbl.set_markdown(
                "Configura tu clave gratuita de Google AI Studio en **Configuración → Integraciones** "
                "para responder preguntas con Gemini. El conversor local funciona sin clave."
            )
            if self._on_open_settings is not None:
                self.btn_expand_chat.setText("Configurar API Key")
                try:
                    self.btn_expand_chat.clicked.disconnect()
                except Exception:
                    pass
                self.btn_expand_chat.clicked.connect(self._on_open_settings)
                self.btn_expand_chat.setVisible(True)
            self.reply_card.setVisible(True)
            self._emit_height_if_changed(prev_h, force=prev_files_vis)
            return
        if self._on_open_settings is not None:
            self.btn_expand_chat.setText("Continuar en chat completo")
            try:
                self.btn_expand_chat.clicked.disconnect()
            except Exception:
                pass
            self.btn_expand_chat.clicked.connect(self._on_open_full_chat)

        if self._active_request_id > 0:
            self.gemini.cancel_request(self._active_request_id)

        sys_parts = []
        low_txt = txt.lower()
        need_clip = any(w in low_txt for w in ("portapapeles", "clip", "copi", "texto"))
        need_todos = any(w in low_txt for w in ("tarea", "pendiente", "dia", "día", "hoy"))
        ctx = self._get_context() if (need_clip or need_todos) else {}
        if need_clip and ctx.get("latest_clip_text"):
            sys_parts.append(f"Portapapeles:\n{ctx['latest_clip_text'][:200]}")
        if need_todos and ctx.get("todos_summary"):
            sys_parts.append(f"Tareas:\n{ctx['todos_summary']}")

        self._last_reply = ""
        self._is_loading = True
        self._cancelled_current = False
        self.reply_meta_lbl.setText(f"Consultando {GeminiService.short_model_label(self.gemini.get_model())}...")
        self.reply_lbl.set_markdown("Pensando...")
        self.reply_card.setVisible(True)
        self._emit_height_if_changed(prev_h, force=prev_files_vis)
        req_id = self.gemini.ask_quick(txt, system_context="\n\n".join(sys_parts))
        self._active_request_id = int(req_id or 0)
        self.btn_stop.setVisible(self._active_request_id > 0)

    def on_quick_stream_chunk(self, partial_text: str, model: str) -> None:
        if self._cancelled_current:
            return
        prev_h = self.desired_pill_height()
        had_files = not self.files_card.isHidden()
        self._file_search_timer.stop()
        self._clear_file_results()
        self._last_reply = partial_text
        self.reply_meta_lbl.setText(GeminiService.short_model_label(model))
        self.reply_lbl.set_markdown(partial_text)
        self.reply_card.setVisible(True)
        self._emit_height_if_changed(prev_h, force=had_files)
        sb = self.reply_scroll.verticalScrollBar()
        if sb is not None:
            sb.setValue(sb.maximum())

    def on_quick_response(self, reply: str, model: str) -> None:
        if self._cancelled_current:
            return
        prev_h = self.desired_pill_height()
        had_files = not self.files_card.isHidden()
        self._file_search_timer.stop()
        self._clear_file_results()
        self._is_loading = False
        self._active_request_id = 0
        self.btn_stop.setVisible(False)
        self._last_reply = reply
        self.reply_meta_lbl.setText(GeminiService.short_model_label(model))
        self.reply_lbl.set_markdown(reply)
        self.reply_card.setVisible(True)
        self._emit_height_if_changed(prev_h, force=had_files)
        sb = self.reply_scroll.verticalScrollBar()
        if sb is not None:
            sb.setValue(sb.maximum())

    def on_quick_error(self, message: str) -> None:
        if self._cancelled_current:
            return
        prev_h = self.desired_pill_height()
        had_files = not self.files_card.isHidden()
        self._file_search_timer.stop()
        self._clear_file_results()
        self._is_loading = False
        self._active_request_id = 0
        self.btn_stop.setVisible(False)
        self._last_reply = ""
        self.reply_meta_lbl.setText("Aviso")
        self.reply_lbl.set_error_text(message)
        self.reply_card.setVisible(True)
        self._emit_height_if_changed(prev_h, force=had_files)

    def _copy_conversion(self) -> None:
        if self._last_conv is None:
            return
        cb = QGuiApplication.clipboard()
        if cb is not None:
            clean = self._last_conv.result_text.lstrip("= ").strip()
            cb.setText(clean)
            self._on_toast("Resultado copiado", clean)

    def _copy_reply(self) -> None:
        if not self._last_reply:
            return
        cb = QGuiApplication.clipboard()
        if cb is not None:
            cb.setText(self._last_reply)
            self._on_toast("Respuesta copiada", f"{len(self._last_reply)} caracteres")

    def _on_code_copied(self, code: str) -> None:
        self._on_toast("Código copiado", f"{len(code)} caracteres")

    def cleanup(self) -> None:
        """Desconecta señales y detiene timers antes de destruir el widget."""
        self._file_search_timer.stop()
        if self._local_search is not None:
            try:
                self._local_search.results_ready.disconnect(self.on_local_search_results)
            except (RuntimeError, TypeError):
                pass
        if self._active_request_id > 0:
            self.gemini.cancel_request(self._active_request_id)
            self._active_request_id = 0
        for sig, slot in (
            (self.gemini.quick_response_ready, self.on_quick_response),
            (self.gemini.quick_stream_chunk, self.on_quick_stream_chunk),
            (self.gemini.quick_error_occurred, self.on_quick_error),
            (self.gemini.model_changed, self._on_model_synced),
        ):
            try:
                sig.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
