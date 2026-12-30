"""Learner phonetic & sight-leech signals, decay weighting, solo readiness tracking, and Neon->SRS sync."""

from __future__ import annotations

import json
import math
import re
import sqlite3
from datetime import datetime, timezone
from typing import Any

from backend.curriculum import (
    DIGRAPHS,
    PHONEME_IDS,
    SINGLE_VOWELS,
    infer_word_skill_id,
    segment_word,
    strip_word_punctuation,
)
from backend.db import (
    INITIAL_SKILLS,
    SRS_SIGHT_WORDS,
    classify_srs_word,
    seed_initial_signals_for_reader,
    utc_now_iso,
)
from backend.store import DataStore, as_store

__all__ = [
    "CANONICAL_SIGNAL_KEYS",
    "canonical_signals_for_skill",
    "decay_signal_weight",
    "get_signals_summary",
    "infer_signal_category",
    "infer_signals_from_word_error",
    "normalize_signal_key",
    "record_solo_trial_signal",
    "record_together_trial_signal",
    "seed_initial_signals_for_reader",
    "signal_to_skill_id",
    "skill_id_to_primary_signal",
    "sync_from_judgment",
    "upsert_signal",
]

_MAGIC_E_GRAPHEMES: tuple[str, ...] = tuple(
    p for p in PHONEME_IDS if len(p) == 3 and p.endswith("_e") and p[0] in SINGLE_VOWELS
)


def canonical_signals_for_skill(skill_id: str) -> tuple[str, ...]:
    """Return canonical phonetic signal_key(s) associated with a curriculum skill_id."""
    sid = (skill_id or "").strip().lower()
    if sid == "cvc_bd":
        return (
            "letter_discrim:b_d_g",
            "coda_attention",
            "short_vowel:a",
            "short_vowel:e",
            "short_vowel:i",
            "short_vowel:o",
            "short_vowel:u",
            "short_vowel:i_a_swap",
        )
    if sid == "o_e":
        return ("short_vs_long:o_e", "short_vs_long:u_e")
    if sid == "ck_floss":
        return ("digraph:ck", "digraph:ll", "digraph:ss", "digraph:ff")
    if sid == "wh_ng":
        return ("digraph:wh", "digraph:ng")
    if sid in _MAGIC_E_GRAPHEMES:
        return (f"short_vs_long:{sid}",)
    if sid in DIGRAPHS:
        return (f"digraph:{sid}",)
    if sid:
        return (f"phonics:{sid}",)
    return ("short_vowel:a",)


def skill_id_to_primary_signal(skill_id: str, word: str = "") -> str:
    """Return the most specific canonical signal_key for a skill_id (and optional word)."""
    sid = (skill_id or "").strip().lower()
    if word:
        _, clean, _ = strip_word_punctuation(word)
        if clean:
            segs, _ = segment_word(clean)
            gids = {str(seg.get("grapheme_id") or "") for seg in segs}
            if sid == "o_e":
                if "u_e" in gids:
                    return "short_vs_long:u_e"
                return "short_vs_long:o_e"
            if sid == "wh_ng":
                if "ng" in gids and "wh" not in gids:
                    return "digraph:ng"
                return "digraph:wh"
            if sid == "ck_floss":
                for g in ("ck", "ll", "ss", "ff"):
                    if g in gids:
                        return f"digraph:{g}"
    sigs = canonical_signals_for_skill(sid)
    return sigs[0] if sigs else "letter_discrim:b_d_g"


def _build_canonical_signal_keys() -> frozenset[str]:
    keys: set[str] = {
        "short_vowel:a",
        "short_vowel:e",
        "short_vowel:i",
        "short_vowel:o",
        "short_vowel:u",
        "short_vowel:i_a_swap",
        "letter_discrim:b_d_g",
        "coda_attention",
        "hasty_tap_tendency",
    }
    for g in _MAGIC_E_GRAPHEMES:
        keys.add(f"short_vs_long:{g}")
    for d in DIGRAPHS:
        keys.add(f"digraph:{d}")
    for sid, _, _ in INITIAL_SKILLS:
        keys.update(canonical_signals_for_skill(sid))
    return frozenset(keys)


