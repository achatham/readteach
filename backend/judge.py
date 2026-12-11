"""Multimodal LLM Pedagogical Judge powered by gemini-4-hydrogen."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

from google import genai
from google.genai import types
from pydantic import BaseModel, Field

from backend.curriculum import SIGHT_WORDS, SILLY_BY_ID, get_all_curriculum_words
from backend.db import INITIAL_SKILLS, db_session, get_clips_dir, utc_now_iso

logger = logging.getLogger(__name__)

JUDGE_MODEL = "gemini-4-hydrogen"
DEFAULT_GEMINI_ENV_PATH = Path("/home/chatham/.secrets/gemini.env")
VALID_SKILL_IDS = frozenset(s[0] for s in INITIAL_SKILLS)
CURRICULUM_WORDS_SET = frozenset(get_all_curriculum_words())


class SkillAdjustmentSchema(BaseModel):
    extra_rep_weight: float = Field(ge=0.5, le=2.0)
    recommended_scaffold: int = Field(ge=0, le=3)
    note: str


class SkillAdjustmentsMapSchema(BaseModel):
    cvc_bd: SkillAdjustmentSchema | None = None
    sh: SkillAdjustmentSchema | None = None
    a_e: SkillAdjustmentSchema | None = None
    ch: SkillAdjustmentSchema | None = None


class JudgeOutputSchema(BaseModel):
    summary_text: str
    skill_adjustments: SkillAdjustmentsMapSchema
    recommended_words: list[str]


def _clamp_weight(val: Any, default: float = 1.0) -> float:
    try:
        f = float(val)
    except (TypeError, ValueError):
        f = default
    return round(max(0.5, min(2.0, f)), 3)


def _clamp_scaffold_step(val: Any, current_scaffold: int) -> int:
    """Clamp recommended scaffold within 0..3 AND within +-1 of current_scaffold."""
    try:
        target = int(round(float(val)))
    except (TypeError, ValueError):
        target = current_scaffold
    target = max(0, min(3, target))
    low = max(0, current_scaffold - 1)
    high = min(3, current_scaffold + 1)
    return max(low, min(high, target))


def load_gemini_api_key() -> str | None:
    """Load GEMINI_API_KEY from environment or /home/chatham/.secrets/gemini.env."""
    env_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if env_key:
        return env_key

    env_path_raw = os.environ.get("READTEACH_GEMINI_ENV_PATH")
    env_path = Path(env_path_raw) if env_path_raw else DEFAULT_GEMINI_ENV_PATH
    if not env_path.is_file():
        return None

    try:
        for line in env_path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            if stripped.startswith("export "):
                stripped = stripped[len("export ") :].strip()
            if "=" not in stripped:
                continue
            k, v = stripped.split("=", 1)
            if k.strip() == "GEMINI_API_KEY":
                cleaned = v.strip().strip('"').strip("'")
                if cleaned:
                    return cleaned
    except OSError as exc:
        logger.warning("Could not read %s: %s", env_path, exc)
    return None


def _resolve_clip_path(child_id: str, file_path: str) -> Path:
    """Resolve stored clip path safely inside the configured clips directory."""
    clips_dir = get_clips_dir().resolve()
    filename = Path(file_path).name
    candidate = (clips_dir / child_id / filename).resolve()
    if not candidate.is_relative_to(clips_dir):
        raise ValueError("Unsafe clip path")
    return candidate


def _trial_display_target(activity_type: str, target_word: str, prompt_text: str) -> str:
    """Resolve human-readable target text so raw sentence IDs (s_u1_1) never leak into judge text."""
    if activity_type == "silly_match" or target_word.startswith("s_u"):
        return prompt_text.strip() or SILLY_BY_ID.get(target_word, {}).get("text", target_word)
    return target_word


def _clean_confusion_tag(confusion_tag: str | None) -> str | None:
    """Replace raw silly sentence IDs inside legacy confusion tags."""
    if not confusion_tag:
        return confusion_tag
    if "->" in confusion_tag:
        left, right = confusion_tag.split("->", 1)
        if left in SILLY_BY_ID:
            left_scene = SILLY_BY_ID[left]["scene_id"]
            left = left_scene.split("_", 2)[-1] if left_scene.startswith("silly_u") else left_scene
        if right.startswith("silly_u"):
            right = right.split("_", 2)[-1]
        return f"{left}->{right}"
    return confusion_tag


def _extract_focus_words(text: str) -> list[str]:
    """Extract decodable content words from a sentence or single word."""
    words: list[str] = []
    for tok in text.split():
        clean = "".join(c for c in tok.lower() if c.isalpha())
        if clean and clean in CURRICULUM_WORDS_SET and clean not in SIGHT_WORDS and clean not in {"and", "in", "on", "it"}:
            words.append(clean)
    return words


def _build_heuristic_fallback(
    skills: list[dict[str, Any]],
    trials: list[dict[str, Any]],
    showtime_pages: list[dict[str, Any]],
    clips: list[dict[str, Any]],
    reason: str,
) -> dict[str, Any]:
    """Deterministic pedagogical fallback when Gemini API key is absent or call fails."""
    adjustments: dict[str, dict[str, Any]] = {}
    rec_words: list[str] = []

    missed_by_skill: dict[str, list[str]] = {sid: [] for sid in VALID_SKILL_IDS}
    hasty_count = 0
    for tr in trials:
        if not tr["correct"]:
            sid = tr["skill_id"]
            display_target = _trial_display_target(
                str(tr.get("activity_type") or ""),
                str(tr.get("target_word") or ""),
                str(tr.get("prompt_text") or ""),
            )
            if sid in missed_by_skill:
                missed_by_skill[sid].append(display_target)
            if tr["hasty_tap"]:
                hasty_count += 1

    for page in showtime_pages:
        for mw in page.get("missed_words", []):
            rec_words.append(str(mw).lower())

    for cl in clips:
        verdict = (cl.get("adult_verdict") or "").lower()
        if verdict in ("missed", "tricky") and cl.get("expected_text"):
            for w in _extract_focus_words(str(cl["expected_text"])):
                rec_words.append(w)

    for sk in skills:
        sid = sk["skill_id"]
        # Only adjust skills that have recorded trials
        if int(sk["total_trials"]) <= 0:
            continue

        misses = missed_by_skill.get(sid, [])
        cur_scaffold = int(sk["scaffold_level"])
        cur_weight = float(sk["extra_rep_weight"])

        if misses:
            new_weight = _clamp_weight(max(cur_weight, 1.25 + 0.1 * min(4, len(misses))))
            new_scaffold = _clamp_scaffold_step(cur_scaffold + (1 if len(misses) >= 2 else 0), cur_scaffold)
            note = f"Observed {len(misses)} miss(es) on {', '.join(misses[:3])}; adding gentle review."
            for missed_item in misses:
                extracted = _extract_focus_words(missed_item)
                if not extracted and " " not in missed_item:
                    extracted = [missed_item.lower()]
                for w in extracted:
                    if w not in rec_words:
                        rec_words.append(w)
        elif int(sk["correct_trials"]) >= 3 and float(sk["mastery_score"]) >= 0.75:
            new_weight = _clamp_weight(min(cur_weight, 0.9))
            new_scaffold = _clamp_scaffold_step(cur_scaffold - 1, cur_scaffold)
            note = "Steady accuracy and pace; safe to gently fade guides."
        else:
            new_weight = _clamp_weight(cur_weight)
            new_scaffold = cur_scaffold
            note = "Keep steady practice at current guide level."

        adjustments[sid] = {
            "extra_rep_weight": new_weight,
            "recommended_scaffold": new_scaffold,
            "note": note,
        }

    if not rec_words:
        rec_words = ["ship", "fish", "cake", "chip"]

    unique_words = list(dict.fromkeys(rec_words))[:6]

    summary_parts = [
        f"Reviewed {len(trials)} recent trial(s), {len(showtime_pages)} Showtime page(s), and {len(clips)} audio clip(s)."
    ]
    if hasty_count:
        summary_parts.append(f"Noted {hasty_count} hasty tap(s) (<1.2s); encourage tapping phoneme dots first.")
    if any(missed_by_skill.values()):
        focus = [w for ws in missed_by_skill.values() for w in ws][:4]
        summary_parts.append(f"Focus words for extra playful reps: {', '.join(dict.fromkeys(focus))}.")
    else:
        summary_parts.append("Decoding progress looks steady and upbeat.")
    if reason:
        summary_parts.append(f"({reason})")

    return {
        "summary_text": " ".join(summary_parts),
        "skill_adjustments": adjustments,
        "recommended_words": unique_words,
    }


def _normalize_judge_output(raw: dict[str, Any], current_skills: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Sanitize and clamp parsed JSON output; enforce total_trials > 0 and +-1 scaffold bound."""
    summary_text = str(raw.get("summary_text") or "Steady phonics progress.").strip()

    raw_adj = raw.get("skill_adjustments") or {}
    normalized_adj: dict[str, dict[str, Any]] = {}
    if isinstance(raw_adj, dict):
        for sid, val in raw_adj.items():
            if sid not in VALID_SKILL_IDS or not isinstance(val, dict):
                continue
            cur = current_skills.get(sid)
            if not cur or int(cur.get("total_trials", 0)) <= 0:
                continue
            cur_scaffold = int(cur.get("scaffold_level", 3))
            normalized_adj[sid] = {
                "extra_rep_weight": _clamp_weight(val.get("extra_rep_weight"), float(cur.get("extra_rep_weight", 1.0))),
                "recommended_scaffold": _clamp_scaffold_step(val.get("recommended_scaffold"), cur_scaffold),
                "note": str(val.get("note") or "").strip() or "Keep practicing steadily.",
            }

    raw_words = raw.get("recommended_words") or []
    rec_words: list[str] = []
    if isinstance(raw_words, list):
        for w in raw_words:
            clean = str(w).strip().lower()
            if clean and clean not in rec_words:
                rec_words.append(clean)
    rec_words = rec_words[:8]

    return {
        "summary_text": summary_text,
        "skill_adjustments": normalized_adj,
        "recommended_words": rec_words,
    }


