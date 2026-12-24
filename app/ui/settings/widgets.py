"""Widgets y helpers reutilizables de la ventana de Configuración."""

from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import QEasingCurve, QRectF, Qt, QVariantAnimation
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QAbstractButton,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from app.themes import ThemeSpec


class MacToggleSwitch(QAbstractButton):
    """Interruptor animado estilo macOS/iOS (40x22) pintado con QPainter."""

    def __init__(self, checked: bool = False, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self.setChecked(bool(checked))
        self.setFixedSize(40, 22)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        self._pos = 1.0 if self.isChecked() else 0.0
        self._accent = QColor("#0A84FF")
        self._is_dark = True

        self._anim = QVariantAnimation(self)
        self._anim.setDuration(150)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._on_anim_val)

        self.toggled.connect(self._animate_to_state)

    def _on_anim_val(self, val: float) -> None:
        self._pos = float(val)
        self.update()

    def _animate_to_state(self, checked: bool) -> None:
        target = 1.0 if checked else 0.0
        self._anim.stop()
        self._anim.setStartValue(self._pos)
        self._anim.setEndValue(target)
        self._anim.start()

    def set_checked_silent(self, checked: bool) -> None:
        checked = bool(checked)
        self.blockSignals(True)
        self.setChecked(checked)
        self.blockSignals(False)
        self._anim.stop()
        self._pos = 1.0 if checked else 0.0
        self.update()

    def apply_theme(self, accent_hex: str, is_dark: bool) -> None:
        c = QColor(accent_hex)
        if c.isValid():
            self._accent = c
        self._is_dark = bool(is_dark)
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        w = float(self.width())
        h = float(self.height())
        r = h / 2.0
        t = max(0.0, min(1.0, self._pos))

        off_col = QColor(255, 255, 255, 38) if self._is_dark else QColor(20, 24, 33, 46)
        on_col = QColor("#FFFFFF") if self._is_dark else QColor("#141821")
        track = QColor(
            int(off_col.red() + (on_col.red() - off_col.red()) * t),
            int(off_col.green() + (on_col.green() - off_col.green()) * t),
            int(off_col.blue() + (on_col.blue() - off_col.blue()) * t),
            int(off_col.alpha() + (on_col.alpha() - off_col.alpha()) * t),
        )

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(track)
        p.drawRoundedRect(QRectF(0.0, 0.0, w, h), r, r)

        knob_d = h - 4.0
        knob_x = 2.0 + t * (w - knob_d - 4.0)
        if self._is_dark:
            k_off = QColor(255, 255, 255, 210)
            k_on = QColor("#0A0A0D")
        else:
            k_off = QColor("#FFFFFF")
            k_on = QColor("#FFFFFF")
        knob_col = QColor(
            int(k_off.red() + (k_on.red() - k_off.red()) * t),
            int(k_off.green() + (k_on.green() - k_off.green()) * t),
            int(k_off.blue() + (k_on.blue() - k_off.blue()) * t),
            int(k_off.alpha() + (k_on.alpha() - k_off.alpha()) * t),
        )
        p.setBrush(knob_col)
        p.drawEllipse(QRectF(knob_x, 2.0, knob_d, knob_d))
        p.end()


class MacSegmentedControl(QFrame):
    """Control segmentado sobrio estilo macOS."""

    def __init__(
        self,
        options: list[tuple[object, str]],
        initial_val: object,
        callback: Callable[[object], None],
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("MacSegBox")
        self._callback = callback
        self._buttons: dict[object, QPushButton] = {}
        self._active_val = initial_val

        lay = QHBoxLayout(self)
        lay.setContentsMargins(3, 3, 3, 3)
        lay.setSpacing(2)

        for val, label in options:
            btn = QPushButton(label)
            btn.setObjectName("MacSegBtn")
            btn.setProperty("active", val == initial_val)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _=False, v=val: self._select(v))
            self._buttons[val] = btn
            lay.addWidget(btn)

    def _select(self, val: object) -> None:
        self.set_active(val)
        self._callback(val)

    def set_active(self, val: object) -> None:
        self._active_val = val
        for k, btn in self._buttons.items():
            btn.setProperty("active", k == val)
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    def refresh_styles(self) -> None:
        for btn in self._buttons.values():
            btn.style().unpolish(btn)
            btn.style().polish(btn)