CANONICAL_SIGNAL_KEYS: frozenset[str] = _build_canonical_signal_keys()

_SAFE_WORD_RE = re.compile(r"[^a-z]")
_READY_MIN_NON_HASTY_ATTEMPTS = 6
_READY_MIN_ACCURACY = 0.80


def _clamp(val: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, val))


def normalize_signal_key(raw: str) -> str:
    """Normalize a raw phonetic or sight-leech signal key into canonical taxonomy."""
    key = (raw or "").strip().lower().replace(" ", "_")
    if not key:
        return "short_vowel:a"
    if key in CANONICAL_SIGNAL_KEYS or key.startswith("sight_leech:") or key.startswith("phonics:"):
        if key.startswith("sight_leech:"):
            word = _SAFE_WORD_RE.sub("", key.split(":", 1)[1])
            return f"sight_leech:{word or 'the'}"
        return key

    aliases = {
        "bdg": "letter_discrim:b_d_g",
        "b_d_g": "letter_discrim:b_d_g",
        "b/d/g": "letter_discrim:b_d_g",
        "b_d": "letter_discrim:b_d_g",
        "cvc_bd": "letter_discrim:b_d_g",
        "coda": "coda_attention",
        "final_consonant": "coda_attention",
        "a_e": "short_vs_long:a_e",
        "i_e": "short_vs_long:i_e",
        "o_e": "short_vs_long:o_e",
        "u_e": "short_vs_long:u_e",
        "magic_e": "short_vs_long:a_e",
        "i_a_swap": "short_vowel:i_a_swap",
        "i_a": "short_vowel:i_a_swap",
        "sh": "digraph:sh",
        "ch": "digraph:ch",
        "th": "digraph:th",
        "wh": "digraph:wh",
        "ng": "digraph:ng",
        "ck": "digraph:ck",
        "ll": "digraph:ll",
        "ss": "digraph:ss",
        "ff": "digraph:ff",
        "floss": "digraph:ll",
        "ck_floss": "digraph:ck",
        "wh_ng": "digraph:wh",
        "hasty_tap": "hasty_tap_tendency",
    }
    if key in aliases:
        return aliases[key]
    if key in {"a", "e", "i", "o", "u"}:
        return f"short_vowel:{key}"
    if "b" in key and "d" in key:
        return "letter_discrim:b_d_g"
    if "coda" in key or "final" in key:
        return "coda_attention"
    for g in _MAGIC_E_GRAPHEMES:
        if g in key:
            return f"short_vs_long:{g}"
    if "magic" in key:
        return "short_vs_long:a_e"
    if "i_a" in key:
        return "short_vowel:i_a_swap"
    for d in DIGRAPHS:
        if key == f"digraph:{d}" or key.endswith(f":{d}"):
            return f"digraph:{d}"
    return key


def infer_signal_category(signal_key: str) -> str:
    """Return broad category for a normalized signal key."""
    norm = normalize_signal_key(signal_key)
    if norm.startswith("short_vowel:"):
        return "short_vowel"
    if norm.startswith("letter_discrim:"):
        return "letter_discrim"
    if norm.startswith("short_vs_long:"):
        return "short_vs_long"
    if norm.startswith("digraph:"):
        return "digraph"
    if norm.startswith("sight_leech:"):
        return "sight_leech"
    if norm == "coda_attention":
        return "coda_attention"
    if norm == "hasty_tap_tendency":
        return "behavior"
    return "phonics"


