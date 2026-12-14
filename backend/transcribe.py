"""Known-script reading verification using Google's Gemini 4 Hydrogen (`gemini-4-hydrogen`).

Runs asynchronously after reading/Showtime audio clip uploads so Parent Lab gets
fast, structured per-word/per-item alignment (`matched`, `partial`, `mismatch`,
`not_heard`) plus phonetic notes comparing what the child actually pronounced
against the known on-screen script (`expected_text`).
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any, Literal

from google import genai
from google.genai import types
from pydantic import BaseModel, Field

from backend.db import db_session, get_clips_dir
from backend.judge import load_gemini_api_key

logger = logging.getLogger(__name__)

VERIFY_MODEL = "gemini-4-neon"
TRANSCRIBE_MODEL = VERIFY_MODEL  # backward-compatible alias
MAX_INLINE_AUDIO_BYTES = 14 * 1024 * 1024
MIN_AUTO_TRANSCRIBE_DURATION_MS = 400
MIN_AUTO_TRANSCRIBE_BYTES = 1000
VALID_STATUSES = frozenset({"matched", "partial", "mismatch", "not_heard"})


class VerifiedReadingItem(BaseModel):
    expected: str = Field(description="Expected target word, sentence, or page text from the script.")
    status: Literal["matched", "partial", "mismatch", "not_heard"] = Field(
        description="Whether the child accurately said the expected target."
    )
    child_actually_said: str = Field(
        default="",
        description="Verbatim / phonetic rendering of what the child actually said (empty if not heard).",
    )
    adult_helped: bool = Field(
        default=False,
        description="True if an adult prompted, modeled, or repeated the word before the child said it.",
    )
    timestamp: str = Field(
        default="",
        description="Approximate [mm:ss] timestamp in the audio where this item occurred.",
    )
    note: str = Field(
        default="",
        description="Brief phonetic/reading note (e.g., vowel slip, sounding-out blend, self-correction).",
    )


class ReadingCheckOutputSchema(BaseModel):
    overall_summary: str = Field(
        description="1-2 concise parent-friendly sentences summarizing what was heard in the clip."
    )
    items: list[VerifiedReadingItem] = Field(
        default_factory=list,
        description="Per-target alignment against the known on-screen script.",
    )


def _resolve_clip_path(child_id: str, file_path_str: str) -> Path:
    clips_root = get_clips_dir().resolve()
    filename = Path(file_path_str).name
    target = (clips_root / child_id / filename).resolve()
    if not target.is_relative_to(clips_root):
        raise ValueError(f"Clip path escapes clips root: {file_path_str}")
    return target


def normalize_reading_check(raw: dict[str, Any]) -> dict[str, Any]:
    """Sanitize parsed JSON reading-check output into a strict stable shape."""
    summary = str(raw.get("overall_summary") or "").strip()
    raw_items = raw.get("items") or []
    items: list[dict[str, Any]] = []
    if isinstance(raw_items, list):
        for entry in raw_items[:30]:
            if not isinstance(entry, dict):
                continue
            expected = str(entry.get("expected") or "").strip()
            if not expected:
                continue
            status = str(entry.get("status") or "not_heard").strip().lower()
            if status not in VALID_STATUSES:
                status = "partial"
            items.append(
                {
                    "expected": expected,
                    "status": status,
                    "child_actually_said": str(entry.get("child_actually_said") or "").strip(),
                    "adult_helped": bool(entry.get("adult_helped", False)),
                    "timestamp": str(entry.get("timestamp") or "").strip(),
                    "note": str(entry.get("note") or "").strip(),
                }
            )
    return {
        "overall_summary": summary or "Checked clip against expected script.",
        "items": items,
    }


def parse_reading_check(raw_text: str | None) -> dict[str, Any] | None:
    """Parse stored `auto_transcript` JSON into a structured reading_check dict, or None for legacy text."""
    text = (raw_text or "").strip()
    if not text.startswith("{"):
        return None
    try:
        parsed = json.loads(text)
    except (ValueError, TypeError):
        return None
    if not isinstance(parsed, dict) or "items" not in parsed:
        return None
    return normalize_reading_check(parsed)


def verify_reading_clip_file(
    file_path: Path,
    expected_text: str = "",
    context_type: str = "reading_session",
    mime_type: str = "audio/webm",
    api_key: str | None = None,
) -> dict[str, Any]:
    """Verify what a young child actually read aloud against a known on-screen script via `gemini-4-hydrogen`."""
    if not file_path.is_file():
        raise FileNotFoundError(f"Audio clip not found: {file_path}")

    audio_bytes = file_path.read_bytes()
    if not audio_bytes:
        raise ValueError("Audio clip is empty")
    if len(audio_bytes) > MAX_INLINE_AUDIO_BYTES:
        raise ValueError("Audio clip exceeds 14 MB inline limit")

    key = api_key or load_gemini_api_key()
    if not key:
        raise RuntimeError("No Gemini API key available for reading verification")

    client = genai.Client(api_key=key)
    script_block = (expected_text or "").strip() or "(No script timeline recorded — note any words the child reads aloud.)"

    prompt = (
        "You are verifying whether a 4.5-year-old child accurately read aloud the known on-screen phonics script "
        "in the attached audio recording.\n"
        "Rules:\n"
        "1. Listen strictly to what the CHILD actually pronounces. Ignore adult repetitions or guesses when deciding "
        "whether the child matched the target; set adult_helped=true if an adult prompted or modeled the word.\n"
        "2. Do NOT auto-correct the child's pronunciation to match the expected text. If she says 'sip' for 'ship', "
        "substitutes a short vowel (e.g. 'e'/'i'), drops a sound, or guesses a different word, mark 'mismatch' or "
        "'partial' and record what she actually said in child_actually_said + a brief phonetic note.\n"
        "3. If a target item was never spoken by the child in the audio (silence, only tapping, or only adult voice), "
        "mark status='not_heard' and leave child_actually_said empty. Never fabricate speech.\n"
        "4. Return strict JSON matching the schema.\n\n"
        f"CONTEXT TYPE: {context_type}\n"
        f"KNOWN ON-SCREEN SCRIPT / TIMELINE:\n{script_block}\n"
    )

    config = types.GenerateContentConfig(
        response_mime_type="application/json",
        response_schema=ReadingCheckOutputSchema,
        temperature=0.0,
        thinking_config=types.ThinkingConfig(thinking_level="high"),
    )

    response = client.models.generate_content(
        model=VERIFY_MODEL,
        contents=[
            prompt,
            types.Part.from_bytes(data=audio_bytes, mime_type=mime_type or "audio/webm"),
        ],
        config=config,
    )
    raw_text = (response.text or "").strip()
    parsed = json.loads(raw_text)
    return normalize_reading_check(parsed)


def should_auto_transcribe(duration_ms: int, size_bytes: int) -> bool:
    """Skip auto-verification when explicitly disabled, no API key exists, or clip is tiny."""
    if os.environ.get("READTEACH_DISABLE_AUTO_TRANSCRIBE") == "1":
        return False
    if duration_ms < MIN_AUTO_TRANSCRIBE_DURATION_MS or size_bytes < MIN_AUTO_TRANSCRIBE_BYTES:
        return False
    return bool(load_gemini_api_key())


def transcribe_clip(clip_id: str, child_id: str) -> dict[str, Any]:
    """Run known-script reading verification on a stored clip and persist the JSON result in SQLite."""
    with db_session() as conn:
        row = conn.execute(
            "SELECT * FROM audio_clips WHERE id = ? AND child_id = ?",
            (clip_id, child_id),
        ).fetchone()
        if not row:
            raise KeyError(f"Audio clip '{clip_id}' not found for '{child_id}'")
        row_dict = dict(row)
        file_path = _resolve_clip_path(child_id, str(row_dict["file_path"]))
        mime_type = str(row_dict.get("mime_type") or "audio/webm")
        expected_text = str(row_dict.get("expected_text") or "")
        context_type = str(row_dict.get("context_type") or "reading_session")
        chunk_index = int(row_dict.get("chunk_index") or 0)
        seg_start = int(row_dict.get("segment_start_ms") or 0)
        seg_end = int(row_dict.get("segment_end_ms") or 0)

    if chunk_index > 0 or seg_end > 0:
        header = f"[Segment chunk #{chunk_index + 1}, {seg_start}ms..{seg_end}ms]"
        expected_text = f"{header}\n{expected_text}" if expected_text else header

    try:
        result = verify_reading_clip_file(
            file_path,
            expected_text=expected_text,
            context_type=context_type,
            mime_type=mime_type,
        )
        serialized = json.dumps(result)
        status = "done"
        model = VERIFY_MODEL
    except Exception as exc:
        logger.warning("Reading verification failed for clip %s: %s", clip_id, exc)
        with db_session() as conn:
            conn.execute(
                "UPDATE audio_clips SET transcript_status = 'failed' WHERE id = ? AND child_id = ?",
                (clip_id, child_id),
            )
        return {
            "ok": False,
            "clip_id": clip_id,
            "auto_transcript": "",
            "reading_check": None,
            "transcript_status": "failed",
            "transcript_model": "",
            "error": str(exc),
        }

    with db_session() as conn:
        conn.execute(
            """
            UPDATE audio_clips
            SET auto_transcript = ?, transcript_status = ?, transcript_model = ?
            WHERE id = ? AND child_id = ?
            """,
            (serialized, status, model, clip_id, child_id),
        )

    return {
        "ok": True,
        "clip_id": clip_id,
        "auto_transcript": serialized,
        "reading_check": result,
        "transcript_status": status,
        "transcript_model": model,
    }


def transcribe_clip_background(clip_id: str, child_id: str) -> None:
    """Safe BackgroundTasks wrapper that never raises."""
    try:
        transcribe_clip(clip_id, child_id)
    except Exception as exc:
        logger.warning("Background reading verification error for clip %s: %s", clip_id, exc)
