"""SQLite WAL database schema, connection helpers, and Chapter 1 seed data."""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from backend.curriculum import STARTER_CHARACTER_STICKERS

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = PROJECT_ROOT / "data" / "readteach.db"
DEFAULT_CLIPS_DIR = PROJECT_ROOT / "data" / "clips"
DEFAULT_MEDIA_DIR = PROJECT_ROOT / "data" / "media"

INITIAL_SKILLS: list[tuple[str, float, int]] = [
    ("cvc_bd", 0.82, 0),
    ("sh", 0.15, 3),
    ("a_e", 0.65, 3),
    ("ch", 0.10, 3),
]

ORDERED_NODE_IDS: list[str] = [
    "u1_l1",
    "u1_l2",
    "u1_l3",
    "u1_show",
    "u2_l1",
    "u2_l2",
    "u2_l3",
    "u2_show",
    "u3_l1",
    "u3_l2",
    "u3_l3",
    "u3_show",
]

BOOK_IDS: list[str] = ["book_u1", "book_u2", "book_u3"]

SEED_PROFILES: list[tuple[str, str, str]] = [
    ("reader", "Reader", "pam"),
    ("sandbox", "Test Sandbox", "gus"),
]


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format with microsecond precision."""
    return datetime.now(timezone.utc).isoformat()


def get_db_path() -> Path:
    """Resolve the active SQLite database path (env override or default)."""
    raw = os.environ.get("READTEACH_DB_PATH")
    if raw:
        return Path(raw)
    return DEFAULT_DB_PATH


def get_clips_dir() -> Path:
    """Resolve the directory used for recorded audio clips."""
    raw = os.environ.get("READTEACH_CLIPS_DIR")
    if raw:
        return Path(raw)
    return DEFAULT_CLIPS_DIR


def get_media_dir() -> Path:
    """Resolve the static media root directory."""
    raw = os.environ.get("READTEACH_MEDIA_DIR")
    if raw:
        return Path(raw)
    return DEFAULT_MEDIA_DIR


def get_connection(db_path: Path | None = None) -> sqlite3.Connection:
    """Open a SQLite connection configured with WAL mode and foreign keys."""
    target = db_path or get_db_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target), timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    return conn


@contextmanager
def db_session(db_path: Path | None = None) -> Iterator[sqlite3.Connection]:
    """Context manager yielding a committed/rolled-back SQLite connection."""
    conn = get_connection(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS profiles (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    avatar_id TEXT NOT NULL,
    equipped_props TEXT NOT NULL DEFAULT '[]',
    stars INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS skill_state (
    child_id TEXT NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    skill_id TEXT NOT NULL,
    mastery_score REAL NOT NULL,
    scaffold_level INTEGER NOT NULL,
    streak INTEGER NOT NULL DEFAULT 0,
    total_trials INTEGER NOT NULL DEFAULT 0,
    correct_trials INTEGER NOT NULL DEFAULT 0,
    extra_rep_weight REAL NOT NULL DEFAULT 1.0,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (child_id, skill_id)
);

CREATE TABLE IF NOT EXISTS node_progress (
    child_id TEXT NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    node_id TEXT NOT NULL,
    status TEXT NOT NULL,
    stars INTEGER NOT NULL DEFAULT 0,
    intro_watched INTEGER NOT NULL DEFAULT 0,
    completed_at TEXT,
    PRIMARY KEY (child_id, node_id)
);

CREATE TABLE IF NOT EXISTS lesson_sessions (
    session_id TEXT PRIMARY KEY,
    child_id TEXT NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    node_id TEXT NOT NULL,
    skill_id TEXT NOT NULL,
    started_at TEXT NOT NULL,
    completed_at TEXT,
    items_json TEXT NOT NULL DEFAULT '[]'
);

CREATE TABLE IF NOT EXISTS trials (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    child_id TEXT NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    session_id TEXT NOT NULL,
    node_id TEXT NOT NULL,
    skill_id TEXT NOT NULL,
    activity_type TEXT NOT NULL,
    target_word TEXT NOT NULL,
    prompt_text TEXT NOT NULL DEFAULT '',
    scaffold_level INTEGER NOT NULL,
    response_json TEXT NOT NULL DEFAULT '{}',
    correct INTEGER NOT NULL,
    rt_ms INTEGER,
    first_tap_ms INTEGER,
    hasty_tap INTEGER NOT NULL DEFAULT 0,
    distractor_chosen TEXT,
    confusion_tag TEXT,
    audio_clip_id TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS showtime_pages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    child_id TEXT NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    session_id TEXT NOT NULL,
    book_id TEXT NOT NULL,
    page_num INTEGER NOT NULL,
    page_text TEXT NOT NULL,
    adult_rating TEXT NOT NULL,
    missed_words_json TEXT NOT NULL DEFAULT '[]',
    audio_clip_id TEXT,
    human_transcript TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audio_clips (
    id TEXT PRIMARY KEY,
    child_id TEXT NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    session_id TEXT NOT NULL DEFAULT '',
    node_id TEXT NOT NULL DEFAULT '',
    context_type TEXT NOT NULL,
    expected_text TEXT NOT NULL DEFAULT '',
    file_path TEXT NOT NULL,
    playback_url TEXT NOT NULL,
    mime_type TEXT NOT NULL DEFAULT 'audio/webm',
    duration_ms INTEGER NOT NULL DEFAULT 0,
    human_label_text TEXT NOT NULL DEFAULT '',
    adult_verdict TEXT NOT NULL DEFAULT '',
    auto_transcript TEXT NOT NULL DEFAULT '',
    transcript_status TEXT NOT NULL DEFAULT '',
    transcript_model TEXT NOT NULL DEFAULT '',
    judged INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS rewards (
    id TEXT PRIMARY KEY,
    child_id TEXT NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    node_id TEXT NOT NULL DEFAULT '',
    reward_type TEXT NOT NULL,
    item_id TEXT NOT NULL,
    name TEXT NOT NULL,
    image_url TEXT NOT NULL,
    placed_x REAL,
    placed_y REAL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS book_unlocks (
    child_id TEXT NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    book_id TEXT NOT NULL,
    unlocked INTEGER NOT NULL DEFAULT 0,
    unlocked_at TEXT,
    PRIMARY KEY (child_id, book_id)
);

CREATE TABLE IF NOT EXISTS llm_judgments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    child_id TEXT NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    model_id TEXT NOT NULL,
    summary_text TEXT NOT NULL,
    skill_adjustments_json TEXT NOT NULL,
    recommended_words_json TEXT NOT NULL,
    raw_response TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS session_scaffold_fades (
    child_id TEXT NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    session_id TEXT NOT NULL,
    skill_id TEXT NOT NULL,
    fade_count INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (child_id, session_id, skill_id)
);

CREATE INDEX IF NOT EXISTS idx_trials_child_created ON trials(child_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_trials_session ON trials(child_id, session_id, skill_id);
CREATE INDEX IF NOT EXISTS idx_clips_child_created ON audio_clips(child_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_showtime_child ON showtime_pages(child_id, created_at DESC);
"""


