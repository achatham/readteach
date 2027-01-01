"""FastAPI application serving ReadQuest Chapter 1 API, Range-capable media, clips, and SPA."""

from __future__ import annotations

import json
import os
import re
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import BackgroundTasks, FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from backend import auth, dynamic_content, engine, judge, placement, reward_videos, signals, solo, srs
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
    get_db_path,
    init_db,
    utc_now_iso,
)
from backend.media.image_utils import encode_screenshot_to_webp
from backend.storage import MIME_BY_EXT, get_media_storage, guess_content_type
from backend.store import (
    DuplicateClipKeyError,
    ensure_store_ready,
    get_backend_mode,
    store_session,
)

VALID_SKILL_IDS = frozenset(s[0] for s in INITIAL_SKILLS)
SAFE_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")
MAX_AUDIO_CLIP_BYTES = 15 * 1024 * 1024
MAX_SCREENSHOT_BYTES = 5 * 1024 * 1024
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
_INITIALIZED_DB_PATHS: set[str] = set()


def _ensure_db_ready() -> None:
    """Ensure the active backend store (SQLite or Firestore) has been initialized and seeded."""
    if get_backend_mode() == "firestore":
        ensure_store_ready()
        return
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
    if os.environ.get("READTEACH_DISABLE_STARTUP_REFILL") != "1":
        reward_videos.trigger_startup_refill_if_needed()
    yield


app = FastAPI(title="ReadQuest Chapter 1 API", version="0.1.0", lifespan=lifespan)


@app.middleware("http")
async def db_init_middleware(request: Request, call_next):
    if request.url.path.startswith("/api/") and request.url.path not in {
        "/api/health",
        "/api/auth/session",
        "/api/auth/logout",
        "/api/auth/me",
    }:
        _ensure_db_ready()
    return await call_next(request)


@app.middleware("http")
async def firebase_auth_middleware(request: Request, call_next):
    """Gate all /api/* endpoints (except health/session/logout) when READTEACH_AUTH_MODE=firebase."""
    if auth.is_firebase_auth_enabled() and not auth.is_auth_exempt_path(
        request.url.path, request.method
    ):
        try:
            request.state.auth_user = auth.verify_request(request)
        except auth.AuthError as exc:
            return exc.to_response()
    return await call_next(request)


# ---------------------------------------------------------------------------
# Request Schemas
# ---------------------------------------------------------------------------

class CompanionUpdateRequest(BaseModel):
    avatar_id: str | None = None
    equipped_props: list[str] | None = None


class ProfileCreateRequest(BaseModel):
    id: str | None = None
    name: str
    avatar_id: str = "gus"
    age_years: float | None = Field(default=None, ge=1.0, le=18.0)
    accent: str = ""
    pronouns: str = ""
    interests: str = ""


class ProfileUpdateRequest(BaseModel):
    name: str | None = None
    avatar_id: str | None = None
    age_years: float | None = Field(default=None, ge=1.0, le=18.0)
    accent: str | None = None
    pronouns: str | None = None
    interests: str | None = None


class PlacementStartRequest(BaseModel):
    starting_hint: str = "some_reading"
    target_turns: int = Field(default=6, ge=3, le=8)
    restart: bool = False


class PlacementCompleteRequest(BaseModel):
    apply_to_profile: bool = True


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
# API Endpoints (CONTRACT.md §5)
# ---------------------------------------------------------------------------

@app.get("/api/health")
def get_health() -> dict[str, Any]:
    return {"ok": True, "version": "0.1.0"}


@app.post("/api/auth/session")
async def create_auth_session(request: Request) -> Response:
    if not auth.is_firebase_auth_enabled():
        return JSONResponse({"ok": True, "email": "local@dev", "auth_mode": "none"})

    token = auth.extract_bearer_token(request)
    if not token:
        try:
            body = await request.json()
            if isinstance(body, dict) and body.get("id_token"):
                token = str(body["id_token"]).strip()
        except Exception:  # noqa: BLE001
            token = None
    if not token:
        return auth.AuthError(401, "unauthenticated").to_response()

    try:
        cookie_val, user = auth.create_session_cookie_from_id_token(token)
    except auth.AuthError as exc:
        return exc.to_response()

    resp = JSONResponse({"ok": True, "email": user["email"]})
    resp.set_cookie(
        key=auth.SESSION_COOKIE_NAME,
        value=cookie_val,
        max_age=auth.SESSION_COOKIE_MAX_AGE_SECONDS,
        httponly=True,
        secure=auth.is_cookie_secure(),
        samesite="lax",
        path="/",
    )
    return resp


