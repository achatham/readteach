"""Dynamic LLM-driven lesson content & reward refill engine (Options 2 & 4).

Uses the existing FastAPI BackgroundTasks + `google-genai` (`gemini-helium` +
`gemini-nano-banana-3`) + MediaStorage (`LocalMediaStorage` / `GcsMediaStorage`)
architecture to pre-buffer fresh, knowledge-gated content for each reader:

- Option 2 (Skill-Graph Content Pool):
  - Dynamic Silly Sentences (+ matching 4:3 WebP illustrations)
  - Dynamic Word Doors (minimal-pair decoys for active/weak contrasts)
  - Dynamic Switch-It Chains (validated 1-grapheme edits)
  - Dynamic Showtime Mini-Books (5-page decodable stories + WebP illustrations)
  - Persistent per-child Cast Memory (decodable character names expanding with mastery)
- Option 4 (Dynamic Reward Pool):
  - Dynamic Stickers (512x512 transparent RGBA WebP cutouts)
  - Dynamic Sticker Castle Backgrounds (1280x720 16:9 lossy WebP)

All manifests and generated WebP assets live under `media/dynamic/{child_id}/...`
and `media/art/...` via `get_media_storage()` so the engine works identically on
local disk (dev/tests) and Google Cloud Storage (Cloud Run production).
"""

from __future__ import annotations

import io
import json
import logging
import math
import os
import random
import re
import threading
import uuid
from collections import deque
from typing import Any, Callable

from PIL import Image

from backend.curriculum import (
    SILLY_SENTENCES,
    STICKERS,
    DRILL_GRAPHEMES_BY_UNIT,
    build_phonics_word,
    build_sentence_tokens,
    is_word_decodable_for_unit,
    strip_word_punctuation,
    word_grapheme_tiles,
)
from backend.db import utc_now_iso
from backend.judge import load_gemini_api_key
from backend.media.gemini_client import create_client, generate_image_bytes
from backend.media.image_utils import WEBP_ALPHA_QUALITY, WEBP_METHOD, WEBP_QUALITY
from backend.storage import get_media_storage
from backend.store import as_store, store_session

logger = logging.getLogger(__name__)

CONTENT_MODEL = os.environ.get("READTEACH_DYNAMIC_MODEL", "").strip() or "gemini-helium"

# Low-watermark buffer targets
SILLY_TARGET = 6
SILLY_LOW_WATERMARK = 3
DOOR_TARGET = 6
DOOR_LOW_WATERMARK = 3
CHAIN_TARGET = 2
CHAIN_LOW_WATERMARK = 1
BOOK_TARGET = 2
BOOK_LOW_WATERMARK = 1
STICKER_TARGET = 4
STICKER_LOW_WATERMARK = 2
BG_TARGET = 2
BG_LOW_WATERMARK = 1

_SKILL_TO_UNIT: dict[str, int] = {
    "cvc_bd": 1,
    "sh": 1,
    "a_e": 2,
    "ch": 3,
    "th": 4,
    "i_e": 5,
    "o_e": 6,
    "ck_floss": 7,
    "wh_ng": 8,
}

_STYLE_BIBLE = (
    "Warm whimsical children's picture-book gouache and soft felt-puppet theatrical "
    "illustration, cozy hand-painted brushstrokes, joyful kid-friendly expressions, "
    "bright pastel and jewel tones, soft warm lighting. "
    "CRITICAL: strictly ZERO text, ZERO letters, ZERO words, ZERO numbers, "
    "ZERO captions, and ZERO written signs anywhere in the image."
)

_ISOLATED_STICKER_STYLE = (
    "Single centered whimsical storybook sticker illustration isolated on a "
    "completely flat pure solid white (#FFFFFF) background, crisp clean edges, "
    "no drop shadow on the background, no frame, no border, no extra clutter, "
    "warm children's gouache and felt craft style. "
    "CRITICAL: strictly ZERO text, ZERO letters, ZERO numbers, ZERO words."
)

_REFILL_LOCK = threading.Lock()
_REFILL_ACTIVE: set[str] = set()


def _safe_child_id(child_id: str) -> str:
    clean = re.sub(r"[^a-zA-Z0-9_-]+", "_", (child_id or "").strip())
    return clean or "default"


def _manifest_key(child_id: str) -> str:
    return f"media/dynamic/{_safe_child_id(child_id)}/manifest.json"


def _empty_manifest(child_id: str) -> dict[str, Any]:
    return {
        "child_id": child_id,
        "updated_at": utc_now_iso(),
        "interests": "",
        "cast_memory": [],
        "silly_pool": [],
        "door_pool": [],
        "chain_pool": [],
        "book_pool": [],
        "sticker_pool": [],
        "background_pool": [],
        "seen_sentence_texts": [],
        "seen_sticker_names": [],
        "seen_bg_names": [],
    }


