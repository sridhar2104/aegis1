"""Gemini wrapper with structured JSON output, timeouts, caching and deterministic fallbacks.

Every agent passes a `fallback` callable. If no GEMINI_API_KEY is set, the call
times out, or the output fails validation, the deterministic fallback is used,
so the demo never breaks and the UI shows which path produced each answer
("gemini" vs "rules").
"""
from __future__ import annotations

import concurrent.futures as cf
import hashlib
import json
import logging
import re
import time
from typing import Any, Callable

from .config import settings

log = logging.getLogger("aegis.llm")
_pool = cf.ThreadPoolExecutor(max_workers=4, thread_name_prefix="gemini")


def _retryable(e: Exception) -> bool:
    """Overload, rate limit, timeout or a retired model: worth trying again / another model.
    Bad request or bad key (400/401/403): not."""
    if isinstance(e, (TimeoutError, cf.TimeoutError)):
        return True
    code = getattr(e, "code", None)
    if isinstance(code, int):
        return code in (404, 408, 429) or code >= 500
    text = str(e)
    return any(s in text for s in ("UNAVAILABLE", "DEADLINE", "RESOURCE_EXHAUSTED", "NOT_FOUND", "timed out", "Timeout"))


class LLM:
    def __init__(self) -> None:
        self.client = None
        self.error: str | None = None
        self.calls = 0
        self.fallbacks = 0
        self._mem: dict[str, Any] = {}
        if settings.gemini_api_key:
            try:
                from google import genai  # type: ignore

                self.client = genai.Client(api_key=settings.gemini_api_key)
            except Exception as e:  # pragma: no cover
                self.error = f"google-genai unavailable: {e}"
                log.warning(self.error)

    @property
    def enabled(self) -> bool:
        return self.client is not None

    def status(self) -> dict:
        return {"enabled": self.enabled, "model_fast": settings.model_fast, "model_pro": settings.model_pro,
                "calls": self.calls, "fallbacks": self.fallbacks, "error": self.error}

    # ------------------------------------------------------------------ cache
    def _cache_get(self, key: str):
        if key in self._mem:
            return self._mem[key]
        if not settings.llm_cache:
            return None
        try:
            from .db import get_db

            rows = get_db().query("SELECT v FROM llm_cache WHERE k=?", (key,))
            if rows:
                v = json.loads(rows[0]["v"])
                self._mem[key] = v
                return v
        except Exception:
            return None
        return None

    def _cache_put(self, key: str, value: Any) -> None:
        self._mem[key] = value
        if not settings.llm_cache:
            return
        try:
            from .db import get_db

            get_db().upsert("llm_cache", {"k": key, "v": json.dumps(value, ensure_ascii=False), "ts": time.time()}, key="k")
        except Exception:
            pass

    # ------------------------------------------------------------------ calls
    def _generate(self, model: str, contents: Any, json_mode: bool, temperature: float, timeout_s: float) -> str:
        cfg: dict[str, Any] = {"temperature": temperature, "http_options": {"timeout": int(timeout_s * 1000)}}
        if json_mode:
            cfg["response_mime_type"] = "application/json"
        resp = self.client.models.generate_content(model=model, contents=contents, config=cfg)
        return resp.text or ""

    def _run(self, model: str, contents: Any, json_mode: bool, temperature: float) -> str:
        """Call Gemini, riding out overload. Google often answers 503 "high demand" / 504 / 429 for a model for a
        while; instead of giving up on the first error, try the next model in the chain (then the first again)
        until LLM_TIMEOUT runs out. Errors that another try cannot fix (bad request, bad key) raise at once."""
        chain = list(dict.fromkeys([model, *settings.generation_llm_models, *settings.llm_fallback_models]))
        deadline = time.time() + settings.llm_timeout
        last: Exception | None = None
        for attempt in range(len(chain) * 2):
            m = chain[attempt % len(chain)]
            left = deadline - time.time()
            if left < 10:  # Gemini rejects request deadlines under 10 s
                break
            per_try = min(left, 12.0)
            try:
                fut = _pool.submit(self._generate, m, contents, json_mode, temperature, per_try)
                return fut.result(timeout=per_try + 1)
            except Exception as e:
                last = e
                if not _retryable(e):
                    raise
                log.info("Gemini %s unavailable (%s); trying next model", m, str(e)[:120])
                time.sleep(min(0.4 * (attempt + 1), 2.0, max(0.0, deadline - time.time() - 2)))
        raise last or TimeoutError("Gemini: no model answered within LLM_TIMEOUT")

    @staticmethod
    def _parse_json(text: str) -> Any:
        text = text.strip()
        if text.startswith("```"):
            text = re.sub(r"^```(?:json)?", "", text).rstrip("`").strip()
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            m = re.search(r"(\{.*\}|\[.*\])", text, re.S)
            if m:
                return json.loads(m.group(1))
            raise

    def json(self, prompt: str, fallback: Callable[[], Any], *, pro: bool = False,
             validate: Callable[[Any], bool] | None = None, temperature: float = 0.2,
             cache_key: str | None = None) -> tuple[Any, str]:
        """Return (data, source). source in {'gemini', 'gemini-cache', 'rules'}."""
        if not self.enabled:
            self.fallbacks += 1
            return fallback(), "rules"
        model = settings.model_pro if pro else settings.model_fast
        key = hashlib.sha256(f"{model}|{cache_key or prompt}".encode()).hexdigest()
        cached = self._cache_get(key)
        if cached is not None:
            return cached, "gemini-cache"
        try:
            self.calls += 1
            data = self._parse_json(self._run(model, prompt, True, temperature))
            if validate and not validate(data):
                raise ValueError("validation failed")
            self._cache_put(key, data)
            return data, "gemini"
        except Exception as e:
            log.warning("Gemini JSON call failed (%s); using rules fallback", e)
            self.fallbacks += 1
            return fallback(), "rules"

    def text(self, prompt: str, fallback: Callable[[], str], *, pro: bool = False, temperature: float = 0.4) -> tuple[str, str]:
        if not self.enabled:
            self.fallbacks += 1
            return fallback(), "rules"
        model = settings.model_pro if pro else settings.model_fast
        try:
            self.calls += 1
            out = self._run(model, prompt, False, temperature).strip()
            if not out:
                raise ValueError("empty")
            return out, "gemini"
        except Exception as e:
            log.warning("Gemini text call failed (%s); using rules fallback", e)
            self.fallbacks += 1
            return fallback(), "rules"

    def vision_json(self, image_bytes: bytes, mime: str, prompt: str, fallback: Callable[[], Any]) -> tuple[Any, str]:
        if not self.enabled:
            self.fallbacks += 1
            return fallback(), "simulated"
        try:
            from google.genai import types  # type: ignore

            self.calls += 1
            contents = [types.Part.from_bytes(data=image_bytes, mime_type=mime), prompt]
            data = self._parse_json(self._run(settings.model_fast, contents, True, 0.1))
            return data, "gemini-vision"
        except Exception as e:
            log.warning("Gemini vision failed (%s)", e)
            self.fallbacks += 1
            return fallback(), "simulated"

    def transcribe(self, audio: bytes, mime: str, lang_name: str) -> tuple[str | None, str]:
        """Speech-to-text with Gemini (used when the browser's own speech recognition is unavailable)."""
        if not self.enabled:
            return None, "unavailable"
        try:
            from google.genai import types  # type: ignore

            self.calls += 1
            prompt = (f"Transcribe what the traveller says in this recording. The expected language is {lang_name}; "
                      "write it in that language's native script. Return JSON {\"text\": \"...\"}. "
                      "If nothing intelligible is said, return {\"text\": \"\"}.")
            contents = [types.Part.from_bytes(data=audio, mime_type=mime), prompt]
            data = self._parse_json(self._run(settings.model_fast, contents, True, 0.0))
            return (str(data.get("text") or "").strip() if isinstance(data, dict) else None), "gemini-speech"
        except Exception as e:
            log.warning("Gemini transcription failed (%s)", e)
            self.fallbacks += 1
            return None, "unavailable"


llm = LLM()
