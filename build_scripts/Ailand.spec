# -*- mode: python ; coding: utf-8 -*-
"""Especificación PyInstaller (--onedir) para arranque instantáneo de Ailand v4.5.0."""

from pathlib import Path
from PyInstaller.utils.hooks import collect_all, collect_data_files

ROOT = Path(SPECPATH).resolve().parent

winrt_datas, winrt_bins, winrt_imports = collect_all("winrt")
tz_datas = collect_data_files("tzdata")

hidden_imports = sorted(
    set(
        winrt_imports
        + [
            "zoneinfo",
            "app.ui.design_widgets",
            "app.ui.minimal_hub",
            "app.ui.weather_tab",
            "app.ui.clipboard_tab",
            "app.ui.gemini_tab",
            "app.ui.shelf_tab",
            "app.ui.settings_window",
            "app.ui.notifications_tab",
            "app.ui.onboarding_dialog",
            "app.ui.game_bar_widget",
            "app.ui.perf_overlay",
            "app.ui.mascot",
            "app.ui.screenshot_editor",
            "app.ui.hotkey_filter",
            "app.ui.controllers",
            "app.ui.controllers.gaming_controller",
            "app.ui.controllers.contextual_actions_controller",
            "app.ui.controllers.otp_controller",
            "app.ui.controllers.media_aura_controller",
            "app.ui.controllers.morph_renderer",
            "app.version",
            "app.crypto",
            "app.services.archive_utils",
            "app.services.win32_helpers",
            "app.services.win32_windows",
            "app.services.updater_service",
            "app.services.download_monitor",
            "app.services.context_service",
            "app.services.discord_service",
            "modules.game_tracker",
            "modules.gamepad_monitor",
            "modules.vram_guard",
            "modules.display_audio",
            "modules.game_library",
            "modules.otp_reader",
        ]
    )
)

excludes = [
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebEngineQuick",
    "PySide6.QtWebChannel",
    "PySide6.QtQuick",
    "PySide6.QtQuickWidgets",
    "PySide6.QtQuick3D",
    "PySide6.QtQuickControls2",
    "PySide6.QtQml",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DRender",
    "PySide6.Qt3DInput",
    "PySide6.Qt3DLogic",
    "PySide6.Qt3DExtras",
    "PySide6.Qt3DAnimation",
    "PySide6.QtCharts",
    "PySide6.QtDataVisualization",
    "PySide6.QtGraphs",
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
    "PySide6.QtPositioning",
    "PySide6.QtLocation",
    "PySide6.QtBluetooth",
    "PySide6.QtNfc",
    "PySide6.QtSensors",
    "PySide6.QtSerialPort",
    "PySide6.QtSql",
    "PySide6.QtTest",
    "PySide6.QtDesigner",
    "PySide6.QtHelp",
    "PySide6.QtSvg",
    "PySide6.QtSvgWidgets",
    "PySide6.QtOpenGL",
    "PySide6.QtOpenGLWidgets",
    "PySide6.QtNetwork",
    "PySide6.QtPrintSupport",
    "PySide6.QtStateMachine",
    "PySide6.QtSpatialAudio",
    "PySide6.QtTextToSpeech",
    "PySide6.QtWebSockets",
    "PySide6.QtXml",
    "PySide6.QtRemoteObjects",
    "PySide6.QtScxml",
    "PySide6.QtVirtualKeyboard",
    "PySide6.QtHttpServer",
    "PySide6.QtAxContainer",
    "requests",
    "urllib3",
    "charset_normalizer",
    "openpyxl",
    "et_xmlfile",
    "mutagen",
    "PIL",
    "win32com",
    "pythoncom",
    "pywintypes",
    "tkinter",
    "_tkinter",
    "unittest",
    "pydoc",
    "pdb",
]

datas = [
    (str(ROOT / "assets" / "ailand.ico"), "assets"),
    (str(ROOT / "assets" / "ailand_256.png"), "assets"),
] + tz_datas + winrt_datas

a = Analysis(
    [str(ROOT / "main.py")],
    pathex=[str(ROOT)],
    binaries=winrt_bins,
    datas=datas,
    hiddenimports=hidden_imports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=1,
)

_DROP_BINARY_PREFIXES = (
    "qt6webengine",
    "qt6quick",
    "qt6qml",
    "qt6pdf",
    "qt63d",
    "qt6charts",
    "qt6multimedia",
    "qt6designer",
    "qt6virtualkeyboard",
    "qt6datavisualization",
    "qt6graphs",
    "qt6location",
    "qt6positioning",
    "qt6sql",
    "qt6svg",
    "qt6network",
    "qt6printsupport",
    "qt6opengl",
    "qt6spatialaudio",
    "qt6texttospeech",
    "qt6websockets",
    "qt6remoteobjects",
    "qt6scxml",
    "qt6httpserver",
    "opengl32sw.dll",
    "d3dcompiler_47.dll",
)

def _keep_entry(entry) -> bool:
    name = str(entry[0]).replace("\\", "/").lower()
    base = name.rsplit("/", 1)[-1]
    return not any(base.startswith(p) for p in _DROP_BINARY_PREFIXES)

a.binaries = TOC([b for b in a.binaries if _keep_entry(b)])

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Ailand",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(ROOT / "assets" / "ailand.ico"),
    version=str(ROOT / "build_scripts" / "version_info.txt"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="Ailand",
)