def load_manifest(child_id: str) -> dict[str, Any]:
    """Load the child's dynamic content manifest from MediaStorage."""
    storage = get_media_storage()
    raw = storage.read_bytes(_manifest_key(child_id))
    if not raw:
        return _empty_manifest(child_id)
    try:
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            return _empty_manifest(child_id)
        base = _empty_manifest(child_id)
        base.update(data)
        return base
    except Exception:  # noqa: BLE001
        return _empty_manifest(child_id)


def save_manifest(child_id: str, manifest: dict[str, Any]) -> None:
    """Persist the child's dynamic content manifest atomically via MediaStorage."""
    manifest["child_id"] = child_id
    manifest["updated_at"] = utc_now_iso()
    payload = json.dumps(manifest, indent=2, ensure_ascii=False).encode("utf-8")
    get_media_storage().write_bytes(
        _manifest_key(child_id),
        payload,
        content_type="application/json",
    )


def auto_generation_enabled() -> bool:
    """Return True if dynamic LLM refill is allowed in this runtime."""
    if os.environ.get("READTEACH_DISABLE_DYNAMIC_REFILL") == "1":
        return False
    return bool(load_gemini_api_key())


def _encode_pil_to_webp_bytes(img: Image.Image, *, has_alpha: bool = False) -> bytes:
    target = img.convert("RGBA") if has_alpha else img.convert("RGB")
    buf = io.BytesIO()
    kwargs: dict[str, Any] = {
        "format": "WEBP",
        "lossless": False,
        "quality": WEBP_QUALITY,
        "method": WEBP_METHOD,
    }
    if has_alpha:
        kwargs["alpha_quality"] = WEBP_ALPHA_QUALITY
    target.save(buf, **kwargs)
    return buf.getvalue()


def border_cutout_rgba_pil(img: Image.Image, size: tuple[int, int] = (512, 512)) -> Image.Image:
    """Pure-Pillow border floodfill cutout for crisp transparent sticker edges."""
    rgba = img.convert("RGBA").resize(size, Image.Resampling.LANCZOS)
    w, h = rgba.size
    px = rgba.load()

    rs: list[int] = []
    gs: list[int] = []
    bs: list[int] = []
    for cy in list(range(8)) + list(range(h - 8, h)):
        for cx in list(range(8)) + list(range(w - 8, w)):
            r, g, b, _ = px[cx, cy]
            rs.append(r)
            gs.append(g)
            bs.append(b)
    rs.sort()
    gs.sort()
    bs.sort()
    mid = len(rs) // 2
    bgr, bgg, bgb = rs[mid], gs[mid], bs[mid]
    if (bgr + bgg + bgb) / 3.0 < 215.0:
        return rgba

    def is_bg_cand(r: int, g: int, b: int) -> bool:
        if min(r, g, b) < 210 or (max(r, g, b) - min(r, g, b)) > 36:
            return False
        return (r - bgr) ** 2 + (g - bgg) ** 2 + (b - bgb) ** 2 <= 38.0 ** 2

    visited = [[False] * w for _ in range(h)]
    q: deque[tuple[int, int]] = deque()
    for x in range(w):
        for y in (0, h - 1):
            r, g, b, _ = px[x, y]
            if not visited[y][x] and is_bg_cand(r, g, b):
                visited[y][x] = True
                q.append((y, x))
    for y in range(h):
        for x in (0, w - 1):
            r, g, b, _ = px[x, y]
            if not visited[y][x] and is_bg_cand(r, g, b):
                visited[y][x] = True
                q.append((y, x))

    while q:
        cy, cx = q.popleft()
        px[cx, cy] = (bgr, bgg, bgb, 0)
        for ny, nx in ((cy - 1, cx), (cy + 1, cx), (cy, cx - 1), (cy, cx + 1)):
            if 0 <= ny < h and 0 <= nx < w and not visited[ny][nx]:
                r, g, b, _ = px[nx, ny]
                if is_bg_cand(r, g, b):
                    visited[ny][nx] = True
                    q.append((ny, nx))

    for y in range(h):
        for x in range(w):
            if visited[y][x]:
                continue
            touches = (
                (y > 0 and visited[y - 1][x])
                or (y < h - 1 and visited[y + 1][x])
                or (x > 0 and visited[y][x - 1])
                or (x < w - 1 and visited[y][x + 1])
            )
            if touches:
                r, g, b, _ = px[x, y]
                dist = math.sqrt((r - bgr) ** 2 + (g - bgg) ** 2 + (b - bgb) ** 2)
                if dist <= 72.0 and min(r, g, b) >= 185:
                    new_a = int(max(0.15, min(1.0, (dist - 25.0) / 47.0)) * 255.0)
                    px[x, y] = (r, g, b, new_a)
    return rgba


