"""Unified DataStore interface, SQLite implementation, and backend selector (sqlite|firestore)."""

from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import quote

from backend.db import db_session, init_db


AUTOINCREMENT_TABLES: tuple[str, ...] = (
    "trials",
    "llm_judgments",
    "srs_reviews",
    "srs_plans",
    "showtime_pages",
    "ui_events",
    "solo_playlists",
    "reward_video_unlocks",
    "placement_turns",
)


class DuplicateClipKeyError(Exception):
    """Raised when an audio_clip insert collides on (child_id, client_clip_key)."""

    def __init__(self, existing: dict[str, Any] | None = None) -> None:
        super().__init__("Duplicate client_clip_key")
        self.existing = existing


def encode_firestore_doc_id(raw: str) -> str:
    """Losslessly encode an arbitrary string key into a Firestore-safe document ID."""
    s = str(raw)
    if not s:
        return "_empty_"
    encoded = quote(s, safe="_-.")
    if encoded in {".", ".."} or (encoded.startswith("__") and encoded.endswith("__")):
        encoded = f"_{encoded}"
    return encoded


def ui_event_doc_id(session_id: str, client_seq: int) -> str:
    return f"{encode_firestore_doc_id(str(session_id or ''))}__{int(client_seq)}"


def scaffold_fade_doc_id(session_id: str, skill_id: str) -> str:
    return f"{encode_firestore_doc_id(session_id)}__{encode_firestore_doc_id(skill_id)}"


def get_backend_mode() -> str:
    """Return active DB backend mode: 'sqlite' (default) or 'firestore'."""
    mode = os.environ.get("READTEACH_BACKEND", "sqlite").strip().lower()
    return "firestore" if mode == "firestore" else "sqlite"


def _row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


