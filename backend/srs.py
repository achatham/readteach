"""LLM-Driven Spaced Repetition ("Smart Review / Word Cards") powered by gemini-helium."""

from __future__ import annotations

import json
import logging
import math
import os
import random
import re
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from google import genai
from google.genai import types
from pydantic import BaseModel, Field

from backend.curriculum import build_phonics_word
from backend.db import classify_srs_word, db_session, get_media_dir, utc_now_iso
from backend.judge import load_gemini_api_key
from backend.media.gemini_client import MODEL_ART, create_client, generate_image_bytes

logger = logging.getLogger(__name__)

SRS_MODEL = "gemini-helium"
VALID_RATINGS = frozenset({"got_it", "helped", "tricky"})
VALID_ROLES = frozenset({
    "warmup", "target", "minimal_pair", "sight_drill", "interleave", "anchor", "cooldown",
})
MIN_DECK_SIZE = 8
MAX_DECK_SIZE = 10
MAX_CANDIDATE_CARDS = 45
_WORD_CLEAN_RE = re.compile(r"[^A-Za-z'-]")


# ---------------------------------------------------------------------------
# Pydantic Schemas for Structured LLM Output
# ---------------------------------------------------------------------------

class SrsPatternClusterSchema(BaseModel):
    cluster_id: str
    category: str
    label: str
    evidence_words: list[str]
    remediation_strategy: str


class SrsDeckItemSchema(BaseModel):
    card_id: str
    role: str = Field(description="One of: warmup, target, minimal_pair, sight_drill, cooldown")
    target_scaffold: int = Field(ge=0, le=3)
    cluster_id: str = ""
    rationale: str


class SrsPlanOutputSchema(BaseModel):
    diagnosis_summary: str
    parent_tip: str
    pattern_clusters: list[SrsPatternClusterSchema]
    deck: list[SrsDeckItemSchema]


# ---------------------------------------------------------------------------
# Relative Time & Retrievability Helpers (ZERO raw ISO dates in LLM prompts)
# ---------------------------------------------------------------------------

def _parse_iso(iso_ts: str | None) -> datetime | None:
    if not iso_ts:
        return None
    try:
        dt = datetime.fromisoformat(iso_ts)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


def days_ago_float(iso_ts: str | None, now: datetime | None = None) -> float | None:
    """Return non-negative float days elapsed since iso_ts, or None if missing/invalid."""
    dt = _parse_iso(iso_ts)
    if dt is None:
        return None
    ref = now or datetime.now(timezone.utc)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=timezone.utc)
    return max(0.0, (ref - dt).total_seconds() / 86400.0)


def format_days_ago(iso_ts: str | None, now: datetime | None = None) -> str:
    """Format an ISO timestamp strictly as relative days ('today', '1d ago', '8d ago', 'never')."""
    d = days_ago_float(iso_ts, now=now)
    if d is None:
        return "never"
    if d < 0.75:
        return "today"
    rounded = int(round(d))
    if rounded <= 1:
        return "1d ago"
    return f"{rounded}d ago"


def format_due_str(due_iso: str | None, now: datetime | None = None) -> str:
    """Format a due_at ISO timestamp as 'overdue 4d', 'due today', or 'in 5d'."""
    dt = _parse_iso(due_iso)
    if dt is None:
        return "due today"
    ref = now or datetime.now(timezone.utc)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=timezone.utc)
    diff_days = (dt - ref).total_seconds() / 86400.0
    if diff_days <= -0.75:
        return f"overdue {max(1, int(round(-diff_days)))}d"
    if diff_days < 0.75:
        return "due today"
    return f"in {max(1, int(round(diff_days)))}d"


def compute_retrievability(days_ago: float | None, stability_days: float) -> float:
    """Compute FSRS-style retrievability in [0.0, 1.0]; 0.9 at t = stability_days."""
    if days_ago is None:
        return 0.0
    s = max(0.5, float(stability_days))
    t = max(0.0, float(days_ago))
    r = math.exp(math.log(0.9) * (t / s))
    return round(max(0.0, min(1.0, r)), 3)


def _is_tricky_card(card: dict[str, Any]) -> bool:
    """Return True if a card is a current leech/tricky word."""
    return (
        str(card.get("last_rating") or "") == "tricky"
        or int(card.get("lapse_count") or 0) >= 2
    )


def _is_anchor_card(card: dict[str, Any]) -> bool:
    """Return True if a card is a confident anchor suitable for warm-up or cooldown."""
    if _is_tricky_card(card):
        return False
    return (
        int(card.get("streak") or 0) >= 2
        or float(card.get("stability_days") or 0.0) >= 5.0
        or (str(card.get("last_rating") or "") == "got_it" and int(card.get("lapse_count") or 0) == 0)
    )


def _card_row_to_summary(row: sqlite3.Row | dict[str, Any], now: datetime) -> dict[str, Any]:
    d_ago_f = days_ago_float(row["last_reviewed_at"], now=now)
    stability = round(float(row["stability_days"]), 3)
    retr = compute_retrievability(d_ago_f, stability)
    due_dt = _parse_iso(row["due_at"])
    is_due = due_dt is None or due_dt <= now
    lapses = int(row["lapse_count"])
    is_leech = lapses >= 2 or str(row["last_rating"] or "") == "tricky"
    return {
        "card_id": str(row["card_id"]),
        "word": str(row["word"]),
        "card_type": str(row["card_type"]),
        "skill_id": str(row["skill_id"]),
        "source_tag": str(row["source_tag"]),
        "scaffold_level": int(row["scaffold_level"]),
        "stability_days": stability,
        "ease": round(float(row["ease"]), 2),
        "difficulty": round(float(row["difficulty"]), 2),
        "streak": int(row["streak"]),
        "lapse_count": lapses,
        "total_reviews": int(row["total_reviews"]),
        "last_rating": str(row["last_rating"] or ""),
        "days_ago": format_days_ago(row["last_reviewed_at"], now=now),
        "due_str": format_due_str(row["due_at"], now=now),
        "retrievability": retr,
        "active": bool(row["active"]),
        "is_due": is_due,
        "is_leech": is_leech,
    }


# ---------------------------------------------------------------------------
# Compact LLM Prompt Payload Builder (Zero Raw ISO Dates)
# ---------------------------------------------------------------------------

