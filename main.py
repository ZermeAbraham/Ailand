"""Punto de entrada de Ailand v2.2 Dynamic Island."""

from __future__ import annotations

import ctypes
import logging
from logging.handlers import RotatingFileHandler
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QLockFile, Qt, QTimer, qInstallMessageHandler
from PySide6.QtGui import QIcon, QPixmapCache
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from app.config import (
    APP_VERSION,
    HOTKEY_ID_DISP_1,
    HOTKEY_ID_DISP_2,
    HOTKEY_ID_DISP_3,
    HOTKEY_ID_DISP_4,
    HOTKEY_ID_DISP_5,
    HOTKEY_ID_DISCORD_HUD,
    HOTKEY_ID_GEMINI_QUICK,
    HOTKEY_ID_HDR_TOGGLE,
    HOTKEY_ID_ORB_MODE,
    HOTKEY_ID_PERF_OVERLAY,
    HOTKEY_ID_SCREENSHOT,
    HOTKEY_ID_UI_MODE,
    LOCK_FILE,
    LOG_FILE,
    ensure_directories,
    resource_path,
)
from app.icons import draw_icon_pixmap
from app.services.updater_service import (
    confirm_update_healthy,
    mark_update_app_initialized,
    reconcile_update_state_on_startup,
)
from app.storage import StorageManager
from app.themes import build_stylesheet
from app.ui.island_window import GlobalHotkeyFilter, IslandWindow


def _setup_logging() -> logging.Logger:
    ensure_directories()
    logger = logging.getLogger("ailand")
    logger.setLevel(logging.INFO)
    if not logger.handlers:
        fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
        fh = RotatingFileHandler(
            LOG_FILE,
            maxBytes=2 * 1024 * 1024,
            backupCount=3,
            encoding="utf-8",
        )
        fh.setFormatter(fmt)
        logger.addHandler(fh)
        if sys.stdout is not None:
            sh = logging.StreamHandler(sys.stdout)
            sh.setFormatter(fmt)
            logger.addHandler(sh)
    return logger


def _qt_message_handler(mode, _ctx, message: str) -> None:
    log = logging.getLogger("ailand.qt")
    if "Warning" in str(mode):
        log.warning("Qt: %s", message)
    elif "Critical" in str(mode) or "Fatal" in str(mode):
        log.error("Qt: %s", message)