class MacSettingsGroup(QFrame):
    """Grupo de ajustes estilo macOS con filas alineadas y divisores hairline."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("MacGroup")
        self._lay = QVBoxLayout(self)
        self._lay.setContentsMargins(0, 0, 0, 0)
        self._lay.setSpacing(0)
        self._row_count = 0

    def add_row(
        self,
        title: str,
        control: QWidget,
        subtitle: str = "",
        icon_widget: Optional[QLabel] = None,
    ) -> QWidget:
        if self._row_count > 0:
            sep = QFrame()
            sep.setObjectName("MacRowSep")
            sep.setFixedHeight(1)
            self._lay.addWidget(sep)

        row = QWidget()
        hl = QHBoxLayout(row)
        hl.setContentsMargins(4, 11, 4, 11)
        hl.setSpacing(12)

        if icon_widget is not None:
            hl.addWidget(icon_widget, 0, Qt.AlignmentFlag.AlignVCenter)

        txt_col = QVBoxLayout()
        txt_col.setContentsMargins(0, 0, 0, 0)
        txt_col.setSpacing(1)
        t_lbl = QLabel(title)
        t_lbl.setObjectName("MacRowTitle")
        txt_col.addWidget(t_lbl)
        if subtitle:
            s_lbl = QLabel(subtitle)
            s_lbl.setObjectName("MacRowSub")
            s_lbl.setWordWrap(True)
            txt_col.addWidget(s_lbl)
        hl.addLayout(txt_col, 1)
        hl.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)

        self._lay.addWidget(row)
        self._row_count += 1
        return row

    def add_custom_row(self, widget: QWidget) -> None:
        if self._row_count > 0:
            sep = QFrame()
            sep.setObjectName("MacRowSep")
            sep.setFixedHeight(1)
            self._lay.addWidget(sep)
        self._lay.addWidget(widget)
        self._row_count += 1


def wrap_scroll(inner: QWidget) -> QScrollArea:
    """Envuelve una página de ajustes en un QScrollArea transparente."""
    sc = QScrollArea()
    sc.setWidgetResizable(True)
    sc.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    sc.setStyleSheet("QScrollArea { background: transparent; border: none; }")
    sc.viewport().setAutoFillBackground(False)
    inner.setObjectName("MacScrollInner")
    inner.setStyleSheet("QWidget#MacScrollInner { background: transparent; }")
    sc.setWidget(inner)
    return sc


def section_label(text: str) -> QLabel:
    """Encabezado compacto en mayúsculas para grupos de ajustes."""
    lbl = QLabel(text.upper())
    lbl.setObjectName("MacSectionHdr")
    lbl.setContentsMargins(4, 10, 0, 2)
    return lbl


def toggle_echo(field: QLineEdit) -> None:
    """Alterna entre texto oculto (contraseña) y visible en un QLineEdit."""
    is_pw = field.echoMode() == QLineEdit.EchoMode.Password
    field.setEchoMode(QLineEdit.EchoMode.Normal if is_pw else QLineEdit.EchoMode.Password)


def swatch_css(spec: ThemeSpec) -> str:
    """Estilos CSS de la muestra visual de color para una tarjeta de tema."""
    if spec.id == "oled_dynamic":
        return "background: #000000; border: 1px solid rgba(255, 255, 255, 58); border-radius: 7px;"
    if spec.is_album_aura:
        bg_css = "qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #14080D, stop:0.55 #8F1730, stop:1 #E0526D)"
    elif spec.is_translucent:
        bg_css = "#17223B"
    else:
        bg_css = spec.window_bg
    return f"background: {bg_css}; border: 1px solid rgba(255, 255, 255, 36); border-radius: 7px;"


class SettingsPageBase(QWidget):
    """Base común para páginas de Configuración con registro automático de controles."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._switches: list[MacToggleSwitch] = []
        self._seg_controls: list[MacSegmentedControl] = []

    def _make_switch(self, initial: bool, callback: Callable[[bool], None]) -> MacToggleSwitch:
        sw = MacToggleSwitch(initial)
        sw.toggled.connect(callback)
        self._switches.append(sw)
        return sw

    def _make_seg(
        self,
        options: list[tuple[object, str]],
        initial_val: object,
        callback: Callable[[object], None],
    ) -> MacSegmentedControl:
        seg = MacSegmentedControl(options, initial_val, callback)
        self._seg_controls.append(seg)
        return seg

    def apply_theme_controls(self, theme: ThemeSpec) -> None:
        for sw in self._switches:
            sw.apply_theme(theme.accent, theme.is_dark)
        for seg in self._seg_controls:
            seg.refresh_styles()
