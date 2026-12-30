"""Multimodal LLM Pedagogical Judge powered by gemini-4-neon (thinking_level='high')."""

from __future__ import annotations

from collections import Counter
from datetime import datetime
import json
import logging
import os
from pathlib import Path
from typing import Any, Literal

from google import genai
from google.genai import types
from pydantic import BaseModel, Field, create_model

from backend import signals
from backend.curriculum import SIGHT_WORDS, SILLY_BY_ID, get_all_curriculum_words, infer_word_skill_id
from backend.db import INITIAL_SKILLS, get_clips_dir, utc_now_iso
from backend.storage import get_media_storage
from backend.store import as_store, store_session

logger = logging.getLogger(__name__)

JUDGE_MODEL = "gemini-4-neon"
DEFAULT_GEMINI_ENV_PATH = Path("/home/user/.secrets/gemini.env")
ORDERED_SKILL_IDS: tuple[str, ...] = tuple(s[0] for s in INITIAL_SKILLS)
VALID_SKILL_IDS = frozenset(ORDERED_SKILL_IDS)
CURRICULUM_WORDS_SET = frozenset(get_all_curriculum_words())
_CANONICAL_SIGNALS_DESC = ", ".join(sorted(signals.CANONICAL_SIGNAL_KEYS))
RECENT_FULL_SUMMARIES = 5
MAX_COMPACTED_BUCKETS = 8
COMPACT_ENTRY_MAX_CHARS = 140
COMPACT_BUCKET_DIGEST_MAX_CHARS = 600


class SkillAdjustmentSchema(BaseModel):
    extra_rep_weight: float = Field(ge=0.5, le=2.0)
    recommended_scaffold: int = Field(ge=0, le=3)
    note: str


# Dynamically generated from INITIAL_SKILLS so adding new units/skills automatically
# expands the Gemini structured output schema without manual edits.
SkillAdjustmentsMapSchema: type[BaseModel] = create_model(
    "SkillAdjustmentsMapSchema",
    **{
        sid: (SkillAdjustmentSchema | None, None)
        for sid in ORDERED_SKILL_IDS
    },
)


class PhoneticSignalSchema(BaseModel):
    signal_key: str = Field(
        description=(
            f"Canonical signal key ({_CANONICAL_SIGNALS_DESC}, or sight_leech:<word>)."
        )
    )
    category: str = ""
    severity: float = Field(default=0.5, ge=0.0, le=1.0)
    error_pattern: str = ""
    evidence_words: list[str] = Field(default_factory=list)
    contrast_pairs: list[list[str]] = Field(default_factory=list)


class WordObservationSchema(BaseModel):
    word: str
    skill_id: str = ""
    outcome: Literal["independent", "self_corrected", "adult_helped", "substituted", "missed"] = "independent"
    child_said: str = ""
    note: str = ""


class JudgeOutputSchema(BaseModel):
    summary_text: str
    skill_adjustments: SkillAdjustmentsMapSchema
    recommended_words: list[str]
    phonetic_signals: list[PhoneticSignalSchema] = Field(default_factory=list)
    word_observations: list[WordObservationSchema] = Field(default_factory=list)
    ready_to_advance: bool | None = None
    mastery_rationale: str = ""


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
    """Load GEMINI_API_KEY from environment or /home/user/.secrets/gemini.env."""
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


def _read_clip_bytes(child_id: str, file_path: str) -> bytes | None:
    """Read clip audio bytes from active storage (local filesystem or GCS)."""
    filename = Path(file_path).name
    if not filename or "/" in filename or "\\" in filename:
        raise ValueError("Unsafe clip path")
    return get_media_storage().read_bytes(f"clips/{child_id}/{filename}")


def _read_snapshot_bytes(child_id: str, file_path: str) -> bytes | None:
    """Read lossy WebP screen snapshot bytes from active storage (local filesystem or GCS)."""
    filename = Path(file_path).name
    if not filename or "/" in filename or "\\" in filename:
        raise ValueError("Unsafe snapshot path")
    norm = (file_path or "").strip().lstrip("/")
    if norm.startswith(f"clips/{child_id}/screens/"):
        key = f"clips/{child_id}/screens/{filename}"
    else:
        key = f"clips/{child_id}/{filename}"
    return get_media_storage().read_bytes(key)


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