def _register_hotkeys(hwnd: int) -> tuple[bool, bool, bool, bool, bool, dict[int, bool], bool, bool]:
    ok_shot = False
    ok_quick = False
    ok_ui = False
    ok_orb = False
    ok_overlay = False
    ok_hdr = False
    ok_discord = False
    disp_ok: dict[int, bool] = {}
    try:
        # Alt + Shift + S (0x4005 = MOD_ALT|MOD_SHIFT|MOD_NOREPEAT, 0x53 = 'S')
        ok_shot = bool(ctypes.windll.user32.RegisterHotKey(int(hwnd), HOTKEY_ID_SCREENSHOT, 0x4005, 0x53))
    except Exception:
        pass
    try:
        # Ctrl + Alt + Espacio (0x4003 = MOD_ALT|MOD_CONTROL|MOD_NOREPEAT, 0x20 = VK_SPACE)
        ok_quick = bool(ctypes.windll.user32.RegisterHotKey(int(hwnd), HOTKEY_ID_GEMINI_QUICK, 0x4003, 0x20))
    except Exception:
        pass
    try:
        # Ctrl + Alt + V (0x56 = 'V')
        ok_ui = bool(ctypes.windll.user32.RegisterHotKey(int(hwnd), HOTKEY_ID_UI_MODE, 0x4003, 0x56))
    except Exception:
        pass
    try:
        # Ctrl + Alt + S (0x53 = 'S')
        ok_orb = bool(ctypes.windll.user32.RegisterHotKey(int(hwnd), HOTKEY_ID_ORB_MODE, 0x4003, 0x53))
    except Exception:
        pass
    try:
        # Ctrl + Alt + O (0x4F = 'O')
        ok_overlay = bool(ctypes.windll.user32.RegisterHotKey(int(hwnd), HOTKEY_ID_PERF_OVERLAY, 0x4003, 0x4F))
    except Exception:
        pass
    # Ctrl + Alt + Shift + 1..5 (0x4007 = MOD_ALT|MOD_CONTROL|MOD_SHIFT|MOD_NOREPEAT, '1'..'5' = 0x31..0x35)
    for offset, hk_id in enumerate(
        (HOTKEY_ID_DISP_1, HOTKEY_ID_DISP_2, HOTKEY_ID_DISP_3, HOTKEY_ID_DISP_4, HOTKEY_ID_DISP_5)
    ):
        try:
            disp_ok[hk_id] = bool(
                ctypes.windll.user32.RegisterHotKey(int(hwnd), hk_id, 0x4007, 0x31 + offset)
            )
        except Exception:
            disp_ok[hk_id] = False
    try:
        # Ctrl + Alt + Shift + H (0x48 = 'H')
        ok_hdr = bool(ctypes.windll.user32.RegisterHotKey(int(hwnd), HOTKEY_ID_HDR_TOGGLE, 0x4007, 0x48))
    except Exception:
        pass
    try:
        # Ctrl + Alt + D (0x44 = 'D')
        ok_discord = bool(ctypes.windll.user32.RegisterHotKey(int(hwnd), HOTKEY_ID_DISCORD_HUD, 0x4003, 0x44))
    except Exception:
        pass
    return ok_shot, ok_quick, ok_ui, ok_orb, ok_overlay, disp_ok, ok_hdr, ok_discord


def _unregister_hotkeys(
    hwnd: int,
    ok_shot: bool,
    ok_quick: bool,
    ok_ui: bool,
    ok_orb: bool,
    ok_overlay: bool = False,
    disp_ok: Optional[dict[int, bool]] = None,
    ok_hdr: bool = False,
    ok_discord: bool = False,
) -> None:
    try:
        if ok_shot:
            ctypes.windll.user32.UnregisterHotKey(int(hwnd), HOTKEY_ID_SCREENSHOT)
        if ok_quick:
            ctypes.windll.user32.UnregisterHotKey(int(hwnd), HOTKEY_ID_GEMINI_QUICK)
        if ok_ui:
            ctypes.windll.user32.UnregisterHotKey(int(hwnd), HOTKEY_ID_UI_MODE)
        if ok_orb:
            ctypes.windll.user32.UnregisterHotKey(int(hwnd), HOTKEY_ID_ORB_MODE)
        if ok_overlay:
            ctypes.windll.user32.UnregisterHotKey(int(hwnd), HOTKEY_ID_PERF_OVERLAY)
        if ok_hdr:
            ctypes.windll.user32.UnregisterHotKey(int(hwnd), HOTKEY_ID_HDR_TOGGLE)
        if ok_discord:
            ctypes.windll.user32.UnregisterHotKey(int(hwnd), HOTKEY_ID_DISCORD_HUD)
        if disp_ok:
            for hk_id, registered in disp_ok.items():
                if registered:
                    ctypes.windll.user32.UnregisterHotKey(int(hwnd), hk_id)
    except Exception:
        pass


def _load_app_icon() -> QIcon:
    ico_path = resource_path("assets/ailand.ico")
    if ico_path.exists():
        icon = QIcon(str(ico_path))
        if not icon.isNull():
            return icon
    return QIcon(draw_icon_pixmap("gemini", size=32, color="#E0526D"))