def build_llm_prompt_payload(
    conn: sqlite3.Connection,
    child_id: str,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Build compact JSON payload for the LLM planner with ZERO raw ISO timestamps."""
    ref = now or datetime.now(timezone.utc)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=timezone.utc)

    prof = conn.execute("SELECT id, name, stars FROM profiles WHERE id = ?", (child_id,)).fetchone()
    if not prof:
        raise KeyError(f"Unknown child_id: {child_id}")

    skill_rows = conn.execute(
        """
        SELECT skill_id, mastery_score, scaffold_level, streak, total_trials, correct_trials
        FROM skill_state
        WHERE child_id = ?
        ORDER BY skill_id
        """,
        (child_id,),
    ).fetchall()
    skills = [
        {
            "skill_id": str(r["skill_id"]),
            "mastery_score": round(float(r["mastery_score"]), 3),
            "scaffold_level": int(r["scaffold_level"]),
            "streak": int(r["streak"]),
            "total_trials": int(r["total_trials"]),
        }
        for r in skill_rows
    ]

    # Cross-app misses from recent trials & Showtime pages (strictly days_ago)
    cross_app_misses: list[dict[str, Any]] = []
    trial_miss_rows = conn.execute(
        """
        SELECT target_word, skill_id, confusion_tag, created_at
        FROM trials
        WHERE child_id = ? AND correct = 0
        ORDER BY id DESC
        LIMIT 20
        """,
        (child_id,),
    ).fetchall()
    for tr in trial_miss_rows:
        tw = str(tr["target_word"] or "").strip()
        if tw and not tw.startswith("s_u"):
            entry: dict[str, Any] = {
                "word": tw.lower(),
                "source": "lesson_trial",
                "skill_id": str(tr["skill_id"]),
                "days_ago": format_days_ago(tr["created_at"], now=ref),
            }
            if tr["confusion_tag"]:
                entry["confusion"] = str(tr["confusion_tag"])
            cross_app_misses.append(entry)

    showtime_rows = conn.execute(
        """
        SELECT book_id, missed_words_json, adult_rating, created_at
        FROM showtime_pages
        WHERE child_id = ? AND (missed_words_json != '[]' OR adult_rating = 'tricky')
        ORDER BY id DESC
        LIMIT 12
        """,
        (child_id,),
    ).fetchall()
    for sp in showtime_rows:
        d_str = format_days_ago(sp["created_at"], now=ref)
        for mw in json.loads(sp["missed_words_json"] or "[]"):
            clean_mw = str(mw).strip().lower()
            if clean_mw:
                cross_app_misses.append({
                    "word": clean_mw,
                    "source": f"showtime:{sp['book_id']}",
                    "days_ago": d_str,
                })

    # Load all active cards and select up to MAX_CANDIDATE_CARDS prioritized candidates
    card_rows = conn.execute(
        """
        SELECT *
        FROM srs_cards
        WHERE child_id = ? AND active = 1
        ORDER BY due_at ASC, lapse_count DESC, word ASC
        """,
        (child_id,),
    ).fetchall()

    # Load recent reviews per card (up to 8 per card)
    review_rows = conn.execute(
        """
        SELECT card_id, rating, rt_ms, used_slider, used_audio_hint,
               child_actually_said, phonetic_note, created_at
        FROM srs_reviews
        WHERE child_id = ?
        ORDER BY created_at DESC, id DESC
        """,
        (child_id,),
    ).fetchall()

    reviews_by_card: dict[str, list[str]] = {}
    for rr in review_rows:
        cid = str(rr["card_id"])
        lst = reviews_by_card.setdefault(cid, [])
        if len(lst) >= 8:
            continue
        d_str = format_days_ago(rr["created_at"], now=ref)
        rating = str(rr["rating"])
        rt_ms = rr["rt_ms"]
        parts = [f"{d_str}: {rating}"]
        if rt_ms is not None and int(rt_ms) > 0:
            parts.append(f"({round(int(rt_ms) / 1000.0, 1)}s)")
        notes: list[str] = []
        if rr["child_actually_said"]:
            notes.append(f"said '{rr['child_actually_said']}'")
        if rr["phonetic_note"]:
            notes.append(str(rr["phonetic_note"]))
        if rr["used_audio_hint"]:
            notes.append("audio_hint")
        if rr["used_slider"]:
            notes.append("slider")
        if notes:
            parts.append(f"[{'; '.join(notes)}]")
        lst.append(" ".join(parts))

    # Categorize cards to ensure balanced candidate pool (due/tricky + learning/new + mastered anchors)
    scored_due_or_tricky: list[tuple[float, sqlite3.Row]] = []
    scored_learning_or_new: list[tuple[float, sqlite3.Row]] = []
    scored_anchors: list[tuple[float, sqlite3.Row]] = []

    for row in card_rows:
        d_ago_f = days_ago_float(row["last_reviewed_at"], now=ref)
        due_dt = _parse_iso(row["due_at"])
        is_due = due_dt is None or due_dt <= ref
        lapses = int(row["lapse_count"])
        last_rating = str(row["last_rating"] or "")
        streak = int(row["streak"])
        stability = float(row["stability_days"])
        retr = compute_retrievability(d_ago_f, stability)

        if last_rating == "tricky" or lapses >= 2 or (is_due and int(row["total_reviews"]) > 0):
            urgency = (lapses * 3.0) + (4.0 if last_rating == "tricky" else 0.0) + (2.0 if is_due else 0.0) + (1.0 - retr) * 2.0
            scored_due_or_tricky.append((-urgency, row))
        elif int(row["total_reviews"]) == 0 or streak < 2:
            priority = (1.0 if row["source_tag"] == "readquest_ch1" else 0.5) + (1.0 if is_due else 0.0)
            scored_learning_or_new.append((-priority, row))
        else:
            # Mastered anchor: prefer cards reviewed somewhat recently or moderately spaced
            scored_anchors.append((-stability, row))

    scored_due_or_tricky.sort(key=lambda x: x[0])
    scored_learning_or_new.sort(key=lambda x: x[0])
    scored_anchors.sort(key=lambda x: x[0])

    selected_rows: list[sqlite3.Row] = []
    seen_ids: set[str] = set()

    def _add_rows(items: list[tuple[float, sqlite3.Row]], limit: int) -> None:
        added = 0
        for _, r in items:
            if len(selected_rows) >= MAX_CANDIDATE_CARDS or added >= limit:
                break
            cid = str(r["card_id"])
            if cid not in seen_ids:
                seen_ids.add(cid)
                selected_rows.append(r)
                added += 1

    # Always reserve room for anchors so warm-up & cooldown have confident choices
    _add_rows(scored_due_or_tricky, 24)
    _add_rows(scored_learning_or_new, 13)
    _add_rows(scored_anchors, 8)
    # Fill any remaining slots up to MAX_CANDIDATE_CARDS
    _add_rows(scored_due_or_tricky, MAX_CANDIDATE_CARDS)
    _add_rows(scored_learning_or_new, MAX_CANDIDATE_CARDS)
    _add_rows(scored_anchors, MAX_CANDIDATE_CARDS)

    candidate_cards: list[dict[str, Any]] = []
    for row in selected_rows:
        d_ago_f = days_ago_float(row["last_reviewed_at"], now=ref)
        stability = round(float(row["stability_days"]), 2)
        cid = str(row["card_id"])
        candidate_cards.append({
            "card_id": cid,
            "word": str(row["word"]),
            "card_type": str(row["card_type"]),
            "skill_id": str(row["skill_id"]),
            "source_tag": str(row["source_tag"]),
            "scaffold_level": int(row["scaffold_level"]),
            "stability_days": stability,
            "difficulty": round(float(row["difficulty"]), 2),
            "streak": int(row["streak"]),
            "lapse_count": int(row["lapse_count"]),
            "total_reviews": int(row["total_reviews"]),
            "last_rating": str(row["last_rating"] or ""),
            "last_seen": format_days_ago(row["last_reviewed_at"], now=ref),
            "due": format_due_str(row["due_at"], now=ref),
            "retrievability": compute_retrievability(d_ago_f, stability),
            "history": reviews_by_card.get(cid, []),
        })

    # Compute rolling learner metrics (Prior-derived phase regime + median RT + leech circuit-breaker)
    recent_window = review_rows[:60]
    valid_rts = sorted(
        int(rr["rt_ms"])
        for rr in recent_window
        if rr["rt_ms"] is not None and 200 <= int(rr["rt_ms"]) <= 120_000
    )
    rolling_median_rt_ms = valid_rts[len(valid_rts) // 2] if valid_rts else None
    rolling_pass_rate = (
        round(
            sum(1 for rr in recent_window if str(rr["rating"]) == "got_it") / len(recent_window),
            2,
        )
        if recent_window
        else 0.0
    )
    if rolling_pass_rate >= 0.85 and rolling_median_rt_ms is not None and rolling_median_rt_ms <= 3000:
        learner_regime = "vertical_takeoff"
    elif rolling_pass_rate >= 0.65:
        learner_regime = "building"
    else:
        learner_regime = "early_grind"

    leech_circuit_breaker = [
        str(r["word"])
        for r in card_rows
        if int(r["lapse_count"]) >= 6
    ][:12]

    signal_rows = conn.execute(
        """
        SELECT signal_key, category, severity, readiness_state, evidence_words_json
        FROM learner_signals
        WHERE child_id = ?
        ORDER BY severity DESC, signal_key ASC
        LIMIT 12
        """,
        (child_id,),
    ).fetchall()
    active_signals = [
        {
            "signal_key": str(sr["signal_key"]),
            "category": str(sr["category"]),
            "severity": round(float(sr["severity"]), 2),
            "readiness_state": str(sr["readiness_state"]),
            "evidence_words": json.loads(sr["evidence_words_json"] or "[]")[:5],
        }
        for sr in signal_rows
    ]

    return {
        "child_name": str(prof["name"]),
        "total_active_cards": len(card_rows),
        "learner_regime": learner_regime,
        "rolling_pass_rate": rolling_pass_rate,
        "rolling_median_rt_s": round(rolling_median_rt_ms / 1000.0, 1) if rolling_median_rt_ms is not None else None,
        "leech_circuit_breaker_words": leech_circuit_breaker,
        "skills": skills,
        "learner_signals": active_signals,
        "recent_cross_app_misses": cross_app_misses[:15],
        "candidate_cards": candidate_cards,
    }


# ---------------------------------------------------------------------------
# Deterministic Heuristic Planner & Guardrails
# ---------------------------------------------------------------------------

def _build_heuristic_plan(
    cards_by_id: dict[str, dict[str, Any]],
    candidate_ids: list[str],
    reason: str = "",
) -> dict[str, Any]:
    """Deterministic pedagogical deck planner used when offline or on LLM fallback."""
    candidates = [cards_by_id[cid] for cid in candidate_ids if cid in cards_by_id]
    if not candidates:
        candidates = list(cards_by_id.values())

    anchors = [c for c in candidates if _is_anchor_card(c)]
    tricky = [c for c in candidates if _is_tricky_card(c)]
    others = [c for c in candidates if c["card_id"] not in {x["card_id"] for x in anchors} and c["card_id"] not in {x["card_id"] for x in tricky}]

    # Sort tricky by lapse_count desc, then retrievability asc
    tricky.sort(key=lambda c: (-int(c["lapse_count"]), float(c["retrievability"]), c["word"]))
    # Sort others by due first, then readquest_ch1 phonics, then fewest reviews
    others.sort(key=lambda c: (not bool(c["is_due"]), c["source_tag"] != "readquest_ch1", int(c["total_reviews"]), c["word"]))
    # Sort anchors by highest streak/stability
    anchors.sort(key=lambda c: (-int(c["streak"]), -float(c["stability_days"]), c["word"]))

    target_size = min(MAX_DECK_SIZE, max(MIN_DECK_SIZE, min(9, len(candidates))))
    deck: list[dict[str, Any]] = []
    used: set[str] = set()

    def _pick(pool: list[dict[str, Any]], role: str, rationale: str, cluster_id: str = "") -> bool:
        for c in pool:
            cid = c["card_id"]
            if cid not in used:
                used.add(cid)
                sc = 0 if c["card_type"] == "sight" else int(c["scaffold_level"])
                if role == "target" and c["card_type"] == "phonics":
                    sc = min(3, max(sc, 2))
                deck.append({
                    "card_id": cid,
                    "role": role,
                    "target_scaffold": sc,
                    "cluster_id": cluster_id,
                    "rationale": rationale,
                })
                return True
        return False

    # Slot 0: warmup anchor
    _pick(anchors or others or tricky, "warmup", "Confident familiar word to start the round with a quick win.")

    # Middle slots: interleave tricky/target cards with learning/new phonics & anchors
    middle_budget = max(0, target_size - 2)
    consec_tricky = 0
    while len(deck) - 1 < middle_budget:
        picked = False
        if consec_tricky < 2 and tricky:
            picked = _pick(tricky, "target", "High-priority review word with past lapses or recent hesitation.", "tricky_focus")
            if picked:
                consec_tricky += 1
                continue
        if others:
            picked = _pick(others, "interleave", "Active phonics or due word interleaved for spaced retrieval.", "phonics_growth")
            if picked:
                consec_tricky = 0
                continue
        if anchors:
            picked = _pick(anchors, "anchor", "Mastered confidence anchor to keep momentum upbeat.", "confidence_anchors")
            if picked:
                consec_tricky = 0
                continue
        if tricky:
            picked = _pick(tricky, "target", "Additional target word needing gentle repetition.", "tricky_focus")
            if picked:
                consec_tricky += 1
                continue
        break

    # Final slot: cooldown anchor
    if len(deck) < target_size:
        _pick(anchors or others or tricky, "cooldown", "Friendly familiar word to finish the round feeling proud.")

    tricky_words = [c["word"] for c in tricky[:5]]
    phonics_words = [c["word"] for c in others if c["card_type"] == "phonics"][:5]
    clusters: list[dict[str, Any]] = []
    if tricky_words:
        clusters.append({
            "cluster_id": "tricky_focus",
            "category": "sight_word",
            "label": "Sticky Words to Revisit",
            "evidence_words": tricky_words,
            "remediation_strategy": "Interleave high-lapse words between confident anchors with audio hints ready.",
        })
    if phonics_words:
        clusters.append({
            "cluster_id": "phonics_growth",
            "category": "phonics",
            "label": "Chapter 1 Phonics Practice",
            "evidence_words": phonics_words,
            "remediation_strategy": "Use sound dots and the blending slider on decodable words before fading guides.",
        })

    due_cnt = sum(1 for c in candidates if c["is_due"])
    summary_bits = [
        f"Built a balanced {len(deck)}-card Smart Review round from {len(candidates)} active cards ({due_cnt} due)."
    ]
    if tricky_words:
        summary_bits.append(f"Focusing gently on {', '.join(tricky_words[:4])} interleaved with confident anchors.")
    if reason:
        summary_bits.append(f"({reason})")

    return {
        "diagnosis_summary": " ".join(summary_bits),
        "parent_tip": "Celebrate the warm-up word first, and use the sound dots or audio hint whenever a tricky word feels sticky.",
        "pattern_clusters": clusters,
        "deck": deck,
    }


def _apply_deck_guardrails(
    raw_plan: dict[str, Any],
    cards_by_id: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Enforce deterministic pedagogical guardrails on any LLM or heuristic deck."""
    all_cards = list(cards_by_id.values())
    if not all_cards:
        return {
            "diagnosis_summary": str(raw_plan.get("diagnosis_summary") or "No active cards yet."),
            "parent_tip": str(raw_plan.get("parent_tip") or ""),
            "pattern_clusters": [],
            "deck": [],
        }

    # 1. Filter to valid card_ids & deduplicate preserving order
    cleaned: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw_plan.get("deck") or []:
        if not isinstance(item, dict):
            continue
        cid = str(item.get("card_id") or "").strip()
        if cid not in cards_by_id or cid in seen:
            continue
        seen.add(cid)
        card = cards_by_id[cid]
        role = str(item.get("role") or "target").strip().lower()
        if role not in VALID_ROLES:
            role = "target"
        try:
            sc = int(item.get("target_scaffold", card["scaffold_level"]))
        except (TypeError, ValueError):
            sc = int(card["scaffold_level"])
        sc = max(0, min(3, sc))
        if card["card_type"] == "sight":
            sc = 0
        cleaned.append({
            "card_id": cid,
            "role": role,
            "target_scaffold": sc,
            "cluster_id": str(item.get("cluster_id") or "").strip(),
            "rationale": str(item.get("rationale") or "Selected for spaced review.").strip(),
        })

    # 2. Enforce deck size in [MIN_DECK_SIZE, MAX_DECK_SIZE] (capped by available active cards)
    desired_min = min(MIN_DECK_SIZE, len(all_cards))
    desired_max = min(MAX_DECK_SIZE, len(all_cards))
    if len(cleaned) > desired_max:
        cleaned = cleaned[:desired_max]

    if len(cleaned) < desired_min:
        remaining = [c for c in all_cards if c["card_id"] not in seen]
        remaining.sort(key=lambda c: (not bool(c["is_due"]), -int(c["lapse_count"]), c["word"]))
        for c in remaining:
            if len(cleaned) >= desired_min:
                break
            seen.add(c["card_id"])
            cleaned.append({
                "card_id": c["card_id"],
                "role": "anchor" if _is_anchor_card(c) else "interleave",
                "target_scaffold": 0 if c["card_type"] == "sight" else int(c["scaffold_level"]),
                "cluster_id": "",
                "rationale": "Added to complete a balanced 8-10 card round.",
            })

    # 3. Warm-up anchor at slot 0 (non-tricky anchor preferred)
    if len(cleaned) >= 2:
        if not _is_anchor_card(cards_by_id[cleaned[0]["card_id"]]):
            # Look inside deck first for an anchor (preferring non-last if possible)
            anchor_idx = next(
                (i for i in range(1, len(cleaned) - 1) if _is_anchor_card(cards_by_id[cleaned[i]["card_id"]])),
                None,
            )
            if anchor_idx is None:
                anchor_idx = next(
                    (i for i in range(1, len(cleaned)) if not _is_tricky_card(cards_by_id[cleaned[i]["card_id"]])),
                    None,
                )
            if anchor_idx is not None:
                item = cleaned.pop(anchor_idx)
                cleaned.insert(0, item)
            else:
                # Pull an external anchor if available
                ext_anchors = [c for c in all_cards if c["card_id"] not in seen and _is_anchor_card(c)]
                if ext_anchors:
                    a = ext_anchors[0]
                    seen.add(a["card_id"])
                    cleaned.insert(0, {
                        "card_id": a["card_id"],
                        "role": "warmup",
                        "target_scaffold": 0 if a["card_type"] == "sight" else int(a["scaffold_level"]),
                        "cluster_id": "",
                        "rationale": "Confident warm-up anchor to start strong.",
                    })
                    if len(cleaned) > desired_max:
                        cleaned.pop()
        cleaned[0]["role"] = "warmup"

    # 4. Cooldown anchor at last slot (non-tricky anchor preferred)
    if len(cleaned) >= 2:
        if not _is_anchor_card(cards_by_id[cleaned[-1]["card_id"]]):
            anchor_idx = next(
                (i for i in range(len(cleaned) - 2, 0, -1) if _is_anchor_card(cards_by_id[cleaned[i]["card_id"]])),
                None,
            )
            if anchor_idx is None:
                anchor_idx = next(
                    (i for i in range(len(cleaned) - 2, 0, -1) if not _is_tricky_card(cards_by_id[cleaned[i]["card_id"]])),
                    None,
                )
            if anchor_idx is not None:
                item = cleaned.pop(anchor_idx)
                cleaned.append(item)
            else:
                ext_anchors = [c for c in all_cards if c["card_id"] not in seen and _is_anchor_card(c)]
                if ext_anchors:
                    a = ext_anchors[0]
                    seen.add(a["card_id"])
                    cleaned.append({
                        "card_id": a["card_id"],
                        "role": "cooldown",
                        "target_scaffold": 0 if a["card_type"] == "sight" else int(a["scaffold_level"]),
                        "cluster_id": "",
                        "rationale": "Friendly cooldown anchor to end on a high note.",
                    })
                    if len(cleaned) > desired_max:
                        cleaned.pop(-2)
        cleaned[-1]["role"] = "cooldown"

    # 5. Enforce max 2 consecutive tricky/leech cards
    consec = 0
    for i in range(len(cleaned)):
        if _is_tricky_card(cards_by_id[cleaned[i]["card_id"]]):
            consec += 1
            if consec > 2:
                # Find a non-tricky card in middle slots (preferring after i, else earlier non-warmup)
                swap_idx = next(
                    (j for j in range(i + 1, len(cleaned) - 1) if not _is_tricky_card(cards_by_id[cleaned[j]["card_id"]])),
                    None,
                )
                if swap_idx is not None:
                    cleaned[i], cleaned[swap_idx] = cleaned[swap_idx], cleaned[i]
                    consec = 0
                else:
                    # Pull an external non-tricky card to break the streak
                    ext_easy = [c for c in all_cards if c["card_id"] not in seen and not _is_tricky_card(c)]
                    if ext_easy:
                        e = ext_easy[0]
                        seen.add(e["card_id"])
                        cleaned[i] = {
                            "card_id": e["card_id"],
                            "role": "interleave",
                            "target_scaffold": 0 if e["card_type"] == "sight" else int(e["scaffold_level"]),
                            "cluster_id": "",
                            "rationale": "Interleaved breather card to prevent fatigue.",
                        }
                        consec = 0
        else:
            consec = 0

    # Ensure slot 0 is still warmup and last slot is still cooldown
    if cleaned:
        cleaned[0]["role"] = "warmup"
        if len(cleaned) >= 2:
            cleaned[-1]["role"] = "cooldown"

    # Sanitize pattern_clusters
    raw_clusters = raw_plan.get("pattern_clusters") or []
    clusters: list[dict[str, Any]] = []
    if isinstance(raw_clusters, list):
        for cl in raw_clusters[:6]:
            if not isinstance(cl, dict):
                continue
            ev_words = cl.get("evidence_words") or cl.get("words") or []
            clusters.append({
                "cluster_id": str(cl.get("cluster_id") or f"cluster_{len(clusters) + 1}").strip(),
                "category": str(cl.get("category") or "phonics").strip(),
                "label": str(cl.get("label") or cl.get("title") or "Focus Pattern").strip(),
                "evidence_words": [str(w).strip() for w in ev_words if str(w).strip()][:8],
                "remediation_strategy": str(
                    cl.get("remediation_strategy") or cl.get("description") or ""
                ).strip(),
            })

    return {
        "diagnosis_summary": str(raw_plan.get("diagnosis_summary") or "Balanced spaced-repetition round ready.").strip(),
        "parent_tip": str(raw_plan.get("parent_tip") or "").strip(),
        "pattern_clusters": clusters,
        "deck": cleaned,
    }


# ---------------------------------------------------------------------------
# Gemini LLM Planner Call
# ---------------------------------------------------------------------------

def _call_gemini_srs_planner(api_key: str, prompt_payload: dict[str, Any]) -> tuple[dict[str, Any], str]:
    """Call gemini-helium (thinking_level='low') to plan the next 8-10 card SRS round."""
    if SRS_MODEL.startswith("gemini-3.1"):
        raise RuntimeError(f"Forbidden model ID: {SRS_MODEL}")

    client = genai.Client(api_key=api_key)

    prompt = (
        "You are an expert early-literacy reading specialist designing the next 8-10 word flashcard "
        "round for a 4.5-year-old child learning both phonics decoding (CVC, b/d, sh, a_e, ch) and "
        "Pre-K sight words.\n"
        "All timing data is given strictly as relative days (`days_ago`, `due`, `last_seen`).\n"
        "Analyze the child's card history, lapses, reaction times, phonetic notes, and cross-app misses "
        "to spot underlying confusion patterns (e.g., short vowel confusion, b/d flips, sticky sight words, "
        "digraph sh/ch confusion) and design a joyful, confidence-building 8-10 card deck.\n"
        "RULES:\n"
        "1) ONLY use exact `card_id` values present in `candidate_cards`. Never invent card_ids.\n"
        "2) Return 8 to 10 unique cards.\n"
        "3) Slot 0 MUST be a confident `warmup` anchor card.\n"
        "4) Last slot MUST be a confident `cooldown` anchor card.\n"
        "5) Never place more than 2 tricky/lapsed cards in a row; interleave with phonics or anchors.\n"
        "6) Set `target_scaffold` in 0..3 (use 0 for sight words; 2-3 for tricky phonics, 0-1 for mastered phonics).\n"
        "7) Provide concise, warm parent-friendly `diagnosis_summary`, `parent_tip`, and 1-4 `pattern_clusters`.\n\n"
        f"LEARNER DATA:\n{json.dumps(prompt_payload, indent=2)}"
    )

    config = types.GenerateContentConfig(
        response_mime_type="application/json",
        response_schema=SrsPlanOutputSchema,
        temperature=0.2,
        thinking_config=types.ThinkingConfig(thinking_level="low"),
    )

    response = client.models.generate_content(
        model=SRS_MODEL,
        contents=[prompt],
        config=config,
    )
    raw_text = response.text or ""
    parsed = json.loads(raw_text)
    return parsed, raw_text


# ---------------------------------------------------------------------------
# Public Service Functions
# ---------------------------------------------------------------------------

def generate_srs_plan(child_id: str, use_llm: bool = True) -> dict[str, Any]:
    """Generate and persist a new SRS plan for child_id (LLM with deterministic guardrails & fallback)."""
    now_dt = datetime.now(timezone.utc)
    now_iso = now_dt.isoformat()

    with db_session() as conn:
        prof = conn.execute("SELECT id FROM profiles WHERE id = ?", (child_id,)).fetchone()
        if not prof:
            raise KeyError(f"Unknown child_id: {child_id}")

        prompt_payload = build_llm_prompt_payload(conn, child_id, now=now_dt)
        all_rows = conn.execute(
            "SELECT * FROM srs_cards WHERE child_id = ? AND active = 1",
            (child_id,),
        ).fetchall()
        cards_by_id = {str(r["card_id"]): _card_row_to_summary(r, now_dt) for r in all_rows}
        candidate_ids = [c["card_id"] for c in prompt_payload["candidate_cards"]]

    model_id = "heuristic-fallback"
    raw_response = ""
    raw_plan: dict[str, Any]

    api_key = load_gemini_api_key() if use_llm else None
    if use_llm and api_key and cards_by_id:
        try:
            raw_plan, raw_response = _call_gemini_srs_planner(api_key, prompt_payload)
            model_id = SRS_MODEL
        except Exception as exc:
            logger.warning("Gemini SRS planner failed for %s (%s); using heuristic fallback.", child_id, exc)
            raw_plan = _build_heuristic_plan(cards_by_id, candidate_ids, reason="offline heuristic fallback")
            raw_response = json.dumps({"fallback_error": str(exc)})
    else:
        reason = "" if not use_llm else "no GEMINI_API_KEY configured"
        raw_plan = _build_heuristic_plan(cards_by_id, candidate_ids, reason=reason)

    guarded = _apply_deck_guardrails(raw_plan, cards_by_id)

    with db_session() as conn:
        conn.execute(
            """
            UPDATE srs_plans
            SET status = 'superseded'
            WHERE child_id = ? AND status IN ('ready', 'in_progress')
            """,
            (child_id,),
        )
        cur = conn.execute(
            """
            INSERT INTO srs_plans (
                child_id, created_at, model_id, status, diagnosis_summary,
                parent_tip, pattern_clusters_json, deck_json, raw_response
            ) VALUES (?, ?, ?, 'ready', ?, ?, ?, ?, ?)
            """,
            (
                child_id,
                now_iso,
                model_id,
                guarded["diagnosis_summary"],
                guarded["parent_tip"],
                json.dumps(guarded["pattern_clusters"]),
                json.dumps(guarded["deck"]),
                raw_response,
            ),
        )
        plan_id = int(cur.lastrowid)

    return {
        "plan_id": plan_id,
        "child_id": child_id,
        "created_at": now_iso,
        "model_id": model_id,
        "status": "ready",
        "diagnosis_summary": guarded["diagnosis_summary"],
        "parent_tip": guarded["parent_tip"],
        "pattern_clusters": guarded["pattern_clusters"],
        "deck": guarded["deck"],
    }


def get_active_deck(child_id: str) -> dict[str, Any]:
    """Return the active SRS deck enriched with PhonicsWord tokens and live card stats."""
    now_dt = datetime.now(timezone.utc)
    now_iso = now_dt.isoformat()

    with db_session() as conn:
        prof = conn.execute("SELECT id FROM profiles WHERE id = ?", (child_id,)).fetchone()
        if not prof:
            raise KeyError(f"Unknown child_id: {child_id}")

        plan = conn.execute(
            """
            SELECT *
            FROM srs_plans
            WHERE child_id = ? AND status IN ('ready', 'in_progress')
            ORDER BY id DESC
            LIMIT 1
            """,
            (child_id,),
        ).fetchone()

    if plan is None:
        generate_srs_plan(child_id, use_llm=False)
        with db_session() as conn:
            plan = conn.execute(
                """
                SELECT *
                FROM srs_plans
                WHERE child_id = ? AND status IN ('ready', 'in_progress')
                ORDER BY id DESC
                LIMIT 1
                """,
                (child_id,),
            ).fetchone()

    assert plan is not None

    with db_session() as conn:
        all_active_rows = conn.execute(
            "SELECT * FROM srs_cards WHERE child_id = ? AND active = 1",
            (child_id,),
        ).fetchall()
        cards_by_id = {str(r["card_id"]): _card_row_to_summary(r, now_dt) for r in all_active_rows}
        # Also allow lookup of inactive cards if they were in an older plan
        all_rows = conn.execute(
            "SELECT * FROM srs_cards WHERE child_id = ?",
            (child_id,),
        ).fetchall()
        all_cards_by_id = {str(r["card_id"]): _card_row_to_summary(r, now_dt) for r in all_rows}

    due_count = sum(1 for c in cards_by_id.values() if c["is_due"])
    total_active_cards = len(cards_by_id)

    raw_deck = json.loads(plan["deck_json"] or "[]")
    enriched_cards: list[dict[str, Any]] = []
    for item in raw_deck:
        cid = str(item.get("card_id") or "")
        card = all_cards_by_id.get(cid)
        if not card:
            continue
        target_scaffold = max(0, min(3, int(item.get("target_scaffold", card["scaffold_level"]))))
        if card["card_type"] == "sight":
            target_scaffold = 0
        word_token = build_phonics_word(card["word"], target_scaffold)
        if card["card_type"] == "sight":
            # Force Reading.com / Heart-Word sight-word representation (single sight segment, no phoneme dots)
            word_token["is_sight_word"] = True
            word_token["segments"] = [
                {
                    "text": card["word"],
                    "grapheme_id": card["word"].lower(),
                    "kind": "sight",
                    "audio_url": word_token.get("audio_url") or (
                        "/api/media/audio/words/a.mp3?v=2"
                        if card["word"].lower() == "a"
                        else f"/api/media/audio/words/{card['word'].lower()}.mp3"
                    ),
                }
            ]
        enriched_cards.append({
            "card_id": cid,
            "word": card["word"],
            "card_type": card["card_type"],
            "skill_id": card["skill_id"],
            "role": str(item.get("role") or "target"),
            "target_scaffold": target_scaffold,
            "cluster_id": str(item.get("cluster_id") or ""),
            "rationale": str(item.get("rationale") or ""),
            "days_ago": card["days_ago"],
            "due_str": card["due_str"],
            "streak": card["streak"],
            "lapse_count": card["lapse_count"],
            "total_reviews": card["total_reviews"],
            "last_rating": card["last_rating"],
            "retrievability": card["retrievability"],
            "word_token": word_token,
        })

    return {
        "plan_id": int(plan["id"]),
        "session_id": f"srs_{plan['id']}_{uuid.uuid4().hex[:8]}",
        "model_id": str(plan["model_id"]),
        "created_at": str(plan["created_at"]),
        "diagnosis_summary": str(plan["diagnosis_summary"]),
        "parent_tip": str(plan["parent_tip"] or ""),
        "pattern_clusters": json.loads(plan["pattern_clusters_json"] or "[]"),
        "due_count": due_count,
        "total_active_cards": total_active_cards,
        "cards": enriched_cards,
    }


def record_srs_review(child_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Record a single SRS review, update card stability/ease/lapses/due_at, and return updated card."""
    rating = str(payload.get("rating") or "").strip().lower()
    if rating not in VALID_RATINGS:
        raise ValueError(f"Invalid rating '{rating}'; expected one of {sorted(VALID_RATINGS)}")

    card_id = str(payload.get("card_id") or "").strip()
    if not card_id:
        raise ValueError("card_id is required")

    now_dt = datetime.now(timezone.utc)
    now_iso = now_dt.isoformat()

    with db_session() as conn:
        prof = conn.execute("SELECT id FROM profiles WHERE id = ?", (child_id,)).fetchone()
        if not prof:
            raise KeyError(f"Unknown child_id: {child_id}")

        card_row = conn.execute(
            "SELECT * FROM srs_cards WHERE child_id = ? AND card_id = ?",
            (child_id, card_id),
        ).fetchone()
        if not card_row:
            raise KeyError(f"Unknown card_id '{card_id}' for child '{child_id}'")

        stability = float(card_row["stability_days"])
        ease = float(card_row["ease"])
        difficulty = float(card_row["difficulty"])
        streak = int(card_row["streak"])
        lapse_count = int(card_row["lapse_count"])
        total_reviews = int(card_row["total_reviews"]) + 1
        scaffold_level = int(payload.get("scaffold_level") if payload.get("scaffold_level") is not None else card_row["scaffold_level"])
        scaffold_level = max(0, min(3, scaffold_level))

        # Prior-derived "Silent Hesitation" guard: if a got_it took >2.5x rolling median RT (and >6s),
        # keep streak/pass credit for encouragement but cap interval growth like 'helped'.
        rt_ms_val = int(payload["rt_ms"]) if payload.get("rt_ms") is not None else None
        recent_rts = sorted(
            int(r["rt_ms"])
            for r in conn.execute(
                """
                SELECT rt_ms FROM srs_reviews
                WHERE child_id = ? AND rt_ms IS NOT NULL AND rt_ms BETWEEN 200 AND 120000
                ORDER BY id DESC LIMIT 40
                """,
                (child_id,),
            ).fetchall()
        )
        rolling_med_rt = recent_rts[len(recent_rts) // 2] if len(recent_rts) >= 5 else None
        hesitation_downgraded = False
        if (
            rating == "got_it"
            and rt_ms_val is not None
            and rolling_med_rt is not None
            and rt_ms_val > max(6000, int(rolling_med_rt * 2.5))
        ):
            hesitation_downgraded = True

        if rating == "got_it" and not hesitation_downgraded:
            stability = min(60.0, max(1.5, stability * ease))
            ease = min(2.6, ease + 0.05)
            difficulty = max(1.5, difficulty - 0.35)
            streak += 1
        elif rating == "got_it" and hesitation_downgraded:
            stability = max(1.0, stability * 0.9)
            streak += 1
        elif rating == "helped":
            stability = max(1.0, stability * 0.85)
            ease = max(1.3, ease - 0.05)
            difficulty = min(10.0, difficulty + 0.25)
        else:  # tricky
            stability = 0.5
            ease = max(1.3, ease - 0.15)
            difficulty = min(10.0, difficulty + 0.8)
            streak = 0
            lapse_count += 1

        stability = round(stability, 3)
        ease = round(ease, 2)
        difficulty = round(difficulty, 2)
        due_iso = (now_dt + timedelta(days=stability)).isoformat()

        plan_id = payload.get("plan_id")
        session_id = str(payload.get("session_id") or "")
        source = str(payload.get("source") or "card_adult")
        rt_ms = int(payload["rt_ms"]) if payload.get("rt_ms") is not None else None
        used_slider = 1 if payload.get("used_slider") else 0
        used_audio_hint = 1 if payload.get("used_audio_hint") else 0
        child_actually_said = str(payload.get("child_actually_said") or "").strip()
        phonetic_note = str(payload.get("phonetic_note") or "").strip()
        audio_clip_id = payload.get("audio_clip_id")

        cur = conn.execute(
            """
            INSERT INTO srs_reviews (
                child_id, plan_id, session_id, card_id, word, rating, source,
                scaffold_level, rt_ms, used_slider, used_audio_hint,
                child_actually_said, phonetic_note, audio_clip_id, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                child_id,
                plan_id,
                session_id,
                card_id,
                str(card_row["word"]),
                rating,
                source,
                scaffold_level,
                rt_ms,
                used_slider,
                used_audio_hint,
                child_actually_said,
                phonetic_note,
                audio_clip_id,
                now_iso,
            ),
        )
        review_id = int(cur.lastrowid)

        conn.execute(
            """
            UPDATE srs_cards
            SET stability_days = ?, ease = ?, difficulty = ?, streak = ?,
                lapse_count = ?, total_reviews = ?, last_rating = ?,
                last_reviewed_at = ?, due_at = ?
            WHERE child_id = ? AND card_id = ?
            """,
            (
                stability,
                ease,
                difficulty,
                streak,
                lapse_count,
                total_reviews,
                rating,
                now_iso,
                due_iso,
                child_id,
                card_id,
            ),
        )

        if plan_id is not None:
            conn.execute(
                """
                UPDATE srs_plans
                SET status = 'in_progress'
                WHERE id = ? AND child_id = ? AND status = 'ready'
                """,
                (int(plan_id), child_id),
            )

        updated_row = conn.execute(
            "SELECT * FROM srs_cards WHERE child_id = ? AND card_id = ?",
            (child_id, card_id),
        ).fetchone()
        assert updated_row is not None
        updated_card = _card_row_to_summary(updated_row, now_dt)

    return {
        "ok": True,
        "review_id": review_id,
        "card": updated_card,
    }


def complete_srs_round(
    child_id: str,
    plan_id: int | None = None,
    session_id: str | None = None,
    completion_mode: str = "full",
    cards_completed: int | None = None,
) -> dict[str, Any]:
    """Mark the current SRS round completed (full star OR effort_reward solo_star) and unlock scratch reward."""
    mode = (completion_mode or "full").strip().lower()
    if mode not in {"full", "effort_reward"}:
        raise ValueError("completion_mode must be 'full' or 'effort_reward'")

    now_iso = utc_now_iso()
    needs_gen_id: str | None = None
    needs_refill = False

    with db_session() as conn:
        prof = conn.execute(
            "SELECT id, stars, solo_stars FROM profiles WHERE id = ?",
            (child_id,),
        ).fetchone()
        if not prof:
            raise KeyError(f"Unknown child_id: {child_id}")

        resolved_plan_id = plan_id
        if resolved_plan_id is not None:
            conn.execute(
                "UPDATE srs_plans SET status = 'completed' WHERE id = ? AND child_id = ?",
                (int(resolved_plan_id), child_id),
            )
        else:
            latest = conn.execute(
                """
                SELECT id FROM srs_plans
                WHERE child_id = ? AND status IN ('ready', 'in_progress')
                ORDER BY id DESC
                LIMIT 1
                """,
                (child_id,),
            ).fetchone()
            if latest:
                resolved_plan_id = int(latest["id"])
                conn.execute(
                    "UPDATE srs_plans SET status = 'completed' WHERE id = ?",
                    (resolved_plan_id,),
                )

        if mode == "effort_reward":
            stars_earned = 0
            solo_stars_earned = 1
            conn.execute(
                "UPDATE profiles SET solo_stars = solo_stars + 1 WHERE id = ?",
                (child_id,),
            )
        else:
            stars_earned = 1
            solo_stars_earned = 0
            conn.execute(
                "UPDATE profiles SET stars = stars + 1 WHERE id = ?",
                (child_id,),
            )

        prof_after = conn.execute(
            "SELECT stars, solo_stars FROM profiles WHERE id = ?",
            (child_id,),
        ).fetchone()
        new_stars = int(prof_after["stars"])
        new_solo_stars = int(prof_after["solo_stars"])

        clean_session = (session_id or "").strip() or f"srs_{resolved_plan_id or 'round'}_{uuid.uuid4().hex[:8]}"
        reward_source = "together_early" if mode == "effort_reward" else "srs_round"
        claimed = claim_buffered_reward_for_source(
            child_id,
            session_id=clean_session,
            words=[],
            reward_source=reward_source,
            conn=conn,
        )
        if claimed.pop("_needs_generation", False):
            needs_gen_id = claimed["reward_id"]
        needs_refill = bool(claimed.pop("_needs_refill", False))
        claimed.pop("buffered_remaining", None)

        conn.execute(
            """
            INSERT INTO srs_sessions (
                session_id, child_id, plan_id, completion_mode, cards_completed,
                stars_earned, solo_stars_earned, reward_id, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(session_id) DO UPDATE SET
                completion_mode = excluded.completion_mode,
                cards_completed = excluded.cards_completed,
                stars_earned = excluded.stars_earned,
                solo_stars_earned = excluded.solo_stars_earned,
                reward_id = excluded.reward_id
            """,
            (
                clean_session,
                child_id,
                resolved_plan_id,
                mode,
                max(0, int(cards_completed)) if cards_completed is not None else 0,
                stars_earned,
                solo_stars_earned,
                claimed["reward_id"],
                now_iso,
            ),
        )

    res: dict[str, Any] = {
        "ok": True,
        "stars_earned": stars_earned,
        "total_stars": new_stars,
        "solo_stars_earned": solo_stars_earned,
        "total_solo_stars": new_solo_stars,
        "effort_reward": mode == "effort_reward",
        "completion_mode": mode,
        "scratch_reward": claimed,
        "next_plan_queued": True,
    }
    if needs_gen_id:
        res["_reward_needs_generation_id"] = needs_gen_id
    if needs_refill:
        res["_reward_needs_refill"] = True
    return res


def get_srs_lab_overview(child_id: str) -> dict[str, Any]:
    """Return parent Lab overview for SRS: latest plan, recent plans, all cards, and stats."""
    now_dt = datetime.now(timezone.utc)
    with db_session() as conn:
        prof = conn.execute("SELECT id FROM profiles WHERE id = ?", (child_id,)).fetchone()
        if not prof:
            raise KeyError(f"Unknown child_id: {child_id}")

        plan_rows = conn.execute(
            """
            SELECT id, created_at, model_id, status, diagnosis_summary,
                   parent_tip, pattern_clusters_json, deck_json
            FROM srs_plans
            WHERE child_id = ?
            ORDER BY id DESC
            LIMIT 10
            """,
            (child_id,),
        ).fetchall()

        card_rows = conn.execute(
            """
            SELECT *
            FROM srs_cards
            WHERE child_id = ?
            ORDER BY active DESC, due_at ASC, lapse_count DESC, word ASC
            """,
            (child_id,),
        ).fetchall()
        cards = [_card_row_to_summary(r, now_dt) for r in card_rows]
        word_by_card_id = {c["card_id"]: c["word"] for c in cards}

        recent_plans: list[dict[str, Any]] = []
        for r in plan_rows:
            deck_items = json.loads(r["deck_json"] or "[]")
            enriched_deck = [
                {
                    **item,
                    "word": item.get("word") or word_by_card_id.get(str(item.get("card_id") or ""), ""),
                }
                for item in deck_items
                if isinstance(item, dict)
            ]
            recent_plans.append({
                "id": int(r["id"]),
                "plan_id": int(r["id"]),
                "created_at": str(r["created_at"]),
                "model_id": str(r["model_id"]),
                "status": str(r["status"]),
                "diagnosis_summary": str(r["diagnosis_summary"]),
                "parent_tip": str(r["parent_tip"] or ""),
                "pattern_clusters": json.loads(r["pattern_clusters_json"] or "[]"),
                "deck": enriched_deck,
            })
        latest_plan = recent_plans[0] if recent_plans else None

        total_reviews_row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM srs_reviews WHERE child_id = ?",
            (child_id,),
        ).fetchone()
        total_reviews = int(total_reviews_row["cnt"])

    active_cards = [c for c in cards if c["active"]]
    due_count = sum(1 for c in active_cards if c["is_due"])
    leech_count = sum(1 for c in active_cards if c["is_leech"])

    return {
        "latest_plan": latest_plan,
        "recent_plans": recent_plans,
        "cards": cards,
        "stats": {
            "total_cards": len(cards),
            "active_cards": len(active_cards),
            "due_count": due_count,
            "leech_count": leech_count,
            "total_reviews": total_reviews,
        },
    }