def _observed_skills_from_output(
    phonetic_signals: list[dict[str, Any]],
    word_observations: list[dict[str, Any]],
    *,
    has_audio_clips: bool = True,
) -> set[str]:
    """Identify skills directly evidenced in audio/miss word_observations or phonetic_signals (breaking cvc_bd deadlock)."""
    observed: set[str] = set()
    for obs in word_observations:
        outcome = str(obs.get("outcome") or "independent").strip().lower()
        if not has_audio_clips and outcome == "independent":
            continue
        sid = str(obs.get("skill_id") or "").strip()
        if sid in VALID_SKILL_IDS:
            observed.add(sid)
        inferred = infer_word_skill_id(str(obs.get("word") or ""))
        if inferred in VALID_SKILL_IDS:
            observed.add(inferred)

    if has_audio_clips or any(
        str(obs.get("outcome") or "independent").strip().lower() != "independent"
        for obs in word_observations
    ):
        for sig in phonetic_signals:
            sk = str(sig.get("signal_key") or "").strip()
            mapped = signals.signal_to_skill_id(sk)
            if mapped in VALID_SKILL_IDS:
                observed.add(mapped)
            for ew in sig.get("evidence_words") or []:
                inferred = infer_word_skill_id(str(ew))
                if inferred in VALID_SKILL_IDS:
                    observed.add(inferred)
    return observed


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
    phonetic_signals: list[dict[str, Any]] = []
    word_observations: list[dict[str, Any]] = []
    seen_signals: dict[str, dict[str, Any]] = {}

    def _add_signal(sig_key: str, sev: float, ev_words: list[str], pairs: list[list[str]], pattern: str) -> None:
        norm_key = signals.normalize_signal_key(sig_key)
        if norm_key in seen_signals:
            entry = seen_signals[norm_key]
            entry["severity"] = round(max(entry["severity"], sev), 3)
            for w in ev_words:
                if w not in entry["evidence_words"]:
                    entry["evidence_words"].append(w)
            for p in pairs:
                if p not in entry["contrast_pairs"]:
                    entry["contrast_pairs"].append(p)
            return
        item = {
            "signal_key": norm_key,
            "category": signals.infer_signal_category(norm_key),
            "severity": round(max(0.1, min(1.0, sev)), 3),
            "error_pattern": pattern,
            "evidence_words": list(dict.fromkeys(ev_words)),
            "contrast_pairs": list(pairs),
        }
        seen_signals[norm_key] = item
        phonetic_signals.append(item)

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
            if not str(tr.get("target_word") or "").startswith("s_u"):
                tw = str(tr.get("target_word") or "").strip().lower()
                dist = str(tr.get("distractor_chosen") or "").strip().lower()
                if tw:
                    word_observations.append({
                        "word": tw,
                        "skill_id": sid if sid in VALID_SKILL_IDS else (infer_word_skill_id(tw) or ""),
                        "outcome": "substituted" if dist else "missed",
                        "child_said": dist,
                        "note": str(tr.get("confusion_tag") or "Trial miss"),
                    })
                    for sig_k, sev, pairs in signals.infer_signals_from_word_error(
                        tw, dist, tr.get("confusion_tag")
                    ):
                        _add_signal(sig_k, sev, [tw], pairs, f"Trial miss on {tw}")

    for page in showtime_pages:
        for mw in page.get("missed_words", []):
            clean_mw = str(mw).strip().lower()
            if clean_mw:
                rec_words.append(clean_mw)
                word_observations.append({
                    "word": clean_mw,
                    "skill_id": infer_word_skill_id(clean_mw) or "",
                    "outcome": "missed",
                    "child_said": "",
                    "note": f"Showtime {page.get('book_id', '')} p{page.get('page_num', '')}",
                })
                for sig_k, sev, pairs in signals.infer_signals_from_word_error(clean_mw):
                    _add_signal(sig_k, sev, [clean_mw], pairs, f"Showtime missed word: {clean_mw}")

    for cl in clips:
        verdict = (cl.get("adult_verdict") or "").lower()
        if verdict in ("missed", "tricky") and cl.get("expected_text"):
            for w in _extract_focus_words(str(cl["expected_text"])):
                rec_words.append(w)

    observed_skills = _observed_skills_from_output(phonetic_signals, word_observations)

    for sk in skills:
        sid = sk["skill_id"]
        if int(sk["total_trials"]) <= 0 and sid not in observed_skills:
            continue

        misses = missed_by_skill.get(sid, [])
        obs_misses = [
            o for o in word_observations
            if (o["skill_id"] == sid or infer_word_skill_id(o["word"]) == sid)
            and o["outcome"] in ("adult_helped", "substituted", "missed")
        ]
        cur_scaffold = int(sk["scaffold_level"])
        cur_weight = float(sk["extra_rep_weight"])

        if misses or obs_misses:
            miss_cnt = len(misses) + len(obs_misses)
            new_weight = _clamp_weight(max(cur_weight, 1.25 + 0.1 * min(4, miss_cnt)))
            new_scaffold = _clamp_scaffold_step(cur_scaffold + (1 if miss_cnt >= 2 else 0), cur_scaffold)
            sample_words = misses[:3] or [o["word"] for o in obs_misses[:3]]
            note = f"Observed {miss_cnt} miss(es) on {', '.join(sample_words)}; adding gentle review."
            for missed_item in misses:
                extracted = _extract_focus_words(missed_item)
                if not extracted and " " not in missed_item:
                    extracted = [missed_item.lower()]
                for w in extracted:
                    if w not in rec_words:
                        rec_words.append(w)
            for om in obs_misses:
                if om["word"] not in rec_words:
                    rec_words.append(om["word"])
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

    tricky_pages = sum(1 for p in showtime_pages if p.get("adult_rating") == "tricky")
    total_misses = sum(len(v) for v in missed_by_skill.values())
    ready_to_advance = bool(total_misses <= 1 and tricky_pages == 0 and len(trials) > 0)
    if showtime_pages and len({p["page_num"] for p in showtime_pages}) < 5:
        ready_to_advance = False
        mastery_rationale = "Waiting for all 5 Showtime pages before advancing."
    elif total_misses > 1 or tricky_pages > 0:
        mastery_rationale = "Extra playful practice on missed contrast words will build confidence first."
    else:
        mastery_rationale = "Consistent accuracy across recent decoding items."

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
        "phonetic_signals": phonetic_signals,
        "word_observations": word_observations,
        "ready_to_advance": ready_to_advance,
        "mastery_rationale": mastery_rationale,
    }


