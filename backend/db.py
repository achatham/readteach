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
    ("th", 0.10, 3),
    ("i_e", 0.10, 3),
    ("o_e", 0.10, 3),
    ("ck_floss", 0.10, 3),
    ("wh_ng", 0.10, 3),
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
    "u4_l1",
    "u4_l2",
    "u4_l3",
    "u4_show",
    "u5_l1",
    "u5_l2",
    "u5_l3",
    "u5_show",
    "u6_l1",
    "u6_l2",
    "u6_l3",
    "u6_show",
    "u7_l1",
    "u7_l2",
    "u7_l3",
    "u7_show",
    "u8_l1",
    "u8_l2",
    "u8_l3",
    "u8_show",
]

BOOK_IDS: list[str] = [
    "book_u1",
    "book_u2",
    "book_u3",
    "book_u4",
    "book_u5",
    "book_u6",
    "book_u7",
    "book_u8",
]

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
    solo_stars INTEGER NOT NULL DEFAULT 0,
    age_years REAL,
    accent TEXT NOT NULL DEFAULT '',
    pronouns TEXT NOT NULL DEFAULT '',
    interests TEXT NOT NULL DEFAULT '',
    placement_status TEXT NOT NULL DEFAULT 'not_started',
    placement_level TEXT NOT NULL DEFAULT '',
    placement_summary TEXT NOT NULL DEFAULT '',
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

CREATE TABLE IF NOT EXISTS session_snapshots (
    id TEXT PRIMARY KEY,
    child_id TEXT NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    session_id TEXT NOT NULL DEFAULT '',
    node_id TEXT NOT NULL DEFAULT '',
    context_type TEXT NOT NULL DEFAULT 'reading_session',
    label TEXT NOT NULL DEFAULT '',
    offset_ms INTEGER NOT NULL DEFAULT 0,
    chunk_index INTEGER NOT NULL DEFAULT 0,
    file_path TEXT NOT NULL,
    image_url TEXT NOT NULL,
    mime_type TEXT NOT NULL DEFAULT 'image/webp',
    width INTEGER NOT NULL DEFAULT 0,
    height INTEGER NOT NULL DEFAULT 0,
    byte_size INTEGER NOT NULL DEFAULT 0,
    client_snapshot_key TEXT NOT NULL DEFAULT '',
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
    reward_source TEXT NOT NULL DEFAULT 'srs_round',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ui_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    child_id TEXT NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    session_id TEXT NOT NULL DEFAULT '',
    mode TEXT NOT NULL DEFAULT 'together',
    node_id TEXT NOT NULL DEFAULT '',
    screen TEXT NOT NULL DEFAULT '',
    event_type TEXT NOT NULL,
    target_id TEXT NOT NULL DEFAULT '',
    client_seq INTEGER NOT NULL DEFAULT 0,
    client_ts_ms INTEGER NOT NULL DEFAULT 0,
    duration_ms INTEGER,
    payload_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    UNIQUE(child_id, session_id, client_seq)
);

CREATE TABLE IF NOT EXISTS learner_signals (
    child_id TEXT NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    signal_key TEXT NOT NULL,
    category TEXT NOT NULL,
    error_score REAL NOT NULL DEFAULT 0.0,
    severity REAL NOT NULL DEFAULT 0.0,
    evidence_count INTEGER NOT NULL DEFAULT 0,
    solo_attempts INTEGER NOT NULL DEFAULT 0,
    solo_correct INTEGER NOT NULL DEFAULT 0,
    solo_non_hasty_attempts INTEGER NOT NULL DEFAULT 0,
    solo_non_hasty_correct INTEGER NOT NULL DEFAULT 0,
    readiness_state TEXT NOT NULL DEFAULT 'needs_practice',
    last_evidence_source TEXT NOT NULL DEFAULT '',
    contrast_pairs_json TEXT NOT NULL DEFAULT '[]',
    evidence_words_json TEXT NOT NULL DEFAULT '[]',
    notes TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL,
    PRIMARY KEY (child_id, signal_key)
);

