# Third-Party Software Notices and Licenses

Ailand itself is licensed under the **MIT License** (see [`LICENSE`](LICENSE)).
Binary distributions and Python environments for Ailand include or link against
the third-party open-source components listed below.

---

## 1. Compatibility Summary (MIT Source + Binary Distribution)

**None of the dependencies below are incompatible with licensing Ailand's own source code under the MIT License.**

However, **PySide6-Essentials** and **shiboken6** (and the underlying Qt libraries)
are used under the **GNU Lesser General Public License v3.0 (`LGPL-3.0-only`)**.
To honor `LGPL-3.0-only` obligations while keeping Ailand's own code MIT-licensed:

1. Windows releases are built with PyInstaller in **`--onedir`** mode (not `--onefile`),
   so Qt / PySide6 / shiboken6 shared libraries (`.dll` / `.pyd`) remain dynamically
   linked in the application directory and can be inspected or replaced by the user.
2. Both `LICENSE` and this `THIRD_PARTY_NOTICES.md` file are bundled alongside
   `Ailand.exe` in every Windows release archive and installer.
3. No Qt or PySide6 source files are modified by Ailand. Upstream source archives are
   linked below.

---

## 2. Direct Runtime Dependencies (`requirements.txt`)

| Package | Version | License | Upstream / Notes |
| --- | --- | --- | --- |
| `PySide6-Essentials` | `6.12.1` | `LGPL-3.0-only` (multi-licensed `LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only`) | https://code.qt.io/cgit/pyside/pyside-setup.git/ — Qt for Python (Qt Core, Gui, Widgets, Network/platform plugins). Dynamically linked in `--onedir` builds. |
| `tzdata` | `2026.6` | `Apache-2.0` | https://github.com/python/tzdata — IANA time zone database Python wrapper (public-domain TZ data + Apache-2.0 wrapper). |
| `winrt-runtime` | `4.2.1` | `MIT` | https://github.com/pywinrt/pywinrt — PyWinRT runtime projection bindings for Windows Runtime APIs. |
| `winrt-Windows.ApplicationModel` | `4!10.0.28000.3231` | `MIT` | https://github.com/pywinrt/pywinrt |
| `winrt-Windows.Foundation` | `4!10.0.28000.3231` | `MIT` | https://github.com/pywinrt/pywinrt |
| `winrt-Windows.Foundation.Collections` | `4!10.0.28000.3231` | `MIT` | https://github.com/pywinrt/pywinrt |
| `winrt-Windows.Media.Control` | `4!10.0.28000.3231` | `MIT` | https://github.com/pywinrt/pywinrt |
| `winrt-Windows.Storage.Streams` | `4!10.0.28000.3231` | `MIT` | https://github.com/pywinrt/pywinrt |
| `winrt-Windows.UI.Notifications` | `4!10.0.28000.3231` | `MIT` | https://github.com/pywinrt/pywinrt |
| `winrt-Windows.UI.Notifications.Management` | `4!10.0.28000.3231` | `MIT` | https://github.com/pywinrt/pywinrt |

---

## 3. Transitive Runtime Dependencies

| Package | Version | Pulled By | License | Upstream |
| --- | --- | --- | --- | --- |
| `shiboken6` | `6.12.1` | `PySide6-Essentials` | `LGPL-3.0-only` (multi-licensed `LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only`) | https://code.qt.io/cgit/pyside/pyside-setup.git/ |
| `typing_extensions` | `4.16.0` | `winrt-runtime` | `PSF-2.0` | https://github.com/python/typing_extensions |

---

## 4. Bundled Runtime & Windows Build/Packaging Components

These components are embedded or used when freezing Windows binaries (`Ailand-Windows.zip` / Inno Setup installer):

| Component | Version | Role | License | Compatibility Notes |
| --- | --- | --- | --- | --- |
| Python (CPython) | `3.12` | Bundled interpreter & stdlib | `PSF-2.0` | Permissive; compatible with MIT and LGPL-3.0 dynamic linking. |
| `pyinstaller` | `6.22.3` | Packaging & Windows bootloader | `GPL-2.0-or-later WITH PyInstaller-Bootloader-Exception` | The PyInstaller Bootloader Exception explicitly permits using the bootloader to distribute binaries under any license (including MIT). |
| `pyinstaller-hooks-contrib` | `2026.11` | Build-time hooks | `Apache-2.0 OR GPL-2.0-only` | Build-time hooks only (used under `Apache-2.0`); not shipped as application logic. |
| `altgraph` | `0.17.5` | Build-time dependency graph | `MIT` | Build-time tool only. |
| `packaging` | `26.4` | Build-time metadata parser | `Apache-2.0 OR BSD-2-Clause` | Build-time tool only. |
| `pefile` | `2024.8.26` | Build-time PE inspector | `MIT` | Build-time tool only. |
| `pywin32-ctypes` | `0.2.3` | Build-time Windows API helper | `BSD-3-Clause` | Build-time tool only. |

---

## 5. License Texts & Upstream Source Access

- **MIT License**: Full text in [`LICENSE`](LICENSE).
- **GNU LGPL v3.0** (`PySide6-Essentials`, `shiboken6`, Qt 6):
  Full text at https://www.gnu.org/licenses/lgpl-3.0.html.
  Qt / PySide6 source code is available from The Qt Company at
  https://code.qt.io/cgit/qt/ and https://code.qt.io/cgit/pyside/pyside-setup.git/.
  Because Windows packages ship Qt and PySide6 dynamically in `--onedir`, users may
  replace `PySide6/*.pyd` and `Qt6*.dll` inside the installation directory with
  compatible LGPL-3.0 builds.
- **Apache License 2.0** (`tzdata`, `packaging`, `pyinstaller-hooks-contrib`):
  Full text at https://www.apache.org/licenses/LICENSE-2.0.
- **Python Software Foundation License v2 (`PSF-2.0`)** (CPython, `typing_extensions`):
  Full text at https://docs.python.org/3/license.html.
- **PyInstaller Bootloader Exception**:
  Full text at https://pyinstaller.org/en/stable/license.html.
