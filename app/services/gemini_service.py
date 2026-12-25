"""Servicio de Gemini vía API multimodal (sin ventana web en 2º plano)."""

from __future__ import annotations

import base64
import logging
import os
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any, Optional

from PySide6.QtCore import QObject, Signal

from app.crypto import dpapi_decrypt_result, dpapi_encrypt_b64
from app.http_client import HttpClientError, http_get_json, http_post_json, http_post_sse
from app.storage import StorageManager

log = logging.getLogger("ailand.gemini")


def build_gemini_payload(
    history: list[dict[str, str]],
    prompt: str,
    image_path: str = "",
    system_instruction: str = "",
    model: str = "",
    quick_mode: bool = False,
) -> dict[str, Any]:
    """Construye el JSON compatible con Gemini generateContent API (texto + imagen opcional)."""
    contents: list[dict[str, Any]] = []
    for msg in history[-10:]:
        role = "model" if msg.get("role") == "model" else "user"
        txt = (msg.get("text") or "").strip()
        if txt:
            contents.append({"role": role, "parts": [{"text": txt}]})

    parts: list[dict[str, Any]] = []
    if image_path and Path(image_path).is_file():
        raw = Path(image_path).read_bytes()
        ext = Path(image_path).suffix.lower()
        mime = "image/jpeg" if ext in (".jpg", ".jpeg") else "image/png"
        parts.append(
            {
                "inline_data": {
                    "mime_type": mime,
                    "data": base64.b64encode(raw).decode("ascii"),
                }
            }
        )
    parts.append({"text": prompt})
    contents.append({"role": "user", "parts": parts})

    payload: dict[str, Any] = {"contents": contents}
    if system_instruction.strip():
        payload["system_instruction"] = {"parts": [{"text": system_instruction.strip()}]}

    gen_cfg: dict[str, Any] = {}
    if quick_mode:
        gen_cfg["maxOutputTokens"] = 512

    model_low = (model or "").strip().lower()
    if model_low.startswith("models/"):
        model_low = model_low[len("models/") :]
    if model_low.startswith("gemini-3"):
        level = "minimal" if "flash-lite" in model_low else "low"
        gen_cfg["thinkingConfig"] = {"thinkingLevel": level}

    if gen_cfg:
        payload["generationConfig"] = gen_cfg
    return payload