def build_knowledge_profile(conn, child_id: str) -> dict[str, Any]:
    """Summarize what the reader currently knows, struggles with, and loves."""
    store = as_store(conn)
    states = store.list_skill_states(child_id)
    mastered: list[str] = []
    active: list[str] = []
    focus_skills: list[str] = []
    max_unit = 1

    sorted_states = sorted(states, key=lambda r: float(r.get("mastery_score", 0.0)))
    for r in states:
        sid = str(r.get("skill_id", ""))
        score = float(r.get("mastery_score", 0.0))
        trials = int(r.get("total_trials", 0))
        unit = _SKILL_TO_UNIT.get(sid, 1)
        if score >= 0.72:
            mastered.append(sid)
            max_unit = max(max_unit, unit)
        elif trials > 0 or score > 0.25:
            active.append(sid)
            max_unit = max(max_unit, unit)

    for r in sorted_states:
        sid = str(r.get("skill_id", ""))
        if sid and float(r.get("mastery_score", 0.0)) < 0.85:
            focus_skills.append(sid)
        if len(focus_skills) >= 3:
            break

    if not focus_skills:
        focus_skills = ["sh"]

    # Pull latest Judge focus words when present
    focus_words: list[str] = []
    try:
        latest_j = store.get_latest_judgment(child_id)
        if latest_j:
            raw_j = latest_j.get("result_json") or latest_j.get("diagnosis_json")
            if isinstance(raw_j, str) and raw_j.strip():
                parsed = json.loads(raw_j)
            elif isinstance(raw_j, dict):
                parsed = raw_j
            else:
                parsed = {}
            for w in parsed.get("words_to_revisit") or parsed.get("focus_words") or []:
                cw = str(w).strip().lower()
                if cw and cw not in focus_words:
                    focus_words.append(cw)
    except Exception:  # noqa: BLE001
        pass

    known_graphemes: set[str] = set(
        DRILL_GRAPHEMES_BY_UNIT.get(max_unit, DRILL_GRAPHEMES_BY_UNIT[1])
    )

    manifest = load_manifest(child_id)
    return {
        "child_id": child_id,
        "max_unit": max_unit,
        "mastered_skills": mastered,
        "active_skills": active,
        "focus_skills": focus_skills,
        "focus_words": focus_words[:10],
        "known_graphemes": sorted(known_graphemes),
        "interests": str(manifest.get("interests", "")).strip(),
        "cast_memory": list(manifest.get("cast_memory") or [])[-16:],
    }


def _sentence_decodable(text: str, max_unit: int) -> bool:
    words = [
        strip_word_punctuation(tok)[1]
        for tok in (text or "").split()
        if strip_word_punctuation(tok)[1]
    ]
    if not words:
        return False
    ok = sum(
        1 for w in words if is_word_decodable_for_unit(w, max_unit, allow_book_specials=True)
    )
    return (ok / len(words)) >= 0.90


def _valid_switch_it_chain(words: list[str], max_unit: int) -> bool:
    """Validate that a dynamic Switch-It chain has >=4 decodable words with 1-grapheme edits."""
    if len(words) < 4:
        return False
    cleaned = [w.strip().lower() for w in words if w.strip().isalpha()]
    if len(cleaned) < 4:
        return False
    try:
        prev_tiles = word_grapheme_tiles(cleaned[0])
        if not is_word_decodable_for_unit(cleaned[0], max_unit, allow_book_specials=False):
            return False
        for w in cleaned[1:]:
            if not is_word_decodable_for_unit(w, max_unit, allow_book_specials=False):
                return False
            curr_tiles = word_grapheme_tiles(w)
            if len(curr_tiles) == len(prev_tiles):
                diffs = sum(1 for a, b in zip(prev_tiles, curr_tiles) if a != b)
                if diffs != 1:
                    return False
            elif abs(len(curr_tiles) - len(prev_tiles)) == 1:
                shorter, longer = (
                    (prev_tiles, curr_tiles)
                    if len(prev_tiles) < len(curr_tiles)
                    else (curr_tiles, prev_tiles)
                )
                if not any(longer[:i] + longer[i + 1 :] == shorter for i in range(len(longer))):
                    return False
            else:
                return False
            prev_tiles = curr_tiles
        return True
    except Exception:  # noqa: BLE001
        return False