@app.post("/api/auth/logout")
def logout_auth_session() -> Response:
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(
        key=auth.SESSION_COOKIE_NAME,
        path="/",
        httponly=True,
        secure=auth.is_cookie_secure(),
        samesite="lax",
    )
    return resp


@app.get("/api/auth/me")
def get_auth_me(request: Request) -> dict[str, Any]:
    mode = auth.get_auth_mode()
    if mode != "firebase":
        return {"ok": True, "email": "local@dev", "auth_mode": "none"}
    user = getattr(request.state, "auth_user", None)
    if not user:
        try:
            user = auth.verify_request(request)
        except auth.AuthError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return {"ok": True, "email": user["email"], "auth_mode": "firebase"}


def _serialize_profile(r: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": r["id"],
        "name": r["name"],
        "avatar_id": r["avatar_id"],
        "equipped_props": json.loads(r["equipped_props"] or "[]"),
        "stars": int(r["stars"]),
        "solo_stars": int(r.get("solo_stars") or 0),
        "age_years": r.get("age_years"),
        "accent": r.get("accent") or "",
        "pronouns": r.get("pronouns") or "",
        "interests": r.get("interests") or "",
        "placement_status": r.get("placement_status") or "not_started",
        "placement_level": r.get("placement_level") or "",
        "placement_summary": r.get("placement_summary") or "",
    }