def _normalize_judge_output(
    raw: dict[str, Any],
    current_skills: dict[str, dict[str, Any]],
    *,
    has_audio_clips: bool = True,
) -> dict[str, Any]:
    """Sanitize and clamp parsed JSON output; break cvc_bd deadlock when evidence exists; enforce +-1 scaffold bound."""
    summary_text = str(raw.get("summary_text") or "Steady phonics progress.").strip()

    raw_signals = raw.get("phonetic_signals") or []
    norm_signals: list[dict[str, Any]] = []
    if isinstance(raw_signals, list):
        for item in raw_signals[:12]:
            if not isinstance(item, dict):
                continue
            sk = str(item.get("signal_key") or "").strip()
            if not sk:
                continue
            norm_key = signals.normalize_signal_key(sk)
            try:
                sev = round(max(0.0, min(1.0, float(item.get("severity", 0.5)))), 3)
            except (TypeError, ValueError):
                sev = 0.5
            ev_words = [str(w).strip().lower() for w in (item.get("evidence_words") or []) if str(w).strip()][:8]
            c_pairs = [
                [str(p[0]).strip().lower(), str(p[1]).strip().lower()]
                for p in (item.get("contrast_pairs") or [])
                if isinstance(p, (list, tuple)) and len(p) >= 2 and str(p[0]).strip() and str(p[1]).strip()
            ][:6]
            norm_signals.append({
                "signal_key": norm_key,
                "category": str(item.get("category") or signals.infer_signal_category(norm_key)).strip(),
                "severity": sev,
                "error_pattern": str(item.get("error_pattern") or "").strip(),
                "evidence_words": ev_words,
                "contrast_pairs": c_pairs,
            })

    raw_obs = raw.get("word_observations") or []
    norm_obs: list[dict[str, Any]] = []
    valid_outcomes = {"independent", "self_corrected", "adult_helped", "substituted", "missed"}
    if isinstance(raw_obs, list):
        for item in raw_obs[:24]:
            if not isinstance(item, dict):
                continue
            word = str(item.get("word") or "").strip().lower()
            if not word:
                continue
            outcome = str(item.get("outcome") or "independent").strip().lower()
            if outcome not in valid_outcomes:
                outcome = "independent"
            sid = str(item.get("skill_id") or "").strip()
            if sid not in VALID_SKILL_IDS:
                sid = infer_word_skill_id(word) or ""
            norm_obs.append({
                "word": word,
                "skill_id": sid,
                "outcome": outcome,
                "child_said": str(item.get("child_said") or "").strip(),
                "note": str(item.get("note") or "").strip(),
            })

    observed_skills = _observed_skills_from_output(
        norm_signals, norm_obs, has_audio_clips=has_audio_clips
    )

    raw_adj = raw.get("skill_adjustments") or {}
    normalized_adj: dict[str, dict[str, Any]] = {}
    if isinstance(raw_adj, dict):
        for sid, val in raw_adj.items():
            if sid not in VALID_SKILL_IDS or not isinstance(val, dict):
                continue
            cur = current_skills.get(sid)
            if not cur or (int(cur.get("total_trials", 0)) <= 0 and sid not in observed_skills):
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

    ready_raw = raw.get("ready_to_advance")
    ready_to_advance = bool(ready_raw) if ready_raw is not None else None
    mastery_rationale = str(raw.get("mastery_rationale") or "").strip()

    return {
        "summary_text": summary_text,
        "skill_adjustments": normalized_adj,
        "recommended_words": rec_words,
        "phonetic_signals": norm_signals,
        "word_observations": norm_obs,
        "ready_to_advance": ready_to_advance,
        "mastery_rationale": mastery_rationale,
    }