def upsert_srs_card(
    child_id: str,
    word: str,
    card_type: str | None = None,
    active: bool = True,
) -> dict[str, Any]:
    """Add a new SRS card or update an existing card's card_type / active status."""
    cleaned = _WORD_CLEAN_RE.sub("", word.strip()).strip()
    if not cleaned:
        raise ValueError("Word must contain at least one letter")

    lower = cleaned.lower()
    inferred_type, inferred_skill, graphemes = classify_srs_word(cleaned)
    final_type = card_type.strip().lower() if card_type else inferred_type
    if final_type not in {"phonics", "sight"}:
        raise ValueError("card_type must be 'phonics' or 'sight'")
    final_skill = "sight" if final_type == "sight" else inferred_skill

    now_dt = datetime.now(timezone.utc)
    now_iso = now_dt.isoformat()
    active_int = 1 if active else 0

    with db_session() as conn:
        prof = conn.execute("SELECT id FROM profiles WHERE id = ?", (child_id,)).fetchone()
        if not prof:
            raise KeyError(f"Unknown child_id: {child_id}")

        existing = conn.execute(
            "SELECT * FROM srs_cards WHERE child_id = ? AND LOWER(word) = ?",
            (child_id, lower),
        ).fetchone()

        if existing:
            card_id = str(existing["card_id"])
            upd_type = final_type if card_type else str(existing["card_type"])
            upd_skill = "sight" if upd_type == "sight" else (inferred_skill if card_type else str(existing["skill_id"]))
            upd_scaffold = 0 if upd_type == "sight" else int(existing["scaffold_level"])
            conn.execute(
                """
                UPDATE srs_cards
                SET card_type = ?, skill_id = ?, scaffold_level = ?, active = ?
                WHERE child_id = ? AND card_id = ?
                """,
                (upd_type, upd_skill, upd_scaffold, active_int, child_id, card_id),
            )
        else:
            card_id = f"card_{lower}"
            scaffold_level = 0 if final_type == "sight" else 3
            conn.execute(
                """
                INSERT INTO srs_cards (
                    child_id, card_id, word, card_type, skill_id, graphemes_json, source_tag,
                    scaffold_level, stability_days, ease, difficulty, streak, lapse_count,
                    total_reviews, last_rating, last_reviewed_at, due_at, active, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'parent_custom', ?, 1.0, 2.0, 5.0, 0, 0, 0, '', NULL, ?, ?, ?)
                """,
                (
                    child_id,
                    card_id,
                    cleaned,
                    final_type,
                    final_skill,
                    json.dumps(graphemes),
                    scaffold_level,
                    now_iso,
                    active_int,
                    now_iso,
                ),
            )

        row = conn.execute(
            "SELECT * FROM srs_cards WHERE child_id = ? AND card_id = ?",
            (child_id, card_id),
        ).fetchone()
        assert row is not None
        summary = _card_row_to_summary(row, now_dt)

    return {"ok": True, "card": summary}


