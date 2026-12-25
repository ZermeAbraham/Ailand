"""Suite integral de verificación funcional v3.0, conversor, audio WASAPI, modos UI, telemetría y snapshots."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import gc
import logging
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from PySide6.QtCore import QEasingCurve, QMimeData, QPointF, QPropertyAnimation, QRectF, Qt, QUrl, QVariantAnimation, qInstallMessageHandler
from PySide6.QtGui import QColor, QDragEnterEvent, QDragLeaveEvent, QDragMoveEvent, QDropEvent, QEnterEvent, QFont, QImage, QLinearGradient, QPainter, QPixmap, QWheelEvent
from PySide6.QtWidgets import QApplication

from app.config import MAX_CLIPBOARD_TEXT_CHARS, QA_SNAPSHOTS_DIR, VRAM_ALERT_DURATION_MS, ensure_directories
from app.glass import extract_album_palette_and_wash, make_blurred_backdrop
from app.http_client import _build_url
from app.services.audio_meter_service import AudioMeterService
from app.services.clipboard_service import ClipboardService
from app.services.converter_service import SmartConverterService
from app.services.download_monitor import (
    DownloadMonitorService,
    _POLL_ACTIVE_MS,
    get_live_file_size,
)
from app.services.gemini_service import GeminiService, build_gemini_payload
from app.services.lyrics_service import LyricsService, parse_lrc
from app.services.media_service import MediaSnapshot, _generate_demo_artwork, normalize_media_app_name
from app.services.notification_service import NotificationService
from app.services.pomodoro_service import PomodoroService
from app.services.shelf_ocr_service import ShelfOcrService
from app.services.system_monitor import is_heavy_game_exe, is_startup_enabled
from app.services.telemetry_service import ProcessTelemetry
from app.services.win32_windows import close_process_cleanly
from app.storage import StorageManager
from app.themes import get_theme
from app.ui.compact_pill import resolve_compact_lyric_text
from app.ui.island_window import IslandWindow
from app.ui.motion import (
    eval_spring,
    lerp_rect_clamped,
    spring_collapse,
    spring_drop_pop,
    spring_expand,
    spring_micro,
    spring_orb_bounce,
)

DEMO_LRC = "\n".join(
    [
        "[00:00.00] Bienvenido a Ailand",
        "[00:03.50] Tu isla interactiva y ligera para Windows",
        "[00:07.00] Accidentally uncovered a new one yesterday",
        "[00:10.50] Controla Spotify, YouTube o tu navegador con estilo minimalista",
        "[00:14.00] Organiza tus tareas, Outlook y enfoque Pomodoro",
        "[00:17.50] Captura pantalla y guarda tu historial al instante",
    ]
)

qt_warnings: list[str] = []


def _qt_handler(mode, _ctx, msg: str) -> None:
    if "Warning" in str(mode) or "Critical" in str(mode) or "Fatal" in str(mode):
        qt_warnings.append(f"[{mode}] {msg}")


def _wait_morph(island: IslandWindow, max_iters: int = 40) -> None:
    for _ in range(max_iters):
        QApplication.processEvents()
        if island._morph_anim.state() != QVariantAnimation.State.Running:
            break
        time.sleep(0.02)
    for _ in range(4):
        QApplication.processEvents()
        time.sleep(0.01)


def test_spring_motion_curves() -> None:
    for fn in (eval_spring, spring_expand, spring_collapse, spring_orb_bounce, spring_micro, spring_drop_pop):
        assert fn(0.0) == 0.0, f"{fn.__name__}(0) debe ser 0"
        assert abs(fn(1.0) - 1.0) < 1e-6, f"{fn.__name__}(1) debe ser 1"
    orb_vals = [spring_orb_bounce(i / 40.0) for i in range(41)]
    assert max(orb_vals) > 1.03, "spring_orb_bounce debe tener rebote elástico (> 1.03)"
    assert max(orb_vals) < 1.25, "spring_orb_bounce overshoot excesivo"

    bounds = QRectF(0.0, 0.0, 640.0, 320.0)
    start = QRectF(20.0, 8.0, 600.0, 280.0)
    target = QRectF(300.0, 8.0, 40.0, 40.0)
    for k in (-0.1, 0.5, 1.15):
        r = lerp_rect_clamped(start, target, k, bounds)
        assert r.left() >= bounds.left() + 1.9
        assert r.right() <= bounds.right() - 1.9
        assert r.top() >= bounds.top()
        assert r.bottom() <= bounds.bottom() - 1.9
        assert r.width() >= 4.0 and r.height() >= 4.0
    print("[PASS] Curvas Spring Physics y clamping de geometría")
def _save_composited_snapshot(widget: IslandWindow, out_path: Path, dark_backdrop: bool = True) -> None:
    if hasattr(widget, "visible_pill_rect"):
        crop = widget.visible_pill_rect().toAlignedRect().adjusted(-12, -12, 12, 12).intersected(widget.rect())
        fg = widget.grab(crop)
    else:
        fg = widget.grab()
    w, h = fg.width(), fg.height()
    canvas = QPixmap(w, h)
    p = QPainter(canvas)
    grad = QLinearGradient(0, 0, w, h)
    if dark_backdrop:
        grad.setColorAt(0.0, QColor("#1D4ED8"))
        grad.setColorAt(0.5, QColor("#7C3AED"))
        grad.setColorAt(1.0, QColor("#0F766E"))
    else:
        grad.setColorAt(0.0, QColor("#E0F2FE"))
        grad.setColorAt(0.5, QColor("#FCE7F3"))
        grad.setColorAt(1.0, QColor("#DCFCE7"))
    p.fillRect(0, 0, w, h, grad)
    p.drawPixmap(0, 0, fg)
    p.end()
    assert canvas.save(str(out_path), "PNG")


def test_storage_concurrency(tmp_dir: Path) -> None:
    st = StorageManager(db_path=tmp_dir / "test_storage.db")
    errors: list[Exception] = []

    def worker(idx: int) -> None:
        try:
            for j in range(15):
                st.add_todo(f"Tarea {idx}-{j}", "alta" if j % 2 == 0 else "media")
                st.set_setting(f"k_{idx}", {"val": j})
                st.list_todos("all")
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not errors, f"Errores SQLite: {errors}"
    done, total = st.todo_counts()
    assert total == 60 and done == 0
    st.close()
    print("[PASS] StorageManager concurrencia y CRUD")


def test_media_norm_converter_and_services(tmp_dir: Path) -> None:
    # 1) Normalización de nombres UWP/SMTC (sin SpotifyMusic_zpdnekdrzrea0)
    assert normalize_media_app_name("SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify") == "Spotify"
    assert normalize_media_app_name("SpotifyMusic_zpdnekdrzrea0") == "Spotify"
    assert normalize_media_app_name("msedge.exe") == "Edge"
    assert normalize_media_app_name("chrome.exe") == "Chrome"
    assert normalize_media_app_name("vlc.exe") == "VLC"
    assert normalize_media_app_name("Microsoft.ZuneMusic_8wekyb3d8bbwe!Microsoft.ZuneMusic") == "Media Player"

    # 2) Conversor instantáneo estilo Nusa
    st = StorageManager(db_path=tmp_dir / "conv.db")
    conv = SmartConverterService(st)
    r1 = conv.evaluate("1usd to mxn=")
    assert r1 is not None and r1.kind == "currency" and "MXN" in r1.result_text
    r2 = conv.evaluate("100 eur a mxn=")
    assert r2 is not None and r2.kind == "currency" and "MXN" in r2.result_text
    r3 = conv.evaluate("10km to mi=")
    assert r3 is not None and r3.kind == "unit" and "mi" in r3.result_text
    r4 = conv.evaluate("72f to c=")
    assert r4 is not None and "22.22" in r4.result_text
    r5 = conv.evaluate("50kg to lb=")
    assert r5 is not None and "110.23" in r5.result_text
    r6 = conv.evaluate("15% of 840=")
    assert r6 is not None and r6.result_text == "126"
    r7 = conv.evaluate("(25+75)*1.16=")
    assert r7 is not None and "116" in r7.result_text
    r8 = conv.evaluate("15:00 est to cdmx=")
    assert r8 is not None and r8.kind == "timezone"
    assert conv.evaluate("hola como estas") is None

    # 3) AudioMeter WASAPI ctypes
    meter = AudioMeterService()
    peak = meter.sample_peak()
    assert isinstance(peak, float) and 0.0 <= peak <= 1.0
    meter.release()

    # 4) SystemMonitor helpers
    assert isinstance(is_startup_enabled(), bool)
    assert is_heavy_game_exe("VALORANT-Win64-Shipping.exe")
    assert is_heavy_game_exe("cs2.exe")
    assert not is_heavy_game_exe("chrome.exe")

    # 5) Gemini API-only (sin ventana web), migración, thinkingConfig baja latencia y catálogo Free Tier
    import app.services.gemini_service as gmod

    assert not hasattr(gmod, "GeminiWebCompanion"), "GeminiWebCompanion debe estar eliminado"
    assert GeminiService.DEFAULT_MODEL == "gemini-3.5-flash-lite"
    assert "gemini-2.0-flash" not in GeminiService.DEFAULT_MODELS
    assert "gemini-3.8-flash" in GeminiService.DEFAULT_MODELS
    assert GeminiService.short_model_label("gemini-3.5-flash-lite") == "3.5 Flash-Lite"
    assert GeminiService.short_model_label("gemini-3.8-flash") == "3.8 Flash"
    assert GeminiService.short_model_label("gemini-4-hydrogen") == "4 Hydrogen"

    gs = GeminiService(st)
    st.set_setting("gemini_model", "gemini-2.0-flash")
    assert gs.get_model() == "gemini-3.5-flash-lite"
    st.set_setting("gemini_model", "gemini-2.0-flash-lite")
    assert gs.get_model() == "gemini-3.5-flash-lite"
    st.set_setting("gemini_model", "models/gemini-1.5-flash")
    assert gs.get_model() == "gemini-3.5-flash-lite"

    p_lite = build_gemini_payload([], "Hola", model="gemini-3.5-flash-lite", quick_mode=True)
    assert p_lite["generationConfig"]["thinkingConfig"]["thinkingLevel"] == "minimal"
    assert p_lite["generationConfig"]["maxOutputTokens"] == 512
    p_flash = build_gemini_payload([], "Hola", model="gemini-3.8-flash")
    assert p_flash["generationConfig"]["thinkingConfig"]["thinkingLevel"] == "low"

    filtered = GeminiService._filter_models_response(
        {
            "models": [
                {"name": "models/gemini-2.0-flash", "supportedGenerationMethods": ["generateContent"]},
                {"name": "models/gemini-2.5-flash", "supportedGenerationMethods": ["generateContent"]},
                {"name": "models/gemini-3.8-flash", "supportedGenerationMethods": ["generateContent"]},
                {"name": "models/gemini-3.5-flash-lite", "supportedGenerationMethods": ["generateContent"]},
                {"name": "models/gemini-embedding-001", "supportedGenerationMethods": ["embedContent"]},
            ]
        }
    )
    assert [m[0] for m in filtered] == [
        "gemini-3.5-flash-lite",
        "gemini-3.8-flash",
        "gemini-2.5-flash",
    ]

    # Persistencia del chat Gemini en SQLite entre instancias
    st.add_gemini_message("user", "Hola persistente")
    st.add_gemini_message("model", "Respuesta guardada", "gemini-3.5-flash-lite")
    gs2 = GeminiService(st)
    assert len(gs2.history) == 2
    assert gs2.history[0]["text"] == "Hola persistente"
    assert gs2.history[1]["model"] == "gemini-3.5-flash-lite"
    gs2.clear_history()
    assert gs2.history == [] and st.list_gemini_messages() == []

    st.close()
    print("[PASS] Media norm + SmartConverter + AudioMeter WASAPI + SystemMonitor + API-Only Gemini")


def test_album_aura_and_lyrics() -> None:
    art = _generate_demo_artwork()
    aura = extract_album_palette_and_wash(art)
    assert aura.primary.isValid() and aura.secondary.isValid()
    assert aura.accent_hex.startswith("#") and len(aura.accent_hex) == 7
    assert aura.wash_pixmap is not None and not aura.wash_pixmap.isNull()

    backdrop = make_blurred_backdrop(art)
    assert backdrop is not None and not backdrop.isNull()

    parsed = parse_lrc(DEMO_LRC)
    assert len(parsed) >= 6
    assert LyricsService.active_line_index(parsed, 7500, 0) == 2

    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        (td_path / "song.lrc").write_text(DEMO_LRC, encoding="utf-8")
        st = StorageManager(db_path=td_path / "lyr.db")
        ls = LyricsService(st)
        results = []
        ls.lyrics_ready.connect(lambda *args: results.append(args))
        ls.fetch_lyrics("Ailand Ambient Demo", "Ailand Studio", 28, str(td_path / "song.wav"))
        QApplication.processEvents()
        assert len(results) == 1 and len(results[0][1]) >= 6
        st.close()
    print("[PASS] Album Aura paleta/wash/backdrop + LyricsService")


def test_clipboard_and_pomo(tmp_dir: Path) -> None:
    st = StorageManager(db_path=tmp_dir / "cp.db")

    clip = ClipboardService(st)
    id1 = clip.record_text("Texto de prueba Ailand v3")
    id2 = clip.record_text("Texto de prueba Ailand v3")
    assert id1 == id2

    # Límites configurables de portapapeles (textos, fotos, truncado y borrado en disco)
    clip.set_limits(3, 2)
    for k in range(5):
        clip.record_text(f"Nota límite #{k} " + ("x" * 20))
    long_id = clip.record_text("A" * (MAX_CLIPBOARD_TEXT_CHARS + 500))
    assert long_id is not None
    stored_texts = clip.list_items("text")
    assert len(stored_texts) == 3
    assert len(stored_texts[0]["content_text"]) == MAX_CLIPBOARD_TEXT_CHARS

    created_paths = []
    for col_hex in ("#EF4444", "#3B82F6", "#10B981", "#F59E0B"):
        im = QImage(64, 64, QImage.Format.Format_RGBA8888)
        im.fill(QColor(col_hex))
        clip.record_image(im)
        for row in clip.list_items("image"):
            if row["image_path"] and row["image_path"] not in created_paths:
                created_paths.append(row["image_path"])
    assert clip.counts() == (3, 2), f"Conteo esperado (3, 2), obtuvo {clip.counts()}"
    surviving = {row["image_path"] for row in clip.list_items("image")}
    assert len(surviving) == 2
    for old_p in created_paths:
        if old_p not in surviving:
            assert not Path(old_p).exists(), f"Imagen podada no fue borrada del disco: {old_p}"
    clip.clear_unpinned()

    pomo = PomodoroService(st)
    pomo.set_mode("focus")
    assert pomo.formatted_time() == "25:00"
    st.close()
    print("[PASS] Clipboard + Pomodoro")


def test_shelf_ocr_gemini_telemetry(tmp_dir: Path) -> None:
    ocr_img_path = tmp_dir / "shelf_sample.png"
    qimg = QImage(460, 120, QImage.Format.Format_RGBA8888)
    qimg.fill(QColor("#FFFFFF"))
    p = QPainter(qimg)
    f = QFont("Segoe UI", 28)
    f.setPixelSize(30)
    f.setBold(True)
    p.setFont(f)
    p.setPen(QColor("#111827"))
    p.drawText(qimg.rect(), Qt.AlignmentFlag.AlignCenter, "AILAND GAMING 2026")
    p.end()
    assert qimg.save(str(ocr_img_path), "PNG")

    shelf = ShelfOcrService()
    assert shelf.add_files([str(ocr_img_path)]) == 1
    assert len(shelf.items) == 1
    shelf.clear_all()
    assert len(shelf.items) == 0

    payload = build_gemini_payload(
        history=[{"role": "user", "text": "Hola"}],
        prompt="Analiza la imagen",
        image_path=str(ocr_img_path),
        system_instruction="Sé breve",
    )
    assert len(payload["contents"]) == 2
    assert "inline_data" in payload["contents"][1]["parts"][0]

    tel = ProcessTelemetry()
    m = tel.sample()
    assert m.pid > 0 and m.ram_mb > 5.0 and m.private_mb > 5.0

    for forbidden in (
        "PIL",
        "pythoncom",
        "win32com",
        "app.services.outlook_service",
        "app.ui.calendar_tab",
        "requests",
        "PySide6.QtMultimedia",
        "PySide6.QtWebEngineCore",
        "mutagen",
    ):
        assert forbidden not in sys.modules, f"{forbidden} no debería estar cargado"
    assert _build_url("https://api.test/v1", {"q": "hola"}) == "https://api.test/v1?q=hola"

    st_n = StorageManager(db_path=tmp_dir / "notif.db")
    ns = NotificationService(st_n)
    arrived = []
    ns.notification_arrived.connect(lambda it: arrived.append(it))
    ns.send_test_notification()
    assert len(arrived) == 1 and ns.unread_count == 1
    ns.shutdown()
    st_n.close()
    print(f"[PASS] Shelf, cero dependencias pesadas, Gemini payload, Notif y Telemetría ({m.private_mb} MB priv)")


def test_ui_v3_features_and_snapshots(tmp_dir: Path) -> None:
    snaps_dir = Path(os.environ.get("AILAND_QA_DIR") or str(QA_SNAPSHOTS_DIR))
    snaps_dir.mkdir(parents=True, exist_ok=True)
    for old_png in snaps_dir.glob("*.png"):
        try:
            old_png.unlink(missing_ok=True)
        except OSError:
            pass

    st = StorageManager(db_path=tmp_dir / "ui.db")
    st.add_todo("Revisar pendientes de proyecto", "alta")
    st.add_todo("Probar Estante Flotante y OCR", "media")
    st.add_todo("Completar 2 ciclos Pomodoro", "baja")

    st.set_weather_cache(
        "current",
        {
            "city": "León",
            "region": "Guanajuato, México",
            "latitude": 21.12,
            "longitude": -101.68,
            "temp": 22,
            "feels_like": 21,
            "humidity": 44,
            "wind_kmh": 10,
            "precipitation": 0.0,
            "is_day": True,
            "code": 1,
            "condition": "Mayormente despejado",
            "hourly": [
                {"hour": "10:00", "temp": 19, "code": 1},
                {"hour": "11:00", "temp": 22, "code": 1},
                {"hour": "12:00", "temp": 24, "code": 0},
                {"hour": "13:00", "temp": 25, "code": 0},
                {"hour": "14:00", "temp": 25, "code": 2},
                {"hour": "15:00", "temp": 24, "code": 2},
            ],
            "daily": [
                {"day": "Hoy", "code": 1, "max": 25, "min": 12, "rain_prob": 5},
                {"day": "Mié", "code": 0, "max": 26, "min": 13, "rain_prob": 0},
                {"day": "Jue", "code": 2, "max": 24, "min": 12, "rain_prob": 15},
                {"day": "Vie", "code": 0, "max": 25, "min": 13, "rain_prob": 5},
                {"day": "Sáb", "code": 0, "max": 26, "min": 13, "rain_prob": 0},
            ],
            "updated_str": "09:45",
            "offline": False,
        },
    )

    island = IslandWindow(st)
    island.clipboard.record_text("https://lrclib.net — Letras sincronizadas para Ailand")
    demo_img = QImage(160, 90, QImage.Format.Format_RGBA8888)
    demo_img.fill(QColor("#EC4899"))
    island.clipboard.record_image(demo_img)
    sample_pdf = tmp_dir / "Presupuesto_Q4.pdf"
    sample_pdf.write_bytes(b"%PDF-1.4\n%Demo")
    sample_xlsx = tmp_dir / "Metricas_2026.xlsx"
    sample_xlsx.write_bytes(b"PK\x03\x04demo")
    island.shelf_ocr.add_files([str(sample_pdf), str(sample_xlsx)])
    island.shelf_ocr.add_image(demo_img, "Muestra")

    # 0) Píldora ultra-compacta en reposo sobre escenario fijo transparente (0 resize DWM)
    island.media.inject_preview(MediaSnapshot(), None)
    island.show()
    assert not hasattr(island, "_snow_timer"), "El efecto nieve debió eliminarse"
    for _ in range(6):
        QApplication.processEvents()
        time.sleep(0.015)
    full_stage_geom = island.geometry()
    assert island.visible_pill_rect().width() <= 160, (
        f"Píldora en reposo debe ser compacta, obtuvo {island.visible_pill_rect().width()} "
        f"(state={island._state}, toast={island._toast_title!r}, cat={island._toast_category!r})"
    )
    assert "app.ui.win32_layered" not in sys.modules, "No debe secuestrar el HWND WS_EX_LAYERED de Qt6"
    saved_weather = dict(island.weather.current_weather or {})
    island.weather._current_weather = {}
    island._refresh_compact_geometry()
    assert island._compact_pill_width() == 84
    island.weather._current_weather = saved_weather
    island._on_weather_updated(saved_weather)
    for _ in range(18):
        QApplication.processEvents()
        time.sleep(0.02)
    assert island._compact_pill_width() == 124
    assert island.geometry() == full_stage_geom

    # Hit-test alfa por píxel (Win32): las alas transparentes no deben bloquear clics ni hover debajo
    if os.name == "nt":
        try:
            own_hwnd = int(island.winId())
            wfp = ctypes.windll.user32.WindowFromPoint
            wfp.argtypes = [wintypes.POINT]
            wfp.restype = wintypes.HWND
            pr = island.visible_pill_rect()
            hit_trans = int(wfp(wintypes.POINT(island.x() + 12, island.y() + int(pr.center().y()))) or 0)
            assert hit_trans != own_hwnd, "El área transparente del escenario bloqueó clics debajo"
        except AssertionError:
            raise
        except Exception:
            pass

    island._last_collapse_mono = 0.0
    island.enterEvent(QEnterEvent(QPointF(10, 10), QPointF(10, 10), QPointF(10, 10)))
    assert island._hover_timer.isActive(), "Hover en reposo debe activar _hover_timer"
    island._hover_timer.stop()
    _save_composited_snapshot(island, snaps_dir / "00_compact_idle_mini.png", dark_backdrop=True)

    # 0b) HomeTab adaptativo sin música (oculta reproductor y muestra reloj + conversor inline)
    island._pinned_open = True
    island.expand("home")
    for _ in range(16):
        QApplication.processEvents()
        time.sleep(0.02)
    assert island.geometry() == full_stage_geom, "Expandir por hover/clic no debe redimensionar el HWND"
    assert island._hub_container.isVisible()
    assert island._hub_container.width() >= 850 and island._hub_container.height() >= 450
    assert island.home_tab.hero_stack.currentIndex() == 1
    island.home_tab.idle_cmd_in.setText("1usd to mxn=")
    assert island.home_tab.btn_idle_res.isVisible()
    _save_composited_snapshot(island, snaps_dir / "01_home_idle_no_music.png", dark_backdrop=True)
    island.home_tab.idle_cmd_in.clear()
    island.collapse()
    for _ in range(18):
        QApplication.processEvents()
        time.sleep(0.02)
    assert island.geometry() == full_stage_geom, "Contraer no debe redimensionar el HWND"

    island.media.inject_preview(
        MediaSnapshot(
            source="smtc",
            app_name="Spotify",
            title="Ailand Ambient Demo",
            artist="Ailand Studio",
            is_playing=True,
            position_ms=1000,
            duration_ms=28000,
            has_art=True,
        ),
        _generate_demo_artwork(),
    )
    island._on_lyrics_ready("demo", parse_lrc(DEMO_LRC), "", 0, "Demo")
    for _ in range(12):
        QApplication.processEvents()
        time.sleep(0.02)
    island._wave_level = 1.0

    try:
        # Instrumental '♪' no debe sobre-encoger la píldora ni cortar el título
        island._on_lyrics_ready("demo_inst", parse_lrc("[00:00.00] "), "", 0, "Demo")
        QApplication.processEvents()
        assert resolve_compact_lyric_text(island.media.snapshot, island._active_lyric_line) == (
            "Ailand Ambient Demo — Ailand Studio"
        )
        island._on_lyrics_ready("demo", parse_lrc(DEMO_LRC), "", 0, "Demo")

        # 1) Píldora compacta con letra corta -> mediana -> larga (sin redimensionar el HWND escenario)
        island.collapse()
        island._sync_active_lyric_line(1000)
        island._refresh_compact_geometry()
        for _ in range(24):
            QApplication.processEvents()
            time.sleep(0.02)
        w_short = island._compact_pill_width()
        geom_short = island.geometry()
        _save_composited_snapshot(island, snaps_dir / "02a_compact_lyrics_short.png", dark_backdrop=True)

        island.media.inject_preview(
            MediaSnapshot(
                source="smtc",
                app_name="Spotify",
                title="Ailand Ambient Demo",
                artist="Ailand Studio",
                is_playing=True,
                position_ms=11500,
                duration_ms=28000,
                has_art=True,
            ),
            _generate_demo_artwork(),
        )
        island._sync_active_lyric_line(11500)
        island._refresh_compact_geometry()
        for _ in range(24):
            QApplication.processEvents()
            time.sleep(0.02)
        w_long = island._compact_pill_width()
        assert w_long > w_short, f"Se esperaba ancho dinámico mayor para verso largo ({w_long} vs {w_short})"
        assert island.geometry() == geom_short, "La píldora de letras no debe redimensionar su HWND al cambiar de verso"
        _save_composited_snapshot(island, snaps_dir / "02b_compact_lyrics_long.png", dark_backdrop=True)

        # Morph cruzado de letra ancha <-> Modo Minimalista sin clipping lateral
        island.set_ui_mode("minimal")
        island.expand("home")
        island._on_morph_tick(0.5)
        assert island._current_rect.left() >= 0 and island._current_rect.right() <= island.width()
        for _ in range(18):
            QApplication.processEvents()
            time.sleep(0.02)
        island.collapse()
        island._on_morph_tick(0.5)
        assert island._current_rect.left() >= 0 and island._current_rect.right() <= island.width()
        for _ in range(18):
            QApplication.processEvents()
            time.sleep(0.02)
        island.set_ui_mode("full")

        # Contracción de letra larga -> corta en píldora compacta (escenario intacto)
        island.media.inject_preview(
            MediaSnapshot(
                source="smtc",
                app_name="Spotify",
                title="Ailand Ambient Demo",
                artist="Ailand Studio",
                is_playing=True,
                position_ms=1000,
                duration_ms=28000,
                has_art=True,
            ),
            _generate_demo_artwork(),
        )
        island._sync_active_lyric_line(1000)
        island._refresh_compact_geometry()
        for _ in range(24):
            QApplication.processEvents()
            time.sleep(0.02)
        assert island._compact_pill_width() == w_short
        assert island.geometry() == geom_short

        # 2) Modo Bolita (Orb) animado sobre escenario fijo + transición Fullscreen Micro (vinilo giratorio)
        island.enter_orb_mode()
        assert island._morph_kind == "to_orb" and island._morph_anim.state() == QVariantAnimation.State.Running
        _wait_morph(island)
        orb_pill = island.visible_pill_rect()
        assert island._state == "orb" and orb_pill.width() <= 44 and orb_pill.height() <= 44
        assert island.geometry() == full_stage_geom
        assert island._compact_pulse_timer.interval() <= 40, (
            f"Timer de vinilo lento en modo orb: {island._compact_pulse_timer.interval()}ms"
        )
        spin_before = island._orb_spin_angle
        for _ in range(10):
            QApplication.processEvents()
            time.sleep(0.02)
        assert island._orb_spin_angle != spin_before and island._orb_spin_vel > 5.0, (
            f"El vinilo no giró en orb: angle {spin_before} -> {island._orb_spin_angle}, vel={island._orb_spin_vel}"
        )
        _save_composited_snapshot(island, snaps_dir / "03_orb_mode.png", dark_backdrop=True)

        island.exit_orb_mode()
        assert island._morph_kind == "from_orb" and island._morph_anim.state() == QVariantAnimation.State.Running
        _wait_morph(island)
        assert island._state == "compact" and island.geometry() == full_stage_geom

        # Animación al entrar y salir de pantalla completa (micro-barra)
        prev_al = island._app_launch_animations
        island.set_app_launch_animations(False)
        island._on_fullscreen_changed(True)
        assert island._state == "fullscreen_micro" and island._morph_kind == "to_micro"
        _wait_morph(island)
        micro_pill = island.visible_pill_rect()
        assert micro_pill.width() <= 68 and micro_pill.height() <= 10
        island._on_fullscreen_changed(False)
        assert island._state == "compact" and island._morph_kind == "from_micro"
        _wait_morph(island)
        island.set_app_launch_animations(prev_al)

        # 3) Píldora Rápida Ctrl+Alt+Espacio (compacta, conversor y respuesta streaming sin aplastamiento ni resize)
        island.open_gemini_quick()
        for _ in range(18):
            QApplication.processEvents()
            time.sleep(0.02)
        qa = island._quick_ask_widget
        qa_pill = island.visible_pill_rect()
        assert island._state == "quick_ask" and qa_pill.width() == 560
        assert qa_pill.height() >= 62, f"Altura quick_ask compacta aplastada: {qa_pill.height()}"
        assert island.geometry() == full_stage_geom
        assert qa.prompt_in.height() >= 30 and qa.btn_model.height() >= 26
        _save_composited_snapshot(island, snaps_dir / "04a_quick_ask_compact.png", dark_backdrop=True)

        qa.prompt_in.setText("1usd to mxn=")
        for _ in range(8):
            QApplication.processEvents()
            time.sleep(0.015)
        assert qa.conv_card.isVisible() and qa.conv_card.height() >= 44
        _save_composited_snapshot(island, snaps_dir / "04_quick_ask_converter.png", dark_backdrop=True)

        qa.prompt_in.clear()
        qa.on_quick_stream_chunk("Respuesta en streaming...", "gemini-3.5-flash-lite")
        qa.on_quick_response(
            "Aquí tienes una respuesta rápida y clara desde **3.5 Flash-Lite** con streaming SSE.",
            "gemini-3.5-flash-lite",
        )
        for _ in range(8):
            QApplication.processEvents()
            time.sleep(0.015)
        assert qa.reply_card.isVisible() and qa.reply_card.height() >= 130 and qa.prompt_in.height() >= 30
        _save_composited_snapshot(island, snaps_dir / "04b_quick_ask_reply.png", dark_backdrop=True)
        qa._last_reply = ""
        qa.reply_card.setVisible(False)
        qa = None

        # 4) Expandir Modo Completo y validar rueda del mouse + pestañas rediseñadas
        island._pinned_open = True
        island.expand("home")
        for _ in range(18):
            QApplication.processEvents()
            time.sleep(0.02)
        exp_pill = island.visible_pill_rect()
        assert island._state == "expanded" and exp_pill.width() == 876 and exp_pill.height() >= 480
        assert island.geometry() == full_stage_geom
        assert island.home_tab.hero_stack.currentIndex() == 0

        # Rueda del mouse cambia pestaña
        island._last_wheel_mono = 0.0
        ev_wheel = QWheelEvent(
            QPointF(100, 100),
            QPointF(100, 100),
            QPointF(0, 0).toPoint(),
            QPointF(0, -120).toPoint(),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        )
        island.wheelEvent(ev_wheel)
        assert island._current_tab_id == "music", f"Rueda de mouse debía cambiar a 'music', obtuvo {island._current_tab_id}"

        for tid, fname in (
            ("gemini", "05_gemini_redesigned.png"),
            ("shelf", "09_shelf_file_icons.png"),
        ):
            island.switch_tab(tid, animate=False)
            for _ in range(5):
                QApplication.processEvents()
                time.sleep(0.015)
            _save_composited_snapshot(island, snaps_dir / fname, dark_backdrop=True)

        # 4b) Ventana independiente de Configuración estilo macOS (oscuro, módulos y claro)
        assert "settings" not in island._tabs
        sw = island.open_settings_window(open_integrations=False)
        assert sw.isVisible()
        sw.settings_tab.select_section("appearance")
        for _ in range(5):
            QApplication.processEvents()
            time.sleep(0.015)
        _save_composited_snapshot(sw, snaps_dir / "07_settings_window_dark.png", dark_backdrop=True)

        sw.settings_tab.select_section("modules")
        for _ in range(5):
            QApplication.processEvents()
            time.sleep(0.015)
        _save_composited_snapshot(sw, snaps_dir / "07b_settings_modules_dark.png", dark_backdrop=True)

        # Validar activación/desactivación de módulos (gemini, pomodoro, shelf, weather)
        for mod_id in ("gemini", "pomodoro", "shelf", "weather"):
            sw.settings_tab._module_switches[mod_id].setChecked(False)
            QApplication.processEvents()
            assert not island._modules[mod_id]
            assert not island._nav_buttons[mod_id].isVisible()
        assert not island.home_tab.weather_card.isVisible()
        assert not island.home_tab.pomo_card.isVisible()
        assert not island.home_tab.btn_gemini_quick.isVisible()

        for mod_id in ("gemini", "pomodoro", "shelf", "weather"):
            sw.settings_tab._module_switches[mod_id].setChecked(True)
            QApplication.processEvents()
            assert island._modules[mod_id]
            assert island._nav_buttons[mod_id].isVisible()
        assert island.home_tab.weather_card.isVisible()
        assert island.home_tab.pomo_card.isVisible()
        assert island.home_tab.btn_gemini_quick.isVisible()

        sw.settings_tab.select_section("integrations")
        QApplication.processEvents()
        sw.settings_tab.select_section("system")
        QApplication.processEvents()
        sw.settings_tab.select_section("general")
        island.set_theme("minimal_snow")
        for _ in range(5):
            QApplication.processEvents()
            time.sleep(0.015)
        _save_composited_snapshot(sw, snaps_dir / "08_settings_window_light.png", dark_backdrop=False)
        sw.close()
        sw = None
        for _ in range(4):
            QApplication.processEvents()
        assert island._settings_window is None
        island.set_theme("album_aura")

        # 5) Modo Minimalista ultra-compacto (428x162) con transición animada mode_switch
        island.set_ui_mode("minimal")
        assert island._morph_kind == "mode_switch"
        _wait_morph(island)
        _min_stage_geom = island.geometry()
        min_pill = island.visible_pill_rect()
        assert island._hub_container is None and island._minimal_hub is not None
        assert min_pill.width() == 524 and min_pill.height() >= 188
        assert island._minimal_hub.isVisible() and island._minimal_hub.width() >= 420

        # Estante Minimalista visible automáticamente si ya hay archivos, y oculto al vaciarlo
        assert "shelf" in island._minimal_hub.visible_subtabs()
        assert island._minimal_hub._nav_btns["shelf"].isVisible()
        assert "3" in island._minimal_hub._nav_btns["shelf"].text()
        island.shelf_ocr.clear_all()
        QApplication.processEvents()
        assert "shelf" not in island._minimal_hub.visible_subtabs()
        assert not island._minimal_hub._nav_btns["shelf"].isVisible()

        for sub, fname in (
            ("home", "10b_minimal_home_music.png"),
            ("music", "11_minimal_music.png"),
            ("todos", "12_minimal_todos.png"),
        ):
            island._minimal_hub.switch_subtab(sub)
            for _ in range(4):
                QApplication.processEvents()
            _save_composited_snapshot(island, snaps_dir / fname, dark_backdrop=True)

        # Minimalista sin música (Inicio adaptativo sin reproductor)
        island._minimal_hub.switch_subtab("home")
        island.media.inject_preview(MediaSnapshot(), None)
        for _ in range(5):
            QApplication.processEvents()
        assert island._minimal_hub.home_stack.currentIndex() == 1
        _save_composited_snapshot(island, snaps_dir / "10a_minimal_home_idle.png", dark_backdrop=True)

        # Estante Minimalista Inteligente: dragMove spotlight sin líneas + drop onda expansiva + tiles estilo escritorio
        sample_doc = tmp_dir / "reporte_nusa.txt"
        sample_doc.write_text("Documento de prueba para Estante Minimalista", encoding="utf-8")
        sample_img = tmp_dir / "captura_demo.png"
        _generate_demo_artwork().save(str(sample_img), "PNG")
        mime_drag = QMimeData()
        mime_drag.setUrls([QUrl.fromLocalFile(str(sample_doc)), QUrl.fromLocalFile(str(sample_img))])
        drag_ev = QDragEnterEvent(
            QPointF(210, 40),
            Qt.DropAction.CopyAction,
            mime_drag,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        island.dragEnterEvent(drag_ev)
        move_ev = QDragMoveEvent(
            QPointF(260, 95),
            Qt.DropAction.CopyAction,
            mime_drag,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        island.dragMoveEvent(move_ev)
        for _ in range(4):
            QApplication.processEvents()
            time.sleep(0.015)
        assert island._ui_mode == "minimal", "Drag en minimalista no debe forzar modo completo"
        assert island._minimal_hub.current_subtab() == "shelf"
        assert island._minimal_hub.drop_overlay._drag_active
        assert island._minimal_hub.nav_capsule.height() == 28
        _save_composited_snapshot(island, snaps_dir / "14_minimal_shelf_drag.png", dark_backdrop=True)

        drop_ev = QDropEvent(
            QPointF(260, 95),
            Qt.DropAction.CopyAction,
            mime_drag,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        island.dropEvent(drop_ev)
        for _ in range(4):
            QApplication.processEvents()
            time.sleep(0.015)
        assert island._minimal_hub.drop_overlay._burst_active, "Debe disparar la onda expansiva al soltar"
        for _ in range(30):
            QApplication.processEvents()
            time.sleep(0.02)
        assert island._ui_mode == "minimal", "Drop en minimalista debe permanecer en minimalista"
        assert len(island.shelf_ocr.items) == 2
        assert "shelf" in island._minimal_hub.visible_subtabs()
        assert island._minimal_hub._nav_btns["shelf"].isVisible()
        assert island._minimal_hub._nav_btns["shelf"].geometry().right() <= island._minimal_hub.nav_capsule.width()
        first_tile = island._minimal_hub.s_lay.itemAt(0).widget()
        assert first_tile is not None and first_tile.objectName() == "DesktopTile"
        _save_composited_snapshot(island, snaps_dir / "15_minimal_shelf_items.png", dark_backdrop=True)

        # Regresión Drag-Out: arrastrar archivo fuera del Estante no debe auto-disparar el drop overlay
        island._set_outgoing_drag_state(True)
        assert not island.acceptDrops(), "IslandWindow debe desactivar acceptDrops durante drag-out"
        self_drag_ev = QDragEnterEvent(
            QPointF(210, 40),
            Qt.DropAction.CopyAction,
            mime_drag,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        island.dragEnterEvent(self_drag_ev)
        assert not self_drag_ev.isAccepted(), "No debe auto-aceptar drag saliente propio"
        assert not island._minimal_hub.drop_overlay._drag_active, "Overlay no debe bloquear al sacar archivo"
        island._set_outgoing_drag_state(False)
        assert island.acceptDrops(), "acceptDrops debe restaurarse al terminar el drag-out"

        # dragLeaveEvent limpia siempre el overlay aunque el cursor siga cerca
        island.dragEnterEvent(drag_ev)
        assert island._minimal_hub.drop_overlay._drag_active
        island.dragLeaveEvent(QDragLeaveEvent())
        assert not island._minimal_hub.drop_overlay._drag_active and not island._drag_drop_in_progress

        # SlidingNavCapsule en Modo Minimalista (Inicio -> Música -> Inicio)
        island._minimal_hub.switch_subtab("home", animate=False)
        QApplication.processEvents()
        island._minimal_hub.switch_subtab("music", animate=True)
        assert island._minimal_hub.nav_capsule._slide_anim.state() == QVariantAnimation.State.Running
        for _ in range(18):
            QApplication.processEvents()
            if island._minimal_hub.nav_capsule._slide_anim.state() != QVariantAnimation.State.Running:
                break
            time.sleep(0.02)
        assert abs(island._minimal_hub.nav_capsule._pill_rect.x() - island._minimal_hub._nav_btns["music"].geometry().x()) <= 1.5
        island._minimal_hub.switch_subtab("home", animate=True)
        for _ in range(18):
            QApplication.processEvents()
            if island._minimal_hub.nav_capsule._slide_anim.state() != QVariantAnimation.State.Running:
                break
            time.sleep(0.02)
        assert abs(island._minimal_hub.nav_capsule._pill_rect.x() - island._minimal_hub._nav_btns["home"].geometry().x()) <= 1.5

        # Al vaciar y volver a Inicio, el botón Estante se oculta automáticamente
        island.shelf_ocr.clear_all()
        island._minimal_hub.switch_subtab("home", animate=False)
        QApplication.processEvents()
        assert "shelf" not in island._minimal_hub.visible_subtabs()
        assert not island._minimal_hub._nav_btns["shelf"].isVisible()

        # Portapapeles Efímero (5 min) en Inicio Minimalista y Completo
        island.clipboard.record_text("Factura #4829 - $1,250.00 MXN", notify=False)
        QApplication.processEvents()
        assert island._recent_clip is not None
        assert island._minimal_hub.i_clip_bar.isVisible()

        island.set_ui_mode("full")
        _wait_morph(island)
        assert island.home_tab.recent_clip_card.isVisible()
        _save_composited_snapshot(island, snaps_dir / "16_home_recent_clip.png", dark_backdrop=True)

        # SlidingNavCapsule en Modo Completo (Inicio -> Música -> Inicio)
        island.switch_tab("home", animate=False)
        QApplication.processEvents()
        island.switch_tab("music", animate=True)
        assert island.nav_capsule._slide_anim.state() == QVariantAnimation.State.Running
        for _ in range(18):
            QApplication.processEvents()
            if island.nav_capsule._slide_anim.state() != QVariantAnimation.State.Running:
                break
            time.sleep(0.02)
        assert abs(island.nav_capsule._pill_rect.x() - island._nav_buttons["music"].geometry().x()) <= 1.5
        island.switch_tab("home", animate=True)
        for _ in range(18):
            QApplication.processEvents()
            if island.nav_capsule._slide_anim.state() != QVariantAnimation.State.Running:
                break
            time.sleep(0.02)
        assert abs(island.nav_capsule._pill_rect.x() - island._nav_buttons["home"].geometry().x()) <= 1.5
        island._expire_recent_clip()
        for _ in range(14):
            QApplication.processEvents()
            time.sleep(0.02)
        assert island._recent_clip is None and not island.home_tab.recent_clip_card.isVisible()
        assert any("Factura #4829" in it.get("content_text", "") for it in island.clipboard.list_items("text", ""))
        island.set_ui_mode("minimal")
        _wait_morph(island)

        # Verificar que el cambio de canción en píldora compacta NO dispara toast ni cambia el tema automáticamente
        island.collapse()
        island.media.inject_preview(
            MediaSnapshot(
                source="smtc",
                app_name="Spotify",
                title="Canción Nueva",
                artist="Artista Nuevo",
                is_playing=True,
                position_ms=1000,
                duration_ms=25000,
                has_art=True,
            ),
            _generate_demo_artwork(),
        )
        for _ in range(18):
            QApplication.processEvents()
            time.sleep(0.02)
        assert island._state == "compact" and island._oled_mix > 0.85

        # Quick Ask cambio de altura sin parpadeo
        island.open_gemini_quick()
        for _ in range(14):
            QApplication.processEvents()
            time.sleep(0.015)
        island._quick_ask_widget.prompt_in.setText("1usd to mxn=")
        QApplication.processEvents()
        assert island._quick_ask_widget.conv_card.isVisible()
        island._quick_ask_widget.prompt_in.clear()
        QApplication.processEvents()
        assert not island._quick_ask_widget.conv_card.isVisible()

        # Repetir ciclos expand -> collapse y validar cero resize del HWND + hover + liberación de snapshot
        for target_mode in ("full", "minimal", "full"):
            island.set_ui_mode(target_mode)
            _wait_morph(island)
            stage_geom = island.geometry()
            island.expand("home")
            _wait_morph(island)
            assert island.geometry() == stage_geom, f"Expandir en {target_mode} cambió el HWND"
            if target_mode == "full":
                assert island._hub_container.isVisible() and island._hub_container.width() >= 850 and island._hub_container.height() >= 450
            else:
                assert island._minimal_hub.isVisible() and island._minimal_hub.width() >= 420
            island.collapse()
            _wait_morph(island)
            assert island.geometry() == stage_geom, f"Contraer en {target_mode} cambió el HWND"
            assert island._collapse_snapshot is None, "El snapshot de colapso debe liberarse al terminar el morph"

        island._last_collapse_mono = 0.0
        island._compact_resizing = True
        island.enterEvent(QEnterEvent(QPointF(10, 10), QPointF(10, 10), QPointF(10, 10)))
        assert island._hover_timer.isActive(), "Hover debe funcionar incluso durante ajuste de ancho de letra"
        island._hover_timer.stop()
        island._compact_resizing = False

        # Validar caché de shell en LiquidGlassRenderer y recurso de icono empaquetable
        from app.config import resource_path
        from app.glass import LiquidGlassRenderer
        from app.themes import THEMES
        from app.ui.onboarding_dialog import OnboardingDialog

        assert resource_path("assets/ailand.ico").exists(), "Falta assets/ailand.ico"
        cache_renderer = LiquidGlassRenderer()
        cache_img = QImage(360, 80, QImage.Format.Format_ARGB32_Premultiplied)
        cache_p = QPainter(cache_img)
        cache_rect = QRectF(14, 14, 300, 40)
        cache_theme = THEMES["album_aura"]
        cache_renderer.paint_island_shell(cache_p, cache_rect, 20.0, cache_theme, is_compact=True)
        cache_renderer.paint_island_shell(cache_p, cache_rect, 20.0, cache_theme, is_compact=True)
        cache_p.end()
        assert len(cache_renderer._shell_cache) == 1, "El shell cache debe poblarse en el 2do frame idéntico"
        cache_renderer.clear()
        assert len(cache_renderer._shell_cache) == 0, "clear() debe limpiar el shell cache"
        del cache_img, cache_renderer

        # Medir RAM en reposo (CPU Ligero puro < 100 MB en Minimalista y Completa)
        island.set_ui_mode("minimal")
        island.collapse()
        _wait_morph(island)
        island._trim_if_compact()
        assert island._quick_ask_widget is None, "QuickAsk debe destruirse al volver a reposo compacto"
        m_min = island.telemetry.sample()

        island.set_ui_mode("full")
        island.collapse()
        _wait_morph(island)
        island._trim_if_compact()
        island.media.inject_preview(MediaSnapshot(), None)
        for _ in range(10):
            QApplication.processEvents()
            time.sleep(0.02)
        island._wave_level = 0.0
        island._audio_peak = 0.0
        island._update_pulse_rate()
        assert not island._compact_pulse_timer.isActive(), "En reposo compacto el timer de pulso debe detenerse"
        assert not island.media._ui_tick.isActive(), "Sin música _ui_tick debe detenerse"

        # Validar Modo Juego real (animación CRT-hide -> suspensión total de timers secundarios)
        island._on_heavy_game_changed(True, "cs2.exe")
        if island._state == "app_launch":
            island.app_launch.anim.stop()
            island.app_launch._on_finished()
        assert island._paused_for_game
        assert not island._compact_pulse_timer.isActive()
        assert not island._minute_timer.isActive()
        assert not island.media._ui_tick.isActive()
        island._on_heavy_game_changed(False, "")
        assert not island._paused_for_game

        m_full = island.telemetry.sample()
        assert m_min.private_mb < 120.0, f"RAM privada Minimalista excede 120 MB: {m_min.private_mb:.1f}"
        assert m_full.private_mb < 120.0, f"RAM privada Completa excede 120 MB: {m_full.private_mb:.1f}"
        print(
            f"[TELEMETRY] Idle Minimal: Priv={m_min.private_mb:.1f} MB, WS={m_min.ram_mb:.1f} MB | "
            f"Idle Full: Priv={m_full.private_mb:.1f} MB, WS={m_full.ram_mb:.1f} MB"
        )

        # Validar OnboardingDialog tras la medición de reposo
        ob_dlg = OnboardingDialog(island.storage)
        ob_dlg.show()
        QApplication.processEvents()
        ob_dlg.close()
        ob_dlg.deleteLater()
        QApplication.processEvents()
    finally:
        island.shutdown()
        island.close()
        QApplication.processEvents()
    print(f"[PASS] Snapshots v3.1 generados en {snaps_dir}")


def test_gaming_integration_and_fluidity(tmp_dir: Path) -> None:
    # 1) Reglas estrictas de dependencias, eliminación de Agenda/Outlook y cero QGraphicsDropShadowEffect
    assert not (ROOT_DIR / "app" / "ui" / "calendar_tab.py").exists()
    assert not (ROOT_DIR / "app" / "services" / "outlook_service.py").exists()
    for forbidden in ("psutil", "PIL", "Pillow", "win32api", "win32gui", "win32con", "win32process"):
        assert forbidden not in sys.modules, f"Librería prohibida importada: {forbidden}"
    for folder in (ROOT_DIR / "app", ROOT_DIR / "modules"):
        for pyf in folder.rglob("*.py"):
            txt = pyf.read_text(encoding="utf-8", errors="ignore")
            assert "QGraphicsDropShadowEffect" not in txt, f"QGraphicsDropShadowEffect prohibido en {pyf}"

    st = StorageManager(db_path=tmp_dir / "gaming.db")
    island = IslandWindow(st)
    try:
        assert "calendar" not in island._tabs and not hasattr(island, "outlook")
        island.media.inject_preview(MediaSnapshot(), None)
        island.download_monitor.blockSignals(True)
        island.download_monitor.stop()
        island._active_download = None
        island.show()
        for _ in range(6):
            QApplication.processEvents()
            time.sleep(0.015)

        stage_geom = island.geometry()

        # 2) Fluidez hover, QPropertyAnimation OutCubic ~200ms, fade-in al 35% y sin ojitos animados
        assert island._hover_timer.interval() <= 20, f"Hover delay excesivo: {island._hover_timer.interval()}"
        assert isinstance(island._morph_anim, QPropertyAnimation)
        assert island._morph_anim.easingCurve().type() == QEasingCurve.Type.OutCubic
        assert not hasattr(island, "_eyes_timer"), "El timer de ojitos de Ailo debió eliminarse"

        saw_overlap = False
        orig_maybe_overlap = island._maybe_start_overlap_fade

        def _spy_overlap() -> None:
            nonlocal saw_overlap
            orig_maybe_overlap()
            if island._overlap_fade_started:
                saw_overlap = True

        island._maybe_start_overlap_fade = _spy_overlap
        island.expand("home")
        assert island._morph_anim.duration() <= 280
        assert island.geometry() == stage_geom
        for _ in range(25):
            QApplication.processEvents()
            if island._overlap_fade_started:
                saw_overlap = True
            if island._morph_anim.state() != QPropertyAnimation.State.Running:
                break
            time.sleep(0.016)
        island._maybe_start_overlap_fade = orig_maybe_overlap
        if not saw_overlap:
            # Simula un frame al 40% por si el monitor principal completó el primer vsync >200 ms
            island.collapse()
            _wait_morph(island)
            island.expand("home")
            island._on_morph_tick(0.40)
            saw_overlap = bool(island._overlap_fade_started)
            _wait_morph(island)
        assert saw_overlap, "El fade-in interno debe solaparse al 35% de la expansión"
        assert island.geometry() == stage_geom
        island.collapse()
        _wait_morph(island)
        assert not island._pill_clip_host.isVisible()

        # 2b) Perfiles genéricos de pantalla y audio + notificación Bluetooth estilizada + Modo Gamer automático por control
        from modules.display_audio import DisplayAudioManager

        tmp_da = DisplayAudioManager(profiles_path=tmp_dir / "display_audio_profiles.json")
        created_p = tmp_da.capture_profile("Mi Escritorio")
        assert created_p["id"] in tmp_da.load_profiles()
        assert tmp_da.get_profile_by_slot(0)["id"] == created_p["id"]
        assert isinstance(island.display_audio.detect_active_profile(), str)

        island.gamepad_monitor.bluetooth_device_changed.emit(
            True,
            {"name": "Sony WH-1000XM5", "percent": 65, "address": "AA:BB:CC:DD:EE:FF"},
        )
        _wait_morph(island)
        assert island._state == "toast"
        assert island._toast_category == "bluetooth"
        assert island._toast_badge == "65%"
        island.collapse()
        _wait_morph(island)

        island.gamepad_monitor.controller_event.emit("connected", "DualSense Wireless", 1)
        _wait_morph(island)
        assert island._gamer_hub_mode
        assert island._hub_container is None and island._minimal_hub is None
        assert island._state == "toast" and island._toast_category == "gamepad"
        island.collapse()
        _wait_morph(island)

        # Al abrir la isla con control conectado se despliega directo el Hub Gamer (pestaña Rendimiento por defecto)
        # y al cambiar con R1/RB: Rendimiento -> Juegos -> Pantallas.
        island.expand()
        _wait_morph(island)
        assert island._state == "game_bar"
        assert island._game_bar_widget is not None and island._game_bar_widget.isVisible()
        assert island._game_bar_widget.current_tab() == "perf"
        island.gamepad_monitor.dpad_action.emit("tab_next")
        assert island._game_bar_widget.current_tab() == "games"
        island.gamepad_monitor.dpad_action.emit("tab_next")
        assert island._game_bar_widget.current_tab() == "display"
        assert len(island._game_bar_widget._nav_items) >= 1
        assert island._game_bar_widget._focus_idx == 0

        # Probar pasar a modo escritorio manualmente con el control aún conectado y volver a Música
        island.switch_to_desktop_mode()
        _wait_morph(island)
        assert island._state == "expanded"
        assert not island._gamer_hub_mode
        assert island._manual_desktop_override
        island.switch_tab("music", animate=False)
        assert island._current_tab_id == "music"
        assert island.home_tab is not None and not hasattr(island.home_tab, "mascot")
        island.collapse()
        _wait_morph(island)

        # Al desconectar todos los controles emite "Saliendo de modo gamer"
        island.gamepad_monitor.controller_event.emit("disconnected", "DualSense Wireless", 0)
        _wait_morph(island)
        assert not island._gamer_hub_mode
        assert island._state == "toast" and "Saliendo de modo gamer" in island._toast_title
        island.collapse()
        _wait_morph(island)

        # 3) Gaming Mode + OLED (activa vram_guard, opacidad 0.30, pixel shift, acento ámbar)
        island.game_tracker.gaming_mode_changed.emit(True, "PCSX2")
        _wait_morph(island)
        assert island._gaming_mode_active
        assert not hasattr(island, "_eyes_timer")
        assert island.vram_guard.is_active
        assert island._pixel_shift_timer.isActive()
        assert "oled_gaming" in island._effective_theme().id
        assert island._opacity_anim.endValue() == 0.30 or abs(island.windowOpacity() - 0.30) < 0.02

        before_pill = QRectF(island.visible_pill_rect())
        island._on_oled_pixel_shift_tick()
        QApplication.processEvents()
        after_pill = QRectF(island.visible_pill_rect())
        assert island.geometry() == stage_geom, "Pixel shift no debe redimensionar el HWND"
        assert (after_pill.x() != before_pill.x()) or (after_pill.y() != before_pill.y())

        # 4) Gamer Hub 4 pestañas + D-Pad + L1/R1 + multi-control + Baterías + DisplayAudio
        island.gamepad_monitor.batteries_updated.emit(
            {
                "controller": {"name": "DualSense", "percent": 75, "charging": True},
                "controllers": [
                    {"name": "DualSense Wireless Controller", "percent": 75, "charging": True, "transport": "bt"},
                    {"name": "DUALSHOCK 4 Wireless Controller", "percent": 50, "charging": False, "transport": "bt"},
                    {"name": "GameSir Cyclone 2", "percent": None, "charging": False, "transport": "dongle"},
                ],
                "audio": {"name": "Sony WH-1000XM5", "percent": 60},
                "bluetooth_devices": [{"name": "Sony WH-1000XM5", "percent": 60}],
            }
        )
        island.gamepad_monitor.combo_triggered.emit()
        _wait_morph(island)
        assert island._state == "game_bar"
        assert island.geometry() == stage_geom
        assert island.gamepad_monitor.navigation_mode
        assert island._game_bar_widget is not None and island._game_bar_widget.isVisible()
        assert "75%" in island._game_bar_widget.ctrl_pct_lbl.text()
        assert "60%" in island._game_bar_widget.audio_pct_lbl.text()
        assert "1 BT" in island._game_bar_widget.bt_count_lbl.text()

        # L1/R1 entre las 5 pestañas: perf -> games -> display -> devices -> media -> perf
        assert island._game_bar_widget.current_tab() == "perf"
        island._game_bar_widget.update_metrics(
            {
                "gpu_name": "RX 9060 XT",
                "gpu_usage_percent": 52.0,
                "gpu_temp_c": 49.0,
                "gpu_hotspot_temp_c": 54.0,
                "cpu_usage_percent": 31.0,
                "cpu_temp_c": 62.0,
                "vram_percent": 40.0,
                "ram_percent": 48.0,
                "gpu_power_w": 95.0,
            }
        )
        assert "49°C" in island._game_bar_widget._temp_badges["gpu"].text()
        assert "62°C" in island._game_bar_widget._temp_badges["cpu"].text()
        island.gamepad_monitor.dpad_action.emit("tab_next")
        assert island._game_bar_widget.current_tab() == "games"
        island.gamepad_monitor.dpad_action.emit("tab_next")
        assert island._game_bar_widget.current_tab() == "display"
        assert island._game_bar_widget._focus_idx == 0
        island.gamepad_monitor.dpad_action.emit("down")
        assert island._game_bar_widget._focus_idx == 1
        island.gamepad_monitor.dpad_action.emit("up")
        assert island._game_bar_widget._focus_idx == 0
        island.gamepad_monitor.dpad_action.emit("tab_next")
        assert island._game_bar_widget.current_tab() == "devices"
        # Verifica 3 controles cargados en Dispositivos + limpieza al desconectar
        assert island._game_bar_widget._ctrl_list_lay.count() >= 4  # 3 rows + trailing stretch
        island.gamepad_monitor.batteries_updated.emit({"controllers": [], "bluetooth_devices": []})
        assert "Sin detectar" in island._game_bar_widget.ctrl_name_lbl.text()
        assert "0 BT" in island._game_bar_widget.bt_count_lbl.text()

        island.gamepad_monitor.dpad_action.emit("tab_next")
        assert island._game_bar_widget.current_tab() == "media"
        island._game_bar_widget.update_position(30_000, 120_000)
        assert island._game_bar_widget.m_progress.value() == 250
        island.gamepad_monitor.dpad_action.emit("tab_next")
        assert island._game_bar_widget.current_tab() == "discord"
        island.gamepad_monitor.dpad_action.emit("tab_next")
        assert island._game_bar_widget.current_tab() == "perf"
        island.gamepad_monitor.dpad_action.emit("tab_prev")
        assert island._game_bar_widget.current_tab() == "discord"
        island.gamepad_monitor.dpad_action.emit("tab_prev")
        assert island._game_bar_widget.current_tab() == "media"

        island.gamepad_monitor.dpad_action.emit("back")
        _wait_morph(island)
        assert island._state == "compact"
        assert not island.gamepad_monitor.navigation_mode

        # 5) Alerta de cuello de botella + térmicos + layout completo de recursos
        island.vram_guard.resource_alert.emit(
            {
                "type": "vram",
                "reasons": ["VRAM 93%", "GPU 87°C"],
                "percent": 93.4,
                "cpu_usage_percent": 74.0,
                "cpu_temp_c": 79.0,
                "gpu_usage_percent": 98.0,
                "gpu_temp_c": 87.0,
                "vram_percent": 93.4,
                "ram_percent": 68.0,
                "fps": 58.0,
                "top_process": {"name": "chrome.exe", "pid": 99999999, "ram_mb": 1420.0},
            }
        )
        _wait_morph(island)
        assert island._state == "vram_alert"
        assert island.geometry() == stage_geom
        assert island._vram_alert_timer.isActive()
        assert island._vram_alert_timer.interval() == VRAM_ALERT_DURATION_MS
        assert "VRAM 93%" in island._vram_alert_widget.metric_badge.text()
        assert "GPU 87°C" in island._vram_alert_widget.metric_badge.text()
        assert "74%" in island._vram_alert_widget.chip_cpu.text()
        assert "98%" in island._vram_alert_widget.chip_gpu.text()
        assert "58 FPS" in island._vram_alert_widget.chip_fps.text()
        assert "chrome.exe" in island._vram_alert_widget.proc_lbl.text()
        ok_self, _ = close_process_cleanly(os.getpid())
        assert not ok_self, "Nunca debe cerrar el propio proceso"
        island._dismiss_vram_alert()
        _wait_morph(island)
        assert island._state == "compact"

        # Salida de gaming mode (vuelve a escritorio con ojitos activos y vram_guard en vigilancia pasiva)
        island.media.inject_preview(MediaSnapshot(), None)
        island.game_tracker.gaming_mode_changed.emit(False, "")
        QApplication.processEvents()
        assert not island._gaming_mode_active
        assert not island.vram_guard.is_active
        assert island.vram_guard._poll_timer.isActive()
        assert island._pixel_shift_timer.isActive() == island._oled_care_active
        exp_op = 0.72 if (island._oled_care_active and island._oled_idle_sleep) else 1.0
        assert abs(float(island._opacity_anim.endValue() or exp_op) - exp_op) < 0.02 or abs(island.windowOpacity() - exp_op) < 0.02
        assert island.vram_guard._poll_timer.isActive(), "Agente VramGuard debe permanecer activo en escritorio"

        # 5b) Desactivar gaming_hub y monitors -> 0% consumo de background timers/workers
        island.set_module_enabled("gaming_hub", False)
        island.set_module_enabled("monitors", False)
        assert not island.vram_guard._poll_timer.isActive()
        assert island.game_tracker._hook_handle is None
        assert not island.game_tracker._fallback_alive_timer.isActive()
        assert not island.game_tracker._packaged_window_timer.isActive()
        assert not island.gamepad_monitor._poll_timer.isActive()
        assert not island.gamepad_monitor._bt_audio_timer.isActive()
        island.set_module_enabled("gaming_hub", True)
        island.set_module_enabled("monitors", True)
        assert island.vram_guard._poll_timer.isActive()

        # 6) Caché AUMID sin WinRT al hacer clic + pulso táctil 120 ms
        island.media.inject_preview(
            MediaSnapshot(
                source="smtc",
                app_name="Spotify",
                source_aumid="SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify",
                title="Test Track",
                artist="Test Artist",
                is_playing=True,
                has_art=True,
            ),
            _generate_demo_artwork(),
        )
        QApplication.processEvents()
        assert island.media.cached_source_aumid == "SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify"
        island._trigger_click_pulse()
        assert island._click_pulse_anim.duration() == 120
        assert island._click_pulse_anim.state() == QPropertyAnimation.State.Running
        island._click_pulse_anim.stop()
    finally:
        island.shutdown()
        island.close()
        QApplication.processEvents()
    print("[PASS] Integración Gamer Hub, OLED, BT, 3 Monitores, Ojitos y Fluidez DWM")


def test_v32_toasts_mascot_borderless_updater(tmp_dir: Path) -> None:
    """Valida toasts en 2 fases, MascotWidget, juego sin bordes, idle dongle y Updater GitHub."""
    from app.services.system_monitor import is_borderless_game
    from app.http_client import HttpClientError
    from app.services.updater_service import (
        _format_updater_error,
        is_newer_version,
        parse_version,
        select_release_asset,
    )
    from app.themes import THEMES
    from app.ui.mascot import MascotWidget
    from modules.gamepad_monitor import GamepadMonitor

    # 1) Dongle idle PID_0575 (UsagePage consumer/vendor) nunca debe reconocerse como control activo
    assert not GamepadMonitor.is_standard_gamepad_caps(usage_page=0x000C, usage=0x0001)
    assert GamepadMonitor.is_standard_gamepad_caps(usage_page=0x0001, usage=0x0005)
    gm = GamepadMonitor()
    payload = gm._build_batteries_payload()
    assert isinstance(payload.get("controllers"), list) and isinstance(payload.get("bluetooth_devices"), list)

    # 2) Juego sin bordes (borderless fullscreen) vs navegador
    assert is_borderless_game(
        exe_name="expedition33.exe",
        exe_path=r"d:\steamlibrary\steamapps\common\expedition33\expedition33.exe",
        cls_name="unrealwindow",
        is_fs=True,
        has_caption=False,
        d3d_fs=False,
    )
    assert not is_borderless_game(
        exe_name="chrome.exe",
        exe_path=r"c:\program files\google\chrome\application\chrome.exe",
        cls_name="chrome_widgetwin_1",
        is_fs=True,
        has_caption=False,
        d3d_fs=False,
    )

    # 3) MascotWidget: timer solo activo cuando visible y no pausado, y modo dormido ("sleep")
    mascot = MascotWidget(next(iter(THEMES.values())), size=80)
    assert not mascot._timer.isActive()
    mascot.show()
    QApplication.processEvents()
    assert mascot._timer.isActive()
    mascot.set_sleeping(True)
    assert mascot.is_sleeping and mascot._timer.interval() == 120
    mascot.trigger_cheer()
    assert not mascot.is_sleeping and mascot._timer.interval() == 42
    mascot.set_paused(True)
    assert not mascot._timer.isActive()
    mascot.set_paused(False)
    assert mascot._timer.isActive()
    mascot.hide()
    QApplication.processEvents()
    assert not mascot._timer.isActive()
    mascot.close()

    # 4) Updater version comparison y selección (.zip para --onedir y .exe para --onefile)
    assert parse_version("v3.3.0") == (3, 3, 0)
    assert is_newer_version("v3.5.0", "3.4.1")
    assert is_newer_version("v3.4.0", "3.3.0")
    assert not is_newer_version("v3.3.0", "3.3.0")
    err_404 = _format_updater_error(
        HttpClientError(404, '{"message":"Not Found","documentation_url":"https://docs.github.com"}')
    )
    assert "público" in err_404 and "{" not in err_404 and "documentation_url" not in err_404, err_404
    err_403 = _format_updater_error(HttpClientError(403, '{"message":"API rate limit exceeded"}'))
    assert "Límite" in err_403, err_403
    zip_asset, zip_sha = select_release_asset(
        [
            {"name": "Ailand-Windows.zip", "browser_download_url": "https://example/Ailand-Windows.zip"},
            {"name": "Ailand-Windows.zip.sha256", "browser_download_url": "https://example/Ailand-Windows.zip.sha256"},
        ],
        prefer_onefile_exe=False,
    )
    assert zip_asset is not None and zip_asset["name"] == "Ailand-Windows.zip"
    assert zip_sha.endswith("Ailand-Windows.zip.sha256")

    # 4b) DownloadMonitor (Steam ACF + Chrome archivo terminado a Shelf), Steam Top Games, OLED Care & Alertas solo temperatura
    from app.services.download_monitor import DownloadMonitorService, parse_steam_acf
    from modules.display_audio import is_oled_monitor_name
    from modules.game_library import parse_steam_localconfig_playtimes
    from modules.vram_guard import VramGuard

    acf_parsed = parse_steam_acf(
        '"AppState"\n{\n  "appid" "1593500"\n  "name" "God of War"\n  "StateFlags" "1026"\n  "BytesToDownload" "1000"\n  "BytesDownloaded" "400"\n}\n'
    )
    assert acf_parsed is not None and acf_parsed["name"] == "God of War" and acf_parsed["state_flags"] == 1026

    dl_dir = tmp_dir / "dl_watch"
    dl_dir.mkdir(parents=True, exist_ok=True)
    dm = DownloadMonitorService(downloads_dir=dl_dir, steam_dirs=[])
    dl_events: list[str] = []
    dm.file_downloaded.connect(lambda p: dl_events.append(p))
    new_dl_file = dl_dir / "guia_ailand.pdf"
    new_dl_file.write_bytes(b"%PDF-1.4 demo")
    dm._check_completed_downloads()
    assert len(dl_events) == 1 and dl_events[0].endswith("guia_ailand.pdf")
    dm.stop()

    pt_map = parse_steam_localconfig_playtimes(
        '"UserLocalConfigStore"\n{\n  "Software"\n  {\n    "Valve"\n    {\n      "Steam"\n      {\n        "apps"\n        {\n          "1593500"\n          {\n            "Playtime" "3420"\n            "LastPlayed" "1797394275"\n          }\n        }\n      }\n    }\n  }\n}\n'
    )
    assert pt_map.get("1593500") == (3420, 1797394275)

    assert is_oled_monitor_name("LG ULTRAGEAR+", r"DISPLAY\GSM5CE9")
    assert not is_oled_monitor_name("Dell P2422H", r"DISPLAY\DEL41A0")

    vg = VramGuard()
    no_vram_alert = vg._evaluate_and_alert(
        {"vram_percent": 96.0, "ram_percent": 91.0, "gpu_temp_c": 62.0, "cpu_temp_c": 64.0},
        now=100.0,
    )
    assert no_vram_alert is None, "No debe alertar por desbordamiento de VRAM/RAM"
    th_alert = vg._evaluate_and_alert(
        {"vram_percent": 40.0, "ram_percent": 45.0, "gpu_temp_c": 93.0, "cpu_temp_c": 70.0},
        now=105.0,
    )
    assert th_alert is not None and th_alert["type"] == "thermal"
    vg.stop()

    # 5) Two-phase controller toast + borderless game hide/peek over paused game
    db_path = tmp_dir / "v32_test.db"
    st = StorageManager(db_path)
    island = IslandWindow(st)
    island.show()
    QApplication.processEvents()
    try:
        island._on_controller_event("connected", "GameSir Cyclone 2", 1)
        assert island._state == "toast"
        assert "Cyclone 2" in island._toast_title
        assert island._toast_phase_timer.isActive()
        island._toast_phase_timer.stop()
        island._fire_pending_phase_toast()
        assert island._state == "toast"
        assert "Entrando a modo gamer" in island._toast_title

        # Activar gaming_mode y simular juego borderless: debe pausar y ocultar la isla igualmente
        island._on_gaming_mode_changed(True, "Ryujinx")
        island._on_heavy_game_changed(True, "ryujinx.exe")
        if island._state == "app_launch":
            island.app_launch.anim.stop()
            island.app_launch._on_finished()
        assert island._paused_for_game
        assert not island.isVisible()

        # Combo de control permite asomar Game Bar y volver a ocultar al terminar juego
        island.toggle_game_bar()
        assert island._state == "game_bar"
        assert island._game_bar_over_paused_game
        island._on_heavy_game_changed(False, "")
        assert not island._paused_for_game
        assert not island._game_bar_over_paused_game
        assert island.isVisible()
    finally:
        island.shutdown()
        island.close()
        QApplication.processEvents()
    print("[PASS] Toasts 2-fases, MascotWidget, Juego sin bordes y Updater GitHub")


def test_v34_features(tmp_dir: Path) -> None:
    from modules.gamepad_monitor import (
        GamepadMonitor,
        _GUIDE_DEBOUNCE_SEC,
        _XINPUT_GAMEPAD_GUIDE,
        _UnifiedInput,
        is_raw_consumer_home_report,
    )
    from modules.otp_reader import OtpReader, extract_otp_code, is_allowed_otp_source

    # 1) OLED Dinámico theme
    t_oled = get_theme("oled_dynamic", dynamic_accent="#FF55AA")
    assert t_oled.window_bg == "#000000"
    assert t_oled.pill_bg == "#000000"
    assert not t_oled.is_translucent
    assert t_oled.is_album_aura
    assert t_oled.accent.lower() == "#ff55aa"

    # 2) DownloadMonitor 250ms, CreateFileW live size, .opdownload & Shelf temporary
    assert _POLL_ACTIVE_MS == 250
    dl_dir = tmp_dir / "dl_v34"
    dl_dir.mkdir(parents=True, exist_ok=True)
    part_file = dl_dir / "video.mkv.opdownload"
    part_file.write_bytes(b"A" * 262144)
    assert get_live_file_size(part_file) == 262144

    seen_dl: list[object] = []
    dm = DownloadMonitorService(downloads_dir=dl_dir, steam_dirs=[])
    dm.download_updated.connect(lambda p: seen_dl.append(p))
    dm._scan_active()
    QApplication.processEvents()
    assert seen_dl and seen_dl[-1].active and "video.mkv" in seen_dl[-1].name
    assert seen_dl[-1].downloaded_mb > 0.0
    dm.stop()

    perm_file = dl_dir / "perm.txt"
    perm_file.write_text("keep", encoding="utf-8")
    temp_file = dl_dir / "temp.zip"
    temp_file.write_bytes(b"zip")
    shelf = ShelfOcrService()
    shelf.add_files([str(perm_file)], temporary=False)
    shelf.add_files([str(temp_file)], temporary=True)
    assert len(shelf.items) == 2
    removed_tmp = shelf.clear_temporary()
    assert removed_tmp == 1
    assert len(shelf.items) == 1 and shelf.items[0].name == "perm.txt"

    # 3) OTP Reader extraction, currency filtering & RAM wipe
    assert is_allowed_otp_source("Chrome", "")
    assert is_allowed_otp_source("Microsoft.YourPhone_8wekyb3d8bbwe!App", "")
    assert not is_allowed_otp_source("EldenRing.exe", "")
    assert extract_otp_code("Tu código de verificación es 482910", "") == "482910"
    assert extract_otp_code("Compra aprobada por $1299 MXN", "") is None
    assert extract_otp_code("Security 2FA code: AB123C", "") == "AB123C"

    otp = OtpReader()
    captured_otp: list[tuple[str, str, int]] = []
    otp.otp_detected.connect(lambda c, a, t: captured_otp.append((c, a, t)))
    otp.on_notification("Chrome", "Google Chrome", "Acceso", "Tu código OTP es 918273", require_login_foreground=False)
    assert captured_otp and captured_otp[-1][0] == "918273"
    assert otp.has_active_otp
    otp.expire_and_wipe()
    assert not otp.has_active_otp

    # 4) Gamepad Guide 0x0400 + Raw Input AC Home + debounce
    assert _XINPUT_GAMEPAD_GUIDE == 0x0400
    assert _GUIDE_DEBOUNCE_SEC == 0.35
    assert is_raw_consumer_home_report(bytes([0x0C, 0x23, 0x02]))
    assert not is_raw_consumer_home_report(bytes([0x00, 0x01]))
    gm = GamepadMonitor()
    combo_hits: list[int] = []
    gm.combo_triggered.connect(lambda: combo_hits.append(1))
    inp = _UnifiedInput(
        direction=None,
        confirm=False,
        back=False,
        combo_held=False,
        battery_percent=None,
        battery_charging=False,
        guide_pressed=True,
    )
    gm._nav_mode = False
    gm._process_unified_input(key="x0", inp=inp, controller_name="GameSir Cyclone 2", transport="USB", now=10.0)
    assert len(combo_hits) == 1
    # Still held -> no repeat
    gm._process_unified_input(key="x0", inp=inp, controller_name="GameSir Cyclone 2", transport="USB", now=10.05)
    assert len(combo_hits) == 1
    # Quick release + re-press within debounce -> still suppressed
    inp_rel = _UnifiedInput(
        direction=None,
        confirm=False,
        back=False,
        combo_held=False,
        battery_percent=None,
        battery_charging=False,
        guide_pressed=False,
    )
    gm._process_unified_input(key="x0", inp=inp_rel, controller_name="GameSir Cyclone 2", transport="USB", now=10.10)
    gm._process_unified_input(key="x0", inp=inp, controller_name="GameSir Cyclone 2", transport="USB", now=10.15)
    assert len(combo_hits) == 1
    gm.stop()

    # 5) Gamer Isolation, OLED Dinámico live accent & PerfOverlayWindow / Scrollable Thermal UI
    db_path = tmp_dir / "v34_test.db"
    st = StorageManager(db_path)
    island = IslandWindow(st)
    island.show()
    QApplication.processEvents()
    try:
        island.set_theme("oled_dynamic")
        assert island._theme_id == "oled_dynamic"
        assert island._aura_enabled()
        island._update_album_aura_from_art(_generate_demo_artwork())
        assert island._theme.window_bg == "#000000"

        island.toggle_perf_overlay()
        assert island._perf_overlay_enabled and island._perf_overlay is not None
        assert len(island._perf_overlay.children()) == 0
        assert island._perf_overlay.isVisible()
        assert island.vram_guard._live_hud
        island.collapse()
        assert island.vram_guard._live_hud

        island.open_game_bar()
        _wait_morph(island)
        gb = island._game_bar_widget
        assert gb is not None and hasattr(gb, "perf_scroll")
        assert "gpu" in gb._temp_cards and "cpu" in gb._temp_cards
        assert gb.btn_perf_overlay.isChecked()

        island._on_gaming_mode_changed(True, "Cyberpunk 2077")
        QApplication.processEvents()
        assert island._gamer_isolated
        assert island.notifications._game_suspended
        assert island.otp_reader.is_suspended
        assert island.download_monitor.is_suspended
        assert island.clipboard._suspended
        island.show_toast("Notificación", "Bloqueada en juego", category="otp", badge_text="OTP")
        assert island._toast_category != "otp"

        island.switch_to_desktop_mode()
        island._on_gaming_mode_changed(False, "")
        QApplication.processEvents()
        assert not island._gamer_isolated
        assert not island.notifications._game_suspended
        assert not island.otp_reader.is_suspended
        assert not island.download_monitor.is_suspended

        island.toggle_perf_overlay()
        assert not island._perf_overlay_enabled and island._perf_overlay is None
    finally:
        island.shutdown()
        island.close()
        QApplication.processEvents()
    print("[PASS] v3.4.0: Aislamiento Gamer, OLED Dinámico, Descargas 250ms, OTP, Guide y Overlay")


def test_v341_fixes(tmp_dir: Path) -> None:
    from app.glass import LiquidGlassRenderer
    from app.services.download_monitor import compute_steam_live_metrics
    from modules.otp_reader import (
        OtpReader,
        dpapi_decrypt_b64,
        dpapi_encrypt_b64,
        extract_otp_code,
        is_allowed_otp_source,
    )

    # 1) OLED Dinámico debe renderizar negro sólido #000000 (255 alpha) incluso con oled_mix=1.0
    gl = LiquidGlassRenderer()
    gl.set_album_aura(QColor("#E11D48"), QColor("#06B6D4"), None)
    img = QImage(220, 44, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    gl.paint_island_shell(
        painter=p,
        rect=QRectF(4.0, 2.0, 212.0, 40.0),
        radius=20.0,
        theme=get_theme("oled_dynamic", dynamic_accent="#E11D48"),
        is_compact=True,
        glass_opacity=0.25,
        aura_strength=1.0,
        oled_mix=1.0,
    )
    p.end()
    center_px = img.pixelColor(110, 22)
    assert (center_px.red(), center_px.green(), center_px.blue(), center_px.alpha()) == (0, 0, 0, 255), (
        f"OLED Dinámico compacto no fue negro puro opaco: {center_px.getRgb()}"
    )

    # 2) Progreso vivo de Steam entre flushes de .acf (evita 0% estático)
    prog0, dl_mb0, _ = compute_steam_live_metrics(0, 1000 * 1024 * 1024, 0, 1000 * 1024 * 1024, 250 * 1024 * 1024)
    assert prog0 is not None and 0.24 < prog0 < 0.26 and dl_mb0 >= 249.0
    prog_ind, dl_mb_ind, _ = compute_steam_live_metrics(0, 0, 0, 0, 64 * 1024 * 1024)
    assert prog_ind is None and dl_mb_ind >= 63.0

    # 3) OTP Reader solo notificaciones de Windows (sin IMAP en segundo plano)
    assert extract_otp_code("Confirmación de acceso (no-reply@example.com)", "Tu código de acceso es 482-910") == "482910"
    assert extract_otp_code("Verificación en 2 pasos", "Tu código temporal de autenticación es 739104") == "739104"
    assert is_allowed_otp_source("5319275A.WhatsAppDesktop_cv1g1gvanyjgm!App", "WhatsApp")
    assert is_allowed_otp_source("Microsoft.OutlookForWindows_8wekyb3d8bbwe!App", "Outlook")
    assert is_allowed_otp_source("WinoMail", "Wino Mail")
    assert is_allowed_otp_source("Mozilla.Thunderbird", "Thunderbird")
    assert not is_allowed_otp_source("notepad.exe", "Notepad")
    enc = dpapi_encrypt_b64("clave-app-example-1234")
    assert enc and dpapi_decrypt_b64(enc) == "clave-app-example-1234"

    otp_only = OtpReader()
    assert otp_only.imap_watcher is not None
    assert not otp_only.imap_watcher.is_running
    assert not otp_only.imap_watcher.is_connected
    otp_only.shutdown()

    # 4) IslandWindow con OLED Dinámico: oled_mix=0 y windowOpacity=1.0 aunque esté dormido en monitor OLED
    db_path = tmp_dir / "v341_test.db"
    st = StorageManager(db_path)
    island = IslandWindow(st)
    island.show()
    QApplication.processEvents()
    try:
        from app.services.media_service import MediaSnapshot

        island.media.inject_preview(MediaSnapshot(source="none"), None)
        island._oled_care_active = True
        island._oled_idle_sleep = True
        island.set_theme("oled_dynamic")
        assert not island._is_oled_music_compact()
        assert abs(island.windowOpacity() - 1.0) <= 0.02
    finally:
        island.shutdown()
        island.close()
        QApplication.processEvents()
    print("[PASS] v3.4.1: OLED Dinámico opaco #000000, Steam live IO, OTP Windows-only")


def test_v35_final_touches(tmp_dir: Path) -> None:
    import zlib
    from app.services.audio_meter_service import AudioMeterService
    from app.services.system_monitor import is_borderless_game
    from app.services.win32_windows import close_launchers_for_game
    from app.ui.compact_pill import _paint_bottom_waves
    from app.ui.motion import spring_game_open
    from modules.display_audio import list_monitors_hdr
    from modules.gamepad_monitor import (
        GamepadMonitor,
        build_dualshock4_rumble_report,
        build_dualsense_rumble_report,
    )

    # 1) Háptica DualSense / DS4 (paquetes USB + BT CRC32) y rebote de apertura
    ds_usb = build_dualsense_rumble_report(0.5, 0.75, is_bluetooth=False)
    assert len(ds_usb) == 48 and ds_usb[0] == 0x02 and ds_usb[1] == 0x03
    ds_bt = build_dualsense_rumble_report(0.5, 0.75, is_bluetooth=True)
    assert len(ds_bt) == 78 and ds_bt[0] == 0x31
    assert int.from_bytes(ds_bt[74:78], "little") == (zlib.crc32(b"\xa2" + ds_bt[:74]) & 0xFFFFFFFF)

    ds4_usb = build_dualshock4_rumble_report(0.4, 0.6, is_bluetooth=False)
    assert len(ds4_usb) == 32 and ds4_usb[0] == 0x05
    ds4_bt = build_dualshock4_rumble_report(0.4, 0.6, is_bluetooth=True)
    assert len(ds4_bt) == 78 and ds4_bt[0] == 0x11
    assert int.from_bytes(ds4_bt[74:78], "little") == (zlib.crc32(b"\xa2" + ds4_bt[:74]) & 0xFFFFFFFF)

    gm = GamepadMonitor()
    gm.trigger_haptic("open")
    gm.stop()

    assert spring_game_open(0.0) == 0.0 and abs(spring_game_open(1.0) - 1.0) < 1e-6
    bounce_vals = [spring_game_open(i / 40.0) for i in range(41)]
    assert 1.03 < max(bounce_vals) < 1.20, f"Rebote spring_game_open fuera de rango: {max(bounce_vals)}"

    # 2) HDR por monitor (DisplayConfig)
    hdr_list = list_monitors_hdr()
    assert isinstance(hdr_list, list)
    for item in hdr_list:
        assert "target_id" in item and "hdr_supported" in item and "hdr_enabled" in item

    # 3) AudioMeterService FFT 8 bandas + trio_bands (graves/medios/agudos) + fondo difuminado reactivo + ondas sutiles
    from app.glass import LiquidGlassRenderer

    meter = AudioMeterService()
    peak, bands, beat = meter.sample_spectrum()
    trio = meter.trio_bands
    assert isinstance(peak, float) and 0.0 <= peak <= 1.0
    assert isinstance(bands, list) and len(bands) == 8
    assert all(0.0 <= b <= 1.0 for b in bands)
    assert isinstance(beat, float) and 0.0 <= beat <= 1.0
    assert isinstance(trio, tuple) and len(trio) == 3 and all(isinstance(v, float) and 0.0 <= v <= 1.0 for v in trio)
    meter.release()

    aura3 = extract_album_palette_and_wash(_generate_demo_artwork())
    assert aura3.tertiary is not None and aura3.tertiary.isValid()

    aura_img = QImage(340, 46, QImage.Format.Format_ARGB32_Premultiplied)
    aura_img.fill(Qt.GlobalColor.transparent)
    gl_react = LiquidGlassRenderer()
    gl_react.set_album_aura(aura3.primary, aura3.secondary, aura3.wash_pixmap, tertiary=aura3.tertiary)
    ap = QPainter(aura_img)
    gl_react.paint_island_shell(
        painter=ap,
        rect=QRectF(6.0, 3.0, 328.0, 40.0),
        radius=20.0,
        theme=get_theme("album_aura"),
        is_compact=True,
        oled_mix=1.0,
        audio_bass=0.80,
        audio_mid=0.50,
        audio_high=0.40,
        audio_phase=1.2,
        audio_reactive=True,
    )
    ap.end()
    center_aura_px = aura_img.pixelColor(170, 23)
    assert (center_aura_px.red() + center_aura_px.green() + center_aura_px.blue()) > 12
    assert ((center_aura_px.red() + center_aura_px.green() + center_aura_px.blue()) / 3.0) < 110.0

    wave_img = QImage(320, 40, QImage.Format.Format_ARGB32_Premultiplied)
    wave_img.fill(Qt.GlobalColor.transparent)
    wp = QPainter(wave_img)
    _paint_bottom_waves(
        wp,
        QRectF(0.0, 0.0, 320.0, 40.0),
        20.0,
        QColor("#C084FC"),
        QColor("#06B6D4"),
        phase=1.2,
        level=0.28,
        audio_peak=0.75,
        audio_bands=[0.9, 0.8, 0.6, 0.5, 0.7, 0.4, 0.3, 0.2],
        beat_energy=0.65,
    )
    wp.end()
    assert wave_img.pixelColor(160, 10).alpha() == 0, "Las ondas sutiles deben permanecer bajas y sin tapar el texto"

    main_src = (ROOT_DIR / "main.py").read_text(encoding="utf-8")
    assert "RegisterHotKey(int(hwnd), HOTKEY_ID_ORB_MODE, 0x4003, 0x53)" in main_src
    assert "Ctrl+Alt+B" not in main_src

    # 4) Launchers excluidos como juegos + nombre del robot + Integraciones solo notificaciones Windows
    for launcher_exe in ("steam.exe", "steamwebhelper.exe", "epicgameslauncher.exe"):
        assert not is_borderless_game(
            exe_name=launcher_exe,
            exe_path=rf"c:\program files (x86)\steam\{launcher_exe}",
            cls_name="sdl_app",
            is_fs=True,
            has_caption=False,
            d3d_fs=False,
        )
    assert close_launchers_for_game("steam.exe", "") == []

    st = StorageManager(db_path=tmp_dir / "v35_test.db")
    island = IslandWindow(st)
    island.show()
    QApplication.processEvents()
    try:
        island.expand("home")
        _wait_morph(island)
        assert not hasattr(island.home_tab, "mascot")
        island.collapse()
        _wait_morph(island)

        # Verificar que el Hub Gamer tenga la barra HDR y navegación dinámica en Pantallas
        island.open_game_bar()
        _wait_morph(island)
        gb = island._game_bar_widget
        assert gb is not None and hasattr(gb, "_hdr_container")
        gb.set_display_profiles([])
        gb.switch_tab("display")
        assert gb._empty_prof_box.isVisible()
        assert gb._nav_items[0] is gb.btn_quick_capture_prof
        gb.set_display_profiles([{"id": "desk", "name": "Escritorio", "monitors": [], "audio": None}])
        assert not gb._empty_prof_box.isVisible()
        assert len(gb._profile_buttons) == 1
        assert gb._nav_items[0] is gb._profile_buttons[0][1]
        island.collapse_game_bar()
        _wait_morph(island)

        # Configuración: Integraciones con IMAP IDLE (sin cuenta activa por defecto) y General con háptica + launchers
        sw = island.open_settings_window(open_integrations=True)
        QApplication.processEvents()
        assert hasattr(sw.settings_tab, "otp_imap_status_lbl")
        assert "Sin cuenta" in sw.settings_tab.otp_imap_status_lbl.text()
        assert hasattr(sw.settings_tab, "otp_win_badge")
        assert hasattr(sw.settings_tab, "_haptics_sw")
        assert hasattr(sw.settings_tab, "_launchers_sw")
        assert not hasattr(sw.settings_tab, "robot_name_in")
        assert not hasattr(sw.settings_tab, "_mascot_anim_sw")
        sw.close()
        QApplication.processEvents()
    finally:
        island.shutdown()
        island.close()
        QApplication.processEvents()
    print("[PASS] v3.5.0: Háptica, Rebote, HDR, Launchers, Ondas FFT, Robot y OTP Windows-only")


def test_fase0_music_pill_and_resize(tmp_dir: Path) -> None:
    from app.services.download_monitor import DownloadProgress
    from app.services.lyrics_service import LyricLine
    from app.services.media_service import MediaSnapshot

    # 1) Slider de intensidad (default 35%), parte superior oscura y aura discreta inferior
    from app.glass import LiquidGlassRenderer

    gl = LiquidGlassRenderer()
    aura = extract_album_palette_and_wash(_generate_demo_artwork())
    gl.set_album_aura(aura.primary, aura.secondary, aura.wash_pixmap, tertiary=aura.tertiary)

    img_def = QImage(340, 46, QImage.Format.Format_ARGB32_Premultiplied)
    img_def.fill(Qt.GlobalColor.transparent)
    p = QPainter(img_def)
    gl.paint_island_shell(
        painter=p,
        rect=QRectF(6.0, 3.0, 328.0, 40.0),
        radius=20.0,
        theme=get_theme("album_aura"),
        is_compact=True,
        oled_mix=1.0,
        audio_bass=0.80,
        audio_mid=0.55,
        audio_high=0.45,
        audio_phase=1.2,
        audio_reactive=True,
        audio_intensity=0.35,
    )
    p.end()
    top_lum = img_def.pixelColor(260, 8)
    bot_lum = img_def.pixelColor(260, 37)
    assert (top_lum.red() + top_lum.green() + top_lum.blue()) < 75, f"Parte superior debe seguir oscura: {top_lum}"
    assert (bot_lum.red() + bot_lum.green() + bot_lum.blue()) >= (
        top_lum.red() + top_lum.green() + top_lum.blue()
    ), "El resplandor debe concentrarse en la franja inferior"

    img_zero = QImage(340, 46, QImage.Format.Format_ARGB32_Premultiplied)
    img_zero.fill(Qt.GlobalColor.transparent)
    pz = QPainter(img_zero)
    gl.paint_island_shell(
        painter=pz,
        rect=QRectF(6.0, 3.0, 328.0, 40.0),
        radius=20.0,
        theme=get_theme("album_aura"),
        is_compact=True,
        oled_mix=1.0,
        audio_bass=0.90,
        audio_mid=0.80,
        audio_high=0.70,
        audio_phase=1.2,
        audio_reactive=True,
        audio_intensity=0.0,
    )
    pz.end()
    zero_bot = img_zero.pixelColor(260, 37)
    assert (bot_lum.red() + bot_lum.green() + bot_lum.blue()) > (
        zero_bot.red() + zero_bot.green() + zero_bot.blue()
    ), "Con intensidad 35% debe ser más luminoso abajo que con intensidad 0%"

    # 2) Slider en Settings + redimensionado por longitud de verso + aura continua durante compact_resize
    st = StorageManager(db_path=tmp_dir / "fase0.db")
    island = IslandWindow(st)
    island.show()
    QApplication.processEvents()
    try:
        assert island._music_aura_intensity == 35
        sw = island.open_settings_window(open_integrations=False)
        QApplication.processEvents()
        assert sw.settings_tab.music_intensity_slider.value() == 35
        sw.settings_tab.music_intensity_slider.setValue(68)
        QApplication.processEvents()
        assert island._music_aura_intensity == 68
        assert int(st.get_setting("music_aura_intensity", -1)) == 68
        sw.close()
        QApplication.processEvents()

        island.collapse()
        _wait_morph(island)
        if island._state == "toast":
            island._end_toast()
            _wait_morph(island)

        snap = MediaSnapshot(
            source="smtc",
            app_name="Spotify",
            title="Jigsaw Falling Into Place",
            artist="Radiohead",
            is_playing=True,
            position_ms=100,
            duration_ms=240000,
        )
        island.media.inject_preview(snap, _generate_demo_artwork())
        island._active_lyrics = [
            LyricLine(0, "Ya"),
            LyricLine(2000, "Just as you take my hand"),
            LyricLine(4000, "The beat goes round and round and I never really got it before"),
        ]
        # Incluso con descarga activa en segundo plano, la letra debe seguir redimensionando la píldora
        island._active_download = DownloadProgress(
            source="chrome",
            name="archivo.zip",
            progress=0.5,
            downloaded_mb=50.0,
            total_mb=100.0,
            speed_mbps=12.5,
            active=True,
        )
        island._oled_mix = 1.0
        island._aura_bass = 0.6

        island.media.seek_ms(150)
        _wait_morph(island)
        w_short = island._current_rect.width()

        island.media.seek_ms(2100)
        _wait_morph(island)
        w_mid = island._current_rect.width()

        captured_reactive: list[bool] = []
        orig_paint_shell = island._glass.paint_island_shell

        def _spy_paint_shell(*args, **kwargs):
            if island._compact_resizing:
                captured_reactive.append(bool(kwargs.get("audio_reactive", False)))
            return orig_paint_shell(*args, **kwargs)

        island._glass.paint_island_shell = _spy_paint_shell
        island.media.seek_ms(4100)
        assert island._compact_resizing and island._morph_kind == "compact_resize"
        surf = QImage(island.size(), QImage.Format.Format_ARGB32_Premultiplied)
        surf.fill(Qt.GlobalColor.transparent)
        sp = QPainter(surf)
        island._paint_surface(sp, island.width(), island.height())
        sp.end()
        island._glass.paint_island_shell = orig_paint_shell

        _wait_morph(island)
        w_long = island._current_rect.width()

        assert w_short < w_mid < w_long, f"Se esperaba w_short < w_mid < w_long, obtuvo {(w_short, w_mid, w_long)}"
        assert captured_reactive and all(captured_reactive), (
            f"aura_reactive debe mantenerse True durante compact_resize: {captured_reactive}"
        )
    finally:
        island.shutdown()
        island.close()
        QApplication.processEvents()
    print("[PASS] Fase 0: Estética discreta oscura, slider intensidad, aura en resize y ancho dinámico por verso")


def test_fase1_generic_display_profiles(tmp_dir: Path) -> None:
    import json
    from modules.display_audio import DisplayAudioManager, match_monitors_to_targets

    # 1) Migración sin pérdida desde JSON legado v1
    legacy_path = tmp_dir / "legacy_profiles.json"
    legacy_payload = {
        "perfil_a": {
            "monitors": [{"hw_id": "MON1111", "device_path": "\\\\?\\DISPLAY#MON1111#4&a", "primary": True}],
            "audio": {"id": "aud-1", "name": "Altavoces"},
        },
        "perfil_b": {
            "monitors": [
                {"hw_id": "MON1111", "device_path": "\\\\?\\DISPLAY#MON1111#4&a", "primary": True},
                {"hw_id": "MON2222", "device_path": "\\\\?\\DISPLAY#MON2222#4&b", "primary": False},
            ],
            "audio": {"id": "aud-2", "name": "Audífonos"},
        },
    }
    legacy_path.write_text(json.dumps(legacy_payload), encoding="utf-8")
    da = DisplayAudioManager(profiles_path=legacy_path)
    entries = da.list_profile_entries()
    assert len(entries) == 2
    assert entries[0]["id"] == "perfil_a" and len(entries[0]["monitors"]) == 1
    assert entries[1]["id"] == "perfil_b" and len(entries[1]["monitors"]) == 2
    migrated_json = json.loads(legacy_path.read_text(encoding="utf-8"))
    assert migrated_json["version"] == 2 and len(migrated_json["profiles"]) == 2

    # 2) CRUD completo: crear, renombrar, sobrescribir, borrar + estado vacío
    da_crud = DisplayAudioManager(profiles_path=tmp_dir / "crud_profiles.json")
    assert da_crud.list_profile_entries() == []
    p1 = da_crud.capture_profile("Trabajo")
    p2 = da_crud.capture_profile("Sala")
    assert len(da_crud.list_profile_entries()) == 2
    assert da_crud.get_profile_by_slot(0)["id"] == p1["id"]
    assert da_crud.get_profile_by_slot(1)["id"] == p2["id"]
    assert da_crud.rename_profile(str(p1["id"]), "Oficina")
    assert da_crud.profile_label(str(p1["id"])) == "Oficina"
    overwritten = da_crud.overwrite_profile(str(p1["id"]))
    assert overwritten is not None and overwritten["name"] == "Oficina"
    assert da_crud.delete_profile(str(p1["id"]))
    assert len(da_crud.list_profile_entries()) == 1
    assert da_crud.delete_profile(str(p2["id"]))
    assert da_crud.list_profile_entries() == []

    # 3) Identificación device_path -> hw_id sin reutilizar destino (1, 2, 3 monitores e idénticos)
    t_a = {"key": (1, 0, 101), "device_path": "\\\\?\\DISPLAY#DEL4099#4&1111&0", "hw_id": "DEL4099"}
    t_b = {"key": (1, 0, 102), "device_path": "\\\\?\\DISPLAY#DEL4099#4&2222&0", "hw_id": "DEL4099"}
    t_c = {"key": (1, 0, 103), "device_path": "\\\\?\\DISPLAY#AOC2401#4&3333&0", "hw_id": "AOC2401"}

    # Dos monitores idénticos: orden invertido en live_targets, device_path debe prevalecer sin colisión
    saved_dual_same = [
        {"hw_id": "DEL4099", "device_path": "\\\\?\\DISPLAY#DEL4099#4&1111&0"},
        {"hw_id": "DEL4099", "device_path": "\\\\?\\DISPLAY#DEL4099#4&2222&0"},
    ]
    pairs_2 = match_monitors_to_targets(saved_dual_same, [t_b, t_a])
    assert len(pairs_2) == 2
    assert pairs_2[0][1]["key"] == t_a["key"]
    assert pairs_2[1][1]["key"] == t_b["key"]

    # Fallback por hw_id cuando device_path cambió de puerto: nunca debe asignar el mismo destino dos veces
    saved_fallback = [
        {"hw_id": "DEL4099", "device_path": "\\\\?\\DISPLAY#DEL4099#OLD_PORT_1"},
        {"hw_id": "DEL4099", "device_path": "\\\\?\\DISPLAY#DEL4099#OLD_PORT_2"},
        {"hw_id": "AOC2401", "device_path": "\\\\?\\DISPLAY#AOC2401#4&3333&0"},
    ]
    pairs_3 = match_monitors_to_targets(saved_fallback, [t_a, t_b, t_c])
    assert len(pairs_3) == 3
    assigned_keys = [t["key"] for _m, t in pairs_3]
    assert len(set(assigned_keys)) == 3, f"Destino reutilizado indebidamente: {assigned_keys}"

    # Si solo hay 1 monitor físico conectado y el perfil pide 2 idénticos, no debe duplicar destino
    pairs_one_missing = match_monitors_to_targets(saved_dual_same, [t_a])
    assert len(pairs_one_missing) == 1

    # 4) SettingsTab sección Pantallas sin perfiles fijos ni MonitorSwitch
    st = StorageManager(db_path=tmp_dir / "fase1_ui.db")
    island = IslandWindow(st)
    island.display_audio = da_crud
    island.show()
    QApplication.processEvents()
    try:
        sw = island.open_settings_window(open_integrations=False)
        sw.settings_tab.open_displays()
        QApplication.processEvents()
        assert hasattr(sw.settings_tab, "disp_empty_lbl")
        sw.settings_tab.disp_name_in.setText("Estudio")
        sw.settings_tab._create_display_profile()
        QApplication.processEvents()
        assert len(da_crud.list_profile_entries()) == 1
        assert da_crud.list_profile_entries()[0]["name"] == "Estudio"
        sw.close()
        QApplication.processEvents()
    finally:
        island.shutdown()
        island.close()
        QApplication.processEvents()

    da_src = (ROOT_DIR / "modules" / "display_audio.py").read_text(encoding="utf-8")
    assert "MonitorSwitch" not in da_src
    assert "tv_couch" not in (ROOT_DIR / "app" / "ui" / "game_bar_widget.py").read_text(encoding="utf-8")
    print("[PASS] Fase 1: Perfiles genéricos, migración JSON, monitores idénticos y UI sin perfiles fijos")


def test_fase3_unrestricted_and_onboarding(tmp_dir: Path) -> None:
    from app.config import APP_VERSION
    from app.services.converter_service import SUPPORTED_CURRENCIES, SmartConverterService, detect_system_currency
    from app.services.gemini_service import GeminiService
    from app.services.notification_service import NotificationService
    from app.services.weather_service import default_city_from_locale
    from app.ui.game_bar_widget import GamerHubWidget
    from app.ui.gemini_tab import GeminiTab
    from app.ui.notifications_tab import NotificationsTab
    from app.ui.onboarding_dialog import OnboardingDialog
    from app.ui.quick_ask_widget import QuickAskWidget

    # 1) Valores regionales por defecto (ciudad y moneda) + MXN conservado como opción
    city = default_city_from_locale()
    assert isinstance(city, dict) and city.get("name") and "latitude" in city and "longitude" in city
    sys_cur = detect_system_currency()
    assert sys_cur in SUPPORTED_CURRENCIES
    assert "MXN" in SUPPORTED_CURRENCIES

    st = StorageManager(db_path=tmp_dir / "fase3.db")
    conv = SmartConverterService(st)
    assert conv.get_default_currency() == sys_cur
    assert conv.set_default_currency("EUR") == "EUR"
    assert conv.get_default_currency() == "EUR"
    assert conv.evaluate("10usd to mxn=", require_equals=True) is not None

    # 2) NotificationsTab sin errores y guía cuando falta permiso / está desactivado
    ns = NotificationService(st)
    ntab = NotificationsTab(ns)
    ntab.show()
    QApplication.processEvents()
    assert hasattr(ntab, "btn_test") and hasattr(ntab, "perm_guide_banner")
    ntab.set_listener_status("Desactivado", False)
    assert ntab.perm_guide_banner.isVisible()
    ntab.set_listener_status("Conectado", True)
    assert not ntab.perm_guide_banner.isVisible()
    ns.shutdown()
    ntab.close()

    # 3) HDR oculto si no hay monitores HDR activos
    gb = GamerHubWidget(
        on_select_profile=lambda _p: None,
        on_open_playnite=lambda: None,
        on_close=lambda: None,
    )
    gb.show()
    gb.set_hdr_monitors([{"target_id": 1, "name": "NoHDR", "hdr_supported": False, "hdr_enabled": False}])
    QApplication.processEvents()
    assert not gb._hdr_container.isVisible()
    gb.close()

    # 4) GeminiTab y QuickAsk sin API key: guía visible y conversor local operativo
    gem = GeminiService(st)
    old_env = (os.environ.pop("GEMINI_API_KEY", None), os.environ.pop("GOOGLE_API_KEY", None))
    try:
        gtab = GeminiTab(gem, conv, lambda: {}, lambda: None, lambda _t, _s: None)
        gtab.show()
        QApplication.processEvents()
        assert gtab.key_missing_banner.isVisible()
        gtab.prompt_in.setText("hola")
        gtab._send_prompt()
        assert "Google AI Studio" in gtab.msgs_layout.itemAt(gtab.msgs_layout.count() - 2).widget()._body_lbl.text()
        gtab.close()

        qa = QuickAskWidget(gem, conv, lambda: {}, lambda: None, lambda: None, lambda _t, _s: None, on_open_settings=lambda: None)
        qa.show()
        qa.prompt_in.setText("quién eres")
        qa._on_submit()
        assert "API Key pendiente" in qa.reply_meta_lbl.text()
        qa.close()
    finally:
        if old_env[0] is not None:
            os.environ["GEMINI_API_KEY"] = old_env[0]
        if old_env[1] is not None:
            os.environ["GOOGLE_API_KEY"] = old_env[1]

    # 5) Onboarding de 5 pasos omitible y funcional sin datos previos
    st_skip = StorageManager(db_path=tmp_dir / "fase3_skip.db")
    dlg_skip = OnboardingDialog(st_skip)
    assert f"v{APP_VERSION}" in dlg_skip.windowTitle()
    assert dlg_skip.stack.count() == 5
    assert not dlg_skip.chk_notif_optin.isChecked()
    assert not dlg_skip.chk_otp_optin.isChecked()
    dlg_skip.skip_onboarding()
    assert st_skip.get_setting("onboarding_done", False) is True

    st_save = StorageManager(db_path=tmp_dir / "fase3_save.db")
    island_ob = IslandWindow(st_save)
    island_ob.display_audio._profiles_path = tmp_dir / "fase3_profiles.json"
    island_ob.show()
    QApplication.processEvents()
    try:
        # Por defecto, listener de Windows y OTP arrancan desactivados (opt-in)
        assert not island_ob.notifications.listener_enabled
        assert not island_ob._otp_reader_enabled
        island_ob._on_raw_toast_for_otp("Chrome", "Google Chrome", "Acceso", "Tu código OTP es 918273")
        assert not island_ob.otp_reader.has_active_otp

        sw_int = island_ob.open_settings_window(open_integrations=True)
        QApplication.processEvents()
        assert hasattr(sw_int.settings_tab, "_notif_listener_sw")
        assert hasattr(sw_int.settings_tab, "_otp_reader_sw")
        assert not sw_int.settings_tab._notif_listener_sw.isChecked()
        assert not sw_int.settings_tab._otp_reader_sw.isChecked()
        assert sw_int.settings_tab.otp_win_badge.text() == "Desactivado"
        sw_int.settings_tab._otp_reader_sw.setChecked(True)
        QApplication.processEvents()
        assert sw_int.settings_tab.otp_win_badge.text() == "Activo"
        sw_int.settings_tab._otp_reader_sw.setChecked(False)
        sw_int.settings_tab._notif_listener_sw.setChecked(False)
        QApplication.processEvents()
        sw_int.close()
        QApplication.processEvents()

        dlg_ok = OnboardingDialog(
            st_save,
            weather=island_ob.weather,
            converter=island_ob.converter,
            gemini=island_ob.gemini,
            display_audio=island_ob.display_audio,
            on_privacy_changed=island_ob.apply_privacy_preferences,
        )
        idx_eur = dlg_ok.currency_combo.findData("EUR")
        if idx_eur >= 0:
            dlg_ok.currency_combo.setCurrentIndex(idx_eur)
        dlg_ok.ob_prof_name_in.setText("Inicial")
        dlg_ok._save_first_profile()
        assert len(island_ob.display_audio.list_profile_entries()) >= 1
        dlg_ok.chk_notif_optin.setChecked(True)
        dlg_ok.chk_otp_optin.setChecked(True)
        dlg_ok._on_confirm()
        assert island_ob.converter.get_default_currency() == "EUR"
        assert island_ob.notifications.listener_enabled is True
        assert island_ob._otp_reader_enabled is True
        assert st_save.get_setting("onboarding_done", False) is True
    finally:
        island_ob.shutdown()
        island_ob.close()
        QApplication.processEvents()

    st.close()
    st_skip.close()
    st_save.close()
    print("[PASS] Fase 3: Uso sin restricciones, defaults regionales y onboarding omitible")


def test_fase4_security_and_privacy(tmp_dir: Path) -> None:
    import hashlib
    import io
    from app.services import updater_service as upd_mod
    from app.services.gemini_service import GeminiService
    from app.services.updater_service import UpdateInfo, UpdaterService, _verify_sha256_text, select_release_asset

    # 1) Defaults seguros: auto_close_launchers=False, notif/OTP opt-in=False, auto_close_on_leave=True
    st = StorageManager(db_path=tmp_dir / "fase4.db")
    island = IslandWindow(st)
    try:
        assert island._auto_close_launchers is False
        assert island._auto_close_on_leave is True
        assert island.notifications.listener_enabled is False
        assert island._otp_reader_enabled is False
    finally:
        island.shutdown()
        island.close()
        QApplication.processEvents()

    # 2) Migración automática de clave Gemini en texto plano -> DPAPI + almacenamiento cifrado
    st_gem = StorageManager(db_path=tmp_dir / "fase4_gem.db")
    old_env = (os.environ.pop("GEMINI_API_KEY", None), os.environ.pop("GOOGLE_API_KEY", None))
    try:
        st_gem.set_setting("gemini_api_key", "AIzaLegacyPlainExampleKey001")
        gem = GeminiService(st_gem)
        migrated_val = gem.get_api_key()
        assert migrated_val == "AIzaLegacyPlainExampleKey001"
        assert st_gem.get_setting("gemini_api_key", "") == ""
        dpapi_blob = st_gem.get_setting("gemini_api_key_dpapi", "")
        assert dpapi_blob and dpapi_blob != "AIzaLegacyPlainExampleKey001"
        assert GeminiService(st_gem).get_api_key() == "AIzaLegacyPlainExampleKey001"

        gem.set_api_key("AIzaNewDpapiExampleKey002")
        assert st_gem.get_setting("gemini_api_key", "") == ""
        assert gem.get_api_key() == "AIzaNewDpapiExampleKey002"
    finally:
        st_gem.close()
        if old_env[0] is not None:
            os.environ["GEMINI_API_KEY"] = old_env[0]
        if old_env[1] is not None:
            os.environ["GOOGLE_API_KEY"] = old_env[1]

    # 3) Actualizador fail-closed: selección exacta de .sha256 y verificación estricta
    chosen_no_sha, sha_no = select_release_asset(
        [
            {"name": "Ailand.exe", "browser_download_url": "https://example/Ailand.exe"},
            {"name": "other_file.zip.sha256", "browser_download_url": "https://example/other_file.zip.sha256"},
        ],
        prefer_onefile_exe=True,
    )
    assert chosen_no_sha is not None and chosen_no_sha["name"] == "Ailand.exe"
    assert sha_no == "", "No debe aceptar un .sha256 de otro archivo distinto"

    chosen_sums, sha_sums = select_release_asset(
        [
            {"name": "Ailand-Windows.zip", "browser_download_url": "https://example/Ailand-Windows.zip"},
            {"name": "SHA256SUMS.txt", "browser_download_url": "https://example/SHA256SUMS.txt"},
        ],
        prefer_onefile_exe=False,
    )
    assert chosen_sums is not None and sha_sums.endswith("SHA256SUMS.txt")

    sample_bin = tmp_dir / "Ailand-Windows.zip"
    import zipfile as _zf_mod

    _zip_buf = io.BytesIO()
    with _zf_mod.ZipFile(_zip_buf, "w") as _zf:
        _zf.writestr("Ailand.exe", b"ailand-release-payload")
    payload_bytes = _zip_buf.getvalue()
    sample_bin.write_bytes(payload_bytes)
    real_hex = hashlib.sha256(payload_bytes).hexdigest()
    wrong_hex = "0" * 64

    assert _verify_sha256_text(sample_bin, f"{real_hex}  release/Ailand-Windows.zip", "Ailand-Windows.zip")
    assert _verify_sha256_text(sample_bin, real_hex, "Ailand-Windows.zip")
    assert not _verify_sha256_text(sample_bin, "", "Ailand-Windows.zip")
    assert not _verify_sha256_text(sample_bin, "sin hash valido", "Ailand-Windows.zip")
    assert not _verify_sha256_text(sample_bin, f"{wrong_hex}  Ailand-Windows.zip", "Ailand-Windows.zip")
    assert not _verify_sha256_text(sample_bin, f"{real_hex}  otro_archivo.zip", "Ailand-Windows.zip")

    # Prueba completa de _download_worker fail-closed (sin URL SHA, error HTTP en SHA, mismatch y éxito)
    class _FakeResp(io.BytesIO):
        def __init__(self, data: bytes) -> None:
            super().__init__(data)
            self.headers = {"Content-Length": str(len(data))}

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            self.close()

    orig_urlopen = upd_mod.urllib.request.urlopen
    orig_get_bytes = upd_mod.http_get_bytes
    try:
        upd_mod.urllib.request.urlopen = lambda _req, timeout=45.0: _FakeResp(payload_bytes)
        upd = UpdaterService()
        ready_paths: list[str] = []
        failed_msgs: list[str] = []
        upd.download_ready.connect(lambda p: ready_paths.append(p))
        upd.download_failed.connect(lambda m: failed_msgs.append(m))

        gh_dl_url = "https://github.com/ZermeAbraham/Ailand/releases/download/v9.9.9/Ailand-Windows.zip"
        gh_sha_url = "https://github.com/ZermeAbraham/Ailand/releases/download/v9.9.9/Ailand-Windows.zip.sha256"

        # Caso A: sin sha256_url -> cancela
        upd._download_worker(UpdateInfo("9.9.9", "v9.9.9", "", "Ailand-Windows.zip", gh_dl_url, sha256_url=""))
        QApplication.processEvents()
        assert len(failed_msgs) == 1 and len(ready_paths) == 0

        # Caso B: fallo HTTP al descargar SHA-256 -> cancela
        def _fail_sha(*_a, **_kw):
            raise upd_mod.HttpClientError(404, "Not Found")

        upd_mod.http_get_bytes = _fail_sha
        upd._download_worker(
            UpdateInfo("9.9.9", "v9.9.9", "", "Ailand-Windows.zip", gh_dl_url, sha256_url=gh_sha_url)
        )
        QApplication.processEvents()
        assert len(failed_msgs) == 2 and len(ready_paths) == 0

        # Caso C: SHA-256 de otro archivo -> cancela
        upd_mod.http_get_bytes = lambda *_a, **_kw: (200, f"{real_hex}  otro.zip".encode("utf-8"))
        upd._download_worker(
            UpdateInfo("9.9.9", "v9.9.9", "", "Ailand-Windows.zip", gh_dl_url, sha256_url=gh_sha_url)
        )
        QApplication.processEvents()
        assert len(failed_msgs) == 3 and len(ready_paths) == 0

        # Caso D: SHA-256 válido del archivo exacto -> aprueba
        upd_mod.http_get_bytes = lambda *_a, **_kw: (200, f"{real_hex}  release/Ailand-Windows.zip".encode("utf-8"))
        upd._download_worker(
            UpdateInfo("9.9.9", "v9.9.9", "", "Ailand-Windows.zip", gh_dl_url, sha256_url=gh_sha_url)
        )
        QApplication.processEvents()
        assert len(ready_paths) == 1 and Path(ready_paths[0]).exists()
        Path(ready_paths[0]).unlink(missing_ok=True)
    finally:
        upd_mod.urllib.request.urlopen = orig_urlopen
        upd_mod.http_get_bytes = orig_get_bytes

    st.close()
    print("[PASS] Fase 4: DPAPI Gemini, defaults seguros y actualizador SHA-256 fail-closed")


def test_otp_fase1_imap_idle(tmp_dir: Path) -> None:
    from datetime import datetime, timedelta, timezone
    from modules.otp_reader import (
        ImapOtpWatcher,
        OtpReader,
        _sanitize_imap_error,
        dpapi_decrypt_b64,
        is_imap_provider_available,
        test_imap_connection,
    )

    # 1) Sin cuenta configurada no se abre ninguna conexión ni hilo
    watcher = ImapOtpWatcher()
    assert not watcher.is_running
    assert not watcher.is_connected
    watcher.configure(True, "imap.gmail.com", "", "", port=993, provider="gmail")
    assert not watcher.is_running
    watcher.stop()

    # 2) Outlook bloqueado hasta implementar OAuth; contraseñas nunca en errores/logs
    ok_out, msg_out = is_imap_provider_available("outlook", "outlook.office365.com")
    assert not ok_out and "OAuth" in msg_out
    ok_conn_out, msg_conn_out = test_imap_connection("outlook.office365.com", "user@outlook.com", "secret123", provider="outlook")
    assert not ok_conn_out and "OAuth" in msg_conn_out
    assert "SuperSecretPwd99" not in _sanitize_imap_error(RuntimeError("Fail SuperSecretPwd99 auth"), "SuperSecretPwd99")

    # 3) Procesamiento de UIDs nuevos sin depender de UNSEEN, filtro >10 min y BODY.PEEK
    now_dt = datetime.now(timezone.utc)
    old_dt = now_dt - timedelta(minutes=25)
    old_imap_date = old_dt.strftime("%d-%b-%Y %H:%M:%S +0000").encode("ascii")
    new_imap_date = (now_dt - timedelta(seconds=12)).strftime("%d-%b-%Y %H:%M:%S +0000").encode("ascii")

    class _FakeConn:
        def __init__(self) -> None:
            self.calls: list[tuple] = []

        def uid(self, cmd, *args):
            self.calls.append((cmd, *args))
            if cmd == "SEARCH":
                return ("OK", [b"10 11"])
            if cmd == "FETCH":
                uid_s = str(args[0])
                spec = str(args[1])
                if "HEADER.FIELDS" in spec:
                    if uid_s == "10":
                        hdr = b"Subject: Viejo codigo 111222\r\nContent-Type: text/plain; charset=utf-8\r\n"
                        return ("OK", [(b'10 (INTERNALDATE "' + old_imap_date + b'" BODY[HEADER.FIELDS (...)] {64}', hdr)])
                    hdr = (
                        b"Subject: Verificacion de acceso\r\n"
                        b"Content-Type: multipart/alternative; boundary=\"bnd123\"\r\n"
                    )
                    return ("OK", [(b'11 (INTERNALDATE "' + new_imap_date + b'" BODY[HEADER.FIELDS (...)] {90}', hdr)])
                if "BODY.PEEK[TEXT]" in spec:
                    assert uid_s != "10", "No debe descargar cuerpo de correo > 10 min"
                    body_bytes = (
                        b"--bnd123\r\n"
                        b"Content-Type: text/html; charset=utf-8\r\n\r\n"
                        b"<html><body><p>Tu c&oacute;digo de verificaci&oacute;n es <b>593-821</b>.</p></body></html>\r\n"
                        b"--bnd123--\r\n"
                    )
                    return ("OK", [(b"11 (BODY[TEXT]<0> {140}", body_bytes)])
            return ("NO", [])

    reader = OtpReader()
    detected: list[tuple[str, str, int]] = []
    reader.otp_detected.connect(lambda c, s, h: detected.append((c, s, h)))
    fake_conn = _FakeConn()
    reader.imap_watcher._last_uid = 9
    reader.imap_watcher._fetch_new_uids(fake_conn, "imap.gmail.com")
    QApplication.processEvents()

    assert detected and detected[-1][0] == "593821" and detected[-1][1] == "Gmail"
    fetch_specs = [str(c[2]) for c in fake_conn.calls if c[0] == "FETCH"]
    assert all("BODY.PEEK" in s for s in fetch_specs)
    assert not any("UNSEEN" in str(c) for c in fake_conn.calls)

    # 3b) _PeekableSockFile detecta líneas pendientes en buffer sin depender de select()
    import socket as _sock_mod
    from modules.otp_reader import _PeekableSockFile

    s_a, s_b = _sock_mod.socketpair()
    try:
        s_a.sendall(b"+ idling\r\n* 12 EXISTS\r\n")
        pf = _PeekableSockFile(s_b)
        assert pf.readline() == b"+ idling\r\n"
        assert pf.has_pending() is True
        assert pf.readline() == b"* 12 EXISTS\r\n"
        assert pf.has_pending() is False
        pf.close()
    finally:
        s_a.close()
        s_b.close()
    reader.shutdown()

    # 4) Persistencia DPAPI en IslandWindow, UI en Ajustes/Onboarding y limpieza de cuenta (sin red real)
    st = StorageManager(tmp_dir / "fase1_imap.db")
    island = IslandWindow(st)
    orig_connect = island.otp_reader.imap_watcher._connect_and_login
    try:
        assert not island.otp_reader.imap_watcher.is_running
        # Guardar como Outlook debe rechazarse
        island.configure_otp_imap({"enabled": True, "provider": "outlook", "host": "outlook.office365.com", "email": "a@outlook.com", "password": "abc"})
        assert st.get_setting("otp_imap_enabled", False) is False
        assert not island.otp_reader.imap_watcher.is_running

        # Evitar socket real en test offline al activar cuenta válida
        def _fake_connect(*_args, **_kwargs):
            raise OSError("offline test")

        island.otp_reader.imap_watcher._connect_and_login = _fake_connect
        island.configure_otp_imap({"enabled": True, "provider": "gmail", "host": "imap.gmail.com", "port": 993, "email": "user@example.com", "password": "abcd efgh ijkl mnop"})
        blob = st.get_setting("otp_imap_password_dpapi", "")
        assert blob and blob != "abcd efgh ijkl mnop"
        assert dpapi_decrypt_b64(blob) == "abcd efgh ijkl mnop"

        # UI de Integraciones debe reflejar cuenta guardada sin exponer la contraseña
        sw_imap = island.open_settings_window(open_integrations=True)
        QApplication.processEvents()
        assert sw_imap.settings_tab.imap_email_in.text() == "user@example.com"
        assert sw_imap.settings_tab.imap_pass_in.text() == ""
        assert sw_imap.settings_tab._imap_has_saved_password is True
        sw_imap.settings_tab._clear_imap_config()
        QApplication.processEvents()
        sw_imap.close()
        QApplication.processEvents()

        assert st.get_setting("otp_imap_enabled", False) is False
        assert st.get_setting("otp_imap_password_dpapi", "") == ""
        assert not island.otp_reader.imap_watcher.is_running

        # Onboarding paso 5 incluye IMAP opcional y sigue omitible
        from app.ui.onboarding_dialog import OnboardingDialog

        ob = OnboardingDialog(st, on_otp_imap_changed=island.configure_otp_imap, on_otp_imap_cleared=island.clear_otp_imap_account)
        assert ob.stack.count() == 5
        assert hasattr(ob, "ob_imap_provider") and hasattr(ob, "btn_ob_imap_test") and hasattr(ob, "btn_ob_imap_clear")
        ob.skip_onboarding()
        ob.close()
        QApplication.processEvents()
    finally:
        island.otp_reader.imap_watcher._connect_and_login = orig_connect
        island.shutdown()
        island.close()
        QApplication.processEvents()
        st.close()
    print("[PASS] OTP Fase 1: IMAP IDLE, BODY.PEEK, filtro 10 min, Outlook bloqueado y DPAPI")


def test_otp_fase2_delivery_and_hotkey(tmp_dir: Path) -> None:
    from app.config import DEFAULT_OTP_PASTE_HOTKEY, parse_hotkey_spec
    from modules import otp_reader as otp_mod

    # 1) Parser de atajos globales configurables
    p_def = parse_hotkey_spec(DEFAULT_OTP_PASTE_HOTKEY)
    assert p_def is not None and p_def[1] == ord("V") and p_def[2] == "Ctrl+Alt+Shift+V"
    p_off = parse_hotkey_spec("Desactivado")
    assert p_off == (0, 0, "Desactivado")
    assert parse_hotkey_spec("V") is None  # sin modificador no válido
    assert parse_hotkey_spec("Ctrl+F²") is None  # dígito no ASCII rechazado

    # 2) Entrega en la isla, botón Pegar, nunca auto-pega y conserva exclusión Win+V + restauración
    st = StorageManager(tmp_dir / "fase2_otp.db")
    island = IslandWindow(st)
    island.show()
    QApplication.processEvents()

    sent_ctrl_v = []
    fake_clip = {"text": "previo_usuario_123", "excluded": False}
    orig_send = otp_mod.send_ctrl_v_win32
    orig_read = otp_mod.read_clipboard_text_win32
    orig_write = otp_mod.write_clipboard_excluded_from_history
    orig_restore = otp_mod.restore_clipboard_text_win32

    def _fake_read():
        return fake_clip["text"]

    def _fake_write(txt: str) -> bool:
        fake_clip["text"] = txt
        fake_clip["excluded"] = True
        return True

    def _fake_restore(prev):
        fake_clip["text"] = prev or ""
        fake_clip["excluded"] = True
        return True

    otp_mod.read_clipboard_text_win32 = _fake_read
    otp_mod.write_clipboard_excluded_from_history = _fake_write
    otp_mod.restore_clipboard_text_win32 = _fake_restore
    read_clipboard_text_win32 = _fake_read
    is_clipboard_excluded_from_monitor = lambda: fake_clip["excluded"]
    otp_mod.send_ctrl_v_win32 = lambda: (sent_ctrl_v.append(True), True)[1]
    try:
        island.set_otp_reader_enabled(True)
        island.otp_reader.on_notification("imap_email", "Gmail", "Tu código de acceso es 774920", "")
        QApplication.processEvents()

        # Nunca pega automáticamente al detectar
        assert len(sent_ctrl_v) == 0
        assert read_clipboard_text_win32() == "previo_usuario_123"
        assert island._state == "toast"
        assert island._toast_category == "otp"
        assert "774920" in island._toast_title
        assert "Gmail" in island._toast_subtitle
        assert island._toast_badge == "Pegar"

        # Modo juego: ni interrumpe ni pega con el atajo
        island._gaming_mode_active = True
        assert island.paste_active_otp_by_hotkey() is False
        assert len(sent_ctrl_v) == 0
        island._gaming_mode_active = False

        # Pegado mediante acción del usuario (atajo global)
        assert island.paste_active_otp_by_hotkey() is True
        assert read_clipboard_text_win32() == "774920"
        assert is_clipboard_excluded_from_monitor() is True
        t0 = time.monotonic()
        while time.monotonic() - t0 < 0.65:
            QApplication.processEvents()
            time.sleep(0.02)
        assert len(sent_ctrl_v) == 1
        assert not island.otp_reader.has_active_otp
        assert read_clipboard_text_win32() == "previo_usuario_123"

        # Pegado pulsando directamente sobre la isla dinámica al detectar código
        island.otp_reader.on_notification("YourPhone", "Enlace Móvil", "SMS", "Tu código OTP es 338811")
        QApplication.processEvents()
        assert island._state == "toast" and island._toast_category == "otp"
        from PySide6.QtCore import QEvent, QPointF
        from PySide6.QtGui import QMouseEvent

        click_ev = QMouseEvent(
            QEvent.Type.MouseButtonPress,
            QPointF(island._current_rect.center()),
            QPointF(island._current_rect.center()),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        island.mousePressEvent(click_ev)
        assert read_clipboard_text_win32() == "338811"
        assert is_clipboard_excluded_from_monitor() is True
        t1 = time.monotonic()
        while time.monotonic() - t1 < 0.65:
            QApplication.processEvents()
            time.sleep(0.02)
        assert len(sent_ctrl_v) == 2
        assert read_clipboard_text_win32() == "previo_usuario_123"

        # Doble clic / doble llamada en < 450ms no sobrescribe respaldo con el OTP ni lo deja en portapapeles
        island.otp_reader.on_notification("YourPhone", "Enlace Móvil", "SMS", "Tu código OTP es 654321")
        QApplication.processEvents()
        assert island.otp_reader.paste_active_otp() is True
        assert island.otp_reader.paste_active_otp() is False  # bloqueado mientras pegado en curso
        t_dbl = time.monotonic()
        while time.monotonic() - t_dbl < 0.65:
            QApplication.processEvents()
            time.sleep(0.02)
        assert read_clipboard_text_win32() == "previo_usuario_123"

        # Atajo configurable en SettingsTab + rollback si Windows rechaza colisión
        import ctypes as _ct

        orig_reg = _ct.windll.user32.RegisterHotKey
        orig_unreg = _ct.windll.user32.UnregisterHotKey
        reg_result = {"ok": True}
        _ct.windll.user32.RegisterHotKey = lambda *_a: reg_result["ok"]
        _ct.windll.user32.UnregisterHotKey = lambda *_a: True
        try:
            sw = island.open_settings_window(open_integrations=True)
            QApplication.processEvents()
            sw.settings_tab.otp_hotkey_combo.setCurrentText("Ctrl+Alt+Shift+P")
            sw.settings_tab._save_otp_paste_hotkey()
            assert st.get_setting("otp_paste_hotkey", "") == "Ctrl+Alt+Shift+P"
            assert sw.settings_tab.sys_otp_hotkey_cap.text() == "Ctrl+Alt+Shift+P"

            reg_result["ok"] = False
            sw.settings_tab.otp_hotkey_combo.setCurrentText("Ctrl+Alt+V")
            sw.settings_tab._save_otp_paste_hotkey()
            assert st.get_setting("otp_paste_hotkey", "") == "Ctrl+Alt+Shift+P"
            assert sw.settings_tab.sys_otp_hotkey_cap.text() == "Ctrl+Alt+Shift+P"
            sw.close()
            QApplication.processEvents()
        finally:
            _ct.windll.user32.RegisterHotKey = orig_reg
            _ct.windll.user32.UnregisterHotKey = orig_unreg
    finally:
        otp_mod.send_ctrl_v_win32 = orig_send
        otp_mod.read_clipboard_text_win32 = orig_read
        otp_mod.write_clipboard_excluded_from_history = orig_write
        otp_mod.restore_clipboard_text_win32 = orig_restore
        island.shutdown()
        island.close()
        QApplication.processEvents()
        st.close()
    print("[PASS] OTP Fase 2: Isla con Pegar, clic en isla, atajo configurable, Win+V excluido y restauración")


def test_otp_fase3_diagnostics_dedup_and_extractor(tmp_dir: Path) -> None:
    import email as _email
    from modules.otp_reader import _extract_email_body, extract_otp_code

    # 1) Pruebas ampliadas de extract_otp_code con datos inventados
    # Asuntos con código
    assert extract_otp_code("482910 es tu código de verificación", "No compartas este código.") == "482910"
    assert extract_otp_code("Tu código de acceso: 901-284", "") == "901284"
    # Espacios y guiones
    assert extract_otp_code("Verificación", "Tu código temporal es 482 910") == "482910"
    assert extract_otp_code("Security code", "Use passcode 12 34 56 to sign in") == "123456"
    assert extract_otp_code("Acceso 2FA", "Tu token es AB1-23C") == "AB123C"
    assert extract_otp_code("Verificación", "Código de acceso: 1234-5678") == "12345678"
    assert extract_otp_code("Banco", "Código de pago: 482910") == "482910"
    # Correos HTML (y multipart donde text/plain no trae código pero HTML sí)
    raw_html_mail = (
        b"Content-Type: multipart/alternative; boundary=\"b3\"\r\n\r\n"
        b"--b3\r\nContent-Type: text/plain; charset=utf-8\r\n\r\n"
        b"Abre este correo en HTML.\r\n"
        b"--b3\r\nContent-Type: text/html; charset=utf-8\r\n\r\n"
        b"<html><head><style>.c{color:#123456;}</style></head><body>"
        b"<!-- 999888 --><div>Tu c&oacute;digo de confirmaci&oacute;n es "
        b"<span style=\"color:#654321\">734 912</span>.</div></body></html>\r\n--b3--\r\n"
    )
    msg_html = _email.message_from_bytes(raw_html_mail)
    clean_body = _extract_email_body(msg_html)
    assert extract_otp_code("Acceso", clean_body) == "734912"

    # Falsos positivos: montos, años, pedidos, facturas, hex
    assert extract_otp_code("Confirmación de compra", "Pago aprobado por $1,250.00 MXN") is None
    assert extract_otp_code("Confirmación de pago", "Total 4500 MXN en tu tarjeta") is None
    assert extract_otp_code("Confirmación", "Cargos por USD 1999 autorizados") is None
    assert extract_otp_code("Confirmación 2026", "Resumen anual de cuenta 2026") is None
    assert extract_otp_code("Confirmación de pedido", "Pedido #849201 confirmado hoy") is None
    assert extract_otp_code("Confirmación de orden", "Order #998123 enviado; Factura 445566") is None
    # Falso positivo seguido de código real
    assert extract_otp_code("Confirmación 2026", "Pedido #849201 • Tu código de verificación es 619-402") == "619402"
    assert extract_otp_code("Confirmación: 2026 resumen anual", "Si dudas llama al 555-1234. Código: 719304") == "719304"

    # 2) Deduplicación correo + notificación y diagnóstico visible sin contenido ni códigos
    st = StorageManager(tmp_dir / "fase3_diag.db")
    island = IslandWindow(st)
    try:
        island.set_otp_reader_enabled(True)
        detected_events: list[tuple[str, str]] = []
        island.otp_reader.otp_detected.connect(lambda c, s, _h: detected_events.append((c, s)))

        # Llega primero por Gmail IMAP
        c1 = island.otp_reader.on_notification("imap_email", "Gmail", "Tu código OTP es 884422", "")
        assert c1 == "884422"
        assert len(detected_events) == 1

        # Mismo código llega segundos después por Enlace Móvil -> se deduplica (solo 1 aviso)
        c2 = island.otp_reader.on_notification("YourPhone", "Enlace Móvil", "SMS", "Tu código OTP es 884422")
        assert c2 is None
        assert len(detected_events) == 1
        snap = island.otp_reader.get_diagnostic_snapshot()
        assert snap["source_app"] == "Enlace Móvil"
        assert snap["allowed_source"] is True
        assert "Duplicado" in snap["outcome"]
        assert "884422" not in str(snap) and "Tu código OTP" not in str(snap)

        # App fuera de lista permitida -> registrado sin contenido
        island.otp_reader.on_notification("Steam.exe", "Steam", "Oferta", "Tu código es 123456")
        snap_blk = island.otp_reader.get_diagnostic_snapshot()
        assert snap_blk["allowed_source"] is False
        assert "lista permitida" in snap_blk["outcome"]
        assert "123456" not in str(snap_blk)

        # UI en Ajustes -> Integraciones refleja diagnóstico
        sw = island.open_settings_window(open_integrations=True)
        QApplication.processEvents()
        assert sw.settings_tab.diag_allow_lbl.text() == "No"
        assert "Steam" in sw.settings_tab.diag_app_lbl.text()
        assert "lista permitida" in sw.settings_tab.diag_outcome_lbl.text()
        assert "123456" not in sw.settings_tab.diag_outcome_lbl.text()
        sw.close()
        QApplication.processEvents()
    finally:
        island.shutdown()
        island.close()
        QApplication.processEvents()
        st.close()
    print("[PASS] OTP Fase 3: Diagnóstico sin secretos, deduplicación y extract_otp_code ampliado")


def test_fase4_mascot_idle_and_readme(tmp_dir: Path) -> None:
    from app.services.media_service import MediaSnapshot
    from app.themes import get_theme
    from app.ui import island_window as iw_mod
    from app.ui import mascot as mascot_mod
    from app.ui.mascot import MascotWidget

    # 1) MascotWidget (módulo legacy) sigue estable si se importa directamente
    orig_blink = mascot_mod._blink_openness
    orig_idle_m = mascot_mod.get_idle_seconds
    orig_idle_iw = iw_mod.get_idle_seconds
    mascot_mod._blink_openness = lambda _n: 1.0
    mascot_mod.get_idle_seconds = lambda: 0.0
    iw_mod.get_idle_seconds = lambda: 0.0
    m = MascotWidget(get_theme("obsidian"), size=64)
    m.show()
    QApplication.processEvents()
    paint_calls = [0]
    orig_update = m.update

    def _counted_update(*args, **kwargs):
        paint_calls[0] += 1
        return orig_update(*args, **kwargs)

    m.update = _counted_update
    m._last_blink_active = False
    m._hover = False
    m._hover_t = 0.0
    m._cheer_until = 0.0
    try:
        m._on_tick()
        m._on_tick()
        assert paint_calls[0] == 0, f"MascotWidget redibujó en reposo sin cambios: {paint_calls[0]}"
        assert m._timer.interval() >= 200
        m.set_animations_enabled(False)
        assert not m._timer.isActive()
    finally:
        mascot_mod._blink_openness = orig_blink
        mascot_mod.get_idle_seconds = orig_idle_m
        m.close()

    # 2) IslandWindow sin Ailo (ojos/avatar), con VramGuard activo y aura homogénea en TODAS las pestañas
    st = StorageManager(tmp_dir / "fase4_mascot.db")
    island = IslandWindow(st)
    island.media.inject_preview(MediaSnapshot(), None)
    island.download_monitor.blockSignals(True)
    island.download_monitor.stop()
    island._active_download = None
    island.show()
    QApplication.processEvents()
    try:
        assert not hasattr(island, "_eyes_timer")
        assert island.vram_guard is not None
        assert island.vram_guard._poll_timer.isActive()

        # Aura homogénea en todas las pestañas para album_aura y oled_dynamic
        for tid in ("album_aura", "oled_dynamic"):
            island.set_theme(tid)
            island._update_album_aura_from_art(_generate_demo_artwork())
            dyn_acc = island._dynamic_accent
            for tab_id in ("home", "music", "todos", "clipboard", "gemini", "shelf", "weather", "pomodoro", "notifications"):
                island._current_tab_id = tab_id
                assert island._target_aura_strength() == 1.0, f"{tid}/{tab_id} no mantuvo aura_strength=1.0"
                assert island._active_brand_accent() == dyn_acc, f"{tid}/{tab_id} no usó acento del álbum"
            assert island._theme.id == tid
            assert island._theme.accent == dyn_acc

        sw = island.open_settings_window(open_integrations=False)
        QApplication.processEvents()
        assert not hasattr(sw.settings_tab, "_mascot_anim_sw")
        assert not hasattr(sw.settings_tab, "robot_name_in")
        sw.close()
        QApplication.processEvents()
    finally:
        iw_mod.get_idle_seconds = orig_idle_iw
        island.shutdown()
        island.close()
        QApplication.processEvents()
        st.close()

    # 3) README.md sin comentarios TODO y documentando IMAP + privacidad + capturas
    readme_txt = (ROOT_DIR / "README.md").read_text(encoding="utf-8")
    assert "<!-- TODO" not in readme_txt
    assert "docs/screenshots/" in readme_txt
    assert "IMAP IDLE" in readme_txt
    assert "BODY.PEEK" in readme_txt
    assert "DPAPI" in readme_txt
    print("[PASS] Fase 4: Idle limpio sin Ailo, VramGuard activo, aura homogénea en todas las pestañas y README")


def test_v431_visual_system_and_hud(tmp_dir: Path) -> None:
    import zipfile
    from types import SimpleNamespace

    from PySide6.QtGui import QColor
    from PySide6.QtWidgets import QApplication

    from app.config import APP_VERSION, GAME_BAR_H, GAME_BAR_W, MINIMAL_HUB_H, MINIMAL_HUB_W, parse_hotkey_spec
    from app.icons import draw_battery_pixmap
    from app.services.media_service import MediaSnapshot
    from app.services.updater_service import _validate_github_https_url, _validate_zip_archive_safe
    from app.storage import StorageManager
    from app.themes import THEMES, build_stylesheet, get_theme, normalize_theme_id
    from app.ui.game_bar_widget import GamerHubWidget
    from app.ui.island_window import IslandWindow
    from modules.gamepad_monitor import _XINPUT_GAMEPAD, _parse_xinput_state, parse_dualsense_report

    assert APP_VERSION == "4.8.1"
    assert (MINIMAL_HUB_W, MINIMAL_HUB_H) == (524, 188)
    assert (GAME_BAR_W, GAME_BAR_H) == (740, 348)
    assert len(THEMES) == 6
    assert normalize_theme_id("dynamic_oled") == "oled_dynamic"
    assert normalize_theme_id("glass_adapted") == "album_aura"
    assert normalize_theme_id("unknown_id") == "album_aura"

    for tid, spec in THEMES.items():
        qss = build_stylesheet(spec, 1.0)
        assert "999px" not in qss, f"No debe haber border-radius 999px en tema {tid}"
    assert "border: none" in build_stylesheet(get_theme("oled_dynamic"))
    assert "#6BA4C8" in build_stylesheet(get_theme("oled_dynamic"))

    # Hotkeys reservados de Chrome y Windows HDR nunca deben capturarse
    assert parse_hotkey_spec("Ctrl+Shift+B") is None
    assert parse_hotkey_spec("Ctrl+Shift+N") is None
    assert parse_hotkey_spec("Ctrl+Alt+B") is None
    assert parse_hotkey_spec("Win+Alt+B") is None
    assert parse_hotkey_spec("Ctrl+Alt+Shift+P") is not None

    # Stick derecho en XInput y DualSense BT
    gp = _XINPUT_GAMEPAD()
    gp.sThumbRX = 24000
    gp.sThumbRY = -22000
    xi = _parse_xinput_state(gp, 80, False)
    assert xi.rstick_x > 0.5 and xi.rstick_y > 0.5

    ds_bt = bytearray(64)
    ds_bt[0] = 0x31
    ds_bt[2] = 128
    ds_bt[3] = 128
    ds_bt[4] = 245  # right stick +X
    ds_bt[5] = 20   # right stick -Y (arriba)
    ds_bt[54] = 0x2A
    ds_in = parse_dualsense_report(bytes(ds_bt), is_bluetooth=True)
    assert ds_in is not None and ds_in.rstick_x > 0.6 and ds_in.rstick_y < -0.6

    # Validación de seguridad del Updater (allowlist HTTPS GitHub + Zip Slip)
    assert _validate_github_https_url("https://github.com/ZermeAbraham/Ailand/releases/download/v4.3.1/Ailand-Windows.zip")
    assert _validate_github_https_url("https://objects.githubusercontent.com/some/path")
    assert not _validate_github_https_url("http://github.com/ZermeAbraham/Ailand/releases/download/v4.3.1/Ailand-Windows.zip")
    assert not _validate_github_https_url("https://evil.example.com/Ailand-Windows.zip")
    assert not _validate_github_https_url("https://github.com.evil.example/Ailand-Windows.zip")

    good_zip = tmp_dir / "good.zip"
    with zipfile.ZipFile(good_zip, "w") as zf:
        zf.writestr("Ailand.exe", b"ok")
        zf.writestr("_internal/lib.dll", b"ok")
    ok_zip, _ = _validate_zip_archive_safe(good_zip)
    assert ok_zip is True

    bad_zip = tmp_dir / "bad.zip"
    with zipfile.ZipFile(bad_zip, "w") as zf:
        zf.writestr("../escape.exe", b"evil")
    ok_bad, _ = _validate_zip_archive_safe(bad_zip)
    assert ok_bad is False

    # draw_battery_pixmap válido
    bat_px = draw_battery_pixmap(75, "#F5F5F7")
    assert not bat_px.isNull()

    # IslandWindow + SettingsWindow hot-swap entre los temas y persistencia de diagnóstico
    db = tmp_dir / "v431_ui.db"
    st = StorageManager(db)
    st.set_setting("theme_id", "dynamic_oled")  # alias heredado de v4.3.0
    island = IslandWindow(st)
    try:
        assert island._theme_id == "oled_dynamic"
        assert island._effective_theme().id == "oled_dynamic"

        island.expand("home")
        island._on_media_position(30_000, 120_000)
        island.home_tab.set_aura_colors(QColor("#C084FC"), QColor("#38BDF8"))
        island.music_tab.set_aura_colors(QColor("#C084FC"), QColor("#38BDF8"))
        assert island.home_tab.home_progress.value() == 250

        sw = island.open_settings_window(open_integrations=False)
        QApplication.processEvents()
        assert hasattr(sw.settings_tab, "nav_capsule")
        assert hasattr(sw.settings_tab, "_home_diag_sw")
        assert len(sw.settings_tab._theme_cards) == 6

        sw.settings_tab._choose_theme("album_aura")
        QApplication.processEvents()
        assert island._theme_id == "album_aura"
        assert island._effective_theme().is_translucent is True

        sw.settings_tab._choose_theme("minimal_snow")
        QApplication.processEvents()
        assert island._theme_id == "minimal_snow"
        assert island._effective_theme().is_dark is False

        sw.settings_tab._choose_theme("oled_dynamic")
        QApplication.processEvents()
        assert island._theme_id == "oled_dynamic"
        assert island._effective_theme().is_translucent is False

        sw.settings_tab._home_diag_sw.setChecked(False)
        QApplication.processEvents()
        assert st.get_setting("show_home_diagnostics", True) is False
        sw.close()
        QApplication.processEvents()
    finally:
        island.shutdown()
        island.close()
        QApplication.processEvents()
        st.close()

    # GamerHubWidget (740x348): termómetro GPU, sin temperatura CPU N/D y scroll con stick derecho
    gb = GamerHubWidget(
        on_select_profile=lambda _k: None,
        on_open_playnite=lambda: None,
        on_close=lambda: None,
    )
    gb.resize(GAME_BAR_W, GAME_BAR_H)
    gb.apply_theme(get_theme("oled_dynamic"))
    gb.update_metrics(
        {
            "cpu_usage_percent": 32.0,
            "gpu_usage_percent": 45.0,
            "gpu_temp_c": 42.0,
            "gpu_hotspot_temp_c": 48.0,
            "vram_percent": 40.0,
            "ram_percent": 50.0,
            "refresh_rate_hz": 200.0,
            "gpu_power_w": 22.0,
            "gpu_fan_rpm": 0,
        }
    )
    assert gb.gpu_thermo_icon is not None
    assert "N/D" not in gb._temp_badges["cpu"].text()
    assert "Carga" in gb._temp_badges["cpu"].text()
    assert "42°C" in gb._temp_badges["gpu"].text()

    gb.show()
    QApplication.processEvents()
    gb.switch_tab("perf")
    QApplication.processEvents()
    perf_vbar = gb.perf_scroll.verticalScrollBar()
    if perf_vbar.maximum() > 0:
        before_y = perf_vbar.value()
        gb.scroll_by_right_stick(0.0, 0.9)
        assert perf_vbar.value() > before_y

    games_dummy = [
        SimpleNamespace(title=f"Juego Largo Título Número {i}", playtime_label=f"{i}h", cover_path="")
        for i in range(10)
    ]
    gb.set_games(games_dummy)
    gb.switch_tab("games")
    QApplication.processEvents()
    g_hbar = gb.games_scroll.horizontalScrollBar()
    assert g_hbar.maximum() > 0
    before_x = g_hbar.value()
    gb.scroll_by_right_stick(0.9, 0.0)
    assert g_hbar.value() > before_x

    gb.update_media(MediaSnapshot(title="Track Test", artist="Artist", is_playing=True, source="ytm"), None, get_theme("oled_dynamic"))
    gb.close()
    QApplication.processEvents()
    print("[PASS] v4.3.1 Visual System & HUD: 6 temas ZIP, Ajustes, HUD Gamer 740x348, RS scroll, hotkeys y seguridad Updater")


def test_v432_otp_colors_and_http(tmp_dir: Path) -> None:
    import io as _io
    from app.http_client import HttpClientError, _read_bounded
    from app.icons import draw_icon_pixmap
    from app.services.media_service import MediaSnapshot, _generate_demo_artwork
    from app.themes import blend_high_contrast_icon_color, get_theme, parse_css_color
    from modules.otp_reader import extract_otp_code, is_allowed_otp_source

    # 1) parse_css_color y render de iconos sobre rgba(...) nunca negros
    c1 = parse_css_color("rgba(255, 255, 255, 178)")
    assert c1.isValid() and (c1.red(), c1.green(), c1.blue(), c1.alpha()) == (255, 255, 255, 178)
    c2 = parse_css_color("rgba(255, 255, 255, 0.5)")
    assert c2.isValid() and 126 <= c2.alpha() <= 129
    c3 = parse_css_color("rgb(10, 20, 30)")
    assert c3.isValid() and (c3.red(), c3.green(), c3.blue(), c3.alpha()) == (10, 20, 30, 255)
    c4 = parse_css_color("#C084FC")
    assert c4.isValid() and c4.name().upper() == "#C084FC"
    c5 = parse_css_color("not-a-color", "#123456")
    assert c5.isValid() and c5.name().upper() == "#123456"

    # Icono dibujado con rgba(...) blanco debe tener píxeles luminosos (no negro!)
    px_img = draw_icon_pixmap("gear", 16, "rgba(255, 255, 255, 178)").toImage()
    opaque_lum = []
    for y in range(px_img.height()):
        for x in range(px_img.width()):
            qc = px_img.pixelColor(x, y)
            if qc.alpha() > 80:
                opaque_lum.append((qc.red() + qc.green() + qc.blue()) / 3.0)
    assert opaque_lum and (sum(opaque_lum) / len(opaque_lum)) > 200.0, "Icono rgba blanco no debe salir negro"

    # Mezcla de alto contraste con color oscuro del álbum mantiene alta luminancia
    bright_hex = blend_high_contrast_icon_color("#EDF1F7", "#120820", mix=0.5, min_luma=0.72)
    bright_q = parse_css_color(bright_hex)
    assert (bright_q.red() + bright_q.green() + bright_q.blue()) / 3.0 > 180.0

    # 2) Extractor OTP reforzado para notificaciones reales de Windows
    assert extract_otp_code("Security", "Your login code is 482910") == "482910"
    assert extract_otp_code("Microsoft", "Your Microsoft single-use code is 819204") == "819204"
    assert extract_otp_code("Instagram", "482910 is your Instagram code. Don't share it.") == "482910"
    assert extract_otp_code("Verify", "Use 739104 to verify your account") == "739104"
    assert extract_otp_code("Verificar", "Usa 512839 para verificar tu identidad") == "512839"
    assert extract_otp_code("BBVA", "Tu NIP dinámico es 482910") == "482910"
    assert extract_otp_code("Google", "G-918273 is your Google verification code.") == "918273"
    assert extract_otp_code("Banco", "Cuenta terminada en 4512. Tu código de verificación es 839201") == "839201"
    assert extract_otp_code("Verificación", "Tu código es 482\u00a0910") == "482910"
    verbose = (
        "Notificación de seguridad de tu cuenta corporativa en línea — "
        "alguien solicitó iniciar sesión desde un nuevo navegador en Windows 11. "
        "Código temporal: 604821"
    )
    assert extract_otp_code("Aviso de seguridad", verbose) == "604821"

    # Falsos positivos rechazados
    assert extract_otp_code("Address", "Update your zip code 90210") is None
    assert extract_otp_code("Offer", "Use promo code 2026 today") is None
    assert extract_otp_code("Support", "Error code 4040 occurred") is None
    assert extract_otp_code("Compra", "Total $1,250.00 MXN aprobado") is None
    assert extract_otp_code("Envío", "Pedido #849201 en camino") is None
    assert extract_otp_code("Resumen", "Fecha 12/04/2026 estado de cuenta") is None
    assert extract_otp_code("Soporte", "Tel: 55123456 para aclaraciones") is None

    # Allowlist ampliada pero conservando bloqueos estrictos por defecto
    assert is_allowed_otp_source("Intel.Unison", "Intel Unison")
    assert is_allowed_otp_source("org.kde.kdeconnect", "KDE Connect")
    assert is_allowed_otp_source("Discord", "Discord")
    assert is_allowed_otp_source("Signal", "Signal")
    assert not is_allowed_otp_source("Steam.exe", "Steam")
    assert not is_allowed_otp_source("notepad.exe", "Notepad")

    # 3) _read_bounded en http_client.py
    class _FakeResp:
        def __init__(self, data: bytes) -> None:
            self._buf = _io.BytesIO(data)

        def read(self, n: int = -1) -> bytes:
            return self._buf.read(n)

    assert _read_bounded(_FakeResp(b"hello"), 10) == b"hello"
    exceeded = False
    try:
        _read_bounded(_FakeResp(b"0123456789X"), 10)
    except HttpClientError:
        exceeded = True
    assert exceeded is True

    # 4) Integración en IslandWindow: iconos barra superior luminosos, anti-clobber OTP, IMAP->listener y allow_any_app
    st = StorageManager(tmp_dir / "v432_otp_icons.db")
    island = IslandWindow(st)
    orig_connect = island.otp_reader.imap_watcher._connect_and_login
    try:
        # Iconos expandidos con tema oscuro + aura de álbum activa nunca negros
        island.set_theme("album_aura")
        island.media.inject_preview(
            MediaSnapshot(source="smtc", title="Night Track", artist="Artist", is_playing=True),
            _generate_demo_artwork(),
        )
        island.expand("home")
        QApplication.processEvents()
        for btn in (island.btn_settings, island.btn_minimal, island.btn_orb, island.btn_pin, island.btn_collapse, island.btn_notifs):
            img = btn.icon().pixmap(16, 16).toImage()
            lums = []
            for y in range(img.height()):
                for x in range(img.width()):
                    qc = img.pixelColor(x, y)
                    if qc.alpha() > 80:
                        lums.append((qc.red() + qc.green() + qc.blue()) / 3.0)
            assert lums and (sum(lums) / len(lums)) > 140.0, f"Icono {btn.toolTip()} demasiado oscuro"

        # Anti-clobber: notificación normal no reemplaza un toast OTP activo
        island.set_otp_reader_enabled(True)
        island.otp_reader.on_notification("YourPhone", "Enlace Móvil", "Seguridad", "Tu código es 551122")
        QApplication.processEvents()
        assert island._state == "toast" and island._toast_category == "otp"
        island.notifications.push_notification("Sistema", "Actualización menor", "Sin código", category="system", trigger_toast=True)
        QApplication.processEvents()
        assert island._state == "toast" and island._toast_category == "otp"
        assert "551122" in island._toast_title

        # allow_any_app permite apps fuera de allowlist solo si el usuario lo activa
        island.otp_reader.expire_and_wipe()
        assert island.otp_reader.on_notification("CustomBank.App", "MiBanco", "Token", "Tu código es 998877") is None
        island.set_otp_allow_any_app(True)
        assert island.otp_reader.on_notification("CustomBank.App", "MiBanco", "Token", "Tu código es 998877") == "998877"
        island.set_otp_allow_any_app(False)

        # IMAP auto-activa listener de notificaciones y fast_poll
        island.notifications.set_listener_enabled(False)
        island.notifications.set_fast_poll(False)
        island._otp_reader_enabled = False
        island.otp_reader.imap_watcher._connect_and_login = lambda *_a, **_k: (_ for _ in ()).throw(OSError("offline"))
        island.configure_otp_imap({
            "enabled": True,
            "provider": "gmail",
            "host": "imap.gmail.com",
            "port": 993,
            "email": "u@example.com",
            "password": "abcd efgh ijkl mnop",
        })
        assert island._otp_reader_enabled is True
        assert island.notifications.listener_enabled is True
        assert island.notifications._fast_poll is True
        island.clear_otp_imap_account()
    finally:
        island.otp_reader.imap_watcher._connect_and_login = orig_connect
        island.shutdown()
        island.close()
        QApplication.processEvents()
        st.close()

    # Verificar tema claro mantiene iconos oscuros legibles
    assert get_theme("minimal_snow").is_dark is False
    print("[PASS] v4.3.2 OTP Windows, parse_css_color, iconos expandidos luminosos y http max_bytes")


def test_v433_instant_otp_and_smooth_ui(tmp_dir: Path) -> None:
    import select as _select
    from PySide6.QtWidgets import QPushButton
    from app.icons import get_icon
    from app.services.lyrics_service import LyricLine
    from app.themes import get_theme
    from app.ui.motion import SlidingNavCapsule
    from app.ui.music_tab import MusicTab, SyncedLyricsWidget
    from modules.otp_reader import ImapOtpWatcher, OtpReader

    # 1) SyncedLyricsWidget no crashea con exponentes complejos (dist_norm > 1.0)
    lw = SyncedLyricsWidget()
    lw.resize(420, 260)
    lines = [LyricLine(time_ms=i * 2000, text=f"Verso de prueba número {i}") for i in range(30)]
    lw.set_lyrics(lines, "", "Sincronizada")
    lw.set_active_index(12)
    lw._scroll_y = 0.0
    lw.show()
    QApplication.processEvents()
    px = lw.grab()
    assert not px.isNull()
    lw.close()

    # 2) SlidingNavCapsule centra el punto blanco bajo el texto del botón (compensando icono)
    cap = SlidingNavCapsule()
    cap.set_indicator_style("dot")
    cap.resize(300, 32)
    btn_ico = QPushButton("Tareas", cap)
    btn_ico.setIcon(get_icon("todos", 13, "#FFFFFF"))
    btn_ico.setIconSize(btn_ico.iconSize())
    btn_ico.setGeometry(10, 0, 96, 28)
    dx_ico = cap._dot_x_for_button(btn_ico, QRectF(btn_ico.geometry()))
    assert dx_ico > btn_ico.geometry().center().x() + 2.0, "Dot con icono debe desplazarse hacia el centro del texto"

    btn_txt = QPushButton("Tareas", cap)
    btn_txt.setGeometry(10, 0, 96, 28)
    dx_txt = cap._dot_x_for_button(btn_txt, QRectF(btn_txt.geometry()))
    assert abs(dx_txt - QRectF(btn_txt.geometry()).center().x()) < 0.5

    # 3) ImapOtpWatcher: 128 KB body cap, vía rápida por asunto y wakeup socketpair < 50ms
    watcher = ImapOtpWatcher()
    assert watcher._MAX_BODY_BYTES >= 131072
    fetched_specs: list[str] = []
    emitted: list[tuple[str, str, str]] = []
    watcher.otp_email_arrived.connect(lambda l, s, b: emitted.append((l, s, b)))

    class _SubjectFastConn:
        def uid(self, cmd, *args):
            if cmd == "FETCH":
                spec = str(args[1])
                fetched_specs.append(spec)
                if "HEADER.FIELDS" in spec:
                    hdr = b"Subject: Tu codigo de verificacion es 612904\r\nContent-Type: text/plain; charset=utf-8\r\n"
                    return ("OK", [(b"20 (BODY[HEADER.FIELDS (...)] {70}", hdr)])
                raise AssertionError("No debe descargar BODY.PEEK[TEXT] si el asunto ya trae el OTP")
            return ("NO", [])

    watcher._process_single_uid(_SubjectFastConn(), 20, "imap.gmail.com")
    QApplication.processEvents()
    assert emitted and emitted[-1][1].endswith("612904")
    assert all("BODY.PEEK[TEXT]" not in s for s in fetched_specs)

    # Wakeup socketpair instantáneo
    watcher._enabled = True
    watcher._host = "imap.gmail.com"
    watcher._email = "u@example.com"
    watcher._password = "app-password-test"
    watcher._connected = True
    assert watcher.trigger_instant_check("unit_test") is True
    assert watcher._instant_check_requested is True
    if watcher._wake_r is not None:
        rdy, _, _ = _select.select([watcher._wake_r], [], [], 0.05)
        assert watcher._wake_r in rdy, "Socketpair debe despertar de inmediato (<50ms)"
    watcher.stop()

    # Puente Notificación truncada -> trigger_instant_check IMAP
    reader = OtpReader()
    called_bridge: list[str] = []
    reader.imap_watcher._connected = True
    reader.imap_watcher.trigger_instant_check = lambda reason="": (called_bridge.append(reason), True)[1]
    res = reader.on_notification(
        "Microsoft.OutlookForWindows_8wekyb3d8bbwe!Microsoft.OutlookforWindows",
        "Outlook",
        "Portal Universidad",
        "Estimado alumno, recibimos una solicitud de inicio de sesión...",
    )
    assert res is None
    assert called_bridge == ["notif_bridge"]
    assert "IMAP al instante" in reader.get_diagnostic_snapshot()["outcome"]
    reader.shutdown()

    # 4) IslandWindow expand usa snapshot offscreen y oculta _pill_clip_host durante morph
    st = StorageManager(tmp_dir / "v433_smooth.db")
    island = IslandWindow(st)
    island.show()
    QApplication.processEvents()
    try:
        island.expand("home")
        assert island._expand_snapshot is not None and not island._expand_snapshot.isNull()
        assert not island._pill_clip_host.isVisible(), "No debe mostrar _pill_clip_host real durante el morph"
        _wait_morph(island)
        assert island._expand_snapshot is None
        assert island._pill_clip_host.isVisible()
        assert island._hub_container.graphicsEffect() is None
    finally:
        island.shutdown()
        island.close()
        QApplication.processEvents()
        st.close()

    # 5) MusicTab: sin cascada QSS unscoped que borre botones AccentBtn
    mt = MusicTab(
        on_play_pause=lambda: None,
        on_prev=lambda: None,
        on_next=lambda: None,
        on_seek=lambda _ms: None,
        on_volume_action=lambda _a: None,
        on_offset_delta=lambda _d: None,
        on_import_lrc=lambda _p: None,
        on_dialog_state=lambda _f: None,
        on_toggle_lyrics=lambda _v: None,
    )
    assert mt.styleSheet() == ""
    assert mt.hero.styleSheet() == ""
    mt.apply_theme(get_theme("album_aura"))
    mt.close()
    print("[PASS] v4.3.3 OTP instantáneo (puente notif->IMAP), lyrics sin crash, dot centrado y morph fluido")


def test_p0_reliability_security_and_otp_bank_filter(tmp_dir: Path) -> None:
    """Pruebas de regresión P0-A/B/C/D y filtro OTP contra comprobantes bancarios."""
    import io
    import subprocess
    import threading
    import time
    import urllib.error
    import urllib.request
    import zipfile
    from unittest import mock

    from app import http_client as hc
    from app.services import updater_service as upd_mod
    from app.services.audio_meter_service import AudioMeterService
    from app.services.converter_service import SmartConverterService
    from app.services.gemini_service import GeminiService
    from app.services.lyrics_service import LyricsService
    from app.services.notification_service import NotificationService
    from app.services.weather_service import WeatherService
    from modules.gamepad_monitor import _GenericHidDevice
    from modules.otp_reader import OtpReader, diagnose_otp_extraction, extract_otp_code

    # --- P0-A: Idempotencia de Storage, IslandWindow, _GenericHidDevice y COM balanceado ---
    st_id = StorageManager(tmp_dir / "p0_idempotent.db")
    assert st_id.is_closed is False
    st_id.close()
    assert st_id.is_closed is True
    st_id.close()  # idempotente
    assert st_id.is_closed is True

    st_win = StorageManager(tmp_dir / "p0_win.db")
    island = IslandWindow(st_win)
    island.show()
    QApplication.processEvents()
    try:
        island.shutdown()
        assert island._shutdown_done is True
        island.shutdown()  # segunda llamada idempotente
        for attr in (
            "_toast_timer",
            "_hover_timer",
            "_drag_hover_timer",
            "_collapse_timer",
            "_hud_timer",
        ):
            t = getattr(island, attr, None)
            if t is not None:
                assert not t.isActive(), f"Timer {attr} sigue activo tras shutdown()"
        assert island.test_otp_imap_connection("gmail", "imap.gmail.com", 993, "a@b.com", "") == (
            False,
            "Almacenamiento cerrado",
        )
    finally:
        island.close()
        QApplication.processEvents()
        st_win.close()

    # _GenericHidDevice no debe lanzar AttributeError en set_vibration()/close()
    gen = object.__new__(_GenericHidDevice)
    gen._h_dev = 0
    gen._h_event = 0
    gen._read_pending = False
    gen.disconnected = False
    assert gen.set_vibration(100, 100) is False
    gen.close()
    assert gen.disconnected is True

    # AudioMeterService: CoInitializeEx HRESULT=0/1 -> CoUninitialize, 0x80010106 -> no CoUninitialize
    import ctypes as _ctypes

    for hr, expect_uninit in ((0, True), (1, True), (0x80010106, False)):
        am = AudioMeterService()
        uninit_calls: list[int] = []
        fake_ole = mock.Mock()
        fake_ole.CoInitializeEx.return_value = hr
        fake_ole.CoUninitialize.side_effect = lambda _calls=uninit_calls: _calls.append(1)
        with mock.patch.object(_ctypes.windll, "ole32", fake_ole):
            am._ensure_com()
            assert am._com_inited is True
            assert am._com_should_uninit is expect_uninit
            am.shutdown()
        assert (len(uninit_calls) == 1) is expect_uninit

    # --- P0-B: Hilos, generaciones anti-carrera y shutdown en servicios ---
    st_svc = StorageManager(tmp_dir / "p0_svc.db")
    try:
        # WeatherService: respuesta de generación obsoleta no debe sobrescribir weather_city
        ws = WeatherService(st_svc)
        ws._refresh_gen = 2
        with mock.patch.object(
            ws,
            "_detect_city_by_ip",
            return_value={"name": "Vieja", "region": "X", "latitude": 19.4, "longitude": -99.1},
        ):
            ws._refresh_worker(req_gen=1)
        assert st_svc.get_setting("weather_city") is None
        ws.shutdown()
        assert ws._stop_event.is_set()

        ls = LyricsService(st_svc)
        ls.shutdown()
        assert ls._stop_event.is_set()

        cs = SmartConverterService(st_svc)
        cs.shutdown()
        assert cs._stop_event.is_set()

        gs = GeminiService(st_svc)
        old_gen = gs._generation_id
        gs.shutdown()
        assert gs._stop_event.is_set()
        assert gs._generation_id > old_gen

        ns = NotificationService(st_svc)
        ns.recheck_listener()
        ns.shutdown()
        assert ns._shutting_down is True

        reader = OtpReader()
        reader._paste_timer.start(5000)
        reader._wipe_after_paste_timer.start(5000)
        reader.shutdown()
        assert not reader._paste_timer.isActive()
        assert not reader._wipe_after_paste_timer.isActive()
    finally:
        st_svc.close()

    # --- P0-C: Cliente HTTP (límites de error, URL, Content-Length, redirecciones, SSE, JSON) ---
    # Rechazar esquemas no HTTP
    for bad_url in ("file:///etc/passwd", "ftp://example.com/a", "javascript:alert(1)"):
        try:
            hc._validate_http_url(bad_url)
            raise AssertionError(f"Debió rechazar URL insegura: {bad_url}")
        except hc.HttpClientError:
            pass

    # HTTPError > 64 KB se trunca y se llama exc.close()
    big_err_bytes = b"E" * (hc.DEFAULT_MAX_ERROR_BYTES + 4096)
    closed_flag = {"closed": False}

    class _FakeErrResp(io.BytesIO):
        def close(self) -> None:
            closed_flag["closed"] = True
            super().close()

    err_exc = urllib.error.HTTPError(
        "https://example.com/api", 500, "Server Error", hdrs={}, fp=_FakeErrResp(big_err_bytes)
    )
    err_text = hc._read_error_body(err_exc)
    assert len(err_text) <= hc.DEFAULT_MAX_ERROR_BYTES
    assert closed_flag["closed"] is True

    # Content-Length pre-check excedido
    class _FakeHugeResp:
        status = 200
        headers = {"Content-Length": str(2 * 1024 * 1024)}

        def read(self, _n: int = -1) -> bytes:
            return b""

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

    with mock.patch.object(hc.urllib.request, "urlopen", return_value=_FakeHugeResp()):
        try:
            hc.http_get_bytes("https://example.com/huge", max_bytes=1024)
            raise AssertionError("Debió rechazar Content-Length > max_bytes")
        except hc.HttpClientError:
            pass

    # Chunked _read_bounded excedido sin Content-Length
    class _FakeChunkResp:
        headers = {}

        def __init__(self) -> None:
            self._left = 4096

        def read(self, n: int = -1) -> bytes:
            if self._left <= 0:
                return b""
            take = min(self._left, 512 if n < 0 else n)
            self._left -= take
            return b"x" * take

    try:
        hc._read_bounded(_FakeChunkResp(), 1024)
        raise AssertionError("Debió rechazar stream mayor a max_bytes")
    except hc.HttpClientError:
        pass

    # JSON malformado -> HttpClientError
    try:
        hc._decode_json_body(200, b"{not-json")
        raise AssertionError("Debió lanzar HttpClientError por JSON malformado")
    except hc.HttpClientError:
        pass

    # _SafeRedirectHandler elimina headers sensibles al cambiar de origen
    handler = hc._SafeRedirectHandler(max_redirects=2)
    req_orig = urllib.request.Request(
        "https://api.origin.example/v1/test",
        headers={
            "Authorization": "Bearer secret",
            "X-Goog-Api-Key": "key123",
            "Cookie": "sid=abc",
            "User-Agent": "AilandTest",
        },
    )
    red_req = handler.redirect_request(
        req_orig, None, 302, "Found", {}, "https://other.example/dest"
    )
    hdrs_low = {k.lower() for k in red_req.headers}
    assert "authorization" not in hdrs_low
    assert "x-goog-api-key" not in hdrs_low
    assert "cookie" not in hdrs_low
    assert "user-agent" in hdrs_low

    # SSE: rechazar text/html, respetar max_line_bytes, max_total_bytes y should_stop
    class _FakeSseResp:
        status = 200

        def __init__(self, lines: list[bytes], content_type: str = "text/event-stream") -> None:
            self._lines = list(lines)
            self.headers = {"Content-Type": content_type}

        def readline(self, size: int = -1) -> bytes:
            if not self._lines:
                return b""
            ln = self._lines.pop(0)
            if size >= 0 and len(ln) > size:
                return ln[:size]
            return ln

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

    with mock.patch.object(
        hc.urllib.request, "urlopen", return_value=_FakeSseResp([b"<html>nope</html>\n"], "text/html")
    ):
        try:
            list(hc.http_post_sse("https://example.com/sse", {}))
            raise AssertionError("Debió rechazar Content-Type text/html en SSE")
        except hc.HttpClientError:
            pass

    with mock.patch.object(
        hc.urllib.request, "urlopen", return_value=_FakeSseResp([b"data: " + b"A" * 1200 + b"\n"])
    ):
        try:
            list(hc.http_post_sse("https://example.com/sse", {}, max_line_bytes=1024))
            raise AssertionError("Debió rechazar línea SSE > max_line_bytes")
        except hc.HttpClientError:
            pass

    with mock.patch.object(
        hc.urllib.request,
        "urlopen",
        return_value=_FakeSseResp([b"data: " + b"B" * 600 + b"\n", b"data: " + b"C" * 600 + b"\n"]),
    ):
        try:
            list(hc.http_post_sse("https://example.com/sse", {}, max_line_bytes=1024, max_total_bytes=1024))
            raise AssertionError("Debió rechazar stream SSE > max_total_bytes")
        except hc.HttpClientError:
            pass

    with mock.patch.object(
        hc.urllib.request,
        "urlopen",
        return_value=_FakeSseResp([b"data: one\n", b"data: two\n"]),
    ):
        got = list(hc.http_post_sse("https://example.com/sse", {}, should_stop=lambda: True))
        assert got == []

    # --- P0-D: Validación de URLs, tamaño de descarga, ZIP endurecido, PE y rollback PS1 ---
    assert not upd_mod._validate_github_https_url(
        "https://github.com/otheruser/evilrepo/releases/download/v1/A.zip"
    ), "Debió rechazar repo no autorizado en github.com"
    assert not upd_mod._validate_github_https_url(
        "https://evil.example.com/Ailand-Windows.zip"
    ), "Debió rechazar host no confiable"
    assert upd_mod._validate_github_https_url(
        f"https://github.com/{upd_mod.GITHUB_REPO}/releases/download/v9/Ailand-Windows.zip"
    ), "Debió aceptar URL oficial del repositorio"

    # Validación ZIP: bomba de compresión, path traversal, CON.txt, symlink, encriptado, sin Ailand.exe
    bad_zip_cases: list[tuple[str, bytes]] = []

    def _make_zip(builder) -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            builder(zf)
        return buf.getvalue()

    bad_zip_cases.append(
        ("traversal", _make_zip(lambda zf: zf.writestr("../evil.exe", b"x")))
    )
    bad_zip_cases.append(
        ("reserved_con", _make_zip(lambda zf: (zf.writestr("Ailand.exe", b"MZ"), zf.writestr("CON.txt", b"x"))))
    )
    bad_zip_cases.append(
        ("missing_exe", _make_zip(lambda zf: zf.writestr("readme.txt", b"hi")))
    )

    def _add_symlink(zf: zipfile.ZipFile) -> None:
        zf.writestr("Ailand.exe", b"MZ")
        zi = zipfile.ZipInfo("link")
        zi.create_system = 3
        zi.external_attr = (0o120777 << 16)
        zf.writestr(zi, "target")

    bad_zip_cases.append(("symlink", _make_zip(_add_symlink)))

    def _make_encrypted_zip_bytes() -> bytes:
        # zipfile.writestr() limpia flag_bits & 0x1; marcamos el bit cifrado en cabeceras realistas.
        raw = bytearray(
            _make_zip(lambda zf: (zf.writestr("Ailand.exe", b"MZ"), zf.writestr("enc.txt", b"secret")))
        )
        # Central directory (PK\x01\x02): general-purpose bit flag en offset +8
        cd_pos = raw.find(b"PK\x01\x02", raw.find(b"enc.txt"))
        if cd_pos < 0:
            cd_pos = raw.find(b"PK\x01\x02")
        raw[cd_pos + 8] |= 0x01
        return bytes(raw)

    bad_zip_cases.append(("encrypted", _make_encrypted_zip_bytes()))

    # Alta relación de compresión (> 100x para >= 1 MiB)
    bad_zip_cases.append(
        ("zip_bomb_ratio", _make_zip(lambda zf: zf.writestr("Ailand.exe", b"0" * (2 * 1024 * 1024))))
    )

    for label, payload in bad_zip_cases:
        zp = tmp_dir / f"bad_{label}.zip"
        zp.write_bytes(payload)
        ok_zip, reason_zip = upd_mod._validate_zip_archive_safe(zp, require_ailand_exe=True)
        assert not ok_zip, f"ZIP malicioso no rechazado ({label}): {reason_zip}"

    # Límite de entradas (usando max_entries=2 explícito)
    zp_many = tmp_dir / "many.zip"
    zp_many.write_bytes(
        _make_zip(lambda zf: [zf.writestr("Ailand.exe", b"MZ"), zf.writestr("a.txt", b"1"), zf.writestr("b.txt", b"2")])
    )
    ok_many, _ = upd_mod._validate_zip_archive_safe(zp_many, max_entries=2, require_ailand_exe=True)
    assert not ok_many, "Debió rechazar ZIP con más de max_entries"

    # Comprobar el release real si existe en el repo (solo lectura)
    real_zip = Path(__file__).resolve().parent.parent / "release" / "Ailand-Windows.zip"
    if real_zip.exists():
        ok_real, reason_real = upd_mod._validate_zip_archive_safe(real_zip, require_ailand_exe=True)
        assert ok_real, f"ZIP real falló validación: {reason_real}"

    # _download_worker: rechaza Content-Length excesivo sin dejar archivo final
    us = upd_mod.UpdaterService()
    try:
        errs: list[str] = []
        us.download_failed.connect(errs.append)
        dl_url = f"https://github.com/{upd_mod.GITHUB_REPO}/releases/download/v9/Ailand-Windows.zip"
        sha_url = f"{dl_url}.sha256"

        class _FakeOversizeDownload:
            status = 200
            headers = {"Content-Length": str(upd_mod.MAX_UPDATE_DOWNLOAD_BYTES + 1024)}

            def geturl(self) -> str:
                return dl_url

            def read(self, _n: int = -1) -> bytes:
                return b""

            def __enter__(self):
                return self

            def __exit__(self, *_a):
                return False

        dl_dir = tmp_dir / "dl_test"
        dl_dir.mkdir(exist_ok=True)
        upd_info = upd_mod.UpdateInfo(
            version="9.9.9",
            tag_name="v9.9.9",
            release_notes="",
            asset_name="Ailand-Windows.zip",
            download_url=dl_url,
            sha256_url=sha_url,
        )
        with (
            mock.patch.object(upd_mod, "UPDATES_DIR", dl_dir),
            mock.patch.object(upd_mod.urllib.request, "urlopen", return_value=_FakeOversizeDownload()),
        ):
            us._download_worker(upd_info)
        assert not (dl_dir / "update_9.9.9_Ailand-Windows.zip").exists()
        assert len(errs) >= 1
    finally:
        us.shutdown()

    # _verify_pe_and_authenticode rechaza binario sin cabecera MZ
    bad_exe = tmp_dir / "not_pe.exe"
    bad_exe.write_bytes(b"not-a-real-pe-executable")
    ok_pe, _ = upd_mod._verify_pe_and_authenticode(bad_exe)
    assert not ok_pe, "Debió rechazar EXE sin cabecera MZ"

    # Ejecución aislada del script PS1 de actualización ZIP (éxito y rollback) con relaunch=False
    app_ok = tmp_dir / "ps_app_ok"
    app_ok.mkdir()
    (app_ok / "Ailand.exe").write_bytes(b"OLD_EXE")
    (app_ok / "keep.txt").write_text("old", encoding="utf-8")
    upd_ok_dir = tmp_dir / "ps_upd_ok"
    upd_ok_dir.mkdir()
    upd_zip = upd_ok_dir / "ps_update.zip"
    upd_zip.write_bytes(
        _make_zip(lambda zf: (zf.writestr("Ailand.exe", b"NEW_EXE"), zf.writestr("new_file.txt", "ok")))
    )
    ps_ok = upd_ok_dir / "run_ok.ps1"
    ps_ok.write_text(
        upd_mod._build_zip_update_ps_script(
            999999999, upd_zip, app_ok / "Ailand.exe", upd_ok_dir, relaunch=False
        ),
        encoding="utf-8-sig",
    )
    r_ok = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps_ok)],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert r_ok.returncode == 0, f"PS1 update ok falló: {r_ok.stderr} {r_ok.stdout}"
    assert (app_ok / "Ailand.exe").read_bytes() == b"NEW_EXE"
    assert (app_ok / "new_file.txt").read_text(encoding="utf-8") == "ok"

    # Rollback: ZIP corrupto / fallo al extraer no debe destruir la instalación existente
    app_rb = tmp_dir / "ps_app_rb"
    app_rb.mkdir()
    (app_rb / "Ailand.exe").write_bytes(b"GOOD_EXE")
    upd_rb_dir = tmp_dir / "ps_upd_rb"
    upd_rb_dir.mkdir()
    bad_upd_zip = upd_rb_dir / "ps_bad.zip"
    bad_upd_zip.write_bytes(b"corrupt-zip-data")
    ps_rb = upd_rb_dir / "run_rb.ps1"
    ps_rb.write_text(
        upd_mod._build_zip_update_ps_script(
            999999999, bad_upd_zip, app_rb / "Ailand.exe", upd_rb_dir, relaunch=False
        ),
        encoding="utf-8-sig",
    )
    r_rb = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps_rb)],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert r_rb.returncode != 0, "PS1 de rollback debió reportar error ante ZIP corrupto"
    assert (app_rb / "Ailand.exe").read_bytes() == b"GOOD_EXE"

    # --- Filtro OTP: rechazar comprobantes bancarios/transferencias, conservar OTP reales ---
    fp_cases = [
        (
            "Transferencia realizada",
            "BBVA — Folio de operación: 839201. Número de autorización: 482910. "
            "Referencia numérica: 1234567. Cuenta destino ****4829. "
            "Clave de rastreo: 20261222-482910-BBVA. Por tu seguridad conserva este comprobante.",
        ),
        (
            "Aviso de transferencia",
            "Recibiste una transferencia de $2,500.00 MXN • Confirmación de movimiento 918273",
        ),
        (
            "Wire transfer completed",
            "Confirmation number: 739104 • Transaction ID: 551122 • Ending in ****4829",
        ),
    ]
    for title, body in fp_cases:
        code, reason = diagnose_otp_extraction(title, body)
        assert code is None, f"Falso positivo OTP detectado ({code}) en '{title}': {reason}"

    tp_cases = [
        (
            "BBVA",
            "Para autorizar tu transferencia, tu código de verificación es 482910. Válido por 5 minutos.",
            "482910",
        ),
        (
            "Banco",
            "Cuenta terminada en 4512. Tu código de verificación es 839201.",
            "839201",
        ),
    ]
    for title, body, expected in tp_cases:
        got_code = extract_otp_code(title, body)
        assert got_code == expected, f"OTP real perdido en '{title}': esperado {expected}, obtenido {got_code}"

    # Limpieza de posibles hilos en background creados por pruebas
    time.sleep(0.05)
    assert threading.active_count() >= 1
    print("[PASS] P0-A/B/C/D (lifecycle, concurrencia, HTTP, updater/ZIP/rollback) y filtro OTP bancario")


def test_p1_architecture_storage_and_versioning(tmp_dir: Path) -> None:
    """Pruebas de regresión P1: versionado centralizado, StorageManager transaccional, GamerHub y IslandWindow."""
    import sqlite3
    import subprocess
    from unittest import mock

    import app as app_pkg
    from app import config as cfg_mod
    from app import version as ver_mod
    from app.ui.game_bar_widget import GamerHubWidget
    from build_scripts.sync_version import check_version_consistency

    # --- P1-D: Fuente única de versión y verificación CLI ---
    root_dir = Path(__file__).resolve().parent.parent
    assert app_pkg.__version__ == cfg_mod.APP_VERSION == ver_mod.APP_VERSION
    assert check_version_consistency(root_dir) == [], f"Inconsistencia de versión: {check_version_consistency(root_dir)}"
    r_ver = subprocess.run(
        [sys.executable, str(root_dir / "build_scripts" / "sync_version.py"), "--check"],
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert r_ver.returncode == 0, f"sync_version.py --check falló: {r_ver.stderr} {r_ver.stdout}"

    # --- P1-C: StorageManager (PRAGMAs, integridad, rollback, unlink diferido, LIKE literal, post-cierre) ---
    st = StorageManager(tmp_dir / "p1_storage.db")
    try:
        busy = int(st._conn.execute("PRAGMA busy_timeout;").fetchone()[0])
        user_ver = int(st._conn.execute("PRAGMA user_version;").fetchone()[0])
        assert busy >= 5000, f"busy_timeout inesperado: {busy}"
        assert user_ver >= 1, f"user_version inesperado: {user_ver}"
        assert st.check_integrity() == (True, "ok")

        # Rollback atómico en replace_events_for_source ante evento inválido
        st.replace_events_for_source(
            "ics",
            [
                {"title": "Reunión 1", "start_iso": "2026-12-22T10:00:00+00:00", "end_iso": "2026-12-22T11:00:00+00:00"},
                {"title": "Reunión 2", "start_iso": "2026-12-22T12:00:00+00:00", "end_iso": "2026-12-22T13:00:00+00:00"},
            ],
        )
        assert len(st.list_events()) == 2
        try:
            st.replace_events_for_source("ics", [{"title": "Evento roto"}])
            raise AssertionError("replace_events_for_source debió fallar sin start_iso")
        except KeyError:
            pass
        assert len(st.list_events()) == 2, "El rollback atómico debió preservar los 2 eventos previos"

        # Borrado diferido de imágenes: no borrar si la transacción falla; sí borrar tras commit
        img_file = tmp_dir / "clip_p1.png"
        img_file.write_bytes(b"PNGDATA")
        cid = st.upsert_clipboard_item("image", "hash_p1_img", image_path=str(img_file), width=10, height=10)
        assert img_file.exists()
        with mock.patch("app.storage._safe_unlink_paths") as m_unlink:
            try:
                with st._transaction():
                    raise RuntimeError("Fallo simulado antes de commit")
            except RuntimeError:
                pass
            assert m_unlink.call_count == 0
            assert img_file.exists()
        st.delete_clipboard_item(cid)
        assert not img_file.exists(), "La imagen debió eliminarse tras commit de delete_clipboard_item"

        # Búsqueda LIKE literal con '%' y '_'
        st.upsert_clipboard_item("text", "h_pct_1", content_text="100% real")
        st.upsert_clipboard_item("text", "h_pct_2", content_text="1000 real")
        st.upsert_clipboard_item("text", "h_und_1", content_text="clave_uno")
        st.upsert_clipboard_item("text", "h_und_2", content_text="clavexuno")
        pct_hits = [r["content_text"] for r in st.list_clipboard_items(search="100%")]
        und_hits = [r["content_text"] for r in st.list_clipboard_items(search="clave_uno")]
        assert pct_hits == ["100% real"], f"LIKE no escapó '%': {pct_hits}"
        assert und_hits == ["clave_uno"], f"LIKE no escapó '_': {und_hits}"

        # get_weather_cache resistente a JSON válido pero no-dict
        with st._transaction():
            st._conn.execute(
                "INSERT INTO weather_cache(cache_key, payload_json, updated_at) VALUES (?, ?, ?)",
                ("bad_list", "[1,2,3]", "2026-12-22T12:00:00+00:00"),
            )
        assert st.get_weather_cache("bad_list") is None
    finally:
        st.close()

    # Post-cierre controlado + segunda llamada close() idempotente
    st.close()
    try:
        st.get_setting("x")
        raise AssertionError("get_setting() tras close() debió lanzar ProgrammingError")
    except sqlite3.ProgrammingError:
        pass

    # --- P1-B: Cache de estilos/iconos en GamerHubWidget ---
    gb = GamerHubWidget(
        on_select_profile=lambda _p: None,
        on_open_playnite=lambda: None,
        on_close=lambda: None,
    )
    sample_metrics = {
        "cpu_usage_percent": 32.0,
        "cpu_temp_c": 58.0,
        "gpu_usage_percent": 61.0,
        "gpu_temp_c": 66.0,
        "gpu_hotspot_temp_c": 74.0,
        "vram_percent": 45.0,
        "vram_used_mb": 3600.0,
        "vram_total_mb": 8192.0,
        "ram_percent": 50.0,
        "ram_used_mb": 8192.0,
        "ram_total_mb": 16384.0,
        "gpu_fan_rpm": 1200,
        "gpu_clock_mhz": 2100,
        "gpu_power_w": 110.0,
        "fps": 120.0,
        "refresh_rate_hz": 144.0,
        "gpu_name": "TestGPU",
    }
    gb.update_metrics(sample_metrics)
    gb._refresh_focus_styles()

    bar_widget = gb._metric_rows["gpu"][1]
    card_widget = gb._temp_cards["gpu"]
    tab_btn = gb._tab_buttons["perf"]
    style_calls = {"bar": 0, "card": 0, "tab": 0}
    orig_bar_ss = bar_widget.setStyleSheet
    orig_card_ss = card_widget.setStyleSheet
    orig_tab_ss = tab_btn.setStyleSheet
    bar_widget.setStyleSheet = lambda q: (style_calls.__setitem__("bar", style_calls["bar"] + 1), orig_bar_ss(q))[1]
    card_widget.setStyleSheet = lambda q: (style_calls.__setitem__("card", style_calls["card"] + 1), orig_card_ss(q))[1]
    tab_btn.setStyleSheet = lambda q: (style_calls.__setitem__("tab", style_calls["tab"] + 1), orig_tab_ss(q))[1]

    gb.update_metrics(sample_metrics)
    gb._refresh_focus_styles()
    assert style_calls["bar"] == 0, f"setStyleSheet redundante en barra GPU: {style_calls['bar']}"
    assert style_calls["card"] == 0, f"setStyleSheet redundante en tarjeta térmica GPU: {style_calls['card']}"
    assert style_calls["tab"] == 0, f"setStyleSheet redundante en tab button: {style_calls['tab']}"

    # Al cambiar GPU a estado crítico (>= 95%), sí debe actualizar el estilo
    crit_metrics = dict(sample_metrics, gpu_usage_percent=97.0, gpu_temp_c=88.0)
    gb.update_metrics(crit_metrics)
    assert style_calls["bar"] == 1, "El cambio de GPU a crítico debió actualizar el estilo de la barra"
    gb.close()

    # --- P1-B/P1-A: SettingsTab (Integraciones dividida) + transiciones/banners en IslandWindow ---
    st_ui = StorageManager(tmp_dir / "p1_ui.db")
    island = IslandWindow(st_ui)
    island.show()
    QApplication.processEvents()
    try:
        sw = island.open_settings_window(open_integrations=True)
        QApplication.processEvents()
        stab = sw.settings_tab
        for attr in (
            "gemini_disabled_banner",
            "key_in",
            "_notif_listener_sw",
            "_otp_reader_sw",
            "_otp_any_app_sw",
            "otp_hotkey_combo",
            "imap_provider_combo",
            "imap_host_in",
            "imap_port_in",
            "imap_email_in",
            "imap_pass_in",
            "btn_imap_test",
            "btn_imap_save",
            "btn_imap_clear",
            "diag_perm_lbl",
            "btn_recheck_notif",
            "btn_test_otp_demo",
        ):
            assert hasattr(stab, attr), f"Falta atributo esperado en SettingsTab: {attr}"
        sw.close()
        QApplication.processEvents()

        island.expand("home")
        _wait_morph(island)
        island.show_toast("Aviso 1", "Sub 1", duration_ms=1500)
        assert island._toast_banner.isVisible()
        assert island._toast_banner_timer.isActive()
        island.show_toast("Aviso 2", "Sub 2", duration_ms=1500)
        assert "Aviso 2" in island._toast_banner.text()
        assert island._toast_banner_timer.isActive()

        island.open_game_bar()
        _wait_morph(island)
        assert island._state == "game_bar"
        island.collapse()
        _wait_morph(island)
        assert island._state == "compact"
    finally:
        island.shutdown()
        assert not island._toast_banner_timer.isActive()
        island.close()
        QApplication.processEvents()
        st_ui.close()

    print("[PASS] P1-A/B/C/D (versionado centralizado, StorageManager transaccional, cache QSS GamerHub, SettingsTab e IslandWindow)")


def main() -> int:
    os.environ["AILAND_NO_AUTO_UPDATE"] = "1"
    ensure_directories()
    qInstallMessageHandler(_qt_handler)
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    _qt_app = QApplication(sys.argv)

    from tests._qt_helpers import isolated_live_monitors

    with tempfile.TemporaryDirectory() as td:
        tmp_dir = Path(td)
        log_path = tmp_dir / "verify_app.log"
        root_logger = logging.getLogger()
        root_logger.setLevel(logging.INFO)
        temp_handler = logging.FileHandler(log_path, encoding="utf-8")
        temp_handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s"))
        root_logger.addHandler(temp_handler)
        try:
            with isolated_live_monitors():
                test_spring_motion_curves()
                test_storage_concurrency(tmp_dir)
                test_media_norm_converter_and_services(tmp_dir)
                test_album_aura_and_lyrics()
                test_clipboard_and_pomo(tmp_dir)
                test_shelf_ocr_gemini_telemetry(tmp_dir)
                gc.collect()
                test_ui_v3_features_and_snapshots(tmp_dir)
                gc.collect()
                test_gaming_integration_and_fluidity(tmp_dir)
                gc.collect()
                test_v32_toasts_mascot_borderless_updater(tmp_dir)
                gc.collect()
                test_v34_features(tmp_dir)
                gc.collect()
                test_v341_fixes(tmp_dir)
                gc.collect()
                test_v35_final_touches(tmp_dir)
                gc.collect()
                test_fase0_music_pill_and_resize(tmp_dir)
                gc.collect()
                test_fase1_generic_display_profiles(tmp_dir)
                gc.collect()
                test_fase3_unrestricted_and_onboarding(tmp_dir)
                gc.collect()
                test_fase4_security_and_privacy(tmp_dir)
                gc.collect()
                test_otp_fase1_imap_idle(tmp_dir)
                gc.collect()
                test_otp_fase2_delivery_and_hotkey(tmp_dir)
                gc.collect()
                test_otp_fase3_diagnostics_dedup_and_extractor(tmp_dir)
                gc.collect()
                test_fase4_mascot_idle_and_readme(tmp_dir)
                gc.collect()
                test_v431_visual_system_and_hud(tmp_dir)
                gc.collect()
                test_v432_otp_colors_and_http(tmp_dir)
                gc.collect()
                test_v433_instant_otp_and_smooth_ui(tmp_dir)
                gc.collect()
                test_p0_reliability_security_and_otp_bank_filter(tmp_dir)
                gc.collect()
                test_p1_architecture_storage_and_versioning(tmp_dir)
        finally:
            root_logger.removeHandler(temp_handler)
            temp_handler.close()

    if qt_warnings:
        print("QT_WARNINGS_DETECTED:")
        for w in qt_warnings:
            print(" ", w)
        return 1

    print("ALL_TESTS_PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