def _slugify_child_id(raw: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", raw.strip().lower()).strip("_")
    return slug[:32] or f"child_{uuid.uuid4().hex[:6]}"


@app.get("/api/profiles")
def list_profiles() -> dict[str, Any]:
    with store_session() as store:
        rows = store.list_profiles()
        profiles = [_serialize_profile(r) for r in rows]
    return {"profiles": profiles}


@app.post("/api/profiles")
def create_profile(body: ProfileCreateRequest) -> dict[str, Any]:
    clean_name = body.name.strip()
    if not clean_name:
        raise HTTPException(status_code=400, detail="Child name is required")
    if body.avatar_id not in COMPANION_IDS:
        raise HTTPException(status_code=400, detail=f"Invalid avatar_id '{body.avatar_id}'")

    base_id = _slugify_child_id(body.id or clean_name)
    if not SAFE_ID_RE.match(base_id):
        raise HTTPException(status_code=400, detail="Invalid profile id")

    with store_session() as store:
        child_id = base_id
        suffix = 2
        while store.get_profile(child_id) is not None:
            child_id = f"{base_id}_{suffix}"
            suffix += 1
        created = store.create_profile(
            {
                "id": child_id,
                "name": clean_name,
                "avatar_id": body.avatar_id,
                "equipped_props": "[]",
                "stars": 0,
                "solo_stars": 0,
                "age_years": body.age_years,
                "accent": body.accent.strip(),
                "pronouns": body.pronouns.strip(),
                "interests": body.interests.strip(),
                "placement_status": "not_started",
                "placement_level": "",
                "placement_summary": "",
                "created_at": utc_now_iso(),
            }
        )
        return {"profile": _serialize_profile(created)}


@app.patch("/api/profiles/{child_id}")
def update_profile_metadata(child_id: str, body: ProfileUpdateRequest) -> dict[str, Any]:
    with store_session() as store:
        prof = store.get_profile(child_id)
        if not prof:
            raise HTTPException(status_code=404, detail=f"Profile '{child_id}' not found")
        fields: dict[str, Any] = {}
        if body.name is not None:
            clean_name = body.name.strip()
            if not clean_name:
                raise HTTPException(status_code=400, detail="Child name cannot be empty")
            fields["name"] = clean_name
        if body.avatar_id is not None:
            if body.avatar_id not in COMPANION_IDS:
                raise HTTPException(status_code=400, detail=f"Invalid avatar_id '{body.avatar_id}'")
            fields["avatar_id"] = body.avatar_id
        if body.age_years is not None:
            fields["age_years"] = float(body.age_years)
        if body.accent is not None:
            fields["accent"] = body.accent.strip()
        if body.pronouns is not None:
            fields["pronouns"] = body.pronouns.strip()
        if body.interests is not None:
            fields["interests"] = body.interests.strip()
        if fields:
            store.update_profile_metadata(child_id, fields)
        updated = store.get_profile(child_id)
        assert updated is not None
        return {"profile": _serialize_profile(updated)}


@app.post("/api/profiles/{child_id}/companion")
def update_companion(child_id: str, body: CompanionUpdateRequest) -> dict[str, Any]:
    with store_session() as store:
        prof = store.get_profile(child_id)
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

        store.update_profile_companion(child_id, avatar_id, json.dumps(equipped))
        updated = store.get_profile(child_id)
        assert updated is not None
        return _serialize_profile(updated)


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
    needs_dyn_refill = bool(result.pop("_dynamic_content_needs_refill", False))
    if gen_reward_id:
        background_tasks.add_task(srs.generate_srs_reward_image_background, gen_reward_id, child_id)
    if needs_refill:
        background_tasks.add_task(srs.refill_srs_reward_buffer_background, child_id)
    if needs_video_refill and reward_videos.auto_generation_enabled():
        background_tasks.add_task(reward_videos.refill_reward_videos_background, child_id)
    if needs_dyn_refill and dynamic_content.auto_generation_enabled():
        background_tasks.add_task(dynamic_content.refill_dynamic_content_background, child_id)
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
    with store_session() as store:
        prof = store.get_profile(child_id)
        if not prof:
            raise HTTPException(status_code=404, detail=f"Profile '{child_id}' not found")

        page_id = store.insert_showtime_page(
            child_id,
            {
                "session_id": body.session_id,
                "book_id": book_id,
                "page_num": body.page_num,
                "page_text": body.page_text,
                "adult_rating": body.adult_rating,
                "missed_words_json": json.dumps(body.missed_words or []),
                "audio_clip_id": body.audio_clip_id,
                "human_transcript": body.human_transcript,
                "turn_role": body.turn_role,
                "skipped": 1 if body.skipped else 0,
                "created_at": now,
            },
        )

        if body.audio_clip_id:
            verdict = "got_it" if body.adult_rating == "got_it" else body.adult_rating
            store.update_audio_clip_from_showtime(
                child_id, body.audio_clip_id, verdict, body.human_transcript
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
    with store_session() as store:
        prof = store.get_profile(child_id)
        if not prof:
            raise HTTPException(status_code=404, detail=f"Profile '{child_id}' not found")

        if not body.events:
            return {"ok": True, "inserted": 0}

        rows = [
            {
                "session_id": str(ev.session_id or ""),
                "mode": str(ev.mode or "together"),
                "node_id": str(ev.node_id or ""),
                "screen": str(ev.screen or ""),
                "event_type": str(ev.event_type),
                "target_id": str(ev.target_id or ""),
                "client_seq": int(ev.client_seq),
                "client_ts_ms": int(ev.client_ts_ms),
                "duration_ms": int(ev.duration_ms) if ev.duration_ms is not None else None,
                "payload_json": json.dumps(ev.payload or {}),
                "created_at": now,
            }
            for ev in body.events
        ]
        inserted = store.insert_ui_events_batch(child_id, rows)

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
    if context_type not in {"qa_trial", "showtime_page", "reading_session", "showtime_session", "srs_session", "solo_session", "placement_turn"}:
        raise HTTPException(status_code=400, detail="Invalid context_type")

    clean_mode = (mode or "together").strip().lower()
    if clean_mode not in {"together", "solo"}:
        clean_mode = "together"
    clean_clip_key = (client_clip_key or "").strip()[:128]

    with store_session() as store:
        prof = store.get_profile(child_id)
        if not prof:
            raise HTTPException(status_code=404, detail=f"Profile '{child_id}' not found")
        if clean_clip_key:
            existing = store.get_audio_clip_by_client_key(child_id, clean_clip_key)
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
    rel_file_path = f"clips/{child_id}/{filename}"
    playback_url = f"/api/clips/{child_id}/{filename}"
    mime_type = MIME_BY_EXT.get(f".{ext}", content_type or "audio/webm")
    clean_duration_ms = max(0, int(duration_ms))
    now = utc_now_iso()

    storage = get_media_storage()
    try:
        storage.write_bytes(rel_file_path, raw_bytes, content_type=mime_type)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    try:
        with store_session() as store:
            store.insert_audio_clip(
                child_id,
                {
                    "id": clip_id,
                    "session_id": session_id,
                    "node_id": node_id,
                    "context_type": context_type,
                    "expected_text": expected_text,
                    "file_path": rel_file_path,
                    "playback_url": playback_url,
                    "mime_type": mime_type,
                    "duration_ms": clean_duration_ms,
                    "transcript_status": "",
                    "chunk_index": max(0, int(chunk_index)),
                    "is_final": 1 if is_final else 0,
                    "segment_start_ms": max(0, int(segment_start_ms)),
                    "segment_end_ms": max(0, int(segment_end_ms)),
                    "mode": clean_mode,
                    "client_clip_key": clean_clip_key,
                    "created_at": now,
                },
            )
    except DuplicateClipKeyError as exc:
        storage.delete(rel_file_path)
        existing = exc.existing
        if not existing and clean_clip_key:
            with store_session() as store:
                existing = store.get_audio_clip_by_client_key(child_id, clean_clip_key)
        if existing:
            return {
                "clip_id": existing["id"],
                "file_path": existing["file_path"],
                "playback_url": existing["playback_url"],
                "transcript_queued": False,
                "deduplicated": True,
            }
        raise
    except Exception:
        storage.delete(rel_file_path)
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
    if not filename or "/" in filename or "\\" in filename or filename in {".", ".."}:
        raise HTTPException(status_code=400, detail="Invalid clip path")
    return get_media_storage().serve_range(request, f"clips/{child_id}/{filename}")


@app.post("/api/profiles/{child_id}/audio/snapshots")
async def upload_session_snapshot(
    child_id: str,
    file: UploadFile = File(...),
    session_id: str = Form(""),
    node_id: str = Form(""),
    context_type: str = Form("reading_session"),
    label: str = Form(""),
    offset_ms: int = Form(0),
    chunk_index: int = Form(0),
    client_snapshot_key: str = Form(""),
) -> dict[str, Any]:
    """Accept a session screen capture, normalize to lossy high-quality WebP, and persist for Judge."""
    if not SAFE_ID_RE.match(child_id):
        raise HTTPException(status_code=400, detail="Invalid child_id")
    if context_type not in {"qa_trial", "showtime_page", "reading_session", "showtime_session", "srs_session", "solo_session", "placement_turn"}:
        raise HTTPException(status_code=400, detail="Invalid context_type")

    clean_key = (client_snapshot_key or "").strip()[:128]
    with store_session() as store:
        prof = store.get_profile(child_id)
        if not prof:
            raise HTTPException(status_code=404, detail=f"Profile '{child_id}' not found")
        if clean_key:
            existing = store.get_session_snapshot_by_client_key(child_id, clean_key)
            if existing:
                return {
                    "snapshot_id": existing["id"],
                    "file_path": existing["file_path"],
                    "image_url": existing["image_url"],
                    "mime_type": existing.get("mime_type") or "image/webp",
                    "width": int(existing.get("width") or 0),
                    "height": int(existing.get("height") or 0),
                    "byte_size": int(existing.get("byte_size") or 0),
                    "deduplicated": True,
                }

    chunks: list[bytes] = []
    total_bytes = 0
    while True:
        chunk = await file.read(512 * 1024)
        if not chunk:
            break
        total_bytes += len(chunk)
        if total_bytes > MAX_SCREENSHOT_BYTES:
            raise HTTPException(status_code=413, detail="Screen snapshot exceeds 5 MB limit")
        chunks.append(chunk)
    raw_bytes = b"".join(chunks)
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="Empty screen snapshot")

    try:
        webp_bytes, width, height = encode_screenshot_to_webp(raw_bytes)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"Invalid image payload: {exc}") from exc

    snapshot_id = str(uuid.uuid4())
    filename = f"{snapshot_id}.webp"
    rel_file_path = f"clips/{child_id}/screens/{filename}"
    image_url = f"/api/clips/{child_id}/screens/{filename}"
    now = utc_now_iso()

    storage = get_media_storage()
    try:
        storage.write_bytes(rel_file_path, webp_bytes, content_type="image/webp")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    try:
        with store_session() as store:
            store.insert_session_snapshot(
                child_id,
                {
                    "id": snapshot_id,
                    "session_id": (session_id or "").strip()[:128],
                    "node_id": (node_id or "").strip()[:128],
                    "context_type": context_type,
                    "label": (label or "").strip()[:500],
                    "offset_ms": max(0, int(offset_ms)),
                    "chunk_index": max(0, int(chunk_index)),
                    "file_path": rel_file_path,
                    "image_url": image_url,
                    "mime_type": "image/webp",
                    "width": width,
                    "height": height,
                    "byte_size": len(webp_bytes),
                    "client_snapshot_key": clean_key,
                    "judged": 0,
                    "created_at": now,
                },
            )
    except DuplicateClipKeyError as exc:
        storage.delete(rel_file_path)
        existing = exc.existing
        return {
            "snapshot_id": existing["id"],
            "file_path": existing["file_path"],
            "image_url": existing["image_url"],
            "mime_type": existing.get("mime_type") or "image/webp",
            "width": int(existing.get("width") or 0),
            "height": int(existing.get("height") or 0),
            "byte_size": int(existing.get("byte_size") or 0),
            "deduplicated": True,
        }
    except Exception:
        storage.delete(rel_file_path)
        raise

    return {
        "snapshot_id": snapshot_id,
        "file_path": rel_file_path,
        "image_url": image_url,
        "mime_type": "image/webp",
        "width": width,
        "height": height,
        "byte_size": len(webp_bytes),
    }