def _extract_json_object(text: str) -> dict[str, Any]:
    raw = (text or "").strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
    start = raw.find("{")
    end = raw.rfind("}")
    if start >= 0 and end > start:
        raw = raw[start : end + 1]
    parsed = json.loads(raw)
    if not isinstance(parsed, dict):
        raise ValueError("LLM response was not a JSON object")
    return parsed


def _call_gemini_json(api_key: str, prompt: str) -> dict[str, Any]:
    from google import genai
    from google.genai import types

    client = genai.Client(api_key=api_key)
    resp = client.models.generate_content(
        model=CONTENT_MODEL,
        contents=prompt,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            temperature=0.85,
        ),
    )
    return _extract_json_object(getattr(resp, "text", "") or "{}")


def _buffer_counts(manifest: dict[str, Any]) -> dict[str, int]:
    return {
        "silly_unseen": sum(1 for x in manifest.get("silly_pool", []) if not x.get("used")),
        "door_unseen": sum(1 for x in manifest.get("door_pool", []) if not x.get("used")),
        "chain_unseen": sum(1 for x in manifest.get("chain_pool", []) if not x.get("used")),
        "book_unseen": sum(1 for x in manifest.get("book_pool", []) if not x.get("used")),
        "sticker_uncollected": sum(
            1 for x in manifest.get("sticker_pool", []) if not x.get("claimed")
        ),
        "background_count": len(manifest.get("background_pool", [])),
    }


def get_dynamic_status(child_id: str) -> dict[str, Any]:
    """Return summary of dynamic content buffers, interests, cast, and backgrounds."""
    manifest = load_manifest(child_id)
    counts = _buffer_counts(manifest)
    return {
        "child_id": child_id,
        "auto_generation_enabled": auto_generation_enabled(),
        "interests": str(manifest.get("interests", "")),
        "cast_memory": list(manifest.get("cast_memory") or []),
        "counts": counts,
        "backgrounds": [
            {
                "id": str(b["id"]),
                "label": str(b["label"]),
                "url": str(b["image_url"]),
            }
            for b in manifest.get("background_pool", [])
            if b.get("id") and b.get("image_url")
        ],
        "updated_at": manifest.get("updated_at"),
    }


def update_interests(child_id: str, interests: str) -> dict[str, Any]:
    """Update parent-steered theme interests used by background content generation."""
    manifest = load_manifest(child_id)
    manifest["interests"] = (interests or "").strip()[:280]
    save_manifest(child_id, manifest)
    return get_dynamic_status(child_id)


def needs_refill(child_id: str) -> bool:
    """Return True if any dynamic content or reward buffer is below its low watermark."""
    if not auto_generation_enabled():
        return False
    c = _buffer_counts(load_manifest(child_id))
    return (
        c["silly_unseen"] < SILLY_LOW_WATERMARK
        or c["door_unseen"] < DOOR_LOW_WATERMARK
        or c["chain_unseen"] < CHAIN_LOW_WATERMARK
        or c["book_unseen"] < BOOK_LOW_WATERMARK
        or c["sticker_uncollected"] < STICKER_LOW_WATERMARK
        or c["background_count"] < BG_LOW_WATERMARK
    )


def pop_dynamic_silly_items(
    child_id: str,
    *,
    count: int = 1,
    scaffold_level: int = 3,
    skill_scaffolds: dict[str, int] | None = None,
) -> list[dict[str, Any]]:
    """Return ready unseen dynamic silly-match items and mark them used."""
    manifest = load_manifest(child_id)
    pool = manifest.get("silly_pool", [])
    unseen = [x for x in pool if not x.get("used") and x.get("image_url")]
    if not unseen:
        return []

    static_pool = [s["scene_id"] for s in SILLY_SENTENCES]
    picked = unseen[: max(1, count)]
    out: list[dict[str, Any]] = []
    for entry in picked:
        entry["used"] = True
        entry["used_at"] = utc_now_iso()
        # Pick 2 distractor scenes from other dynamic or static scenes
        other_dyn = [
            x for x in pool if x.get("scene_id") != entry["scene_id"] and x.get("image_url")
        ]
        distractors: list[dict[str, Any]] = []
        for d in other_dyn[:2]:
            distractors.append({
                "scene_id": str(d["scene_id"]),
                "is_target": False,
                "image_url": str(d["image_url"]),
                "caption": str(d["text"]),
            })
        for sc_id in static_pool:
            if len(distractors) >= 2:
                break
            distractors.append({
                "scene_id": sc_id,
                "is_target": False,
                "image_url": f"/api/media/art/silly/{sc_id}.webp",
                "caption": "",
            })

        text = str(entry["text"])
        out.append({
            "activity_type": "silly_match",
            "skill_id": str(entry.get("skill_id", "sh")),
            "sentence_id": str(entry["sentence_id"]),
            "target_word": text,
            "sentence_text": text,
            "sentence_tokens": build_sentence_tokens(
                text,
                scaffold_level=scaffold_level,
                skill_scaffolds=skill_scaffolds,
            ),
            "scaffold_level": scaffold_level,
            "prompt_audio_url": "/api/media/audio/prompts/read_match.mp3",
            "sentence_audio_url": "",
            "is_dynamic": True,
            "choices": [
                {
                    "scene_id": str(entry["scene_id"]),
                    "is_target": True,
                    "image_url": str(entry["image_url"]),
                    "caption": text,
                },
                *distractors,
            ],
        })

    save_manifest(child_id, manifest)
    return out