def signal_to_skill_id(signal_key: str) -> str | None:
    """Map a signal_key to the coarse phonics skill_id when applicable."""
    norm = normalize_signal_key(signal_key)
    if norm == "digraph:sh":
        return "sh"
    if norm == "digraph:ch":
        return "ch"
    if norm == "digraph:th":
        return "th"
    if norm in {"digraph:wh", "digraph:ng"}:
        return "wh_ng"
    if norm in {"digraph:ck", "digraph:ll", "digraph:ss", "digraph:ff"}:
        return "ck_floss"
    if norm == "short_vs_long:a_e":
        return "a_e"
    if norm == "short_vs_long:i_e":
        return "i_e"
    if norm in {"short_vs_long:o_e", "short_vs_long:u_e"}:
        return "o_e"
    if norm in {"letter_discrim:b_d_g", "coda_attention"} or norm.startswith("short_vowel:"):
        return "cvc_bd"
    if norm.startswith("phonics:"):
        cand = norm.split(":", 1)[1]
        valid = {sid for sid, _, _ in INITIAL_SKILLS}
        return cand if cand in valid else None
    if norm.startswith("digraph:"):
        cand = norm.split(":", 1)[1]
        valid = {sid for sid, _, _ in INITIAL_SKILLS}
        return cand if cand in valid else None
    if norm.startswith("short_vs_long:"):
        cand = norm.split(":", 1)[1]
        valid = {sid for sid, _, _ in INITIAL_SKILLS}
        return cand if cand in valid else None
    return None


def decay_signal_weight(
    value: float,
    updated_at: str | None,
    *,
    now: datetime | None = None,
    half_life_days: float = 14.0,
) -> float:
    """Apply smooth exponential recency decay to a stored signal severity/score."""
    if not updated_at:
        return round(float(value), 4)
    try:
        dt = datetime.fromisoformat(updated_at)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return round(float(value), 4)
    ref = now or datetime.now(timezone.utc)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=timezone.utc)
    days = max(0.0, (ref - dt).total_seconds() / 86400.0)
    factor = math.pow(0.5, days / max(1.0, half_life_days))
    return round(float(value) * factor, 4)


def _clean_word_list(words: list[Any] | None, limit: int = 10) -> list[str]:
    out: list[str] = []
    for raw in words or []:
        _, clean, _ = strip_word_punctuation(str(raw))
        low = clean.lower()
        if low and low not in out:
            out.append(low)
        if len(out) >= limit:
            break
    return out


def _normalize_contrast_pairs(raw_pairs: list[Any] | None, limit: int = 8) -> list[list[str]]:
    out: list[list[str]] = []
    seen: set[tuple[str, str]] = set()
    for item in raw_pairs or []:
        pair: list[str] = []
        if isinstance(item, (list, tuple)) and len(item) >= 2:
            w1 = _SAFE_WORD_RE.sub("", str(item[0]).lower())
            w2 = _SAFE_WORD_RE.sub("", str(item[1]).lower())
            if w1 and w2:
                pair = [w1, w2]
        elif isinstance(item, str):
            parts = [
                _SAFE_WORD_RE.sub("", p.strip().lower())
                for p in re.split(r"[/<>\-|,]+|vs", item)
                if p.strip()
            ]
            if len(parts) >= 2 and parts[0] and parts[1]:
                pair = [parts[0], parts[1]]
        if pair:
            key = (pair[0], pair[1])
            if key not in seen:
                seen.add(key)
                out.append(pair)
        if len(out) >= limit:
            break
    return out


