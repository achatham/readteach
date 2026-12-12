"""SQLite WAL database schema, connection helpers, and Chapter 1 seed data."""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterator

from backend.curriculum import (
    SIGHT_WORDS,
    STARTER_CHARACTER_STICKERS,
    infer_word_skill_id,
    segment_word,
)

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

REPREAD_IRIS_SEED_PATH = PROJECT_ROOT / "data" / "repread_iris_seed.json"

SRS_SIGHT_WORDS: frozenset[str] = SIGHT_WORDS | frozenset({
    "a", "the", "to", "of", "was", "is", "has", "i",
    "blue", "one", "two", "three", "down", "find", "play", "away",
    "said", "come", "here", "where", "you", "she", "he", "we", "me",
    "go", "see", "for", "make", "look", "little", "funny", "yellow",
    "my", "by", "are", "have", "no", "so", "do", "be",
})

CH1_CORE_PHONICS_WORDS: tuple[str, ...] = (
    "ship", "shop", "fish", "wish", "rush", "dish",
    "chip", "chin", "chop",
    "cake", "cape", "tape",
    "big", "dig", "bed", "bad",
)

SANDBOX_SEED_CARDS: tuple[tuple[str, list[tuple[float, str, int]]], ...] = (
    # (word, [(days_ago, rating, rt_ms), ...])
    ("the", [(12.0, "got_it", 2100), (5.0, "got_it", 1700), (2.0, "got_it", 1400)]),
    ("a", [(12.0, "got_it", 1500), (5.0, "got_it", 1300)]),
    ("to", [(12.0, "helped", 4200), (5.0, "got_it", 2900)]),
    ("said", [(12.0, "tricky", 9800), (5.0, "tricky", 8400), (2.0, "helped", 6200)]),
    ("blue", [(12.0, "tricky", 7900), (5.0, "helped", 5400), (2.0, "tricky", 8100)]),
    ("one", [(12.0, "tricky", 8800), (5.0, "helped", 5100)]),
    ("is", [(12.0, "got_it", 2600), (5.0, "got_it", 2100)]),
    ("ship", [(12.0, "tricky", 9100), (5.0, "helped", 6100), (2.0, "tricky", 7500)]),
    ("fish", [(12.0, "helped", 6300), (2.0, "got_it", 4200)]),
    ("big", [(12.0, "got_it", 2800), (5.0, "got_it", 2300)]),
    ("dig", [(12.0, "helped", 4600), (5.0, "got_it", 3100)]),
    ("bed", [(12.0, "tricky", 7200), (5.0, "helped", 5800), (2.0, "tricky", 6900)]),
    ("cat", [(12.0, "got_it", 1900), (5.0, "got_it", 1600), (2.0, "got_it", 1500)]),
    ("pot", [(12.0, "got_it", 2200), (5.0, "got_it", 1900)]),
    ("cake", [(5.0, "helped", 6500), (2.0, "got_it", 4900)]),
    ("chip", [(5.0, "tricky", 8200), (2.0, "helped", 5900)]),
)


def classify_srs_word(word: str) -> tuple[str, str, list[str]]:
    """Return (card_type, skill_id, graphemes) for an SRS word."""
    clean = word.strip()
    lower = clean.lower()
    segments, is_seg_sight = segment_word(clean)
    graphemes = [str(seg["grapheme_id"]) for seg in segments]
    if lower in SRS_SIGHT_WORDS or is_seg_sight:
        return "sight", "sight", graphemes or [lower]
    skill_id = infer_word_skill_id(clean) or "cvc_bd"
    return "phonics", skill_id, graphemes or [lower]


def _map_repread_rating(rating: Any, result: str = "") -> str:
    """Map repread numeric rating (1..4) or result string to ReadQuest SRS rating."""
    try:
        r_int = int(rating)
        if r_int <= 1:
            return "tricky"
        if r_int == 2:
            return "helped"
        return "got_it"
    except (TypeError, ValueError):
        res = (result or "").strip().lower()
        if res == "again":
            return "tricky"
        if res == "hard":
            return "helped"
        return "got_it"