# ---------------------------------------------------------------------------
# Repread-Style Custom AI Reward Images (5-Image Pre-Generated Buffer)
# ---------------------------------------------------------------------------

REWARD_BUFFER_TARGET = 5
_REFILL_LOCKS: dict[str, threading.Lock] = {}
_REFILL_LOCKS_GUARD = threading.Lock()


def _get_refill_lock(child_id: str) -> threading.Lock:
    with _REFILL_LOCKS_GUARD:
        lock = _REFILL_LOCKS.get(child_id)
        if lock is None:
            lock = threading.Lock()
            _REFILL_LOCKS[child_id] = lock
        return lock


_REWARD_THEMES = (
    ("rainbow princess castle", "a joyful young rainbow princess in a sparkling fairy garden"),
    ("magical flying pony", "a cheerful pastel winged pony soaring over fluffy rainbow clouds"),
    ("friendly muppet theater", "cute fuzzy felt muppet friends celebrating with golden stars and balloons"),
    ("happy zoo adventure", "adorable smiling baby zoo animals (a penguin, a red panda, and a little giraffe) having a sunny picnic"),
    ("sparkly fairy cottage", "a glowing fairy with butterfly wings painting a rainbow across a cozy meadow"),
    ("starlight unicorn picnic", "a gentle pastel unicorn and a little princess sharing rainbow cupcakes under twinkling stars"),
    ("fairy mermaid lagoon", "a cheerful fairy mermaid swimming with a smiling pink fish and glowing sea stars"),
    ("rainbow hot-air balloon", "a whimsical rainbow hot-air balloon carrying a cute fuzzy puppet and a tiny fairy over candy hills"),
)

