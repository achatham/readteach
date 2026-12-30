"""Tests for LLM-Driven Spaced Repetition (SRS) schema, seeding, prompt payload, guardrails, and API."""

from __future__ import annotations

import json
import re
import struct
import wave
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend import srs
from backend.db import db_session, init_db
from backend.server import _INITIALIZED_DB_PATHS, app

ISO_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


@pytest.fixture()
def srs_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_path = tmp_path / "readteach_srs.db"
    clips_dir = tmp_path / "clips"
    media_dir = tmp_path / "media"
    dist_dir = tmp_path / "frontend_dist_missing"
    clips_dir.mkdir(parents=True, exist_ok=True)
    media_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setenv("READTEACH_DB_PATH", str(db_path))
    monkeypatch.setenv("READTEACH_CLIPS_DIR", str(clips_dir))
    monkeypatch.setenv("READTEACH_MEDIA_DIR", str(media_dir))
    monkeypatch.setenv("READTEACH_FRONTEND_DIST", str(dist_dir))
    # Ensure offline/deterministic by default unless a test explicitly mocks Gemini
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("READTEACH_GEMINI_ENV_PATH", str(tmp_path / "no_gemini.env"))
    _INITIALIZED_DB_PATHS.clear()

    init_db(db_path)
    with TestClient(app) as client:
        yield {
            "client": client,
            "db_path": db_path,
            "clips_dir": clips_dir,
            "tmp_path": tmp_path,
        }


def _make_minimal_wav_bytes() -> bytes:
    import io

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(struct.pack("<1600h", *([0] * 1600)))
    return buf.getvalue()


def test_srs_seeding_reader_repread_dedup_and_idempotency(srs_env) -> None:
    db_path: Path = srs_env["db_path"]

    with db_session(db_path) as conn:
        reader_cards = conn.execute(
            "SELECT * FROM srs_cards WHERE child_id = 'reader'"
        ).fetchall()
        reader_words = [r["word"].lower() for r in reader_cards]
        # 48 unique active repread cards + merged ReadQuest Chapter 1 words not already in repread
        assert len(reader_words) == len(set(reader_words))
        assert len(reader_cards) >= 48
        # Active new card `two` imported
        assert "two" in reader_words
        # Chapter 1 core phonics words merged
        for ch1_w in ("ship", "fish", "cake", "chip", "bed"):
            assert ch1_w in reader_words

        # Duplicate `d` card deduplicated keeping the one with 8 reviews (not 7)
        d_rows = conn.execute(
            "SELECT * FROM srs_cards WHERE child_id = 'reader' AND LOWER(word) = 'd'"
        ).fetchall()
        assert len(d_rows) == 1
        assert int(d_rows[0]["total_reviews"]) == 8

        # Sight vs phonics classification
        blue_row = conn.execute(
            "SELECT card_type, skill_id FROM srs_cards WHERE child_id = 'reader' AND LOWER(word) = 'blue'"
        ).fetchone()
        assert blue_row["card_type"] == "sight"
        assert blue_row["skill_id"] == "sight"

        ship_row = conn.execute(
            "SELECT card_type, skill_id FROM srs_cards WHERE child_id = 'reader' AND LOWER(word) = 'ship'"
        ).fetchone()
        assert ship_row["card_type"] == "phonics"
        assert ship_row["skill_id"] == "sh"

        # Historical reviews imported (414 total minus 7 from duplicate `d` = 407)
        rev_count = int(
            conn.execute(
                "SELECT COUNT(*) AS c FROM srs_reviews WHERE child_id = 'reader'"
            ).fetchone()["c"]
        )
        assert rev_count == 407

        # Sandbox has 16 representative words with reviews
        sb_cards = conn.execute(
            "SELECT * FROM srs_cards WHERE child_id = 'sandbox'"
        ).fetchall()
        assert len(sb_cards) == 16
        sb_revs = int(
            conn.execute(
                "SELECT COUNT(*) AS c FROM srs_reviews WHERE child_id = 'sandbox'"
            ).fetchone()["c"]
        )
        assert sb_revs > 20

    # Calling init_db again must be strictly idempotent (no duplicate reviews or overwrites)
    init_db(db_path)
    with db_session(db_path) as conn:
        rev_count_after = int(
            conn.execute(
                "SELECT COUNT(*) AS c FROM srs_reviews WHERE child_id = 'reader'"
            ).fetchone()["c"]
        )
        assert rev_count_after == 407