def _seed_srs_for_iris(conn: sqlite3.Connection, now_dt: datetime) -> bool:
    """Import Reader's repread snapshot + Chapter 1 core phonics words. Returns True if seed file used."""
    if not REPREAD_IRIS_SEED_PATH.is_file():
        return False

    try:
        payload = json.loads(REPREAD_IRIS_SEED_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False

    raw_cards = payload.get("cards") or []
    active_raw = [c for c in raw_cards if str(c.get("review_state") or "") != "Inactive"]

    # Deduplicate by word.lower(), keeping the entry with more reviews (tie-breaker: more recent review)
    deduped: dict[str, dict] = {}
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
        raw_reviews = list(card.get("reviews") or [])
        # Sort oldest -> newest (largest days_ago first)
        raw_reviews.sort(key=lambda r: float(r.get("days_ago", 0.0)), reverse=True)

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
        if due_days is not None:
            due_at = (now_dt + timedelta(days=float(due_days))).isoformat()
        else:
            due_at = now_iso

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
        source_tag = f"repread:{category}"

        conn.execute(
            """
            INSERT OR IGNORE INTO srs_cards (
                child_id, card_id, word, card_type, skill_id, graphemes_json, source_tag,
                scaffold_level, stability_days, ease, difficulty, streak, lapse_count,
                total_reviews, last_rating, last_reviewed_at, due_at, active, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
            """,
            (
                "reader",
                card_id,
                word,
                card_type,
                skill_id,
                json.dumps(graphemes),
                source_tag,
                scaffold_level,
                stability_days,
                ease,
                difficulty,
                streak,
                lapse_count,
                total_reviews,
                last_rating,
                last_reviewed_at,
                due_at,
                created_at,
            ),
        )
        for rev_iso, m_rating, rt_ms in mapped_reviews:
            conn.execute(
                """
                INSERT INTO srs_reviews (
                    child_id, plan_id, session_id, card_id, word, rating, source,
                    scaffold_level, rt_ms, used_slider, used_audio_hint,
                    child_actually_said, phonetic_note, audio_clip_id, created_at
                ) VALUES (?, NULL, 'repread_import', ?, ?, ?, 'repread_import', ?, ?, 0, 0, '', '', NULL, ?)
                """,
                ("reader", card_id, word, m_rating, scaffold_level, rt_ms, rev_iso),
            )
        seeded_words.add(key)

    # Merge in ReadQuest Chapter 1 core phonics words if not already present
    for word in CH1_CORE_PHONICS_WORDS:
        key = word.lower()
        if key in seeded_words:
            continue
        card_type, skill_id, graphemes = classify_srs_word(word)
        scaffold_level = 1 if skill_id == "cvc_bd" else 3
        conn.execute(
            """
            INSERT OR IGNORE INTO srs_cards (
                child_id, card_id, word, card_type, skill_id, graphemes_json, source_tag,
                scaffold_level, stability_days, ease, difficulty, streak, lapse_count,
                total_reviews, last_rating, last_reviewed_at, due_at, active, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, 'readquest_ch1', ?, 1.0, 2.0, 5.0, 0, 0, 0, '', NULL, ?, 1, ?)
            """,
            (
                "reader",
                f"card_{key}",
                word,
                card_type,
                skill_id,
                json.dumps(graphemes),
                scaffold_level,
                now_iso,
                now_iso,
            ),
        )
        seeded_words.add(key)

    return True


def _seed_srs_sample_deck(conn: sqlite3.Connection, child_id: str, now_dt: datetime) -> None:
    """Seed 16 representative sight + phonics cards with realistic review history."""
    for word, history in SANDBOX_SEED_CARDS:
        key = word.lower()
        card_id = f"card_{key}"
        card_type, skill_id, graphemes = classify_srs_word(word)

        # Replay stability/ease/streak/lapses through sample history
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

        if last_rev_iso:
            last_dt = datetime.fromisoformat(last_rev_iso)
            due_iso = (last_dt + timedelta(days=stability)).isoformat()
        else:
            due_iso = now_dt.isoformat()

        difficulty = round(max(2.0, min(9.5, 5.0 + lapses * 1.4 - streak * 0.6)), 2)
        scaffold_level = 0 if card_type == "sight" else (3 if lapses > 0 else (1 if streak >= 2 else 2))

        conn.execute(
            """
            INSERT OR IGNORE INTO srs_cards (
                child_id, card_id, word, card_type, skill_id, graphemes_json, source_tag,
                scaffold_level, stability_days, ease, difficulty, streak, lapse_count,
                total_reviews, last_rating, last_reviewed_at, due_at, active, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, 'sandbox_seed', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
            """,
            (
                child_id,
                card_id,
                word,
                card_type,
                skill_id,
                json.dumps(graphemes),
                scaffold_level,
                round(stability, 3),
                round(ease, 2),
                difficulty,
                streak,
                lapses,
                len(sorted_hist),
                last_rating,
                last_rev_iso,
                due_iso,
                created_iso,
            ),
        )
        for d_ago, rating, rt_ms in sorted_hist:
            rev_iso = (now_dt - timedelta(days=d_ago)).isoformat()
            conn.execute(
                """
                INSERT INTO srs_reviews (
                    child_id, plan_id, session_id, card_id, word, rating, source,
                    scaffold_level, rt_ms, used_slider, used_audio_hint,
                    child_actually_said, phonetic_note, audio_clip_id, created_at
                ) VALUES (?, NULL, 'sandbox_seed', ?, ?, ?, 'card_adult', ?, ?, 0, 0, '', '', NULL, ?)
                """,
                (child_id, card_id, word, rating, scaffold_level, rt_ms, rev_iso),
            )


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

CREATE TABLE IF NOT EXISTS srs_cards (
    child_id TEXT NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    card_id TEXT NOT NULL,
    word TEXT NOT NULL,
    card_type TEXT NOT NULL,
    skill_id TEXT NOT NULL,
    graphemes_json TEXT NOT NULL DEFAULT '[]',
    source_tag TEXT NOT NULL DEFAULT '',
    scaffold_level INTEGER NOT NULL DEFAULT 3,
    stability_days REAL NOT NULL DEFAULT 1.0,
    ease REAL NOT NULL DEFAULT 2.0,
    difficulty REAL NOT NULL DEFAULT 5.0,
    streak INTEGER NOT NULL DEFAULT 0,
    lapse_count INTEGER NOT NULL DEFAULT 0,
    total_reviews INTEGER NOT NULL DEFAULT 0,
    last_rating TEXT NOT NULL DEFAULT '',
    last_reviewed_at TEXT,
    due_at TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    PRIMARY KEY (child_id, card_id)
);

CREATE TABLE IF NOT EXISTS srs_reviews (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    child_id TEXT NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    plan_id INTEGER,
    session_id TEXT NOT NULL DEFAULT '',
    card_id TEXT NOT NULL,
    word TEXT NOT NULL,
    rating TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'card_adult',
    scaffold_level INTEGER NOT NULL DEFAULT 3,
    rt_ms INTEGER,
    used_slider INTEGER NOT NULL DEFAULT 0,
    used_audio_hint INTEGER NOT NULL DEFAULT 0,
    child_actually_said TEXT NOT NULL DEFAULT '',
    phonetic_note TEXT NOT NULL DEFAULT '',
    audio_clip_id TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS srs_plans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    child_id TEXT NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    model_id TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'ready',
    diagnosis_summary TEXT NOT NULL,
    parent_tip TEXT NOT NULL DEFAULT '',
    pattern_clusters_json TEXT NOT NULL DEFAULT '[]',
    deck_json TEXT NOT NULL DEFAULT '[]',
    raw_response TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS srs_rewards (
    id TEXT PRIMARY KEY,
    child_id TEXT NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    session_id TEXT NOT NULL DEFAULT '',
    prompt TEXT NOT NULL DEFAULT '',
    caption TEXT NOT NULL DEFAULT '',
    words_json TEXT NOT NULL DEFAULT '[]',
    image_url TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_trials_child_created ON trials(child_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_trials_session ON trials(child_id, session_id, skill_id);
CREATE INDEX IF NOT EXISTS idx_clips_child_created ON audio_clips(child_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_showtime_child ON showtime_pages(child_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_srs_cards_child_active_due ON srs_cards(child_id, active, due_at);
CREATE INDEX IF NOT EXISTS idx_srs_reviews_child_created ON srs_reviews(child_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_srs_reviews_child_card ON srs_reviews(child_id, card_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_srs_plans_child_status ON srs_plans(child_id, status, id DESC);
CREATE INDEX IF NOT EXISTS idx_srs_rewards_child_created ON srs_rewards(child_id, created_at DESC);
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
        now_dt = datetime.now(timezone.utc)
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

            # Idempotently seed SRS cards & reviews ONLY when a profile has 0 srs_cards rows
            srs_cnt = int(
                conn.execute(
                    "SELECT COUNT(*) AS cnt FROM srs_cards WHERE child_id = ?",
                    (pid,),
                ).fetchone()["cnt"]
            )
            if srs_cnt == 0:
                if pid == "reader":
                    if not _seed_srs_for_iris(conn, now_dt):
                        _seed_srs_sample_deck(conn, pid, now_dt)
                else:
                    _seed_srs_sample_deck(conn, pid, now_dt)

    return resolved


def ensure_seeded_profile(conn: sqlite3.Connection, child_id: str) -> sqlite3.Row | None:
    """Fetch a profile row by ID, returning None if absent."""
    return conn.execute("SELECT * FROM profiles WHERE id = ?", (child_id,)).fetchone()