_VISUAL_NOUN_HINTS = frozenset({
    "fish", "shop", "ship", "cat", "dog", "hen", "pot", "red", "blue", "yellow",
    "cake", "cape", "chip", "wish", "dish", "bed", "big", "jump", "play", "run",
    "funny", "little", "look", "three", "two", "one", "up", "down",
})


def _build_srs_reward_prompt(
    child_name: str,
    words: list[str],
    exclude_labels: set[str] | None = None,
) -> tuple[str, str]:
    """Build a warm, zero-text storybook image prompt blending Reader's interests and round words."""
    pool = [t for t in _REWARD_THEMES if not exclude_labels or t[0] not in exclude_labels]
    if not pool:
        pool = list(_REWARD_THEMES)
    theme_label, theme_scene = random.choice(pool)
    clean_words = [w.strip().lower() for w in words if w and w.strip()]
    visual_picks = [w for w in clean_words if w in _VISUAL_NOUN_HINTS][:2]
    if visual_picks:
        words_clause = f" Subtly weave in playful visual elements inspired by: {', '.join(visual_picks)}."
        caption = f"Surprise {theme_label} celebrating {', '.join(visual_picks)}!"
    else:
        words_clause = ""
        caption = f"Surprise {theme_label} reward for {child_name}!"

    prompt = (
        f"Whimsical warm children's picture-book watercolor and gouache illustration of {theme_scene}."
        f"{words_clause} "
        "Bright cheerful storybook palette, soft golden sunlight, cozy magical details, expressive cute faces, "
        "painterly paper texture, full-bleed composition. "
        "STRICTLY NO TEXT, NO LETTERS, NO WORDS, NO NUMBERS, NO WATERMARKS anywhere in the image."
    )
    return prompt, caption