@app.api_route("/api/clips/{child_id}/screens/{filename}", methods=["GET", "HEAD"])
def get_session_snapshot(child_id: str, filename: str, request: Request) -> Response:
    if not SAFE_ID_RE.match(child_id):
        raise HTTPException(status_code=400, detail="Invalid child_id")
    if not filename or "/" in filename or "\\" in filename or filename in {".", ".."}:
        raise HTTPException(status_code=400, detail="Invalid snapshot path")
    return get_media_storage().serve_range(request, f"clips/{child_id}/screens/{filename}")


@app.get("/api/profiles/{child_id}/books")
def get_profile_books(child_id: str) -> dict[str, Any]:
    with store_session() as store:
        prof = store.get_profile(child_id)
        if not prof:
            raise HTTPException(status_code=404, detail=f"Profile '{child_id}' not found")
        unlocks = {r["book_id"]: bool(r["unlocked"]) for r in store.list_book_unlocks(child_id)}
        scaffolds = {r["skill_id"]: int(r["scaffold_level"]) for r in store.list_skill_states(child_id)}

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
        with store_session() as store:
            prof = store.get_profile(child_id)
            if not prof:
                raise HTTPException(status_code=404, detail=f"Profile '{child_id}' not found")
            scaffolds = {
                r["skill_id"]: int(r["scaffold_level"])
                for r in store.list_skill_states(child_id)
            }
            b_row = store.get_book_unlock(child_id, book_id)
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
    with store_session() as store:
        updated = store.place_sticker(child_id, body.reward_id, x, y)
        if not updated:
            raise HTTPException(status_code=404, detail="Sticker reward not found")
    return {"ok": True}