def test_relative_time_and_retrievability_helpers() -> None:
    now = datetime(2026, 12, 11, 16, 0, 0, tzinfo=timezone.utc)
    assert srs.format_days_ago(None, now=now) == "never"
    assert srs.format_days_ago((now - timedelta(hours=3)).isoformat(), now=now) == "today"
    assert srs.format_days_ago((now - timedelta(days=1)).isoformat(), now=now) == "1d ago"
    assert srs.format_days_ago((now - timedelta(days=8.2)).isoformat(), now=now) == "8d ago"

    assert srs.format_due_str((now - timedelta(days=4)).isoformat(), now=now) == "overdue 4d"
    assert srs.format_due_str((now + timedelta(hours=2)).isoformat(), now=now) == "due today"
    assert srs.format_due_str((now + timedelta(days=5)).isoformat(), now=now) == "in 5d"

    assert srs.compute_retrievability(None, 5.0) == 0.0
    assert srs.compute_retrievability(0.0, 5.0) == 1.0
    assert abs(srs.compute_retrievability(5.0, 5.0) - 0.9) < 0.01
    assert srs.compute_retrievability(20.0, 2.0) < 0.5


def test_build_llm_prompt_payload_zero_iso_timestamps(srs_env) -> None:
    db_path: Path = srs_env["db_path"]
    now = datetime.now(timezone.utc)

    # Insert cross-app misses into trials and showtime_pages with ISO timestamps
    with db_session(db_path) as conn:
        conn.execute(
            """
            INSERT INTO trials (
                child_id, session_id, node_id, skill_id, activity_type, target_word,
                prompt_text, scaffold_level, response_json, correct, rt_ms,
                first_tap_ms, hasty_tap, distractor_chosen, confusion_tag, audio_clip_id, created_at
            ) VALUES ('reader', 'sess1', 'u1_l1', 'sh', 'word_doors', 'ship',
                      'ship', 3, '{}', 0, 4200, 4200, 0, 'sip', 'sh->s', NULL, ?)
            """,
            ((now - timedelta(days=2)).isoformat(),),
        )
        conn.execute(
            """
            INSERT INTO showtime_pages (
                child_id, session_id, book_id, page_num, page_text,
                adult_rating, missed_words_json, audio_clip_id, human_transcript, created_at
            ) VALUES ('reader', 'sess2', 'book_u1', 1, 'Pam has a big fish.',
                      'tricky', '["fish", "wish"]', NULL, '', ?)
            """,
            ((now - timedelta(days=1)).isoformat(),),
        )

        payload = srs.build_llm_prompt_payload(conn, "reader", now=now)

    serialized = json.dumps(payload)
    # Strict invariant: ZERO raw ISO dates anywhere in the LLM prompt payload
    assert ISO_DATE_RE.search(serialized) is None
    assert len(payload["candidate_cards"]) <= 45
    assert len(payload["candidate_cards"]) >= 20
    assert any(m["word"] == "ship" and m["days_ago"] == "2d ago" for m in payload["recent_cross_app_misses"])
    assert any(m["word"] == "fish" and m["days_ago"] == "1d ago" for m in payload["recent_cross_app_misses"])

    # Verify history strings use relative days_ago format
    reviewed_cards = [c for c in payload["candidate_cards"] if c["history"]]
    assert reviewed_cards
    assert any("d ago:" in h for h in reviewed_cards[0]["history"])