def upsert_signal(
    conn: DataStore | sqlite3.Connection,
    child_id: str,
    signal_key: str,
    *,
    category: str | None = None,
    severity: float = 0.5,
    evidence_words: list[str] | None = None,
    contrast_pairs: list[Any] | None = None,
    notes: str = "",
    source: str = "neon_judge",
    now_iso: str | None = None,
) -> dict[str, Any]:
    """Insert or reinforce a learner_signal row with recency-decayed weighting."""
    store = as_store(conn)
    norm_key = normalize_signal_key(signal_key)
    cat = (category or "").strip() or infer_signal_category(norm_key)
    sev = _clamp(float(severity), 0.05, 1.0)
    now = now_iso or utc_now_iso()
    clean_words = _clean_word_list(evidence_words)
    clean_pairs = _normalize_contrast_pairs(contrast_pairs)

    existing = store.get_learner_signal(child_id, norm_key)

    if existing is None:
        err_score = round(sev * 2.0, 3)
        store.insert_learner_signal(
            child_id,
            {
                "signal_key": norm_key,
                "category": cat,
                "error_score": err_score,
                "severity": round(sev, 3),
                "evidence_count": 1,
                "solo_attempts": 0,
                "solo_correct": 0,
                "solo_non_hasty_attempts": 0,
                "solo_non_hasty_correct": 0,
                "readiness_state": "needs_practice",
                "last_evidence_source": source,
                "contrast_pairs_json": json.dumps(clean_pairs),
                "evidence_words_json": json.dumps(clean_words),
                "notes": notes.strip(),
                "updated_at": now,
            },
        )
        return {
            "signal_key": norm_key,
            "category": cat,
            "severity": round(sev, 3),
            "readiness_state": "needs_practice",
        }

    decayed_sev = decay_signal_weight(float(existing["severity"]), str(existing["updated_at"]))
    decayed_err = decay_signal_weight(float(existing["error_score"]), str(existing["updated_at"]))
    new_sev = _clamp(max(decayed_sev * 0.85, sev) + 0.05 * sev, 0.05, 1.0)
    new_err = round(min(10.0, decayed_err + sev), 3)

    prev_words = json.loads(existing["evidence_words_json"] or "[]")
    merged_words = _clean_word_list([*clean_words, *prev_words], limit=12)
    prev_pairs = json.loads(existing["contrast_pairs_json"] or "[]")
    merged_pairs = _normalize_contrast_pairs([*clean_pairs, *prev_pairs], limit=10)

    readiness = str(existing["readiness_state"] or "needs_practice")
    if sev >= 0.65 and source in ("neon_judge", "together_trial"):
        readiness = "needs_practice"

    store.update_learner_signal(
        child_id,
        norm_key,
        {
            "category": cat,
            "error_score": new_err,
            "severity": round(new_sev, 3),
            "readiness_state": readiness,
            "last_evidence_source": source,
            "contrast_pairs_json": json.dumps(merged_pairs),
            "evidence_words_json": json.dumps(merged_words),
            "notes": notes.strip(),
            "updated_at": now,
        },
        increment_evidence=True,
        keep_notes_if_empty=True,
    )
    return {
        "signal_key": norm_key,
        "category": cat,
        "severity": round(new_sev, 3),
        "readiness_state": readiness,
    }


def _infer_solo_signal_key(solo_game_type: str, target_word: str) -> str:
    _, clean, _ = strip_word_punctuation(target_word)
    low = clean.lower()
    if solo_game_type == "sight_pop" or low in SRS_SIGHT_WORDS:
        return f"sight_leech:{low or 'the'}"
    skill = infer_word_skill_id(low)
    if skill and skill != "cvc_bd":
        return skill_id_to_primary_signal(skill, low)
    if solo_game_type == "sound_builders":
        if any(ch in low for ch in ("b", "d", "g")):
            return "letter_discrim:b_d_g"
        return "coda_attention"
    for v in ("i", "a", "o", "e", "u"):
        if v in low:
            return f"short_vowel:{v}"
    return "short_vowel:a"


def _extract_primary_spoken_attempt(raw_said: str, target_word: str) -> str:
    """Extract the first erroneous word token from strings like 'bit -> bite' or 'back / bick -> bike'."""
    text = (raw_said or "").strip().lower()
    if not text:
        return ""
    parts = [p.strip() for p in re.split(r"->|/|,", text) if p.strip()]
    for part in parts:
        _, cleaned, _ = strip_word_punctuation(part)
        word = _SAFE_WORD_RE.sub("", cleaned.lower())
        if word and word != target_word:
            return word
    _, fallback, _ = strip_word_punctuation(text)
    return _SAFE_WORD_RE.sub("", fallback.lower())


def _magic_e_signal_for_word(word: str) -> str | None:
    """Return 'short_vs_long:{v}_e' if `word` contains a Magic-e grapheme, else None."""
    if not word:
        return None
    segs, is_sight = segment_word(word)
    if is_sight:
        return None
    for seg in segs:
        gid = str(seg.get("grapheme_id") or "")
        if gid in _MAGIC_E_GRAPHEMES:
            return f"short_vs_long:{gid}"
    return None