def _count_buffered_rewards(conn: sqlite3.Connection, child_id: str) -> int:
    row = conn.execute(
        """
        SELECT COUNT(*) AS cnt FROM srs_rewards
        WHERE child_id = ? AND session_id = '' AND status IN ('pending', 'ready')
        """,
        (child_id,),
    ).fetchone()
    return int(row["cnt"]) if row else 0


def _claim_buffered_reward_on_conn(
    conn: sqlite3.Connection,
    child_id: str,
    session_id: str,
    words: list[str] | None = None,
    reward_source: str = "srs_round",
) -> dict[str, Any]:
    now_iso = utc_now_iso()
    clean_words = [str(w).strip() for w in (words or []) if str(w).strip()][:12]
    clean_session = (session_id or "").strip() or f"srs_{uuid.uuid4().hex[:8]}"

    prof = conn.execute("SELECT name FROM profiles WHERE id = ?", (child_id,)).fetchone()
    if not prof:
        raise KeyError(f"Unknown child_id: {child_id}")
    child_name = str(prof["name"])

    # 1) Idempotent return if this session already claimed a reward
    existing = conn.execute(
        "SELECT * FROM srs_rewards WHERE child_id = ? AND session_id = ? ORDER BY created_at DESC LIMIT 1",
        (child_id, clean_session),
    ).fetchone()
    if existing:
        buf_cnt = _count_buffered_rewards(conn, child_id)
        return {
            "reward_id": str(existing["id"]),
            "status": str(existing["status"]),
            "caption": str(existing["caption"]),
            "image_url": str(existing["image_url"]),
            "words": json.loads(existing["words_json"] or "[]"),
            "created_at": str(existing["created_at"]),
            "buffered_remaining": buf_cnt,
            "_needs_generation": False,
            "_needs_refill": buf_cnt < REWARD_BUFFER_TARGET,
        }

    # 2) Claim oldest READY buffered image for instant 0.0s reveal
    ready_buf = conn.execute(
        """
        SELECT * FROM srs_rewards
        WHERE child_id = ? AND session_id = '' AND status = 'ready' AND image_url != ''
        ORDER BY created_at ASC
        LIMIT 1
        """,
        (child_id,),
    ).fetchone()
    if ready_buf:
        conn.execute(
            """
            UPDATE srs_rewards
            SET session_id = ?, words_json = ?, reward_source = ?
            WHERE id = ? AND child_id = ?
            """,
            (clean_session, json.dumps(clean_words), reward_source, ready_buf["id"], child_id),
        )
        buf_cnt = _count_buffered_rewards(conn, child_id)
        return {
            "reward_id": str(ready_buf["id"]),
            "status": "ready",
            "caption": str(ready_buf["caption"]),
            "image_url": str(ready_buf["image_url"]),
            "words": clean_words,
            "created_at": str(ready_buf["created_at"]),
            "buffered_remaining": buf_cnt,
            "_needs_generation": False,
            "_needs_refill": buf_cnt < REWARD_BUFFER_TARGET,
        }

    # 3) Cold buffer fallback
    reward_id = uuid.uuid4().hex[:12]
    prompt, caption = _build_srs_reward_prompt(child_name, clean_words)
    offline_ready = (
        reward_source in ("together_early", "solo_scratch")
        and (os.environ.get("READTEACH_DISABLE_REWARD_ART") == "1" or not load_gemini_api_key())
    )
    if offline_ready:
        fallback_url = "/api/media/art/books/book_u1_p5.png"
        conn.execute(
            """
            INSERT INTO srs_rewards (
                id, child_id, session_id, prompt, caption, words_json, image_url, status, reward_source, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'ready', ?, ?)
            """,
            (reward_id, child_id, clean_session, prompt, caption, json.dumps(clean_words), fallback_url, reward_source, now_iso),
        )
        buf_cnt = _count_buffered_rewards(conn, child_id)
        return {
            "reward_id": reward_id,
            "status": "ready",
            "caption": caption,
            "image_url": fallback_url,
            "words": clean_words,
            "created_at": now_iso,
            "buffered_remaining": buf_cnt,
            "_needs_generation": False,
            "_needs_refill": buf_cnt < REWARD_BUFFER_TARGET,
        }

    conn.execute(
        """
        INSERT INTO srs_rewards (
            id, child_id, session_id, prompt, caption, words_json, image_url, status, reward_source, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, '', 'pending', ?, ?)
        """,
        (reward_id, child_id, clean_session, prompt, caption, json.dumps(clean_words), reward_source, now_iso),
    )
    buf_cnt = _count_buffered_rewards(conn, child_id)
    return {
        "reward_id": reward_id,
        "status": "pending",
        "caption": caption,
        "image_url": "",
        "words": clean_words,
        "created_at": now_iso,
        "buffered_remaining": buf_cnt,
        "_needs_generation": True,
        "_needs_refill": buf_cnt < REWARD_BUFFER_TARGET,
    }