CREATE TABLE IF NOT EXISTS solo_playlists (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    child_id TEXT NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    game_type TEXT NOT NULL,
    focus_signal TEXT NOT NULL DEFAULT '',
    items_json TEXT NOT NULL DEFAULT '[]',
    source_summary TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'ready',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS solo_sessions (
    session_id TEXT PRIMARY KEY,
    child_id TEXT NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    playlist_id INTEGER,
    game_type TEXT NOT NULL,
    focus_signal TEXT NOT NULL DEFAULT '',
    items_json TEXT NOT NULL DEFAULT '[]',
    items_total INTEGER NOT NULL DEFAULT 0,
    items_completed INTEGER NOT NULL DEFAULT 0,
    correct_count INTEGER NOT NULL DEFAULT 0,
    hasty_count INTEGER NOT NULL DEFAULT 0,
    abandoned INTEGER NOT NULL DEFAULT 0,
    solo_stars_earned INTEGER NOT NULL DEFAULT 0,
    reward_id TEXT,
    status TEXT NOT NULL DEFAULT 'active',
    started_at TEXT NOT NULL,
    completed_at TEXT
);

CREATE TABLE IF NOT EXISTS srs_sessions (
    session_id TEXT PRIMARY KEY,
    child_id TEXT NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    plan_id INTEGER,
    completion_mode TEXT NOT NULL DEFAULT 'full',
    cards_completed INTEGER NOT NULL DEFAULT 0,
    stars_earned INTEGER NOT NULL DEFAULT 0,
    solo_stars_earned INTEGER NOT NULL DEFAULT 0,
    reward_id TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS reward_video_unlocks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    child_id TEXT NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    video_id TEXT NOT NULL,
    node_id TEXT NOT NULL DEFAULT '',
    session_id TEXT NOT NULL DEFAULT '',
    unlocked_at TEXT NOT NULL,
    UNIQUE(child_id, video_id)
);

CREATE TABLE IF NOT EXISTS reward_videos_catalog (
    video_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    subtitle TEXT NOT NULL,
    prompt TEXT NOT NULL DEFAULT '',
    video_url TEXT NOT NULL,
    poster_url TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'auto',
    status TEXT NOT NULL DEFAULT 'ready',
    child_id TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS placement_sessions (
    session_id TEXT PRIMARY KEY,
    child_id TEXT NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'active',
    current_level INTEGER NOT NULL DEFAULT 2,
    target_turns INTEGER NOT NULL DEFAULT 6,
    completed_turns INTEGER NOT NULL DEFAULT 0,
    current_sentence TEXT NOT NULL DEFAULT '',
    current_skill_focus TEXT NOT NULL DEFAULT '',
    current_rationale TEXT NOT NULL DEFAULT '',
    current_target_words_json TEXT NOT NULL DEFAULT '[]',
    estimated_level INTEGER,
    estimated_level_label TEXT NOT NULL DEFAULT '',
    recommended_start_node TEXT NOT NULL DEFAULT '',
    summary_text TEXT NOT NULL DEFAULT '',
    skill_estimates_json TEXT NOT NULL DEFAULT '{}',
    phonetic_notes_json TEXT NOT NULL DEFAULT '[]',
    model_id TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    completed_at TEXT
);

CREATE TABLE IF NOT EXISTS placement_turns (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL REFERENCES placement_sessions(session_id) ON DELETE CASCADE,
    child_id TEXT NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    turn_index INTEGER NOT NULL,
    sentence_text TEXT NOT NULL,
    level INTEGER NOT NULL,
    skill_focus TEXT NOT NULL,
    target_words_json TEXT NOT NULL DEFAULT '[]',
    generation_rationale TEXT NOT NULL DEFAULT '',
    audio_clip_id TEXT,
    duration_ms INTEGER NOT NULL DEFAULT 0,
    parent_rating TEXT NOT NULL DEFAULT '',
    parent_note TEXT NOT NULL DEFAULT '',
    transcript TEXT NOT NULL DEFAULT '',
    accuracy REAL,
    fluency TEXT NOT NULL DEFAULT '',
    word_evaluations_json TEXT NOT NULL DEFAULT '[]',
    accent_notes TEXT NOT NULL DEFAULT '',
    evaluation_summary TEXT NOT NULL DEFAULT '',
    difficulty_decision TEXT NOT NULL DEFAULT '',
    next_level INTEGER,
    next_skill_focus TEXT NOT NULL DEFAULT '',
    model_id TEXT NOT NULL DEFAULT '',
    used_fallback INTEGER NOT NULL DEFAULT 0,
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
CREATE INDEX IF NOT EXISTS idx_reward_video_unlocks_child ON reward_video_unlocks(child_id, unlocked_at ASC);
CREATE INDEX IF NOT EXISTS idx_reward_videos_catalog_status ON reward_videos_catalog(status, created_at ASC);
CREATE INDEX IF NOT EXISTS idx_placement_sessions_child ON placement_sessions(child_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_placement_turns_session ON placement_turns(session_id, turn_index ASC);
"""

_MIGRATION_COLUMNS: dict[str, tuple[tuple[str, str], ...]] = {
    "profiles": (
        ("solo_stars", "INTEGER NOT NULL DEFAULT 0"),
        ("age_years", "REAL"),
        ("accent", "TEXT NOT NULL DEFAULT ''"),
        ("pronouns", "TEXT NOT NULL DEFAULT ''"),
        ("interests", "TEXT NOT NULL DEFAULT ''"),
        ("placement_status", "TEXT NOT NULL DEFAULT 'not_started'"),
        ("placement_level", "TEXT NOT NULL DEFAULT ''"),
        ("placement_summary", "TEXT NOT NULL DEFAULT ''"),
    ),
    "node_progress": (
        ("resume_index", "INTEGER NOT NULL DEFAULT 0"),
        ("resume_state_json", "TEXT NOT NULL DEFAULT '{}'"),
    ),
    "lesson_sessions": (
        ("status", "TEXT NOT NULL DEFAULT 'active'"),
        ("ended_at", "TEXT"),
        ("completion_mode", "TEXT NOT NULL DEFAULT ''"),
        ("resume_index", "INTEGER NOT NULL DEFAULT 0"),
        ("items_completed", "INTEGER NOT NULL DEFAULT 0"),
        ("items_total", "INTEGER NOT NULL DEFAULT 0"),
        ("parent_note", "TEXT NOT NULL DEFAULT ''"),
    ),
    "trials": (
        ("mode", "TEXT NOT NULL DEFAULT 'together'"),
        ("solo_game_type", "TEXT NOT NULL DEFAULT ''"),
        ("signal_key", "TEXT NOT NULL DEFAULT ''"),
    ),
    "showtime_pages": (
        ("turn_role", "TEXT NOT NULL DEFAULT 'child'"),
        ("skipped", "INTEGER NOT NULL DEFAULT 0"),
    ),
    "audio_clips": (
        ("auto_transcript", "TEXT NOT NULL DEFAULT ''"),
        ("transcript_status", "TEXT NOT NULL DEFAULT ''"),
        ("transcript_model", "TEXT NOT NULL DEFAULT ''"),
        ("chunk_index", "INTEGER NOT NULL DEFAULT 0"),
        ("is_final", "INTEGER NOT NULL DEFAULT 1"),
        ("segment_start_ms", "INTEGER NOT NULL DEFAULT 0"),
        ("segment_end_ms", "INTEGER NOT NULL DEFAULT 0"),
        ("mode", "TEXT NOT NULL DEFAULT 'together'"),
        ("client_clip_key", "TEXT NOT NULL DEFAULT ''"),
    ),
    "llm_judgments": (
        ("phonetic_signals_json", "TEXT NOT NULL DEFAULT '[]'"),
        ("word_observations_json", "TEXT NOT NULL DEFAULT '[]'"),
        ("ready_to_advance", "INTEGER"),
        ("mastery_rationale", "TEXT NOT NULL DEFAULT ''"),
    ),
    "srs_rewards": (
        ("reward_source", "TEXT NOT NULL DEFAULT 'srs_round'"),
    ),
    "srs_reviews": (
        ("mode", "TEXT NOT NULL DEFAULT 'card_adult'"),
    ),
}

_POST_MIGRATION_INDEXES: tuple[str, ...] = (
    "CREATE INDEX IF NOT EXISTS idx_trials_child_mode ON trials(child_id, mode, created_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_clips_session_chunk ON audio_clips(child_id, session_id, chunk_index ASC)",
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_clips_dedup_key ON audio_clips(child_id, client_clip_key) WHERE client_clip_key != ''",
    "CREATE INDEX IF NOT EXISTS idx_snapshots_session_offset ON session_snapshots(child_id, session_id, chunk_index ASC, offset_ms ASC)",
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_snapshots_dedup_key ON session_snapshots(child_id, client_snapshot_key) WHERE client_snapshot_key != ''",
    "CREATE INDEX IF NOT EXISTS idx_ui_events_child_session ON ui_events(child_id, session_id, client_seq)",
    "CREATE INDEX IF NOT EXISTS idx_ui_events_child_created ON ui_events(child_id, created_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_learner_signals_child_sev ON learner_signals(child_id, severity DESC)",
    "CREATE INDEX IF NOT EXISTS idx_solo_playlists_child_game ON solo_playlists(child_id, game_type, id DESC)",
    "CREATE INDEX IF NOT EXISTS idx_solo_sessions_child_started ON solo_sessions(child_id, started_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_srs_sessions_child_created ON srs_sessions(child_id, created_at DESC)",
)


def _ensure_columns(conn: sqlite3.Connection) -> None:
    """Idempotently add new columns to existing SQLite tables."""
    for table_name, cols in _MIGRATION_COLUMNS.items():
        existing = {
            r["name"] for r in conn.execute(f"PRAGMA table_info({table_name})").fetchall()
        }
        for col_name, col_def in cols:
            if col_name not in existing:
                conn.execute(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_def}")


def _ensure_indexes(conn: sqlite3.Connection) -> None:
    """Create indexes that depend on migrated columns."""
    for stmt in _POST_MIGRATION_INDEXES:
        conn.execute(stmt)


def seed_initial_signals_for_iris(conn: sqlite3.Connection) -> int:
    """Seed Reader's baseline empirical phonetic & sight-leech signals ONLY if she has 0 signals."""
    existing_cnt = int(
        conn.execute(
            "SELECT COUNT(*) AS cnt FROM learner_signals WHERE child_id = 'reader'"
        ).fetchone()["cnt"]
    )
    if existing_cnt > 0:
        return 0

    now = utc_now_iso()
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

    inserted = 0
    for sig_key, cat, sev, ev_words, contrast_pairs, notes in baseline_signals:
        conn.execute(
            """
            INSERT OR IGNORE INTO learner_signals (
                child_id, signal_key, category, error_score, severity, evidence_count,
                solo_attempts, solo_correct, solo_non_hasty_attempts, solo_non_hasty_correct,
                readiness_state, last_evidence_source, contrast_pairs_json, evidence_words_json,
                notes, updated_at
            ) VALUES ('reader', ?, ?, ?, ?, 1, 0, 0, 0, 0, 'needs_practice', 'empirical_seed', ?, ?, ?, ?)
            """,
            (
                sig_key,
                cat,
                round(sev * 2.0, 3),
                sev,
                json.dumps(contrast_pairs),
                json.dumps(ev_words),
                notes,
                now,
            ),
        )
        inserted += 1

    # Add top Pre-K sight leeches from Reader's SRS cards (lapse_count >= 2)
    leech_rows = conn.execute(
        """
        SELECT word, lapse_count FROM srs_cards
        WHERE child_id = 'reader' AND active = 1 AND card_type = 'sight' AND lapse_count >= 2
        ORDER BY lapse_count DESC, word ASC
        LIMIT 12
        """
    ).fetchall()
    for row in leech_rows:
        w = str(row["word"]).strip().lower()
        lapses = int(row["lapse_count"])
        sev = round(min(0.95, 0.50 + lapses * 0.025), 3)
        conn.execute(
            """
            INSERT OR IGNORE INTO learner_signals (
                child_id, signal_key, category, error_score, severity, evidence_count,
                solo_attempts, solo_correct, solo_non_hasty_attempts, solo_non_hasty_correct,
                readiness_state, last_evidence_source, contrast_pairs_json, evidence_words_json,
                notes, updated_at
            ) VALUES ('reader', ?, 'sight_leech', ?, ?, 1, 0, 0, 0, 0, 'needs_practice', 'repread_seed', '[]', ?, ?, ?)
            """,
            (
                f"sight_leech:{w}",
                round(sev * 2.0, 3),
                sev,
                json.dumps([w]),
                f"Pre-K sight word leech ({lapses} RepRead lapses).",
                now,
            ),
        )
        inserted += 1

    return inserted


def init_db(db_path: Path | None = None) -> Path:
    """Create schema tables if missing and idempotently seed Reader & Sandbox profiles."""
    resolved = db_path or get_db_path()
    now = utc_now_iso()

    with db_session(resolved) as conn:
        conn.executescript(SCHEMA_SQL)
        _ensure_columns(conn)
        _ensure_indexes(conn)

        for profile_id, name, avatar_id in SEED_PROFILES:
            conn.execute(
                """
                INSERT OR IGNORE INTO profiles (id, name, avatar_id, equipped_props, stars, solo_stars, created_at)
                VALUES (?, ?, ?, ?, 0, 0, ?)
                """,
                (profile_id, name, avatar_id, json.dumps([]), now),
            )
            if profile_id == "reader":
                conn.execute(
                    """
                    UPDATE profiles
                    SET age_years = COALESCE(age_years, 4.5),
                        accent = CASE WHEN accent = '' THEN 'american' ELSE accent END,
                        pronouns = CASE WHEN pronouns = '' THEN 'she/her' ELSE pronouns END,
                        placement_status = CASE WHEN placement_status = 'not_started' THEN 'completed' ELSE placement_status END
                    WHERE id = 'reader'
                    """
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

        # Idempotently seed/backfill skills, nodes, books, and starter stickers for all profiles
        profile_ids = [r["id"] for r in conn.execute("SELECT id FROM profiles").fetchall()]
        now_dt = datetime.now(timezone.utc)
        for pid in profile_ids:
            for skill_id, mastery_score, scaffold_level in INITIAL_SKILLS:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO skill_state (
                        child_id, skill_id, mastery_score, scaffold_level,
                        streak, total_trials, correct_trials, extra_rep_weight, updated_at
                    ) VALUES (?, ?, ?, ?, 0, 0, 0, 1.0, ?)
                    """,
                    (
                        pid,
                        skill_id,
                        mastery_score if pid in {"reader", "sandbox"} else 0.10,
                        scaffold_level if pid in {"reader", "sandbox"} else 3,
                        now,
                    ),
                )

            existing_nodes = {
                str(r["node_id"]): str(r["status"])
                for r in conn.execute(
                    "SELECT node_id, status FROM node_progress WHERE child_id = ?", (pid,)
                ).fetchall()
            }
            for idx, node_id in enumerate(ORDERED_NODE_IDS):
                if node_id not in existing_nodes:
                    prev_completed = idx > 0 and existing_nodes.get(ORDERED_NODE_IDS[idx - 1]) == "completed"
                    status = "unlocked" if (idx == 0 or prev_completed) else "locked"
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO node_progress (
                            child_id, node_id, status, stars, intro_watched, completed_at
                        ) VALUES (?, ?, ?, 0, 0, NULL)
                        """,
                        (pid, node_id, status),
                    )
                    existing_nodes[node_id] = status

            for book_id in BOOK_IDS:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO book_unlocks (child_id, book_id, unlocked, unlocked_at)
                    VALUES (?, ?, 0, NULL)
                    """,
                    (pid, book_id),
                )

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
                        f"/api/media/art/stickers/{item_id}.webp",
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

        seed_initial_signals_for_iris(conn)

    return resolved


def ensure_seeded_profile(conn: sqlite3.Connection, child_id: str) -> sqlite3.Row | None:
    """Fetch a profile row by ID, returning None if absent."""
    return conn.execute("SELECT * FROM profiles WHERE id = ?", (child_id,)).fetchone()