def _format_offset_mmss(offset_ms: int) -> str:
    sec = max(0, int(offset_ms) // 1000)
    return f"{sec // 60}:{sec % 60:02d}"


def _is_fallback_judgment_row(row: dict[str, Any]) -> bool:
    return '"fallback_' in str(row.get("raw_response") or "")


def _iso_date_str(ts: str) -> str:
    raw = str(ts or "").strip()
    if len(raw) >= 10 and raw[4] == "-" and raw[7] == "-":
        return raw[:10]
    return raw or "unknown"


def _iso_week_key(date_str: str) -> str:
    try:
        dt = datetime.strptime(date_str[:10], "%Y-%m-%d")
        iso = dt.isocalendar()
        return f"{iso.year}-W{iso.week:02d}"
    except ValueError:
        return date_str[:7] if len(date_str) >= 7 else "unknown"


def _truncate_excerpt(text: str, max_chars: int = COMPACT_ENTRY_MAX_CHARS) -> str:
    cleaned = " ".join(str(text or "").split())
    if len(cleaned) <= max_chars:
        return cleaned
    cut = cleaned[: max_chars - 1].rsplit(" ", 1)[0].rstrip(",;:")
    return (cut or cleaned[: max_chars - 1]) + "…"


def _safe_json_list(raw: Any) -> list[Any]:
    if isinstance(raw, list):
        return raw
    if not raw:
        return []
    try:
        parsed = json.loads(str(raw))
        return parsed if isinstance(parsed, list) else []
    except (TypeError, ValueError):
        return []


def _extract_signal_keys(row: dict[str, Any]) -> list[str]:
    keys: list[str] = []
    for item in _safe_json_list(row.get("phonetic_signals_json")):
        if isinstance(item, dict):
            sk = str(item.get("signal_key") or "").strip()
            if sk and sk not in keys:
                keys.append(sk)
    return keys


def _extract_recommended_words(row: dict[str, Any]) -> list[str]:
    words: list[str] = []
    for w in _safe_json_list(row.get("recommended_words_json")):
        clean = str(w or "").strip().lower()
        if clean and clean not in words:
            words.append(clean)
    return words


def _compact_bucket(period: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
    dates = sorted(_iso_date_str(str(r.get("created_at") or "")) for r in rows)
    start_date, end_date = dates[0], dates[-1]
    date_range = start_date if start_date == end_date else f"{start_date} to {end_date}"
    sig_counts: Counter[str] = Counter()
    word_counts: Counter[str] = Counter()
    ready_count = 0
    excerpts: list[str] = []
    for r in rows:
        if r.get("ready_to_advance") in (1, True):
            ready_count += 1
        for sk in _extract_signal_keys(r):
            sig_counts[sk] += 1
        for w in _extract_recommended_words(r):
            word_counts[w] += 1
        dt = _iso_date_str(str(r.get("created_at") or ""))
        excerpts.append(f"{dt}: {_truncate_excerpt(str(r.get('summary_text') or ''))}")

    digest = ""
    for ex in excerpts:
        candidate = ex if not digest else f"{digest} | {ex}"
        if len(candidate) > COMPACT_BUCKET_DIGEST_MAX_CHARS:
            if not digest:
                digest = _truncate_excerpt(ex, COMPACT_BUCKET_DIGEST_MAX_CHARS)
            break
        digest = candidate

    return {
        "period": period,
        "date_range": date_range,
        "analysis_count": len(rows),
        "ready_to_advance_count": ready_count,
        "top_signals": dict(sig_counts.most_common(6)),
        "top_recommended_words": [w for w, _ in word_counts.most_common(6)],
        "digest": digest,
    }


def build_prior_analysis_history(
    judgment_rows: list[dict[str, Any]],
    *,
    recent_limit: int = RECENT_FULL_SUMMARIES,
    max_compacted_buckets: int = MAX_COMPACTED_BUCKETS,
) -> dict[str, Any]:
    """Build dated recent summaries + compacted weekly digests from prior non-fallback judgments."""
    non_fallback = [r for r in judgment_rows if not _is_fallback_judgment_row(r)]
    non_fallback.sort(key=lambda r: (str(r.get("created_at") or ""), int(r.get("id") or 0)))

    total = len(non_fallback)
    if total == 0:
        return {
            "total_prior_analyses": 0,
            "recent_summaries": [],
            "compacted_older_summaries": [],
        }

    recent_rows = non_fallback[-recent_limit:] if recent_limit > 0 else []
    older_rows = non_fallback[:-recent_limit] if recent_limit > 0 else non_fallback

    recent_summaries = [
        {
            "id": int(r.get("id") or 0),
            "date": _iso_date_str(str(r.get("created_at") or "")),
            "created_at": str(r.get("created_at") or ""),
            "ready_to_advance": None if r.get("ready_to_advance") is None else bool(r.get("ready_to_advance")),
            "summary_text": str(r.get("summary_text") or "").strip(),
            "mastery_rationale": _truncate_excerpt(str(r.get("mastery_rationale") or ""), 240),
            "signal_keys": _extract_signal_keys(r),
            "recommended_words": _extract_recommended_words(r)[:6],
        }
        for r in recent_rows
    ]

    buckets_by_week: dict[str, list[dict[str, Any]]] = {}
    for r in older_rows:
        wk = _iso_week_key(_iso_date_str(str(r.get("created_at") or "")))
        buckets_by_week.setdefault(wk, []).append(r)

    week_keys = sorted(buckets_by_week.keys())
    compacted: list[dict[str, Any]] = []
    if len(week_keys) > max_compacted_buckets:
        overflow_weeks = week_keys[: len(week_keys) - max_compacted_buckets + 1]
        overflow_rows = [r for wk in overflow_weeks for r in buckets_by_week[wk]]
        compacted.append(_compact_bucket("earlier", overflow_rows))
        keep_weeks = week_keys[len(week_keys) - max_compacted_buckets + 1 :]
    else:
        keep_weeks = week_keys

    for wk in keep_weeks:
        compacted.append(_compact_bucket(wk, buckets_by_week[wk]))

    return {
        "total_prior_analyses": total,
        "recent_summaries": recent_summaries,
        "compacted_older_summaries": compacted,
    }


def _call_gemini_judge(
    api_key: str,
    child_name: str,
    skills: list[dict[str, Any]],
    trials: list[dict[str, Any]],
    showtime_pages: list[dict[str, Any]],
    clips: list[dict[str, Any]],
    *,
    last_judgment_at: str | None = None,
    child_profile: dict[str, Any] | None = None,
    snapshots: list[dict[str, Any]] | None = None,
    prior_analysis_history: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], str]:
    """Invoke gemini-4-neon (thinking_level='high') with telemetry, audio clips, and lossy WebP screen snapshots."""
    if JUDGE_MODEL.startswith("gemini-3.1"):
        raise RuntimeError(f"Forbidden model ID: {JUDGE_MODEL}")

    client = genai.Client(api_key=api_key)
    snap_list = list(snapshots or [])

    prof = child_profile or {}
    age_years = prof.get("age_years")
    age_label = f"{float(age_years):g}-year-old" if age_years is not None else "4.5-year-old"
    accent = str(prof.get("accent") or "").strip()
    pronouns = str(prof.get("pronouns") or "").strip().lower()
    subj_pronoun = "he" if "he" in pronouns else ("she" if "she" in pronouns else "they")
    accent_clause = ""
    if any(tok in accent.lower() for tok in ("aus", "aussie", "au-en", "en-au")):
        accent_clause = (
            "IMPORTANT ACCENT NOTE: The child speaks with an Australian accent. Do NOT mark standard "
            "Australian English phonology as decoding errors (non-rhotic /r/ in car/park/shark/star, "
            "broad TRAP-BATH /ɑː/ in bath/path/fast, raised DRESS vowel in bed/red, FACE diphthong /æɪ/ in cake/cape/lake, "
            "GOAT diphthong /əʉ/). "
        )
    elif accent:
        accent_clause = (
            f"IMPORTANT ACCENT NOTE: The child speaks with a {accent} accent. Distinguish natural accent differences from decoding errors. "
        )

    skills_csv = ", ".join(ORDERED_SKILL_IDS)
    context_payload = {
        "child_name": child_name,
        "child_age_years": age_years,
        "child_accent": accent,
        "child_pronouns": pronouns,
        "last_judgment_at": last_judgment_at,
        "prior_analysis_history": prior_analysis_history or {
            "total_prior_analyses": 0,
            "recent_summaries": [],
            "compacted_older_summaries": [],
        },
        "skills": skills,
        "recent_trials": trials,
        "recent_showtime_pages": showtime_pages,
        "audio_clips_metadata": [
            {
                "id": c["id"],
                "session_id": c.get("session_id") or "",
                "chunk_index": int(c.get("chunk_index") or 0),
                "is_final": bool(c.get("is_final", 1)),
                "segment_start_ms": int(c.get("segment_start_ms") or 0),
                "segment_end_ms": int(c.get("segment_end_ms") or 0),
                "mode": c.get("mode") or "together",
                "context_type": c["context_type"],
                "expected_text": c["expected_text"],
                "human_label_text": c["human_label_text"],
                "adult_verdict": c["adult_verdict"],
                "duration_ms": c["duration_ms"],
            }
            for c in clips
        ],
        "screen_snapshots_metadata": [
            {
                "id": s["id"],
                "session_id": s.get("session_id") or "",
                "chunk_index": int(s.get("chunk_index") or 0),
                "offset_ms": int(s.get("offset_ms") or 0),
                "offset_mmss": _format_offset_mmss(int(s.get("offset_ms") or 0)),
                "context_type": s.get("context_type") or "",
                "label": s.get("label") or "",
                "width": int(s.get("width") or 0),
                "height": int(s.get("height") or 0),
            }
            for s in snap_list
        ],
    }

    prompt_text = (
        f"You are an encouraging early-literacy pedagogical coach reviewing a {age_label} child's "
        f"ReadQuest phonics session (skills: {skills_csv}; scaffolds 0..3 where 3=full guides, 0=plain print). "
        f"{accent_clause}"
        "Analyze the attached JSON session telemetry (reaction times, hasty taps <1200ms, minimal-pair confusions, "
        "Showtime parent ratings), any newly attached unjudged child voice audio clips (including multi-chunk rolling "
        "`reading_session` / `showtime_session` / `srs_session` recordings ordered by chunk_index and annotated with `[mm:ss]` timeline markers), "
        "AND any attached lossy WebP screen snapshots (`image/webp`) captured during the session. "
        "USE THE SCREEN SNAPSHOTS: They show the exact screen the child was looking at (all Word Door options/distractors, "
        "Switch-It tile bank & letter slots, visual scaffolds like macrons/silent-e/dots, Silly Match illustrations, Showtime pages, "
        "or SRS flashcards) at matching `[mm:ss]` timestamps. Always check the screenshots before marking an utterance as an error—"
        "for instance, if the child reads a Word Door distractor word left-to-right aloud accurately, credit that as accurate reading "
        "of the on-screen distractor rather than a misreading of the target word, and note any visual/scaffold confusion you spot on screen. "
        "TRENDS & ANTI-OVERFITTING: Review `prior_analysis_history` (`recent_summaries` and `compacted_older_summaries`, all dated) "
        "to see longitudinal trends—distinguish persistent multi-session patterns from one-off slips. "
        "If audio suggests the child is tired, distracted, or in a busy/noisy environment (e.g., background chatter, end-of-book fatigue, "
        "or sudden dips on previously steady skills), mention that gently in `summary_text` and do NOT overfit: avoid large "
        "`extra_rep_weight` spikes or scaffold regressions based on a single noisy or fatigued session alone. "
        "IMPORTANT EVALUATION BOUNDARY: `audio_clips_metadata` and `screen_snapshots_metadata` contain ONLY newly captured unjudged media since the previous judgment. "
        "If `audio_clips_metadata` is empty, do NOT recall, quote, or invent prior audio observations. "
        "Emit `word_observations` and `phonetic_signals` ONLY from newly attached unjudged audio clips and trials/pages "
        "marked `is_new_since_last_judgment: true` (use older trials/pages with `is_new_since_last_judgment: false` and `prior_analysis_history` ONLY for high-level trend context and `ready_to_advance`). "
        f"Listen carefully across the new audio for what the child read aloud well, where {subj_pronoun} hesitated, self-corrected, "
        "or substituted sounds (short vowels i/e/a/o/u, b/d/g onset confusion, final consonant coda dropping, digraphs/floss/blends, Magic-e vowels, sight words).\n"
        "Return strict JSON matching the schema with:\n"
        "1) concise parent-friendly summary_text (2-5 sentences),\n"
        f"2) skill_adjustments for ANY skill in ({skills_csv}) with total_trials > 0 OR observed in new audio/word_observations (including cvc_bd and newer unit skills!), "
        "with extra_rep_weight in [0.5, 2.0], recommended_scaffold within +-1 of current scaffold_level in [0, 3], and brief note,\n"
        "3) 2-6 recommended_words from the child's phonics curriculum,\n"
        f"4) phonetic_signals using canonical keys ({_CANONICAL_SIGNALS_DESC}, or sight_leech:<word>) ONLY when evidenced in new telemetry/audio,\n"
        "5) word_observations listing words actually heard in newly attached unjudged audio clips or missed in new Showtime/trials "
        "(if zero audio clips are attached and no new missed words exist, return word_observations: []),\n"
        "6) ready_to_advance (bool) and brief mastery_rationale.\n\n"
        f"TELEMETRY:\n{json.dumps(context_payload, indent=2)}"
    )

    contents: list[Any] = [prompt_text]
    audio_attached_bytes = 0
    for clip in clips:
        try:
            audio_bytes = _read_clip_bytes(clip["child_id"], clip["file_path"])
            if audio_bytes and (audio_attached_bytes + len(audio_bytes) <= 12 * 1024 * 1024):
                audio_attached_bytes += len(audio_bytes)
                chunk_idx = int(clip.get("chunk_index") or 0)
                seg_start = int(clip.get("segment_start_ms") or 0)
                seg_end = int(clip.get("segment_end_ms") or 0)
                contents.append(
                    f"Audio clip {clip['id']} (session={clip.get('session_id') or ''}, chunk_index={chunk_idx}, "
                    f"segment_ms={seg_start}..{seg_end}, type={clip['context_type']}, duration_ms={clip['duration_ms']}, "
                    f"timeline_or_expected:\n{clip['expected_text']}\n"
                    f"adult_verdict='{clip['adult_verdict']}', human_label='{clip['human_label_text']}'):"
                )
                contents.append(
                    types.Part.from_bytes(
                        data=audio_bytes,
                        mime_type=clip.get("mime_type") or "audio/webm",
                    )
                )
        except (OSError, ValueError) as exc:
            logger.warning("Skipping unreadable audio clip %s: %s", clip.get("id"), exc)

    image_attached_bytes = 0
    for snap in snap_list:
        try:
            img_bytes = _read_snapshot_bytes(snap["child_id"], snap["file_path"])
            if img_bytes and (image_attached_bytes + len(img_bytes) <= 4 * 1024 * 1024):
                image_attached_bytes += len(img_bytes)
                stamp = _format_offset_mmss(int(snap.get("offset_ms") or 0))
                contents.append(
                    f"Screen snapshot {snap['id']} at [{stamp}] "
                    f"(session={snap.get('session_id') or ''}, chunk_index={int(snap.get('chunk_index') or 0)}, "
                    f"type={snap.get('context_type') or ''}, label='{snap.get('label') or ''}'):"
                )
                contents.append(
                    types.Part.from_bytes(
                        data=img_bytes,
                        mime_type=snap.get("mime_type") or "image/webp",
                    )
                )
        except (OSError, ValueError) as exc:
            logger.warning("Skipping unreadable screen snapshot %s: %s", snap.get("id"), exc)

    config = types.GenerateContentConfig(
        response_mime_type="application/json",
        response_schema=JudgeOutputSchema,
        temperature=0.2,
        thinking_config=types.ThinkingConfig(thinking_level="high"),
    )

    response = client.models.generate_content(
        model=JUDGE_MODEL,
        contents=contents,
        config=config,
    )

    raw_text = response.text or ""
    parsed = json.loads(raw_text)
    return parsed, raw_text


def _select_ordered_clips(conn, child_id: str, limit: int = 8) -> list[dict[str, Any]]:
    """Select unjudged clips only and keep multi-chunk session segments ordered by chunk_index ASC."""
    store = as_store(conn)
    all_unjudged = store.list_audio_clips(child_id, judged=0)

    def _primary_sort_key(c: dict[str, Any]) -> tuple[int, str, int]:
        is_non_session = 0 if c.get("context_type") in ("reading_session", "showtime_session") else 1
        # Invert created_at descending via separate sort pass below
        return (is_non_session, str(c.get("created_at") or ""), int(c.get("chunk_index") or 0))

    # Stable multi-key sort: chunk_index ASC, then created_at DESC, then session-type priority ASC
    ordered = sorted(all_unjudged, key=lambda c: int(c.get("chunk_index") or 0))
    ordered.sort(key=lambda c: str(c.get("created_at") or ""), reverse=True)
    ordered.sort(key=lambda c: 0 if c.get("context_type") in ("reading_session", "showtime_session") else 1)
    primary_rows = ordered[:limit]
    by_id: dict[str, dict[str, Any]] = {str(r["id"]): dict(r) for r in primary_rows}

    # Expand full multi-chunk sequence for any session_id present in primary_rows
    sess_ids = list(
        dict.fromkeys(
            str(r["session_id"])
            for r in primary_rows
            if str(r.get("session_id") or "").strip()
        )
    )
    for sid in sess_ids[:2]:
        if len(by_id) >= limit:
            break
        chunk_rows = [c for c in all_unjudged if str(c.get("session_id") or "") == sid]
        chunk_rows.sort(key=lambda c: (int(c.get("chunk_index") or 0), str(c.get("created_at") or "")))
        for cr in chunk_rows:
            if len(by_id) >= limit:
                break
            by_id.setdefault(str(cr["id"]), dict(cr))

    clips = list(by_id.values())
    sess_first_ts: dict[str, str] = {}
    for c in clips:
        key = str(c.get("session_id") or c["id"])
        ts = str(c.get("created_at") or "")
        if key not in sess_first_ts or ts < sess_first_ts[key]:
            sess_first_ts[key] = ts

    clips.sort(
        key=lambda c: (
            int(c.get("judged") or 0),
            sess_first_ts.get(str(c.get("session_id") or c["id"]), ""),
            int(c.get("chunk_index") or 0),
            str(c.get("created_at") or ""),
        )
    )
    return clips[:limit]


def _select_session_snapshots(
    conn,
    child_id: str,
    clips: list[dict[str, Any]],
    limit: int = 16,
) -> list[dict[str, Any]]:
    """Select unjudged lossy WebP screen snapshots matching the judged clip sessions (or latest unjudged)."""
    store = as_store(conn)
    unjudged = store.list_session_snapshots(child_id, judged=0, order_asc=True)
    if not unjudged:
        return []

    clip_session_ids = [
        str(c.get("session_id") or "").strip()
        for c in clips
        if str(c.get("session_id") or "").strip()
    ]
    if clip_session_ids:
        sess_order = {sid: idx for idx, sid in enumerate(dict.fromkeys(clip_session_ids))}
        matched = [
            s for s in unjudged if str(s.get("session_id") or "").strip() in sess_order
        ]
        if matched:
            matched.sort(
                key=lambda s: (
                    sess_order[str(s.get("session_id") or "").strip()],
                    int(s.get("chunk_index") or 0),
                    int(s.get("offset_ms") or 0),
                    str(s.get("created_at") or ""),
                )
            )
            return matched[:limit]

    # Fallback: include latest session's unjudged snapshots if clips were absent (e.g., mic denied)
    unjudged.sort(
        key=lambda s: (
            str(s.get("created_at") or ""),
            int(s.get("chunk_index") or 0),
            int(s.get("offset_ms") or 0),
        )
    )
    return unjudged[-limit:]


def run_judgment(child_id: str) -> dict[str, Any]:
    """Run multimodal pedagogical evaluation for child_id, persist judgment & sync signals/SRS/playlists."""
    with store_session() as store:
        prof = store.get_profile(child_id)
        if not prof:
            raise KeyError(f"Unknown child_id: {child_id}")

        skill_rows = store.list_skill_states(child_id)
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

        last_judgment_at = store.get_last_non_fallback_judgment_at(child_id)
        history_rows = store.list_llm_judgments(child_id, limit=200)
        prior_analysis_history = build_prior_analysis_history(history_rows)

        trial_rows = store.list_trials(child_id, order_desc=True, limit=30)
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
                "mode": r.get("mode") or "together",
                "created_at": r["created_at"],
                "is_new_since_last_judgment": bool(
                    last_judgment_at is None or str(r["created_at"]) > last_judgment_at
                ),
            }
            for r in trial_rows
        ]

        page_rows = store.list_showtime_pages(child_id, order_desc=True, limit=10)
        pages_list = [
            {
                "book_id": r["book_id"],
                "page_num": int(r["page_num"]),
                "page_text": r["page_text"],
                "adult_rating": r["adult_rating"],
                "missed_words": json.loads(r["missed_words_json"] or "[]"),
                "human_transcript": r["human_transcript"],
                "turn_role": r.get("turn_role") or "child",
                "skipped": bool(r.get("skipped") or 0),
                "created_at": r["created_at"],
                "is_new_since_last_judgment": bool(
                    last_judgment_at is None or str(r["created_at"]) > last_judgment_at
                ),
            }
            for r in page_rows
        ]

        clips_list = _select_ordered_clips(store, child_id, limit=8)
        snapshots_list = _select_session_snapshots(store, child_id, clips_list, limit=16)

    api_key = load_gemini_api_key()
    service_logger = logging.getLogger("uvicorn.error")
    new_trials_cnt = sum(1 for t in trials_list if t["is_new_since_last_judgment"])
    new_pages_cnt = sum(1 for p in pages_list if p["is_new_since_last_judgment"])
    service_logger.info(
        "[judge] Starting judgment for child=%s (unjudged_clips=%d, unjudged_snapshots=%d, new_trials=%d/%d, new_pages=%d/%d, prior_recent=%d, prior_buckets=%d, has_api_key=%s)",
        child_id,
        len(clips_list),
        len(snapshots_list),
        new_trials_cnt,
        len(trials_list),
        new_pages_cnt,
        len(pages_list),
        len(prior_analysis_history["recent_summaries"]),
        len(prior_analysis_history["compacted_older_summaries"]),
        bool(api_key),
    )
    raw_response = ""
    used_gemini = False
    has_clips = bool(clips_list)
    if api_key:
        try:
            raw_parsed, raw_response = _call_gemini_judge(
                api_key=api_key,
                child_name=str(prof["name"]),
                skills=skills_list,
                trials=trials_list,
                showtime_pages=pages_list,
                clips=clips_list,
                last_judgment_at=last_judgment_at,
                child_profile=prof,
                snapshots=snapshots_list,
                prior_analysis_history=prior_analysis_history,
            )
            normalized = _normalize_judge_output(raw_parsed, skills_by_id, has_audio_clips=has_clips)
            used_gemini = True
        except Exception as exc:
            logger.warning("Gemini judge call failed; using structured fallback: %s", exc)
            fallback = _build_heuristic_fallback(
                skills_list, trials_list, pages_list, clips_list, reason="Offline heuristic fallback"
            )
            normalized = _normalize_judge_output(fallback, skills_by_id, has_audio_clips=has_clips)
            raw_response = json.dumps({"fallback_error": str(exc)})
    else:
        fallback = _build_heuristic_fallback(
            skills_list, trials_list, pages_list, clips_list, reason="Offline heuristic fallback: no API key"
        )
        normalized = _normalize_judge_output(fallback, skills_by_id, has_audio_clips=has_clips)
        raw_response = json.dumps({"fallback_reason": "missing_api_key"})

    observed_skills = _observed_skills_from_output(
        normalized["phonetic_signals"], normalized["word_observations"], has_audio_clips=has_clips
    )
    now = utc_now_iso()

    with store_session() as store:
        for sid, adj in normalized["skill_adjustments"].items():
            snap = skills_by_id.get(sid)
            if not snap or (int(snap["total_trials"]) <= 0 and sid not in observed_skills):
                continue
            # Optimistic concurrency guard: do not overwrite if skill was updated since judgment started
            store.update_skill_state_if_unchanged(
                child_id,
                sid,
                expected_updated_at=snap["updated_at"],
                expected_total_trials=int(snap["total_trials"]),
                fields={
                    "extra_rep_weight": adj["extra_rep_weight"],
                    "scaffold_level": adj["recommended_scaffold"],
                    "updated_at": now,
                },
            )

        # Only mark clips & snapshots judged when real/mocked Gemini ran (preserve unjudged on offline fallback)
        if used_gemini:
            for clip in clips_list:
                store.update_audio_clip(child_id, str(clip["id"]), {"judged": 1})
            for snap in snapshots_list:
                store.update_session_snapshot(child_id, str(snap["id"]), {"judged": 1})

        signals.sync_from_judgment(
            store,
            child_id,
            normalized["phonetic_signals"],
            normalized["word_observations"],
            now_iso=now,
        )

        # Deterministically compile fresh Solo Play playlists from updated signals ($0 LLM)
        from backend import solo

        solo.refresh_playlists_for_child(
            store,
            child_id,
            source_summary=normalized["summary_text"],
        )

        ready_db_val = None if normalized["ready_to_advance"] is None else (1 if normalized["ready_to_advance"] else 0)
        judgment_id = store.insert_llm_judgment(
            child_id,
            {
                "created_at": now,
                "model_id": JUDGE_MODEL,
                "summary_text": normalized["summary_text"],
                "skill_adjustments_json": json.dumps(normalized["skill_adjustments"]),
                "recommended_words_json": json.dumps(normalized["recommended_words"]),
                "raw_response": raw_response,
                "phonetic_signals_json": json.dumps(normalized["phonetic_signals"]),
                "word_observations_json": json.dumps(normalized["word_observations"]),
                "ready_to_advance": ready_db_val,
                "mastery_rationale": normalized["mastery_rationale"],
            },
        )

    service_logger.info(
        "[judge] Finished judgment id=%d for child=%s (model=%s, used_gemini=%s, clips_judged=%d, snapshots_judged=%d, signals=%d, ready_to_advance=%s)",
        judgment_id,
        child_id,
        JUDGE_MODEL,
        used_gemini,
        len(clips_list) if used_gemini else 0,
        len(snapshots_list) if used_gemini else 0,
        len(normalized["phonetic_signals"]),
        normalized["ready_to_advance"],
    )

    return {
        "id": judgment_id,
        "created_at": now,
        "model_id": JUDGE_MODEL,
        "summary_text": normalized["summary_text"],
        "skill_adjustments": normalized["skill_adjustments"],
        "recommended_words": normalized["recommended_words"],
        "phonetic_signals": normalized["phonetic_signals"],
        "word_observations": normalized["word_observations"],
        "ready_to_advance": normalized["ready_to_advance"],
        "mastery_rationale": normalized["mastery_rationale"],
    }