def claim_buffered_reward_for_source(
    child_id: str,
    session_id: str,
    words: list[str] | None = None,
    *,
    reward_source: str = "srs_round",
    conn: sqlite3.Connection | None = None,
) -> dict[str, Any]:
    """Claim an instant pre-generated buffered reward tagged with `reward_source`."""
    if conn is not None:
        return _claim_buffered_reward_on_conn(
            conn, child_id, session_id, words=words, reward_source=reward_source
        )
    with db_session() as own_conn:
        return _claim_buffered_reward_on_conn(
            own_conn, child_id, session_id, words=words, reward_source=reward_source
        )


def start_srs_reward(child_id: str, session_id: str, words: list[str]) -> dict[str, Any]:
    """Claim an instant pre-generated buffered reward if available, else create one and flag buffer refill."""
    return claim_buffered_reward_for_source(
        child_id, session_id, words=words, reward_source="srs_round"
    )


def refill_srs_reward_buffer(child_id: str, target: int = REWARD_BUFFER_TARGET) -> dict[str, Any]:
    """Top up the unclaimed reward image buffer to `target` (default 5) ready images."""
    lock = _get_refill_lock(child_id)
    created_ids: list[str] = []
    with lock:
        while True:
            with db_session() as conn:
                prof = conn.execute("SELECT name FROM profiles WHERE id = ?", (child_id,)).fetchone()
                if not prof:
                    raise KeyError(f"Unknown child_id: {child_id}")
                child_name = str(prof["name"])
                current = _count_buffered_rewards(conn, child_id)
                if current >= target:
                    ready_cnt = int(
                        conn.execute(
                            """
                            SELECT COUNT(*) AS cnt FROM srs_rewards
                            WHERE child_id = ? AND session_id = '' AND status = 'ready' AND image_url != ''
                            """,
                            (child_id,),
                        ).fetchone()["cnt"]
                    )
                    return {
                        "ok": True,
                        "child_id": child_id,
                        "buffered_ready": ready_cnt,
                        "buffered_total": current,
                        "created_count": len(created_ids),
                    }

                recent_caps = [
                    str(r["caption"]).lower()
                    for r in conn.execute(
                        "SELECT caption FROM srs_rewards WHERE child_id = ? ORDER BY created_at DESC LIMIT 6",
                        (child_id,),
                    ).fetchall()
                ]
                exclude = {
                    lbl for lbl, _ in _REWARD_THEMES if any(lbl in cap for cap in recent_caps)
                }
                prompt, caption = _build_srs_reward_prompt(child_name, [], exclude_labels=exclude)
                reward_id = uuid.uuid4().hex[:12]
                now_iso = utc_now_iso()
                conn.execute(
                    """
                    INSERT INTO srs_rewards (
                        id, child_id, session_id, prompt, caption, words_json, image_url, status, created_at
                    ) VALUES (?, ?, '', ?, ?, '[]', '', 'pending', ?)
                    """,
                    (reward_id, child_id, prompt, caption, now_iso),
                )

            generate_srs_reward_image(reward_id, child_id)
            created_ids.append(reward_id)