def _run_smoke_test(app: QApplication) -> int:
    import importlib

    tmp_dir = Path(tempfile.mkdtemp(prefix="ailand_smoke_"))
    storage = None
    island = None
    try:
        for mod_name in (
            "winrt.windows.media.control",
            "winrt.windows.ui.notifications.management",
            "app.ui.minimal_hub",
            "app.ui.weather_tab",
            "app.ui.clipboard_tab",
            "app.ui.gemini_tab",
            "app.ui.shelf_tab",
            "app.ui.settings_window",
            "app.ui.notifications_tab",
            "app.ui.onboarding_dialog",
            "app.ui.game_bar_widget",
            "app.ui.screenshot_editor",
            "app.services.context_service",
            "app.services.discord_service",
            "app.services.win32_windows",
            "modules.game_tracker",
            "modules.gamepad_monitor",
            "modules.vram_guard",
            "modules.display_audio",
        ):
            importlib.import_module(mod_name)

        storage = StorageManager(tmp_dir / "smoke.db")
        island = IslandWindow(storage)
        app.setWindowIcon(_load_app_icon())
        island.show()

        from app.ui.onboarding_dialog import OnboardingDialog

        dlg = OnboardingDialog(storage)
        dlg.close()

        for _ in range(10):
            app.processEvents()
            time.sleep(0.02)

        snap = island.telemetry.sample()
        if sys.stdout is not None:
            print(f"FROZEN_SMOKE_OK | Priv={snap.private_mb:.1f} MB", flush=True)
        return 0
    except Exception as exc:
        logging.getLogger("ailand").exception("Fallo en --smoke-test")
        if sys.stdout is not None:
            print(f"FROZEN_SMOKE_FAIL: {exc}", flush=True)
        return 1
    finally:
        if island is not None:
            island.shutdown()
        if storage is not None:
            storage.close()
        app.quit()
        shutil.rmtree(tmp_dir, ignore_errors=True)