def pop_dynamic_word_doors(
    child_id: str,
    *,
    count: int = 1,
    scaffold_level: int = 3,
    skill_scaffolds: dict[str, int] | None = None,
) -> list[dict[str, Any]]:
    """Return ready unseen dynamic Word Door items and mark them used."""
    manifest = load_manifest(child_id)
    pool = manifest.get("door_pool", [])
    unseen = [x for x in pool if not x.get("used")]
    if not unseen:
        return []

    picked = unseen[: max(1, count)]
    out: list[dict[str, Any]] = []
    for entry in picked:
        entry["used"] = True
        entry["used_at"] = utc_now_iso()
        target = str(entry["target"]).lower()
        distractors = entry.get("distractors") or []
        choices = [
            {
                "word": target,
                "is_target": True,
                "confusion_tag": None,
                "word_token": build_phonics_word(
                    target,
                    scaffold_level=scaffold_level,
                    skill_scaffolds=skill_scaffolds,
                ),
            }
        ]
        for dist in distractors[:2]:
            dw = str(dist.get("word", "")).lower()
            tag = str(dist.get("tag", "contrast"))
            if not dw:
                continue
            choices.append({
                "word": dw,
                "is_target": False,
                "confusion_tag": tag,
                "word_token": build_phonics_word(
                    dw,
                    scaffold_level=scaffold_level,
                    skill_scaffolds=skill_scaffolds,
                ),
            })
        if len(choices) < 3:
            continue
        random.shuffle(choices)
        out.append({
            "activity_type": "word_doors",
            "skill_id": str(entry.get("skill_id", "sh")),
            "target_word": target,
            "scaffold_level": scaffold_level,
            "prompt_audio_url": "/api/media/audio/prompts/tap_word.mp3",
            "target_audio_url": "",
            "is_dynamic": True,
            "choices": choices,
        })

    save_manifest(child_id, manifest)
    return out


def claim_next_dynamic_sticker(child_id: str) -> dict[str, Any] | None:
    """Claim the oldest uncollected ready dynamic sticker, if any."""
    manifest = load_manifest(child_id)
    pool = manifest.get("sticker_pool", [])
    for entry in pool:
        if not entry.get("claimed") and entry.get("image_url"):
            entry["claimed"] = True
            entry["claimed_at"] = utc_now_iso()
            save_manifest(child_id, manifest)
            return {
                "item_id": str(entry["item_id"]),
                "name": str(entry["name"]),
                "image_url": str(entry["image_url"]),
            }
    return None