def record_solo_trial_signal(
    conn: DataStore | sqlite3.Connection,
    child_id: str,
    signal_key: str,
    target_word: str,
    correct: bool,
    hasty_tap: bool,
    solo_game_type: str = "",
    now_iso: str | None = None,
) -> dict[str, Any]:
    """Update solo practice metrics for a signal without touching skill_state.

    Hasty taps (hasty_tap=True) are tracked in solo_attempts but NEVER receive
    positive non-hasty credit, severity reduction, or readiness promotion.
    Promotes readiness_state to 'ready_for_retest' at >=6 non-hasty attempts with >=0.80 accuracy.
    """
    store = as_store(conn)
    raw_key = (signal_key or "").strip()
    if not raw_key or raw_key in {"sight_anchor", "solo_warmup", "solo_finale"}:
        norm_key = _infer_solo_signal_key(solo_game_type, target_word)
    else:
        norm_key = normalize_signal_key(raw_key)

    cat = infer_signal_category(norm_key)
    now = now_iso or utc_now_iso()
    _, clean_word, _ = strip_word_punctuation(target_word)
    clean_lower = clean_word.lower()

    row = store.get_learner_signal(child_id, norm_key)

    if row is None:
        init_sev = 0.50
        store.insert_learner_signal(
            child_id,
            {
                "signal_key": norm_key,
                "category": cat,
                "error_score": round(init_sev * 2.0, 3),
                "severity": init_sev,
                "evidence_count": 0,
                "solo_attempts": 0,
                "solo_correct": 0,
                "solo_non_hasty_attempts": 0,
                "solo_non_hasty_correct": 0,
                "readiness_state": "needs_practice",
                "last_evidence_source": "solo_play",
                "contrast_pairs_json": "[]",
                "evidence_words_json": json.dumps([clean_lower] if clean_lower else []),
                "notes": "",
                "updated_at": now,
            },
        )
        row = store.get_learner_signal(child_id, norm_key)
    assert row is not None

    solo_attempts = int(row["solo_attempts"]) + 1
    solo_correct = int(row["solo_correct"]) + (1 if (correct and not hasty_tap) else 0)
    non_hasty_attempts = int(row["solo_non_hasty_attempts"])
    non_hasty_correct = int(row["solo_non_hasty_correct"])
    severity = float(row["severity"])
    readiness = str(row["readiness_state"] or "needs_practice")

    if not hasty_tap:
        non_hasty_attempts += 1
        if correct:
            non_hasty_correct += 1
            severity = _clamp(severity - 0.04, 0.10, 1.0)
        else:
            severity = _clamp(severity + 0.06, 0.10, 1.0)

        acc = non_hasty_correct / non_hasty_attempts if non_hasty_attempts > 0 else 0.0
        if non_hasty_attempts >= _READY_MIN_NON_HASTY_ATTEMPTS and acc >= _READY_MIN_ACCURACY:
            readiness = "ready_for_retest"
        elif non_hasty_attempts >= 2 and acc >= 0.65:
            readiness = "improving"
        else:
            readiness = "needs_practice"

    store.update_learner_signal(
        child_id,
        norm_key,
        {
            "solo_attempts": solo_attempts,
            "solo_correct": solo_correct,
            "solo_non_hasty_attempts": non_hasty_attempts,
            "solo_non_hasty_correct": non_hasty_correct,
            "severity": round(severity, 3),
            "readiness_state": readiness,
            "updated_at": now,
        },
    )

    if hasty_tap and not correct:
        upsert_signal(
            store,
            child_id,
            "hasty_tap_tendency",
            severity=0.45,
            evidence_words=[clean_lower] if clean_lower else [],
            notes="Fast tap (<1.2s) in solo play.",
            source="solo_play",
            now_iso=now,
        )

    return {
        "signal_key": norm_key,
        "category": cat,
        "severity": round(severity, 3),
        "solo_attempts": solo_attempts,
        "solo_correct": solo_correct,
        "solo_non_hasty_attempts": non_hasty_attempts,
        "solo_non_hasty_correct": non_hasty_correct,
        "readiness_state": readiness,
    }


