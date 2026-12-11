"""Shared Gemini client and model-policy enforcement for ReadQuest media tools."""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path
from typing import Callable, TypeVar

from google import genai
from google.genai import types

DEFAULT_ENV_PATH = Path("/home/chatham/.secrets/gemini.env")

MODEL_ART = "gemini-nano-banana-3"
MODEL_TTS = "gemini-3.8-flash-lite-tts"
MODEL_TTS_FALLBACK = "gemini-3.8-flash-tts"
MODEL_TTS_FALLBACK_2 = "gemini-2.5-flash-preview-tts"
MODEL_JUDGE = "gemini-4-hydrogen"

ALLOWED_MODELS = frozenset(
    {MODEL_ART, MODEL_TTS, MODEL_TTS_FALLBACK, MODEL_TTS_FALLBACK_2, MODEL_JUDGE}
)
TTS_FALLBACK_CHAIN = (MODEL_TTS, MODEL_TTS_FALLBACK, MODEL_TTS_FALLBACK_2)

_ENV_LOCK = threading.Lock()
_TTS_LOCK = threading.Lock()
_TTS_PACE_LOCK = threading.Lock()
_LAST_FALLBACK_TTS_TS = 0.0
_TTS_STAGE_INDEX = 0
_T = TypeVar("_T")


def load_gemini_api_key(env_path: Path = DEFAULT_ENV_PATH) -> str:
    """Load GEMINI_API_KEY from environment or `/home/chatham/.secrets/gemini.env`."""
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if key:
        return key

    with _ENV_LOCK:
        key = os.environ.get("GEMINI_API_KEY", "").strip()
        if key:
            return key
        if env_path.is_file():
            for raw_line in env_path.read_text(encoding="utf-8").splitlines():
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                if line.startswith("export "):
                    line = line[len("export ") :].strip()
                name, value = line.split("=", 1)
                name = name.strip()
                value = value.strip().strip('"').strip("'")
                if name and value and not os.environ.get(name):
                    os.environ[name] = value
        key = os.environ.get("GEMINI_API_KEY", "").strip()

    if not key:
        raise RuntimeError(
            f"GEMINI_API_KEY is not set in environment and was not found in {env_path}"
        )
    return key


def validate_model_id(model_id: str) -> str:
    """Enforce late-2026 verified Gemini models only (never gemini-3.1-*)."""
    normalized = model_id.removeprefix("models/").strip()
    if normalized.startswith("gemini-3.1-"):
        raise ValueError(f"Forbidden legacy/disallowed model ID: {model_id}")
    if normalized not in ALLOWED_MODELS:
        raise ValueError(
            f"Unsupported model ID {model_id!r}; expected one of {sorted(ALLOWED_MODELS)}"
        )
    return normalized


def create_client(api_key: str | None = None) -> genai.Client:
    """Create a configured `google.genai.Client` instance."""
    resolved_key = api_key or load_gemini_api_key()
    return genai.Client(api_key=resolved_key)


def _with_retries(fn: Callable[[], _T], max_attempts: int = 5, base_delay: float = 1.5) -> _T:
    """Retry transient API failures with exponential backoff (never spin on daily RPD exhaustion)."""
    last_exc: Exception | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            msg = str(exc).lower()
            if "per_day" in msg or "requestsperday" in msg:
                raise
            is_retryable = any(
                token in msg
                for token in (
                    "429",
                    "500",
                    "502",
                    "503",
                    "504",
                    "rate",
                    "quota",
                    "resource_exhausted",
                    "unavailable",
                    "timeout",
                    "timed out",
                    "connection",
                    "empty",
                )
            )
            if attempt >= max_attempts or not is_retryable:
                raise
            sleep_s = base_delay * (2 ** (attempt - 1))
            time.sleep(min(sleep_s, 20.0))
    assert last_exc is not None
    raise last_exc


def generate_image_bytes(
    client: genai.Client,
    prompt: str,
    *,
    aspect_ratio: str = "1:1",
    model: str = MODEL_ART,
) -> tuple[bytes, str]:
    """Generate an illustration using `gemini-nano-banana-3` and return `(bytes, mime_type)`."""
    model_id = validate_model_id(model)

    def _call() -> tuple[bytes, str]:
        response = client.models.generate_content(
            model=model_id,
            contents=prompt,
            config=types.GenerateContentConfig(
                response_modalities=["IMAGE"],
                image_config=types.ImageConfig(aspect_ratio=aspect_ratio),
            ),
        )
        for cand in response.candidates or []:
            if not cand.content or not cand.content.parts:
                continue
            for part in cand.content.parts:
                inline = getattr(part, "inline_data", None)
                if inline and inline.data:
                    return bytes(inline.data), inline.mime_type or "image/png"
        raise RuntimeError("Empty image response from Gemini image model")

    return _with_retries(_call)


def _pace_fallback_tts(min_interval_s: float = 6.3) -> None:
    """Pace requests under gemini-3.8-flash-tts Tier-1 10 RPM limit to avoid 429s."""
    global _LAST_FALLBACK_TTS_TS
    with _TTS_PACE_LOCK:
        now = time.monotonic()
        wait = (_LAST_FALLBACK_TTS_TS + min_interval_s) - now
        if wait > 0:
            time.sleep(wait)
        _LAST_FALLBACK_TTS_TS = time.monotonic()


def generate_tts_audio(
    client: genai.Client,
    prompt: str,
    *,
    voice_name: str = "Kore",
    model: str = MODEL_TTS,
) -> tuple[bytes, str]:
    """Synthesize speech audio using `gemini-3.8-flash-lite-tts` with 429 fallback to `gemini-3.8-flash-tts` and `gemini-2.5-flash-preview-tts`."""
    global _TTS_STAGE_INDEX
    primary_id = validate_model_id(model)

    def _call_model(target_model: str) -> tuple[bytes, str]:
        if target_model != MODEL_TTS:
            _pace_fallback_tts()

        def _call() -> tuple[bytes, str]:
            response = client.models.generate_content(
                model=target_model,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_modalities=["AUDIO"],
                    speech_config=types.SpeechConfig(
                        voice_config=types.VoiceConfig(
                            prebuilt_voice_config=types.PrebuiltVoiceConfig(
                                voice_name=voice_name
                            )
                        )
                    ),
                ),
            )
            for cand in response.candidates or []:
                if not cand.content or not cand.content.parts:
                    continue
                for part in cand.content.parts:
                    inline = getattr(part, "inline_data", None)
                    if inline and inline.data:
                        return bytes(inline.data), inline.mime_type or "audio/wav"
            raise RuntimeError("Empty audio response from Gemini TTS model")

        return _with_retries(_call)

    if primary_id != MODEL_TTS:
        return _call_model(primary_id)

    with _TTS_LOCK:
        start_idx = _TTS_STAGE_INDEX

    last_exc: Exception | None = None
    for idx in range(start_idx, len(TTS_FALLBACK_CHAIN)):
        candidate_model = TTS_FALLBACK_CHAIN[idx]
        try:
            result = _call_model(candidate_model)
            with _TTS_LOCK:
                if idx > _TTS_STAGE_INDEX:
                    _TTS_STAGE_INDEX = idx
            return result
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            msg = str(exc).lower()
            is_quota = "429" in msg or "resource_exhausted" in msg or "quota" in msg
            if not is_quota or idx == len(TTS_FALLBACK_CHAIN) - 1:
                raise
            with _TTS_LOCK:
                if idx + 1 > _TTS_STAGE_INDEX:
                    _TTS_STAGE_INDEX = idx + 1
    assert last_exc is not None
    raise last_exc