def _build_content_prompt(profile: dict[str, Any], manifest: dict[str, Any], need: dict[str, int]) -> str:
    seen_s = list(manifest.get("seen_sentence_texts") or [])[-30:]
    seen_st = [s["name"] for s in STICKERS] + list(manifest.get("seen_sticker_names") or [])[-30:]
    seen_bg = list(manifest.get("seen_bg_names") or [])[-16:]

    return f"""You are ReadQuest's curriculum designer for a young early reader.
Return ONLY a strict JSON object (no markdown fences) matching the schema below.

Reader knowledge profile:
- Current max unit: {profile['max_unit']} (1=CVC+sh, 2=+a_e, 3=+ch, 4=+th, 5=+i_e, 6=+o_e/u_e, 7=+ck/ll/ss/ff, 8=+wh/ng)
- Focus skills to reinforce: {profile['focus_skills']}
- Mastered skills: {profile['mastered_skills']}
- Words to revisit from recent reading: {profile['focus_words']}
- Unlocked graphemes: {profile['known_graphemes']}
- Recurring dynamic cast (reuse some and invent NEW decodable names!): {profile['cast_memory']}
- Parent-suggested themes/interests: {profile['interests'] or 'magical animals, fairies, cozy baking, silly adventures, princesses, ocean friends'}

Avoid repeating these sentences: {seen_s}
Avoid repeating these sticker names: {seen_st}
Avoid repeating these background names: {seen_bg}

Rules:
- Every silly sentence must be short (5-10 words), genuinely funny and vivid, and ONLY use words decodable at unit <= {profile['max_unit']} plus basic sight words (a, the, is, in, on, at, to, and, has, with, of, for, she, he, we, me).
- Expand character names! Don't only use Pam/Pip/Gus/Mim — invent fun decodable names matching the child's unlocked graphemes (e.g., Dash, Chad, Beth, Kate, Blake, Jade, Mike, Spike, Cole, Rose, Jack, Jill, King, Mack).
- Image prompts must describe warm children's picture-book gouache illustrations with STRICTLY ZERO text, letters, words, or numbers.
- Sticker prompts must describe a single centered object/character on a flat pure solid white (#FFFFFF) background with ZERO text.
- Background prompts must describe spacious uncluttered 16:9 scenes ready for kids to place stickers on, with NO characters already placed and ZERO text.

Generate exactly:
- {need['silly']} items in "silly_sentences"
- {need['doors']} items in "word_doors"
- {need['chains']} items in "switch_it_chains"
- {need['books']} items in "mini_books" (each 5 short decodable pages)
- {need['stickers']} items in "stickers"
- {need['backgrounds']} items in "backgrounds"

JSON Schema:
{{
  "new_characters": ["Name1", "Name2"],
  "silly_sentences": [
    {{"skill_id": "sh", "text": "Dash has a big fish in a shed!", "image_prompt": "..."}}
  ],
  "word_doors": [
    {{"skill_id": "sh", "target": "ship", "distractors": [{{"word": "sip", "tag": "sh->s"}}, {{"word": "shop", "tag": "i->o"}}]}}
  ],
  "switch_it_chains": [
    {{"skill_id": "sh", "words": ["fish", "wish", "dish", "dash", "cash"]}}
  ],
  "mini_books": [
    {{"title": "...", "skill_id": "sh", "pages": ["...", "...", "...", "...", "..."], "cover_prompt": "..."}}
  ],
  "stickers": [
    {{"name": "Sparkly Star Kitten", "image_prompt": "..."}}
  ],
  "backgrounds": [
    {{"label": "Crystal Cove", "image_prompt": "..."}}
  ]
}}"""


