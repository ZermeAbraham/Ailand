"""Renderizador Markdown ligero con bloques de código monoespaciados y botón Copiar código."""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from typing import Callable, Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.themes import ThemeSpec

_FENCE_RE = re.compile(r"```([^\n`]*)\n?(.*?)```", re.DOTALL)
_INLINE_CODE_RE = re.compile(r"`([^`\n]+?)`")
_BOLD_RE = re.compile(r"\*\*(.+?)\*\*")
_ITALIC_RE = re.compile(r"(?<!\*)\*([^*\n]+?)\*(?!\*)")
_HEADING_RE = re.compile(r"^(#{1,3})\s+(.+)$")


@dataclass(frozen=True)
class MarkdownSegment:
    kind: str  # "text" | "code"
    content: str
    language: str = ""


def parse_markdown_segments(text: str) -> list[MarkdownSegment]:
    """Divide Markdown en segmentos de texto y bloques de código cercados (```)."""
    raw = text or ""
    if "```" not in raw:
        return [MarkdownSegment("text", raw)] if raw else []

    segments: list[MarkdownSegment] = []
    pos = 0
    for m in _FENCE_RE.finditer(raw):
        if m.start() > pos:
            before = raw[pos : m.start()]
            if before.strip("\n"):
                segments.append(MarkdownSegment("text", before.strip("\n")))
        lang = (m.group(1) or "").strip().split()[0] if (m.group(1) or "").strip() else ""
        code = (m.group(2) or "").rstrip("\n")
        segments.append(MarkdownSegment("code", code, language=lang))
        pos = m.end()

    # Soporte para bloque de código aún abierto durante streaming SSE
    if pos < len(raw):
        tail = raw[pos:]
        open_idx = tail.find("```")
        if open_idx >= 0:
            before = tail[:open_idx]
            if before.strip("\n"):
                segments.append(MarkdownSegment("text", before.strip("\n")))
            fence_tail = tail[open_idx + 3 :]
            nl = fence_tail.find("\n")
            if nl >= 0:
                lang_raw = fence_tail[:nl].strip()
                lang = lang_raw.split()[0] if lang_raw else ""
                code = fence_tail[nl + 1 :].rstrip("\n")
            else:
                lang = ""
                code = fence_tail
            segments.append(MarkdownSegment("code", code, language=lang))
        elif tail.strip("\n"):
            segments.append(MarkdownSegment("text", tail.strip("\n")))

    return segments


def render_markdown_text_html(text: str, theme: Optional[ThemeSpec] = None) -> str:
    """Convierte texto Markdown (encabezados, listas, negrita, cursiva, inline code) a HTML seguro."""
    is_dark = True if theme is None else theme.is_dark
    code_bg = "rgba(255,255,255,22)" if is_dark else "rgba(20,24,33,14)"
    code_fg = theme.text_primary if theme else "#F5F5F7"

    esc = html.escape(text or "")
    placeholders: list[str] = []

    def _stash_code(match: re.Match[str]) -> str:
        inner = match.group(1)
        idx = len(placeholders)
        placeholders.append(
            f'<code style="background-color:{code_bg}; color:{code_fg}; '
            f'font-family: Consolas, monospace;">&nbsp;{inner}&nbsp;</code>'
        )
        return f"\x00CODE{idx}\x00"

    esc = _INLINE_CODE_RE.sub(_stash_code, esc)
    esc = _BOLD_RE.sub(r"<b>\1</b>", esc)
    esc = _ITALIC_RE.sub(r"<i>\1</i>", esc)

    out_lines: list[str] = []
    for ln in esc.splitlines():
        stripped = ln.lstrip()
        m_hdr = _HEADING_RE.match(stripped)
        if m_hdr:
            level = len(m_hdr.group(1))
            size_px = 15 if level == 1 else (14 if level == 2 else 13)
            out_lines.append(
                f'<span style="font-size:{size_px}px; font-weight:700;">{m_hdr.group(2)}</span>'
            )
        elif stripped.startswith(("- ", "* ")):
            out_lines.append("• " + stripped[2:])
        else:
            out_lines.append(ln)

    joined = "<br>".join(out_lines)
    for idx, frag in enumerate(placeholders):
        joined = joined.replace(f"\x00CODE{idx}\x00", frag)
    return joined


