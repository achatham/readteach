"""Cloud Firestore implementation of DataStore (zero composite indexes required).

Firestore layout:
- Top-level collections:
  - profiles/{child_id}
  - reward_videos_catalog/{video_id}
  - counters/{table}  (atomic integer sequences for the 8 AUTOINCREMENT tables)
- Per-child subcollections under profiles/{child_id}/ (20 tables):
  - skill_state/{skill_id}
  - node_progress/{node_id}
  - book_unlocks/{book_id}
  - lesson_sessions/{session_id}
  - trials/{id}
  - showtime_pages/{id}
  - audio_clips/{id}
  - rewards/{id}
  - llm_judgments/{id}
  - session_scaffold_fades/{session_id}__{skill_id}
  - srs_cards/{card_id}
  - srs_reviews/{id}
  - srs_plans/{id}
  - srs_rewards/{id}
  - srs_sessions/{session_id}
  - ui_events/{session_id}__{client_seq}
  - learner_signals/{encoded_key}
  - solo_playlists/{id}
  - solo_sessions/{session_id}
  - reward_video_unlocks/{video_id}
"""

from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timedelta, timezone
from typing import Any

from backend.curriculum import STARTER_CHARACTER_STICKERS
from backend.db import (
    BOOK_IDS,
    CH1_CORE_PHONICS_WORDS,
    INITIAL_SKILLS,
    ORDERED_NODE_IDS,
    get_seed_file_path,
    SANDBOX_SEED_CARDS,
    SEED_PROFILES,
    _map_repread_rating,
    classify_srs_word,
    utc_now_iso,
)
from backend.store import (
    DataStore,
    DuplicateClipKeyError,
    encode_firestore_doc_id,
    scaffold_fade_doc_id,
    ui_event_doc_id,
)

_LOCK = threading.Lock()
_CLIENT_OVERRIDE: Any = None
_CACHED_STORE: FirestoreStore | None = None
_SEEDED_CLIENTS: set[int] = set()


def set_firestore_client_override(client: Any | None) -> None:
    """Inject or clear a fake/in-memory Firestore client for unit testing."""
    global _CLIENT_OVERRIDE, _CACHED_STORE
    with _LOCK:
        _CLIENT_OVERRIDE = client
        _CACHED_STORE = None
        _SEEDED_CLIENTS.clear()


def _get_firestore_client() -> Any:
    if _CLIENT_OVERRIDE is not None:
        return _CLIENT_OVERRIDE

    from google.cloud import firestore

    project = (
        os.environ.get("FIRESTORE_PROJECT_ID")
        or os.environ.get("GOOGLE_CLOUD_PROJECT")
        or None
    )
    return firestore.Client(project=project) if project else firestore.Client()


def get_firestore_store() -> FirestoreStore:
    global _CACHED_STORE
    with _LOCK:
        if _CACHED_STORE is None:
            _CACHED_STORE = FirestoreStore(_get_firestore_client())
        return _CACHED_STORE


def ensure_firestore_seeded() -> None:
    store = get_firestore_store()
    cid = id(store.client)
    with _LOCK:
        if cid in _SEEDED_CLIENTS:
            return
    store.ensure_seeded()
    with _LOCK:
        _SEEDED_CLIENTS.add(cid)


def _run_in_transaction(client: Any, fn: Any) -> Any:
    """Execute fn(txn) inside a Firestore transaction (supports real SDK and mock clients)."""
    txn = client.transaction()
    if hasattr(txn, "run"):
        return txn.run(fn)
    try:
        from google.cloud import firestore as real_firestore

        if isinstance(txn, real_firestore.Transaction):
            @real_firestore.transactional
            def _wrapped(t: Any) -> Any:
                return fn(t)

            return _wrapped(txn)
    except Exception:  # noqa: BLE001
        pass
    # Fallback for simple mock transactions
    return fn(txn)


def _doc_to_dict(snap: Any) -> dict[str, Any] | None:
    if snap is None or not getattr(snap, "exists", False):
        return None
    data = snap.to_dict()
    return dict(data) if isinstance(data, dict) else None