def refill_srs_reward_buffer_background(child_id: str, target: int = REWARD_BUFFER_TARGET) -> None:
    """Safe BackgroundTasks wrapper that refills the pre-generated reward buffer."""
    try:
        refill_srs_reward_buffer(child_id, target=target)
    except Exception as exc:
        logger.warning("Background SRS reward buffer refill error for %s: %s", child_id, exc)


def generate_srs_reward_image(reward_id: str, child_id: str) -> dict[str, Any]:
    """Generate and persist the custom AI reward PNG via `gemini-nano-banana-3`."""
    with db_session() as conn:
        row = conn.execute(
            "SELECT * FROM srs_rewards WHERE id = ? AND child_id = ?",
            (reward_id, child_id),
        ).fetchone()
        if not row:
            raise KeyError(f"SRS reward '{reward_id}' not found for '{child_id}'")
        prompt = str(row["prompt"])
        caption = str(row["caption"])
        words = json.loads(row["words_json"] or "[]")
        created_at = str(row["created_at"])

    fallback_url = "/api/media/art/books/book_u1_p5.png"
    if os.environ.get("READTEACH_DISABLE_REWARD_ART") == "1" or not load_gemini_api_key():
        with db_session() as conn:
            conn.execute(
                "UPDATE srs_rewards SET image_url = ?, status = 'ready' WHERE id = ? AND child_id = ?",
                (fallback_url, reward_id, child_id),
            )
        return {
            "reward_id": reward_id,
            "status": "ready",
            "caption": caption,
            "image_url": fallback_url,
            "words": words,
            "created_at": created_at,
        }

    try:
        client = create_client()
        img_bytes, mime_type = generate_image_bytes(
            client,
            prompt,
            aspect_ratio="4:3",
            model=MODEL_ART,
        )
        ext = "jpg" if "jpeg" in mime_type.lower() or "jpg" in mime_type.lower() else "png"
        out_dir = get_media_dir() / "art" / "srs_rewards"
        out_dir.mkdir(parents=True, exist_ok=True)
        filename = f"{child_id}_{reward_id}.{ext}"
        (out_dir / filename).write_bytes(img_bytes)
        image_url = f"/api/media/art/srs_rewards/{filename}"
        status = "ready"
    except Exception as exc:
        logger.warning("SRS reward art generation failed for %s: %s", reward_id, exc)
        image_url = fallback_url
        status = "ready"

    with db_session() as conn:
        conn.execute(
            "UPDATE srs_rewards SET image_url = ?, status = ? WHERE id = ? AND child_id = ?",
            (image_url, status, reward_id, child_id),
        )

    return {
        "reward_id": reward_id,
        "status": status,
        "caption": caption,
        "image_url": image_url,
        "words": words,
        "created_at": created_at,
    }


def generate_srs_reward_image_background(reward_id: str, child_id: str) -> None:
    """Safe BackgroundTasks wrapper for AI reward image generation."""
    try:
        generate_srs_reward_image(reward_id, child_id)
    except Exception as exc:
        logger.warning("Background SRS reward generation error for %s: %s", reward_id, exc)


def get_srs_reward(child_id: str, reward_id: str) -> dict[str, Any]:
    with db_session() as conn:
        row = conn.execute(
            "SELECT * FROM srs_rewards WHERE id = ? AND child_id = ?",
            (reward_id, child_id),
        ).fetchone()
        if not row:
            raise KeyError(f"SRS reward '{reward_id}' not found for '{child_id}'")
        return {
            "reward_id": str(row["id"]),
            "status": str(row["status"]),
            "caption": str(row["caption"]),
            "image_url": str(row["image_url"]),
            "words": json.loads(row["words_json"] or "[]"),
            "created_at": str(row["created_at"]),
        }


def list_srs_rewards(child_id: str, limit: int = 24) -> list[dict[str, Any]]:
    with db_session() as conn:
        prof = conn.execute("SELECT id FROM profiles WHERE id = ?", (child_id,)).fetchone()
        if not prof:
            raise KeyError(f"Unknown child_id: {child_id}")
        rows = conn.execute(
            """
            SELECT * FROM srs_rewards
            WHERE child_id = ? AND session_id != '' AND status = 'ready' AND image_url != ''
            ORDER BY created_at DESC
            LIMIT ?
            """,
            (child_id, limit),
        ).fetchall()
        return [
            {
                "reward_id": str(r["id"]),
                "status": str(r["status"]),
                "caption": str(r["caption"]),
                "image_url": str(r["image_url"]),
                "words": json.loads(r["words_json"] or "[]"),
                "created_at": str(r["created_at"]),
            }
            for r in rows
        ]