def infer_signals_from_word_error(
    target_word: str,
    distractor_or_said: str = "",
    confusion_tag: str | None = None,
) -> list[tuple[str, float, list[list[str]]]]:
    """Infer phonetic/sight signal keys from a word miss and what was substituted."""
    _, t_clean, _ = strip_word_punctuation(target_word)
    tw = _SAFE_WORD_RE.sub("", t_clean.lower())
    dw = _extract_primary_spoken_attempt(distractor_or_said or "", tw)
    tag = (confusion_tag or "").strip().lower()
    if not tw:
        return []

    found: list[tuple[str, float, list[list[str]]]] = []
    pair = [[tw, dw]] if dw and dw != tw else []

    if tw in SRS_SIGHT_WORDS:
        found.append((f"sight_leech:{tw}", 0.72, pair))
        return found

    if tag in {"i->a", "a->i"} or ({tw, dw} == {"dish", "dash"}) or ({tw, dw} == {"big", "bag"}):
        found.append(("short_vowel:i_a_swap", 0.78, pair))
    if tag in {"b->d", "d->b", "b->g", "g->b"} or (
        len(tw) == len(dw) >= 3 and tw[1:] == dw[1:] and {tw[0], dw[0]}.issubset({"b", "d", "g"})
    ):
        found.append(("letter_discrim:b_d_g", 0.80, pair))

    # Inflectional / final-coda omission or addition (e.g. rides->ride, sits->sit, bike->bikes, hop->hopped)
    if dw and dw != tw and (
        (tw.endswith("s") and tw[:-1] == dw)
        or (dw.endswith("s") and dw[:-1] == tw)
        or (dw.endswith("ed") and dw.startswith(tw))
        or (tw.endswith("ed") and tw.startswith(dw))
    ):
        found.append(("coda_attention", 0.65, pair))

    # Magic-e short vs. long vowel confusion (a_e, i_e, o_e, u_e)
    magic_e_sig: str | None = None
    if "->" in tag:
        left, right = tag.split("->", 1)
        if left in _MAGIC_E_GRAPHEMES:
            magic_e_sig = f"short_vs_long:{left}"
        elif right in _MAGIC_E_GRAPHEMES:
            magic_e_sig = f"short_vs_long:{right}"
    if magic_e_sig is None and dw and dw != tw:
        if tw.endswith("e") and not dw.endswith("e") and tw[:-1] == dw:
            magic_e_sig = _magic_e_signal_for_word(tw)
        elif dw.endswith("e") and not tw.endswith("e") and dw[:-1] == tw:
            magic_e_sig = _magic_e_signal_for_word(dw)
    if magic_e_sig is not None:
        found.append((magic_e_sig, 0.76, pair))

    if "->" in tag:
        left, right = tag.split("->", 1)
        if left in SINGLE_VOWELS and right not in _MAGIC_E_GRAPHEMES:
            found.append((f"short_vowel:{left}", 0.70, pair))
        elif left in DIGRAPHS:
            found.append((f"digraph:{left}", 0.70, pair))
        elif right in DIGRAPHS and left in {"s", "c", "t", "w", "n", "k", "l", "f"}:
            found.append((f"digraph:{right}", 0.70, pair))
        elif len(tw) >= 3 and len(dw) >= 3 and tw[:2] == dw[:2] and tw[-1] != dw[-1]:
            found.append(("coda_attention", 0.65, pair))

    if not found:
        skill = infer_word_skill_id(tw)
        if skill and skill != "cvc_bd":
            sig_key = skill_id_to_primary_signal(skill, tw)
            sev = 0.62 if sig_key.startswith("short_vs_long:") else 0.60
            found.append((sig_key, sev, pair))
        else:
            if any(c in tw for c in ("b", "d", "g")):
                found.append(("letter_discrim:b_d_g", 0.62, pair))
            for ch in tw:
                if ch in SINGLE_VOWELS:
                    found.append((f"short_vowel:{ch}", 0.58, pair))
                    break
    return found