class MarkdownMessageWidget(QWidget):
    """Widget compacto que renderiza Markdown y bloques de código con botón Copiar código."""

    def __init__(
        self,
        text: str = "",
        theme: Optional[ThemeSpec] = None,
        on_copy_code: Optional[Callable[[str], None]] = None,
        *,
        is_error: bool = False,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._theme = theme
        self._on_copy_code = on_copy_code
        self._is_error = bool(is_error)
        self._raw_text = ""
        self._code_blocks: list[str] = []
        self._simple_label: Optional[QLabel] = None
        self._block_frames: list[QFrame] = []

        self._lay = QVBoxLayout(self)
        self._lay.setContentsMargins(0, 0, 0, 0)
        self._lay.setSpacing(6)

        if text:
            self.set_markdown(text)

    def text(self) -> str:
        """Devuelve el texto Markdown crudo (compatible con QLabel.text())."""
        return self._raw_text

    def code_blocks(self) -> list[str]:
        return list(self._code_blocks)

    def setText(self, text: str) -> None:  # noqa: N802
        self.set_markdown(text)

    def set_error_text(self, message: str) -> None:
        self._is_error = True
        self._raw_text = message or ""
        self._code_blocks = []
        self._clear_widgets()
        lbl = self._make_text_label(html.escape(self._raw_text))
        col = self._theme.danger if self._theme else "#FB7185"
        lbl.setStyleSheet(f"color: {col}; background: transparent; border: none;")
        self._simple_label = lbl
        self._lay.addWidget(lbl)

    def set_markdown(self, text: str) -> None:
        self._raw_text = text or ""
        if self._is_error:
            self.set_error_text(self._raw_text)
            return

        # Fast path en streaming: texto simple sin bloques ``` actualiza el único QLabel in-place
        if "```" not in self._raw_text:
            self._code_blocks = []
            rendered = render_markdown_text_html(self._raw_text, self._theme)
            if self._simple_label is not None and not self._block_frames:
                self._simple_label.setText(rendered)
                return
            self._clear_widgets()
            lbl = self._make_text_label(rendered)
            self._simple_label = lbl
            self._lay.addWidget(lbl)
            return

        self._clear_widgets()
        self._simple_label = None
        segments = parse_markdown_segments(self._raw_text)
        self._code_blocks = [seg.content for seg in segments if seg.kind == "code"]

        for seg in segments:
            if seg.kind == "text":
                lbl = self._make_text_label(render_markdown_text_html(seg.content, self._theme))
                self._lay.addWidget(lbl)
            else:
                block = self._make_code_block(seg.content, seg.language)
                self._block_frames.append(block)
                self._lay.addWidget(block)

    def apply_theme(self, theme: ThemeSpec) -> None:
        self._theme = theme
        if self._is_error:
            self.set_error_text(self._raw_text)
            return
        if self._simple_label is not None and not self._block_frames:
            self._simple_label.setText(render_markdown_text_html(self._raw_text, self._theme))
            return
        if self._raw_text:
            self.set_markdown(self._raw_text)

    def _clear_widgets(self) -> None:
        self._simple_label = None
        self._block_frames.clear()
        while self._lay.count():
            item = self._lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

    @staticmethod
    def _make_text_label(rendered_html: str) -> QLabel:
        lbl = QLabel(rendered_html)
        lbl.setWordWrap(True)
        lbl.setTextFormat(Qt.TextFormat.RichText)
        lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lbl.setStyleSheet("background: transparent; border: none;")
        return lbl

    def _code_block_style(self) -> tuple[str, str, str]:
        if self._theme is not None:
            bg = self._theme.surface_alt
            border = self._theme.border_color
            fg = self._theme.text_primary
        else:
            bg = "rgba(255, 255, 255, 14)"
            border = "rgba(255, 255, 255, 24)"
            fg = "#F5F5F7"
        return bg, border, fg

    def _make_code_block(self, code: str, language: str) -> QFrame:
        bg, border, fg = self._code_block_style()
        frame = QFrame(self)
        frame.setObjectName("CodeBlock")
        frame.setStyleSheet(
            f"QFrame#CodeBlock {{ background: {bg}; border: 1px solid {border}; border-radius: 8px; }}"
        )
        vl = QVBoxLayout(frame)
        vl.setContentsMargins(8, 6, 8, 7)
        vl.setSpacing(4)

        hdr = QHBoxLayout()
        hdr.setSpacing(6)
        lang_lbl = QLabel(language or "código")
        lang_lbl.setObjectName("Muted")
        lang_lbl.setStyleSheet("font-size: 11px; background: transparent; border: none;")
        hdr.addWidget(lang_lbl)
        hdr.addStretch()

        btn_copy = QPushButton("Copiar código")
        btn_copy.setObjectName("GhostBtn")
        btn_copy.setFixedHeight(22)
        btn_copy.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_copy.setStyleSheet("font-size: 11px; padding: 1px 7px; border-radius: 6px;")
        btn_copy.clicked.connect(lambda _=False, c=code: self._copy_code(c))
        hdr.addWidget(btn_copy)
        vl.addLayout(hdr)

        body = QLabel(code)
        body.setTextFormat(Qt.TextFormat.PlainText)
        body.setWordWrap(True)
        body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        body.setStyleSheet(
            f"color: {fg}; font-family: Consolas, 'Cascadia Mono', 'Courier New', monospace; "
            f"font-size: 12px; background: transparent; border: none;"
        )
        vl.addWidget(body)
        return frame

    def _copy_code(self, code: str) -> None:
        cb = QGuiApplication.clipboard()
        if cb is not None:
            cb.setText(code)
        if self._on_copy_code is not None:
            self._on_copy_code(code)