def _call_gemini_judge(
    api_key: str,
    child_name: str,
    skills: list[dict[str, Any]],
    trials: list[dict[str, Any]],
    showtime_pages: list[dict[str, Any]],
    clips: list[dict[str, Any]],
) -> tuple[dict[str, Any], str]:
    """Invoke gemini-4-hydrogen with telemetry and inline audio bytes."""
    if JUDGE_MODEL.startswith("gemini-3.1"):
        raise RuntimeError(f"Forbidden model ID: {JUDGE_MODEL}")

    client = genai.Client(api_key=api_key)

    context_payload = {
        "child_name": child_name,
        "skills": skills,
        "recent_trials": trials,
        "recent_showtime_pages": showtime_pages,
        "audio_clips_metadata": [
            {
                "id": c["id"],
                "context_type": c["context_type"],
                "expected_text": c["expected_text"],
                "human_label_text": c["human_label_text"],
                "adult_verdict": c["adult_verdict"],
                "auto_transcript": c.get("auto_transcript") or "",
                "duration_ms": c["duration_ms"],
            }
            for c in clips
        ],
    }

    prompt_text = (
        "You are an encouraging early-literacy pedagogical coach reviewing a 4.5-year-old child's "
        "Chapter 1 phonics session (skills: cvc_bd, sh, a_e, ch; scaffolds 0..3 where 3=full guides, 0=plain print). "
        "Analyze the attached JSON session telemetry (reaction times, hasty taps <1200ms, minimal-pair confusions, "
        "Showtime parent ratings) AND any attached child voice audio clips (including continuous up-to-5-minute "
        "`reading_session` / `showtime_session` recordings annotated with `[mm:ss]` timeline markers showing what "
        "words/sentences were on screen). Listen carefully across the audio for what the child read aloud well, "
        "where she hesitated, self-corrected, or substituted sounds (short vowels i/e/a/o/u, b/d, sh/ch/s, long a_e). "
        "If an audio clip includes an auto_transcript / reading_check from gemini-4-hydrogen, use it as a helpful index, "
        "and cross-check against the raw audio for subtle pronunciation or phonetic slips. "
        "Return strict JSON matching the schema with: "
        "1) concise parent-friendly summary_text (2-5 sentences summarizing both telemetry and what was heard in the audio), "
        "2) skill_adjustments ONLY for skills with total_trials > 0, with extra_rep_weight in [0.5, 2.0], "
        "recommended_scaffold within +-1 of current scaffold_level in [0, 3], and brief note, "
        "3) 2-6 recommended_words from Chapter 1 phonics (e.g. ship, fish, cake, chip, cape, chop).\n\n"
        f"TELEMETRY:\n{json.dumps(context_payload, indent=2)}"
    )

    contents: list[Any] = [prompt_text]
    attached_bytes = 0
    for clip in clips:
        try:
            clip_path = _resolve_clip_path(clip["child_id"], clip["file_path"])
            if clip_path.is_file():
                audio_bytes = clip_path.read_bytes()
                if audio_bytes and (attached_bytes + len(audio_bytes) <= 14 * 1024 * 1024):
                    attached_bytes += len(audio_bytes)
                    auto_tr = (clip.get("auto_transcript") or "").strip()
                    auto_tr_block = f"\nreading_check (gemini-4-hydrogen):\n{auto_tr}" if auto_tr else ""
                    contents.append(
                        f"Audio clip {clip['id']} (type={clip['context_type']}, duration_ms={clip['duration_ms']}, "
                        f"timeline_or_expected:\n{clip['expected_text']}\n"
                        f"adult_verdict='{clip['adult_verdict']}', human_label='{clip['human_label_text']}'{auto_tr_block}):"
                    )
                    contents.append(
                        types.Part.from_bytes(
                            data=audio_bytes,
                            mime_type=clip.get("mime_type") or "audio/webm",
                        )
                    )
        except (OSError, ValueError) as exc:
            logger.warning("Skipping unreadable audio clip %s: %s", clip.get("id"), exc)

    config = types.GenerateContentConfig(
        response_mime_type="application/json",
        response_schema=JudgeOutputSchema,
        temperature=0.2,
        thinking_config=types.ThinkingConfig(thinking_level="low"),
    )

    response = client.models.generate_content(
        model=JUDGE_MODEL,
        contents=contents,
        config=config,
    )

    raw_text = response.text or ""
    parsed = json.loads(raw_text)
    return parsed, raw_text


