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
from datetime import datetime, timedelta
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from PySide6.QtCore import QMimeData, QPointF, QRectF, Qt, QUrl, QVariantAnimation, qInstallMessageHandler
from PySide6.QtGui import QColor, QCursor, QDragEnterEvent, QDragLeaveEvent, QDragMoveEvent, QDropEvent, QEnterEvent, QFont, QGuiApplication, QImage, QLinearGradient, QPainter, QPixmap, QWheelEvent
from PySide6.QtWidgets import QApplication

from app.config import LOG_FILE, MAX_CLIPBOARD_TEXT_CHARS, QA_SNAPSHOTS_DIR, ensure_directories
from app.glass import extract_album_palette_and_wash, make_blurred_backdrop
from app.http_client import _build_url
from app.services.audio_meter_service import AudioMeterService
from app.services.clipboard_service import ClipboardService
from app.services.converter_service import SmartConverterService
from app.services.gemini_service import GeminiService, build_gemini_payload
from app.services.lyrics_service import LyricsService, parse_lrc
from app.services.media_service import MediaSnapshot, _generate_demo_artwork, normalize_media_app_name
from app.services.notification_service import NotificationService
from app.services.outlook_service import OutlookCalendarService, extract_meeting_url, parse_ics_bytes
from app.services.pomodoro_service import PomodoroService
from app.services.shelf_ocr_service import ShelfOcrService, recognize_text_offline
from app.services.system_monitor import is_heavy_game_exe, is_startup_enabled
from app.services.telemetry_service import ProcessTelemetry
from app.storage import StorageManager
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

    # 4) SystemMonitor helpers & Meeting URL extractor
    assert isinstance(is_startup_enabled(), bool)
    assert is_heavy_game_exe("VALORANT-Win64-Shipping.exe")
    assert is_heavy_game_exe("cs2.exe")
    assert not is_heavy_game_exe("chrome.exe")

    ev = {"location": "Teams", "description": "Únete: https://teams.microsoft.com/l/meetup-join/abc123"}
    assert extract_meeting_url(ev).startswith("https://teams.microsoft.com/")
    assert extract_meeting_url({"location": "Sala 2", "description": "Presencial"}) == ""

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


def test_outlook_and_clipboard_pomo(tmp_dir: Path) -> None:
    today = datetime.now().strftime("%Y%m%d")
    ics_sample = f"""BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Test//Ailand//ES
BEGIN:VEVENT
UID:evt-rec-1@ailand
DTSTART:{today}T100000
DTEND:{today}T110000
SUMMARY:Daily Standup Outlook
LOCATION:https://teams.microsoft.com/l/meetup-join/daily
RRULE:FREQ=DAILY;COUNT=3
END:VEVENT
END:VCALENDAR
""".encode("utf-8")
    events = parse_ics_bytes(ics_sample, days_back=1, days_ahead=10)
    assert len(events) >= 2

    st = StorageManager(db_path=tmp_dir / "cp.db")
    outlook = OutlookCalendarService(st)
    ics_path = tmp_dir / "sample.ics"
    ics_path.write_bytes(ics_sample)
    assert outlook.import_ics_file(str(ics_path)) >= 2
    month_evs = outlook.get_events_for_month(datetime.now().year, datetime.now().month)
    assert len(month_evs) >= 1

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
    for idx_c, col_hex in enumerate(("#EF4444", "#3B82F6", "#10B981", "#F59E0B")):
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
    print("[PASS] Outlook Mensual + Clipboard + Pomodoro")


def test_shelf_ocr_gemini_telemetry(tmp_dir: Path) -> None:
    ocr_img_path = tmp_dir / "ocr_sample.png"
    qimg = QImage(460, 120, QImage.Format.Format_RGBA8888)
    qimg.fill(QColor("#FFFFFF"))
    p = QPainter(qimg)
    f = QFont("Segoe UI", 28)
    f.setPixelSize(30)
    f.setBold(True)
    p.setFont(f)
    p.setPen(QColor("#111827"))
    p.drawText(qimg.rect(), Qt.AlignmentFlag.AlignCenter, "AILAND OCR 2026")
    p.end()
    assert qimg.save(str(ocr_img_path), "PNG")

    if os.environ.get("AILAND_SKIP_WINRT_OCR") == "1":
        extracted = "SKIPPED_IN_SANDBOX"
    else:
        extracted = recognize_text_offline(str(ocr_img_path))
        assert "AILAND" in extracted.upper() or "2026" in extracted, f"OCR inesperado: {extracted!r}"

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

    assert "requests" not in sys.modules, "requests no debería estar cargado al inicio"
    assert "PySide6.QtMultimedia" not in sys.modules, "QtMultimedia no debe cargarse"
    assert "mutagen" not in sys.modules, "mutagen no debe cargarse"
    assert _build_url("https://api.test/v1", {"q": "hola"}) == "https://api.test/v1?q=hola"

    st_n = StorageManager(db_path=tmp_dir / "notif.db")
    ns = NotificationService(st_n)
    arrived = []
    ns.notification_arrived.connect(lambda it: arrived.append(it))
    ns.send_test_notification()
    assert len(arrived) == 1 and ns.unread_count == 1
    ns.shutdown()
    st_n.close()
    print(f"[PASS] Shelf+OCR ({extracted!r}), Gemini payload, Notif y Telemetría ({m.private_mb} MB priv)")