def record_together_trial_signal(
    conn: DataStore | sqlite3.Connection,
    child_id: str,
    target_word: str,
    distractor_chosen: str | None,
    confusion_tag: str | None,
    hasty_tap: bool,
    skill_id: str = "",
    now_iso: str | None = None,
) -> None:
    """Record signals inferred from a Together trial miss or hasty tap."""
    store = as_store(conn)
    now = now_iso or utc_now_iso()
    if hasty_tap:
        upsert_signal(
            store,
            child_id,
            "hasty_tap_tendency",
            severity=0.55,
            evidence_words=[target_word] if not target_word.startswith("s_u") else [],
            notes="Hasty tap (<1.2s) during Together lesson.",
            source="together_trial",
            now_iso=now,
        )

    if target_word.startswith("s_u"):
        return

    inferred = infer_signals_from_word_error(
        target_word,
        distractor_chosen or "",
        confusion_tag,
    )
    if not inferred and skill_id == "cvc_bd":
        inferred = [("letter_discrim:b_d_g", 0.65, [])]

    for sig_key, sev, pairs in inferred:
        upsert_signal(
            store,
            child_id,
            sig_key,
            severity=sev,
            evidence_words=[target_word],
            contrast_pairs=pairs,
            notes=f"Observed in Together miss ({confusion_tag or target_word}).",
            source="together_trial",
            now_iso=now,
        )


def sync_from_judgment(
    conn: DataStore | sqlite3.Connection,
    child_id: str,
    phonetic_signals: list[dict[str, Any]],
    word_observations: list[dict[str, Any]],
    *,
    now_iso: str | None = None,
) -> dict[str, int]:
    """Persist Neon phonetic_signals into learner_signals and sync word misses into SRS without inflating lapse_count."""
    store = as_store(conn)
    now = now_iso or utc_now_iso()
    signals_upserted = 0
    srs_synced = 0

    for sig in phonetic_signals or []:
        if not isinstance(sig, dict):
            continue
        sig_key = str(sig.get("signal_key") or "").strip()
        if not sig_key:
            continue
        upsert_signal(
            store,
            child_id,
            sig_key,
            category=str(sig.get("category") or ""),
            severity=float(sig.get("severity") if sig.get("severity") is not None else 0.65),
            evidence_words=list(sig.get("evidence_words") or []),
            contrast_pairs=list(sig.get("contrast_pairs") or []),
            notes=str(sig.get("error_pattern") or ""),
            source="neon_judge",
            now_iso=now,
        )
        signals_upserted += 1

    for obs in word_observations or []:
        if not isinstance(obs, dict):
            continue
        _, clean, _ = strip_word_punctuation(str(obs.get("word") or ""))
        word = clean.lower()
        if not word:
            continue
        outcome = str(obs.get("outcome") or "independent").strip().lower()
        if outcome not in {"adult_helped", "substituted", "missed"}:
            continue

        child_said = str(obs.get("child_said") or "").strip()
        note = str(obs.get("note") or "").strip()
        rating = "helped" if outcome == "adult_helped" else "tricky"

        # Ensure signal exists for missed sight or phonics word
        for sig_key, sev, pairs in infer_signals_from_word_error(word, child_said):
            upsert_signal(
                store,
                child_id,
                sig_key,
                severity=sev,
                evidence_words=[word],
                contrast_pairs=pairs,
                notes=note or f"Neon audio eval: '{word}' -> '{child_said or outcome}'",
                source="neon_judge",
                now_iso=now,
            )
            signals_upserted += 1

        # Sync to srs_cards & srs_reviews(mode='neon_audio_eval') WITHOUT incrementing lapse_count!
        card_id = f"card_{word}"
        existing_card = store.get_srs_card(child_id, card_id)

        if existing_card is None:
            card_type, skill_id, graphemes = classify_srs_word(word)
            scaffold_level = 0 if card_type == "sight" else 3
            store.insert_srs_card(
                child_id,
                {
                    "card_id": card_id,
                    "word": word,
                    "card_type": card_type,
                    "skill_id": skill_id,
                    "graphemes_json": json.dumps(graphemes),
                    "source_tag": "neon_audio_eval",
                    "scaffold_level": scaffold_level,
                    "stability_days": 1.0,
                    "ease": 2.0,
                    "difficulty": 5.5,
                    "streak": 0,
                    "lapse_count": 0,
                    "total_reviews": 0,
                    "last_rating": "",
                    "last_reviewed_at": None,
                    "due_at": now,
                    "active": 1,
                    "created_at": now,
                },
            )
        else:
            # Make card due promptly and gently nudge difficulty WITHOUT touching lapse_count
            new_diff = min(10.0, round(float(existing_card["difficulty"]) + 0.25, 2))
            store.update_srs_card(
                child_id,
                card_id,
                {
                    "difficulty": new_diff,
                    "due_at": now,
                    "active": 1,
                },
                keep_earlier_due_at=True,
            )

        store.insert_srs_review(
            child_id,
            {
                "plan_id": None,
                "session_id": "neon_audio_eval",
                "card_id": card_id,
                "word": word,
                "rating": rating,
                "source": "neon_audio_eval",
                "mode": "neon_audio_eval",
                "scaffold_level": 0,
                "rt_ms": None,
                "used_slider": 0,
                "used_audio_hint": 0,
                "child_actually_said": child_said,
                "phonetic_note": note,
                "audio_clip_id": None,
                "created_at": now,
            },
        )
        srs_synced += 1

    return {"signals_upserted": signals_upserted, "srs_synced": srs_synced}