def init_db(db_path: Path | None = None) -> Path:
    """Create schema tables if missing and idempotently seed Reader & Sandbox profiles."""
    resolved = db_path or get_db_path()
    now = utc_now_iso()

    with db_session(resolved) as conn:
        conn.executescript(SCHEMA_SQL)

        # Idempotent schema migrations for existing DBs
        clip_cols = {
            r["name"] for r in conn.execute("PRAGMA table_info(audio_clips)").fetchall()
        }
        for col_name, col_def in (
            ("auto_transcript", "TEXT NOT NULL DEFAULT ''"),
            ("transcript_status", "TEXT NOT NULL DEFAULT ''"),
            ("transcript_model", "TEXT NOT NULL DEFAULT ''"),
        ):
            if col_name not in clip_cols:
                conn.execute(f"ALTER TABLE audio_clips ADD COLUMN {col_name} {col_def}")

        for profile_id, name, avatar_id in SEED_PROFILES:
            conn.execute(
                """
                INSERT OR IGNORE INTO profiles (id, name, avatar_id, equipped_props, stars, created_at)
                VALUES (?, ?, ?, ?, 0, ?)
                """,
                (profile_id, name, avatar_id, json.dumps([]), now),
            )

            for skill_id, mastery_score, scaffold_level in INITIAL_SKILLS:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO skill_state (
                        child_id, skill_id, mastery_score, scaffold_level,
                        streak, total_trials, correct_trials, extra_rep_weight, updated_at
                    ) VALUES (?, ?, ?, ?, 0, 0, 0, 1.0, ?)
                    """,
                    (profile_id, skill_id, mastery_score, scaffold_level, now),
                )

            for idx, node_id in enumerate(ORDERED_NODE_IDS):
                status = "unlocked" if idx == 0 else "locked"
                conn.execute(
                    """
                    INSERT OR IGNORE INTO node_progress (
                        child_id, node_id, status, stars, intro_watched, completed_at
                    ) VALUES (?, ?, ?, 0, 0, NULL)
                    """,
                    (profile_id, node_id, status),
                )

            for book_id in BOOK_IDS:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO book_unlocks (child_id, book_id, unlocked, unlocked_at)
                    VALUES (?, ?, 0, NULL)
                    """,
                    (profile_id, book_id),
                )

        # Idempotently seed/backfill starter character friends in Sticker Castle for all profiles
        profile_ids = [r["id"] for r in conn.execute("SELECT id FROM profiles").fetchall()]
        for pid in profile_ids:
            for item_id, name, px, py in STARTER_CHARACTER_STICKERS:
                conn.execute(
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
                        name,
                        f"/api/media/art/stickers/{item_id}.png",
                        px,
                        py,
                        now,
                    ),
                )

    return resolved


def ensure_seeded_profile(conn: sqlite3.Connection, child_id: str) -> sqlite3.Row | None:
    """Fetch a profile row by ID, returning None if absent."""
    return conn.execute("SELECT * FROM profiles WHERE id = ?", (child_id,)).fetchone()