def test_ui_v3_features_and_snapshots(tmp_dir: Path) -> None:
    snaps_dir = Path(os.environ.get("AILAND_QA_DIR") or str(QA_SNAPSHOTS_DIR))
    snaps_dir.mkdir(parents=True, exist_ok=True)
    for old_png in snaps_dir.glob("*.png"):
        try:
            old_png.unlink(missing_ok=True)
        except OSError:
            pass

    st = StorageManager(db_path=tmp_dir / "ui.db")
    st.add_todo("Revisar correos de Outlook", "alta")
    st.add_todo("Probar Estante Flotante y OCR", "media")
    st.add_todo("Completar 2 ciclos Pomodoro", "baja")

    now = datetime.now()
    st.add_local_event(
        "Junta de Diseño Ailand",
        (now + timedelta(hours=1)).isoformat(timespec="minutes"),
        (now + timedelta(hours=2)).isoformat(timespec="minutes"),
        location="Microsoft Teams",
        description="Enlace: https://teams.microsoft.com/l/meetup-join/design",
        source="outlook_ics",
    )
    st.add_local_event(
        "Revisión semanal",
        (now + timedelta(days=2)).replace(hour=11, minute=0).isoformat(timespec="minutes"),
        (now + timedelta(days=2)).replace(hour=12, minute=0).isoformat(timespec="minutes"),
        location="Sala Principal",
        source="local",
    )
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
    assert not island._snow_timer.isActive() and len(island._snow_flakes) == 0
    for _ in range(6):
        QApplication.processEvents()
        time.sleep(0.015)
    full_stage_geom = island.geometry()
    assert island.visible_pill_rect().width() <= 160, (
        f"Píldora en reposo debe ser compacta, obtuvo {island.visible_pill_rect().width()}"
    )
    assert "app.ui.win32_layered" not in sys.modules, "No debe secuestrar el HWND WS_EX_LAYERED de Qt6"
    saved_weather = dict(island.weather.current_weather or {})
    island.weather._current_weather = {}
    island._refresh_compact_geometry()
    assert island._compact_pill_width() == 110
    island.weather._current_weather = saved_weather
    island._on_weather_updated(saved_weather)
    for _ in range(18):
        QApplication.processEvents()
        time.sleep(0.02)
    assert island._compact_pill_width() == 148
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
        island._on_fullscreen_changed(True)
        assert island._state == "fullscreen_micro" and island._morph_kind == "to_micro"
        _wait_morph(island)
        micro_pill = island.visible_pill_rect()
        assert micro_pill.width() <= 68 and micro_pill.height() <= 10
        island._on_fullscreen_changed(False)
        assert island._state == "compact" and island._morph_kind == "from_micro"
        _wait_morph(island)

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
            ("calendar", "06_calendar_monthly.png"),
            ("shelf", "09_shelf_file_icons.png"),
        ):
            island.switch_tab(tid, animate=False)
            for _ in range(5):
                QApplication.processEvents()
                time.sleep(0.015)
            _save_composited_snapshot(island, snaps_dir / fname, dark_backdrop=True)

        # 4b) Ventana independiente de Configuración (app aparte) en tema oscuro y claro
        assert "settings" not in island._tabs
        sw = island.open_settings_window(open_integrations=False)
        assert sw.isVisible()
        assert not sw.settings_tab.themes_drawer.isVisible(), "Cajón de temas debe iniciar cerrado"
        sw.settings_tab._toggle_themes_drawer()
        sw.settings_tab._toggle_integrations_drawer()
        for _ in range(5):
            QApplication.processEvents()
            time.sleep(0.015)
        _save_composited_snapshot(sw, snaps_dir / "07_settings_window_dark.png", dark_backdrop=True)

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
        min_stage_geom = island.geometry()
        min_pill = island.visible_pill_rect()
        assert island._hub_container is None and island._minimal_hub is not None
        assert min_pill.width() == 428 and min_pill.height() >= 162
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
            ("calendar", "13_minimal_calendar.png"),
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
            QPointF(210, 40).toPoint(),
            Qt.DropAction.CopyAction,
            mime_drag,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        island.dragEnterEvent(drag_ev)
        move_ev = QDragMoveEvent(
            QPointF(260, 95).toPoint(),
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
            QPointF(210, 40).toPoint(),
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

        # Verificar que el cambio de canción en píldora compacta NO dispara toast ni pierde modo OLED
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


def main() -> int:
    ensure_directories()
    logging.basicConfig(
        filename=str(LOG_FILE),
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    qInstallMessageHandler(_qt_handler)
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)

    with tempfile.TemporaryDirectory() as td:
        tmp_dir = Path(td)
        test_spring_motion_curves()
        test_storage_concurrency(tmp_dir)
        test_media_norm_converter_and_services(tmp_dir)
        test_album_aura_and_lyrics()
        test_outlook_and_clipboard_pomo(tmp_dir)
        test_shelf_ocr_gemini_telemetry(tmp_dir)
        gc.collect()
        test_ui_v3_features_and_snapshots(tmp_dir)

    if qt_warnings:
        print("QT_WARNINGS_DETECTED:")
        for w in qt_warnings:
            print(" ", w)
        return 1

    print("ALL_TESTS_PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