def test_guardrails_on_mocked_llm_output(srs_env, monkeypatch: pytest.MonkeyPatch) -> None:
    assert srs.SRS_MODEL == "gemini-helium"
    assert not srs.SRS_MODEL.startswith("gemini-3.1")

    monkeypatch.setenv("GEMINI_API_KEY", "test-fake-key")
    captured_calls: list[dict] = []

    # Intentionally messy LLM response:
    # - hallucinated card_id
    # - duplicate card_id
    # - 4 tricky cards in a row starting at slot 0 (violating warmup & max-2-tricky-in-a-row)
    # - ends on a tricky card (violating cooldown)
    mock_llm_json = {
        "diagnosis_summary": "Reader needs gentle contrast between sticky sight words and sh words.",
        "parent_tip": "Use the audio hint if she pauses more than 5 seconds.",
        "pattern_clusters": [
            {
                "cluster_id": "sticky_sight",
                "category": "sight_word",
                "label": "Sticky Sight Words",
                "evidence_words": ["said", "blue", "one"],
                "remediation_strategy": "Interleave with confident anchors.",
            }
        ],
        "deck": [
            {"card_id": "card_nonexistent_hallucination", "role": "warmup", "target_scaffold": 2, "cluster_id": "", "rationale": "bad"},
            {"card_id": "card_said", "role": "target", "target_scaffold": 3, "cluster_id": "sticky_sight", "rationale": "tricky 1"},
            {"card_id": "card_blue", "role": "target", "target_scaffold": 2, "cluster_id": "sticky_sight", "rationale": "tricky 2"},
            {"card_id": "card_ship", "role": "target", "target_scaffold": 3, "cluster_id": "sh", "rationale": "tricky 3"},
            {"card_id": "card_bed", "role": "target", "target_scaffold": 3, "cluster_id": "bd", "rationale": "tricky 4"},
            {"card_id": "card_blue", "role": "target", "target_scaffold": 0, "cluster_id": "sticky_sight", "rationale": "duplicate"},
            {"card_id": "card_cat", "role": "anchor", "target_scaffold": 1, "cluster_id": "", "rationale": "easy anchor"},
            {"card_id": "card_pot", "role": "anchor", "target_scaffold": 1, "cluster_id": "", "rationale": "easy anchor 2"},
            {"card_id": "card_one", "role": "cooldown", "target_scaffold": 0, "cluster_id": "sticky_sight", "rationale": "tricky at end"},
        ],
    }

    class FakeModels:
        def generate_content(self, *, model, contents, config):
            captured_calls.append({"model": model, "contents": contents, "config": config})
            return SimpleNamespace(text=json.dumps(mock_llm_json))

    class FakeClient:
        def __init__(self, api_key: str):
            self.api_key = api_key
            self.models = FakeModels()

    monkeypatch.setattr(srs.genai, "Client", FakeClient)

    plan = srs.generate_srs_plan("sandbox", use_llm=True)
    assert plan["model_id"] == "gemini-helium"
    assert len(captured_calls) == 1
    assert captured_calls[0]["model"] == "gemini-helium"
    tl = captured_calls[0]["config"].thinking_config.thinking_level
    assert str(getattr(tl, "value", tl)).lower() == "low"
    # Verify ZERO ISO dates in the actual prompt text sent to Gemini
    assert ISO_DATE_RE.search(captured_calls[0]["contents"][0]) is None

    deck = plan["deck"]
    assert 8 <= len(deck) <= 10
    card_ids = [d["card_id"] for d in deck]
    assert "card_nonexistent_hallucination" not in card_ids
    assert len(card_ids) == len(set(card_ids))
    assert deck[0]["role"] == "warmup"
    assert deck[-1]["role"] == "cooldown"

    # Verify warmup and cooldown are anchors, and never > 2 tricky cards consecutively
    with db_session(srs_env["db_path"]) as conn:
        rows = conn.execute("SELECT * FROM srs_cards WHERE child_id = 'sandbox'").fetchall()
        now_dt = datetime.now(timezone.utc)
        by_id = {r["card_id"]: srs._card_row_to_summary(r, now_dt) for r in rows}

    assert srs._is_anchor_card(by_id[deck[0]["card_id"]])
    assert srs._is_anchor_card(by_id[deck[-1]["card_id"]])

    consec_tricky = 0
    for item in deck:
        if srs._is_tricky_card(by_id[item["card_id"]]):
            consec_tricky += 1
            assert consec_tricky <= 2
        else:
            consec_tricky = 0


