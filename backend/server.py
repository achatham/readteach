"""FastAPI application serving ReadQuest Chapter 1 API, Range-capable media, clips, and SPA."""

from __future__ import annotations

import json
import mimetypes
import os
import re
import sqlite3
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Iterator

from fastapi import BackgroundTasks, FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from backend import engine, judge, reward_videos, signals, solo, srs
from backend.curriculum import (
    BOOK_BY_ID,
    COMPANION_IDS,
    MINI_BOOKS,
    NODE_BY_ID,
    PROP_IDS,
    build_book_payload,
)
from backend.db import (
    INITIAL_SKILLS,
    PROJECT_ROOT,
    db_session,
    get_clips_dir,
    get_db_path,
    get_media_dir,
    init_db,
    utc_now_iso,
)

VALID_SKILL_IDS = frozenset(s[0] for s in INITIAL_SKILLS)
SAFE_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")
MAX_AUDIO_CLIP_BYTES = 15 * 1024 * 1024
EXT_BY_MIME = {
    "audio/webm": "webm",
    "audio/webm;codecs=opus": "webm",
    "video/webm": "webm",
    "audio/mp4": "m4a",
    "audio/x-m4a": "m4a",
    "audio/aac": "aac",
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/ogg": "ogg",
    "audio/mpeg": "mp3",
}
MIME_BY_EXT = {
    ".webm": "audio/webm",
    ".m4a": "audio/mp4",
    ".mp4": "video/mp4",
    ".wav": "audio/wav",
    ".ogg": "audio/ogg",
    ".mp3": "audio/mpeg",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".svg": "image/svg+xml",
    ".ttf": "font/ttf",
    ".webmanifest": "application/manifest+json",
    ".js": "application/javascript",
    ".mjs": "application/javascript",
    ".css": "text/css",
    ".html": "text/html",
    ".json": "application/json",
    ".ico": "image/x-icon",
    ".txt": "text/plain",
}

_INITIALIZED_DB_PATHS: set[str] = set()


def _ensure_db_ready() -> None:
    """Ensure the active READTEACH_DB_PATH has been initialized and seeded."""
    db_path = get_db_path()
    key = str(db_path.resolve())
    if key not in _INITIALIZED_DB_PATHS or not db_path.exists():
        init_db(db_path)
        _INITIALIZED_DB_PATHS.add(key)


def get_frontend_dist_dir() -> Path:
    raw = os.environ.get("READTEACH_FRONTEND_DIST")
    if raw:
        return Path(raw)
    return PROJECT_ROOT / "frontend" / "dist"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    _ensure_db_ready()
    reward_videos.trigger_startup_refill_if_needed("reader")
    yield


app = FastAPI(title="ReadQuest Chapter 1 API", version="0.1.0", lifespan=lifespan)


@app.middleware("http")
async def db_init_middleware(request: Request, call_next):
    if request.url.path.startswith("/api/"):
        _ensure_db_ready()
    return await call_next(request)


# ---------------------------------------------------------------------------
# Request Schemas
# ---------------------------------------------------------------------------

class CompanionUpdateRequest(BaseModel):
    avatar_id: str | None = None
    equipped_props: list[str] | None = None


class TrialCreateRequest(BaseModel):
    session_id: str
    node_id: str
    skill_id: str
    activity_type: str
    target_word: str
    prompt_text: str = ""
    scaffold_level: int = Field(ge=0, le=3)
    response_json: dict[str, Any] | None = Field(default_factory=dict)
    correct: bool
    rt_ms: int | None = None
    first_tap_ms: int | None = None
    distractor_chosen: str | None = None
    audio_clip_id: str | None = None
    mode: str = "together"
    solo_game_type: str = ""
    signal_key: str = ""
    hasty_tap: bool | None = None


class LessonStartRequest(BaseModel):
    resume: bool = True


class LessonCompleteRequest(BaseModel):
    session_id: str | None = None
    completion_mode: str = "auto"
    resume_index: int = Field(default=0, ge=0)
    items_completed: int | None = Field(default=None, ge=0)
    items_total: int | None = Field(default=None, ge=0)
    parent_note: str = ""


class ShowtimePageRequest(BaseModel):
    session_id: str
    page_num: int = Field(ge=1, le=10)
    page_text: str
    adult_rating: str
    missed_words: list[str] | None = Field(default_factory=list)
    audio_clip_id: str | None = None
    human_transcript: str = ""
    turn_role: str = "child"
    skipped: bool = False


class UiEventItem(BaseModel):
    session_id: str = ""
    mode: str = "together"
    node_id: str = ""
    screen: str = ""
    event_type: str
    target_id: str = ""
    client_seq: int = 0
    client_ts_ms: int = 0
    duration_ms: int | None = None
    payload: dict[str, Any] | None = Field(default_factory=dict)


class UiEventsBatchRequest(BaseModel):
    events: list[UiEventItem] = Field(default_factory=list, max_length=200)


class SoloSessionStartRequest(BaseModel):
    game_type: str


class SoloSessionCompleteRequest(BaseModel):
    items_completed: int = Field(default=0, ge=0)
    correct_count: int = Field(default=0, ge=0)
    hasty_count: int = Field(default=0, ge=0)
    abandoned: bool = False


class StickerPlaceRequest(BaseModel):
    reward_id: str
    placed_x: float
    placed_y: float


class ClipPatchRequest(BaseModel):
    human_label_text: str | None = None
    adult_verdict: str | None = None


class SkillOverrideRequest(BaseModel):
    scaffold_level: int | None = None
    extra_rep_weight: float | None = None
    unlock_node_id: str | None = None
    unlock_all: bool | None = None