def run_judgment(child_id: str) -> dict[str, Any]:
    """Run multimodal pedagogical evaluation for child_id, safely persist judgment, and guard against stale writes."""
    with db_session() as conn:
        prof = conn.execute("SELECT * FROM profiles WHERE id = ?", (child_id,)).fetchone()
        if not prof:
            raise KeyError(f"Unknown child_id: {child_id}")

        skill_rows = conn.execute(
            "SELECT * FROM skill_state WHERE child_id = ?", (child_id,)
        ).fetchall()
        skills_list = [
            {
                "skill_id": r["skill_id"],
                "mastery_score": float(r["mastery_score"]),
                "scaffold_level": int(r["scaffold_level"]),
                "streak": int(r["streak"]),
                "total_trials": int(r["total_trials"]),
                "correct_trials": int(r["correct_trials"]),
                "extra_rep_weight": float(r["extra_rep_weight"]),
                "updated_at": str(r["updated_at"]),
            }
            for r in skill_rows
        ]
        skills_by_id = {s["skill_id"]: s for s in skills_list}

        trial_rows = conn.execute(
            """
            SELECT id, node_id, skill_id, activity_type, target_word, prompt_text, scaffold_level,
                   correct, rt_ms, first_tap_ms, hasty_tap, distractor_chosen, confusion_tag, created_at
            FROM trials
            WHERE child_id = ?
            ORDER BY id DESC
            LIMIT 30
            """,
            (child_id,),
        ).fetchall()
        trials_list = [
            {
                "id": int(r["id"]),
                "node_id": r["node_id"],
                "skill_id": r["skill_id"],
                "activity_type": r["activity_type"],
                "target_word": _trial_display_target(
                    str(r["activity_type"]),
                    str(r["target_word"]),
                    str(r["prompt_text"] or ""),
                ),
                "prompt_text": r["prompt_text"],
                "scaffold_level": int(r["scaffold_level"]),
                "correct": bool(r["correct"]),
                "rt_ms": r["rt_ms"],
                "first_tap_ms": r["first_tap_ms"],
                "hasty_tap": bool(r["hasty_tap"]),
                "distractor_chosen": r["distractor_chosen"],
                "confusion_tag": _clean_confusion_tag(r["confusion_tag"]),
                "created_at": r["created_at"],
            }
            for r in trial_rows
        ]

        page_rows = conn.execute(
            """
            SELECT book_id, page_num, page_text, adult_rating, missed_words_json, human_transcript, created_at
            FROM showtime_pages
            WHERE child_id = ?
            ORDER BY id DESC
            LIMIT 10
            """,
            (child_id,),
        ).fetchall()
        pages_list = [
            {
                "book_id": r["book_id"],
                "page_num": int(r["page_num"]),
                "page_text": r["page_text"],
                "adult_rating": r["adult_rating"],
                "missed_words": json.loads(r["missed_words_json"] or "[]"),
                "human_transcript": r["human_transcript"],
                "created_at": r["created_at"],
            }
            for r in page_rows
        ]

        clip_rows = conn.execute(
            """
            SELECT * FROM audio_clips
            WHERE child_id = ?
            ORDER BY
                judged ASC,
                CASE WHEN context_type IN ('reading_session', 'showtime_session') THEN 0 ELSE 1 END,
                created_at DESC
            LIMIT 5
            """,
            (child_id,),
        ).fetchall()
        clips_list = [dict(r) for r in clip_rows]

    api_key = load_gemini_api_key()
    raw_response = ""
    used_gemini = False
    if api_key:
        try:
            raw_parsed, raw_response = _call_gemini_judge(
                api_key=api_key,
                child_name=str(prof["name"]),
                skills=skills_list,
                trials=trials_list,
                showtime_pages=pages_list,
                clips=clips_list,
            )
            normalized = _normalize_judge_output(raw_parsed, skills_by_id)
            used_gemini = True
        except Exception as exc:
            logger.warning("Gemini judge call failed; using structured fallback: %s", exc)
            fallback = _build_heuristic_fallback(
                skills_list, trials_list, pages_list, clips_list, reason="Offline heuristic fallback"
            )
            normalized = _normalize_judge_output(fallback, skills_by_id)
            raw_response = json.dumps({"fallback_error": str(exc)})
    else:
        fallback = _build_heuristic_fallback(
            skills_list, trials_list, pages_list, clips_list, reason="Offline heuristic fallback: no API key"
        )
        normalized = _normalize_judge_output(fallback, skills_by_id)
        raw_response = json.dumps({"fallback_reason": "missing_api_key"})

    now = utc_now_iso()
    with db_session() as conn:
        for sid, adj in normalized["skill_adjustments"].items():
            snap = skills_by_id.get(sid)
            if not snap or int(snap["total_trials"]) <= 0:
                continue
            # Optimistic concurrency guard: do not overwrite if skill was updated since judgment started
            conn.execute(
                """
                UPDATE skill_state
                SET extra_rep_weight = ?, scaffold_level = ?, updated_at = ?
                WHERE child_id = ? AND skill_id = ? AND updated_at = ? AND total_trials = ?
                """,
                (
                    adj["extra_rep_weight"],
                    adj["recommended_scaffold"],
                    now,
                    child_id,
                    sid,
                    snap["updated_at"],
                    int(snap["total_trials"]),
                ),
            )

        # Only mark clips judged when real/mocked Gemini ran (preserve unjudged on offline fallback)
        if used_gemini:
            for clip in clips_list:
                conn.execute(
                    "UPDATE audio_clips SET judged = 1 WHERE id = ? AND child_id = ?",
                    (clip["id"], child_id),
                )

        cur = conn.execute(
            """
            INSERT INTO llm_judgments (
                child_id, created_at, model_id, summary_text,
                skill_adjustments_json, recommended_words_json, raw_response
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                child_id,
                now,
                JUDGE_MODEL,
                normalized["summary_text"],
                json.dumps(normalized["skill_adjustments"]),
                json.dumps(normalized["recommended_words"]),
                raw_response,
            ),
        )
        judgment_id = int(cur.lastrowid)

    return {
        "id": judgment_id,
        "created_at": now,
        "model_id": JUDGE_MODEL,
        "summary_text": normalized["summary_text"],
        "skill_adjustments": normalized["skill_adjustments"],
        "recommended_words": normalized["recommended_words"],
    }