def test_record_srs_review_stability_and_lapse_math(srs_env) -> None:
    db_path: Path = srs_env["db_path"]

    # Set known baseline for card_fish in sandbox
    with db_session(db_path) as conn:
        conn.execute(
            """
            UPDATE srs_cards
            SET stability_days = 2.0, ease = 2.0, streak = 1, lapse_count = 0, total_reviews = 2
            WHERE child_id = 'sandbox' AND card_id = 'card_fish'
            """
        )

    # 1. got_it: stability = min(60.0, max(1.5, 2.0 * 2.0)) = 4.0, streak += 1
    res1 = srs.record_srs_review("sandbox", {"card_id": "card_fish", "rating": "got_it", "rt_ms": 2300})
    assert res1["ok"] is True
    assert res1["card"]["stability_days"] == 4.0
    assert res1["card"]["streak"] == 2
    assert res1["card"]["lapse_count"] == 0
    assert res1["card"]["last_rating"] == "got_it"

    # 2. helped: stability = max(1.0, 4.0 * 0.85) = 3.4
    res2 = srs.record_srs_review(
        "sandbox",
        {"card_id": "card_fish", "rating": "helped", "used_slider": True, "used_audio_hint": True},
    )
    assert res2["card"]["stability_days"] == 3.4
    assert res2["card"]["last_rating"] == "helped"

    # 3. tricky: stability = 0.5, streak = 0, lapse_count += 1
    res3 = srs.record_srs_review(
        "sandbox",
        {
            "card_id": "card_fish",
            "rating": "tricky",
            "child_actually_said": "fiss",
            "phonetic_note": "dropped sh",
        },
    )
    assert res3["card"]["stability_days"] == 0.5
    assert res3["card"]["streak"] == 0
    assert res3["card"]["lapse_count"] == 1
    assert res3["card"]["last_rating"] == "tricky"