@app.get("/api/profiles/{child_id}/lab/overview")
def get_lab_overview(child_id: str) -> dict[str, Any]:
    with store_session() as store:
        prof = store.get_profile(child_id)
        if not prof:
            raise HTTPException(status_code=404, detail=f"Profile '{child_id}' not found")

        skills = engine.get_skills_summary(store, child_id)
        total_trials_cnt, hasty_taps_cnt, confusions = store.get_trial_lab_stats(child_id)

        judgment_rows = store.list_llm_judgments(child_id, limit=10)
        judgments = [
            {
                "id": int(r["id"]),
                "created_at": r["created_at"],
                "model_id": r["model_id"],
                "summary_text": r["summary_text"],
                "skill_adjustments": json.loads(r["skill_adjustments_json"] or "{}"),
                "recommended_words": json.loads(r["recommended_words_json"] or "[]"),
                "phonetic_signals": json.loads(r.get("phonetic_signals_json") or "[]"),
                "word_observations": json.loads(r.get("word_observations_json") or "[]"),
                "ready_to_advance": None if r.get("ready_to_advance") is None else bool(r["ready_to_advance"]),
                "mastery_rationale": str(r.get("mastery_rationale") or ""),
            }
            for r in judgment_rows
        ]

        clip_rows = store.list_audio_clips(child_id, order_asc=False, limit=100)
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
                "chunk_index": int(r.get("chunk_index") or 0),
                "is_final": bool(r.get("is_final", 1)),
                "segment_start_ms": int(r.get("segment_start_ms") or 0),
                "segment_end_ms": int(r.get("segment_end_ms") or 0),
                "mode": r.get("mode") or "together",
                "created_at": r["created_at"],
            }
            for r in clip_rows
        ]

        learner_signals = signals.get_signals_summary(store, child_id, limit=25)
        ui_events_count = store.count_ui_events(child_id)
        solo_stars = int(prof.get("solo_stars") or 0)

        recent_trials = store.list_trials(child_id, order_desc=True, limit=150)
        recent_pages = store.list_showtime_pages(child_id, order_desc=True, limit=60)
        recent_srs = store.list_srs_reviews(child_id, limit=100)
        recent_lesson_sessions = store.list_recent_lesson_sessions(child_id, limit=30)
        recent_sessions = judge.build_logical_sessions(
            trials=recent_trials,
            showtime_pages=recent_pages,
            srs_reviews=recent_srs,
            lesson_sessions=recent_lesson_sessions,
            audio_clips=clip_rows,
            limit=5,
        )
        latest_session = recent_sessions[0] if recent_sessions else None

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
            "recent_trials_count": total_trials_cnt,
            "hasty_taps_count": hasty_taps_cnt,
            "judgments": judgments,
            "clips": clips,
            "learner_signals": learner_signals,
            "solo_stars": solo_stars,
            "ui_events_count": ui_events_count,
            "latest_session": latest_session,
            "recent_sessions": recent_sessions,
        }


