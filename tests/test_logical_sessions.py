"""Tests for logical sitting grouping and unified lesson + Word Card judge analysis."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from backend import db, judge
from backend.server import app


def test_build_logical_sessions_merges_within_45m_and_splits_on_gap() -> None:
    # Earlier sitting: afternoon (Dec 30, 3:00–3:10 PM)
    earlier_trials = [
        {
            "node_id": "u1_l1",
            "skill_id": "sh",
            "activity_type": "word_doors",
            "target_word": "wish",
            "correct": True,
            "mode": "together",
            "created_at": "2026-12-30T15:00:00+00:00",
        }
    ]
    # Latest sitting: morning (Dec 31, 8:10–8:32 AM) combining lesson, Showtime, Word Cards, and clip
    morning_trials = [
        {
            "node_id": "u1_l1",
            "skill_id": "sh",
            "activity_type": "word_doors",
            "target_word": "fish",
            "correct": True,
            "mode": "together",
            "created_at": "2026-12-31T08:10:00+00:00",
        },
        {
            "node_id": "u1_l1",
            "skill_id": "sh",
            "activity_type": "word_doors",
            "target_word": "ship",
            "correct": False,
            "mode": "together",
            "created_at": "2026-12-31T08:14:00+00:00",
        },
    ]
    morning_pages = [
        {
            "book_id": "book_u1",
            "page_num": 1,
            "adult_rating": "smooth",
            "missed_words": [],
            "created_at": "2026-12-31T08:20:00+00:00",
        }
    ]
    morning_srs = [
        {
            "word": "fish",
            "rating": "got_it",
            "created_at": "2026-12-31T08:28:00+00:00",
        },
        {
            "word": "ship",
            "rating": "tricky",
            "created_at": "2026-12-31T08:32:00+00:00",
        },
    ]
    morning_clips = [
        {
            "node_id": "u1_l1",
            "context_type": "reading_session",
            "created_at": "2026-12-31T08:15:00+00:00",
        }
    ]

    sessions = judge.build_logical_sessions(
        trials=earlier_trials + morning_trials,
        showtime_pages=morning_pages,
        srs_reviews=morning_srs,
        audio_clips=morning_clips,
        limit=5,
    )

    assert len(sessions) == 2
    latest = sessions[0]
    assert latest["time_of_day"] == "morning"
    assert "Morning" in latest["window_label"]
    assert latest["duration_minutes"] == 22
    assert latest["lessons_count"] == 1
    assert latest["showtime_pages_count"] == 1
    assert latest["word_cards_count"] == 2
    assert latest["audio_clips_count"] == 1
    assert latest["lesson_correct"] == 1
    assert latest["lesson_total"] == 2
    assert latest["word_cards_correct"] == 1
    assert latest["word_cards_total"] == 2
    assert latest["word_cards_tricky"] == ["ship"]
    assert latest["shared_focus_words"] == ["fish", "ship"]
    assert "sh" in latest["skills_practiced"]
    assert any("Word Cards" in t for t in latest["activities_timeline"])
    assert any("Lesson:" in t for t in latest["activities_timeline"])

    older = sessions[1]
    assert older["time_of_day"] == "afternoon"
    assert older["word_cards_count"] == 0


def test_heuristic_fallback_integrates_word_cards_and_writes_rich_summary() -> None:
    skills = [
        {
            "skill_id": "sh",
            "mastery_score": 0.65,
            "scaffold_level": 2,
            "streak": 1,
            "total_trials": 5,
            "correct_trials": 3,
            "extra_rep_weight": 1.0,
        }
    ]
    trials = [
        {
            "node_id": "u1_l1",
            "skill_id": "sh",
            "activity_type": "word_doors",
            "target_word": "fish",
            "prompt_text": "fish",
            "correct": True,
            "hasty_tap": False,
            "distractor_chosen": "",
            "confusion_tag": "",
            "created_at": "2026-12-31T08:10:00+00:00",
        },
        {
            "node_id": "u1_l1",
            "skill_id": "sh",
            "activity_type": "word_doors",
            "target_word": "ship",
            "prompt_text": "ship",
            "correct": False,
            "hasty_tap": True,
            "distractor_chosen": "sip",
            "confusion_tag": "sh->s",
            "created_at": "2026-12-31T08:12:00+00:00",
        },
    ]
    srs_reviews = [
        {
            "word": "ship",
            "rating": "tricky",
            "child_actually_said": "sip",
            "phonetic_note": "Dropped h in sh",
            "created_at": "2026-12-31T08:25:00+00:00",
        },
        {
            "word": "fish",
            "rating": "got_it",
            "created_at": "2026-12-31T08:26:00+00:00",
        },
    ]
    sessions = judge.build_logical_sessions(trials=trials, srs_reviews=srs_reviews)
    result = judge._build_heuristic_fallback(
        skills,
        trials,
        [],
        [],
        reason="",
        srs_reviews=srs_reviews,
        srs_cards=[{"word": "ship", "lapse_count": 2, "last_rating": "tricky"}],
        latest_session=sessions[0],
    )

    summary = result["summary_text"]
    assert "Morning" in summary
    assert "Word Card" in summary
    assert "ship" in summary
    assert "hasty tap" in summary.lower()
    # Expect rich multi-sentence summary (4+ sentences)
    assert len([s for s in summary.split(". ") if s.strip()]) >= 4
    assert "ship" in result["recommended_words"]
    assert any(o["word"] == "ship" for o in result["word_observations"])


def test_lab_overview_exposes_logical_sessions(tmp_path: Path, monkeypatch) -> None:
    db_path = tmp_path / "sessions.db"
    monkeypatch.setenv("READTEACH_DB_PATH", str(db_path))
    monkeypatch.setenv("READTEACH_DISABLE_AUTH", "1")
    db.init_db()

    with TestClient(app) as client:
        resp = client.get("/api/profiles/reader/lab/overview")
        assert resp.status_code == 200
        data = resp.json()
        assert "latest_session" in data
        assert "recent_sessions" in data
        assert isinstance(data["recent_sessions"], list)