def test_srs_api_endpoints_and_audio_clip_upload(srs_env) -> None:
    client: TestClient = srs_env["client"]

    # GET /srs/deck for reader & sandbox
    r_reader = client.get("/api/profiles/reader/srs/deck")
    assert r_reader.status_code == 200
    reader_deck = r_reader.json()
    assert 8 <= len(reader_deck["cards"]) <= 10
    assert reader_deck["total_active_cards"] >= 48
    assert reader_deck["plan_id"] >= 1
    assert reader_deck["session_id"].startswith("srs_")
    first_card = reader_deck["cards"][0]
    for key in (
        "card_id", "word", "card_type", "skill_id", "role", "target_scaffold",
        "cluster_id", "rationale", "days_ago", "due_str", "streak",
        "lapse_count", "total_reviews", "last_rating", "retrievability", "word_token",
    ):
        assert key in first_card
    assert "segments" in first_card["word_token"]

    r_sb = client.get("/api/profiles/sandbox/srs/deck")
    assert r_sb.status_code == 200
    sb_deck = r_sb.json()
    plan_id = sb_deck["plan_id"]
    session_id = sb_deck["session_id"]
    target_card = sb_deck["cards"][1]

    # POST /srs/review
    r_rev = client.post(
        "/api/profiles/sandbox/srs/review",
        json={
            "card_id": target_card["card_id"],
            "rating": "got_it",
            "plan_id": plan_id,
            "session_id": session_id,
            "rt_ms": 3100,
            "used_slider": False,
            "used_audio_hint": False,
        },
    )
    assert r_rev.status_code == 200
    assert r_rev.json()["ok"] is True
    assert r_rev.json()["card"]["last_rating"] == "got_it"

    # Invalid rating -> 400
    r_bad = client.post(
        "/api/profiles/sandbox/srs/review",
        json={"card_id": target_card["card_id"], "rating": "super_easy"},
    )
    assert r_bad.status_code == 400

    # POST /srs/complete -> +1 star, completes plan, queues background plan
    r_comp = client.post(
        "/api/profiles/sandbox/srs/complete",
        json={"plan_id": plan_id, "session_id": session_id},
    )
    assert r_comp.status_code == 200
    comp_data = r_comp.json()
    assert comp_data["ok"] is True
    assert comp_data["stars_earned"] == 1
    assert comp_data["total_stars"] == 1
    assert comp_data["next_plan_queued"] is True

    # POST /srs/plan/refresh -> returns full updated deck payload
    r_ref = client.post("/api/profiles/sandbox/srs/plan/refresh")
    assert r_ref.status_code == 200
    ref_deck = r_ref.json()
    assert ref_deck["plan_id"] > plan_id
    assert 8 <= len(ref_deck["cards"]) <= 10

    # GET /srs/lab
    r_lab = client.get("/api/profiles/sandbox/srs/lab")
    assert r_lab.status_code == 200
    lab = r_lab.json()
    assert lab["latest_plan"]["id"] == ref_deck["plan_id"]
    assert lab["latest_plan"]["deck"][0]["word"]
    if lab["latest_plan"]["pattern_clusters"]:
        cl = lab["latest_plan"]["pattern_clusters"][0]
        for k in ("cluster_id", "category", "label", "evidence_words", "remediation_strategy"):
            assert k in cl
    assert len(lab["recent_plans"]) >= 2
    assert lab["stats"]["total_cards"] == 16
    assert lab["stats"]["active_cards"] == 16
    assert lab["stats"]["total_reviews"] >= 20

    # POST /srs/cards -> add new card, then deactivate it
    r_add = client.post(
        "/api/profiles/sandbox/srs/cards",
        json={"word": "shell", "card_type": "phonics", "active": True},
    )
    assert r_add.status_code == 200
    added = r_add.json()["card"]
    assert added["word"] == "shell"
    assert added["card_type"] == "phonics"
    assert added["skill_id"] == "sh"
    assert added["active"] is True

    r_deact = client.post(
        "/api/profiles/sandbox/srs/cards",
        json={"word": "shell", "active": False},
    )
    assert r_deact.status_code == 200
    assert r_deact.json()["card"]["active"] is False

    # Audio clip upload with context_type='srs_session'
    wav_bytes = _make_minimal_wav_bytes()
    r_clip = client.post(
        "/api/profiles/sandbox/audio/clips",
        data={
            "session_id": session_id,
            "node_id": "srs_smart_review",
            "context_type": "srs_session",
            "expected_text": "[00:00] the\n[00:05] ship",
            "duration_ms": "100",
        },
        files={"file": ("srs_round.wav", wav_bytes, "audio/wav")},
    )
    assert r_clip.status_code == 200
    clip_data = r_clip.json()
    assert clip_data["clip_id"]
    assert clip_data["playback_url"].startswith("/api/clips/sandbox/")

    # Unknown profile -> 404
    assert client.get("/api/profiles/unknown_child/srs/deck").status_code == 404
    assert client.get("/api/profiles/unknown_child/srs/lab").status_code == 404