def get_signals_summary(
    conn: DataStore | sqlite3.Connection,
    child_id: str,
    *,
    limit: int = 25,
) -> list[dict[str, Any]]:
    """Return recency-weighted learner signals ordered by decayed severity DESC."""
    store = as_store(conn)
    now_dt = datetime.now(timezone.utc)
    rows = store.list_learner_signals(child_id)

    enriched: list[tuple[float, dict[str, Any]]] = []
    for r in rows:
        raw_sev = float(r["severity"])
        decayed_sev = decay_signal_weight(raw_sev, str(r["updated_at"]), now=now_dt)
        solo_attempts = int(r["solo_attempts"])
        solo_correct = int(r["solo_correct"])
        non_hasty_attempts = int(r["solo_non_hasty_attempts"])
        non_hasty_correct = int(r["solo_non_hasty_correct"])
        hasty_count = max(0, solo_attempts - non_hasty_attempts)

        raw_pairs = json.loads(r["contrast_pairs_json"] or "[]")
        formatted_pairs: list[str] = []
        for p in raw_pairs:
            if isinstance(p, (list, tuple)) and len(p) >= 2:
                formatted_pairs.append(f"{p[0]}/{p[1]}")
            elif isinstance(p, str) and p.strip():
                formatted_pairs.append(p.strip())

        item = {
            "signal_key": str(r["signal_key"]),
            "category": str(r["category"]),
            "severity": round(raw_sev, 3),
            "decayed_severity": round(decayed_sev, 3),
            "error_score": round(float(r["error_score"]), 3),
            "evidence_count": int(r["evidence_count"]),
            "attempts": solo_attempts,
            "correct_count": solo_correct,
            "hasty_count": hasty_count,
            "solo_attempts": solo_attempts,
            "solo_correct": solo_correct,
            "solo_non_hasty_attempts": non_hasty_attempts,
            "solo_non_hasty_correct": non_hasty_correct,
            "readiness_state": str(r["readiness_state"]),
            "evidence_words": json.loads(r["evidence_words_json"] or "[]"),
            "contrast_pairs": formatted_pairs,
            "notes": str(r["notes"] or ""),
            "updated_at": str(r["updated_at"]),
        }
        # Prioritize active needs_practice / improving over already ready_for_retest
        readiness_boost = 0.25 if item["readiness_state"] == "needs_practice" else (0.1 if item["readiness_state"] == "improving" else 0.0)
        enriched.append((decayed_sev + readiness_boost, item))

    enriched.sort(key=lambda pair: (-pair[0], pair[1]["signal_key"]))
    return [item for _, item in enriched[:limit]]
