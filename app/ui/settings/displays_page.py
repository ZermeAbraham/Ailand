"""Página Pantallas y Perfiles de Audio (con carga diferida)."""

from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.ui.settings.widgets import MacSettingsGroup, SettingsPageBase, section_label
from modules.display_audio import DisplayAudioManager, list_audio_devices, list_displays


class DisplaysPage(SettingsPageBase):
    """Gestión de perfiles EDID/audio con enumeración lazy al abrir la pestaña."""

    def __init__(
        self,
        on_toast: Callable[[str, str], None],
        display_audio: Optional[DisplayAudioManager] = None,
        on_apply_display_profile: Optional[Callable[[str], None]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._on_toast = on_toast
        self._display_audio = display_audio
        self._on_apply_display_profile = on_apply_display_profile
        self._loaded = False

        vl = QVBoxLayout(self)
        vl.setContentsMargins(0, 2, 6, 8)
        vl.setSpacing(10)

        vl.addWidget(section_label("Guardar disposición actual"))
        gc = MacSettingsGroup()

        self.disp_live_lbl = QLabel("Se detectará al abrir esta sección.")
        self.disp_live_lbl.setObjectName("MacRowSub")
        self.disp_live_lbl.setWordWrap(True)
        live_wrap = QWidget()
        ll = QHBoxLayout(live_wrap)
        ll.setContentsMargins(4, 8, 4, 8)
        ll.addWidget(self.disp_live_lbl, 1)
        btn_refresh_disp = QPushButton("Detectar")
        btn_refresh_disp.setObjectName("ChipBtn")
        btn_refresh_disp.clicked.connect(self.refresh_display_profiles)
        ll.addWidget(btn_refresh_disp)
        gc.add_custom_row(live_wrap)

        name_wrap = QWidget()
        nl = QHBoxLayout(name_wrap)
        nl.setContentsMargins(4, 8, 4, 8)
        nl.setSpacing(8)
        n_lbl = QLabel("Nombre:")
        n_lbl.setObjectName("MacRowTitle")
        self.disp_name_in = QLineEdit()
        self.disp_name_in.setPlaceholderText("Ej. Escritorio, TV, Trabajo, Juego...")
        self.disp_name_in.returnPressed.connect(self._create_display_profile)
        nl.addWidget(n_lbl)
        nl.addWidget(self.disp_name_in, 1)
        gc.add_custom_row(name_wrap)

        audio_wrap = QWidget()
        al = QHBoxLayout(audio_wrap)
        al.setContentsMargins(4, 8, 4, 8)
        al.setSpacing(8)
        a_lbl = QLabel("Audio:")
        a_lbl.setObjectName("MacRowTitle")
        self.disp_audio_combo = QComboBox()
        self.disp_audio_combo.setMinimumWidth(190)
        self.btn_disp_save = QPushButton("Guardar disposición actual")
        self.btn_disp_save.setObjectName("AccentBtn")
        self.btn_disp_save.clicked.connect(self._create_display_profile)
        al.addWidget(a_lbl)
        al.addWidget(self.disp_audio_combo, 1)
        al.addWidget(self.btn_disp_save)
        gc.add_custom_row(audio_wrap)
        vl.addWidget(gc)

        vl.addWidget(section_label("Perfiles guardados (los 5 primeros usan Ctrl+Alt+Shift+1..5)"))
        self.disp_list_group = MacSettingsGroup()
        self.disp_list_container = QWidget()
        self.disp_list_lay = QVBoxLayout(self.disp_list_container)
        self.disp_list_lay.setContentsMargins(12, 10, 12, 10)
        self.disp_list_lay.setSpacing(8)
        self.disp_list_group.add_custom_row(self.disp_list_container)
        vl.addWidget(self.disp_list_group)

        vl.addStretch()

    def ensure_loaded(self) -> None:
        if not self._loaded:
            self.refresh_display_profiles()

    def _populate_audio_combo(self) -> None:
        if not hasattr(self, "disp_audio_combo"):
            return
        cur_id = self.disp_audio_combo.currentData()
        self.disp_audio_combo.clear()
        self.disp_audio_combo.addItem("Audio predeterminado actual", "")
        try:
            for dev in list_audio_devices():
                did = str(dev.get("id") or "")
                dname = str(dev.get("name") or did)
                tag = " (Predeterminado)" if dev.get("is_default") else ""
                self.disp_audio_combo.addItem(f"{dname}{tag}", did)
        except Exception:
            pass
        if cur_id:
            idx = self.disp_audio_combo.findData(cur_id)
            if idx >= 0:
                self.disp_audio_combo.setCurrentIndex(idx)

    def refresh_display_profiles(self) -> None:
        if not hasattr(self, "disp_list_lay"):
            return
        self._loaded = True
        self._populate_audio_combo()
        try:
            live = [d for d in list_displays() if d.get("active")]
            if live:
                names = ", ".join(str(d.get("name") or "Monitor") for d in live[:4])
                self.disp_live_lbl.setText(f"{len(live)} monitor(es) activo(s): {names}")
            else:
                self.disp_live_lbl.setText("No se detectaron monitores activos.")
        except Exception:
            self.disp_live_lbl.setText("No se pudo consultar DisplayConfig.")

        while self.disp_list_lay.count():
            it = self.disp_list_lay.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

        entries = self._display_audio.list_profile_entries() if self._display_audio else []
        if not entries:
            self.disp_empty_lbl = QLabel(
                "No tienes perfiles guardados aún.\n"
                "1. Configura tus monitores y dispositivo de audio en Windows.\n"
                "2. Escribe un nombre arriba y pulsa «Guardar disposición actual».",
                self.disp_list_container,
            )
            self.disp_empty_lbl.setObjectName("MacRowSub")
            self.disp_empty_lbl.setWordWrap(True)
            self.disp_list_lay.addWidget(self.disp_empty_lbl)
            return

        for idx, entry in enumerate(entries):
            pid = str(entry.get("id") or "")
            pname = str(entry.get("name") or pid)
            mons = list(entry.get("monitors") or [])
            aud = entry.get("audio") if isinstance(entry.get("audio"), dict) else None
            aud_name = str(aud.get("name") or "Audio actual") if aud else "Sin cambio de audio"
            slot_txt = f"Ctrl+Alt+Shift+{idx + 1}" if idx < 5 else "Sin atajo"

            row = QFrame(self.disp_list_container)
            row.setObjectName("SettingsRowCard")
            rl = QHBoxLayout(row)
            rl.setContentsMargins(10, 8, 10, 8)
            rl.setSpacing(6)

            info_col = QVBoxLayout()
            info_col.setSpacing(1)
            t_lbl = QLabel(pname, row)
            t_lbl.setObjectName("MacRowTitle")
            s_lbl = QLabel(f"{len(mons)} monitor(es)  •  {aud_name}  •  {slot_txt}", row)
            s_lbl.setObjectName("MacRowSub")
            s_lbl.setWordWrap(True)
            info_col.addWidget(t_lbl)
            info_col.addWidget(s_lbl)
            rl.addLayout(info_col, 1)

            btn_apply = QPushButton("Aplicar", row)
            btn_apply.setObjectName("AccentBtn")
            btn_apply.clicked.connect(lambda _=False, p=pid: self._apply_display_profile(p))
            btn_over = QPushButton("Sobrescribir", row)
            btn_over.setObjectName("ChipBtn")
            btn_over.setToolTip("Actualiza este perfil con la disposición actual de pantallas y audio")
            btn_over.clicked.connect(lambda _=False, p=pid: self._overwrite_display_profile(p))
            btn_ren = QPushButton("Renombrar", row)
            btn_ren.setObjectName("ChipBtn")
            btn_ren.clicked.connect(lambda _=False, p=pid, cur=pname: self._rename_display_profile(p, cur))
            btn_del = QPushButton("Borrar", row)
            btn_del.setObjectName("ChipBtn")
            btn_del.clicked.connect(lambda _=False, p=pid: self._delete_display_profile(p))

            for b in (btn_apply, btn_over, btn_ren, btn_del):
                rl.addWidget(b)
            self.disp_list_lay.addWidget(row)

    def _create_display_profile(self) -> None:
        if self._display_audio is None:
            return
        name = self.disp_name_in.text().strip()
        if not name:
            self._on_toast("Pantallas", "Escribe un nombre para el perfil.")
            return
        audio_id = str(self.disp_audio_combo.currentData() or "").strip() or None
        entry = self._display_audio.capture_profile(name, audio_id=audio_id)
        self.disp_name_in.clear()
        self.refresh_display_profiles()
        self._on_toast("Perfil guardado", str(entry.get("name") or name))

    def _apply_display_profile(self, profile_id: str) -> None:
        if self._on_apply_display_profile is not None:
            self._on_apply_display_profile(profile_id)
        elif self._display_audio is not None:
            self._display_audio.switch_profile(profile_id)

    def _overwrite_display_profile(self, profile_id: str) -> None:
        if self._display_audio is None:
            return
        audio_id = str(self.disp_audio_combo.currentData() or "").strip() or None
        updated = self._display_audio.overwrite_profile(profile_id, audio_id=audio_id)
        self.refresh_display_profiles()
        if updated:
            self._on_toast("Perfil actualizado", str(updated.get("name") or profile_id))

    def _rename_display_profile(self, profile_id: str, current_name: str) -> None:
        if self._display_audio is None:
            return
        new_name, ok = QInputDialog.getText(
            self, "Renombrar perfil", "Nuevo nombre del perfil:", text=current_name
        )
        if ok and new_name.strip():
            if self._display_audio.rename_profile(profile_id, new_name.strip()):
                self.refresh_display_profiles()
                self._on_toast("Perfil renombrado", new_name.strip())

    def _delete_display_profile(self, profile_id: str) -> None:
        if self._display_audio is None:
            return
        if self._display_audio.delete_profile(profile_id):
            self.refresh_display_profiles()
            self._on_toast("Pantallas", "Perfil eliminado.")