def _stream_dicts(col_ref: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for snap in col_ref.stream():
        d = snap.to_dict()
        if isinstance(d, dict):
            out.append(dict(d))
    return out


class FirestoreStore(DataStore):
    """Firestore-backed DataStore designed for zero composite indexes."""

    def __init__(self, client: Any) -> None:
        self.client = client

    def _profile_ref(self, child_id: str) -> Any:
        return self.client.collection("profiles").document(child_id)

    def _sub(self, child_id: str, subcollection: str) -> Any:
        return self._profile_ref(child_id).collection(subcollection)

    def _allocate_ids(self, table: str, count: int = 1) -> list[int]:
        if count <= 0:
            return []
        counter_ref = self.client.collection("counters").document(table)

        def _tx(txn: Any) -> tuple[int, int]:
            snap = counter_ref.get(transaction=txn)
            cur = int((snap.to_dict() or {}).get("value") or 0) if getattr(snap, "exists", False) else 0
            nxt = cur + count
            txn.set(counter_ref, {"value": nxt}, merge=True)
            return cur + 1, nxt

        start_id, end_id = _run_in_transaction(self.client, _tx)
        return list(range(start_id, end_id + 1))

    def _next_id(self, table: str) -> int:
        return self._allocate_ids(table, 1)[0]

    # ------------------------------------------------------------------
    # Idempotent Seeding (matches backend/db.py init_db)
    # ------------------------------------------------------------------
    def ensure_seeded(self) -> None:
        """Idempotently ensure Reader & Sandbox profiles and initial data exist."""
        now_dt = datetime.now(timezone.utc)
        now_iso = now_dt.isoformat()

        for profile_id, name, avatar_id in SEED_PROFILES:
            prof_ref = self._profile_ref(profile_id)
            if not getattr(prof_ref.get(), "exists", False):
                prof_ref.set({
                    "id": profile_id,
                    "name": name,
                    "avatar_id": avatar_id,
                    "equipped_props": json.dumps([]),
                    "stars": 0,
                    "solo_stars": 0,
                    "created_at": now_iso,
                })

            existing_skills = {str(d["skill_id"]) for d in _stream_dicts(self._sub(profile_id, "skill_state"))}
            for skill_id, mastery_score, scaffold_level in INITIAL_SKILLS:
                if skill_id not in existing_skills:
                    self._sub(profile_id, "skill_state").document(skill_id).set({
                        "child_id": profile_id,
                        "skill_id": skill_id,
                        "mastery_score": mastery_score,
                        "scaffold_level": scaffold_level,
                        "streak": 0,
                        "total_trials": 0,
                        "correct_trials": 0,
                        "extra_rep_weight": 1.0,
                        "updated_at": now_iso,
                    })

            existing_nodes = {str(d["node_id"]) for d in _stream_dicts(self._sub(profile_id, "node_progress"))}
            for idx, node_id in enumerate(ORDERED_NODE_IDS):
                if node_id not in existing_nodes:
                    self._sub(profile_id, "node_progress").document(node_id).set({
                        "child_id": profile_id,
                        "node_id": node_id,
                        "status": "unlocked" if idx == 0 else "locked",
                        "stars": 0,
                        "intro_watched": 0,
                        "completed_at": None,
                        "resume_index": 0,
                        "resume_state_json": "{}",
                    })

            existing_books = {str(d["book_id"]) for d in _stream_dicts(self._sub(profile_id, "book_unlocks"))}
            for book_id in BOOK_IDS:
                if book_id not in existing_books:
                    self._sub(profile_id, "book_unlocks").document(book_id).set({
                        "child_id": profile_id,
                        "book_id": book_id,
                        "unlocked": 0,
                        "unlocked_at": None,
                    })

        profiles = self.list_profiles()
        for prof in profiles:
            pid = str(prof["id"])

            existing_skills = {str(d["skill_id"]) for d in _stream_dicts(self._sub(pid, "skill_state"))}
            for skill_id, mastery_score, scaffold_level in INITIAL_SKILLS:
                if skill_id not in existing_skills:
                    self._sub(pid, "skill_state").document(skill_id).set({
                        "child_id": pid,
                        "skill_id": skill_id,
                        "mastery_score": mastery_score if pid in {"reader", "sandbox"} else 0.10,
                        "scaffold_level": scaffold_level if pid in {"reader", "sandbox"} else 3,
                        "streak": 0,
                        "total_trials": 0,
                        "correct_trials": 0,
                        "extra_rep_weight": 1.0,
                        "updated_at": now_iso,
                    })

            node_docs = {str(d["node_id"]): d for d in _stream_dicts(self._sub(pid, "node_progress"))}
            for idx, node_id in enumerate(ORDERED_NODE_IDS):
                if node_id not in node_docs:
                    prev_completed = (
                        idx > 0
                        and str((node_docs.get(ORDERED_NODE_IDS[idx - 1]) or {}).get("status") or "") == "completed"
                    )
                    init_status = "unlocked" if (idx == 0 or prev_completed) else "locked"
                    doc_data = {
                        "child_id": pid,
                        "node_id": node_id,
                        "status": init_status,
                        "stars": 0,
                        "intro_watched": 0,
                        "completed_at": None,
                        "resume_index": 0,
                        "resume_state_json": "{}",
                    }
                    self._sub(pid, "node_progress").document(node_id).set(doc_data)
                    node_docs[node_id] = doc_data

            existing_books = {str(d["book_id"]) for d in _stream_dicts(self._sub(pid, "book_unlocks"))}
            for book_id in BOOK_IDS:
                if book_id not in existing_books:
                    self._sub(pid, "book_unlocks").document(book_id).set({
                        "child_id": pid,
                        "book_id": book_id,
                        "unlocked": 0,
                        "unlocked_at": None,
                    })

            existing_rewards = {str(d["id"]) for d in _stream_dicts(self._sub(pid, "rewards"))}
            for item_id, sname, px, py in STARTER_CHARACTER_STICKERS:
                rid = f"starter_{pid}_{item_id}"
                if rid not in existing_rewards:
                    self._sub(pid, "rewards").document(rid).set({
                        "id": rid,
                        "child_id": pid,
                        "node_id": "starter",
                        "reward_type": "sticker",
                        "item_id": item_id,
                        "name": sname,
                        "image_url": f"/api/media/art/stickers/{item_id}.webp",
                        "placed_x": px,
                        "placed_y": py,
                        "created_at": now_iso,
                    })

            if self.count_srs_cards(pid) == 0:
                if pid == "reader":
                    if not self._seed_srs_for_reader(now_dt, child_id=pid):
                        self._seed_srs_sample_deck(pid, now_dt)
                else:
                    self._seed_srs_sample_deck(pid, now_dt)

        self._seed_initial_signals_for_reader(now_iso)

    def _seed_srs_for_reader(self, now_dt: datetime, child_id: str = "reader") -> bool:
        seed_path = get_seed_file_path()
        if seed_path is None or not seed_path.is_file():
            return False
        try:
            payload = json.loads(seed_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False

        raw_cards = payload.get("cards") or []
        active_raw = [c for c in raw_cards if str(c.get("review_state") or "") != "Inactive"]
        deduped: dict[str, dict[str, Any]] = {}
        for card in active_raw:
            word = str(card.get("word") or "").strip()
            if not word:
                continue
            key = word.lower()
            existing = deduped.get(key)
            if existing is None:
                deduped[key] = card
                continue
            cur_revs = len(card.get("reviews") or [])
            ex_revs = len(existing.get("reviews") or [])
            if cur_revs > ex_revs:
                deduped[key] = card
            elif cur_revs == ex_revs:
                cur_last = (card.get("srs") or {}).get("last_review_days_ago")
                ex_last = (existing.get("srs") or {}).get("last_review_days_ago")
                if cur_last is not None and (ex_last is None or float(cur_last) < float(ex_last)):
                    deduped[key] = card

        now_iso = now_dt.isoformat()
        seeded_words: set[str] = set()
        for key, card in deduped.items():
            word = str(card.get("word") or "").strip()
            card_id = f"card_{key}"
            card_type, skill_id, graphemes = classify_srs_word(word)
            srs_info = card.get("srs") or {}
            raw_reviews = sorted(
                list(card.get("reviews") or []),
                key=lambda r: float(r.get("days_ago", 0.0)),
                reverse=True,
            )
            mapped_reviews: list[tuple[str, str, int | None]] = []
            for rev in raw_reviews:
                d_ago = float(rev.get("days_ago", 0.0))
                rev_iso = (now_dt - timedelta(days=d_ago)).isoformat()
                mapped_rating = _map_repread_rating(rev.get("rating"), str(rev.get("result") or ""))
                dur_raw = rev.get("review_duration_ms")
                rt_ms = int(dur_raw) if dur_raw is not None else None
                mapped_reviews.append((rev_iso, mapped_rating, rt_ms))

            streak = 0
            for _, m_rating, _ in reversed(mapped_reviews):
                if m_rating == "got_it":
                    streak += 1
                else:
                    break

            last_rating = mapped_reviews[-1][1] if mapped_reviews else ""
            total_reviews = len(mapped_reviews)
            lapse_count = int(srs_info.get("lapses") or 0)
            stability_raw = srs_info.get("stability")
            stability_days = round(max(0.5, float(stability_raw)), 3) if stability_raw is not None else 1.0
            difficulty_raw = srs_info.get("difficulty")
            difficulty = round(float(difficulty_raw), 3) if difficulty_raw is not None else 5.0
            ease = round(max(1.3, min(2.5, 2.5 - (difficulty - 5.0) * 0.12)), 2)

            last_rev_days = srs_info.get("last_review_days_ago")
            if last_rev_days is not None:
                last_reviewed_at: str | None = (now_dt - timedelta(days=float(last_rev_days))).isoformat()
            elif mapped_reviews:
                last_reviewed_at = mapped_reviews[-1][0]
            else:
                last_reviewed_at = None

            due_days = srs_info.get("due_days_from_now")
            due_at = (now_dt + timedelta(days=float(due_days))).isoformat() if due_days is not None else now_iso
            created_at = mapped_reviews[0][0] if mapped_reviews else (now_dt - timedelta(days=8.0)).isoformat()
            if card_type == "sight":
                scaffold_level = 0
            elif lapse_count > 0 or total_reviews < 3:
                scaffold_level = 3
            elif streak >= 3:
                scaffold_level = 1
            else:
                scaffold_level = 2

            category = str(card.get("category") or "custom").strip()
            self.insert_srs_card(
                child_id,
                {
                    "card_id": card_id,
                    "word": word,
                    "card_type": card_type,
                    "skill_id": skill_id,
                    "graphemes_json": json.dumps(graphemes),
                    "source_tag": f"repread:{category}",
                    "scaffold_level": scaffold_level,
                    "stability_days": stability_days,
                    "ease": ease,
                    "difficulty": difficulty,
                    "streak": streak,
                    "lapse_count": lapse_count,
                    "total_reviews": total_reviews,
                    "last_rating": last_rating,
                    "last_reviewed_at": last_reviewed_at,
                    "due_at": due_at,
                    "active": 1,
                    "created_at": created_at,
                },
                ignore_if_exists=True,
            )
            for rev_iso, m_rating, rt_ms in mapped_reviews:
                self.insert_srs_review(
                    child_id,
                    {
                        "plan_id": None,
                        "session_id": "repread_import",
                        "card_id": card_id,
                        "word": word,
                        "rating": m_rating,
                        "source": "repread_import",
                        "mode": "card_adult",
                        "scaffold_level": scaffold_level,
                        "rt_ms": rt_ms,
                        "used_slider": 0,
                        "used_audio_hint": 0,
                        "child_actually_said": "",
                        "phonetic_note": "",
                        "audio_clip_id": None,
                        "created_at": rev_iso,
                    },
                )
            seeded_words.add(key)

        for word in CH1_CORE_PHONICS_WORDS:
            key = word.lower()
            if key in seeded_words:
                continue
            card_type, skill_id, graphemes = classify_srs_word(word)
            scaffold_level = 1 if skill_id == "cvc_bd" else 3
            self.insert_srs_card(
                child_id,
                {
                    "card_id": f"card_{key}",
                    "word": word,
                    "card_type": card_type,
                    "skill_id": skill_id,
                    "graphemes_json": json.dumps(graphemes),
                    "source_tag": "readquest_ch1",
                    "scaffold_level": scaffold_level,
                    "stability_days": 1.0,
                    "ease": 2.0,
                    "difficulty": 5.0,
                    "streak": 0,
                    "lapse_count": 0,
                    "total_reviews": 0,
                    "last_rating": "",
                    "last_reviewed_at": None,
                    "due_at": now_iso,
                    "active": 1,
                    "created_at": now_iso,
                },
                ignore_if_exists=True,
            )
            seeded_words.add(key)
        return True

    def _seed_srs_sample_deck(self, child_id: str, now_dt: datetime) -> None:
        for word, history in SANDBOX_SEED_CARDS:
            key = word.lower()
            card_id = f"card_{key}"
            card_type, skill_id, graphemes = classify_srs_word(word)
            stability = 1.0
            ease = 2.0
            streak = 0
            lapses = 0
            last_rating = ""
            last_rev_iso: str | None = None
            created_iso = (now_dt - timedelta(days=14.0)).isoformat()
            sorted_hist = sorted(history, key=lambda x: x[0], reverse=True)
            if sorted_hist:
                created_iso = (now_dt - timedelta(days=sorted_hist[0][0])).isoformat()
            for d_ago, rating, _rt in sorted_hist:
                last_rev_iso = (now_dt - timedelta(days=d_ago)).isoformat()
                last_rating = rating
                if rating == "got_it":
                    stability = min(60.0, max(1.5, stability * ease))
                    ease = min(2.5, ease + 0.05)
                    streak += 1
                elif rating == "helped":
                    stability = max(1.0, stability * 0.85)
                    ease = max(1.3, ease - 0.05)
                else:
                    stability = 0.5
                    ease = max(1.3, ease - 0.15)
                    streak = 0
                    lapses += 1
            due_iso = (
                (datetime.fromisoformat(last_rev_iso) + timedelta(days=stability)).isoformat()
                if last_rev_iso
                else now_dt.isoformat()
            )
            difficulty = round(max(2.0, min(9.5, 5.0 + lapses * 1.4 - streak * 0.6)), 2)
            scaffold_level = 0 if card_type == "sight" else (3 if lapses > 0 else (1 if streak >= 2 else 2))
            self.insert_srs_card(
                child_id,
                {
                    "card_id": card_id,
                    "word": word,
                    "card_type": card_type,
                    "skill_id": skill_id,
                    "graphemes_json": json.dumps(graphemes),
                    "source_tag": "sandbox_seed",
                    "scaffold_level": scaffold_level,
                    "stability_days": round(stability, 3),
                    "ease": round(ease, 2),
                    "difficulty": difficulty,
                    "streak": streak,
                    "lapse_count": lapses,
                    "total_reviews": len(sorted_hist),
                    "last_rating": last_rating,
                    "last_reviewed_at": last_rev_iso,
                    "due_at": due_iso,
                    "active": 1,
                    "created_at": created_iso,
                },
                ignore_if_exists=True,
            )
            for d_ago, rating, rt_ms in sorted_hist:
                self.insert_srs_review(
                    child_id,
                    {
                        "plan_id": None,
                        "session_id": "sandbox_seed",
                        "card_id": card_id,
                        "word": word,
                        "rating": rating,
                        "source": "card_adult",
                        "mode": "card_adult",
                        "scaffold_level": scaffold_level,
                        "rt_ms": rt_ms,
                        "used_slider": 0,
                        "used_audio_hint": 0,
                        "child_actually_said": "",
                        "phonetic_note": "",
                        "audio_clip_id": None,
                        "created_at": (now_dt - timedelta(days=d_ago)).isoformat(),
                    },
                )

    def _seed_initial_signals_for_reader(self, now: str, child_id: str = "reader") -> None:
        if self.count_learner_signals(child_id) > 0:
            return
        baseline_signals: list[tuple[str, str, float, list[str], list[list[str]], str]] = [
            (
                "letter_discrim:b_d_g",
                "letter_discrim",
                0.85,
                ["big", "dig", "bed"],
                [["big", "dig"], ["big", "bag"], ["bed", "bad"], ["bug", "dug"]],
                "Initial b/d/g onset confusion observed on 'big' across audio clips and RepRead.",
            ),
            (
                "short_vowel:i_a_swap",
                "short_vowel",
                0.82,
                ["dish", "dash", "big", "bag"],
                [["dish", "dash"], ["big", "bag"], ["fit", "fat"], ["sip", "sap"]],
                "Short /i/ <-> /ae/ vowel swaps on dish/dash.",
            ),
            (
                "short_vowel:a",
                "short_vowel",
                0.78,
                ["has", "taps", "dash"],
                [["cap", "cape"], ["tap", "tape"], ["hat", "hot"], ["bag", "big"]],
                "Short 'a' letter-name /eI/ interference on CVC words (has, taps).",
            ),
            (
                "short_vs_long:a_e",
                "short_vs_long",
                0.74,
                ["has", "taps", "cap", "cape"],
                [["cap", "cape"], ["tap", "tape"], ["mad", "made"]],
                "Bidirectional short 'a' vs Magic-e a_e contrast guardrail for Unit 2.",
            ),
            (
                "short_vowel:o",
                "short_vowel",
                0.70,
                ["hop", "shop"],
                [["shop", "ship"], ["hop", "hip"], ["top", "tap"]],
                "Short 'o' letter-name /oU/ interference and o/i discrimination.",
            ),
            (
                "short_vowel:e",
                "short_vowel",
                0.65,
                ["red", "bed"],
                [["bed", "bad"], ["red", "rid"], ["fed", "fat"]],
                "Short 'e' vs 'i'/'a' discrimination on CVC words.",
            ),
            (
                "coda_attention",
                "coda_attention",
                0.62,
                ["hop", "has", "cap"],
                [["hop", "hot"], ["cap", "cat"], ["fish", "fit"]],
                "Final consonant dropping under connected-text load.",
            ),
        ]
        for sig_key, cat, sev, ev_words, contrast_pairs, notes in baseline_signals:
            self.insert_learner_signal(
                child_id,
                {
                    "signal_key": sig_key,
                    "category": cat,
                    "error_score": round(sev * 2.0, 3),
                    "severity": sev,
                    "evidence_count": 1,
                    "solo_attempts": 0,
                    "solo_correct": 0,
                    "solo_non_hasty_attempts": 0,
                    "solo_non_hasty_correct": 0,
                    "readiness_state": "needs_practice",
                    "last_evidence_source": "empirical_seed",
                    "contrast_pairs_json": json.dumps(contrast_pairs),
                    "evidence_words_json": json.dumps(ev_words),
                    "notes": notes,
                    "updated_at": now,
                },
                ignore_if_exists=True,
            )

        sight_cards = [
            c
            for c in self.list_srs_cards(child_id, active_only=True, card_type="sight")
            if int(c.get("lapse_count") or 0) >= 2
        ]
        sight_cards.sort(key=lambda c: (-int(c.get("lapse_count") or 0), str(c.get("word") or "")))
        for card in sight_cards[:12]:
            w = str(card["word"]).strip().lower()
            lapses = int(card["lapse_count"])
            sev = round(min(0.95, 0.50 + lapses * 0.025), 3)
            self.insert_learner_signal(
                child_id,
                {
                    "signal_key": f"sight_leech:{w}",
                    "category": "sight_leech",
                    "error_score": round(sev * 2.0, 3),
                    "severity": sev,
                    "evidence_count": 1,
                    "solo_attempts": 0,
                    "solo_correct": 0,
                    "solo_non_hasty_attempts": 0,
                    "solo_non_hasty_correct": 0,
                    "readiness_state": "needs_practice",
                    "last_evidence_source": "repread_seed",
                    "contrast_pairs_json": "[]",
                    "evidence_words_json": json.dumps([w]),
                    "notes": f"Pre-K sight word leech ({lapses} RepRead lapses).",
                    "updated_at": now,
                },
                ignore_if_exists=True,
            )

    # ------------------------------------------------------------------
    # Profiles
    # ------------------------------------------------------------------
    def _hydrate_profile_defaults(self, r: dict[str, Any]) -> dict[str, Any]:
        r.setdefault("solo_stars", 0)
        r.setdefault("stars", 0)
        r.setdefault("equipped_props", "[]")
        r.setdefault("age_years", None)
        r.setdefault("accent", "")
        r.setdefault("pronouns", "")
        r.setdefault("interests", "")
        r.setdefault("placement_status", "not_started")
        r.setdefault("placement_level", "")
        r.setdefault("placement_summary", "")
        return r

    def list_profiles(self) -> list[dict[str, Any]]:
        from backend.auth import get_default_child_id

        rows = _stream_dicts(self.client.collection("profiles"))
        for r in rows:
            self._hydrate_profile_defaults(r)
        default_id = get_default_child_id()
        if default_id:
            rows.sort(key=lambda r: (0 if r.get("id") == default_id else 1, str(r.get("id") or "")))
        else:
            rows.sort(key=lambda r: str(r.get("id") or ""))
        return rows

    def get_profile(self, child_id: str) -> dict[str, Any] | None:
        data = _doc_to_dict(self._profile_ref(child_id).get())
        if data is not None:
            self._hydrate_profile_defaults(data)
        return data

    def create_profile(self, row: dict[str, Any]) -> dict[str, Any]:
        now_iso = row.get("created_at") or utc_now_iso()
        pid = str(row["id"])
        prof_doc = {
            "id": pid,
            "name": str(row["name"]),
            "avatar_id": str(row.get("avatar_id") or "gus"),
            "equipped_props": str(row.get("equipped_props") or "[]"),
            "stars": int(row.get("stars") or 0),
            "solo_stars": int(row.get("solo_stars") or 0),
            "age_years": row.get("age_years"),
            "accent": str(row.get("accent") or ""),
            "pronouns": str(row.get("pronouns") or ""),
            "interests": str(row.get("interests") or ""),
            "placement_status": str(row.get("placement_status") or "not_started"),
            "placement_level": str(row.get("placement_level") or ""),
            "placement_summary": str(row.get("placement_summary") or ""),
            "created_at": now_iso,
        }
        self._profile_ref(pid).set(prof_doc)

        for skill_id, _, _ in INITIAL_SKILLS:
            self._sub(pid, "skill_state").document(skill_id).set({
                "child_id": pid,
                "skill_id": skill_id,
                "mastery_score": 0.15,
                "scaffold_level": 3,
                "streak": 0,
                "total_trials": 0,
                "correct_trials": 0,
                "extra_rep_weight": 1.0,
                "updated_at": now_iso,
            })

        for idx, node_id in enumerate(ORDERED_NODE_IDS):
            self._sub(pid, "node_progress").document(node_id).set({
                "child_id": pid,
                "node_id": node_id,
                "status": "unlocked" if idx == 0 else "locked",
                "stars": 0,
                "intro_watched": 0,
                "completed_at": None,
                "resume_index": 0,
                "resume_state_json": "{}",
            })

        for book_id in BOOK_IDS:
            self._sub(pid, "book_unlocks").document(book_id).set({
                "child_id": pid,
                "book_id": book_id,
                "unlocked": 0,
                "unlocked_at": None,
            })

        for item_id, sname, px, py in STARTER_CHARACTER_STICKERS:
            rid = f"starter_{pid}_{item_id}"
            self._sub(pid, "rewards").document(rid).set({
                "id": rid,
                "child_id": pid,
                "node_id": "starter",
                "reward_type": "sticker",
                "item_id": item_id,
                "name": sname,
                "image_url": f"/api/media/art/stickers/{item_id}.webp",
                "placed_x": px,
                "placed_y": py,
                "created_at": now_iso,
            })
        return prof_doc

    def update_profile_metadata(self, child_id: str, fields: dict[str, Any]) -> None:
        if not fields:
            return
        self._profile_ref(child_id).update(dict(fields))

    def update_profile_companion(self, child_id: str, avatar_id: str, equipped_props_json: str) -> None:
        self._profile_ref(child_id).update({
            "avatar_id": avatar_id,
            "equipped_props": equipped_props_json,
        })

    def set_profile_stars(self, child_id: str, stars: int) -> None:
        self._profile_ref(child_id).update({"stars": int(stars)})

    def set_profile_solo_stars(self, child_id: str, solo_stars: int) -> None:
        self._profile_ref(child_id).update({"solo_stars": int(solo_stars)})

    def increment_profile_stars(
        self, child_id: str, *, stars_delta: int = 0, solo_stars_delta: int = 0
    ) -> tuple[int, int]:
        ref = self._profile_ref(child_id)

        def _tx(txn: Any) -> tuple[int, int]:
            snap = ref.get(transaction=txn)
            if not getattr(snap, "exists", False):
                raise KeyError(f"Unknown child_id: {child_id}")
            data = snap.to_dict() or {}
            new_stars = int(data.get("stars") or 0) + int(stars_delta)
            new_solo = int(data.get("solo_stars") or 0) + int(solo_stars_delta)
            txn.update(ref, {"stars": new_stars, "solo_stars": new_solo})
            return new_stars, new_solo

        return _run_in_transaction(self.client, _tx)

    # ------------------------------------------------------------------
    # Skill State
    # ------------------------------------------------------------------
    def list_skill_states(self, child_id: str) -> list[dict[str, Any]]:
        rows = _stream_dicts(self._sub(child_id, "skill_state"))
        rows.sort(key=lambda r: str(r.get("skill_id") or ""))
        return rows

    def get_skill_state(self, child_id: str, skill_id: str) -> dict[str, Any] | None:
        return _doc_to_dict(self._sub(child_id, "skill_state").document(skill_id).get())

    def update_skill_state(self, child_id: str, skill_id: str, fields: dict[str, Any]) -> None:
        if fields:
            self._sub(child_id, "skill_state").document(skill_id).update(dict(fields))

    def update_skill_state_if_unchanged(
        self,
        child_id: str,
        skill_id: str,
        expected_updated_at: str,
        expected_total_trials: int,
        fields: dict[str, Any],
    ) -> bool:
        if not fields:
            return False
        ref = self._sub(child_id, "skill_state").document(skill_id)

        def _tx(txn: Any) -> bool:
            snap = ref.get(transaction=txn)
            if not getattr(snap, "exists", False):
                return False
            data = snap.to_dict() or {}
            if (
                str(data.get("updated_at") or "") == str(expected_updated_at)
                and int(data.get("total_trials") or 0) == int(expected_total_trials)
            ):
                txn.update(ref, dict(fields))
                return True
            return False

        return bool(_run_in_transaction(self.client, _tx))

    # ------------------------------------------------------------------
    # Node Progress
    # ------------------------------------------------------------------
    def list_node_progress(self, child_id: str) -> list[dict[str, Any]]:
        rows = _stream_dicts(self._sub(child_id, "node_progress"))
        for r in rows:
            r.setdefault("resume_index", 0)
            r.setdefault("resume_state_json", "{}")
        return rows

    def get_node_progress(self, child_id: str, node_id: str) -> dict[str, Any] | None:
        data = _doc_to_dict(self._sub(child_id, "node_progress").document(node_id).get())
        if data is not None:
            data.setdefault("resume_index", 0)
            data.setdefault("resume_state_json", "{}")
        return data

    def update_node_progress(
        self,
        child_id: str,
        node_id: str,
        fields: dict[str, Any],
        *,
        keep_existing_completed_at: bool = False,
    ) -> None:
        if not fields:
            return
        ref = self._sub(child_id, "node_progress").document(node_id)
        if keep_existing_completed_at and "completed_at" in fields:
            def _tx(txn: Any) -> None:
                snap = ref.get(transaction=txn)
                cur = snap.to_dict() if getattr(snap, "exists", False) else {}
                upd = dict(fields)
                if cur and cur.get("completed_at"):
                    upd["completed_at"] = cur["completed_at"]
                txn.update(ref, upd)

            _run_in_transaction(self.client, _tx)
        else:
            ref.update(dict(fields))

    def unlock_node_if_locked(self, child_id: str, node_id: str) -> None:
        ref = self._sub(child_id, "node_progress").document(node_id)
        snap = ref.get()
        if getattr(snap, "exists", False):
            data = snap.to_dict() or {}
            if data.get("status") == "locked":
                ref.update({"status": "unlocked"})

    def unlock_all_locked_nodes(self, child_id: str) -> None:
        batch = self.client.batch()
        count = 0
        for snap in self._sub(child_id, "node_progress").stream():
            data = snap.to_dict() or {}
            if data.get("status") == "locked":
                batch.update(snap.reference, {"status": "unlocked"})
                count += 1
        if count:
            batch.commit()

    # ------------------------------------------------------------------
    # Book Unlocks
    # ------------------------------------------------------------------
    def list_book_unlocks(self, child_id: str) -> list[dict[str, Any]]:
        return _stream_dicts(self._sub(child_id, "book_unlocks"))

    def get_book_unlock(self, child_id: str, book_id: str) -> dict[str, Any] | None:
        return _doc_to_dict(self._sub(child_id, "book_unlocks").document(book_id).get())

    def unlock_book(self, child_id: str, book_id: str, now_iso: str) -> None:
        ref = self._sub(child_id, "book_unlocks").document(book_id)
        snap = ref.get()
        if getattr(snap, "exists", False):
            data = snap.to_dict() or {}
            ref.update({
                "unlocked": 1,
                "unlocked_at": data.get("unlocked_at") or now_iso,
            })

    def unlock_all_books(self, child_id: str, now_iso: str) -> None:
        batch = self.client.batch()
        count = 0
        for snap in self._sub(child_id, "book_unlocks").stream():
            data = snap.to_dict() or {}
            batch.update(snap.reference, {
                "unlocked": 1,
                "unlocked_at": data.get("unlocked_at") or now_iso,
            })
            count += 1
        if count:
            batch.commit()

    # ------------------------------------------------------------------
    # Lesson Sessions
    # ------------------------------------------------------------------
    def insert_lesson_session(self, child_id: str, row: dict[str, Any]) -> None:
        doc = {
            "session_id": row["session_id"],
            "child_id": child_id,
            "node_id": row["node_id"],
            "skill_id": row["skill_id"],
            "started_at": row["started_at"],
            "completed_at": row.get("completed_at"),
            "items_json": row.get("items_json", "[]"),
            "status": row.get("status", "active"),
            "ended_at": row.get("ended_at"),
            "completion_mode": row.get("completion_mode", ""),
            "resume_index": int(row.get("resume_index", 0)),
            "items_completed": int(row.get("items_completed", 0)),
            "items_total": int(row.get("items_total", 0)),
            "parent_note": row.get("parent_note", ""),
        }
        self._sub(child_id, "lesson_sessions").document(row["session_id"]).set(doc)

    def get_latest_unfinished_lesson_session(self, child_id: str, node_id: str) -> dict[str, Any] | None:
        rows = [
            r
            for r in _stream_dicts(self._sub(child_id, "lesson_sessions"))
            if r.get("node_id") == node_id and r.get("status") != "completed"
        ]
        if not rows:
            return None
        rows.sort(key=lambda r: str(r.get("started_at") or ""), reverse=True)
        return rows[0]

    def list_prior_lesson_sessions(self, child_id: str, node_id: str, limit: int = 20) -> list[dict[str, Any]]:
        sessions = [
            r
            for r in _stream_dicts(self._sub(child_id, "lesson_sessions"))
            if r.get("node_id") == node_id and str(r.get("items_json") or "[]") != "[]"
        ]
        if not sessions:
            return []
        trial_session_ids = {
            str(t.get("session_id") or "")
            for t in _stream_dicts(self._sub(child_id, "trials"))
            if t.get("session_id")
        }
        filtered = [
            s
            for s in sessions
            if s.get("status") in ("completed", "effort_reward", "victory_early")
            or str(s.get("session_id") or "") in trial_session_ids
        ]
        filtered.sort(key=lambda r: str(r.get("started_at") or ""), reverse=True)
        return filtered[: int(limit)]

    def list_recent_lesson_sessions(self, child_id: str, limit: int = 10) -> list[dict[str, Any]]:
        sessions = [
            r
            for r in _stream_dicts(self._sub(child_id, "lesson_sessions"))
            if str(r.get("items_json") or "[]") != "[]"
        ]
        if not sessions:
            return []
        filtered = [
            s
            for s in sessions
            if s.get("status") in ("completed", "effort_reward", "victory_early")
        ]
        filtered.sort(key=lambda r: str(r.get("started_at") or ""), reverse=True)
        return filtered[: int(limit)]

    def update_lesson_session(self, child_id: str, session_id: str, fields: dict[str, Any]) -> None:
        if not fields:
            return
        ref = self._sub(child_id, "lesson_sessions").document(session_id)
        if getattr(ref.get(), "exists", False):
            ref.update(dict(fields))

    # ------------------------------------------------------------------
    # Trials
    # ------------------------------------------------------------------
    def insert_trial(self, child_id: str, row: dict[str, Any]) -> int:
        trial_id = self._next_id("trials")
        doc = {
            "id": trial_id,
            "child_id": child_id,
            "session_id": row["session_id"],
            "node_id": row["node_id"],
            "skill_id": row["skill_id"],
            "activity_type": row["activity_type"],
            "target_word": row["target_word"],
            "prompt_text": row.get("prompt_text", ""),
            "scaffold_level": int(row["scaffold_level"]),
            "response_json": row.get("response_json", "{}"),
            "correct": int(row["correct"]),
            "rt_ms": row.get("rt_ms"),
            "first_tap_ms": row.get("first_tap_ms"),
            "hasty_tap": int(row.get("hasty_tap", 0)),
            "distractor_chosen": row.get("distractor_chosen"),
            "confusion_tag": row.get("confusion_tag"),
            "audio_clip_id": row.get("audio_clip_id"),
            "mode": row.get("mode", "together"),
            "solo_game_type": row.get("solo_game_type", ""),
            "signal_key": row.get("signal_key", ""),
            "created_at": row["created_at"],
        }
        self._sub(child_id, "trials").document(str(trial_id)).set(doc)
        return trial_id

    def list_trials(
        self,
        child_id: str,
        *,
        session_id: str | None = None,
        skill_id: str | None = None,
        mode: str | None = None,
        correct: int | None = None,
        activity_type: str | None = None,
        has_audio_clip: bool = False,
        has_rt_ms: bool = False,
        order_desc: bool = False,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        rows = _stream_dicts(self._sub(child_id, "trials"))
        out: list[dict[str, Any]] = []
        for r in rows:
            if session_id is not None and r.get("session_id") != session_id:
                continue
            if skill_id is not None and r.get("skill_id") != skill_id:
                continue
            if mode is not None and (r.get("mode") or "together") != mode:
                continue
            if correct is not None and int(r.get("correct") or 0) != int(correct):
                continue
            if activity_type is not None and r.get("activity_type") != activity_type:
                continue
            if has_audio_clip and not r.get("audio_clip_id"):
                continue
            if has_rt_ms and r.get("rt_ms") is None:
                continue
            out.append(r)
        out.sort(key=lambda r: int(r.get("id") or 0), reverse=order_desc)
        if limit is not None:
            return out[: int(limit)]
        return out

    def count_trials(
        self,
        child_id: str,
        *,
        session_id: str | None = None,
        skill_id: str | None = None,
        mode: str | None = None,
        correct: int | None = None,
    ) -> int:
        return len(
            self.list_trials(
                child_id,
                session_id=session_id,
                skill_id=skill_id,
                mode=mode,
                correct=correct,
            )
        )

    def get_trial_lab_stats(self, child_id: str) -> tuple[int, int, list[dict[str, Any]]]:
        rows = _stream_dicts(self._sub(child_id, "trials"))
        total_cnt = len(rows)
        hasty_cnt = sum(int(r.get("hasty_tap") or 0) for r in rows)
        conf_counts: dict[str, int] = {}
        for r in rows:
            if int(r.get("correct") or 0) == 0:
                tag = r.get("confusion_tag")
                if tag:
                    conf_counts[str(tag)] = conf_counts.get(str(tag), 0) + 1
        confusions = [
            {"pair": pair, "count": cnt}
            for pair, cnt in sorted(conf_counts.items(), key=lambda kv: (-kv[1], kv[0]))
        ]
        return total_cnt, hasty_cnt, confusions

    # ------------------------------------------------------------------
    # Session Scaffold Fades
    # ------------------------------------------------------------------
    def get_session_scaffold_fade(self, child_id: str, session_id: str, skill_id: str) -> int:
        doc_id = scaffold_fade_doc_id(session_id, skill_id)
        data = _doc_to_dict(self._sub(child_id, "session_scaffold_fades").document(doc_id).get())
        return int(data.get("fade_count") or 0) if data else 0

    def increment_session_scaffold_fade(self, child_id: str, session_id: str, skill_id: str) -> int:
        doc_id = scaffold_fade_doc_id(session_id, skill_id)
        ref = self._sub(child_id, "session_scaffold_fades").document(doc_id)

        def _tx(txn: Any) -> int:
            snap = ref.get(transaction=txn)
            cur = int((snap.to_dict() or {}).get("fade_count") or 0) if getattr(snap, "exists", False) else 0
            nxt = cur + 1
            txn.set(ref, {
                "child_id": child_id,
                "session_id": session_id,
                "skill_id": skill_id,
                "fade_count": nxt,
            })
            return nxt

        return int(_run_in_transaction(self.client, _tx))

    # ------------------------------------------------------------------
    # Showtime Pages
    # ------------------------------------------------------------------
    def insert_showtime_page(self, child_id: str, row: dict[str, Any]) -> int:
        page_id = self._next_id("showtime_pages")
        doc = {
            "id": page_id,
            "child_id": child_id,
            "session_id": row["session_id"],
            "book_id": row["book_id"],
            "page_num": int(row["page_num"]),
            "page_text": row["page_text"],
            "adult_rating": row["adult_rating"],
            "missed_words_json": row.get("missed_words_json", "[]"),
            "audio_clip_id": row.get("audio_clip_id"),
            "human_transcript": row.get("human_transcript", ""),
            "turn_role": row.get("turn_role", "child"),
            "skipped": int(row.get("skipped", 0)),
            "created_at": row["created_at"],
        }
        self._sub(child_id, "showtime_pages").document(str(page_id)).set(doc)
        return page_id

    def list_showtime_pages(
        self,
        child_id: str,
        *,
        book_id: str | None = None,
        session_id: str | None = None,
        has_audio_clip: bool = False,
        missed_or_tricky: bool = False,
        order_desc: bool = False,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        rows = _stream_dicts(self._sub(child_id, "showtime_pages"))
        out: list[dict[str, Any]] = []
        for r in rows:
            if book_id is not None and r.get("book_id") != book_id:
                continue
            if session_id is not None and r.get("session_id") != session_id:
                continue
            if has_audio_clip and not r.get("audio_clip_id"):
                continue
            if missed_or_tricky:
                if str(r.get("missed_words_json") or "[]") == "[]" and r.get("adult_rating") != "tricky":
                    continue
            out.append(r)
        out.sort(key=lambda r: int(r.get("id") or 0), reverse=order_desc)
        if limit is not None:
            return out[: int(limit)]
        return out

    def count_showtime_pages(self, child_id: str, *, session_id: str | None = None) -> int:
        return len(self.list_showtime_pages(child_id, session_id=session_id))

    # ------------------------------------------------------------------
    # Audio Clips
    # ------------------------------------------------------------------
    def insert_audio_clip(self, child_id: str, row: dict[str, Any]) -> None:
        clean_key = str(row.get("client_clip_key") or "").strip()
        if clean_key:
            existing = self.get_audio_clip_by_client_key(child_id, clean_key)
            if existing:
                raise DuplicateClipKeyError(existing)
        doc = {
            "id": row["id"],
            "child_id": child_id,
            "session_id": row.get("session_id", ""),
            "node_id": row.get("node_id", ""),
            "context_type": row["context_type"],
            "expected_text": row.get("expected_text", ""),
            "file_path": row["file_path"],
            "playback_url": row["playback_url"],
            "mime_type": row.get("mime_type", "audio/webm"),
            "duration_ms": int(row.get("duration_ms", 0)),
            "human_label_text": row.get("human_label_text", ""),
            "adult_verdict": row.get("adult_verdict", ""),
            "auto_transcript": row.get("auto_transcript", ""),
            "transcript_status": row.get("transcript_status", ""),
            "transcript_model": row.get("transcript_model", ""),
            "judged": int(row.get("judged", 0)),
            "chunk_index": int(row.get("chunk_index", 0)),
            "is_final": int(row.get("is_final", 1)),
            "segment_start_ms": int(row.get("segment_start_ms", 0)),
            "segment_end_ms": int(row.get("segment_end_ms", 0)),
            "mode": row.get("mode", "together"),
            "client_clip_key": clean_key,
            "created_at": row["created_at"],
        }
        self._sub(child_id, "audio_clips").document(row["id"]).set(doc)

    def get_audio_clip(self, child_id: str, clip_id: str) -> dict[str, Any] | None:
        return _doc_to_dict(self._sub(child_id, "audio_clips").document(clip_id).get())

    def get_audio_clip_by_client_key(self, child_id: str, client_clip_key: str) -> dict[str, Any] | None:
        if not client_clip_key:
            return None
        for r in _stream_dicts(self._sub(child_id, "audio_clips")):
            if str(r.get("client_clip_key") or "") == client_clip_key:
                return r
        return None

    def list_audio_clips(
        self,
        child_id: str,
        *,
        session_id: str | None = None,
        judged: int | None = None,
        order_asc: bool = False,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        rows = _stream_dicts(self._sub(child_id, "audio_clips"))
        out: list[dict[str, Any]] = []
        for r in rows:
            if session_id is not None and r.get("session_id") != session_id:
                continue
            if judged is not None and int(r.get("judged") or 0) != int(judged):
                continue
            out.append(r)
        out.sort(key=lambda r: str(r.get("created_at") or ""), reverse=not order_asc)
        if limit is not None:
            return out[: int(limit)]
        return out

    def update_audio_clip(self, child_id: str, clip_id: str, fields: dict[str, Any]) -> None:
        if not fields:
            return
        ref = self._sub(child_id, "audio_clips").document(clip_id)
        if getattr(ref.get(), "exists", False):
            ref.update(dict(fields))

    def update_audio_clip_from_showtime(
        self, child_id: str, clip_id: str, verdict: str, human_transcript: str
    ) -> None:
        ref = self._sub(child_id, "audio_clips").document(clip_id)
        snap = ref.get()
        if not getattr(snap, "exists", False):
            return
        data = snap.to_dict() or {}
        upd: dict[str, Any] = {}
        if not str(data.get("adult_verdict") or ""):
            upd["adult_verdict"] = verdict
        if not str(data.get("human_label_text") or "") and human_transcript:
            upd["human_label_text"] = human_transcript
        if upd:
            ref.update(upd)

    def count_audio_clips(self, child_id: str) -> int:
        return len(_stream_dicts(self._sub(child_id, "audio_clips")))

    # ------------------------------------------------------------------
    # Session Screen Snapshots (lossy WebP)
    # ------------------------------------------------------------------
    def insert_session_snapshot(self, child_id: str, row: dict[str, Any]) -> None:
        clean_key = str(row.get("client_snapshot_key") or "").strip()
        if clean_key:
            existing = self.get_session_snapshot_by_client_key(child_id, clean_key)
            if existing is not None:
                raise DuplicateClipKeyError(existing)
        doc = {
            "id": row["id"],
            "child_id": child_id,
            "session_id": row.get("session_id", ""),
            "node_id": row.get("node_id", ""),
            "context_type": row.get("context_type", "reading_session"),
            "label": row.get("label", ""),
            "offset_ms": int(row.get("offset_ms", 0)),
            "chunk_index": int(row.get("chunk_index", 0)),
            "file_path": row["file_path"],
            "image_url": row["image_url"],
            "mime_type": row.get("mime_type", "image/webp"),
            "width": int(row.get("width", 0)),
            "height": int(row.get("height", 0)),
            "byte_size": int(row.get("byte_size", 0)),
            "client_snapshot_key": clean_key,
            "judged": int(row.get("judged", 0)),
            "created_at": row["created_at"],
        }
        self._sub(child_id, "session_snapshots").document(row["id"]).set(doc)

    def get_session_snapshot_by_client_key(
        self, child_id: str, client_snapshot_key: str
    ) -> dict[str, Any] | None:
        if not client_snapshot_key:
            return None
        for r in _stream_dicts(self._sub(child_id, "session_snapshots")):
            if str(r.get("client_snapshot_key") or "") == client_snapshot_key:
                return r
        return None

    def list_session_snapshots(
        self,
        child_id: str,
        *,
        session_id: str | None = None,
        judged: int | None = None,
        order_asc: bool = True,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        rows = _stream_dicts(self._sub(child_id, "session_snapshots"))
        out: list[dict[str, Any]] = []
        for r in rows:
            if session_id is not None and r.get("session_id") != session_id:
                continue
            if judged is not None and int(r.get("judged") or 0) != int(judged):
                continue
            out.append(r)
        out.sort(
            key=lambda r: (
                int(r.get("chunk_index") or 0),
                int(r.get("offset_ms") or 0),
                str(r.get("created_at") or ""),
            ),
            reverse=not order_asc,
        )
        if limit is not None:
            return out[: int(limit)]
        return out

    def update_session_snapshot(
        self, child_id: str, snapshot_id: str, fields: dict[str, Any]
    ) -> None:
        if not fields:
            return
        ref = self._sub(child_id, "session_snapshots").document(snapshot_id)
        if getattr(ref.get(), "exists", False):
            ref.update(dict(fields))

    # ------------------------------------------------------------------
    # Rewards
    # ------------------------------------------------------------------
    def insert_reward(self, child_id: str, row: dict[str, Any]) -> None:
        doc = {
            "id": row["id"],
            "child_id": child_id,
            "node_id": row.get("node_id", ""),
            "reward_type": row["reward_type"],
            "item_id": row["item_id"],
            "name": row["name"],
            "image_url": row["image_url"],
            "placed_x": row.get("placed_x"),
            "placed_y": row.get("placed_y"),
            "created_at": row["created_at"],
        }
        self._sub(child_id, "rewards").document(row["id"]).set(doc)

    def list_rewards(self, child_id: str) -> list[dict[str, Any]]:
        rows = _stream_dicts(self._sub(child_id, "rewards"))
        rows.sort(key=lambda r: str(r.get("created_at") or ""))
        return rows

    def place_sticker(self, child_id: str, reward_id: str, placed_x: float, placed_y: float) -> bool:
        ref = self._sub(child_id, "rewards").document(reward_id)
        snap = ref.get()
        if not getattr(snap, "exists", False):
            return False
        data = snap.to_dict() or {}
        if data.get("reward_type") != "sticker":
            return False
        ref.update({"placed_x": placed_x, "placed_y": placed_y})
        return True

    def count_non_starter_rewards(self, child_id: str) -> int:
        return sum(
            1
            for r in _stream_dicts(self._sub(child_id, "rewards"))
            if r.get("reward_type") in ("sticker", "prop") and r.get("node_id") != "starter"
        )

    # ------------------------------------------------------------------
    # LLM Judgments
    # ------------------------------------------------------------------
    def insert_llm_judgment(self, child_id: str, row: dict[str, Any]) -> int:
        jid = self._next_id("llm_judgments")
        doc = {
            "id": jid,
            "child_id": child_id,
            "created_at": row["created_at"],
            "model_id": row["model_id"],
            "summary_text": row["summary_text"],
            "skill_adjustments_json": row["skill_adjustments_json"],
            "recommended_words_json": row["recommended_words_json"],
            "raw_response": row.get("raw_response", ""),
            "phonetic_signals_json": row.get("phonetic_signals_json", "[]"),
            "word_observations_json": row.get("word_observations_json", "[]"),
            "ready_to_advance": row.get("ready_to_advance"),
            "mastery_rationale": row.get("mastery_rationale", ""),
        }
        self._sub(child_id, "llm_judgments").document(str(jid)).set(doc)
        return jid

    def list_llm_judgments(self, child_id: str, limit: int = 10) -> list[dict[str, Any]]:
        rows = _stream_dicts(self._sub(child_id, "llm_judgments"))
        rows.sort(key=lambda r: int(r.get("id") or 0), reverse=True)
        return rows[: int(limit)]

    def get_latest_llm_judgment(self, child_id: str) -> dict[str, Any] | None:
        rows = self.list_llm_judgments(child_id, limit=1)
        return rows[0] if rows else None

    def get_last_non_fallback_judgment_at(self, child_id: str) -> str | None:
        rows = _stream_dicts(self._sub(child_id, "llm_judgments"))
        timestamps = [
            str(r["created_at"])
            for r in rows
            if r.get("created_at") and '"fallback_' not in str(r.get("raw_response") or "")
        ]
        return max(timestamps) if timestamps else None

    # ------------------------------------------------------------------
    # SRS Cards
    # ------------------------------------------------------------------
    def list_srs_cards(
        self, child_id: str, *, active_only: bool = False, card_type: str | None = None
    ) -> list[dict[str, Any]]:
        rows = _stream_dicts(self._sub(child_id, "srs_cards"))
        out: list[dict[str, Any]] = []
        for r in rows:
            if active_only and int(r.get("active") or 0) != 1:
                continue
            if card_type is not None and r.get("card_type") != card_type:
                continue
            out.append(r)
        out.sort(
            key=lambda r: (
                -int(r.get("active") or 0),
                str(r.get("due_at") or ""),
                -int(r.get("lapse_count") or 0),
                str(r.get("word") or ""),
            )
        )
        return out

    def get_srs_card(self, child_id: str, card_id: str) -> dict[str, Any] | None:
        doc_id = encode_firestore_doc_id(card_id)
        return _doc_to_dict(self._sub(child_id, "srs_cards").document(doc_id).get())

    def get_srs_card_by_word_lower(self, child_id: str, word_lower: str) -> dict[str, Any] | None:
        target = word_lower.lower()
        # Fast path: canonical card_{word}
        direct = self.get_srs_card(child_id, f"card_{target}")
        if direct and str(direct.get("word") or "").lower() == target:
            return direct
        for r in _stream_dicts(self._sub(child_id, "srs_cards")):
            if str(r.get("word") or "").lower() == target:
                return r
        return None

    def insert_srs_card(self, child_id: str, row: dict[str, Any], *, ignore_if_exists: bool = False) -> None:
        doc_id = encode_firestore_doc_id(row["card_id"])
        ref = self._sub(child_id, "srs_cards").document(doc_id)
        if ignore_if_exists and getattr(ref.get(), "exists", False):
            return
        doc = {
            "child_id": child_id,
            "card_id": row["card_id"],
            "word": row["word"],
            "card_type": row["card_type"],
            "skill_id": row["skill_id"],
            "graphemes_json": row.get("graphemes_json", "[]"),
            "source_tag": row.get("source_tag", ""),
            "scaffold_level": int(row.get("scaffold_level", 3)),
            "stability_days": float(row.get("stability_days", 1.0)),
            "ease": float(row.get("ease", 2.0)),
            "difficulty": float(row.get("difficulty", 5.0)),
            "streak": int(row.get("streak", 0)),
            "lapse_count": int(row.get("lapse_count", 0)),
            "total_reviews": int(row.get("total_reviews", 0)),
            "last_rating": row.get("last_rating", ""),
            "last_reviewed_at": row.get("last_reviewed_at"),
            "due_at": row["due_at"],
            "active": int(row.get("active", 1)),
            "created_at": row["created_at"],
        }
        ref.set(doc)

    def update_srs_card(
        self,
        child_id: str,
        card_id: str,
        fields: dict[str, Any],
        *,
        keep_earlier_due_at: bool = False,
    ) -> None:
        if not fields:
            return
        doc_id = encode_firestore_doc_id(card_id)
        ref = self._sub(child_id, "srs_cards").document(doc_id)
        if keep_earlier_due_at and "due_at" in fields:
            snap = ref.get()
            if not getattr(snap, "exists", False):
                return
            cur = snap.to_dict() or {}
            upd = dict(fields)
            existing_due = str(cur.get("due_at") or "")
            new_due = str(upd["due_at"])
            if existing_due and existing_due <= new_due:
                upd["due_at"] = existing_due
            ref.update(upd)
        else:
            ref.update(dict(fields))

    def count_srs_cards(self, child_id: str) -> int:
        return len(_stream_dicts(self._sub(child_id, "srs_cards")))

    # ------------------------------------------------------------------
    # SRS Reviews
    # ------------------------------------------------------------------
    def insert_srs_review(self, child_id: str, row: dict[str, Any]) -> int:
        rev_id = self._next_id("srs_reviews")
        doc = {
            "id": rev_id,
            "child_id": child_id,
            "plan_id": row.get("plan_id"),
            "session_id": row.get("session_id", ""),
            "card_id": row["card_id"],
            "word": row["word"],
            "rating": row["rating"],
            "source": row.get("source", "card_adult"),
            "mode": row.get("mode", "card_adult"),
            "scaffold_level": int(row.get("scaffold_level", 3)),
            "rt_ms": row.get("rt_ms"),
            "used_slider": int(row.get("used_slider", 0)),
            "used_audio_hint": int(row.get("used_audio_hint", 0)),
            "child_actually_said": row.get("child_actually_said", ""),
            "phonetic_note": row.get("phonetic_note", ""),
            "audio_clip_id": row.get("audio_clip_id"),
            "created_at": row["created_at"],
        }
        self._sub(child_id, "srs_reviews").document(str(rev_id)).set(doc)
        return rev_id

    def list_srs_reviews(
        self, child_id: str, *, order_by_id_desc: bool = False, limit: int | None = None
    ) -> list[dict[str, Any]]:
        rows = _stream_dicts(self._sub(child_id, "srs_reviews"))
        if order_by_id_desc:
            rows.sort(key=lambda r: int(r.get("id") or 0), reverse=True)
        else:
            rows.sort(key=lambda r: (str(r.get("created_at") or ""), int(r.get("id") or 0)), reverse=True)
        if limit is not None:
            return rows[: int(limit)]
        return rows

    def list_recent_srs_review_rts(self, child_id: str, limit: int = 40) -> list[int]:
        rows = self.list_srs_reviews(child_id, order_by_id_desc=True)
        rts: list[int] = []
        for r in rows:
            rt = r.get("rt_ms")
            if rt is not None and 200 <= int(rt) <= 120000:
                rts.append(int(rt))
                if len(rts) >= limit:
                    break
        return rts

    def count_srs_reviews(self, child_id: str) -> int:
        return len(_stream_dicts(self._sub(child_id, "srs_reviews")))

    # ------------------------------------------------------------------
    # SRS Plans
    # ------------------------------------------------------------------
    def insert_srs_plan(self, child_id: str, row: dict[str, Any]) -> int:
        plan_id = self._next_id("srs_plans")
        doc = {
            "id": plan_id,
            "child_id": child_id,
            "created_at": row["created_at"],
            "model_id": row["model_id"],
            "status": row.get("status", "ready"),
            "diagnosis_summary": row["diagnosis_summary"],
            "parent_tip": row.get("parent_tip", ""),
            "pattern_clusters_json": row.get("pattern_clusters_json", "[]"),
            "deck_json": row.get("deck_json", "[]"),
            "raw_response": row.get("raw_response", ""),
        }
        self._sub(child_id, "srs_plans").document(str(plan_id)).set(doc)
        return plan_id

    def get_latest_active_srs_plan(self, child_id: str) -> dict[str, Any] | None:
        rows = [
            r
            for r in _stream_dicts(self._sub(child_id, "srs_plans"))
            if r.get("status") in ("ready", "in_progress")
        ]
        if not rows:
            return None
        rows.sort(key=lambda r: int(r.get("id") or 0), reverse=True)
        return rows[0]

    def list_srs_plans(self, child_id: str, limit: int = 10) -> list[dict[str, Any]]:
        rows = _stream_dicts(self._sub(child_id, "srs_plans"))
        rows.sort(key=lambda r: int(r.get("id") or 0), reverse=True)
        return rows[: int(limit)]

    def supersede_active_srs_plans(self, child_id: str) -> None:
        batch = self.client.batch()
        count = 0
        for snap in self._sub(child_id, "srs_plans").stream():
            data = snap.to_dict() or {}
            if data.get("status") in ("ready", "in_progress"):
                batch.update(snap.reference, {"status": "superseded"})
                count += 1
        if count:
            batch.commit()

    def update_srs_plan_status(
        self,
        child_id: str,
        plan_id: int,
        new_status: str,
        *,
        expected_status: str | None = None,
    ) -> None:
        ref = self._sub(child_id, "srs_plans").document(str(int(plan_id)))
        snap = ref.get()
        if not getattr(snap, "exists", False):
            return
        if expected_status is not None:
            data = snap.to_dict() or {}
            if data.get("status") != expected_status:
                return
        ref.update({"status": new_status})

    # ------------------------------------------------------------------
    # SRS Rewards
    # ------------------------------------------------------------------
    def insert_srs_reward(self, child_id: str, row: dict[str, Any]) -> None:
        doc = {
            "id": row["id"],
            "child_id": child_id,
            "session_id": row.get("session_id", ""),
            "prompt": row.get("prompt", ""),
            "caption": row.get("caption", ""),
            "words_json": row.get("words_json", "[]"),
            "image_url": row.get("image_url", ""),
            "status": row.get("status", "pending"),
            "reward_source": row.get("reward_source", "srs_round"),
            "created_at": row["created_at"],
        }
        self._sub(child_id, "srs_rewards").document(row["id"]).set(doc)

    def get_srs_reward(self, child_id: str, reward_id: str) -> dict[str, Any] | None:
        return _doc_to_dict(self._sub(child_id, "srs_rewards").document(reward_id).get())

    def get_srs_reward_by_session(self, child_id: str, session_id: str) -> dict[str, Any] | None:
        rows = [
            r
            for r in _stream_dicts(self._sub(child_id, "srs_rewards"))
            if str(r.get("session_id") or "") == session_id
        ]
        if not rows:
            return None
        rows.sort(key=lambda r: str(r.get("created_at") or ""), reverse=True)
        return rows[0]

    def get_oldest_ready_buffered_srs_reward(self, child_id: str) -> dict[str, Any] | None:
        rows = [
            r
            for r in _stream_dicts(self._sub(child_id, "srs_rewards"))
            if str(r.get("session_id") or "") == ""
            and r.get("status") == "ready"
            and bool(r.get("image_url"))
        ]
        if not rows:
            return None
        rows.sort(key=lambda r: str(r.get("created_at") or ""))
        return rows[0]

    def count_buffered_srs_rewards(self, child_id: str, *, ready_only: bool = False) -> int:
        rows = _stream_dicts(self._sub(child_id, "srs_rewards"))
        if ready_only:
            return sum(
                1
                for r in rows
                if str(r.get("session_id") or "") == ""
                and r.get("status") == "ready"
                and bool(r.get("image_url"))
            )
        return sum(
            1
            for r in rows
            if str(r.get("session_id") or "") == "" and r.get("status") in ("pending", "ready")
        )

    def list_srs_rewards(
        self, child_id: str, *, claimed_ready_only: bool = False, limit: int = 24
    ) -> list[dict[str, Any]]:
        rows = _stream_dicts(self._sub(child_id, "srs_rewards"))
        if claimed_ready_only:
            rows = [
                r
                for r in rows
                if bool(r.get("session_id"))
                and r.get("status") == "ready"
                and bool(r.get("image_url"))
            ]
        rows.sort(key=lambda r: str(r.get("created_at") or ""), reverse=True)
        return rows[: int(limit)]

    def update_srs_reward(self, child_id: str, reward_id: str, fields: dict[str, Any]) -> None:
        if not fields:
            return
        ref = self._sub(child_id, "srs_rewards").document(reward_id)
        if getattr(ref.get(), "exists", False):
            ref.update(dict(fields))

    # ------------------------------------------------------------------
    # SRS Sessions
    # ------------------------------------------------------------------
    def upsert_srs_session(self, child_id: str, session_id: str, row: dict[str, Any]) -> None:
        ref = self._sub(child_id, "srs_sessions").document(session_id)
        snap = ref.get()
        if getattr(snap, "exists", False):
            ref.update({
                "completion_mode": row.get("completion_mode", "full"),
                "cards_completed": int(row.get("cards_completed", 0)),
                "stars_earned": int(row.get("stars_earned", 0)),
                "solo_stars_earned": int(row.get("solo_stars_earned", 0)),
                "reward_id": row.get("reward_id"),
            })
        else:
            ref.set({
                "session_id": session_id,
                "child_id": child_id,
                "plan_id": row.get("plan_id"),
                "completion_mode": row.get("completion_mode", "full"),
                "cards_completed": int(row.get("cards_completed", 0)),
                "stars_earned": int(row.get("stars_earned", 0)),
                "solo_stars_earned": int(row.get("solo_stars_earned", 0)),
                "reward_id": row.get("reward_id"),
                "created_at": row["created_at"],
            })

    # ------------------------------------------------------------------
    # UI Events (doc ID: {session_id}__{client_seq} for natural dedup)
    # ------------------------------------------------------------------
    def insert_ui_events_batch(self, child_id: str, rows: list[dict[str, Any]]) -> int:
        if not rows:
            return 0
        col = self._sub(child_id, "ui_events")
        deduped: list[tuple[str, dict[str, Any]]] = []
        seen_ids: set[str] = set()
        for r in rows:
            doc_id = ui_event_doc_id(str(r.get("session_id", "")), int(r.get("client_seq", 0)))
            if doc_id in seen_ids:
                continue
            seen_ids.add(doc_id)
            deduped.append((doc_id, r))

        refs = [col.document(doc_id) for doc_id, _ in deduped]
        existing_ids: set[str] = set()
        if hasattr(self.client, "get_all"):
            for snap in self.client.get_all(refs):
                if getattr(snap, "exists", False):
                    existing_ids.add(str(snap.id))
        else:
            for doc_id, ref in zip((d for d, _ in deduped), refs):
                if getattr(ref.get(), "exists", False):
                    existing_ids.add(doc_id)

        to_insert = [(doc_id, r) for doc_id, r in deduped if doc_id not in existing_ids]
        if not to_insert:
            return 0

        allocated_ids = self._allocate_ids("ui_events", len(to_insert))
        batch = self.client.batch()
        for ev_id, (doc_id, r) in zip(allocated_ids, to_insert):
            batch.set(
                col.document(doc_id),
                {
                    "id": ev_id,
                    "child_id": child_id,
                    "session_id": str(r.get("session_id", "")),
                    "mode": str(r.get("mode", "together")),
                    "node_id": str(r.get("node_id", "")),
                    "screen": str(r.get("screen", "")),
                    "event_type": str(r["event_type"]),
                    "target_id": str(r.get("target_id", "")),
                    "client_seq": int(r.get("client_seq", 0)),
                    "client_ts_ms": int(r.get("client_ts_ms", 0)),
                    "duration_ms": r.get("duration_ms"),
                    "payload_json": str(r.get("payload_json", "{}")),
                    "created_at": str(r["created_at"]),
                },
            )
        batch.commit()
        return len(to_insert)

    def count_ui_events(self, child_id: str) -> int:
        return len(_stream_dicts(self._sub(child_id, "ui_events")))

    # ------------------------------------------------------------------
    # Learner Signals (doc ID: encode_firestore_doc_id(signal_key))
    # ------------------------------------------------------------------
    def count_learner_signals(self, child_id: str) -> int:
        return len(_stream_dicts(self._sub(child_id, "learner_signals")))

    def list_learner_signals(self, child_id: str) -> list[dict[str, Any]]:
        rows = _stream_dicts(self._sub(child_id, "learner_signals"))
        rows.sort(key=lambda r: (-float(r.get("severity") or 0.0), str(r.get("signal_key") or "")))
        return rows

    def get_learner_signal(self, child_id: str, signal_key: str) -> dict[str, Any] | None:
        doc_id = encode_firestore_doc_id(signal_key)
        return _doc_to_dict(self._sub(child_id, "learner_signals").document(doc_id).get())

    def insert_learner_signal(
        self, child_id: str, row: dict[str, Any], *, ignore_if_exists: bool = False
    ) -> None:
        doc_id = encode_firestore_doc_id(row["signal_key"])
        ref = self._sub(child_id, "learner_signals").document(doc_id)
        if ignore_if_exists and getattr(ref.get(), "exists", False):
            return
        ref.set({
            "child_id": child_id,
            "signal_key": row["signal_key"],
            "category": row["category"],
            "error_score": float(row.get("error_score", 0.0)),
            "severity": float(row.get("severity", 0.0)),
            "evidence_count": int(row.get("evidence_count", 0)),
            "solo_attempts": int(row.get("solo_attempts", 0)),
            "solo_correct": int(row.get("solo_correct", 0)),
            "solo_non_hasty_attempts": int(row.get("solo_non_hasty_attempts", 0)),
            "solo_non_hasty_correct": int(row.get("solo_non_hasty_correct", 0)),
            "readiness_state": row.get("readiness_state", "needs_practice"),
            "last_evidence_source": row.get("last_evidence_source", ""),
            "contrast_pairs_json": row.get("contrast_pairs_json", "[]"),
            "evidence_words_json": row.get("evidence_words_json", "[]"),
            "notes": row.get("notes", ""),
            "updated_at": row["updated_at"],
        })

    def update_learner_signal(
        self,
        child_id: str,
        signal_key: str,
        fields: dict[str, Any],
        *,
        increment_evidence: bool = False,
        keep_notes_if_empty: bool = False,
    ) -> None:
        doc_id = encode_firestore_doc_id(signal_key)
        ref = self._sub(child_id, "learner_signals").document(doc_id)
        snap = ref.get()
        if not getattr(snap, "exists", False):
            return
        cur = snap.to_dict() or {}
        upd = dict(fields)
        if keep_notes_if_empty and "notes" in upd and not str(upd["notes"]):
            upd.pop("notes")
        if increment_evidence:
            upd["evidence_count"] = int(cur.get("evidence_count") or 0) + 1
        if upd:
            ref.update(upd)

    # ------------------------------------------------------------------
    # Solo Playlists
    # ------------------------------------------------------------------
    def insert_solo_playlist(self, child_id: str, row: dict[str, Any]) -> int:
        pid = self._next_id("solo_playlists")
        doc = {
            "id": pid,
            "child_id": child_id,
            "game_type": row["game_type"],
            "focus_signal": row.get("focus_signal", ""),
            "items_json": row.get("items_json", "[]"),
            "source_summary": row.get("source_summary", ""),
            "status": row.get("status", "ready"),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
        self._sub(child_id, "solo_playlists").document(str(pid)).set(doc)
        return pid

    def get_latest_ready_solo_playlist(self, child_id: str, game_type: str) -> dict[str, Any] | None:
        rows = [
            r
            for r in _stream_dicts(self._sub(child_id, "solo_playlists"))
            if r.get("game_type") == game_type and r.get("status") == "ready"
        ]
        if not rows:
            return None
        rows.sort(key=lambda r: int(r.get("id") or 0), reverse=True)
        return rows[0]

    def supersede_ready_solo_playlists(self, child_id: str, game_type: str, now_iso: str) -> None:
        batch = self.client.batch()
        count = 0
        for snap in self._sub(child_id, "solo_playlists").stream():
            data = snap.to_dict() or {}
            if data.get("game_type") == game_type and data.get("status") == "ready":
                batch.update(snap.reference, {"status": "superseded", "updated_at": now_iso})
                count += 1
        if count:
            batch.commit()

    # ------------------------------------------------------------------
    # Solo Sessions
    # ------------------------------------------------------------------
    def insert_solo_session(self, child_id: str, row: dict[str, Any]) -> None:
        doc = {
            "session_id": row["session_id"],
            "child_id": child_id,
            "playlist_id": row.get("playlist_id"),
            "game_type": row["game_type"],
            "focus_signal": row.get("focus_signal", ""),
            "items_json": row.get("items_json", "[]"),
            "items_total": int(row.get("items_total", 0)),
            "items_completed": int(row.get("items_completed", 0)),
            "correct_count": int(row.get("correct_count", 0)),
            "hasty_count": int(row.get("hasty_count", 0)),
            "abandoned": int(row.get("abandoned", 0)),
            "solo_stars_earned": int(row.get("solo_stars_earned", 0)),
            "reward_id": row.get("reward_id"),
            "status": row.get("status", "active"),
            "started_at": row["started_at"],
            "completed_at": row.get("completed_at"),
        }
        self._sub(child_id, "solo_sessions").document(row["session_id"]).set(doc)

    def get_solo_session(self, child_id: str, session_id: str) -> dict[str, Any] | None:
        return _doc_to_dict(self._sub(child_id, "solo_sessions").document(session_id).get())

    def update_solo_session(self, child_id: str, session_id: str, fields: dict[str, Any]) -> None:
        if not fields:
            return
        ref = self._sub(child_id, "solo_sessions").document(session_id)
        if getattr(ref.get(), "exists", False):
            ref.update(dict(fields))

    def count_non_abandoned_solo_sessions(self, child_id: str, game_type: str) -> int:
        return sum(
            1
            for r in _stream_dicts(self._sub(child_id, "solo_sessions"))
            if r.get("game_type") == game_type and int(r.get("abandoned") or 0) == 0
        )

    # ------------------------------------------------------------------
    # Reward Video Unlocks (doc ID: {video_id} for natural dedup)
    # ------------------------------------------------------------------
    def list_reward_video_unlocks(self, child_id: str) -> list[dict[str, Any]]:
        rows = _stream_dicts(self._sub(child_id, "reward_video_unlocks"))
        rows.sort(key=lambda r: (str(r.get("unlocked_at") or ""), int(r.get("id") or 0)))
        return rows

    def get_reward_video_unlock_by_session(self, child_id: str, session_id: str) -> dict[str, Any] | None:
        rows = [
            r
            for r in _stream_dicts(self._sub(child_id, "reward_video_unlocks"))
            if str(r.get("session_id") or "") == session_id
        ]
        if not rows:
            return None
        rows.sort(key=lambda r: int(r.get("id") or 0))
        return rows[0]

    def insert_reward_video_unlock(self, child_id: str, row: dict[str, Any]) -> int:
        doc_id = encode_firestore_doc_id(row["video_id"])
        ref = self._sub(child_id, "reward_video_unlocks").document(doc_id)
        snap = ref.get()
        if getattr(snap, "exists", False):
            existing = snap.to_dict() or {}
            return int(existing.get("id") or 0)
        uid = self._next_id("reward_video_unlocks")
        ref.set({
            "id": uid,
            "child_id": child_id,
            "video_id": row["video_id"],
            "node_id": row.get("node_id", ""),
            "session_id": row.get("session_id", ""),
            "unlocked_at": row["unlocked_at"],
        })
        return uid

    # ------------------------------------------------------------------
    # Reward Videos Catalog (top-level reward_videos_catalog/{video_id})
    # ------------------------------------------------------------------
    def list_reward_videos_catalog(
        self, *, status: str | None = None, statuses: tuple[str, ...] | None = None
    ) -> list[dict[str, Any]]:
        rows = _stream_dicts(self.client.collection("reward_videos_catalog"))
        if status is not None:
            rows = [r for r in rows if r.get("status") == status]
        elif statuses:
            allowed = set(statuses)
            rows = [r for r in rows if r.get("status") in allowed]
        rows.sort(key=lambda r: (str(r.get("created_at") or ""), str(r.get("video_id") or "")))
        return rows

    def get_reward_video_catalog_item(self, video_id: str) -> dict[str, Any] | None:
        return _doc_to_dict(self.client.collection("reward_videos_catalog").document(video_id).get())

    def insert_reward_video_catalog_item(self, row: dict[str, Any]) -> None:
        self.client.collection("reward_videos_catalog").document(row["video_id"]).set({
            "video_id": row["video_id"],
            "title": row["title"],
            "subtitle": row["subtitle"],
            "prompt": row.get("prompt", ""),
            "video_url": row["video_url"],
            "poster_url": row["poster_url"],
            "source": row.get("source", "auto"),
            "status": row.get("status", "pending"),
            "child_id": row.get("child_id", ""),
            "created_at": row["created_at"],
        })

    def update_reward_video_catalog_status(self, video_id: str, status: str) -> None:
        ref = self.client.collection("reward_videos_catalog").document(video_id)
        if getattr(ref.get(), "exists", False):
            ref.update({"status": status})

    def fail_stale_pending_reward_videos(self, cutoff_iso: str) -> None:
        batch = self.client.batch()
        count = 0
        for snap in self.client.collection("reward_videos_catalog").stream():
            data = snap.to_dict() or {}
            if data.get("status") == "pending" and str(data.get("created_at") or "") < cutoff_iso:
                batch.update(snap.reference, {"status": "failed"})
                count += 1
        if count:
            batch.commit()

    # ------------------------------------------------------------------
    # Placement Tests (profiles/{child_id}/placement_sessions & placement_turns)
    # ------------------------------------------------------------------
    def insert_placement_session(self, child_id: str, row: dict[str, Any]) -> None:
        sid = str(row["session_id"])
        self._sub(child_id, "placement_sessions").document(sid).set({
            "session_id": sid,
            "child_id": child_id,
            "status": row.get("status", "active"),
            "current_level": int(row.get("current_level", 2)),
            "target_turns": int(row.get("target_turns", 6)),
            "completed_turns": int(row.get("completed_turns", 0)),
            "current_sentence": row.get("current_sentence", ""),
            "current_skill_focus": row.get("current_skill_focus", ""),
            "current_rationale": row.get("current_rationale", ""),
            "current_target_words_json": row.get("current_target_words_json", "[]"),
            "estimated_level": row.get("estimated_level"),
            "estimated_level_label": row.get("estimated_level_label", ""),
            "recommended_start_node": row.get("recommended_start_node", ""),
            "summary_text": row.get("summary_text", ""),
            "skill_estimates_json": row.get("skill_estimates_json", "{}"),
            "phonetic_notes_json": row.get("phonetic_notes_json", "[]"),
            "model_id": row.get("model_id", ""),
            "created_at": row["created_at"],
            "updated_at": row.get("updated_at", row["created_at"]),
            "completed_at": row.get("completed_at"),
        })

    def get_placement_session(self, child_id: str, session_id: str) -> dict[str, Any] | None:
        return _doc_to_dict(self._sub(child_id, "placement_sessions").document(session_id).get())

    def list_placement_sessions(self, child_id: str, limit: int = 10) -> list[dict[str, Any]]:
        rows = _stream_dicts(self._sub(child_id, "placement_sessions"))
        rows.sort(key=lambda r: str(r.get("created_at") or ""), reverse=True)
        return rows[: int(limit)]

    def update_placement_session(self, child_id: str, session_id: str, fields: dict[str, Any]) -> None:
        if not fields:
            return
        ref = self._sub(child_id, "placement_sessions").document(session_id)
        if getattr(ref.get(), "exists", False):
            ref.update(dict(fields))

    def insert_placement_turn(self, child_id: str, row: dict[str, Any]) -> int:
        turn_id = self._next_id("placement_turns")
        self._sub(child_id, "placement_turns").document(str(turn_id)).set({
            "id": turn_id,
            "session_id": row["session_id"],
            "child_id": child_id,
            "turn_index": int(row.get("turn_index", 0)),
            "sentence_text": row.get("sentence_text", ""),
            "level": int(row.get("level", 2)),
            "skill_focus": row.get("skill_focus", ""),
            "target_words_json": row.get("target_words_json", "[]"),
            "generation_rationale": row.get("generation_rationale", ""),
            "audio_clip_id": row.get("audio_clip_id"),
            "duration_ms": int(row.get("duration_ms", 0)),
            "parent_rating": row.get("parent_rating", ""),
            "parent_note": row.get("parent_note", ""),
            "transcript": row.get("transcript", ""),
            "accuracy": row.get("accuracy"),
            "fluency": row.get("fluency", ""),
            "word_evaluations_json": row.get("word_evaluations_json", "[]"),
            "accent_notes": row.get("accent_notes", ""),
            "evaluation_summary": row.get("evaluation_summary", ""),
            "difficulty_decision": row.get("difficulty_decision", ""),
            "next_level": row.get("next_level"),
            "next_skill_focus": row.get("next_skill_focus", ""),
            "model_id": row.get("model_id", ""),
            "used_fallback": int(row.get("used_fallback", 0)),
            "created_at": row["created_at"],
        })
        return turn_id

    def list_placement_turns(self, child_id: str, session_id: str) -> list[dict[str, Any]]:
        rows = [
            r
            for r in _stream_dicts(self._sub(child_id, "placement_turns"))
            if r.get("session_id") == session_id
        ]
        rows.sort(key=lambda r: (int(r.get("turn_index") or 0), int(r.get("id") or 0)))
        return rows