def test_sight_word_tokens_silent_hesitation_and_srs_rewards(
    srs_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    client: TestClient = srs_env["client"]
    media_dir: Path = srs_env["tmp_path"] / "media"
    media_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("READTEACH_MEDIA_DIR", str(media_dir))

    # 1) Sight words in deck (including repread sight words like 'blue'/'one') must have single sight segment
    deck = client.get("/api/profiles/sandbox/srs/deck").json()
    sight_cards = [c for c in deck["cards"] if c["card_type"] == "sight"]
    assert len(sight_cards) >= 1
    for sc in sight_cards:
        wt = sc["word_token"]
        assert wt["is_sight_word"] is True
        assert len(wt["segments"]) == 1
        assert wt["segments"][0]["kind"] == "sight"

    # 2) Learner regime & leech circuit breaker present in LLM payload
    with db_session() as conn:
        payload = srs.build_llm_prompt_payload(conn, "sandbox")
    assert payload["learner_regime"] in {"early_grind", "building", "vertical_takeoff"}
    assert "leech_circuit_breaker_words" in payload

    # 3) Silent hesitation guard: establish fast median RT (~2000ms), then submit slow 'got_it' (12000ms)
    fast_card = deck["cards"][0]["card_id"]
    for _ in range(5):
        client.post(
            "/api/profiles/sandbox/srs/review",
            json={"card_id": fast_card, "rating": "got_it", "rt_ms": 2000},
        )
    before_slow = next(
        c for c in client.get("/api/profiles/sandbox/srs/lab").json()["cards"] if c["card_id"] == fast_card
    )
    client.post(
        "/api/profiles/sandbox/srs/review",
        json={"card_id": fast_card, "rating": "got_it", "rt_ms": 12000},
    )
    after_slow = next(
        c for c in client.get("/api/profiles/sandbox/srs/lab").json()["cards"] if c["card_id"] == fast_card
    )
    assert after_slow["stability_days"] <= before_slow["stability_days"], (
        "Expected slow 'got_it' (>2.5x median RT) to be capped instead of growing stability!"
    )

    # 4) Custom AI reward start -> background generation (mocked PNG -> saved as lossy WebP) -> poll -> gallery
    import io
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (64, 48), (120, 180, 240)).save(buf, format="PNG")
    fake_png = buf.getvalue()
    monkeypatch.setattr(srs, "load_gemini_api_key", lambda: "fake-key")
    monkeypatch.setattr(srs, "create_client", lambda: object())
    monkeypatch.setattr(srs, "generate_image_bytes", lambda *_a, **_kw: (fake_png, "image/png"))
    monkeypatch.delenv("READTEACH_DISABLE_REWARD_ART", raising=False)

    r_start = client.post(
        "/api/profiles/sandbox/srs/reward/start",
        json={"session_id": deck["session_id"], "words": ["blue", "fish", "shop"]},
    )
    assert r_start.status_code == 200
    reward_id = r_start.json()["reward_id"]

    r_get = client.get(f"/api/profiles/sandbox/srs/rewards/{reward_id}")
    assert r_get.status_code == 200
    rew = r_get.json()
    assert rew["status"] == "ready"
    assert rew["image_url"].startswith("/api/media/art/srs_rewards/sandbox_")
    assert rew["image_url"].endswith(".webp")
    saved_file = media_dir / "art" / "srs_rewards" / Path(rew["image_url"]).name
    assert saved_file.is_file()
    with Image.open(saved_file) as saved_img:
        assert saved_img.format == "WEBP"
        assert saved_img.size == (64, 48)

    r_gal = client.get("/api/profiles/sandbox/srs/rewards")
    assert r_gal.status_code == 200
    assert any(item["reward_id"] == reward_id for item in r_gal.json()["rewards"])
    # Unclaimed buffered rewards (5-image pool) must NOT leak into gallery before earned
    assert len(r_gal.json()["rewards"]) == 1

    # 5) Second round claims an instant pre-buffered 'ready' reward in 0ms and refills buffer back to 5
    r_second = client.post(
        "/api/profiles/sandbox/srs/reward/start",
        json={"session_id": "second-fast-round", "words": ["pot", "cat"]},
    )
    assert r_second.status_code == 200
    sec_data = r_second.json()
    assert sec_data["status"] == "ready"
    assert sec_data["image_url"].startswith("/api/media/art/srs_rewards/sandbox_")
    assert sec_data["reward_id"] != reward_id
    assert len(client.get("/api/profiles/sandbox/srs/rewards").json()["rewards"]) == 2