def refill_dynamic_content(
    child_id: str,
    *,
    force: bool = False,
    llm_fn: Callable[[str, str], dict[str, Any]] | None = None,
    image_fn: Callable[[Any, str, str], tuple[bytes, str]] | None = None,
) -> dict[str, Any]:
    """Replenish dynamic content & reward buffers below their low watermarks."""
    with _REFILL_LOCK:
        if child_id in _REFILL_ACTIVE:
            return {"ok": True, "skipped": "already_running"}
        _REFILL_ACTIVE.add(child_id)

    try:
        api_key = "" if llm_fn is not None else (load_gemini_api_key() or "")
        if llm_fn is None and not api_key:
            return {"ok": False, "skipped": "missing_api_key"}

        manifest = load_manifest(child_id)
        counts = _buffer_counts(manifest)
        need = {
            "silly": max(0, SILLY_TARGET - counts["silly_unseen"]) if (force or counts["silly_unseen"] < SILLY_LOW_WATERMARK) else 0,
            "doors": max(0, DOOR_TARGET - counts["door_unseen"]) if (force or counts["door_unseen"] < DOOR_LOW_WATERMARK) else 0,
            "chains": max(0, CHAIN_TARGET - counts["chain_unseen"]) if (force or counts["chain_unseen"] < CHAIN_LOW_WATERMARK) else 0,
            "books": max(0, BOOK_TARGET - counts["book_unseen"]) if (force or counts["book_unseen"] < BOOK_LOW_WATERMARK) else 0,
            "stickers": max(0, STICKER_TARGET - counts["sticker_uncollected"]) if (force or counts["sticker_uncollected"] < STICKER_LOW_WATERMARK) else 0,
            "backgrounds": max(0, BG_TARGET - counts["background_count"]) if (force or counts["background_count"] < BG_LOW_WATERMARK) else 0,
        }
        if force:
            need = {
                "silly": max(need["silly"], 2),
                "doors": max(need["doors"], 2),
                "chains": max(need["chains"], 1),
                "books": max(need["books"], 0),
                "stickers": max(need["stickers"], 2),
                "backgrounds": max(need["backgrounds"], 1),
            }
        if sum(need.values()) == 0:
            return {"ok": True, "skipped": "buffers_full", "counts": counts}

        with store_session() as store:
            profile = build_knowledge_profile(store, child_id)

        prompt = _build_content_prompt(profile, manifest, need)
        raw_result = (llm_fn or _call_gemini_json)(api_key, prompt)

        storage = get_media_storage()
        art_client = None if image_fn is not None else create_client()
        gen_img = image_fn or generate_image_bytes
        max_unit = int(profile["max_unit"])
        added: dict[str, int] = {"silly": 0, "doors": 0, "chains": 0, "books": 0, "stickers": 0, "backgrounds": 0}

        # Update persistent cast memory
        cast = list(manifest.get("cast_memory") or [])
        for name in raw_result.get("new_characters") or []:
            cn = str(name).strip().title()
            if cn and cn.isalpha() and len(cn) <= 12 and cn not in cast:
                cast.append(cn)
        manifest["cast_memory"] = cast[-24:]

        # 1. Dynamic Silly Sentences + 4:3 WebP art
        seen_s = set(manifest.get("seen_sentence_texts") or [])
        for item in raw_result.get("silly_sentences") or []:
            text = str(item.get("text", "")).strip()
            img_prompt = str(item.get("image_prompt", "")).strip()
            if not text or not img_prompt or text.lower() in {t.lower() for t in seen_s}:
                continue
            if not _sentence_decodable(text, max_unit):
                continue
            uid = uuid.uuid4().hex[:10]
            scene_id = f"dyn_silly_{uid}"
            try:
                raw_bytes, _ = gen_img(art_client, f"{img_prompt} {_STYLE_BIBLE}", "4:3")
                with Image.open(io.BytesIO(raw_bytes)) as im:
                    im = im.convert("RGB").resize((800, 600), Image.Resampling.LANCZOS)
                    webp = _encode_pil_to_webp_bytes(im, has_alpha=False)
                storage.write_bytes(f"media/art/silly/{scene_id}.webp", webp, content_type="image/webp")
                manifest.setdefault("silly_pool", []).append({
                    "sentence_id": f"dyn_s_{uid}",
                    "scene_id": scene_id,
                    "skill_id": str(item.get("skill_id", profile["focus_skills"][0])),
                    "text": text,
                    "image_url": f"/api/media/art/silly/{scene_id}.webp",
                    "used": False,
                    "created_at": utc_now_iso(),
                })
                seen_s.add(text)
                added["silly"] += 1
            except Exception as exc:  # noqa: BLE001
                logger.warning("Dynamic silly image failed: %s", exc)
        manifest["seen_sentence_texts"] = list(seen_s)[-80:]

        # 2. Dynamic Word Doors
        for item in raw_result.get("word_doors") or []:
            target = str(item.get("target", "")).strip().lower()
            dists = item.get("distractors") or []
            if not target or len(dists) < 2:
                continue
            if not is_word_decodable_for_unit(target, max_unit, allow_book_specials=False):
                continue
            valid_dists = []
            for d in dists[:2]:
                dw = str(d.get("word", "")).strip().lower()
                if dw and dw != target and is_word_decodable_for_unit(dw, max_unit, allow_book_specials=False):
                    valid_dists.append({"word": dw, "tag": str(d.get("tag", "contrast"))})
            if len(valid_dists) < 2:
                continue
            manifest.setdefault("door_pool", []).append({
                "door_id": f"dyn_door_{uuid.uuid4().hex[:10]}",
                "skill_id": str(item.get("skill_id", profile["focus_skills"][0])),
                "target": target,
                "distractors": valid_dists,
                "used": False,
                "created_at": utc_now_iso(),
            })
            added["doors"] += 1

        # 3. Dynamic Switch-It Chains (strict 1-grapheme edit validation)
        for item in raw_result.get("switch_it_chains") or []:
            words = [str(w).strip().lower() for w in (item.get("words") or [])]
            if not _valid_switch_it_chain(words, max_unit):
                continue
            manifest.setdefault("chain_pool", []).append({
                "chain_id": f"dyn_chain_{uuid.uuid4().hex[:10]}",
                "skill_id": str(item.get("skill_id", profile["focus_skills"][0])),
                "words": words,
                "used": False,
                "created_at": utc_now_iso(),
            })
            added["chains"] += 1

        # 4. Dynamic Showtime Mini-Books
        for item in raw_result.get("mini_books") or []:
            title = str(item.get("title", "")).strip()
            pages = [str(p).strip() for p in (item.get("pages") or []) if str(p).strip()]
            cover_prompt = str(item.get("cover_prompt", "")).strip()
            if not title or len(pages) != 5:
                continue
            if not all(_sentence_decodable(p, max_unit) for p in pages):
                continue
            uid = uuid.uuid4().hex[:10]
            cover_url = ""
            if cover_prompt:
                try:
                    raw_bytes, _ = gen_img(art_client, f"{cover_prompt} {_STYLE_BIBLE}", "4:3")
                    with Image.open(io.BytesIO(raw_bytes)) as im:
                        im = im.convert("RGB").resize((960, 720), Image.Resampling.LANCZOS)
                        webp = _encode_pil_to_webp_bytes(im, has_alpha=False)
                    storage.write_bytes(f"media/art/books/dyn_book_{uid}_p1.webp", webp, content_type="image/webp")
                    cover_url = f"/api/media/art/books/dyn_book_{uid}_p1.webp"
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Dynamic book cover failed: %s", exc)
            manifest.setdefault("book_pool", []).append({
                "book_id": f"dyn_book_{uid}",
                "title": title,
                "skill_id": str(item.get("skill_id", profile["focus_skills"][0])),
                "pages": pages,
                "cover_url": cover_url,
                "used": False,
                "created_at": utc_now_iso(),
            })
            added["books"] += 1

        # 5. Option 4 — Dynamic Stickers (512x512 transparent RGBA WebP)
        seen_st = set(manifest.get("seen_sticker_names") or [])
        for item in raw_result.get("stickers") or []:
            name = str(item.get("name", "")).strip()
            img_prompt = str(item.get("image_prompt", "")).strip()
            if not name or not img_prompt or name.lower() in {n.lower() for n in seen_st}:
                continue
            uid = uuid.uuid4().hex[:10]
            item_id = f"dyn_sticker_{uid}"
            try:
                raw_bytes, _ = gen_img(art_client, f"{img_prompt} {_ISOLATED_STICKER_STYLE}", "1:1")
                with Image.open(io.BytesIO(raw_bytes)) as im:
                    rgba = border_cutout_rgba_pil(im, size=(512, 512))
                    webp = _encode_pil_to_webp_bytes(rgba, has_alpha=True)
                storage.write_bytes(f"media/art/stickers/{item_id}.webp", webp, content_type="image/webp")
                manifest.setdefault("sticker_pool", []).append({
                    "item_id": item_id,
                    "name": name,
                    "image_url": f"/api/media/art/stickers/{item_id}.webp",
                    "claimed": False,
                    "created_at": utc_now_iso(),
                })
                seen_st.add(name)
                added["stickers"] += 1
            except Exception as exc:  # noqa: BLE001
                logger.warning("Dynamic sticker image failed: %s", exc)
        manifest["seen_sticker_names"] = list(seen_st)[-80:]

        # 6. Option 4 — Dynamic Sticker Castle Backgrounds (1280x720 16:9 WebP)
        seen_bg = set(manifest.get("seen_bg_names") or [])
        for item in raw_result.get("backgrounds") or []:
            label = str(item.get("label", "")).strip()
            img_prompt = str(item.get("image_prompt", "")).strip()
            if not label or not img_prompt or label.lower() in {n.lower() for n in seen_bg}:
                continue
            uid = uuid.uuid4().hex[:10]
            bg_id = f"dyn_bg_{uid}"
            try:
                raw_bytes, _ = gen_img(art_client, f"{img_prompt} {_STYLE_BIBLE}", "16:9")
                with Image.open(io.BytesIO(raw_bytes)) as im:
                    im = im.convert("RGB").resize((1280, 720), Image.Resampling.LANCZOS)
                    webp = _encode_pil_to_webp_bytes(im, has_alpha=False)
                storage.write_bytes(f"media/art/realms/{bg_id}.webp", webp, content_type="image/webp")
                manifest.setdefault("background_pool", []).append({
                    "id": bg_id,
                    "label": label,
                    "image_url": f"/api/media/art/realms/{bg_id}.webp",
                    "created_at": utc_now_iso(),
                })
                seen_bg.add(label)
                added["backgrounds"] += 1
            except Exception as exc:  # noqa: BLE001
                logger.warning("Dynamic background image failed: %s", exc)
        manifest["seen_bg_names"] = list(seen_bg)[-40:]

        save_manifest(child_id, manifest)
        return {
            "ok": True,
            "child_id": child_id,
            "added": added,
            "counts": _buffer_counts(manifest),
        }
    finally:
        with _REFILL_LOCK:
            _REFILL_ACTIVE.discard(child_id)


def refill_dynamic_content_background(child_id: str) -> None:
    """Safe FastAPI BackgroundTasks wrapper."""
    try:
        refill_dynamic_content(child_id)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Background dynamic content refill error for %s: %s", child_id, exc)
