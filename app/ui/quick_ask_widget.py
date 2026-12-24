"""Píldora de consulta rápida Spotlight (Ctrl+Alt+Espacio): conversor local instantáneo + Gemini API."""

from __future__ import annotations

import html
import re
from typing import Callable, Optional

from PySide6.QtCore import Qt, Signal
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

from app.icons import get_icon
from app.services.converter_service import ConversionResult, SmartConverterService
from app.services.gemini_service import GeminiService
from app.themes import ThemeSpec, accent_foreground_color, build_stylesheet


def _simple_md_to_html(text: str) -> str:
    esc = html.escape(text or "")
    esc = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", esc)
    esc = re.sub(r"`([^`]+?)`", r"<code>\1</code>", esc)
    return esc.replace("\n", "<br>")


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
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.gemini = gemini
        self.converter = converter
        self._get_context = get_context_fn
        self._on_open_full_chat = on_open_full_chat
        self._on_close = on_close
        self._on_toast = on_toast
        self._on_open_settings = on_open_settings
        self._theme: Optional[ThemeSpec] = None
        self._font_scale: float = 1.0
        self._last_conv: Optional[ConversionResult] = None
        self._last_reply: str = ""
        self._is_loading: bool = False
        self._gemini_enabled: bool = bool(gemini_enabled)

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

        # ── Conversor instantáneo local (plano OLED con divisor fino) ───────
        self.conv_card = QFrame()
        self.conv_card.setStyleSheet(
            "QFrame { background: transparent; border: none; border-top: 1px solid rgba(255,255,255,20); }"
        )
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

        # ── Respuesta rápida Gemini (plana OLED con divisor fino) ────────────
        self.reply_card = QFrame()
        self.reply_card.setStyleSheet(
            "QFrame { background: transparent; border: none; border-top: 1px solid rgba(255,255,255,20); }"
        )
        self.reply_card.setMinimumHeight(140)
        self.reply_card.setVisible(False)
        rl = QVBoxLayout(self.reply_card)
        rl.setContentsMargins(6, 8, 6, 4)
        rl.setSpacing(6)

        self.reply_scroll = QScrollArea()
        self.reply_scroll.setWidgetResizable(True)
        self.reply_scroll.setMinimumHeight(88)
        self.reply_scroll.setMaximumHeight(136)
        self.reply_lbl = QLabel("")
        self.reply_lbl.setWordWrap(True)
        self.reply_lbl.setTextFormat(Qt.TextFormat.RichText)
        self.reply_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.reply_scroll.setWidget(self.reply_lbl)
        rl.addWidget(self.reply_scroll)

        foot = QHBoxLayout()
        foot.setSpacing(6)
        self.reply_meta_lbl = QLabel("Gemini")
        self.reply_meta_lbl.setObjectName("Badge")
        self.btn_copy_reply = QPushButton("Copiar")
        self.btn_copy_reply.setObjectName("ChipBtn")
        self.btn_copy_reply.clicked.connect(self._copy_reply)
        self.btn_expand_chat = QPushButton("Continuar en chat completo")
        self.btn_expand_chat.setObjectName("ChipBtn")
        self.btn_expand_chat.clicked.connect(self._on_open_full_chat)
        foot.addWidget(self.reply_meta_lbl)
        foot.addStretch()
        foot.addWidget(self.btn_copy_reply)
        foot.addWidget(self.btn_expand_chat)
        rl.addLayout(foot)

        root.addWidget(self.reply_card)

        self.gemini.quick_response_ready.connect(self.on_quick_response)
        self.gemini.quick_stream_chunk.connect(self.on_quick_stream_chunk)
        self.gemini.quick_error_occurred.connect(self.on_quick_error)
        self.gemini.model_changed.connect(self._on_model_synced)
        self.set_gemini_enabled(self._gemini_enabled)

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
            if self.reply_card.isVisible() and not self._is_loading:
                self.reply_card.setVisible(False)
                self.height_changed.emit()

    def apply_theme(self, theme: ThemeSpec, font_scale: float = 1.0) -> None:
        self._theme = theme
        self._font_scale = float(font_scale)
        btn_on_accent = accent_foreground_color(theme)
        fg_ico = "#F5F5F7" if theme.is_dark else "#141821"
        fg_sec = "#C8CDD8" if theme.is_dark else "#4B5563"
        self.spark_lbl.setPixmap(get_icon("gemini", 16, fg_ico).pixmap(16, 16))
        self.btn_send.setIcon(get_icon("gemini", 14, btn_on_accent))
        self.btn_full.setIcon(get_icon("expand_out", 14, fg_sec))
        self.btn_close.setIcon(get_icon("close", 14, fg_sec))
        self.btn_model.setIcon(get_icon("chevron_down", 12, fg_sec))
        self._on_model_synced(self.gemini.get_model())

    def has_expanded_content(self) -> bool:
        return self.conv_card.isVisible() or self.reply_card.isVisible()

    def desired_pill_height(self) -> int:
        s = max(1.0, float(self._font_scale))
        if self.conv_card.isVisible() and self.reply_card.isVisible():
            return int(round(308 * s))
        if self.reply_card.isVisible():
            return int(round(252 * s))
        if self.conv_card.isVisible():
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
        res = self.converter.evaluate(text, require_equals=False)
        was_expanded = self.has_expanded_content()
        if res is not None:
            self._last_conv = res
            self.conv_val_lbl.setText(res.result_text)
            self.conv_detail_lbl.setText(res.detail)
            self.conv_card.setVisible(True)
        else:
            self._last_conv = None
            self.conv_card.setVisible(False)
        if was_expanded != self.has_expanded_content() or (res is not None and not self.reply_card.isVisible()):
            self.height_changed.emit()

    def _on_submit(self) -> None:
        txt = self.prompt_in.text().strip()
        if not txt:
            return
        # Si es conversión o cálculo directo, copiar el resultado al instante
        if self._last_conv is not None and (txt.endswith("=") or self._last_conv.kind in ("currency", "unit", "percent", "timezone")):
            self._copy_conversion()
            return
        if not self._gemini_enabled:
            self.reply_meta_lbl.setText("Módulo Gemini desactivado")
            self.reply_lbl.setText("El módulo Gemini está desactivado. Puedes activarlo en <b>Configuración → Módulos</b>.")
            was_reply = self.reply_card.isVisible()
            self.reply_card.setVisible(True)
            if not was_reply:
                self.height_changed.emit()
            return
        if not self.gemini.get_api_key():
            self.reply_meta_lbl.setText("API Key pendiente")
            self.reply_lbl.setText(
                "Configura tu clave gratuita de Google AI Studio en <b>Configuración → Integraciones</b> "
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
            was_reply = self.reply_card.isVisible()
            self.reply_card.setVisible(True)
            if not was_reply:
                self.height_changed.emit()
            return
        if self._on_open_settings is not None:
            self.btn_expand_chat.setText("Continuar en chat completo")
            try:
                self.btn_expand_chat.clicked.disconnect()
            except Exception:
                pass
            self.btn_expand_chat.clicked.connect(self._on_open_full_chat)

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
        was_reply = self.reply_card.isVisible()
        self.reply_meta_lbl.setText(f"Consultando {GeminiService.short_model_label(self.gemini.get_model())}...")
        self.reply_lbl.setText("Pensando...")
        self.reply_card.setVisible(True)
        if not was_reply:
            self.height_changed.emit()
        self.gemini.ask_quick(txt, system_context="\n\n".join(sys_parts))

    def on_quick_stream_chunk(self, partial_text: str, model: str) -> None:
        self._last_reply = partial_text
        self.reply_meta_lbl.setText(GeminiService.short_model_label(model))
        self.reply_lbl.setText(_simple_md_to_html(partial_text))
        was_reply = self.reply_card.isVisible()
        self.reply_card.setVisible(True)
        if not was_reply:
            self.height_changed.emit()
        sb = self.reply_scroll.verticalScrollBar()
        if sb is not None:
            sb.setValue(sb.maximum())

    def on_quick_response(self, reply: str, model: str) -> None:
        self._is_loading = False
        self._last_reply = reply
        self.reply_meta_lbl.setText(GeminiService.short_model_label(model))
        self.reply_lbl.setText(_simple_md_to_html(reply))
        was_reply = self.reply_card.isVisible()
        self.reply_card.setVisible(True)
        if not was_reply:
            self.height_changed.emit()
        sb = self.reply_scroll.verticalScrollBar()
        if sb is not None:
            sb.setValue(sb.maximum())

    def on_quick_error(self, message: str) -> None:
        self._is_loading = False
        self._last_reply = ""
        self.reply_meta_lbl.setText("Aviso")
        col = self._theme.danger if self._theme else "#FB7185"
        self.reply_lbl.setText(f'<span style="color:{col};">{html.escape(message)}</span>')
        was_reply = self.reply_card.isVisible()
        self.reply_card.setVisible(True)
        if not was_reply:
            self.height_changed.emit()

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

    def cleanup(self) -> None:
        """Desconecta señales de Gemini antes de destruir el widget."""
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