class SrsReviewRequest(BaseModel):
    card_id: str
    rating: str
    plan_id: int | None = None
    session_id: str = ""
    scaffold_level: int | None = Field(default=None, ge=0, le=3)
    rt_ms: int | None = None
    used_slider: bool = False
    used_audio_hint: bool = False
    source: str = "card_adult"
    child_actually_said: str = ""
    phonetic_note: str = ""
    audio_clip_id: str | None = None


class SrsCompleteRequest(BaseModel):
    plan_id: int | None = None
    session_id: str | None = None
    completion_mode: str = "full"
    cards_completed: int | None = Field(default=None, ge=0)


class SrsCardUpsertRequest(BaseModel):
    word: str
    card_type: str | None = None
    active: bool = True


class SrsRewardStartRequest(BaseModel):
    session_id: str = ""
    words: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Range File Streaming Helper
# ---------------------------------------------------------------------------

def _iter_file_range(file_path: Path, start: int, end: int, chunk_size: int = 65536) -> Iterator[bytes]:
    remaining = end - start + 1
    with file_path.open("rb") as fh:
        fh.seek(start)
        while remaining > 0:
            data = fh.read(min(chunk_size, remaining))
            if not data:
                break
            remaining -= len(data)
            yield data


def _guess_media_type(file_path: Path) -> str:
    ext = file_path.suffix.lower()
    if ext in MIME_BY_EXT:
        return MIME_BY_EXT[ext]
    guessed, _ = mimetypes.guess_type(str(file_path))
    return guessed or "application/octet-stream"


def _serve_range_file(
    request: Request,
    file_path: Path,
    cache_control: str | None = None,
) -> Response:
    """Serve a file with HTTP 206 Range support and HEAD support."""
    if not file_path.is_file():
        raise HTTPException(status_code=404, detail="File not found")

    file_size = file_path.stat().st_size
    media_type = _guess_media_type(file_path)
    base_headers: dict[str, str] = {"Accept-Ranges": "bytes"}
    if cache_control:
        base_headers["Cache-Control"] = cache_control

    range_header = request.headers.get("range")
    if range_header:
        m = re.match(r"^bytes=(\d*)-(\d*)$", range_header.strip())
        if not m or (m.group(1) == "" and m.group(2) == ""):
            raise HTTPException(
                status_code=416,
                detail="Invalid Range header",
                headers={"Content-Range": f"bytes */{file_size}"},
            )
        start_s, end_s = m.group(1), m.group(2)
        if file_size == 0:
            raise HTTPException(
                status_code=416,
                detail="Empty file range",
                headers={"Content-Range": "bytes */0"},
            )
        if start_s == "":
            # Suffix byte range: bytes=-N
            suffix_len = int(end_s)
            if suffix_len <= 0:
                raise HTTPException(
                    status_code=416,
                    detail="Invalid suffix range",
                    headers={"Content-Range": f"bytes */{file_size}"},
                )
            start = max(0, file_size - suffix_len)
            end = file_size - 1
        else:
            start = int(start_s)
            end = int(end_s) if end_s != "" else file_size - 1
            if start >= file_size or end < start:
                raise HTTPException(
                    status_code=416,
                    detail="Requested range not satisfiable",
                    headers={"Content-Range": f"bytes */{file_size}"},
                )
            end = min(end, file_size - 1)

        content_length = end - start + 1
        headers = {
            **base_headers,
            "Content-Range": f"bytes {start}-{end}/{file_size}",
            "Content-Length": str(content_length),
        }
        if request.method == "HEAD":
            return Response(status_code=206, headers=headers, media_type=media_type)
        return StreamingResponse(
            _iter_file_range(file_path, start, end),
            status_code=206,
            headers=headers,
            media_type=media_type,
        )

    headers = {**base_headers, "Content-Length": str(file_size)}
    if request.method == "HEAD":
        return Response(status_code=200, headers=headers, media_type=media_type)
    return FileResponse(file_path, media_type=media_type, headers=headers)


# ---------------------------------------------------------------------------
# API Endpoints (CONTRACT.md §5)
# ---------------------------------------------------------------------------

@app.get("/api/health")
def get_health() -> dict[str, Any]:
    return {"ok": True, "version": "0.1.0"}


@app.get("/api/profiles")
def list_profiles() -> dict[str, Any]:
    with db_session() as conn:
        rows = conn.execute(
            "SELECT id, name, avatar_id, equipped_props, stars, COALESCE(solo_stars, 0) AS solo_stars FROM profiles ORDER BY CASE id WHEN 'reader' THEN 0 ELSE 1 END, id"
        ).fetchall()
        profiles = [
            {
                "id": r["id"],
                "name": r["name"],
                "avatar_id": r["avatar_id"],
                "equipped_props": json.loads(r["equipped_props"] or "[]"),
                "stars": int(r["stars"]),
                "solo_stars": int(r["solo_stars"]),
            }
            for r in rows
        ]
    return {"profiles": profiles}


@app.post("/api/profiles/{child_id}/companion")
def update_companion(child_id: str, body: CompanionUpdateRequest) -> dict[str, Any]:
    with db_session() as conn:
        prof = conn.execute("SELECT * FROM profiles WHERE id = ?", (child_id,)).fetchone()
        if not prof:
            raise HTTPException(status_code=404, detail=f"Profile '{child_id}' not found")

        avatar_id = prof["avatar_id"]
        if body.avatar_id is not None:
            if body.avatar_id not in COMPANION_IDS:
                raise HTTPException(status_code=400, detail=f"Invalid avatar_id '{body.avatar_id}'")
            avatar_id = body.avatar_id

        equipped = json.loads(prof["equipped_props"] or "[]")
        if body.equipped_props is not None:
            invalid = [p for p in body.equipped_props if p not in PROP_IDS]
            if invalid:
                raise HTTPException(status_code=400, detail=f"Invalid equipped_props: {invalid}")
            equipped = list(dict.fromkeys(body.equipped_props))

        conn.execute(
            "UPDATE profiles SET avatar_id = ?, equipped_props = ? WHERE id = ?",
            (avatar_id, json.dumps(equipped), child_id),
        )
        return {
            "id": prof["id"],
            "name": prof["name"],
            "avatar_id": avatar_id,
            "equipped_props": equipped,
            "stars": int(prof["stars"]),
        }