class DataStore:
    """Repository interface implemented by both SqliteStore and FirestoreStore."""

    # --- Profiles ---
    def list_profiles(self) -> list[dict[str, Any]]:
        raise NotImplementedError

    def get_profile(self, child_id: str) -> dict[str, Any] | None:
        raise NotImplementedError

    def create_profile(self, row: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError

    def update_profile_metadata(self, child_id: str, fields: dict[str, Any]) -> None:
        raise NotImplementedError

    def update_profile_companion(self, child_id: str, avatar_id: str, equipped_props_json: str) -> None:
        raise NotImplementedError

    def set_profile_stars(self, child_id: str, stars: int) -> None:
        raise NotImplementedError

    def set_profile_solo_stars(self, child_id: str, solo_stars: int) -> None:
        raise NotImplementedError

    def increment_profile_stars(
        self, child_id: str, *, stars_delta: int = 0, solo_stars_delta: int = 0
    ) -> tuple[int, int]:
        raise NotImplementedError

    # --- Skill State ---
    def list_skill_states(self, child_id: str) -> list[dict[str, Any]]:
        raise NotImplementedError

    def get_skill_state(self, child_id: str, skill_id: str) -> dict[str, Any] | None:
        raise NotImplementedError

    def update_skill_state(self, child_id: str, skill_id: str, fields: dict[str, Any]) -> None:
        raise NotImplementedError

    def update_skill_state_if_unchanged(
        self,
        child_id: str,
        skill_id: str,
        expected_updated_at: str,
        expected_total_trials: int,
        fields: dict[str, Any],
    ) -> bool:
        raise NotImplementedError

    # --- Node Progress ---
    def list_node_progress(self, child_id: str) -> list[dict[str, Any]]:
        raise NotImplementedError

    def get_node_progress(self, child_id: str, node_id: str) -> dict[str, Any] | None:
        raise NotImplementedError

    def update_node_progress(
        self,
        child_id: str,
        node_id: str,
        fields: dict[str, Any],
        *,
        keep_existing_completed_at: bool = False,
    ) -> None:
        raise NotImplementedError

    def unlock_node_if_locked(self, child_id: str, node_id: str) -> None:
        raise NotImplementedError

    def unlock_all_locked_nodes(self, child_id: str) -> None:
        raise NotImplementedError

    # --- Book Unlocks ---
    def list_book_unlocks(self, child_id: str) -> list[dict[str, Any]]:
        raise NotImplementedError

    def get_book_unlock(self, child_id: str, book_id: str) -> dict[str, Any] | None:
        raise NotImplementedError

    def unlock_book(self, child_id: str, book_id: str, now_iso: str) -> None:
        raise NotImplementedError

    def unlock_all_books(self, child_id: str, now_iso: str) -> None:
        raise NotImplementedError

    # --- Lesson Sessions ---
    def insert_lesson_session(self, child_id: str, row: dict[str, Any]) -> None:
        raise NotImplementedError

    def get_latest_unfinished_lesson_session(self, child_id: str, node_id: str) -> dict[str, Any] | None:
        raise NotImplementedError

    def list_prior_lesson_sessions(self, child_id: str, node_id: str, limit: int = 20) -> list[dict[str, Any]]:
        raise NotImplementedError

    def list_recent_lesson_sessions(self, child_id: str, limit: int = 10) -> list[dict[str, Any]]:
        raise NotImplementedError

    def update_lesson_session(self, child_id: str, session_id: str, fields: dict[str, Any]) -> None:
        raise NotImplementedError

    # --- Trials ---
    def insert_trial(self, child_id: str, row: dict[str, Any]) -> int:
        raise NotImplementedError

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
        raise NotImplementedError

    def count_trials(
        self,
        child_id: str,
        *,
        session_id: str | None = None,
        skill_id: str | None = None,
        mode: str | None = None,
        correct: int | None = None,
    ) -> int:
        raise NotImplementedError

    def get_trial_lab_stats(self, child_id: str) -> tuple[int, int, list[dict[str, Any]]]:
        raise NotImplementedError

    # --- Session Scaffold Fades ---
    def get_session_scaffold_fade(self, child_id: str, session_id: str, skill_id: str) -> int:
        raise NotImplementedError

    def increment_session_scaffold_fade(self, child_id: str, session_id: str, skill_id: str) -> int:
        raise NotImplementedError

    # --- Showtime Pages ---
    def insert_showtime_page(self, child_id: str, row: dict[str, Any]) -> int:
        raise NotImplementedError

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
        raise NotImplementedError

    def count_showtime_pages(self, child_id: str, *, session_id: str | None = None) -> int:
        raise NotImplementedError

    # --- Audio Clips ---
    def insert_audio_clip(self, child_id: str, row: dict[str, Any]) -> None:
        raise NotImplementedError

    def get_audio_clip(self, child_id: str, clip_id: str) -> dict[str, Any] | None:
        raise NotImplementedError

    def get_audio_clip_by_client_key(self, child_id: str, client_clip_key: str) -> dict[str, Any] | None:
        raise NotImplementedError

    def list_audio_clips(
        self,
        child_id: str,
        *,
        session_id: str | None = None,
        judged: int | None = None,
        order_asc: bool = False,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        raise NotImplementedError

    def update_audio_clip(self, child_id: str, clip_id: str, fields: dict[str, Any]) -> None:
        raise NotImplementedError

    def update_audio_clip_from_showtime(
        self, child_id: str, clip_id: str, verdict: str, human_transcript: str
    ) -> None:
        raise NotImplementedError

    def count_audio_clips(self, child_id: str) -> int:
        raise NotImplementedError

    # --- Session Screen Snapshots (lossy WebP) ---
    def insert_session_snapshot(self, child_id: str, row: dict[str, Any]) -> None:
        raise NotImplementedError

    def get_session_snapshot_by_client_key(
        self, child_id: str, client_snapshot_key: str
    ) -> dict[str, Any] | None:
        raise NotImplementedError

    def list_session_snapshots(
        self,
        child_id: str,
        *,
        session_id: str | None = None,
        judged: int | None = None,
        order_asc: bool = True,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        raise NotImplementedError

    def update_session_snapshot(
        self, child_id: str, snapshot_id: str, fields: dict[str, Any]
    ) -> None:
        raise NotImplementedError

    # --- Rewards ---
    def insert_reward(self, child_id: str, row: dict[str, Any]) -> None:
        raise NotImplementedError

    def list_rewards(self, child_id: str) -> list[dict[str, Any]]:
        raise NotImplementedError

    def place_sticker(self, child_id: str, reward_id: str, placed_x: float, placed_y: float) -> bool:
        raise NotImplementedError

    def count_non_starter_rewards(self, child_id: str) -> int:
        raise NotImplementedError

    # --- LLM Judgments ---
    def insert_llm_judgment(self, child_id: str, row: dict[str, Any]) -> int:
        raise NotImplementedError

    def list_llm_judgments(self, child_id: str, limit: int = 10) -> list[dict[str, Any]]:
        raise NotImplementedError

    def get_latest_llm_judgment(self, child_id: str) -> dict[str, Any] | None:
        raise NotImplementedError

    def get_last_non_fallback_judgment_at(self, child_id: str) -> str | None:
        raise NotImplementedError

    # --- SRS Cards ---
    def list_srs_cards(
        self, child_id: str, *, active_only: bool = False, card_type: str | None = None
    ) -> list[dict[str, Any]]:
        raise NotImplementedError

    def get_srs_card(self, child_id: str, card_id: str) -> dict[str, Any] | None:
        raise NotImplementedError

    def get_srs_card_by_word_lower(self, child_id: str, word_lower: str) -> dict[str, Any] | None:
        raise NotImplementedError

    def insert_srs_card(self, child_id: str, row: dict[str, Any], *, ignore_if_exists: bool = False) -> None:
        raise NotImplementedError

    def update_srs_card(
        self,
        child_id: str,
        card_id: str,
        fields: dict[str, Any],
        *,
        keep_earlier_due_at: bool = False,
    ) -> None:
        raise NotImplementedError

    def count_srs_cards(self, child_id: str) -> int:
        raise NotImplementedError

    # --- SRS Reviews ---
    def insert_srs_review(self, child_id: str, row: dict[str, Any]) -> int:
        raise NotImplementedError

    def list_srs_reviews(
        self, child_id: str, *, order_by_id_desc: bool = False, limit: int | None = None
    ) -> list[dict[str, Any]]:
        raise NotImplementedError

    def list_recent_srs_review_rts(self, child_id: str, limit: int = 40) -> list[int]:
        raise NotImplementedError

    def count_srs_reviews(self, child_id: str) -> int:
        raise NotImplementedError

    # --- SRS Plans ---
    def insert_srs_plan(self, child_id: str, row: dict[str, Any]) -> int:
        raise NotImplementedError

    def get_latest_active_srs_plan(self, child_id: str) -> dict[str, Any] | None:
        raise NotImplementedError

    def list_srs_plans(self, child_id: str, limit: int = 10) -> list[dict[str, Any]]:
        raise NotImplementedError

    def supersede_active_srs_plans(self, child_id: str) -> None:
        raise NotImplementedError

    def update_srs_plan_status(
        self,
        child_id: str,
        plan_id: int,
        new_status: str,
        *,
        expected_status: str | None = None,
    ) -> None:
        raise NotImplementedError

    # --- SRS Rewards ---
    def insert_srs_reward(self, child_id: str, row: dict[str, Any]) -> None:
        raise NotImplementedError

    def get_srs_reward(self, child_id: str, reward_id: str) -> dict[str, Any] | None:
        raise NotImplementedError

    def get_srs_reward_by_session(self, child_id: str, session_id: str) -> dict[str, Any] | None:
        raise NotImplementedError

    def get_oldest_ready_buffered_srs_reward(self, child_id: str) -> dict[str, Any] | None:
        raise NotImplementedError

    def count_buffered_srs_rewards(self, child_id: str, *, ready_only: bool = False) -> int:
        raise NotImplementedError

    def list_srs_rewards(
        self, child_id: str, *, claimed_ready_only: bool = False, limit: int = 24
    ) -> list[dict[str, Any]]:
        raise NotImplementedError

    def update_srs_reward(self, child_id: str, reward_id: str, fields: dict[str, Any]) -> None:
        raise NotImplementedError

    # --- SRS Sessions ---
    def upsert_srs_session(self, child_id: str, session_id: str, row: dict[str, Any]) -> None:
        raise NotImplementedError

    # --- UI Events ---
    def insert_ui_events_batch(self, child_id: str, rows: list[dict[str, Any]]) -> int:
        raise NotImplementedError

    def count_ui_events(self, child_id: str) -> int:
        raise NotImplementedError

    # --- Learner Signals ---
    def count_learner_signals(self, child_id: str) -> int:
        raise NotImplementedError

    def list_learner_signals(self, child_id: str) -> list[dict[str, Any]]:
        raise NotImplementedError

    def get_learner_signal(self, child_id: str, signal_key: str) -> dict[str, Any] | None:
        raise NotImplementedError

    def insert_learner_signal(
        self, child_id: str, row: dict[str, Any], *, ignore_if_exists: bool = False
    ) -> None:
        raise NotImplementedError

    def update_learner_signal(
        self,
        child_id: str,
        signal_key: str,
        fields: dict[str, Any],
        *,
        increment_evidence: bool = False,
        keep_notes_if_empty: bool = False,
    ) -> None:
        raise NotImplementedError

    # --- Solo Playlists ---
    def insert_solo_playlist(self, child_id: str, row: dict[str, Any]) -> int:
        raise NotImplementedError

    def get_latest_ready_solo_playlist(self, child_id: str, game_type: str) -> dict[str, Any] | None:
        raise NotImplementedError

    def supersede_ready_solo_playlists(self, child_id: str, game_type: str, now_iso: str) -> None:
        raise NotImplementedError

    # --- Solo Sessions ---
    def insert_solo_session(self, child_id: str, row: dict[str, Any]) -> None:
        raise NotImplementedError

    def get_solo_session(self, child_id: str, session_id: str) -> dict[str, Any] | None:
        raise NotImplementedError

    def update_solo_session(self, child_id: str, session_id: str, fields: dict[str, Any]) -> None:
        raise NotImplementedError

    def count_non_abandoned_solo_sessions(self, child_id: str, game_type: str) -> int:
        raise NotImplementedError

    # --- Reward Video Unlocks ---
    def list_reward_video_unlocks(self, child_id: str) -> list[dict[str, Any]]:
        raise NotImplementedError

    def get_reward_video_unlock_by_session(self, child_id: str, session_id: str) -> dict[str, Any] | None:
        raise NotImplementedError

    def insert_reward_video_unlock(self, child_id: str, row: dict[str, Any]) -> int:
        raise NotImplementedError

    # --- Reward Videos Catalog ---
    def list_reward_videos_catalog(
        self, *, status: str | None = None, statuses: tuple[str, ...] | None = None
    ) -> list[dict[str, Any]]:
        raise NotImplementedError

    def get_reward_video_catalog_item(self, video_id: str) -> dict[str, Any] | None:
        raise NotImplementedError

    def insert_reward_video_catalog_item(self, row: dict[str, Any]) -> None:
        raise NotImplementedError

    def update_reward_video_catalog_status(self, video_id: str, status: str) -> None:
        raise NotImplementedError

    def fail_stale_pending_reward_videos(self, cutoff_iso: str) -> None:
        raise NotImplementedError

    # --- Placement Tests ---
    def insert_placement_session(self, child_id: str, row: dict[str, Any]) -> None:
        raise NotImplementedError

    def get_placement_session(self, child_id: str, session_id: str) -> dict[str, Any] | None:
        raise NotImplementedError

    def list_placement_sessions(self, child_id: str, limit: int = 10) -> list[dict[str, Any]]:
        raise NotImplementedError

    def update_placement_session(self, child_id: str, session_id: str, fields: dict[str, Any]) -> None:
        raise NotImplementedError

    def insert_placement_turn(self, child_id: str, row: dict[str, Any]) -> int:
        raise NotImplementedError

    def list_placement_turns(self, child_id: str, session_id: str) -> list[dict[str, Any]]:
        raise NotImplementedError


class SqliteStore(DataStore):
    """SQLite-backed DataStore preserving 100% existing local dev & test behavior."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn

    # --- Profiles ---
    def list_profiles(self) -> list[dict[str, Any]]:
        from backend.auth import get_default_child_id

        rows = self.conn.execute(
            """
            SELECT *
            FROM profiles
            ORDER BY id ASC
            """
        ).fetchall()
        result = [dict(r) for r in rows]
        default_id = get_default_child_id()
        if default_id:
            result.sort(key=lambda r: (0 if r.get("id") == default_id else 1, str(r.get("id") or "")))
        return result

    def get_profile(self, child_id: str) -> dict[str, Any] | None:
        return _row_to_dict(
            self.conn.execute("SELECT * FROM profiles WHERE id = ?", (child_id,)).fetchone()
        )

    def create_profile(self, row: dict[str, Any]) -> dict[str, Any]:
        from backend.curriculum import STARTER_CHARACTER_STICKERS
        from backend.db import BOOK_IDS, INITIAL_SKILLS, ORDERED_NODE_IDS, utc_now_iso

        now = row.get("created_at") or utc_now_iso()
        pid = str(row["id"])
        self.conn.execute(
            """
            INSERT INTO profiles (
                id, name, avatar_id, equipped_props, stars, solo_stars,
                age_years, accent, pronouns, interests,
                placement_status, placement_level, placement_summary, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                pid,
                str(row["name"]),
                str(row.get("avatar_id") or "gus"),
                str(row.get("equipped_props") or "[]"),
                int(row.get("stars") or 0),
                int(row.get("solo_stars") or 0),
                row.get("age_years"),
                str(row.get("accent") or ""),
                str(row.get("pronouns") or ""),
                str(row.get("interests") or ""),
                str(row.get("placement_status") or "not_started"),
                str(row.get("placement_level") or ""),
                str(row.get("placement_summary") or ""),
                now,
            ),
        )
        for skill_id, _, _ in INITIAL_SKILLS:
            self.conn.execute(
                """
                INSERT OR IGNORE INTO skill_state (
                    child_id, skill_id, mastery_score, scaffold_level,
                    streak, total_trials, correct_trials, extra_rep_weight, updated_at
                ) VALUES (?, ?, 0.15, 3, 0, 0, 0, 1.0, ?)
                """,
                (pid, skill_id, now),
            )
        for idx, node_id in enumerate(ORDERED_NODE_IDS):
            self.conn.execute(
                """
                INSERT OR IGNORE INTO node_progress (
                    child_id, node_id, status, stars, intro_watched, completed_at
                ) VALUES (?, ?, ?, 0, 0, NULL)
                """,
                (pid, node_id, "unlocked" if idx == 0 else "locked"),
            )
        for book_id in BOOK_IDS:
            self.conn.execute(
                """
                INSERT OR IGNORE INTO book_unlocks (child_id, book_id, unlocked, unlocked_at)
                VALUES (?, ?, 0, NULL)
                """,
                (pid, book_id),
            )
        for item_id, sname, px, py in STARTER_CHARACTER_STICKERS:
            self.conn.execute(
                """
                INSERT OR IGNORE INTO rewards (
                    id, child_id, node_id, reward_type, item_id, name,
                    image_url, placed_x, placed_y, created_at
                ) VALUES (?, ?, 'starter', 'sticker', ?, ?, ?, ?, ?, ?)
                """,
                (
                    f"starter_{pid}_{item_id}",
                    pid,
                    item_id,
                    sname,
                    f"/api/media/art/stickers/{item_id}.webp",
                    px,
                    py,
                    now,
                ),
            )
        created = self.get_profile(pid)
        assert created is not None
        return created

    def update_profile_metadata(self, child_id: str, fields: dict[str, Any]) -> None:
        if not fields:
            return
        cols = list(fields.keys())
        set_clause = ", ".join(f"{c} = ?" for c in cols)
        vals = [fields[c] for c in cols] + [child_id]
        self.conn.execute(
            f"UPDATE profiles SET {set_clause} WHERE id = ?",
            vals,
        )

    def update_profile_companion(self, child_id: str, avatar_id: str, equipped_props_json: str) -> None:
        self.conn.execute(
            "UPDATE profiles SET avatar_id = ?, equipped_props = ? WHERE id = ?",
            (avatar_id, equipped_props_json, child_id),
        )

    def set_profile_stars(self, child_id: str, stars: int) -> None:
        self.conn.execute("UPDATE profiles SET stars = ? WHERE id = ?", (int(stars), child_id))

    def set_profile_solo_stars(self, child_id: str, solo_stars: int) -> None:
        self.conn.execute("UPDATE profiles SET solo_stars = ? WHERE id = ?", (int(solo_stars), child_id))

    def increment_profile_stars(
        self, child_id: str, *, stars_delta: int = 0, solo_stars_delta: int = 0
    ) -> tuple[int, int]:
        if stars_delta:
            self.conn.execute(
                "UPDATE profiles SET stars = stars + ? WHERE id = ?",
                (int(stars_delta), child_id),
            )
        if solo_stars_delta:
            self.conn.execute(
                "UPDATE profiles SET solo_stars = solo_stars + ? WHERE id = ?",
                (int(solo_stars_delta), child_id),
            )
        row = self.conn.execute(
            "SELECT stars, COALESCE(solo_stars, 0) AS solo_stars FROM profiles WHERE id = ?",
            (child_id,),
        ).fetchone()
        if not row:
            raise KeyError(f"Unknown child_id: {child_id}")
        return int(row["stars"]), int(row["solo_stars"])

    # --- Skill State ---
    def list_skill_states(self, child_id: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM skill_state WHERE child_id = ? ORDER BY skill_id ASC",
            (child_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def get_skill_state(self, child_id: str, skill_id: str) -> dict[str, Any] | None:
        return _row_to_dict(
            self.conn.execute(
                "SELECT * FROM skill_state WHERE child_id = ? AND skill_id = ?",
                (child_id, skill_id),
            ).fetchone()
        )

    def update_skill_state(self, child_id: str, skill_id: str, fields: dict[str, Any]) -> None:
        if not fields:
            return
        cols = list(fields.keys())
        set_clause = ", ".join(f"{c} = ?" for c in cols)
        vals = [fields[c] for c in cols] + [child_id, skill_id]
        self.conn.execute(
            f"UPDATE skill_state SET {set_clause} WHERE child_id = ? AND skill_id = ?",
            vals,
        )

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
        cols = list(fields.keys())
        set_clause = ", ".join(f"{c} = ?" for c in cols)
        vals = [fields[c] for c in cols] + [child_id, skill_id, expected_updated_at, int(expected_total_trials)]
        cur = self.conn.execute(
            f"""
            UPDATE skill_state
            SET {set_clause}
            WHERE child_id = ? AND skill_id = ? AND updated_at = ? AND total_trials = ?
            """,
            vals,
        )
        return cur.rowcount > 0

    # --- Node Progress ---
    def list_node_progress(self, child_id: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM node_progress WHERE child_id = ?",
            (child_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def get_node_progress(self, child_id: str, node_id: str) -> dict[str, Any] | None:
        return _row_to_dict(
            self.conn.execute(
                "SELECT * FROM node_progress WHERE child_id = ? AND node_id = ?",
                (child_id, node_id),
            ).fetchone()
        )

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
        assignments: list[str] = []
        vals: list[Any] = []
        for col, val in fields.items():
            if col == "completed_at" and keep_existing_completed_at:
                assignments.append("completed_at = COALESCE(completed_at, ?)")
                vals.append(val)
            else:
                assignments.append(f"{col} = ?")
                vals.append(val)
        vals.extend([child_id, node_id])
        self.conn.execute(
            f"UPDATE node_progress SET {', '.join(assignments)} WHERE child_id = ? AND node_id = ?",
            vals,
        )

    def unlock_node_if_locked(self, child_id: str, node_id: str) -> None:
        self.conn.execute(
            "UPDATE node_progress SET status = 'unlocked' WHERE child_id = ? AND node_id = ? AND status = 'locked'",
            (child_id, node_id),
        )

    def unlock_all_locked_nodes(self, child_id: str) -> None:
        self.conn.execute(
            "UPDATE node_progress SET status = 'unlocked' WHERE child_id = ? AND status = 'locked'",
            (child_id,),
        )

    # --- Book Unlocks ---
    def list_book_unlocks(self, child_id: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM book_unlocks WHERE child_id = ?",
            (child_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def get_book_unlock(self, child_id: str, book_id: str) -> dict[str, Any] | None:
        return _row_to_dict(
            self.conn.execute(
                "SELECT * FROM book_unlocks WHERE child_id = ? AND book_id = ?",
                (child_id, book_id),
            ).fetchone()
        )

    def unlock_book(self, child_id: str, book_id: str, now_iso: str) -> None:
        self.conn.execute(
            """
            UPDATE book_unlocks
            SET unlocked = 1, unlocked_at = COALESCE(unlocked_at, ?)
            WHERE child_id = ? AND book_id = ?
            """,
            (now_iso, child_id, book_id),
        )

    def unlock_all_books(self, child_id: str, now_iso: str) -> None:
        self.conn.execute(
            """
            UPDATE book_unlocks
            SET unlocked = 1, unlocked_at = COALESCE(unlocked_at, ?)
            WHERE child_id = ?
            """,
            (now_iso, child_id),
        )

    # --- Lesson Sessions ---
    def insert_lesson_session(self, child_id: str, row: dict[str, Any]) -> None:
        self.conn.execute(
            """
            INSERT INTO lesson_sessions (
                session_id, child_id, node_id, skill_id, started_at, completed_at, items_json,
                status, ended_at, completion_mode, resume_index, items_completed, items_total, parent_note
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                row["session_id"],
                child_id,
                row["node_id"],
                row["skill_id"],
                row["started_at"],
                row.get("completed_at"),
                row.get("items_json", "[]"),
                row.get("status", "active"),
                row.get("ended_at"),
                row.get("completion_mode", ""),
                int(row.get("resume_index", 0)),
                int(row.get("items_completed", 0)),
                int(row.get("items_total", 0)),
                row.get("parent_note", ""),
            ),
        )

    def get_latest_unfinished_lesson_session(self, child_id: str, node_id: str) -> dict[str, Any] | None:
        return _row_to_dict(
            self.conn.execute(
                """
                SELECT * FROM lesson_sessions
                WHERE child_id = ? AND node_id = ? AND status != 'completed'
                ORDER BY started_at DESC, rowid DESC
                LIMIT 1
                """,
                (child_id, node_id),
            ).fetchone()
        )

    def list_prior_lesson_sessions(self, child_id: str, node_id: str, limit: int = 20) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """
            SELECT ls.session_id, ls.items_json, ls.started_at, ls.status
            FROM lesson_sessions ls
            WHERE ls.child_id = ? AND ls.node_id = ? AND ls.items_json != '[]'
              AND (
                ls.status IN ('completed', 'effort_reward', 'victory_early')
                OR EXISTS (SELECT 1 FROM trials t WHERE t.session_id = ls.session_id)
              )
            ORDER BY ls.started_at DESC, ls.rowid DESC
            LIMIT ?
            """,
            (child_id, node_id, int(limit)),
        ).fetchall()
        return [dict(r) for r in rows]

    def list_recent_lesson_sessions(self, child_id: str, limit: int = 10) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """
            SELECT ls.session_id, ls.node_id, ls.skill_id, ls.items_json, ls.started_at, ls.status
            FROM lesson_sessions ls
            WHERE ls.child_id = ? AND ls.items_json != '[]'
              AND ls.status IN ('completed', 'effort_reward', 'victory_early')
            ORDER BY ls.started_at DESC, ls.rowid DESC
            LIMIT ?
            """,
            (child_id, int(limit)),
        ).fetchall()
        return [dict(r) for r in rows]

    def update_lesson_session(self, child_id: str, session_id: str, fields: dict[str, Any]) -> None:
        if not fields:
            return
        cols = list(fields.keys())
        set_clause = ", ".join(f"{c} = ?" for c in cols)
        vals = [fields[c] for c in cols] + [session_id, child_id]
        self.conn.execute(
            f"UPDATE lesson_sessions SET {set_clause} WHERE session_id = ? AND child_id = ?",
            vals,
        )

    # --- Trials ---
    def insert_trial(self, child_id: str, row: dict[str, Any]) -> int:
        cur = self.conn.execute(
            """
            INSERT INTO trials (
                child_id, session_id, node_id, skill_id, activity_type,
                target_word, prompt_text, scaffold_level, response_json,
                correct, rt_ms, first_tap_ms, hasty_tap, distractor_chosen,
                confusion_tag, audio_clip_id, mode, solo_game_type, signal_key, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                child_id,
                row["session_id"],
                row["node_id"],
                row["skill_id"],
                row["activity_type"],
                row["target_word"],
                row.get("prompt_text", ""),
                int(row["scaffold_level"]),
                row.get("response_json", "{}"),
                int(row["correct"]),
                row.get("rt_ms"),
                row.get("first_tap_ms"),
                int(row.get("hasty_tap", 0)),
                row.get("distractor_chosen"),
                row.get("confusion_tag"),
                row.get("audio_clip_id"),
                row.get("mode", "together"),
                row.get("solo_game_type", ""),
                row.get("signal_key", ""),
                row["created_at"],
            ),
        )
        return int(cur.lastrowid)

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
        clauses = ["child_id = ?"]
        params: list[Any] = [child_id]
        if session_id is not None:
            clauses.append("session_id = ?")
            params.append(session_id)
        if skill_id is not None:
            clauses.append("skill_id = ?")
            params.append(skill_id)
        if mode is not None:
            clauses.append("COALESCE(mode, 'together') = ?")
            params.append(mode)
        if correct is not None:
            clauses.append("correct = ?")
            params.append(int(correct))
        if activity_type is not None:
            clauses.append("activity_type = ?")
            params.append(activity_type)
        if has_audio_clip:
            clauses.append("audio_clip_id IS NOT NULL")
        if has_rt_ms:
            clauses.append("rt_ms IS NOT NULL")
        order = "DESC" if order_desc else "ASC"
        sql = f"SELECT * FROM trials WHERE {' AND '.join(clauses)} ORDER BY id {order}"
        if limit is not None:
            sql += " LIMIT ?"
            params.append(int(limit))
        return [dict(r) for r in self.conn.execute(sql, params).fetchall()]

    def count_trials(
        self,
        child_id: str,
        *,
        session_id: str | None = None,
        skill_id: str | None = None,
        mode: str | None = None,
        correct: int | None = None,
    ) -> int:
        clauses = ["child_id = ?"]
        params: list[Any] = [child_id]
        if session_id is not None:
            clauses.append("session_id = ?")
            params.append(session_id)
        if skill_id is not None:
            clauses.append("skill_id = ?")
            params.append(skill_id)
        if mode is not None:
            clauses.append("COALESCE(mode, 'together') = ?")
            params.append(mode)
        if correct is not None:
            clauses.append("correct = ?")
            params.append(int(correct))
        row = self.conn.execute(
            f"SELECT COUNT(*) AS cnt FROM trials WHERE {' AND '.join(clauses)}",
            params,
        ).fetchone()
        return int(row["cnt"]) if row else 0

    def get_trial_lab_stats(self, child_id: str) -> tuple[int, int, list[dict[str, Any]]]:
        conf_rows = self.conn.execute(
            """
            SELECT confusion_tag AS pair, COUNT(*) AS count
            FROM trials
            WHERE child_id = ? AND correct = 0 AND confusion_tag IS NOT NULL AND confusion_tag != ''
            GROUP BY confusion_tag
            ORDER BY count DESC, pair ASC
            """,
            (child_id,),
        ).fetchall()
        confusions = [{"pair": str(r["pair"]), "count": int(r["count"])} for r in conf_rows]
        counts = self.conn.execute(
            """
            SELECT COUNT(*) AS total_cnt, COALESCE(SUM(hasty_tap), 0) AS hasty_cnt
            FROM trials
            WHERE child_id = ?
            """,
            (child_id,),
        ).fetchone()
        return int(counts["total_cnt"]), int(counts["hasty_cnt"]), confusions

    # --- Session Scaffold Fades ---
    def get_session_scaffold_fade(self, child_id: str, session_id: str, skill_id: str) -> int:
        row = self.conn.execute(
            """
            SELECT fade_count FROM session_scaffold_fades
            WHERE child_id = ? AND session_id = ? AND skill_id = ?
            """,
            (child_id, session_id, skill_id),
        ).fetchone()
        return int(row["fade_count"]) if row else 0

    def increment_session_scaffold_fade(self, child_id: str, session_id: str, skill_id: str) -> int:
        self.conn.execute(
            """
            INSERT INTO session_scaffold_fades (child_id, session_id, skill_id, fade_count)
            VALUES (?, ?, ?, 1)
            ON CONFLICT(child_id, session_id, skill_id)
            DO UPDATE SET fade_count = fade_count + 1
            """,
            (child_id, session_id, skill_id),
        )
        return self.get_session_scaffold_fade(child_id, session_id, skill_id)

    # --- Showtime Pages ---
    def insert_showtime_page(self, child_id: str, row: dict[str, Any]) -> int:
        cur = self.conn.execute(
            """
            INSERT INTO showtime_pages (
                child_id, session_id, book_id, page_num, page_text,
                adult_rating, missed_words_json, audio_clip_id, human_transcript,
                turn_role, skipped, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                child_id,
                row["session_id"],
                row["book_id"],
                int(row["page_num"]),
                row["page_text"],
                row["adult_rating"],
                row.get("missed_words_json", "[]"),
                row.get("audio_clip_id"),
                row.get("human_transcript", ""),
                row.get("turn_role", "child"),
                int(row.get("skipped", 0)),
                row["created_at"],
            ),
        )
        return int(cur.lastrowid)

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
        clauses = ["child_id = ?"]
        params: list[Any] = [child_id]
        if book_id is not None:
            clauses.append("book_id = ?")
            params.append(book_id)
        if session_id is not None:
            clauses.append("session_id = ?")
            params.append(session_id)
        if has_audio_clip:
            clauses.append("audio_clip_id IS NOT NULL")
        if missed_or_tricky:
            clauses.append("(missed_words_json != '[]' OR adult_rating = 'tricky')")
        order = "DESC" if order_desc else "ASC"
        sql = f"SELECT * FROM showtime_pages WHERE {' AND '.join(clauses)} ORDER BY id {order}"
        if limit is not None:
            sql += " LIMIT ?"
            params.append(int(limit))
        return [dict(r) for r in self.conn.execute(sql, params).fetchall()]

    def count_showtime_pages(self, child_id: str, *, session_id: str | None = None) -> int:
        if session_id is not None:
            row = self.conn.execute(
                "SELECT COUNT(*) AS cnt FROM showtime_pages WHERE child_id = ? AND session_id = ?",
                (child_id, session_id),
            ).fetchone()
        else:
            row = self.conn.execute(
                "SELECT COUNT(*) AS cnt FROM showtime_pages WHERE child_id = ?",
                (child_id,),
            ).fetchone()
        return int(row["cnt"]) if row else 0

    # --- Audio Clips ---
    def insert_audio_clip(self, child_id: str, row: dict[str, Any]) -> None:
        try:
            self.conn.execute(
                """
                INSERT INTO audio_clips (
                    id, child_id, session_id, node_id, context_type, expected_text,
                    file_path, playback_url, mime_type, duration_ms, human_label_text,
                    adult_verdict, auto_transcript, transcript_status, transcript_model,
                    judged, chunk_index, is_final, segment_start_ms, segment_end_ms,
                    mode, client_clip_key, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    row["id"],
                    child_id,
                    row.get("session_id", ""),
                    row.get("node_id", ""),
                    row["context_type"],
                    row.get("expected_text", ""),
                    row["file_path"],
                    row["playback_url"],
                    row.get("mime_type", "audio/webm"),
                    int(row.get("duration_ms", 0)),
                    row.get("human_label_text", ""),
                    row.get("adult_verdict", ""),
                    row.get("auto_transcript", ""),
                    row.get("transcript_status", ""),
                    row.get("transcript_model", ""),
                    int(row.get("judged", 0)),
                    int(row.get("chunk_index", 0)),
                    int(row.get("is_final", 1)),
                    int(row.get("segment_start_ms", 0)),
                    int(row.get("segment_end_ms", 0)),
                    row.get("mode", "together"),
                    row.get("client_clip_key", ""),
                    row["created_at"],
                ),
            )
        except sqlite3.IntegrityError as exc:
            clean_key = str(row.get("client_clip_key") or "").strip()
            if clean_key:
                existing = self.get_audio_clip_by_client_key(child_id, clean_key)
                if existing:
                    raise DuplicateClipKeyError(existing) from exc
            raise

    def get_audio_clip(self, child_id: str, clip_id: str) -> dict[str, Any] | None:
        return _row_to_dict(
            self.conn.execute(
                "SELECT * FROM audio_clips WHERE id = ? AND child_id = ?",
                (clip_id, child_id),
            ).fetchone()
        )

    def get_audio_clip_by_client_key(self, child_id: str, client_clip_key: str) -> dict[str, Any] | None:
        if not client_clip_key:
            return None
        return _row_to_dict(
            self.conn.execute(
                "SELECT * FROM audio_clips WHERE child_id = ? AND client_clip_key = ? LIMIT 1",
                (child_id, client_clip_key),
            ).fetchone()
        )

    def list_audio_clips(
        self,
        child_id: str,
        *,
        session_id: str | None = None,
        judged: int | None = None,
        order_asc: bool = False,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        clauses = ["child_id = ?"]
        params: list[Any] = [child_id]
        if session_id is not None:
            clauses.append("session_id = ?")
            params.append(session_id)
        if judged is not None:
            clauses.append("judged = ?")
            params.append(int(judged))
        order = "ASC" if order_asc else "DESC"
        sql = f"SELECT * FROM audio_clips WHERE {' AND '.join(clauses)} ORDER BY created_at {order}"
        if limit is not None:
            sql += " LIMIT ?"
            params.append(int(limit))
        return [dict(r) for r in self.conn.execute(sql, params).fetchall()]

    def update_audio_clip(self, child_id: str, clip_id: str, fields: dict[str, Any]) -> None:
        if not fields:
            return
        cols = list(fields.keys())
        set_clause = ", ".join(f"{c} = ?" for c in cols)
        vals = [fields[c] for c in cols] + [clip_id, child_id]
        self.conn.execute(
            f"UPDATE audio_clips SET {set_clause} WHERE id = ? AND child_id = ?",
            vals,
        )

    def update_audio_clip_from_showtime(
        self, child_id: str, clip_id: str, verdict: str, human_transcript: str
    ) -> None:
        self.conn.execute(
            """
            UPDATE audio_clips
            SET adult_verdict = CASE WHEN adult_verdict = '' THEN ? ELSE adult_verdict END,
                human_label_text = CASE WHEN human_label_text = '' AND ? != '' THEN ? ELSE human_label_text END
            WHERE id = ? AND child_id = ?
            """,
            (verdict, human_transcript, human_transcript, clip_id, child_id),
        )

    def count_audio_clips(self, child_id: str) -> int:
        row = self.conn.execute(
            "SELECT COUNT(*) AS cnt FROM audio_clips WHERE child_id = ?",
            (child_id,),
        ).fetchone()
        return int(row["cnt"]) if row else 0

    # --- Session Screen Snapshots (lossy WebP) ---
    def insert_session_snapshot(self, child_id: str, row: dict[str, Any]) -> None:
        clean_key = str(row.get("client_snapshot_key") or "").strip()
        try:
            self.conn.execute(
                """
                INSERT INTO session_snapshots (
                    id, child_id, session_id, node_id, context_type, label,
                    offset_ms, chunk_index, file_path, image_url, mime_type,
                    width, height, byte_size, client_snapshot_key, judged, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    row["id"],
                    child_id,
                    row.get("session_id", ""),
                    row.get("node_id", ""),
                    row.get("context_type", "reading_session"),
                    row.get("label", ""),
                    int(row.get("offset_ms", 0)),
                    int(row.get("chunk_index", 0)),
                    row["file_path"],
                    row["image_url"],
                    row.get("mime_type", "image/webp"),
                    int(row.get("width", 0)),
                    int(row.get("height", 0)),
                    int(row.get("byte_size", 0)),
                    clean_key,
                    int(row.get("judged", 0)),
                    row["created_at"],
                ),
            )
        except sqlite3.IntegrityError as exc:
            if clean_key:
                existing = self.get_session_snapshot_by_client_key(child_id, clean_key)
                if existing:
                    raise DuplicateClipKeyError(existing) from exc
            raise

    def get_session_snapshot_by_client_key(
        self, child_id: str, client_snapshot_key: str
    ) -> dict[str, Any] | None:
        if not client_snapshot_key:
            return None
        return _row_to_dict(
            self.conn.execute(
                "SELECT * FROM session_snapshots WHERE child_id = ? AND client_snapshot_key = ? LIMIT 1",
                (child_id, client_snapshot_key),
            ).fetchone()
        )

    def list_session_snapshots(
        self,
        child_id: str,
        *,
        session_id: str | None = None,
        judged: int | None = None,
        order_asc: bool = True,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        clauses = ["child_id = ?"]
        params: list[Any] = [child_id]
        if session_id is not None:
            clauses.append("session_id = ?")
            params.append(session_id)
        if judged is not None:
            clauses.append("judged = ?")
            params.append(int(judged))
        order = "ASC" if order_asc else "DESC"
        sql = (
            f"SELECT * FROM session_snapshots WHERE {' AND '.join(clauses)} "
            f"ORDER BY chunk_index {order}, offset_ms {order}, created_at {order}"
        )
        if limit is not None:
            sql += " LIMIT ?"
            params.append(int(limit))
        return [dict(r) for r in self.conn.execute(sql, params).fetchall()]

    def update_session_snapshot(
        self, child_id: str, snapshot_id: str, fields: dict[str, Any]
    ) -> None:
        if not fields:
            return
        cols = list(fields.keys())
        set_clause = ", ".join(f"{c} = ?" for c in cols)
        vals = [fields[c] for c in cols] + [snapshot_id, child_id]
        self.conn.execute(
            f"UPDATE session_snapshots SET {set_clause} WHERE id = ? AND child_id = ?",
            vals,
        )

    # --- Rewards ---
    def insert_reward(self, child_id: str, row: dict[str, Any]) -> None:
        self.conn.execute(
            """
            INSERT INTO rewards (
                id, child_id, node_id, reward_type, item_id, name, image_url, placed_x, placed_y, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                row["id"],
                child_id,
                row.get("node_id", ""),
                row["reward_type"],
                row["item_id"],
                row["name"],
                row["image_url"],
                row.get("placed_x"),
                row.get("placed_y"),
                row["created_at"],
            ),
        )

    def list_rewards(self, child_id: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM rewards WHERE child_id = ? ORDER BY created_at ASC",
            (child_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def place_sticker(self, child_id: str, reward_id: str, placed_x: float, placed_y: float) -> bool:
        cur = self.conn.execute(
            """
            UPDATE rewards
            SET placed_x = ?, placed_y = ?
            WHERE id = ? AND child_id = ? AND reward_type = 'sticker'
            """,
            (placed_x, placed_y, reward_id, child_id),
        )
        return cur.rowcount > 0

    def count_non_starter_rewards(self, child_id: str) -> int:
        row = self.conn.execute(
            """
            SELECT COUNT(*) AS cnt FROM rewards
            WHERE child_id = ? AND reward_type IN ('sticker', 'prop') AND node_id != 'starter'
            """,
            (child_id,),
        ).fetchone()
        return int(row["cnt"]) if row else 0

    # --- LLM Judgments ---
    def insert_llm_judgment(self, child_id: str, row: dict[str, Any]) -> int:
        cur = self.conn.execute(
            """
            INSERT INTO llm_judgments (
                child_id, created_at, model_id, summary_text,
                skill_adjustments_json, recommended_words_json, raw_response,
                phonetic_signals_json, word_observations_json, ready_to_advance, mastery_rationale
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                child_id,
                row["created_at"],
                row["model_id"],
                row["summary_text"],
                row["skill_adjustments_json"],
                row["recommended_words_json"],
                row.get("raw_response", ""),
                row.get("phonetic_signals_json", "[]"),
                row.get("word_observations_json", "[]"),
                row.get("ready_to_advance"),
                row.get("mastery_rationale", ""),
            ),
        )
        return int(cur.lastrowid)

    def list_llm_judgments(self, child_id: str, limit: int = 10) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM llm_judgments WHERE child_id = ? ORDER BY id DESC LIMIT ?",
            (child_id, int(limit)),
        ).fetchall()
        return [dict(r) for r in rows]

    def get_latest_llm_judgment(self, child_id: str) -> dict[str, Any] | None:
        return _row_to_dict(
            self.conn.execute(
                "SELECT * FROM llm_judgments WHERE child_id = ? ORDER BY id DESC LIMIT 1",
                (child_id,),
            ).fetchone()
        )

    def get_last_non_fallback_judgment_at(self, child_id: str) -> str | None:
        row = self.conn.execute(
            """
            SELECT MAX(created_at) AS ts FROM llm_judgments
            WHERE child_id = ? AND COALESCE(raw_response, '') NOT LIKE '%"fallback_%'
            """,
            (child_id,),
        ).fetchone()
        return str(row["ts"]) if row and row["ts"] else None

    # --- SRS Cards ---
    def list_srs_cards(
        self, child_id: str, *, active_only: bool = False, card_type: str | None = None
    ) -> list[dict[str, Any]]:
        clauses = ["child_id = ?"]
        params: list[Any] = [child_id]
        if active_only:
            clauses.append("active = 1")
        if card_type is not None:
            clauses.append("card_type = ?")
            params.append(card_type)
        sql = (
            f"SELECT * FROM srs_cards WHERE {' AND '.join(clauses)} "
            "ORDER BY active DESC, due_at ASC, lapse_count DESC, word ASC"
        )
        return [dict(r) for r in self.conn.execute(sql, params).fetchall()]

    def get_srs_card(self, child_id: str, card_id: str) -> dict[str, Any] | None:
        return _row_to_dict(
            self.conn.execute(
                "SELECT * FROM srs_cards WHERE child_id = ? AND card_id = ?",
                (child_id, card_id),
            ).fetchone()
        )

    def get_srs_card_by_word_lower(self, child_id: str, word_lower: str) -> dict[str, Any] | None:
        return _row_to_dict(
            self.conn.execute(
                "SELECT * FROM srs_cards WHERE child_id = ? AND LOWER(word) = ?",
                (child_id, word_lower.lower()),
            ).fetchone()
        )

    def insert_srs_card(self, child_id: str, row: dict[str, Any], *, ignore_if_exists: bool = False) -> None:
        verb = "INSERT OR IGNORE" if ignore_if_exists else "INSERT"
        self.conn.execute(
            f"""
            {verb} INTO srs_cards (
                child_id, card_id, word, card_type, skill_id, graphemes_json, source_tag,
                scaffold_level, stability_days, ease, difficulty, streak, lapse_count,
                total_reviews, last_rating, last_reviewed_at, due_at, active, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                child_id,
                row["card_id"],
                row["word"],
                row["card_type"],
                row["skill_id"],
                row.get("graphemes_json", "[]"),
                row.get("source_tag", ""),
                int(row.get("scaffold_level", 3)),
                float(row.get("stability_days", 1.0)),
                float(row.get("ease", 2.0)),
                float(row.get("difficulty", 5.0)),
                int(row.get("streak", 0)),
                int(row.get("lapse_count", 0)),
                int(row.get("total_reviews", 0)),
                row.get("last_rating", ""),
                row.get("last_reviewed_at"),
                row["due_at"],
                int(row.get("active", 1)),
                row["created_at"],
            ),
        )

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
        assignments: list[str] = []
        vals: list[Any] = []
        for col, val in fields.items():
            if col == "due_at" and keep_earlier_due_at:
                assignments.append("due_at = CASE WHEN due_at > ? THEN ? ELSE due_at END")
                vals.extend([val, val])
            else:
                assignments.append(f"{col} = ?")
                vals.append(val)
        vals.extend([child_id, card_id])
        self.conn.execute(
            f"UPDATE srs_cards SET {', '.join(assignments)} WHERE child_id = ? AND card_id = ?",
            vals,
        )

    def count_srs_cards(self, child_id: str) -> int:
        row = self.conn.execute(
            "SELECT COUNT(*) AS cnt FROM srs_cards WHERE child_id = ?",
            (child_id,),
        ).fetchone()
        return int(row["cnt"]) if row else 0

    # --- SRS Reviews ---
    def insert_srs_review(self, child_id: str, row: dict[str, Any]) -> int:
        cur = self.conn.execute(
            """
            INSERT INTO srs_reviews (
                child_id, plan_id, session_id, card_id, word, rating, source, mode,
                scaffold_level, rt_ms, used_slider, used_audio_hint,
                child_actually_said, phonetic_note, audio_clip_id, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                child_id,
                row.get("plan_id"),
                row.get("session_id", ""),
                row["card_id"],
                row["word"],
                row["rating"],
                row.get("source", "card_adult"),
                row.get("mode", "card_adult"),
                int(row.get("scaffold_level", 3)),
                row.get("rt_ms"),
                int(row.get("used_slider", 0)),
                int(row.get("used_audio_hint", 0)),
                row.get("child_actually_said", ""),
                row.get("phonetic_note", ""),
                row.get("audio_clip_id"),
                row["created_at"],
            ),
        )
        return int(cur.lastrowid)

    def list_srs_reviews(
        self, child_id: str, *, order_by_id_desc: bool = False, limit: int | None = None
    ) -> list[dict[str, Any]]:
        order_clause = "id DESC" if order_by_id_desc else "created_at DESC, id DESC"
        sql = f"SELECT * FROM srs_reviews WHERE child_id = ? ORDER BY {order_clause}"
        params: list[Any] = [child_id]
        if limit is not None:
            sql += " LIMIT ?"
            params.append(int(limit))
        return [dict(r) for r in self.conn.execute(sql, params).fetchall()]

    def list_recent_srs_review_rts(self, child_id: str, limit: int = 40) -> list[int]:
        rows = self.conn.execute(
            """
            SELECT rt_ms FROM srs_reviews
            WHERE child_id = ? AND rt_ms IS NOT NULL AND rt_ms BETWEEN 200 AND 120000
            ORDER BY id DESC LIMIT ?
            """,
            (child_id, int(limit)),
        ).fetchall()
        return [int(r["rt_ms"]) for r in rows]

    def count_srs_reviews(self, child_id: str) -> int:
        row = self.conn.execute(
            "SELECT COUNT(*) AS cnt FROM srs_reviews WHERE child_id = ?",
            (child_id,),
        ).fetchone()
        return int(row["cnt"]) if row else 0

    # --- SRS Plans ---
    def insert_srs_plan(self, child_id: str, row: dict[str, Any]) -> int:
        cur = self.conn.execute(
            """
            INSERT INTO srs_plans (
                child_id, created_at, model_id, status, diagnosis_summary,
                parent_tip, pattern_clusters_json, deck_json, raw_response
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                child_id,
                row["created_at"],
                row["model_id"],
                row.get("status", "ready"),
                row["diagnosis_summary"],
                row.get("parent_tip", ""),
                row.get("pattern_clusters_json", "[]"),
                row.get("deck_json", "[]"),
                row.get("raw_response", ""),
            ),
        )
        return int(cur.lastrowid)

    def get_latest_active_srs_plan(self, child_id: str) -> dict[str, Any] | None:
        return _row_to_dict(
            self.conn.execute(
                """
                SELECT * FROM srs_plans
                WHERE child_id = ? AND status IN ('ready', 'in_progress')
                ORDER BY id DESC LIMIT 1
                """,
                (child_id,),
            ).fetchone()
        )

    def list_srs_plans(self, child_id: str, limit: int = 10) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM srs_plans WHERE child_id = ? ORDER BY id DESC LIMIT ?",
            (child_id, int(limit)),
        ).fetchall()
        return [dict(r) for r in rows]

    def supersede_active_srs_plans(self, child_id: str) -> None:
        self.conn.execute(
            "UPDATE srs_plans SET status = 'superseded' WHERE child_id = ? AND status IN ('ready', 'in_progress')",
            (child_id,),
        )

    def update_srs_plan_status(
        self,
        child_id: str,
        plan_id: int,
        new_status: str,
        *,
        expected_status: str | None = None,
    ) -> None:
        if expected_status is not None:
            self.conn.execute(
                "UPDATE srs_plans SET status = ? WHERE id = ? AND child_id = ? AND status = ?",
                (new_status, int(plan_id), child_id, expected_status),
            )
        else:
            self.conn.execute(
                "UPDATE srs_plans SET status = ? WHERE id = ? AND child_id = ?",
                (new_status, int(plan_id), child_id),
            )

    # --- SRS Rewards ---
    def insert_srs_reward(self, child_id: str, row: dict[str, Any]) -> None:
        self.conn.execute(
            """
            INSERT INTO srs_rewards (
                id, child_id, session_id, prompt, caption, words_json,
                image_url, status, reward_source, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                row["id"],
                child_id,
                row.get("session_id", ""),
                row.get("prompt", ""),
                row.get("caption", ""),
                row.get("words_json", "[]"),
                row.get("image_url", ""),
                row.get("status", "pending"),
                row.get("reward_source", "srs_round"),
                row["created_at"],
            ),
        )

    def get_srs_reward(self, child_id: str, reward_id: str) -> dict[str, Any] | None:
        return _row_to_dict(
            self.conn.execute(
                "SELECT * FROM srs_rewards WHERE id = ? AND child_id = ?",
                (reward_id, child_id),
            ).fetchone()
        )

    def get_srs_reward_by_session(self, child_id: str, session_id: str) -> dict[str, Any] | None:
        return _row_to_dict(
            self.conn.execute(
                "SELECT * FROM srs_rewards WHERE child_id = ? AND session_id = ? ORDER BY created_at DESC LIMIT 1",
                (child_id, session_id),
            ).fetchone()
        )

    def get_oldest_ready_buffered_srs_reward(self, child_id: str) -> dict[str, Any] | None:
        return _row_to_dict(
            self.conn.execute(
                """
                SELECT * FROM srs_rewards
                WHERE child_id = ? AND session_id = '' AND status = 'ready' AND image_url != ''
                ORDER BY created_at ASC LIMIT 1
                """,
                (child_id,),
            ).fetchone()
        )

    def count_buffered_srs_rewards(self, child_id: str, *, ready_only: bool = False) -> int:
        if ready_only:
            row = self.conn.execute(
                """
                SELECT COUNT(*) AS cnt FROM srs_rewards
                WHERE child_id = ? AND session_id = '' AND status = 'ready' AND image_url != ''
                """,
                (child_id,),
            ).fetchone()
        else:
            row = self.conn.execute(
                """
                SELECT COUNT(*) AS cnt FROM srs_rewards
                WHERE child_id = ? AND session_id = '' AND status IN ('pending', 'ready')
                """,
                (child_id,),
            ).fetchone()
        return int(row["cnt"]) if row else 0

    def list_srs_rewards(
        self, child_id: str, *, claimed_ready_only: bool = False, limit: int = 24
    ) -> list[dict[str, Any]]:
        if claimed_ready_only:
            sql = """
                SELECT * FROM srs_rewards
                WHERE child_id = ? AND session_id != '' AND status = 'ready' AND image_url != ''
                ORDER BY created_at DESC LIMIT ?
            """
        else:
            sql = "SELECT * FROM srs_rewards WHERE child_id = ? ORDER BY created_at DESC LIMIT ?"
        return [dict(r) for r in self.conn.execute(sql, (child_id, int(limit))).fetchall()]

    def update_srs_reward(self, child_id: str, reward_id: str, fields: dict[str, Any]) -> None:
        if not fields:
            return
        cols = list(fields.keys())
        set_clause = ", ".join(f"{c} = ?" for c in cols)
        vals = [fields[c] for c in cols] + [reward_id, child_id]
        self.conn.execute(
            f"UPDATE srs_rewards SET {set_clause} WHERE id = ? AND child_id = ?",
            vals,
        )

    # --- SRS Sessions ---
    def upsert_srs_session(self, child_id: str, session_id: str, row: dict[str, Any]) -> None:
        self.conn.execute(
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
                session_id,
                child_id,
                row.get("plan_id"),
                row.get("completion_mode", "full"),
                int(row.get("cards_completed", 0)),
                int(row.get("stars_earned", 0)),
                int(row.get("solo_stars_earned", 0)),
                row.get("reward_id"),
                row["created_at"],
            ),
        )

    # --- UI Events ---
    def insert_ui_events_batch(self, child_id: str, rows: list[dict[str, Any]]) -> int:
        if not rows:
            return 0
        tuples = [
            (
                child_id,
                str(r.get("session_id", "")),
                str(r.get("mode", "together")),
                str(r.get("node_id", "")),
                str(r.get("screen", "")),
                str(r["event_type"]),
                str(r.get("target_id", "")),
                int(r.get("client_seq", 0)),
                int(r.get("client_ts_ms", 0)),
                r.get("duration_ms"),
                str(r.get("payload_json", "{}")),
                str(r["created_at"]),
            )
            for r in rows
        ]
        before = self.conn.total_changes
        self.conn.executemany(
            """
            INSERT OR IGNORE INTO ui_events (
                child_id, session_id, mode, node_id, screen, event_type,
                target_id, client_seq, client_ts_ms, duration_ms, payload_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            tuples,
        )
        return self.conn.total_changes - before

    def count_ui_events(self, child_id: str) -> int:
        row = self.conn.execute(
            "SELECT COUNT(*) AS cnt FROM ui_events WHERE child_id = ?",
            (child_id,),
        ).fetchone()
        return int(row["cnt"]) if row else 0

    # --- Learner Signals ---
    def count_learner_signals(self, child_id: str) -> int:
        row = self.conn.execute(
            "SELECT COUNT(*) AS cnt FROM learner_signals WHERE child_id = ?",
            (child_id,),
        ).fetchone()
        return int(row["cnt"]) if row else 0

    def list_learner_signals(self, child_id: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM learner_signals WHERE child_id = ? ORDER BY severity DESC, signal_key ASC",
            (child_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def get_learner_signal(self, child_id: str, signal_key: str) -> dict[str, Any] | None:
        return _row_to_dict(
            self.conn.execute(
                "SELECT * FROM learner_signals WHERE child_id = ? AND signal_key = ?",
                (child_id, signal_key),
            ).fetchone()
        )

    def insert_learner_signal(
        self, child_id: str, row: dict[str, Any], *, ignore_if_exists: bool = False
    ) -> None:
        verb = "INSERT OR IGNORE" if ignore_if_exists else "INSERT"
        self.conn.execute(
            f"""
            {verb} INTO learner_signals (
                child_id, signal_key, category, error_score, severity, evidence_count,
                solo_attempts, solo_correct, solo_non_hasty_attempts, solo_non_hasty_correct,
                readiness_state, last_evidence_source, contrast_pairs_json, evidence_words_json,
                notes, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                child_id,
                row["signal_key"],
                row["category"],
                float(row.get("error_score", 0.0)),
                float(row.get("severity", 0.0)),
                int(row.get("evidence_count", 0)),
                int(row.get("solo_attempts", 0)),
                int(row.get("solo_correct", 0)),
                int(row.get("solo_non_hasty_attempts", 0)),
                int(row.get("solo_non_hasty_correct", 0)),
                row.get("readiness_state", "needs_practice"),
                row.get("last_evidence_source", ""),
                row.get("contrast_pairs_json", "[]"),
                row.get("evidence_words_json", "[]"),
                row.get("notes", ""),
                row["updated_at"],
            ),
        )

    def update_learner_signal(
        self,
        child_id: str,
        signal_key: str,
        fields: dict[str, Any],
        *,
        increment_evidence: bool = False,
        keep_notes_if_empty: bool = False,
    ) -> None:
        assignments: list[str] = []
        vals: list[Any] = []
        for col, val in fields.items():
            if col == "notes" and keep_notes_if_empty:
                assignments.append("notes = CASE WHEN ? != '' THEN ? ELSE notes END")
                vals.extend([val, val])
            else:
                assignments.append(f"{col} = ?")
                vals.append(val)
        if increment_evidence:
            assignments.append("evidence_count = evidence_count + 1")
        if not assignments:
            return
        vals.extend([child_id, signal_key])
        self.conn.execute(
            f"UPDATE learner_signals SET {', '.join(assignments)} WHERE child_id = ? AND signal_key = ?",
            vals,
        )

    # --- Solo Playlists ---
    def insert_solo_playlist(self, child_id: str, row: dict[str, Any]) -> int:
        cur = self.conn.execute(
            """
            INSERT INTO solo_playlists (
                child_id, game_type, focus_signal, items_json, source_summary, status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                child_id,
                row["game_type"],
                row.get("focus_signal", ""),
                row.get("items_json", "[]"),
                row.get("source_summary", ""),
                row.get("status", "ready"),
                row["created_at"],
                row["updated_at"],
            ),
        )
        return int(cur.lastrowid)

    def get_latest_ready_solo_playlist(self, child_id: str, game_type: str) -> dict[str, Any] | None:
        return _row_to_dict(
            self.conn.execute(
                """
                SELECT * FROM solo_playlists
                WHERE child_id = ? AND game_type = ? AND status = 'ready'
                ORDER BY id DESC LIMIT 1
                """,
                (child_id, game_type),
            ).fetchone()
        )

    def supersede_ready_solo_playlists(self, child_id: str, game_type: str, now_iso: str) -> None:
        self.conn.execute(
            """
            UPDATE solo_playlists
            SET status = 'superseded', updated_at = ?
            WHERE child_id = ? AND game_type = ? AND status = 'ready'
            """,
            (now_iso, child_id, game_type),
        )

    # --- Solo Sessions ---
    def insert_solo_session(self, child_id: str, row: dict[str, Any]) -> None:
        self.conn.execute(
            """
            INSERT INTO solo_sessions (
                session_id, child_id, playlist_id, game_type, focus_signal,
                items_json, items_total, items_completed, correct_count, hasty_count,
                abandoned, solo_stars_earned, reward_id, status, started_at, completed_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                row["session_id"],
                child_id,
                row.get("playlist_id"),
                row["game_type"],
                row.get("focus_signal", ""),
                row.get("items_json", "[]"),
                int(row.get("items_total", 0)),
                int(row.get("items_completed", 0)),
                int(row.get("correct_count", 0)),
                int(row.get("hasty_count", 0)),
                int(row.get("abandoned", 0)),
                int(row.get("solo_stars_earned", 0)),
                row.get("reward_id"),
                row.get("status", "active"),
                row["started_at"],
                row.get("completed_at"),
            ),
        )

    def get_solo_session(self, child_id: str, session_id: str) -> dict[str, Any] | None:
        return _row_to_dict(
            self.conn.execute(
                "SELECT * FROM solo_sessions WHERE session_id = ? AND child_id = ?",
                (session_id, child_id),
            ).fetchone()
        )

    def update_solo_session(self, child_id: str, session_id: str, fields: dict[str, Any]) -> None:
        if not fields:
            return
        cols = list(fields.keys())
        set_clause = ", ".join(f"{c} = ?" for c in cols)
        vals = [fields[c] for c in cols] + [session_id, child_id]
        self.conn.execute(
            f"UPDATE solo_sessions SET {set_clause} WHERE session_id = ? AND child_id = ?",
            vals,
        )

    def count_non_abandoned_solo_sessions(self, child_id: str, game_type: str) -> int:
        row = self.conn.execute(
            "SELECT COUNT(*) AS cnt FROM solo_sessions WHERE child_id = ? AND game_type = ? AND abandoned = 0",
            (child_id, game_type),
        ).fetchone()
        return int(row["cnt"]) if row else 0

    # --- Reward Video Unlocks ---
    def list_reward_video_unlocks(self, child_id: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM reward_video_unlocks WHERE child_id = ? ORDER BY unlocked_at ASC, id ASC",
            (child_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def get_reward_video_unlock_by_session(self, child_id: str, session_id: str) -> dict[str, Any] | None:
        return _row_to_dict(
            self.conn.execute(
                """
                SELECT * FROM reward_video_unlocks
                WHERE child_id = ? AND session_id = ?
                ORDER BY id ASC LIMIT 1
                """,
                (child_id, session_id),
            ).fetchone()
        )

    def insert_reward_video_unlock(self, child_id: str, row: dict[str, Any]) -> int:
        cur = self.conn.execute(
            """
            INSERT INTO reward_video_unlocks (child_id, video_id, node_id, session_id, unlocked_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                child_id,
                row["video_id"],
                row.get("node_id", ""),
                row.get("session_id", ""),
                row["unlocked_at"],
            ),
        )
        return int(cur.lastrowid)

    # --- Reward Videos Catalog ---
    def list_reward_videos_catalog(
        self, *, status: str | None = None, statuses: tuple[str, ...] | None = None
    ) -> list[dict[str, Any]]:
        if status is not None:
            rows = self.conn.execute(
                """
                SELECT * FROM reward_videos_catalog
                WHERE status = ?
                ORDER BY created_at ASC, video_id ASC
                """,
                (status,),
            ).fetchall()
        elif statuses:
            placeholders = ", ".join("?" for _ in statuses)
            rows = self.conn.execute(
                f"""
                SELECT * FROM reward_videos_catalog
                WHERE status IN ({placeholders})
                ORDER BY created_at ASC, video_id ASC
                """,
                list(statuses),
            ).fetchall()
        else:
            rows = self.conn.execute(
                "SELECT * FROM reward_videos_catalog ORDER BY created_at ASC, video_id ASC"
            ).fetchall()
        return [dict(r) for r in rows]

    def get_reward_video_catalog_item(self, video_id: str) -> dict[str, Any] | None:
        return _row_to_dict(
            self.conn.execute(
                "SELECT * FROM reward_videos_catalog WHERE video_id = ?",
                (video_id,),
            ).fetchone()
        )

    def insert_reward_video_catalog_item(self, row: dict[str, Any]) -> None:
        self.conn.execute(
            """
            INSERT INTO reward_videos_catalog (
                video_id, title, subtitle, prompt, video_url, poster_url,
                source, status, child_id, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                row["video_id"],
                row["title"],
                row["subtitle"],
                row.get("prompt", ""),
                row["video_url"],
                row["poster_url"],
                row.get("source", "auto"),
                row.get("status", "pending"),
                row.get("child_id", ""),
                row["created_at"],
            ),
        )

    def update_reward_video_catalog_status(self, video_id: str, status: str) -> None:
        self.conn.execute(
            "UPDATE reward_videos_catalog SET status = ? WHERE video_id = ?",
            (status, video_id),
        )

    def fail_stale_pending_reward_videos(self, cutoff_iso: str) -> None:
        self.conn.execute(
            "UPDATE reward_videos_catalog SET status = 'failed' WHERE status = 'pending' AND created_at < ?",
            (cutoff_iso,),
        )

    # --- Placement Tests ---
    def insert_placement_session(self, child_id: str, row: dict[str, Any]) -> None:
        self.conn.execute(
            """
            INSERT INTO placement_sessions (
                session_id, child_id, status, current_level, target_turns, completed_turns,
                current_sentence, current_skill_focus, current_rationale, current_target_words_json,
                estimated_level, estimated_level_label, recommended_start_node, summary_text,
                skill_estimates_json, phonetic_notes_json, model_id, created_at, updated_at, completed_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                row["session_id"],
                child_id,
                row.get("status", "active"),
                int(row.get("current_level", 2)),
                int(row.get("target_turns", 6)),
                int(row.get("completed_turns", 0)),
                row.get("current_sentence", ""),
                row.get("current_skill_focus", ""),
                row.get("current_rationale", ""),
                row.get("current_target_words_json", "[]"),
                row.get("estimated_level"),
                row.get("estimated_level_label", ""),
                row.get("recommended_start_node", ""),
                row.get("summary_text", ""),
                row.get("skill_estimates_json", "{}"),
                row.get("phonetic_notes_json", "[]"),
                row.get("model_id", ""),
                row["created_at"],
                row.get("updated_at", row["created_at"]),
                row.get("completed_at"),
            ),
        )

    def get_placement_session(self, child_id: str, session_id: str) -> dict[str, Any] | None:
        return _row_to_dict(
            self.conn.execute(
                "SELECT * FROM placement_sessions WHERE child_id = ? AND session_id = ?",
                (child_id, session_id),
            ).fetchone()
        )

    def list_placement_sessions(self, child_id: str, limit: int = 10) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """
            SELECT * FROM placement_sessions
            WHERE child_id = ?
            ORDER BY created_at DESC, rowid DESC
            LIMIT ?
            """,
            (child_id, int(limit)),
        ).fetchall()
        return [dict(r) for r in rows]

    def update_placement_session(self, child_id: str, session_id: str, fields: dict[str, Any]) -> None:
        if not fields:
            return
        cols = list(fields.keys())
        set_clause = ", ".join(f"{c} = ?" for c in cols)
        vals = [fields[c] for c in cols] + [child_id, session_id]
        self.conn.execute(
            f"UPDATE placement_sessions SET {set_clause} WHERE child_id = ? AND session_id = ?",
            vals,
        )

    def insert_placement_turn(self, child_id: str, row: dict[str, Any]) -> int:
        cur = self.conn.execute(
            """
            INSERT INTO placement_turns (
                session_id, child_id, turn_index, sentence_text, level, skill_focus,
                target_words_json, generation_rationale, audio_clip_id, duration_ms,
                parent_rating, parent_note, transcript, accuracy, fluency,
                word_evaluations_json, accent_notes, evaluation_summary,
                difficulty_decision, next_level, next_skill_focus, model_id,
                used_fallback, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                row["session_id"],
                child_id,
                int(row.get("turn_index", 0)),
                row.get("sentence_text", ""),
                int(row.get("level", 2)),
                row.get("skill_focus", ""),
                row.get("target_words_json", "[]"),
                row.get("generation_rationale", ""),
                row.get("audio_clip_id"),
                int(row.get("duration_ms", 0)),
                row.get("parent_rating", ""),
                row.get("parent_note", ""),
                row.get("transcript", ""),
                row.get("accuracy"),
                row.get("fluency", ""),
                row.get("word_evaluations_json", "[]"),
                row.get("accent_notes", ""),
                row.get("evaluation_summary", ""),
                row.get("difficulty_decision", ""),
                row.get("next_level"),
                row.get("next_skill_focus", ""),
                row.get("model_id", ""),
                int(row.get("used_fallback", 0)),
                row["created_at"],
            ),
        )
        return int(cur.lastrowid)

    def list_placement_turns(self, child_id: str, session_id: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """
            SELECT * FROM placement_turns
            WHERE child_id = ? AND session_id = ?
            ORDER BY turn_index ASC, id ASC
            """,
            (child_id, session_id),
        ).fetchall()
        return [dict(r) for r in rows]


def as_store(conn_or_store: DataStore | sqlite3.Connection) -> DataStore:
    """Wrap a raw sqlite3.Connection in SqliteStore, or return an existing DataStore unchanged."""
    if isinstance(conn_or_store, DataStore):
        return conn_or_store
    return SqliteStore(conn_or_store)


@contextmanager
def store_session(db_path: Path | None = None) -> Iterator[DataStore]:
    """Context manager yielding the active DataStore (FirestoreStore or SqliteStore)."""
    if db_path is None and get_backend_mode() == "firestore":
        from backend.db_firestore import get_firestore_store

        yield get_firestore_store()
        return

    with db_session(db_path) as conn:
        yield SqliteStore(conn)


def ensure_store_ready(db_path: Path | None = None) -> None:
    """Initialize and seed whichever backend is currently active."""
    if db_path is None and get_backend_mode() == "firestore":
        from backend.db_firestore import ensure_firestore_seeded

        ensure_firestore_seeded()
        return
    init_db(db_path)
