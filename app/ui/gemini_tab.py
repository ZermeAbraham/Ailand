"""Pestaña de Gemini API: interfaz amplia, selector de modelo compacto tipo web y conversor integrado."""

from __future__ import annotations

import html
import re
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import Qt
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
from app.ui.design_widgets import make_h_divider


def _md_to_rich_html(text: str) -> str:
    esc = html.escape(text or "")
    esc = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", esc)
    esc = re.sub(r"`([^`]+?)`", r"<code>\1</code>", esc)
    lines = []
    for ln in esc.splitlines():
        if ln.lstrip().startswith(("- ", "* ")):
            lines.append("• " + ln.lstrip()[2:])
        else:
            lines.append(ln)
    return "<br>".join(lines)


class GeminiTab(QWidget):
    """Asistente Gemini integrado a ancho completo (solo API, sin ventana web)."""

    def __init__(
        self,
        gemini: GeminiService,
        converter: SmartConverterService,
        get_context_fn: Callable[[], dict],
        on_open_settings: Callable[[], None],
        on_toast: Callable[[str, str], None],
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.gemini = gemini
        self.converter = converter
        self._get_context = get_context_fn
        self._on_open_settings = on_open_settings
        self._on_toast = on_toast
        self._attached_image_path = ""
        self._theme: Optional[ThemeSpec] = None
        self._loading_bubble: Optional[QFrame] = None
        self._loading_tag_lbl: Optional[QLabel] = None
        self._loading_body_lbl: Optional[QLabel] = None
        self._last_conv: Optional[ConversionResult] = None
        self._rendered_count = 0

        root = QVBoxLayout(self)
        root.setContentsMargins(2, 2, 2, 2)
        root.setSpacing(8)

        # ── Barra superior limpia: chips de acción rápida + estado clave ─────
        top_row = QHBoxLayout()
        top_row.setSpacing(6)

        prompts = [
            ("Resumir portapapeles", "Resume o explica el último texto que copié al portapapeles."),
            ("Organizar mis tareas", "Con base en mis tareas pendientes, sugiere un plan de enfoque para hoy."),
            ("Analizar captura", "Analiza la imagen adjunta y explícame los puntos clave o resuelve lo que muestra."),
        ]
        for label, prompt_txt in prompts:
            b = QPushButton(label)
            b.setObjectName("ChipBtn")
            b.clicked.connect(lambda _=False, p=prompt_txt, l=label: self._quick_action(l, p))
            top_row.addWidget(b)

        btn_attach = QPushButton("Adjuntar captura")
        btn_attach.setObjectName("ChipBtn")
        btn_attach.clicked.connect(self._attach_latest_image)
        top_row.addWidget(btn_attach)

        top_row.addStretch()

        self.btn_key_warn = QPushButton("Configurar API Key", self)
        self.btn_key_warn.setObjectName("ChipBtn")
        self.btn_key_warn.clicked.connect(self._on_open_settings)
        top_row.addWidget(self.btn_key_warn)
        self.btn_key_warn.setVisible(not bool(self.gemini.get_api_key()))

        btn_clear = QPushButton("Limpiar")
        btn_clear.setObjectName("ChipBtn")
        btn_clear.clicked.connect(self._clear_chat)
        top_row.addWidget(btn_clear)
        root.addLayout(top_row)

        self.key_missing_banner = QFrame(self)
        self.key_missing_banner.setObjectName("FlatRow")
        self.key_missing_banner.setStyleSheet("QFrame#FlatRow { background: transparent; border-bottom: 1px solid rgba(255,255,255,18); border-radius: 0px; }")
        kbl = QHBoxLayout(self.key_missing_banner)
        kbl.setContentsMargins(6, 6, 6, 6)
        kbl.setSpacing(8)
        kb_lbl = QLabel(
            "Falta tu API Key de Google AI Studio para usar Gemini. El conversor y calculadora locales siguen funcionando sin clave."
        )
        kb_lbl.setObjectName("Muted")
        kb_lbl.setWordWrap(True)
        btn_kb_set = QPushButton("Configurar clave")
        btn_kb_set.setObjectName("AccentBtn")
        btn_kb_set.clicked.connect(self._on_open_settings)
        kbl.addWidget(kb_lbl, 1)
        kbl.addWidget(btn_kb_set)
        root.addWidget(self.key_missing_banner)
        self.key_missing_banner.setVisible(not bool(self.gemini.get_api_key()))

        # ── Área amplia de conversación (plana OLED con divisores finos) ──────
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.msgs_container = QWidget()
        self.msgs_container.setStyleSheet("background: transparent;")
        self.msgs_layout = QVBoxLayout(self.msgs_container)
        self.msgs_layout.setContentsMargins(4, 2, 8, 4)
        self.msgs_layout.setSpacing(0)
        self.msgs_layout.addStretch()
        self.scroll.setWidget(self.msgs_container)
        root.addWidget(self.scroll, 1)

        # ── Banda de Conversor Instantáneo (estilo Nusa) + Adjunto ───────────
        self.conv_strip = QFrame()
        self.conv_strip.setObjectName("FlatRow")
        self.conv_strip.setStyleSheet("QFrame#FlatRow { background: transparent; border-top: 1px solid rgba(255,255,255,18); border-radius: 0px; }")
        self.conv_strip.setVisible(False)
        csl = QHBoxLayout(self.conv_strip)
        csl.setContentsMargins(8, 6, 8, 6)
        csl.setSpacing(10)
        self.conv_val_lbl = QLabel("")
        self.conv_val_lbl.setObjectName("TitleMd")
        self.conv_detail_lbl = QLabel("")
        self.conv_detail_lbl.setObjectName("Muted")
        btn_copy_conv = QPushButton("Copiar resultado")
        btn_copy_conv.setObjectName("ChipBtn")
        btn_copy_conv.clicked.connect(self._copy_conversion)
        csl.addWidget(self.conv_val_lbl)
        csl.addWidget(self.conv_detail_lbl, 1)
        csl.addWidget(btn_copy_conv)
        root.addWidget(self.conv_strip)

        self.attach_lbl = QLabel("")
        self.attach_lbl.setObjectName("Badge")
        self.attach_lbl.setVisible(False)
        root.addWidget(self.attach_lbl)

        # ── Cápsula inferior de entrada + botón pequeño de modelo tipo web ───
        input_card = QFrame()
        input_card.setObjectName("UnifiedInput")
        il = QHBoxLayout(input_card)
        il.setContentsMargins(12, 8, 10, 8)
        il.setSpacing(8)

        self.prompt_in = QLineEdit()
        def_cur = self.converter.get_default_currency().lower()
        sample_conv = f"1usd to {def_cur}=" if def_cur != "usd" else "10eur to usd="
        self.prompt_in.setPlaceholderText(f"Pregunta a Gemini o escribe una conversión (ej. {sample_conv}, 15% of 840=)...")
        self.prompt_in.setStyleSheet("border: none; background: transparent; padding: 4px 2px;")
        self.prompt_in.textChanged.connect(self._on_prompt_text_changed)
        self.prompt_in.returnPressed.connect(self._send_prompt)

        self.btn_model = QPushButton(GeminiService.short_model_label(self.gemini.get_model()))
        self.btn_model.setObjectName("ChipBtn")
        self.btn_model.setToolTip("Seleccionar modelo de Gemini")
        self.btn_model.clicked.connect(self._open_model_menu)

        self.btn_send = QPushButton(" Enviar")
        self.btn_send.setObjectName("AccentBtn")
        self.btn_send.setFixedHeight(30)
        self.btn_send.setStyleSheet("border-radius: 15px; padding: 0px 14px;")
        self.btn_send.clicked.connect(self._send_prompt)

        il.addWidget(self.prompt_in, 1)
        il.addWidget(self.btn_model)
        il.addWidget(self.btn_send)
        root.addWidget(input_card)

        self.gemini.model_changed.connect(self._on_model_synced)

        if self.gemini.history:
            self.sync_history_from_service()
        else:
            self._append_bubble(
                "model",
                "¡Hola! Soy **Gemini API** en Ailand. Configura tu clave en Configuración → Integraciones "
                "para conversar aquí o usa **Ctrl+Alt+Espacio** para consultas rápidas y conversiones instantáneas.",
            )

    def apply_theme(self, theme: ThemeSpec) -> None:
        self._theme = theme
        btn_on_accent = accent_foreground_color(theme)
        self.btn_send.setIcon(get_icon("gemini", 14, btn_on_accent))
        fg_sec = "rgba(255,255,255,165)" if theme.is_dark else theme.text_secondary
        self.btn_model.setIcon(get_icon("chevron_down", 12, fg_sec))
        missing = not bool(self.gemini.get_api_key())
        self.btn_key_warn.setVisible(missing)
        self.key_missing_banner.setVisible(missing)

    def sync_history_from_service(self) -> None:
        """Sincroniza intercambios guardados o hechos desde la píldora rápida sin duplicar burbujas."""
        missing = not bool(self.gemini.get_api_key())
        self.btn_key_warn.setVisible(missing)
        self.key_missing_banner.setVisible(missing)
        self._on_model_synced(self.gemini.get_model())
        hist = self.gemini.history
        if len(hist) > self._rendered_count:
            for msg in hist[self._rendered_count :]:
                m_tag = (
                    GeminiService.short_model_label(msg.get("model", ""))
                    if msg.get("role") == "model" and msg.get("model")
                    else ""
                )
                self._append_bubble(msg["role"], msg["text"], model_tag=m_tag, count_history=False)
            self._rendered_count = len(hist)

    def focus_prompt(self) -> None:
        self.sync_history_from_service()
        self.prompt_in.setFocus()
        self.prompt_in.selectAll()

    def prefill_prompt(self, text: str) -> None:
        self.prompt_in.setText(text)
        self.prompt_in.setFocus()

    def _on_model_synced(self, model_id: str) -> None:
        self.btn_model.setText(GeminiService.short_model_label(model_id))

    def _open_model_menu(self) -> None:
        self.gemini.refresh_available_models()
        menu = QMenu(self)
        if self._theme is not None:
            menu.setStyleSheet(build_stylesheet(self._theme))
        current = self.gemini.get_model()
        for mid, short, desc in self.gemini.get_available_models():
            label = f"{short}  —  {desc}" if desc else short
            act = QAction(label, menu)
            act.setCheckable(True)
            act.setChecked(mid == current)
            act.triggered.connect(lambda _=False, m=mid: self.gemini.set_model(m))
            menu.addAction(act)
        pos = self.btn_model.mapToGlobal(self.btn_model.rect().topLeft())
        pos.setY(pos.y() - menu.sizeHint().height() - 4)
        menu.exec(pos)

    def _on_prompt_text_changed(self, text: str) -> None:
        res = self.converter.evaluate(text, require_equals=False)
        if res is not None:
            self._last_conv = res
            self.conv_val_lbl.setText(res.result_text)
            self.conv_detail_lbl.setText(res.detail)
            self.conv_strip.setVisible(True)
        else:
            self._last_conv = None
            self.conv_strip.setVisible(False)

    def _copy_conversion(self) -> None:
        if self._last_conv is None:
            return
        cb = QGuiApplication.clipboard()
        if cb is not None:
            clean = self._last_conv.result_text.lstrip("= ").strip()
            cb.setText(clean)
            self._on_toast("Resultado copiado", clean)

    def _attach_latest_image(self) -> None:
        ctx = self._get_context()
        img_path = ctx.get("latest_image_path", "")
        if img_path and Path(img_path).exists():
            self._attached_image_path = img_path
            self.attach_lbl.setText(f"Adjunto: {Path(img_path).name}")
            self.attach_lbl.setVisible(True)
        else:
            self._on_toast("Sin captura reciente", "Haz una captura primero o arrastra una imagen.")

    def _quick_action(self, label: str, base_prompt: str) -> None:
        ctx = self._get_context()
        if "captura" in label.lower():
            self._attach_latest_image()
        self.prompt_in.setText(base_prompt)
        self._send_prompt(extra_ctx=ctx)

    def _send_prompt(self, extra_ctx: Optional[dict] = None) -> None:
        text = self.prompt_in.text().strip()
        if not text:
            return
        if self._last_conv is not None and text.endswith("="):
            self._append_bubble("user", text)
            self._append_bubble("model", f"**{self._last_conv.result_text}**\n{self._last_conv.detail}", model_tag="Conversor")
            self.prompt_in.clear()
            return

        if not self.gemini.get_api_key():
            self.key_missing_banner.setVisible(True)
            self.btn_key_warn.setVisible(True)
            self._append_bubble(
                "model",
                "Configura tu **API Key** gratuita de Google AI Studio en **Configuración → Integraciones** "
                "para responder consultas con Gemini. Mientras tanto puedes usar conversiones terminadas en `=`.",
                model_tag="Guía",
            )
            return

        ctx = extra_ctx if extra_ctx is not None else self._get_context()
        sys_parts = []
        if ctx.get("latest_clip_text"):
            sys_parts.append(f"Último texto en portapapeles:\n{ctx['latest_clip_text'][:800]}")
        if ctx.get("todos_summary"):
            sys_parts.append(f"Tareas pendientes:\n{ctx['todos_summary']}")

        self.prompt_in.clear()
        self._append_bubble("user", text)
        self._rendered_count = len(self.gemini.history) + 1
        self._show_loading(True)
        img = self._attached_image_path
        self._attached_image_path = ""
        self.attach_lbl.setVisible(False)
        self.gemini.ask(text, image_path=img, system_context="\n\n".join(sys_parts))

    def _show_loading(self, active: bool) -> None:
        if self._loading_bubble is not None:
            self._loading_bubble.hide()
            self._loading_bubble.setParent(None)
            self._loading_bubble.deleteLater()
            self._loading_bubble = None
            self._loading_tag_lbl = None
            self._loading_body_lbl = None
        if active:
            short = GeminiService.short_model_label(self.gemini.get_model())
            self._loading_bubble = self._create_bubble("model", f"Pensando con {short}...", model_tag=short)
            self._loading_tag_lbl = getattr(self._loading_bubble, "_tag_lbl", None)
            self._loading_body_lbl = getattr(self._loading_bubble, "_body_lbl", None)
            self.msgs_layout.insertWidget(self.msgs_layout.count() - 1, self._loading_bubble)
            self._scroll_bottom()

    def on_stream_chunk(self, partial_text: str, model: str) -> None:
        if self._loading_bubble is None or self._loading_body_lbl is None:
            return
        if self._loading_tag_lbl is not None:
            self._loading_tag_lbl.setText(GeminiService.short_model_label(model))
        self._loading_body_lbl.setText(_md_to_rich_html(partial_text))
        self._scroll_bottom()

    def on_response(self, reply: str, model: str) -> None:
        self._show_loading(False)
        self._rendered_count = len(self.gemini.history)
        self._append_bubble("model", reply, model_tag=GeminiService.short_model_label(model))

    def on_error(self, message: str) -> None:
        self._show_loading(False)
        missing = not bool(self.gemini.get_api_key())
        self.btn_key_warn.setVisible(missing)
        self.key_missing_banner.setVisible(missing)
        self._append_bubble("error", message)

    def _clear_chat(self) -> None:
        self.gemini.clear_history()
        self._rendered_count = 0
        while self.msgs_layout.count() > 1:
            it = self.msgs_layout.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        self._append_bubble("model", "Conversación reiniciada. ¿En qué te ayudo?")

    def _create_bubble(self, role: str, text: str, model_tag: str = "") -> QFrame:
        card = QFrame()
        if role == "user":
            accent = self._theme.accent if self._theme else "#E0526D"
            card.setStyleSheet(
                f"QFrame {{ background: transparent; border: none; border-left: 2px solid {accent}; border-radius: 0px; }}"
            )
        else:
            card.setStyleSheet("QFrame { background: transparent; border: none; border-radius: 0px; }")
        vl = QVBoxLayout(card)
        vl.setContentsMargins(10 if role == "user" else 4, 8, 4, 8)
        vl.setSpacing(4)

        hdr = QHBoxLayout()
        hdr.setSpacing(6)
        label_txt = "Tú" if role == "user" else ("Aviso" if role == "error" else (model_tag or "Gemini"))
        tag = QLabel(label_txt)
        tag.setObjectName("Muted")
        tag.setStyleSheet(
            "font-size: 11px; font-weight: 700; letter-spacing: 0.3px; background: transparent; border: none;"
        )
        hdr.addWidget(tag)
        hdr.addStretch()

        if role == "model" and not text.startswith("Pensando con "):
            btn_copy = QPushButton("Copiar")
            btn_copy.setObjectName("GhostBtn")
            btn_copy.setFixedHeight(22)
            btn_copy.setStyleSheet("font-size: 11px; padding: 1px 7px; border-radius: 6px;")
            btn_copy.clicked.connect(lambda _=False, t=text: self._copy_bubble_text(t))
            hdr.addWidget(btn_copy)

        vl.addLayout(hdr)

        body = QLabel(_md_to_rich_html(text))
        body.setWordWrap(True)
        body.setTextFormat(Qt.TextFormat.RichText)
        body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        if role == "error" and self._theme:
            body.setStyleSheet(f"color: {self._theme.danger}; background: transparent; border: none;")
        else:
            body.setStyleSheet("background: transparent; border: none;")
        vl.addWidget(body)
        card._tag_lbl = tag  # type: ignore[attr-defined]
        card._body_lbl = body  # type: ignore[attr-defined]
        return card

    def _copy_bubble_text(self, text: str) -> None:
        cb = QGuiApplication.clipboard()
        if cb is not None:
            cb.setText(text)
            self._on_toast("Copiado", f"{len(text)} caracteres copiados")

    def _append_bubble(self, role: str, text: str, model_tag: str = "", count_history: bool = True) -> None:
        if self.msgs_layout.count() > 1:
            self.msgs_layout.insertWidget(self.msgs_layout.count() - 1, make_h_divider(margin_x=2))
        card = self._create_bubble(role, text, model_tag=model_tag)
        self.msgs_layout.insertWidget(self.msgs_layout.count() - 1, card)
        if count_history:
            self._rendered_count = len(self.gemini.history)
        self._scroll_bottom()

    def _scroll_bottom(self) -> None:
        bar = self.scroll.verticalScrollBar()
        bar.setValue(bar.maximum())
