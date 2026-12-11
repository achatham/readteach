"""Automatic speech-to-text transcription using Google's Gemini Transcribe 1 (`gemini-transcribe-1`).

Runs asynchronously after reading/Showtime audio clip uploads so Parent Lab gets
fast, speaker-diarized transcripts (~3s for 2 min audio) while keeping raw audio
intact for the multimodal `gemini-3.8-flash` Pedagogical Judge.
"""

from __future__ import annotations

import json
import logging
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from google import genai

from backend.db import db_session, get_clips_dir
from backend.judge import load_gemini_api_key

logger = logging.getLogger(__name__)

TRANSCRIBE_MODEL = "gemini-transcribe-1"
INTERACTIONS_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/interactions"
MIN_AUTO_TRANSCRIBE_DURATION_MS = 400
MIN_AUTO_TRANSCRIBE_BYTES = 1000


def _resolve_clip_path(child_id: str, file_path_str: str) -> Path:
    clips_root = get_clips_dir().resolve()
    filename = Path(file_path_str).name
    target = (clips_root / child_id / filename).resolve()
    if not target.is_relative_to(clips_root):
        raise ValueError(f"Clip path escapes clips root: {file_path_str}")
    return target


def format_diarized_transcript(response_json: dict[str, Any]) -> str:
    """Format `v1beta/interactions` transcription output into readable speaker turns."""
    steps = response_json.get("steps") or response_json.get("outputs") or []
    if not steps:
        return ""

    content_items = steps[0].get("content") or []
    if not content_items:
        return ""

    first = content_items[0]
    raw_text = str(first.get("text") or "").strip()
    annotations = first.get("annotations") or []

    speaker_ids: list[str] = []
    turns: list[list[str]] = []
    for ann in annotations:
        if not isinstance(ann, dict):
            continue
        spk = str(ann.get("speaker") or "").strip()
        seg = str(ann.get("text") or "").strip()
        if not seg:
            continue
        if spk and spk not in speaker_ids:
            speaker_ids.append(spk)
        label = f"Speaker {speaker_ids.index(spk) + 1}" if spk else ""
        if turns and turns[-1][0] == label:
            turns[-1][1] = f"{turns[-1][1]} {seg}"
        else:
            turns.append([label, seg])

    # If multiple speakers were detected, return clean line-per-turn diarized transcript
    if len(speaker_ids) >= 2 and turns:
        return "\n".join(f"{label}: {text}" if label else text for label, text in turns).strip()

    return raw_text


def transcribe_audio_file(
    file_path: Path,
    mime_type: str = "audio/webm",
    api_key: str | None = None,
) -> str:
    """Transcribe an audio file via `gemini-transcribe-1` (verbatim + speaker diarization)."""
    if not file_path.is_file():
        raise FileNotFoundError(f"Audio clip not found: {file_path}")

    key = api_key or load_gemini_api_key()
    if not key:
        raise RuntimeError("No Gemini API key available for transcription")

    client = genai.Client(api_key=key, http_options={"api_version": "v1beta"})
    uploaded = client.files.upload(file=str(file_path))
    try:
        payload = {
            "model": f"models/{TRANSCRIBE_MODEL}",
            "input": [
                {
                    "type": "audio",
                    "uri": uploaded.uri,
                    "mime_type": uploaded.mime_type or mime_type or "audio/webm",
                }
            ],
            "generation_config": {
                "transcription_config": {
                    "language_codes": ["en-US"],
                    "mode": {
                        "type": "verbatim",
                        "diarization_mode": "speaker",
                    },
                }
            },
        }
        req = urllib.request.Request(
            INTERACTIONS_ENDPOINT,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "x-goog-api-key": key,
                "Content-Type": "application/json",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=120) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return format_diarized_transcript(data)
    finally:
        try:
            if getattr(uploaded, "name", None):
                client.files.delete(name=uploaded.name)
        except Exception:
            pass


def should_auto_transcribe(duration_ms: int, size_bytes: int) -> bool:
    """Skip auto-transcription when explicitly disabled, no API key exists, or clip is tiny."""
    if os.environ.get("READTEACH_DISABLE_AUTO_TRANSCRIBE") == "1":
        return False
    if duration_ms < MIN_AUTO_TRANSCRIBE_DURATION_MS or size_bytes < MIN_AUTO_TRANSCRIBE_BYTES:
        return False
    return bool(load_gemini_api_key())


def transcribe_clip(clip_id: str, child_id: str) -> dict[str, Any]:
    """Transcribe a stored audio clip and persist the result in SQLite."""
    with db_session() as conn:
        row = conn.execute(
            "SELECT * FROM audio_clips WHERE id = ? AND child_id = ?",
            (clip_id, child_id),
        ).fetchone()
        if not row:
            raise KeyError(f"Audio clip '{clip_id}' not found for '{child_id}'")
        file_path = _resolve_clip_path(child_id, str(row["file_path"]))
        mime_type = str(row["mime_type"] or "audio/webm")

    try:
        transcript = transcribe_audio_file(file_path, mime_type=mime_type)
        status = "done"
        model = TRANSCRIBE_MODEL
    except Exception as exc:
        logger.warning("Transcription failed for clip %s: %s", clip_id, exc)
        with db_session() as conn:
            conn.execute(
                "UPDATE audio_clips SET transcript_status = 'failed' WHERE id = ? AND child_id = ?",
                (clip_id, child_id),
            )
        return {
            "ok": False,
            "clip_id": clip_id,
            "auto_transcript": "",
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
            (transcript, status, model, clip_id, child_id),
        )

    return {
        "ok": True,
        "clip_id": clip_id,
        "auto_transcript": transcript,
        "transcript_status": status,
        "transcript_model": model,
    }


def transcribe_clip_background(clip_id: str, child_id: str) -> None:
    """Safe BackgroundTasks wrapper that never raises."""
    try:
        transcribe_clip(clip_id, child_id)
    except Exception as exc:
        logger.warning("Background transcription error for clip %s: %s", clip_id, exc)