@app.post("/api/profiles/{child_id}/lab/judge")
def run_lab_judge(child_id: str) -> dict[str, Any]:
    try:
        return judge.run_judgment(child_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.patch("/api/profiles/{child_id}/lab/clips/{clip_id}")
def patch_lab_clip(child_id: str, clip_id: str, body: ClipPatchRequest) -> dict[str, Any]:
    with store_session() as store:
        row = store.get_audio_clip(child_id, clip_id)
        if not row:
            raise HTTPException(status_code=404, detail="Clip not found")

        human_label = body.human_label_text if body.human_label_text is not None else row["human_label_text"]
        verdict = body.adult_verdict if body.adult_verdict is not None else row["adult_verdict"]
        store.update_audio_clip(
            child_id, clip_id, {"human_label_text": human_label, "adult_verdict": verdict}
        )
    return {"ok": True}


@app.post("/api/profiles/{child_id}/lab/skills/{skill_id}")
def override_lab_skill(child_id: str, skill_id: str, body: SkillOverrideRequest) -> dict[str, Any]:
    if skill_id not in VALID_SKILL_IDS:
        raise HTTPException(status_code=404, detail=f"Unknown skill_id '{skill_id}'")

    now = utc_now_iso()
    with store_session() as store:
        row = store.get_skill_state(child_id, skill_id)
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
        store.update_skill_state(
            child_id,
            skill_id,
            {
                "scaffold_level": new_scaffold,
                "extra_rep_weight": new_weight,
                "updated_at": now,
            },
        )

        if body.unlock_all:
            store.unlock_all_locked_nodes(child_id)
            store.unlock_all_books(child_id, now)
        elif body.unlock_node_id:
            if body.unlock_node_id not in NODE_BY_ID:
                raise HTTPException(status_code=400, detail=f"Unknown node_id '{body.unlock_node_id}'")
            store.unlock_node_if_locked(child_id, body.unlock_node_id)

        updated_skills = {s["skill_id"]: s for s in engine.get_skills_summary(store, child_id)}
        return {"ok": True, "skill": updated_skills[skill_id]}


@app.get("/api/profiles/{child_id}/lab/export.jsonl")
def export_lab_jsonl(child_id: str) -> StreamingResponse:
    with store_session() as store:
        prof = store.get_profile(child_id)
        if not prof:
            raise HTTPException(status_code=404, detail=f"Profile '{child_id}' not found")

        clips = store.list_audio_clips(child_id, order_asc=True)
        trials_by_clip = {
            r["audio_clip_id"]: r
            for r in store.list_trials(child_id, has_audio_clip=True)
            if r.get("audio_clip_id")
        }
        pages_by_clip = {
            r["audio_clip_id"]: r
            for r in store.list_showtime_pages(child_id, has_audio_clip=True)
            if r.get("audio_clip_id")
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
                "chunk_index": int(c.get("chunk_index") or 0),
                "is_final": bool(c.get("is_final", 1)),
                "segment_start_ms": int(c.get("segment_start_ms") or 0),
                "segment_end_ms": int(c.get("segment_end_ms") or 0),
                "mode": c.get("mode") or "together",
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


def _run_srs_post_complete(child_id: str) -> None:
    """Judge fresh SRS audio/snapshots first so the next SRS plan incorporates audio insights."""
    try:
        judge.run_judgment(child_id)
    except Exception:  # noqa: BLE001
        pass
    srs.generate_srs_plan(child_id, True)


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
    background_tasks.add_task(_run_srs_post_complete, child_id)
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


# ---------------------------------------------------------------------------
# Adaptive Placement Test Endpoints
# ---------------------------------------------------------------------------

@app.get("/api/profiles/{child_id}/placement")
def get_profile_placement(child_id: str) -> dict[str, Any]:
    try:
        return placement.get_placement_overview(child_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/profiles/{child_id}/placement/start")
def post_profile_placement_start(child_id: str, body: PlacementStartRequest | None = None) -> dict[str, Any]:
    try:
        return placement.start_placement(
            child_id,
            starting_hint=body.starting_hint if body else "some_reading",
            target_turns=body.target_turns if body else placement.DEFAULT_TARGET_TURNS,
            restart=body.restart if body else False,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/profiles/{child_id}/placement/{session_id}/turns")
async def post_profile_placement_turn(
    child_id: str,
    session_id: str,
    file: UploadFile | None = File(None),
    audio_clip_id: str = Form(""),
    duration_ms: int = Form(0),
    parent_rating: str = Form(""),
    parent_note: str = Form(""),
) -> dict[str, Any]:
    if not SAFE_ID_RE.match(child_id):
        raise HTTPException(status_code=400, detail="Invalid child_id")

    clean_rating = (parent_rating or "").strip().lower()
    if clean_rating and clean_rating not in {"got_it", "helped", "tricky"}:
        raise HTTPException(status_code=400, detail="parent_rating must be 'got_it', 'helped', or 'tricky'")

    saved_clip_id: str | None = (audio_clip_id or "").strip() or None
    raw_bytes: bytes | None = None
    mime_type = "audio/webm"

    if file is not None:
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
        if total_bytes > 0:
            raw_bytes = b"".join(chunks)
            content_type = (file.content_type or "audio/webm").split(";")[0].strip().lower()
            orig_ext = Path(file.filename or "").suffix.lower().lstrip(".")
            if orig_ext in {"webm", "mp4", "m4a", "wav", "ogg", "mp3", "aac"}:
                ext = orig_ext
            else:
                ext = EXT_BY_MIME.get(content_type, "webm")
            mime_type = MIME_BY_EXT.get(f".{ext}", content_type or "audio/webm")
            clip_id = str(uuid.uuid4())
            filename = f"{clip_id}.{ext}"
            rel_file_path = f"clips/{child_id}/{filename}"
            playback_url = f"/api/clips/{child_id}/{filename}"
            get_media_storage().write_bytes(rel_file_path, raw_bytes, content_type=mime_type)
            with store_session() as store:
                sess = store.get_placement_session(child_id, session_id)
                expected_text = str(sess.get("current_sentence") or "") if sess else ""
                store.insert_audio_clip(
                    child_id,
                    {
                        "id": clip_id,
                        "session_id": session_id,
                        "node_id": "placement",
                        "context_type": "placement_turn",
                        "expected_text": expected_text,
                        "file_path": rel_file_path,
                        "playback_url": playback_url,
                        "mime_type": mime_type,
                        "duration_ms": max(0, int(duration_ms)),
                        "transcript_status": "",
                        "chunk_index": 0,
                        "is_final": 1,
                        "segment_start_ms": 0,
                        "segment_end_ms": max(0, int(duration_ms)),
                        "mode": "together",
                        "client_clip_key": "",
                        "created_at": utc_now_iso(),
                    },
                )
            saved_clip_id = clip_id

    try:
        return placement.submit_placement_turn(
            child_id,
            session_id,
            audio_clip_id=saved_clip_id,
            audio_bytes=raw_bytes,
            audio_mime_type=mime_type,
            duration_ms=duration_ms,
            parent_rating=clean_rating,
            parent_note=parent_note.strip(),
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/profiles/{child_id}/placement/{session_id}/complete")
def post_profile_placement_complete(
    child_id: str,
    session_id: str,
    body: PlacementCompleteRequest | None = None,
) -> dict[str, Any]:
    try:
        return placement.complete_placement(
            child_id,
            session_id,
            apply_to_profile=body.apply_to_profile if body else True,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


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
    with store_session() as store:
        prof = store.get_profile(child_id)
        if not prof:
            raise HTTPException(status_code=404, detail=f"Profile '{child_id}' not found")
        current = srs._count_buffered_rewards(store, child_id)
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
    if not subpath or subpath.startswith("/"):
        raise HTTPException(status_code=400, detail="Invalid media path")
    return get_media_storage().serve_range(
        request,
        f"media/{subpath}",
        cache_control="private, no-cache",
    )


class DynamicInterestsRequest(BaseModel):
    interests: str = ""


@app.get("/api/profiles/{child_id}/dynamic/status")
def get_dynamic_content_status(child_id: str) -> dict[str, Any]:
    return dynamic_content.get_dynamic_status(child_id)


@app.put("/api/profiles/{child_id}/dynamic/interests")
def put_dynamic_content_interests(child_id: str, body: DynamicInterestsRequest) -> dict[str, Any]:
    return dynamic_content.update_interests(child_id, body.interests)


@app.post("/api/profiles/{child_id}/dynamic/refill")
def post_dynamic_content_refill(
    child_id: str,
    background_tasks: BackgroundTasks,
) -> dict[str, Any]:
    if not dynamic_content.auto_generation_enabled():
        return {"ok": False, "queued": False, "reason": "Dynamic generation disabled or API key unset"}
    background_tasks.add_task(dynamic_content.refill_dynamic_content, child_id, force=True)
    return {"ok": True, "queued": True}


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
            return FileResponse(candidate, media_type=guess_content_type(candidate), headers=headers)

    return FileResponse(index_file, media_type="text/html", headers=no_cache_headers)