class GeminiService(QObject):
    """Gestiona consultas por API a Gemini (chat completo y consulta rápida en píldora)."""

    response_ready = Signal(str, str)        # reply_text, model_used
    error_occurred = Signal(str)
    stream_chunk = Signal(str, str)          # accumulated_text, model_used
    quick_response_ready = Signal(str, str)  # reply_text, model_used
    quick_error_occurred = Signal(str)
    quick_stream_chunk = Signal(str, str)    # accumulated_text, model_used
    ocr_text_ready = Signal(str, str)        # extracted_text, source_label
    ocr_failed = Signal(str)                 # error_message (or "MISSING_API_KEY")
    model_changed = Signal(str)
    models_updated = Signal()

    DEFAULT_MODEL = "gemini-3.5-flash-lite"

    DEFAULT_MODELS = [
        "gemini-3.5-flash-lite",
        "gemini-3.8-flash",
    ]

    MODEL_META: dict[str, tuple[str, str]] = {
        "gemini-3.5-flash-lite": ("3.5 Flash-Lite", "Ultrarrápido • Gratis en AI Studio"),
        "gemini-3.8-flash": ("3.8 Flash", "Inteligente • Gratis en AI Studio"),
        "gemini-2.5-flash-lite": ("2.5 Flash-Lite", "Ligero"),
        "gemini-2.5-flash": ("2.5 Flash", "Equilibrado"),
    }

    DEPRECATED_MODEL_MIGRATIONS: dict[str, str] = {
        "gemini-2.0-flash": "gemini-3.5-flash-lite",
        "gemini-2.0-flash-001": "gemini-3.5-flash-lite",
        "gemini-2.0-flash-exp": "gemini-3.5-flash-lite",
        "gemini-2.0-flash-lite": "gemini-3.5-flash-lite",
        "gemini-2.0-flash-lite-001": "gemini-3.5-flash-lite",
        "gemini-1.5-flash": "gemini-3.5-flash-lite",
        "gemini-1.5-pro": "gemini-3.5-flash-lite",
        "gemini-1.0-pro": "gemini-3.5-flash-lite",
    }

    def __init__(self, storage: StorageManager, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self.storage = storage
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._generation_id = 0
        self._req_seq = 0
        self._active_requests: dict[int, tuple[bool, threading.Event]] = {}  # req_id -> (quick_mode, cancel_ev)
        self._main_queue: deque[tuple] = deque()
        self._main_worker_running = False
        self._main_worker_thread: Optional[threading.Thread] = None
        self._ocr_threads: list[threading.Thread] = []
        rows = self.storage.list_gemini_messages(limit=80)
        self.history: list[dict[str, str]] = [
            {
                "role": str(r.get("role", "user")),
                "text": str(r.get("text", "")),
                "model": str(r.get("model", "")),
            }
            for r in rows
            if str(r.get("text", "")).strip()
        ]
        # Contexto efímero aislado para Consulta Rápida (nunca contamina el chat principal ni SQLite).
        self.quick_history: list[dict[str, str]] = []
        self._discovered_models: list[tuple[str, str, str]] = []
        self._models_refreshed_once = False
        self._models_refreshing = False

    def shutdown(self) -> None:
        self._stop_event.set()
        with self._lock:
            self._generation_id += 1
            self._main_queue.clear()
            for _qm, ev in self._active_requests.values():
                ev.set()
            self._active_requests.clear()
            wt = self._main_worker_thread
            ocr_ts = list(self._ocr_threads)
            self._ocr_threads.clear()
        if wt is not None and wt.is_alive() and wt is not threading.current_thread():
            wt.join(timeout=0.5)
        for ot in ocr_ts:
            if ot.is_alive() and ot is not threading.current_thread():
                ot.join(timeout=1.0)

    def _next_request_id(self) -> int:
        with self._lock:
            self._req_seq += 1
            return self._req_seq

    def cancel_request(self, request_id: int) -> bool:
        """Cancela únicamente una solicitud específica sin afectar otras consultas activas."""
        with self._lock:
            entry = self._active_requests.get(int(request_id))
            if entry is None:
                return False
            entry[1].set()
            return True

    def _safe_emit(self, sig, *args) -> None:
        if self._stop_event.is_set():
            return
        try:
            sig.emit(*args)
        except RuntimeError:
            pass

    @staticmethod
    def _normalize_model_id(model_id: str) -> str:
        clean = (model_id or "").strip()
        if clean.startswith("models/"):
            clean = clean[len("models/") :]
        return clean

    @classmethod
    def short_model_label(cls, model_id: str) -> str:
        clean = cls._normalize_model_id(model_id)
        meta = cls.MODEL_META.get(clean)
        if meta:
            return meta[0]
        if not clean:
            return cls.MODEL_META[cls.DEFAULT_MODEL][0]
        pretty = clean
        if pretty.startswith("gemini-"):
            pretty = pretty[len("gemini-") :]
        if pretty.endswith("-preview"):
            pretty = pretty[: -len("-preview")]
        return " ".join(part.capitalize() for part in pretty.split("-") if part) or clean

    def get_api_key(self) -> str:
        enc = str(self.storage.get_setting("gemini_api_key_dpapi", "") or "").strip()
        if enc:
            res = dpapi_decrypt_result(enc)
            if res.ok and res.value.strip():
                return res.value.strip()
            if not res.ok:
                log.warning("No se pudo descifrar la clave DPAPI de Gemini (%s).", res.error)
        legacy = str(self.storage.get_setting("gemini_api_key", "") or "").strip()
        if legacy:
            self.set_api_key(legacy)
            return legacy
        return (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or "").strip()

    def set_api_key(self, key: str) -> bool:
        clean = (key or "").strip()
        if not clean:
            self.storage.set_setting("gemini_api_key_dpapi", "")
            self.storage.set_setting("gemini_api_key", "")
            return True
        enc = dpapi_encrypt_b64(clean, description="AilandGeminiKey")
        if not enc:
            log.warning("No se pudo cifrar la clave de Gemini con DPAPI; se conservó el valor previo.")
            return False
        self.storage.set_setting("gemini_api_key_dpapi", enc)
        self.storage.set_setting("gemini_api_key", "")
        return True

    def get_model(self) -> str:
        raw = str(self.storage.get_setting("gemini_model", self.DEFAULT_MODEL) or "")
        clean = self._normalize_model_id(raw)
        if not clean:
            clean = self.DEFAULT_MODEL
        migrated = self.DEPRECATED_MODEL_MIGRATIONS.get(clean)
        if migrated:
            log.info("Migrando modelo Gemini obsoleto '%s' -> '%s'", clean, migrated)
            self.storage.set_setting("gemini_model", migrated)
            return migrated
        return clean

    def set_model(self, model: str) -> None:
        clean = self._normalize_model_id(model)
        if not clean:
            return
        clean = self.DEPRECATED_MODEL_MIGRATIONS.get(clean, clean)
        self.storage.set_setting("gemini_model", clean)
        self.model_changed.emit(clean)

    def get_available_models(self) -> list[tuple[str, str, str]]:
        """Devuelve [(model_id, short_label, description)] priorizando modelos activos."""
        with self._lock:
            discovered = list(self._discovered_models)

        seen: set[str] = set()
        merged: list[tuple[str, str, str]] = []
        if discovered:
            by_id = {mid: (mid, short, desc) for mid, short, desc in discovered}
            if self.DEFAULT_MODEL in by_id:
                merged.append(by_id[self.DEFAULT_MODEL])
                seen.add(self.DEFAULT_MODEL)
            for mid, short, desc in discovered:
                if mid not in seen:
                    merged.append((mid, short, desc))
                    seen.add(mid)
            for mid in self.DEFAULT_MODELS:
                if mid not in seen and mid == self.DEFAULT_MODEL:
                    short, desc = self.MODEL_META[mid]
                    merged.insert(0, (mid, short, desc))
                    seen.add(mid)
        else:
            for mid in self.DEFAULT_MODELS:
                short, desc = self.MODEL_META.get(mid, (self.short_model_label(mid), ""))
                merged.append((mid, short, desc))
                seen.add(mid)

        cur = self.get_model()
        if cur and cur not in seen:
            short, desc = self.MODEL_META.get(cur, (self.short_model_label(cur), "Activo"))
            merged.append((cur, short, desc))
        return merged

    def refresh_available_models(self, force: bool = False) -> None:
        if self._stop_event.is_set():
            return
        api_key = self.get_api_key()
        if not api_key:
            return
        with self._lock:
            if self._models_refreshing or (self._models_refreshed_once and not force):
                return
            self._models_refreshing = True

        threading.Thread(
            target=self._fetch_models_worker,
            args=(api_key,),
            daemon=True,
        ).start()

    @classmethod
    def _filter_models_response(cls, data: dict[str, Any]) -> list[tuple[str, str, str]]:
        models_raw = data.get("models") or []
        excluded_tokens = (
            "embedding",
            "imagen",
            "veo",
            "tts",
            "aqa",
            "audio",
            "live",
            "robotics",
            "computer-use",
            "customtools",
        )
        legacy_prefixes = ("gemini-1.0", "gemini-1.5", "gemini-2.0")
        out: list[tuple[str, str, str]] = []
        for entry in models_raw:
            name = str(entry.get("name") or "")
            if not name.startswith("models/gemini-"):
                continue
            methods = entry.get("supportedGenerationMethods") or []
            if "generateContent" not in methods:
                continue
            mid = cls._normalize_model_id(name)
            low = mid.lower()
            if low in cls.DEPRECATED_MODEL_MIGRATIONS or low.startswith(legacy_prefixes):
                continue
            if any(tok in low for tok in excluded_tokens):
                continue
            meta = cls.MODEL_META.get(mid)
            short = meta[0] if meta else cls.short_model_label(mid)
            desc = meta[1] if meta else str(entry.get("displayName") or "")[:42]
            out.append((mid, short, desc))

        def _rank(item: tuple[str, str, str]) -> tuple[int, str]:
            mid_l = item[0].lower()
            if mid_l == "gemini-3.5-flash-lite":
                return (0, mid_l)
            if mid_l == "gemini-3.8-flash":
                return (1, mid_l)
            if "flash-lite" in mid_l:
                return (2, mid_l)
            if "flash" in mid_l:
                return (3, mid_l)
            return (4, mid_l)

        out.sort(key=_rank)
        return out

    def _fetch_models_worker(self, api_key: str) -> None:
        try:
            _st, data = http_get_json(
                "https://generativelanguage.googleapis.com/v1beta/models",
                params={"pageSize": 100},
                headers={"x-goog-api-key": api_key},
                timeout=8.0,
            )
            parsed = self._filter_models_response(data)
            with self._lock:
                if self._stop_event.is_set():
                    return
                self._discovered_models = parsed
                self._models_refreshed_once = True
            if parsed:
                self._safe_emit(self.models_updated)
        except Exception as exc:
            log.info("No se pudo refrescar catálogo de modelos Gemini: %s", exc)
        finally:
            with self._lock:
                self._models_refreshing = False

    def clear_history(self) -> None:
        with self._lock:
            self._generation_id += 1
            self._main_queue.clear()
            for is_quick, ev in list(self._active_requests.values()):
                if not is_quick:
                    ev.set()
            self.history.clear()
        self.storage.clear_gemini_messages()

    def clear_quick_history(self) -> None:
        with self._lock:
            for is_quick, ev in list(self._active_requests.values()):
                if is_quick:
                    ev.set()
            self.quick_history.clear()

    def ask(
        self,
        prompt: str,
        image_path: str = "",
        system_context: str = "",
        quick_mode: bool = False,
    ) -> int:
        if self._stop_event.is_set():
            return 0
        clean = prompt.strip()
        if not clean:
            return 0
        api_key = self.get_api_key()
        if not api_key:
            msg = "Configura tu API Key de Google AI Studio en Configuración → Integraciones."
            if quick_mode:
                self.quick_error_occurred.emit(msg)
            else:
                self.error_occurred.emit(msg)
            return 0

        model = self.get_model()
        cancel_ev = threading.Event()
        with self._lock:
            self._req_seq += 1
            req_id = self._req_seq
            gen_id = self._generation_id
            self._active_requests[req_id] = (bool(quick_mode), cancel_ev)

            if quick_mode:
                quick_snapshot = list(self.quick_history[-6:])
                threading.Thread(
                    target=self._ask_worker,
                    args=(
                        req_id,
                        gen_id,
                        api_key,
                        model,
                        quick_snapshot,
                        clean,
                        image_path,
                        system_context,
                        True,
                        cancel_ev,
                    ),
                    name=f"ailand-gemini-quick-{req_id}",
                    daemon=True,
                ).start()
                return req_id

            # Chat principal serializado en cola FIFO para preservar orden lógico en historial y SQLite.
            self._main_queue.append(
                (req_id, gen_id, api_key, model, clean, image_path, system_context, cancel_ev)
            )
            spawn_worker = not self._main_worker_running
            if spawn_worker:
                self._main_worker_running = True

        if spawn_worker:
            t = threading.Thread(
                target=self._main_chat_worker_loop,
                name="ailand-gemini-chat",
                daemon=True,
            )
            with self._lock:
                self._main_worker_thread = t
            t.start()
        return req_id

    def _main_chat_worker_loop(self) -> None:
        try:
            while not self._stop_event.is_set():
                with self._lock:
                    if not self._main_queue:
                        self._main_worker_running = False
                        self._main_worker_thread = None
                        return
                    req_id, gen_id, api_key, model, clean, image_path, system_context, cancel_ev = (
                        self._main_queue.popleft()
                    )
                    if cancel_ev.is_set() or gen_id != self._generation_id or self._stop_event.is_set():
                        self._active_requests.pop(req_id, None)
                        continue
                    history_snapshot = list(self.history)
                    self.history.append({"role": "user", "text": clean, "_req_id": str(req_id)})
                self._ask_worker(
                    req_id,
                    gen_id,
                    api_key,
                    model,
                    history_snapshot,
                    clean,
                    image_path,
                    system_context,
                    False,
                    cancel_ev,
                )
        finally:
            with self._lock:
                self._main_worker_running = False
                self._main_worker_thread = None

    def ask_quick(self, prompt: str, system_context: str = "") -> int:
        return self.ask(prompt, image_path="", system_context=system_context, quick_mode=True)

    def extract_text_from_image(
        self,
        image_path: str = "",
        image_png_bytes: bytes = b"",
        source_label: str = "",
    ) -> bool:
        """Extrae texto literal (OCR) de una imagen usando Gemini de forma efímera sin tocar el historial."""
        if self._stop_event.is_set():
            return False
        api_key = self.get_api_key()
        if not api_key:
            self._safe_emit(self.ocr_failed, "MISSING_API_KEY")
            return False

        raw_bytes = bytes(image_png_bytes) if image_png_bytes else b""
        mime = "image/png"
        label = str(source_label or "").strip()
        if not raw_bytes and image_path:
            p = Path(image_path)
            if p.is_file():
                try:
                    raw_bytes = p.read_bytes()
                    mime = "image/jpeg" if p.suffix.lower() in (".jpg", ".jpeg") else "image/png"
                    if not label:
                        label = p.name
                except OSError as exc:
                    self._safe_emit(self.ocr_failed, f"No se pudo leer la imagen: {exc}")
                    return False

        if not raw_bytes:
            self._safe_emit(self.ocr_failed, "No hay imagen válida para extraer texto.")
            return False

        model = self.get_model()
        prompt = (
            "Transcribe exactamente todo el texto visible en esta imagen respetando saltos de línea. "
            "Devuelve únicamente el texto transcrito, sin explicaciones, sin comillas ni bloques markdown. "
            "Si no hay texto visible, responde exactamente: [SIN_TEXTO]."
        )
        gen_cfg: dict[str, Any] = {"maxOutputTokens": 2048}
        model_low = self._normalize_model_id(model).lower()
        if model_low.startswith("gemini-3"):
            gen_cfg["thinkingConfig"] = {"thinkingLevel": "minimal"}

        payload: dict[str, Any] = {
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        {
                            "inline_data": {
                                "mime_type": mime,
                                "data": base64.b64encode(raw_bytes).decode("ascii"),
                            }
                        },
                        {"text": prompt},
                    ],
                }
            ],
            "generationConfig": gen_cfg,
        }

        def _ocr_worker() -> None:
            try:
                if self._stop_event.is_set():
                    return
                data = self._post_generate_content(api_key, model, payload, timeout=25.0)
                if self._stop_event.is_set():
                    return
                candidates = data.get("candidates") or []
                parts = candidates[0].get("content", {}).get("parts", []) if candidates else []
                clean_text = "".join(
                    p.get("text", "") for p in parts if p.get("text") and not p.get("thought")
                ).strip()
                if not clean_text or clean_text == "[SIN_TEXTO]":
                    self._safe_emit(self.ocr_failed, "No se detectó texto legible en la imagen.")
                    return
                self._safe_emit(self.ocr_text_ready, clean_text, label or "Captura")
            except Exception as exc:
                self._safe_emit(self.ocr_failed, self._format_api_error(exc) if hasattr(self, "_format_api_error") else str(exc)[:140])
            finally:
                with self._lock:
                    cur = threading.current_thread()
                    self._ocr_threads = [th for th in self._ocr_threads if th is not cur and th.is_alive()]

        t = threading.Thread(target=_ocr_worker, name="ailand-gemini-ocr", daemon=True)
        with self._lock:
            self._ocr_threads = [th for th in self._ocr_threads if th.is_alive()]
            self._ocr_threads.append(t)
        t.start()
        return True

    def _emit_error(self, message: str, quick_mode: bool) -> None:
        self._safe_emit(
            self.quick_error_occurred if quick_mode else self.error_occurred,
            message,
        )

    @staticmethod
    def _strip_thinking_config(payload: dict[str, Any]) -> dict[str, Any]:
        if "generationConfig" not in payload or "thinkingConfig" not in payload["generationConfig"]:
            return payload
        stripped = dict(payload)
        gen_cfg = dict(payload["generationConfig"])
        gen_cfg.pop("thinkingConfig", None)
        if gen_cfg:
            stripped["generationConfig"] = gen_cfg
        else:
            stripped.pop("generationConfig", None)
        return stripped

    def _post_generate_content(
        self,
        api_key: str,
        model: str,
        payload: dict[str, Any],
        timeout: float = 28.0,
    ) -> dict[str, Any]:
        clean = self._normalize_model_id(model)
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{clean}:generateContent"
        try:
            _status, data = http_post_json(url, payload, headers={"x-goog-api-key": api_key}, timeout=timeout)
            return data
        except HttpClientError as exc:
            if self._is_thinking_config_error(exc):
                stripped = self._strip_thinking_config(payload)
                if stripped is not payload:
                    _status, data = http_post_json(url, stripped, headers={"x-goog-api-key": api_key}, timeout=timeout)
                    return data
            raise

    def _is_cancelled(
        self,
        gen_id: int,
        quick_mode: bool,
        cancel_event: Optional[threading.Event],
    ) -> bool:
        if self._stop_event.is_set():
            return True
        if cancel_event is not None and cancel_event.is_set():
            return True
        if not quick_mode and gen_id != self._generation_id:
            return True
        return False

    def _stream_generate_content(
        self,
        api_key: str,
        model: str,
        payload: dict[str, Any],
        timeout: float,
        gen_id: int,
        quick_mode: bool,
        *,
        cancel_event: Optional[threading.Event] = None,
    ) -> str:
        clean = self._normalize_model_id(model)
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{clean}:streamGenerateContent?alt=sse"
        headers = {"x-goog-api-key": api_key}

        def _consume_sse(req_payload: dict[str, Any]) -> str:
            acc_parts: list[str] = []
            last_emit_mono = 0.0
            first_emitted = False
            for chunk in http_post_sse(
                url,
                req_payload,
                headers=headers,
                timeout=timeout,
                should_stop=lambda: self._is_cancelled(gen_id, quick_mode, cancel_event),
            ):
                with self._lock:
                    if self._is_cancelled(gen_id, quick_mode, cancel_event):
                        return ""
                candidates = chunk.get("candidates") or []
                if not candidates:
                    continue
                parts = candidates[0].get("content", {}).get("parts", [])
                chunk_txt = "".join(
                    p.get("text", "") for p in parts if p.get("text") and not p.get("thought")
                )
                if not chunk_txt:
                    continue
                acc_parts.append(chunk_txt)
                now = time.monotonic()
                if not first_emitted or (now - last_emit_mono) >= 0.035:
                    first_emitted = True
                    last_emit_mono = now
                    acc_str = "".join(acc_parts).strip()
                    if acc_str:
                        self._safe_emit(
                            self.quick_stream_chunk if quick_mode else self.stream_chunk,
                            acc_str,
                            clean,
                        )
            with self._lock:
                if self._is_cancelled(gen_id, quick_mode, cancel_event):
                    return ""
            return "".join(acc_parts).strip()

        try:
            reply = _consume_sse(payload)
        except HttpClientError as exc:
            if self._is_thinking_config_error(exc):
                stripped = self._strip_thinking_config(payload)
                if stripped is not payload:
                    reply = _consume_sse(stripped)
                else:
                    raise
            else:
                raise

        if not reply:
            with self._lock:
                if self._is_cancelled(gen_id, quick_mode, cancel_event):
                    return ""
            data = self._post_generate_content(api_key, clean, payload, timeout=timeout)
            candidates = data.get("candidates") or []
            if candidates:
                parts = candidates[0].get("content", {}).get("parts", [])
                reply = "\n".join(
                    p.get("text", "") for p in parts if p.get("text") and not p.get("thought")
                ).strip()
        return reply

    @staticmethod
    def _is_thinking_config_error(exc: HttpClientError) -> bool:
        if exc.status_code != 400:
            return False
        low = (exc.message or "").lower()
        return "thinking" in low or "unknown name" in low

    @staticmethod
    def _is_model_unavailable_error(exc: HttpClientError) -> bool:
        if exc.status_code not in (400, 404):
            return False
        low = (exc.message or "").lower()
        return any(
            tok in low
            for tok in (
                "no longer available",
                "not found",
                "not supported for generatecontent",
                "deprecated",
            )
        )

    @classmethod
    def _should_fallback_model(cls, exc: HttpClientError) -> bool:
        if cls._is_model_unavailable_error(exc):
            return True
        if exc.status_code in (403, 429):
            return True
        if exc.status_code == 0 and "timed out" in (exc.message or "").lower():
            return True
        return False

    def _discover_fallback_model(self, api_key: str, failed_model: str) -> Optional[str]:
        failed = self._normalize_model_id(failed_model)
        if failed != self.DEFAULT_MODEL:
            return self.DEFAULT_MODEL
        try:
            _st, data = http_get_json(
                "https://generativelanguage.googleapis.com/v1beta/models",
                params={"pageSize": 100},
                headers={"x-goog-api-key": api_key},
                timeout=8.0,
            )
            parsed = self._filter_models_response(data)
            with self._lock:
                self._discovered_models = parsed
                self._models_refreshed_once = True
            for mid, _short, _desc in parsed:
                if mid != failed:
                    return mid
        except Exception:
            pass
        for mid in self.DEFAULT_MODELS:
            if mid != failed:
                return mid
        return None

    def _rollback_failed_user_turn(self, req_id: int, prompt: str, quick_mode: bool = False) -> None:
        if quick_mode:
            return
        req_tag = str(req_id)
        with self._lock:
            for idx in range(len(self.history) - 1, -1, -1):
                entry = self.history[idx]
                if entry.get("_req_id") == req_tag and entry.get("role") == "user":
                    del self.history[idx]
                    return
            # Fallback defensivo si la entrada no tiene etiqueta _req_id (pruebas legacy)
            if (
                self.history
                and "_req_id" not in self.history[-1]
                and self.history[-1].get("role") == "user"
                and self.history[-1].get("text") == prompt
            ):
                self.history.pop()

    def _ask_worker(
        self,
        req_id: int,
        gen_id: int,
        api_key: str,
        model: str,
        history_snapshot: list[dict[str, str]],
        prompt: str,
        image_path: str,
        system_context: str,
        quick_mode: bool,
        cancel_event: Optional[threading.Event] = None,
    ) -> None:
        if quick_mode:
            sys_inst = (
                "Eres el asistente de consulta rápida de Ailand en Windows. "
                "Responde en español de forma muy concisa, directa y clara (idealmente 2 a 5 líneas)."
            )
        else:
            sys_inst = (
                "Eres el asistente inteligente integrado dentro de Ailand Dynamic Island en Windows. "
                "Responde en español claro, directo y bien estructurado."
            )
        if system_context:
            sys_inst += f"\nContexto actual del usuario:\n{system_context}"

        active_model = self._normalize_model_id(model) or self.DEFAULT_MODEL
        timeout = 22.0 if quick_mode else 28.0
        payload = build_gemini_payload(
            history_snapshot,
            prompt,
            image_path,
            sys_inst,
            model=active_model,
            quick_mode=quick_mode,
        )
        try:
            try:
                reply = self._stream_generate_content(
                    api_key,
                    active_model,
                    payload,
                    timeout,
                    gen_id,
                    quick_mode,
                    cancel_event=cancel_event,
                )
            except HttpClientError as first_exc:
                if self._is_cancelled(gen_id, quick_mode, cancel_event):
                    self._rollback_failed_user_turn(req_id, prompt, quick_mode=quick_mode)
                    return
                if not self._should_fallback_model(first_exc):
                    raise
                fallback_model = self._discover_fallback_model(api_key, active_model)
                if not fallback_model or fallback_model == active_model:
                    raise
                log.info("Fallback automático de modelo Gemini '%s' -> '%s'", active_model, fallback_model)
                fb_payload = build_gemini_payload(
                    history_snapshot,
                    prompt,
                    image_path,
                    sys_inst,
                    model=fallback_model,
                    quick_mode=quick_mode,
                )
                reply = self._stream_generate_content(
                    api_key,
                    fallback_model,
                    fb_payload,
                    timeout,
                    gen_id,
                    quick_mode,
                    cancel_event=cancel_event,
                )
                active_model = fallback_model
                if not self._stop_event.is_set() and not self.storage.is_closed:
                    try:
                        self.storage.set_setting("gemini_model", fallback_model)
                    except Exception:
                        pass
                self._safe_emit(self.model_changed, fallback_model)

            with self._lock:
                if self._is_cancelled(gen_id, quick_mode, cancel_event):
                    cancelled = True
                else:
                    cancelled = False
            if cancelled:
                self._rollback_failed_user_turn(req_id, prompt, quick_mode=quick_mode)
                return

            if not reply:
                self._rollback_failed_user_turn(req_id, prompt, quick_mode=quick_mode)
                self._emit_error("Respuesta vacía de Gemini.", quick_mode)
                return

            if quick_mode:
                with self._lock:
                    if self._is_cancelled(gen_id, True, cancel_event):
                        return
                    self.quick_history.append({"role": "user", "text": prompt})
                    self.quick_history.append({"role": "model", "text": reply, "model": active_model})
                    if len(self.quick_history) > 10:
                        self.quick_history = self.quick_history[-10:]
            else:
                with self._lock:
                    if self._is_cancelled(gen_id, False, cancel_event):
                        return
                    # Retirar etiqueta interna _req_id y añadir respuesta preservando orden lógico.
                    for entry in self.history:
                        if entry.get("_req_id") == str(req_id):
                            entry.pop("_req_id", None)
                    self.history.append({"role": "model", "text": reply, "model": active_model})
                if not self._stop_event.is_set() and not self.storage.is_closed:
                    try:
                        if hasattr(self.storage, "add_gemini_turn"):
                            self.storage.add_gemini_turn(prompt, reply, active_model)
                        else:
                            self.storage.add_gemini_message("user", prompt)
                            self.storage.add_gemini_message("model", reply, active_model)
                    except Exception as exc:
                        log.debug("No se pudo persistir mensaje Gemini: %s", exc)
            self._safe_emit(
                self.quick_response_ready if quick_mode else self.response_ready,
                reply,
                active_model,
            )
        except HttpClientError as exc:
            self._rollback_failed_user_turn(req_id, prompt, quick_mode=quick_mode)
            with self._lock:
                if self._is_cancelled(gen_id, quick_mode, cancel_event):
                    return
            if exc.status_code == 0:
                log.info("Error de red consultando Gemini API: %s", exc)
                if "timed out" in (exc.message or "").lower():
                    msg = (
                        "Gemini tardó demasiado en responder (timeout). "
                        "Prueba cambiar a 3.5 Flash-Lite en el selector de modelo."
                    )
                else:
                    msg = "Sin conexión o tiempo de espera agotado al contactar Gemini."
                self._emit_error(msg, quick_mode)
            else:
                try:
                    import json as _json

                    err_msg = _json.loads(exc.message).get("error", {}).get("message", exc.message[:220])
                except Exception:
                    err_msg = f"HTTP {exc.status_code}"
                self._emit_error(f"Error Gemini ({active_model}): {err_msg}", quick_mode)
        except Exception as exc:
            self._rollback_failed_user_turn(req_id, prompt, quick_mode=quick_mode)
            log.warning("Error inesperado en GeminiService: %s", exc)
            with self._lock:
                if self._is_cancelled(gen_id, quick_mode, cancel_event):
                    return
            self._emit_error(f"Error consultando Gemini: {exc}", quick_mode)
        finally:
            with self._lock:
                self._active_requests.pop(req_id, None)