def main() -> int:
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Ailand.DynamicIsland.1")
    except Exception:
        pass
    log = _setup_logging()
    qInstallMessageHandler(_qt_message_handler)

    def _excepthook(exc_type, exc_value, exc_tb):
        log.critical("Excepción no controlada", exc_info=(exc_type, exc_value, exc_tb))

    sys.excepthook = _excepthook

    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)
    app.setApplicationName("Ailand")
    app.setQuitOnLastWindowClosed(False)
    QPixmapCache.setCacheLimit(2048)

    if "--smoke-test" in sys.argv[1:]:
        return _run_smoke_test(app)

    lock = QLockFile(str(LOCK_FILE))
    lock.setStaleLockTime(2000)
    if not lock.tryLock(100):
        log.info("Ailand ya se está ejecutando.")
        return 0

    try:
        frozen_app_dir = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else None
        upd_rec = reconcile_update_state_on_startup(app_dir=frozen_app_dir)
        if upd_rec.get("action") != "none":
            log.info("Reconciliación de actualización al inicio: %s", upd_rec)
    except Exception as exc:
        log.warning("Error reconciliando estado de actualización: %s", exc)

    storage = StorageManager()
    island = None
    hotkey_filter = None
    tray = None
    hwnd = 0
    ok_shot = ok_quick = ok_ui = ok_orb = ok_overlay = ok_hdr = ok_discord = False
    disp_ok: dict[int, bool] = {}
    cleaned_up = False

    def _cleanup_once() -> None:
        nonlocal cleaned_up
        if cleaned_up:
            return
        cleaned_up = True
        if hotkey_filter is not None:
            try:
                app.removeNativeEventFilter(hotkey_filter)
            except Exception:
                pass
        if hwnd:
            _unregister_hotkeys(hwnd, ok_shot, ok_quick, ok_ui, ok_orb, ok_overlay, disp_ok, ok_hdr, ok_discord)
            if island is not None:
                try:
                    island.unregister_otp_paste_hotkey(hwnd)
                except Exception:
                    pass
        if island is not None:
            island.shutdown()
        else:
            storage.close()
        if tray is not None:
            try:
                tray.hide()
            except Exception:
                pass
        lock.unlock()

    def _quit_app() -> None:
        _cleanup_once()
        app.quit()

    exit_code = 0
    try:
        island = IslandWindow(storage)
        app_icon = _load_app_icon()
        app.setWindowIcon(app_icon)
        island.show()

        try:
            mark_update_app_initialized()
        except Exception as exc:
            log.debug("No se pudo registrar hito app_initialized: %s", exc)

        def _confirm_boot_health() -> None:
            if island is None or getattr(island, "_shutdown_done", False) or storage.is_closed:
                return
            try:
                ok_h, status_h = confirm_update_healthy()
                if ok_h:
                    log.info("Handshake de salud de actualización confirmado: %s", status_h)
            except Exception as exc:
                log.warning("Error confirmando salud de actualización: %s", exc)

        try:
            health_delay_ms = max(100, int(os.environ.get("AILAND_UPDATE_HEALTH_DELAY_MS", "1500") or "1500"))
        except ValueError:
            health_delay_ms = 1500
        QTimer.singleShot(health_delay_ms, island, _confirm_boot_health)

        hotkey_filter = GlobalHotkeyFilter(
            island.screenshot.capture_region,
            island.open_gemini_quick,
            island.toggle_ui_mode,
            island.toggle_orb_mode,
            on_switch_display_profile=island.switch_display_profile_slot,
            on_toggle_perf_overlay=island.toggle_perf_overlay,
            on_toggle_hdr=island.toggle_monitor_hdr,
            on_power_resume=island.otp_reader.notify_system_resume,
            on_paste_otp=island.paste_active_otp_by_hotkey,
            on_toggle_discord_hud=island.open_discord_voice_hud,
        )
        app.installNativeEventFilter(hotkey_filter)
        hwnd = int(island.winId())
        ok_shot, ok_quick, ok_ui, ok_orb, ok_overlay, disp_ok, ok_hdr, ok_discord = _register_hotkeys(hwnd)
        ok_otp_hk, otp_hk_msg = island.register_otp_paste_hotkey(hwnd)
        if not ok_otp_hk:
            log.info("Atajo global OTP ocupado (%s); pegado disponible desde la isla.", otp_hk_msg)
        if not ok_shot:
            log.info("Atajo global Alt+Shift+S ocupado; captura disponible desde UI/Bandeja.")
        if not ok_quick:
            log.info("Atajo global Ctrl+Alt+Espacio ocupado; consulta rápida disponible desde UI/Bandeja.")
        if not all(disp_ok.values()):
            log.info("Algunos atajos de monitores Ctrl+Alt+Shift+1..5 están ocupados: %s", disp_ok)

        tray = QSystemTrayIcon(app_icon, app)
        tray.setToolTip("Ailand Dynamic Island")
        menu = QMenu()
        act_open = menu.addAction("Abrir / Expandir Isla")
        act_open.triggered.connect(lambda: island.expand("home"))
        act_ui_mode = menu.addAction("Alternar Completa / Minimalista (Ctrl+Alt+V)")
        act_ui_mode.triggered.connect(island.toggle_ui_mode)
        act_orb = menu.addAction("Modo Bolita (Ctrl+Alt+S)")
        act_orb.triggered.connect(island.toggle_orb_mode)
        act_game_bar = menu.addAction("Modo Gamer / Game Bar")
        act_game_bar.triggered.connect(island.toggle_game_bar)
        act_overlay = menu.addAction("Overlay Rendimiento (Ctrl+Alt+O)")
        act_overlay.triggered.connect(island.toggle_perf_overlay)
        disp_menu = menu.addMenu("Perfiles de Pantalla")

        def _rebuild_disp_menu() -> None:
            disp_menu.clear()
            entries = island.display_audio.list_profile_entries()
            if not entries:
                act_empty = disp_menu.addAction("Sin perfiles guardados")
                act_empty.setEnabled(False)
                act_new = disp_menu.addAction("Crear primer perfil...")
                act_new.triggered.connect(island.open_display_settings)
            else:
                for idx, entry in enumerate(entries):
                    pid = str(entry.get("id") or "")
                    pname = str(entry.get("name") or pid)
                    hk_hint = f" (Ctrl+Alt+Shift+{idx + 1})" if idx < 5 else ""
                    act_p = disp_menu.addAction(f"{pname}{hk_hint}")
                    act_p.triggered.connect(lambda _=False, k=pid: island.switch_display_profile(k))
                disp_menu.addSeparator()
                act_manage = disp_menu.addAction("Gestionar perfiles...")
                act_manage.triggered.connect(island.open_display_settings)
            disp_menu.addSeparator()
            act_hdr = disp_menu.addAction("Alternar HDR Monitores (Ctrl+Alt+Shift+H)")
            act_hdr.triggered.connect(lambda: island.toggle_monitor_hdr(None))

        disp_menu.aboutToShow.connect(_rebuild_disp_menu)
        _rebuild_disp_menu()

        def _open_onboarding() -> None:
            from app.ui.onboarding_dialog import OnboardingDialog

            dlg = OnboardingDialog(
                storage,
                weather=island.weather,
                converter=island.converter,
                gemini=island.gemini,
                display_audio=island.display_audio,
                on_privacy_changed=island.apply_privacy_preferences,
                on_otp_imap_changed=island.configure_otp_imap,
                on_otp_imap_cleared=island.clear_otp_imap_account,
            )
            dlg.exec()

        act_guide = menu.addAction("Ver guía rápida")
        act_guide.triggered.connect(_open_onboarding)
        act_settings = menu.addAction("Configuración")
        act_settings.triggered.connect(lambda: island.open_settings_window(False))
        act_updates = menu.addAction("Buscar actualizaciones")
        act_updates.triggered.connect(lambda: island.check_for_updates(silent=False))
        act_notifs = menu.addAction("Notificaciones en tiempo real")
        act_notifs.triggered.connect(lambda: island.expand("notifications"))
        act_gemini_quick = menu.addAction("Consulta rápida / Conversor (Ctrl+Alt+Espacio)")
        act_gemini_quick.triggered.connect(island.open_gemini_quick)
        act_snip = menu.addAction("Capturar Región (Alt+Shift+S)")
        act_snip.triggered.connect(island.screenshot.capture_region)
        act_snip_ocr = menu.addAction("Extraer texto de región (OCR)")
        act_snip_ocr.triggered.connect(island.capture_region_for_ocr)
        act_full = menu.addAction("Capturar Pantalla Completa")
        act_full.triggered.connect(island.screenshot.capture_fullscreen)
        menu.addSeparator()
        act_center = menu.addAction("Recentrar Isla")
        act_center.triggered.connect(island.recenter_island)
        act_collapse = menu.addAction("Contraer")
        act_collapse.triggered.connect(island.collapse)
        menu.addSeparator()

        island.request_quit.connect(_quit_app)
        app.aboutToQuit.connect(_cleanup_once)
        act_quit = menu.addAction("Salir de Ailand")
        act_quit.triggered.connect(_quit_app)

        def _restyle_tray_menus(_theme=None) -> None:
            qss = build_stylesheet(island._effective_theme(), island._font_scale)
            menu.setStyleSheet(qss)
            disp_menu.setStyleSheet(qss)

        _restyle_tray_menus()
        island.theme_changed.connect(_restyle_tray_menus)
        tray.setContextMenu(menu)
        tray.activated.connect(
            lambda reason: island.expand() if reason == QSystemTrayIcon.ActivationReason.Trigger else None
        )
        tray.show()

        if (
            os.environ.get("AILAND_SKIP_ONBOARDING") != "1"
            and not storage.get_setting("onboarding_done", False)
        ):
            QTimer.singleShot(350, island, _open_onboarding)

        def _prune_caches_deferred() -> None:
            if island is None or getattr(island, "_shutdown_done", False) or storage.is_closed:
                return
            try:
                storage.prune_stale_caches()
            except Exception as exc:
                log.debug("Poda periódica de cachés omitida: %s", exc)

        QTimer.singleShot(15000, island, _prune_caches_deferred)

        log.info("Ailand v%s iniciado correctamente.", APP_VERSION)
        exit_code = app.exec()
    finally:
        _cleanup_once()
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