@app.get("/api/profiles/{child_id}/map")
def get_profile_map(child_id: str) -> dict[str, Any]:
    try:
        return engine.get_map_payload(child_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/profiles/{child_id}/reward-videos")
def get_profile_reward_videos(child_id: str) -> dict[str, Any]:
    try:
        return engine.get_reward_videos(child_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/profiles/{child_id}/reward-videos/refill")
def refill_profile_reward_videos(
    child_id: str,
    background_tasks: BackgroundTasks,
    target_unviewed: int = reward_videos.REWARD_VIDEO_REFILL_TARGET,
) -> dict[str, Any]:
    try:
        current = engine.get_reward_videos(child_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    queued = False
    if reward_videos.auto_generation_enabled():
        background_tasks.add_task(
            reward_videos.refill_reward_videos_background,
            child_id,
            target_unviewed=max(1, min(10, int(target_unviewed))),
        )
        queued = True
    return {
        "ok": True,
        "queued": queued,
        "remaining_count": current["remaining_count"],
        "generating_count": current["generating_count"],
        "total_count": current["total_count"],
    }


@app.post("/api/profiles/{child_id}/lessons/{node_id}/start")
def start_profile_lesson(
    child_id: str,
    node_id: str,
    body: LessonStartRequest | None = None,
) -> dict[str, Any]:
    try:
        resume = body.resume if body is not None else True
        return engine.start_lesson(child_id, node_id, resume=resume)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@app.post("/api/profiles/{child_id}/trials")
def create_trial(child_id: str, body: TrialCreateRequest) -> dict[str, Any]:
    try:
        return engine.record_trial(child_id, body.model_dump())
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/profiles/{child_id}/lessons/{node_id}/complete")
def complete_profile_lesson(
    child_id: str,
    node_id: str,
    background_tasks: BackgroundTasks,
    body: LessonCompleteRequest | None = None,
) -> dict[str, Any]:
    try:
        result = engine.complete_lesson(
            child_id,
            node_id,
            session_id=body.session_id if body else None,
            completion_mode=body.completion_mode if body else "auto",
            resume_index=body.resume_index if body else 0,
            items_completed=body.items_completed if body else None,
            items_total=body.items_total if body else None,
            parent_note=body.parent_note if body else "",
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    gen_reward_id = result.pop("_reward_needs_generation_id", None)
    needs_refill = bool(result.pop("_reward_needs_refill", False))
    needs_video_refill = bool(result.pop("_reward_video_needs_refill", False))
    if gen_reward_id:
        background_tasks.add_task(srs.generate_srs_reward_image_background, gen_reward_id, child_id)
    if needs_refill:
        background_tasks.add_task(srs.refill_srs_reward_buffer_background, child_id)
    if needs_video_refill and reward_videos.auto_generation_enabled():
        background_tasks.add_task(reward_videos.refill_reward_videos_background, child_id)
    if result.get("judge_queued"):
        background_tasks.add_task(judge.run_judgment, child_id)
    return result


@app.post("/api/profiles/{child_id}/showtime/{book_id}/page")
def log_showtime_page(child_id: str, book_id: str, body: ShowtimePageRequest) -> dict[str, Any]:
    if book_id not in BOOK_BY_ID:
        raise HTTPException(status_code=404, detail=f"Unknown book_id '{book_id}'")
    if body.adult_rating not in {"got_it", "helped", "tricky", "auto"}:
        raise HTTPException(
            status_code=400,
            detail="adult_rating must be 'got_it', 'helped', 'tricky', or 'auto'",
        )
    if body.turn_role not in {"child", "parent_turn", "shared"}:
        raise HTTPException(status_code=400, detail="turn_role must be 'child', 'parent_turn', or 'shared'")

    now = utc_now_iso()
    with db_session() as conn:
        prof = conn.execute("SELECT id FROM profiles WHERE id = ?", (child_id,)).fetchone()
        if not prof:
            raise HTTPException(status_code=404, detail=f"Profile '{child_id}' not found")

        cur = conn.execute(
            """
            INSERT INTO showtime_pages (
                child_id, session_id, book_id, page_num, page_text,
                adult_rating, missed_words_json, audio_clip_id, human_transcript,
                turn_role, skipped, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                child_id,
                body.session_id,
                book_id,
                body.page_num,
                body.page_text,
                body.adult_rating,
                json.dumps(body.missed_words or []),
                body.audio_clip_id,
                body.human_transcript,
                body.turn_role,
                1 if body.skipped else 0,
                now,
            ),
        )
        page_id = int(cur.lastrowid)

        if body.audio_clip_id:
            verdict = "got_it" if body.adult_rating == "got_it" else body.adult_rating
            conn.execute(
                """
                UPDATE audio_clips
                SET adult_verdict = CASE WHEN adult_verdict = '' THEN ? ELSE adult_verdict END,
                    human_label_text = CASE WHEN human_label_text = '' AND ? != '' THEN ? ELSE human_label_text END
                WHERE id = ? AND child_id = ?
                """,
                (verdict, body.human_transcript, body.human_transcript, body.audio_clip_id, child_id),
            )

    return {
        "ok": True,
        "page_id": page_id,
        "book_id": book_id,
        "page_num": body.page_num,
        "adult_rating": body.adult_rating,
        "turn_role": body.turn_role,
        "skipped": body.skipped,
    }


@app.post("/api/profiles/{child_id}/events")
def ingest_ui_events(child_id: str, body: UiEventsBatchRequest) -> dict[str, Any]:
    if len(body.events) > 200:
        raise HTTPException(status_code=400, detail="Maximum 200 events per batch")
    now = utc_now_iso()
    with db_session() as conn:
        prof = conn.execute("SELECT id FROM profiles WHERE id = ?", (child_id,)).fetchone()
        if not prof:
            raise HTTPException(status_code=404, detail=f"Profile '{child_id}' not found")

        if not body.events:
            return {"ok": True, "inserted": 0}

        rows = [
            (
                child_id,
                str(ev.session_id or ""),
                str(ev.mode or "together"),
                str(ev.node_id or ""),
                str(ev.screen or ""),
                str(ev.event_type),
                str(ev.target_id or ""),
                int(ev.client_seq),
                int(ev.client_ts_ms),
                int(ev.duration_ms) if ev.duration_ms is not None else None,
                json.dumps(ev.payload or {}),
                now,
            )
            for ev in body.events
        ]
        before = conn.total_changes
        conn.executemany(
            """
            INSERT OR IGNORE INTO ui_events (
                child_id, session_id, mode, node_id, screen, event_type,
                target_id, client_seq, client_ts_ms, duration_ms, payload_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )
        inserted = conn.total_changes - before

    return {"ok": True, "inserted": inserted}


@app.post("/api/profiles/{child_id}/audio/clips")
async def upload_audio_clip(
    child_id: str,
    file: UploadFile = File(...),
    session_id: str = Form(""),
    node_id: str = Form(""),
    context_type: str = Form("qa_trial"),
    expected_text: str = Form(""),
    duration_ms: int = Form(0),
    chunk_index: int = Form(0),
    is_final: bool = Form(True),
    segment_start_ms: int = Form(0),
    segment_end_ms: int = Form(0),
    mode: str = Form("together"),
    client_clip_key: str = Form(""),
) -> dict[str, Any]:
    if not SAFE_ID_RE.match(child_id):
        raise HTTPException(status_code=400, detail="Invalid child_id")
    if context_type not in {"qa_trial", "showtime_page", "reading_session", "showtime_session", "srs_session", "solo_session"}:
        raise HTTPException(status_code=400, detail="Invalid context_type")

    clean_mode = (mode or "together").strip().lower()
    if clean_mode not in {"together", "solo"}:
        clean_mode = "together"
    clean_clip_key = (client_clip_key or "").strip()[:128]

    with db_session() as conn:
        prof = conn.execute("SELECT id FROM profiles WHERE id = ?", (child_id,)).fetchone()
        if not prof:
            raise HTTPException(status_code=404, detail=f"Profile '{child_id}' not found")
        if clean_clip_key:
            existing = conn.execute(
                "SELECT id, file_path, playback_url FROM audio_clips WHERE child_id = ? AND client_clip_key = ? LIMIT 1",
                (child_id, clean_clip_key),
            ).fetchone()
            if existing:
                return {
                    "clip_id": existing["id"],
                    "file_path": existing["file_path"],
                    "playback_url": existing["playback_url"],
                    "transcript_queued": False,
                    "deduplicated": True,
                }

    chunks: list[bytes] = []
    total_bytes = 0
    while True:
        chunk = await file.read(1024 * 1024)
        if not chunk:
            break
        total_bytes += len(chunk)
        if total_bytes > MAX_AUDIO_CLIP_BYTES:
            raise HTTPException(status_code=413, detail="Audio clip exceeds 15 MB limit")
        chunks.append(chunk)
    raw_bytes = b"".join(chunks)
    content_type = (file.content_type or "audio/webm").split(";")[0].strip().lower()
    orig_ext = Path(file.filename or "").suffix.lower().lstrip(".")
    if orig_ext in {"webm", "mp4", "m4a", "wav", "ogg", "mp3", "aac"}:
        ext = orig_ext
    else:
        ext = EXT_BY_MIME.get(content_type, "webm")

    clip_id = str(uuid.uuid4())
    filename = f"{clip_id}.{ext}"

    clips_root = get_clips_dir().resolve()
    child_dir = (clips_root / child_id).resolve()
    if not child_dir.is_relative_to(clips_root):
        raise HTTPException(status_code=400, detail="Invalid clip directory")
    child_dir.mkdir(parents=True, exist_ok=True)
    dest_path = (child_dir / filename).resolve()
    if not dest_path.is_relative_to(child_dir):
        raise HTTPException(status_code=400, detail="Invalid clip filename")
    dest_path.write_bytes(raw_bytes)

    rel_file_path = f"clips/{child_id}/{filename}"
    playback_url = f"/api/clips/{child_id}/{filename}"
    mime_type = MIME_BY_EXT.get(f".{ext}", content_type or "audio/webm")
    clean_duration_ms = max(0, int(duration_ms))
    now = utc_now_iso()

    try:
        with db_session() as conn:
            conn.execute(
                """
                INSERT INTO audio_clips (
                    id, child_id, session_id, node_id, context_type, expected_text,
                    file_path, playback_url, mime_type, duration_ms, transcript_status,
                    chunk_index, is_final, segment_start_ms, segment_end_ms, mode, client_clip_key,
                    created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    clip_id,
                    child_id,
                    session_id,
                    node_id,
                    context_type,
                    expected_text,
                    rel_file_path,
                    playback_url,
                    mime_type,
                    clean_duration_ms,
                    "",
                    max(0, int(chunk_index)),
                    1 if is_final else 0,
                    max(0, int(segment_start_ms)),
                    max(0, int(segment_end_ms)),
                    clean_mode,
                    clean_clip_key,
                    now,
                ),
            )
    except sqlite3.IntegrityError:
        dest_path.unlink(missing_ok=True)
        if clean_clip_key:
            with db_session() as conn:
                existing = conn.execute(
                    "SELECT id, file_path, playback_url FROM audio_clips WHERE child_id = ? AND client_clip_key = ? LIMIT 1",
                    (child_id, clean_clip_key),
                ).fetchone()
                if existing:
                    return {
                        "clip_id": existing["id"],
                        "file_path": existing["file_path"],
                        "playback_url": existing["playback_url"],
                        "transcript_queued": False,
                        "deduplicated": True,
                    }
        raise

    return {
        "clip_id": clip_id,
        "file_path": rel_file_path,
        "playback_url": playback_url,
        "transcript_queued": False,
    }


@app.api_route("/api/clips/{child_id}/{filename}", methods=["GET", "HEAD"])
def get_audio_clip(child_id: str, filename: str, request: Request) -> Response:
    if not SAFE_ID_RE.match(child_id):
        raise HTTPException(status_code=400, detail="Invalid child_id")
    clips_root = get_clips_dir().resolve()
    target = (clips_root / child_id / filename).resolve()
    if not target.is_relative_to(clips_root) or target.parent.name != child_id:
        raise HTTPException(status_code=400, detail="Invalid clip path")
    return _serve_range_file(request, target)


@app.get("/api/profiles/{child_id}/books")
def get_profile_books(child_id: str) -> dict[str, Any]:
    with db_session() as conn:
        prof = conn.execute("SELECT id FROM profiles WHERE id = ?", (child_id,)).fetchone()
        if not prof:
            raise HTTPException(status_code=404, detail=f"Profile '{child_id}' not found")
        unlocks = {
            r["book_id"]: bool(r["unlocked"])
            for r in conn.execute(
                "SELECT book_id, unlocked FROM book_unlocks WHERE child_id = ?", (child_id,)
            ).fetchall()
        }
        scaffolds = {
            r["skill_id"]: int(r["scaffold_level"])
            for r in conn.execute(
                "SELECT skill_id, scaffold_level FROM skill_state WHERE child_id = ?", (child_id,)
            ).fetchall()
        }

    books = [
        build_book_payload(
            b["book_id"],
            scaffold_level=scaffolds.get(b["skill_id"], 3),
            unlocked=unlocks.get(b["book_id"], False),
            skill_scaffolds=scaffolds,
        )
        for b in MINI_BOOKS
    ]
    return {"books": books}


@app.get("/api/books/{book_id}")
def get_single_book(book_id: str, scaffold_level: int = 3, child_id: str | None = None) -> dict[str, Any]:
    if book_id not in BOOK_BY_ID:
        raise HTTPException(status_code=404, detail=f"Unknown book_id '{book_id}'")
    if child_id:
        with db_session() as conn:
            prof = conn.execute("SELECT id FROM profiles WHERE id = ?", (child_id,)).fetchone()
            if not prof:
                raise HTTPException(status_code=404, detail=f"Profile '{child_id}' not found")
            scaffolds = {
                r["skill_id"]: int(r["scaffold_level"])
                for r in conn.execute(
                    "SELECT skill_id, scaffold_level FROM skill_state WHERE child_id = ?", (child_id,)
                ).fetchall()
            }
            b_row = conn.execute(
                "SELECT unlocked FROM book_unlocks WHERE child_id = ? AND book_id = ?",
                (child_id, book_id),
            ).fetchone()
            return build_book_payload(
                book_id,
                scaffold_level=scaffold_level,
                unlocked=bool(b_row and b_row["unlocked"]),
                skill_scaffolds=scaffolds,
            )
    return build_book_payload(book_id, scaffold_level=scaffold_level, unlocked=True)


@app.post("/api/profiles/{child_id}/stickers/place")
def place_sticker(child_id: str, body: StickerPlaceRequest) -> dict[str, Any]:
    x = max(0.0, min(1.0, float(body.placed_x)))
    y = max(0.0, min(1.0, float(body.placed_y)))
    with db_session() as conn:
        cur = conn.execute(
            """
            UPDATE rewards
            SET placed_x = ?, placed_y = ?
            WHERE id = ? AND child_id = ? AND reward_type = 'sticker'
            """,
            (x, y, body.reward_id, child_id),
        )
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Sticker reward not found")
    return {"ok": True}


@app.get("/api/profiles/{child_id}/lab/overview")
def get_lab_overview(child_id: str) -> dict[str, Any]:
    with db_session() as conn:
        prof = conn.execute("SELECT * FROM profiles WHERE id = ?", (child_id,)).fetchone()
        if not prof:
            raise HTTPException(status_code=404, detail=f"Profile '{child_id}' not found")

        skills = engine.get_skills_summary(conn, child_id)

        conf_rows = conn.execute(
            """
            SELECT confusion_tag AS pair, COUNT(*) AS count
            FROM trials
            WHERE child_id = ? AND correct = 0 AND confusion_tag IS NOT NULL AND confusion_tag != ''
            GROUP BY confusion_tag
            ORDER BY count DESC, pair ASC
            """,
            (child_id,),
        ).fetchall()
        confusions = [{"pair": r["pair"], "count": int(r["count"])} for r in conf_rows]

        trial_counts = conn.execute(
            """
            SELECT COUNT(*) AS total_cnt, COALESCE(SUM(hasty_tap), 0) AS hasty_cnt
            FROM trials
            WHERE child_id = ?
            """,
            (child_id,),
        ).fetchone()

        judgment_rows = conn.execute(
            """
            SELECT id, created_at, model_id, summary_text, skill_adjustments_json, recommended_words_json,
                   COALESCE(phonetic_signals_json, '[]') AS phonetic_signals_json,
                   COALESCE(word_observations_json, '[]') AS word_observations_json,
                   ready_to_advance,
                   COALESCE(mastery_rationale, '') AS mastery_rationale
            FROM llm_judgments
            WHERE child_id = ?
            ORDER BY id DESC
            LIMIT 10
            """,
            (child_id,),
        ).fetchall()
        judgments = [
            {
                "id": int(r["id"]),
                "created_at": r["created_at"],
                "model_id": r["model_id"],
                "summary_text": r["summary_text"],
                "skill_adjustments": json.loads(r["skill_adjustments_json"] or "{}"),
                "recommended_words": json.loads(r["recommended_words_json"] or "[]"),
                "phonetic_signals": json.loads(r["phonetic_signals_json"] or "[]"),
                "word_observations": json.loads(r["word_observations_json"] or "[]"),
                "ready_to_advance": None if r["ready_to_advance"] is None else bool(r["ready_to_advance"]),
                "mastery_rationale": str(r["mastery_rationale"] or ""),
            }
            for r in judgment_rows
        ]

        clip_rows = conn.execute(
            """
            SELECT id, node_id, context_type, expected_text, playback_url,
                   duration_ms, human_label_text, adult_verdict,
                   COALESCE(chunk_index, 0) AS chunk_index,
                   COALESCE(is_final, 1) AS is_final,
                   COALESCE(segment_start_ms, 0) AS segment_start_ms,
                   COALESCE(segment_end_ms, 0) AS segment_end_ms,
                   COALESCE(mode, 'together') AS mode,
                   created_at
            FROM audio_clips
            WHERE child_id = ?
            ORDER BY created_at DESC
            LIMIT 100
            """,
            (child_id,),
        ).fetchall()
        clips = [
            {
                "id": r["id"],
                "node_id": r["node_id"],
                "context_type": r["context_type"],
                "expected_text": r["expected_text"],
                "playback_url": r["playback_url"],
                "duration_ms": int(r["duration_ms"]),
                "human_label_text": r["human_label_text"],
                "adult_verdict": r["adult_verdict"],
                "chunk_index": int(r["chunk_index"]),
                "is_final": bool(r["is_final"]),
                "segment_start_ms": int(r["segment_start_ms"]),
                "segment_end_ms": int(r["segment_end_ms"]),
                "mode": r["mode"],
                "created_at": r["created_at"],
            }
            for r in clip_rows
        ]

        learner_signals = signals.get_signals_summary(conn, child_id, limit=25)
        ui_events_count = int(
            conn.execute(
                "SELECT COUNT(*) AS cnt FROM ui_events WHERE child_id = ?",
                (child_id,),
            ).fetchone()["cnt"]
        )
        solo_stars = int(prof["solo_stars"] or 0)

        return {
            "profile": {
                "id": prof["id"],
                "name": prof["name"],
                "avatar_id": prof["avatar_id"],
                "equipped_props": json.loads(prof["equipped_props"] or "[]"),
                "stars": int(prof["stars"]),
                "solo_stars": solo_stars,
            },
            "skills": skills,
            "confusions": confusions,
            "recent_trials_count": int(trial_counts["total_cnt"]),
            "hasty_taps_count": int(trial_counts["hasty_cnt"]),
            "judgments": judgments,
            "clips": clips,
            "learner_signals": learner_signals,
            "solo_stars": solo_stars,
            "ui_events_count": ui_events_count,
        }


@app.post("/api/profiles/{child_id}/lab/judge")
def run_lab_judge(child_id: str) -> dict[str, Any]:
    try:
        return judge.run_judgment(child_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.patch("/api/profiles/{child_id}/lab/clips/{clip_id}")
def patch_lab_clip(child_id: str, clip_id: str, body: ClipPatchRequest) -> dict[str, Any]:
    with db_session() as conn:
        row = conn.execute(
            "SELECT * FROM audio_clips WHERE id = ? AND child_id = ?",
            (clip_id, child_id),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Clip not found")

        human_label = body.human_label_text if body.human_label_text is not None else row["human_label_text"]
        verdict = body.adult_verdict if body.adult_verdict is not None else row["adult_verdict"]
        conn.execute(
            "UPDATE audio_clips SET human_label_text = ?, adult_verdict = ? WHERE id = ? AND child_id = ?",
            (human_label, verdict, clip_id, child_id),
        )
    return {"ok": True}


@app.post("/api/profiles/{child_id}/lab/skills/{skill_id}")
def override_lab_skill(child_id: str, skill_id: str, body: SkillOverrideRequest) -> dict[str, Any]:
    if skill_id not in VALID_SKILL_IDS:
        raise HTTPException(status_code=404, detail=f"Unknown skill_id '{skill_id}'")

    now = utc_now_iso()
    with db_session() as conn:
        row = conn.execute(
            "SELECT * FROM skill_state WHERE child_id = ? AND skill_id = ?",
            (child_id, skill_id),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail=f"Skill '{skill_id}' for '{child_id}' not found")

        new_scaffold = (
            max(0, min(3, int(body.scaffold_level)))
            if body.scaffold_level is not None
            else int(row["scaffold_level"])
        )
        new_weight = (
            round(max(0.5, min(2.0, float(body.extra_rep_weight))), 3)
            if body.extra_rep_weight is not None
            else float(row["extra_rep_weight"])
        )
        conn.execute(
            """
            UPDATE skill_state
            SET scaffold_level = ?, extra_rep_weight = ?, updated_at = ?
            WHERE child_id = ? AND skill_id = ?
            """,
            (new_scaffold, new_weight, now, child_id, skill_id),
        )

        if body.unlock_all:
            conn.execute(
                "UPDATE node_progress SET status = 'unlocked' WHERE child_id = ? AND status = 'locked'",
                (child_id,),
            )
            conn.execute(
                "UPDATE book_unlocks SET unlocked = 1, unlocked_at = COALESCE(unlocked_at, ?) WHERE child_id = ?",
                (now, child_id),
            )
        elif body.unlock_node_id:
            if body.unlock_node_id not in NODE_BY_ID:
                raise HTTPException(status_code=400, detail=f"Unknown node_id '{body.unlock_node_id}'")
            conn.execute(
                """
                UPDATE node_progress
                SET status = 'unlocked'
                WHERE child_id = ? AND node_id = ? AND status = 'locked'
                """,
                (child_id, body.unlock_node_id),
            )

        updated_skills = {s["skill_id"]: s for s in engine.get_skills_summary(conn, child_id)}
        return {"ok": True, "skill": updated_skills[skill_id]}


@app.get("/api/profiles/{child_id}/lab/export.jsonl")
def export_lab_jsonl(child_id: str) -> StreamingResponse:
    with db_session() as conn:
        prof = conn.execute("SELECT id FROM profiles WHERE id = ?", (child_id,)).fetchone()
        if not prof:
            raise HTTPException(status_code=404, detail=f"Profile '{child_id}' not found")

        clips = conn.execute(
            "SELECT * FROM audio_clips WHERE child_id = ? ORDER BY created_at ASC",
            (child_id,),
        ).fetchall()

        trials_by_clip = {
            r["audio_clip_id"]: dict(r)
            for r in conn.execute(
                "SELECT * FROM trials WHERE child_id = ? AND audio_clip_id IS NOT NULL",
                (child_id,),
            ).fetchall()
        }
        pages_by_clip = {
            r["audio_clip_id"]: dict(r)
            for r in conn.execute(
                "SELECT * FROM showtime_pages WHERE child_id = ? AND audio_clip_id IS NOT NULL",
                (child_id,),
            ).fetchall()
        }

        lines: list[str] = []
        for c in clips:
            cid = c["id"]
            record: dict[str, Any] = {
                "id": cid,
                "child_id": child_id,
                "session_id": c["session_id"],
                "node_id": c["node_id"],
                "context_type": c["context_type"],
                "expected_text": c["expected_text"],
                "human_label_text": c["human_label_text"],
                "adult_verdict": c["adult_verdict"],
                "file_path": c["file_path"],
                "playback_url": c["playback_url"],
                "duration_ms": int(c["duration_ms"]),
                "chunk_index": int(c["chunk_index"]) if "chunk_index" in c.keys() else 0,
                "is_final": bool(c["is_final"]) if "is_final" in c.keys() else True,
                "segment_start_ms": int(c["segment_start_ms"]) if "segment_start_ms" in c.keys() else 0,
                "segment_end_ms": int(c["segment_end_ms"]) if "segment_end_ms" in c.keys() else 0,
                "mode": c["mode"] if "mode" in c.keys() else "together",
                "created_at": c["created_at"],
            }
            if cid in trials_by_clip:
                tr = trials_by_clip[cid]
                record["trial"] = {
                    "trial_id": int(tr["id"]),
                    "skill_id": tr["skill_id"],
                    "activity_type": tr["activity_type"],
                    "target_word": tr["target_word"],
                    "correct": bool(tr["correct"]),
                    "rt_ms": tr["rt_ms"],
                    "first_tap_ms": tr["first_tap_ms"],
                    "distractor_chosen": tr["distractor_chosen"],
                    "confusion_tag": tr["confusion_tag"],
                }
            if cid in pages_by_clip:
                pg = pages_by_clip[cid]
                record["showtime_page"] = {
                    "book_id": pg["book_id"],
                    "page_num": int(pg["page_num"]),
                    "adult_rating": pg["adult_rating"],
                    "missed_words": json.loads(pg["missed_words_json"] or "[]"),
                    "human_transcript": pg["human_transcript"],
                }
            lines.append(json.dumps(record))

    body = "\n".join(lines) + ("\n" if lines else "")
    return StreamingResponse(
        iter([body]),
        media_type="application/x-ndjson",
        headers={"Content-Disposition": f'attachment; filename="{child_id}_export.jsonl"'},
    )


# ---------------------------------------------------------------------------
# Smart Review / LLM-Driven Spaced Repetition (SRS) Endpoints
# ---------------------------------------------------------------------------

@app.get("/api/profiles/{child_id}/srs/deck")
def get_srs_deck(child_id: str) -> dict[str, Any]:
    try:
        return srs.get_active_deck(child_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/profiles/{child_id}/srs/review")
def post_srs_review(child_id: str, body: SrsReviewRequest) -> dict[str, Any]:
    try:
        return srs.record_srs_review(child_id, body.model_dump())
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/profiles/{child_id}/srs/complete")
def post_srs_complete(
    child_id: str,
    background_tasks: BackgroundTasks,
    body: SrsCompleteRequest | None = None,
) -> dict[str, Any]:
    try:
        result = srs.complete_srs_round(
            child_id,
            plan_id=body.plan_id if body else None,
            session_id=body.session_id if body else None,
            completion_mode=body.completion_mode if body else "full",
            cards_completed=body.cards_completed if body else None,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    gen_reward_id = result.pop("_reward_needs_generation_id", None)
    needs_refill = bool(result.pop("_reward_needs_refill", False))
    if gen_reward_id:
        background_tasks.add_task(srs.generate_srs_reward_image_background, gen_reward_id, child_id)
    if needs_refill:
        background_tasks.add_task(srs.refill_srs_reward_buffer_background, child_id)
    background_tasks.add_task(srs.generate_srs_plan, child_id, True)
    return result


# ---------------------------------------------------------------------------
# Solo Play Endpoints ($0 LLM at play time)
# ---------------------------------------------------------------------------

@app.get("/api/profiles/{child_id}/solo/hub")
def get_profile_solo_hub(child_id: str) -> dict[str, Any]:
    try:
        return solo.get_solo_hub(child_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/profiles/{child_id}/solo/sessions/start")
def post_solo_session_start(child_id: str, body: SoloSessionStartRequest) -> dict[str, Any]:
    try:
        return solo.start_solo_session(child_id, body.game_type)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/profiles/{child_id}/solo/sessions/{session_id}/complete")
def post_solo_session_complete(
    child_id: str,
    session_id: str,
    background_tasks: BackgroundTasks,
    body: SoloSessionCompleteRequest,
) -> dict[str, Any]:
    try:
        result = solo.complete_solo_session(
            child_id,
            session_id,
            items_completed=body.items_completed,
            correct_count=body.correct_count,
            hasty_count=body.hasty_count,
            abandoned=body.abandoned,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    gen_reward_id = result.pop("_reward_needs_generation_id", None)
    needs_refill = bool(result.pop("_reward_needs_refill", False))
    if gen_reward_id:
        background_tasks.add_task(srs.generate_srs_reward_image_background, gen_reward_id, child_id)
    if needs_refill:
        background_tasks.add_task(srs.refill_srs_reward_buffer_background, child_id)
    return result


@app.post("/api/profiles/{child_id}/srs/plan/refresh")
def post_srs_plan_refresh(child_id: str) -> dict[str, Any]:
    try:
        srs.generate_srs_plan(child_id, use_llm=True)
        return srs.get_active_deck(child_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/profiles/{child_id}/srs/lab")
def get_srs_lab(child_id: str) -> dict[str, Any]:
    try:
        return srs.get_srs_lab_overview(child_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/profiles/{child_id}/srs/cards")
def post_srs_card(child_id: str, body: SrsCardUpsertRequest) -> dict[str, Any]:
    try:
        return srs.upsert_srs_card(
            child_id,
            word=body.word,
            card_type=body.card_type,
            active=body.active,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/profiles/{child_id}/srs/reward/start")
def post_srs_reward_start(
    child_id: str,
    background_tasks: BackgroundTasks,
    body: SrsRewardStartRequest | None = None,
) -> dict[str, Any]:
    try:
        reward = srs.start_srs_reward(
            child_id,
            session_id=body.session_id if body else "",
            words=body.words if body else [],
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    needs_gen = bool(reward.pop("_needs_generation", False))
    needs_refill = bool(reward.pop("_needs_refill", False))
    if needs_gen:
        background_tasks.add_task(
            srs.generate_srs_reward_image_background, reward["reward_id"], child_id
        )
    if needs_refill:
        background_tasks.add_task(srs.refill_srs_reward_buffer_background, child_id)
    return reward


@app.post("/api/profiles/{child_id}/srs/rewards/refill")
def post_srs_rewards_refill(
    child_id: str,
    background_tasks: BackgroundTasks,
    target: int = srs.REWARD_BUFFER_TARGET,
) -> dict[str, Any]:
    with db_session() as conn:
        prof = conn.execute("SELECT id FROM profiles WHERE id = ?", (child_id,)).fetchone()
        if not prof:
            raise HTTPException(status_code=404, detail=f"Profile '{child_id}' not found")
        current = srs._count_buffered_rewards(conn, child_id)
    clamped = max(1, min(10, int(target)))
    if current < clamped:
        background_tasks.add_task(srs.refill_srs_reward_buffer_background, child_id, clamped)
    return {"ok": True, "buffered_current": current, "target": clamped, "queued": current < clamped}


@app.get("/api/profiles/{child_id}/srs/rewards/{reward_id}")
def get_srs_reward_status(child_id: str, reward_id: str) -> dict[str, Any]:
    try:
        return srs.get_srs_reward(child_id, reward_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/profiles/{child_id}/srs/rewards")
def get_srs_rewards_gallery(child_id: str) -> dict[str, Any]:
    try:
        return {"rewards": srs.list_srs_rewards(child_id)}
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# Media Static Serving with HTTP Range + Immutable Cache
# ---------------------------------------------------------------------------

@app.api_route("/api/media/{subpath:path}", methods=["GET", "HEAD"])
def serve_media(subpath: str, request: Request) -> Response:
    media_root = get_media_dir().resolve()
    target = (media_root / subpath).resolve()
    if not target.is_relative_to(media_root):
        raise HTTPException(status_code=400, detail="Invalid media path")
    return _serve_range_file(
        request,
        target,
        cache_control="public, max-age=31536000, immutable",
    )


# ---------------------------------------------------------------------------
# Safe SPA Static Serving from frontend/dist
# ---------------------------------------------------------------------------

@app.get("/{full_path:path}")
def serve_spa(full_path: str) -> Response:
    if full_path.startswith("api/") or full_path == "api":
        return JSONResponse(status_code=404, content={"detail": "API endpoint not found"})

    dist_dir = get_frontend_dist_dir().resolve()
    index_file = dist_dir / "index.html"
    if not dist_dir.is_dir() or not index_file.is_file():
        return JSONResponse(status_code=404, content={"detail": "Frontend dist not built"})

    no_cache_headers = {"Cache-Control": "no-cache, no-store, must-revalidate"}
    if full_path:
        candidate = (dist_dir / full_path).resolve()
        if candidate.is_relative_to(dist_dir) and candidate.is_file():
            headers: dict[str, str] | None = None
            if full_path in {"sw.js", "index.html", "version.json", "manifest.webmanifest"}:
                headers = no_cache_headers
            elif full_path.startswith("assets/"):
                headers = {"Cache-Control": "public, max-age=31536000, immutable"}
            return FileResponse(candidate, media_type=_guess_media_type(candidate), headers=headers)

    return FileResponse(index_file, media_type="text/html", headers=no_cache_headers)
