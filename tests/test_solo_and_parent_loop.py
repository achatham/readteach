"""Tests for Parent-in-the-Loop effort rewards, mastery gating, Solo Play, signals, and Neon loop."""

from __future__ import annotations

import json
import sqlite3
import struct
import wave
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend import judge, srs
from backend.curriculum import WORD_DOORS_BY_NODE, validate_curriculum
from backend.db import DEFAULT_MEDIA_DIR, db_session, init_db
from backend.server import _INITIALIZED_DB_PATHS, app


@pytest.fixture()
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_path = tmp_path / "readteach_solo.db"
    clips_dir = tmp_path / "clips"
    media_dir = tmp_path / "media"
    dist_dir = tmp_path / "frontend_dist_missing"
    clips_dir.mkdir(parents=True, exist_ok=True)
    media_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setenv("READTEACH_DB_PATH", str(db_path))
    monkeypatch.setenv("READTEACH_CLIPS_DIR", str(clips_dir))
    monkeypatch.setenv("READTEACH_MEDIA_DIR", str(media_dir))
    monkeypatch.setenv("READTEACH_FRONTEND_DIST", str(dist_dir))
    monkeypatch.setenv("READTEACH_DISABLE_REWARD_ART", "1")
    monkeypatch.setenv("READTEACH_DISABLE_AUTO_TRANSCRIBE", "1")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("READTEACH_GEMINI_ENV_PATH", str(tmp_path / "nonexistent.env"))
    _INITIALIZED_DB_PATHS.clear()

    init_db(db_path)
    with TestClient(app) as client:
        yield {
            "client": client,
            "db_path": db_path,
            "clips_dir": clips_dir,
            "media_dir": media_dir,
            "tmp_path": tmp_path,
        }


def _make_wav_bytes() -> bytes:
    import io

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(struct.pack("<1600h", *([0] * 1600)))
    return buf.getvalue()


def test_curriculum_u2_l1_bidirectional_doors_and_initial_signals(isolated_env) -> None:
    report = validate_curriculum()
    assert report["ok"] is True

    u2_doors = WORD_DOORS_BY_NODE["u2_l1"]
    assert u2_doors[0].target == "cape"
    assert u2_doors[1].target == "tape"
    targets = [d.target for d in u2_doors]
    assert "cap" in targets and "tap" in targets

    # Reader seeded with empirical initial signals & idempotent re-init
    db_path: Path = isolated_env["db_path"]
    with db_session(db_path) as conn:
        cnt1 = int(
            conn.execute(
                "SELECT COUNT(*) AS cnt FROM learner_signals WHERE child_id = 'reader'"
            ).fetchone()["cnt"]
        )
        assert cnt1 >= 7
        keys = {
            r["signal_key"]
            for r in conn.execute(
                "SELECT signal_key FROM learner_signals WHERE child_id = 'reader'"
            ).fetchall()
        }
        assert {"letter_discrim:b_d_g", "short_vowel:i_a_swap", "short_vs_long:a_e"}.issubset(keys)

    init_db(db_path)
    with db_session(db_path) as conn:
        cnt2 = int(
            conn.execute(
                "SELECT COUNT(*) AS cnt FROM learner_signals WHERE child_id = 'reader'"
            ).fetchone()["cnt"]
        )
        assert cnt1 == cnt2


def test_effort_reward_never_advances_saves_bookmark_and_unlocks_showtime_book(isolated_env) -> None:
    client: TestClient = isolated_env["client"]
    db_path: Path = isolated_env["db_path"]

    # Pre-seed 1 ready buffered reward image for reader
    with db_session(db_path) as conn:
        conn.execute(
            """
            INSERT INTO srs_rewards (
                id, child_id, session_id, prompt, caption, words_json, image_url, status, created_at
            ) VALUES ('buf_early_1', 'reader', '', 'p', 'Rainbow Castle Surprise', '[]',
                      '/api/media/art/books/book_u1_p5.webp', 'ready', '2026-12-13T00:00:00+00:00')
            """
        )

    st1 = client.post("/api/profiles/reader/lessons/u1_l1/start").json()
    assert st1["has_bookmark"] is False
    assert st1["resume_index"] == 0
    assert st1["items_total"] == len(st1["items"])

    # Log 1 trial then finish early with effort_reward at item 4
    client.post(
        "/api/profiles/reader/trials",
        json={
            "session_id": st1["session_id"],
            "node_id": "u1_l1",
            "skill_id": "sh",
            "activity_type": "switch_it",
            "target_word": "fish",
            "prompt_text": "fish",
            "scaffold_level": 3,
            "response_json": {"attempts": 1},
            "correct": True,
            "rt_ms": 2500,
            "first_tap_ms": 1500,
        },
    )

    comp = client.post(
        "/api/profiles/reader/lessons/u1_l1/complete",
        json={
            "session_id": st1["session_id"],
            "completion_mode": "effort_reward",
            "resume_index": 4,
            "items_completed": 4,
            "items_total": st1["items_total"],
            "parent_note": "Tired after item 4",
        },
    ).json()

    assert comp["advanced"] is False
    assert comp["mastered"] is False
    assert comp["effort_reward"] is True
    assert comp["stars_earned"] == 0
    assert comp["total_stars"] == 0
    assert comp["solo_stars_earned"] == 1
    assert comp["total_solo_stars"] == 1
    assert comp["next_node_id"] is None
    assert comp["resume_index"] == 4
    assert comp["judge_queued"] is True
    assert comp["reward"]["reward_type"] == "effort_celebration"
    assert comp["reward"]["scratch_reward"]["reward_id"] == "buf_early_1"
    assert comp["reward"]["scratch_reward"]["status"] == "ready"

    # Map still has u1_l1 unlocked (not completed) and u1_l2 locked, with resume_index=4 & solo_stars=1
    mp = client.get("/api/profiles/reader/map").json()
    assert mp["solo_stars"] == 1
    assert mp["profile"]["solo_stars"] == 1
    assert mp["total_stars"] == 0
    nodes_by_id = {n["node_id"]: n for n in mp["nodes"]}
    assert nodes_by_id["u1_l1"]["status"] == "unlocked"
    assert nodes_by_id["u1_l1"]["resume_index"] == 4
    assert nodes_by_id["u1_l2"]["status"] == "locked"

    # Resuming u1_l1 with resume=True returns resume_index=4, has_bookmark=True, and reuses exact items!
    st_resume = client.post("/api/profiles/reader/lessons/u1_l1/start", json={"resume": True}).json()
    assert st_resume["has_bookmark"] is True
    assert st_resume["resume_index"] == 4
    assert [it["target_word"] for it in st_resume["items"]] == [it["target_word"] for it in st1["items"]]

    # Starting with resume=False clears bookmark
    st_fresh = client.post("/api/profiles/reader/lessons/u1_l1/start", json={"resume": False}).json()
    assert st_fresh["has_bookmark"] is False
    assert st_fresh["resume_index"] == 0

    # Unlock Showtime u1_show on sandbox and test early Showtime >= 2 pages unlocks Bookshelf book_u1 without advancing u2_l1
    client.post("/api/profiles/sandbox/lab/skills/sh", json={"unlock_node_id": "u1_show"})
    sh_st = client.post("/api/profiles/sandbox/lessons/u1_show/start").json()
    assert sh_st["items_total"] == 5

    for p_idx in range(2):
        pg = sh_st["book"]["pages"][p_idx]
        resp = client.post(
            "/api/profiles/sandbox/showtime/book_u1/page",
            json={
                "session_id": sh_st["session_id"],
                "page_num": pg["page_num"],
                "page_text": pg["text"],
                "adult_rating": "got_it",
                "missed_words": [],
                "turn_role": "shared" if p_idx == 1 else "child",
                "skipped": False,
            },
        )
        assert resp.status_code == 200
        assert resp.json()["turn_role"] == ("shared" if p_idx == 1 else "child")

    sh_early = client.post(
        "/api/profiles/sandbox/lessons/u1_show/complete",
        json={
            "session_id": sh_st["session_id"],
            "completion_mode": "effort_reward",
            "resume_index": 2,
            "items_completed": 2,
            "items_total": 5,
        },
    ).json()
    assert sh_early["advanced"] is False
    assert sh_early["next_node_id"] is None

    sb_map = client.get("/api/profiles/sandbox/map").json()
    sb_nodes = {n["node_id"]: n for n in sb_map["nodes"]}
    sb_books = {b["book_id"]: b for b in sb_map["books"]}
    assert sb_nodes["u1_show"]["status"] == "unlocked"
    assert sb_nodes["u2_l1"]["status"] == "locked"
    assert sb_books["book_u1"]["unlocked"] is True


def test_mastery_gating_for_solo_lessons_showtime_and_srs_effort(isolated_env) -> None:
    client: TestClient = isolated_env["client"]

    # 1. Solo lesson low accuracy (2/4 = 50% < 75%) does NOT advance in completion_mode='auto'
    st = client.post("/api/profiles/reader/lessons/u1_l1/start").json()
    words = ["fish", "wish", "dish", "dash"]
    for idx, w in enumerate(words):
        client.post(
            "/api/profiles/reader/trials",
            json={
                "session_id": st["session_id"],
                "node_id": "u1_l1",
                "skill_id": "sh",
                "activity_type": "word_doors",
                "target_word": w,
                "prompt_text": w,
                "scaffold_level": 3,
                "response_json": {"item_id": f"item_{idx + 1}", "attempts": 1},
                "correct": idx < 2,
                "rt_ms": 2200,
                "first_tap_ms": 1800,
                "distractor_chosen": None if idx < 2 else "sip",
            },
        )

    fail_comp = client.post(
        "/api/profiles/reader/lessons/u1_l1/complete",
        json={"session_id": st["session_id"], "completion_mode": "auto"},
    ).json()
    assert fail_comp["mastered"] is False
    assert fail_comp["advanced"] is False
    assert fail_comp["effort_reward"] is True
    assert fail_comp["next_node_id"] is None
    assert fail_comp["resume_index"] == 0
    assert fail_comp["solo_stars_earned"] == 1

    # 2. High accuracy (>=75% first-try: 4/4) in new session DOES master & advance
    st2 = client.post("/api/profiles/reader/lessons/u1_l1/start").json()
    for idx, w in enumerate(["fish", "wish", "dish", "ship"]):
        client.post(
            "/api/profiles/reader/trials",
            json={
                "session_id": st2["session_id"],
                "node_id": "u1_l1",
                "skill_id": "sh",
                "activity_type": "switch_it",
                "target_word": w,
                "prompt_text": w,
                "scaffold_level": 3,
                "response_json": {"item_id": f"item_{idx + 1}", "attempts": 1},
                "correct": True,
                "rt_ms": 2400,
                "first_tap_ms": 1700,
            },
        )
    pass_comp = client.post(
        "/api/profiles/reader/lessons/u1_l1/complete",
        json={
            "session_id": st2["session_id"],
            "completion_mode": "auto",
            "items_completed": 4,
            "items_total": 4,
        },
    ).json()
    assert pass_comp["mastered"] is True
    assert pass_comp["advanced"] is True
    assert pass_comp["effort_reward"] is False
    assert pass_comp["stars_earned"] == 1
    assert pass_comp["next_node_id"] == "u1_l2"

    # 3. Showtime mastery requires all 5 non-skipped pages, <=1 tricky, >=60% got_it
    client.post("/api/profiles/reader/lab/skills/sh", json={"unlock_node_id": "u1_show"})
    sh1 = client.post("/api/profiles/reader/lessons/u1_show/start").json()
    # Log only 4 pages + 1 skipped -> NOT mastered
    for idx, pg in enumerate(sh1["book"]["pages"]):
        client.post(
            "/api/profiles/reader/showtime/book_u1/page",
            json={
                "session_id": sh1["session_id"],
                "page_num": pg["page_num"],
                "page_text": pg["text"],
                "adult_rating": "got_it",
                "missed_words": [],
                "skipped": idx == 4,
            },
        )
    sh_incomplete = client.post(
        "/api/profiles/reader/lessons/u1_show/complete",
        json={"session_id": sh1["session_id"], "completion_mode": "auto"},
    ).json()
    assert sh_incomplete["mastered"] is False
    assert sh_incomplete["next_node_id"] is None

    # Log page 5 cleanly in resumed session -> cumulative 5 distinct non-skipped pages -> mastered!
    sh2 = client.post("/api/profiles/reader/lessons/u1_show/start").json()
    p5 = sh2["book"]["pages"][4]
    client.post(
        "/api/profiles/reader/showtime/book_u1/page",
        json={
            "session_id": sh2["session_id"],
            "page_num": 5,
            "page_text": p5["text"],
            "adult_rating": "got_it",
            "missed_words": [],
            "skipped": False,
        },
    )
    sh_pass = client.post(
        "/api/profiles/reader/lessons/u1_show/complete",
        json={"session_id": sh2["session_id"], "completion_mode": "auto"},
    ).json()
    assert sh_pass["mastered"] is True
    assert sh_pass["advanced"] is True
    assert sh_pass["next_node_id"] == "u2_l1"
    assert sh_pass["reward"]["reward_type"] == "book_trophy"

    # 4. SRS effort_reward awards solo_star (not main stars) + logs srs_sessions
    deck = client.get("/api/profiles/reader/srs/deck").json()
    stars_before = client.get("/api/profiles/reader/map").json()["total_stars"]
    solo_before = client.get("/api/profiles/reader/map").json()["solo_stars"]
    srs_comp = client.post(
        "/api/profiles/reader/srs/complete",
        json={
            "plan_id": deck["plan_id"],
            "session_id": deck["session_id"],
            "completion_mode": "effort_reward",
            "cards_completed": 3,
        },
    ).json()
    assert srs_comp["stars_earned"] == 0
    assert srs_comp["total_stars"] == stars_before
    assert srs_comp["solo_stars_earned"] == 1
    assert srs_comp["total_solo_stars"] == solo_before + 1
    assert srs_comp["effort_reward"] is True
    assert srs_comp["scratch_reward"]["status"] == "ready"


def test_solo_trial_isolation_and_hasty_tap_credit_blocking(isolated_env) -> None:
    client: TestClient = isolated_env["client"]
    db_path: Path = isolated_env["db_path"]

    before_skills = {s["skill_id"]: s for s in client.get("/api/profiles/reader/map").json()["skills"]}

    # 3 hasty solo trials (<1200ms) even with correct=True must NOT grant positive readiness credit
    for idx in range(3):
        res = client.post(
            "/api/profiles/reader/trials",
            json={
                "session_id": "solo_sess_hasty",
                "node_id": "solo_vowel_pop",
                "skill_id": "cvc_bd",
                "activity_type": "vowel_slot",
                "target_word": "big",
                "prompt_text": "big",
                "scaffold_level": 2,
                "response_json": {"chosen": "big"},
                "correct": True,
                "rt_ms": 500,
                "first_tap_ms": 450,
                "mode": "solo",
                "solo_game_type": "vowel_pop",
                "signal_key": "short_vowel:i_a_swap",
            },
        )
        assert res.status_code == 200
        data = res.json()
        assert data["hasty_tap"] is True
        assert data["signal_state"]["solo_non_hasty_attempts"] == 0
        assert data["signal_state"]["readiness_state"] == "needs_practice"

    # skill_state must be completely untouched!
    after_hasty_skills = {s["skill_id"]: s for s in client.get("/api/profiles/reader/map").json()["skills"]}
    assert after_hasty_skills == before_skills

    # 6 non-hasty correct solo trials promote readiness_state -> 'ready_for_retest'
    for idx in range(6):
        res = client.post(
            "/api/profiles/reader/trials",
            json={
                "session_id": "solo_sess_good",
                "node_id": "solo_vowel_pop",
                "skill_id": "sight",  # non-skill_state id allowed in solo mode
                "activity_type": "word_choice",
                "target_word": "blue",
                "prompt_text": "blue",
                "scaffold_level": 0,
                "response_json": {"chosen": "blue"},
                "correct": True,
                "rt_ms": 2600,
                "first_tap_ms": 1800,
                "mode": "solo",
                "solo_game_type": "sight_pop",
                "signal_key": "sight_leech:blue",
            },
        )
        assert res.status_code == 200
        sig_state = res.json()["signal_state"]

    assert sig_state["solo_non_hasty_attempts"] == 6
    assert sig_state["solo_non_hasty_correct"] == 6
    assert sig_state["readiness_state"] == "ready_for_retest"

    with db_session(db_path) as conn:
        fades_cnt = int(conn.execute("SELECT COUNT(*) AS cnt FROM session_scaffold_fades").fetchone()["cnt"])
        assert fades_cnt == 0
    assert {s["skill_id"]: s for s in client.get("/api/profiles/reader/map").json()["skills"]} == before_skills


def test_all_three_solo_games_confidence_sandwich_and_zero_missing_mp3s(
    isolated_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    client: TestClient = isolated_env["client"]
    # Point READTEACH_MEDIA_DIR at real data/media so EVERY emitted word/phoneme/prompt MP3 is verified on disk!
    monkeypatch.setenv("READTEACH_MEDIA_DIR", str(DEFAULT_MEDIA_DIR))
    words_dir = DEFAULT_MEDIA_DIR / "audio" / "words"
    phonemes_dir = DEFAULT_MEDIA_DIR / "audio" / "phonemes"
    prompts_dir = DEFAULT_MEDIA_DIR / "audio" / "prompts"

    hub = client.get("/api/profiles/reader/solo/hub").json()
    assert hub["child_id"] == "reader"
    assert len(hub["games"]) == 3
    assert [g["game_type"] for g in hub["games"]] == ["vowel_pop", "sight_pop", "sound_builders"]
    for g in hub["games"]:
        assert g["item_count"] == 5
        rel_prompt = g["prompt_audio_url"].removeprefix("/api/media/audio/").split("?")[0]
        assert (DEFAULT_MEDIA_DIR / "audio" / rel_prompt).is_file(), f"Missing prompt audio: {rel_prompt}"

    for game_type in ("vowel_pop", "sight_pop", "sound_builders"):
        start = client.post(
            "/api/profiles/reader/solo/sessions/start",
            json={"game_type": game_type},
        ).json()
        assert start["game_type"] == game_type
        assert start["audio_lock_ms"] == 850
        assert start["anti_mash_threshold_ms"] == 1200
        items = start["items"]
        assert len(items) == 5
        assert [it["role"] for it in items] == ["warmup", "target", "target", "target", "finale"]

        if game_type == "vowel_pop":
            kinds = {it["kind"] for it in items}
            assert kinds == {"vowel_slot", "word_choice"}
        elif game_type == "sight_pop":
            assert all(it["kind"] == "word_choice" and it["variant"] == "sight_treasure" for it in items)
            for it in items:
                cwords = {c["word"].lower() for c in it["choices"]}
                assert not {"me", "my"}.issubset(cwords)
                assert not {"to", "two"}.issubset(cwords)
        elif game_type == "sound_builders":
            assert [it["kind"] for it in items] == [
                "switch_it", "switch_it", "switch_it", "word_choice", "word_choice"
            ]
            assert items[3]["variant"] == "bdg_doors"
            assert items[4]["variant"] == "bdg_doors"

        # Verify ZERO missing MP3s across every emitted item
        for it in items:
            t_word = it["target_word"].lower()
            assert (words_dir / f"{t_word}.mp3").is_file(), f"Missing target word MP3: {t_word}.mp3"
            if it["kind"] == "vowel_slot":
                for opt in it["options"]:
                    fw = opt["formed_word"].lower()
                    assert (words_dir / f"{fw}.mp3").is_file(), f"Missing formed word MP3: {fw}.mp3"
                    ph = opt["phoneme_audio_url"].split("/")[-1].split("?")[0]
                    assert (phonemes_dir / ph).is_file(), f"Missing phoneme MP3: {ph}"
            elif it["kind"] == "word_choice":
                for ch in it["choices"]:
                    cw = ch["word"].lower()
                    assert (words_dir / f"{cw}.mp3").is_file(), f"Missing choice word MP3: {cw}.mp3"
            elif it["kind"] == "switch_it":
                for tile in it["tile_bank"]:
                    if tile["audio_url"]:
                        ph = tile["audio_url"].split("/")[-1].split("?")[0]
                        assert (phonemes_dir / ph).is_file(), f"Missing tile phoneme MP3: {ph}"

        # Complete solo session -> solo_stars increments, main stars unchanged
        comp = client.post(
            f"/api/profiles/reader/solo/sessions/{start['session_id']}/complete",
            json={"items_completed": 5, "correct_count": 4, "hasty_count": 0, "abandoned": False},
        ).json()
        assert comp["ok"] is True
        assert comp["solo_stars_earned"] == 1
        assert comp["scratch_reward"]["status"] == "ready"
        assert comp["focus_updated"] is True

    # Abandoned session awards 0 solo_stars
    ab_start = client.post("/api/profiles/reader/solo/sessions/start", json={"game_type": "vowel_pop"}).json()
    ab_comp = client.post(
        f"/api/profiles/reader/solo/sessions/{ab_start['session_id']}/complete",
        json={"items_completed": 1, "correct_count": 1, "hasty_count": 0, "abandoned": True},
    ).json()
    assert ab_comp["solo_stars_earned"] == 0
    assert ab_comp["scratch_reward"] is None


def test_multi_chunk_audio_dedup_and_ui_events_idempotency(isolated_env) -> None:
    client: TestClient = isolated_env["client"]
    clips_dir: Path = isolated_env["clips_dir"]
    wav_bytes = _make_wav_bytes()

    c0 = client.post(
        "/api/profiles/reader/audio/clips",
        data={
            "session_id": "sess-chunk-1",
            "node_id": "u2_l1",
            "context_type": "reading_session",
            "expected_text": "[0:00] cap",
            "duration_ms": "1200",
            "chunk_index": "0",
            "is_final": "0",
            "segment_start_ms": "0",
            "segment_end_ms": "1200",
            "mode": "together",
            "client_clip_key": "sess-chunk-1:0",
        },
        files={"file": ("c0.wav", wav_bytes, "audio/wav")},
    )
    assert c0.status_code == 200
    c0_id = c0.json()["clip_id"]

    # Retry upload with identical client_clip_key -> deduplicates without writing a 2nd file
    c0_dup = client.post(
        "/api/profiles/reader/audio/clips",
        data={
            "session_id": "sess-chunk-1",
            "node_id": "u2_l1",
            "context_type": "reading_session",
            "expected_text": "[0:00] cap",
            "duration_ms": "1200",
            "chunk_index": "0",
            "is_final": "0",
            "segment_start_ms": "0",
            "segment_end_ms": "1200",
            "mode": "together",
            "client_clip_key": "sess-chunk-1:0",
        },
        files={"file": ("c0.wav", wav_bytes, "audio/wav")},
    )
    assert c0_dup.status_code == 200
    assert c0_dup.json()["clip_id"] == c0_id
    assert c0_dup.json().get("deduplicated") is True
    assert len(list((clips_dir / "reader").glob("*"))) == 1

    # Batch ui_events ingestion + idempotency
    events_batch = [
        {
            "session_id": "sess-chunk-1",
            "mode": "together",
            "node_id": "u2_l1",
            "screen": "lesson",
            "event_type": "phoneme_tap",
            "target_id": "a",
            "client_seq": 1,
            "client_ts_ms": 1000,
            "payload": {"word": "cap"},
        },
        {
            "session_id": "sess-chunk-1",
            "mode": "together",
            "node_id": "u2_l1",
            "screen": "lesson",
            "event_type": "slider_complete",
            "target_id": "cap",
            "client_seq": 2,
            "client_ts_ms": 2500,
            "duration_ms": 900,
            "payload": {},
        },
    ]
    ev1 = client.post("/api/profiles/reader/events", json={"events": events_batch}).json()
    assert ev1 == {"ok": True, "inserted": 2}

    # Resend same 2 events + 1 new event -> only 1 inserted
    ev2 = client.post(
        "/api/profiles/reader/events",
        json={
            "events": [
                *events_batch,
                {
                    "session_id": "sess-chunk-1",
                    "mode": "together",
                    "node_id": "u2_l1",
                    "screen": "lesson",
                    "event_type": "parent_action",
                    "target_id": "finish_celebrate",
                    "client_seq": 3,
                    "client_ts_ms": 5000,
                    "payload": {},
                },
            ]
        },
    ).json()
    assert ev2 == {"ok": True, "inserted": 1}

    ov = client.get("/api/profiles/reader/lab/overview").json()
    assert ov["ui_events_count"] == 3


def test_judge_breaks_cvc_bd_deadlock_syncs_srs_and_compiles_playlists(
    isolated_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    client: TestClient = isolated_env["client"]
    db_path: Path = isolated_env["db_path"]
    wav_bytes = _make_wav_bytes()

    # Upload 2 rolling chunks for the same session out of order (chunk 1 then chunk 0) to verify chunk_index ASC ordering
    client.post(
        "/api/profiles/reader/audio/clips",
        data={
            "session_id": "sess-judge-1",
            "node_id": "u1_show",
            "context_type": "showtime_session",
            "expected_text": "[04:00] Page 2: Gus has a big wish.",
            "duration_ms": "15000",
            "chunk_index": "1",
            "is_final": "1",
            "segment_start_ms": "240000",
            "segment_end_ms": "255000",
            "client_clip_key": "sess-judge-1:1",
        },
        files={"file": ("c1.wav", wav_bytes, "audio/wav")},
    )
    client.post(
        "/api/profiles/reader/audio/clips",
        data={
            "session_id": "sess-judge-1",
            "node_id": "u1_show",
            "context_type": "showtime_session",
            "expected_text": "[00:00] Page 1: Pip and Gus hop on a big red ship.",
            "duration_ms": "240000",
            "chunk_index": "0",
            "is_final": "0",
            "segment_start_ms": "0",
            "segment_end_ms": "240000",
            "client_clip_key": "sess-judge-1:0",
        },
        files={"file": ("c0.wav", wav_bytes, "audio/wav")},
    )

    with db_session(db_path) as conn:
        blue_before = int(
            conn.execute(
                "SELECT lapse_count FROM srs_cards WHERE child_id = 'reader' AND card_id = 'card_blue'"
            ).fetchone()["lapse_count"]
        )
        cvc_before = conn.execute(
            "SELECT total_trials, scaffold_level, extra_rep_weight FROM skill_state WHERE child_id = 'reader' AND skill_id = 'cvc_bd'"
        ).fetchone()
        assert int(cvc_before["total_trials"]) == 0
        assert int(cvc_before["scaffold_level"]) == 0

    captured_calls: list[dict] = []

    class FakeModels:
        def generate_content(self, *, model, contents, config):
            captured_calls.append({"model": model, "contents": contents})
            return SimpleNamespace(
                text=json.dumps({
                    "summary_text": "Reader decoded sh words well but confused b/d on big and said /eI/ in has.",
                    "skill_adjustments": {
                        "cvc_bd": {
                            "extra_rep_weight": 1.45,
                            "recommended_scaffold": 1,
                            "note": "Observed b/d/g onset confusion on big and short-a errors.",
                        }
                    },
                    "recommended_words": ["big", "dig", "has"],
                    "phonetic_signals": [
                        {
                            "signal_key": "letter_discrim:b_d_g",
                            "category": "letter_discrim",
                            "severity": 0.88,
                            "error_pattern": "Said dig/gig for big",
                            "evidence_words": ["big"],
                            "contrast_pairs": [["big", "dig"]],
                        }
                    ],
                    "word_observations": [
                        {
                            "word": "big",
                            "skill_id": "cvc_bd",
                            "outcome": "substituted",
                            "child_said": "dig",
                            "note": "b/d reversal under connected text load",
                        },
                        {
                            "word": "blue",
                            "skill_id": "",
                            "outcome": "missed",
                            "child_said": "",
                            "note": "Hesitated on sight word blue",
                        },
                    ],
                    "ready_to_advance": False,
                    "mastery_rationale": "Reinforce short a and b/d/g before advancing.",
                })
            )

    class FakeClient:
        def __init__(self, api_key: str):
            self.models = FakeModels()

    monkeypatch.setenv("GEMINI_API_KEY", "test-fake-key")
    monkeypatch.setattr(judge.genai, "Client", FakeClient)

    j_res = client.post("/api/profiles/reader/lab/judge")
    assert j_res.status_code == 200
    j_data = j_res.json()

    # 1. cvc_bd deadlock broken even though total_trials == 0!
    assert "cvc_bd" in j_data["skill_adjustments"]
    assert j_data["skill_adjustments"]["cvc_bd"]["extra_rep_weight"] == 1.45
    assert j_data["skill_adjustments"]["cvc_bd"]["recommended_scaffold"] == 1
    assert j_data["ready_to_advance"] is False
    assert "short a" in j_data["mastery_rationale"].lower()

    # 2. Multi-chunk clips ordered chunk_index 0 then chunk_index 1 in prompt
    prompt_str = captured_calls[0]["contents"][0]
    assert prompt_str.find('"chunk_index": 0') < prompt_str.find('"chunk_index": 1')

    # 3. sync_from_judgment logged neon_audio_eval reviews WITHOUT inflating srs_cards.lapse_count!
    with db_session(db_path) as conn:
        blue_after = int(
            conn.execute(
                "SELECT lapse_count FROM srs_cards WHERE child_id = 'reader' AND card_id = 'card_blue'"
            ).fetchone()["lapse_count"]
        )
        assert blue_after == blue_before

        neon_revs = conn.execute(
            "SELECT word, rating, source, mode FROM srs_reviews WHERE child_id = 'reader' AND mode = 'neon_audio_eval'"
        ).fetchall()
        assert {r["word"] for r in neon_revs} >= {"big", "blue"}

        # 4. solo_playlists compiled deterministically for all 3 games
        pl_games = {
            r["game_type"]
            for r in conn.execute(
                "SELECT game_type FROM solo_playlists WHERE child_id = 'reader' AND status = 'ready'"
            ).fetchall()
        }
        assert pl_games == {"vowel_pop", "sight_pop", "sound_builders"}

    # 5. lab/overview exposes learner_signals, solo_stars, ui_events_count, ready_to_advance, mastery_rationale
    ov = client.get("/api/profiles/reader/lab/overview").json()
    assert len(ov["learner_signals"]) >= 1
    assert ov["solo_stars"] == 0
    assert ov["judgments"][0]["ready_to_advance"] is False
    assert ov["judgments"][0]["mastery_rationale"] == "Reinforce short a and b/d/g before advancing."

    # 6. Second judge call after clips are marked judged=1 sends audio_clips_metadata: [] and zero audio Parts
    captured_calls.clear()
    j2_res = client.post("/api/profiles/reader/lab/judge")
    assert j2_res.status_code == 200
    assert len(captured_calls) == 1
    assert len(captured_calls[0]["contents"]) == 1
    assert '"audio_clips_metadata": []' in captured_calls[0]["contents"][0]


def test_audio_clip_boolean_is_final_and_remedial_retry_mastery_merge(isolated_env) -> None:
    client: TestClient = isolated_env["client"]
    db_path: Path = isolated_env["db_path"]
    wav_bytes = _make_wav_bytes()

    # 1. String "false" / "true" for is_final (sent by FormData in browser) must return 200 and persist 0/1
    c_false = client.post(
        "/api/profiles/reader/audio/clips",
        data={
            "session_id": "sess-bool-1",
            "node_id": "u1_l1",
            "context_type": "reading_session",
            "expected_text": "[0:00] fish",
            "duration_ms": "1500",
            "chunk_index": "0",
            "is_final": "false",
            "client_clip_key": "sess-bool-1:0",
        },
        files={"file": ("c0.webm", wav_bytes, "audio/webm")},
    )
    assert c_false.status_code == 200
    c_true = client.post(
        "/api/profiles/reader/audio/clips",
        data={
            "session_id": "sess-bool-1",
            "node_id": "u1_l1",
            "context_type": "reading_session",
            "expected_text": "[0:05] wish",
            "duration_ms": "1500",
            "chunk_index": "1",
            "is_final": "true",
            "client_clip_key": "sess-bool-1:1",
        },
        files={"file": ("c1.webm", wav_bytes, "audio/webm")},
    )
    assert c_true.status_code == 200

    with db_session(db_path) as conn:
        rows = {
            r["id"]: int(r["is_final"])
            for r in conn.execute(
                "SELECT id, is_final FROM audio_clips WHERE session_id = 'sess-bool-1'"
            ).fetchall()
        }
        assert rows[c_false.json()["clip_id"]] == 0
        assert rows[c_true.json()["clip_id"]] == 1

    # 2. Non-adjacent remedial item_1_retry merges with item_1 (6/8 first-try = 75% -> mastered=True)
    st = client.post("/api/profiles/reader/lessons/u1_l1/start").json()
    sid = st["session_id"]

    def _post_trial(item_id: str, word: str, correct: bool, attempts: int = 1, assisted: bool = False):
        r = client.post(
            "/api/profiles/reader/trials",
            json={
                "session_id": sid,
                "node_id": "u1_l1",
                "skill_id": "sh",
                "activity_type": "switch_it",
                "target_word": word,
                "prompt_text": word,
                "scaffold_level": 3,
                "response_json": {
                    "item_id": item_id,
                    "attempts": attempts,
                    "assisted": assisted,
                },
                "correct": correct,
                "rt_ms": 2200,
                "first_tap_ms": 1500,
                "distractor_chosen": None if correct else "w",
            },
        )
        assert r.status_code == 200

    # item_1 missed once, solved on attempt 2; item_2..item_7 first-try; item_8 missed once, solved on attempt 2;
    # item_1_retry at the end must merge into item_1 -> 6/8 = 75% first-try!
    _post_trial("item_1", "fish", False, attempts=1, assisted=False)
    _post_trial("item_1", "fish", True, attempts=2, assisted=True)
    for idx, w in enumerate(["wish", "dish", "ship", "shop", "shot", "shut"], start=2):
        _post_trial(f"item_{idx}", w, True, attempts=1, assisted=False)
    _post_trial("item_8", "dash", False, attempts=1, assisted=False)
    _post_trial("item_8", "dash", True, attempts=2, assisted=True)
    _post_trial("item_1_retry", "fish", True, attempts=1, assisted=False)

    comp = client.post(
        "/api/profiles/reader/lessons/u1_l1/complete",
        json={
            "session_id": sid,
            "completion_mode": "auto",
            "items_completed": 9,
            "items_total": 9,
        },
    ).json()
    assert comp["mastered"] is True
    assert comp["advanced"] is True


def test_lesson_replay_varies_switch_it_doors_and_silly_match(isolated_env) -> None:
    client: TestClient = isolated_env["client"]

    # Unlock u2_l1 on sandbox
    client.post("/api/profiles/sandbox/lab/skills/a_e", json={"unlock_node_id": "u2_l1"})

    # Run 1: canonical u2_l1 slice
    run1 = client.post("/api/profiles/sandbox/lessons/u2_l1/start", json={"resume": False}).json()
    assert run1["has_bookmark"] is False
    r1_switch = [it["target_word"] for it in run1["items"] if it["activity_type"] == "switch_it"]
    r1_doors = {it["target_word"] for it in run1["items"] if it["activity_type"] == "word_doors"}
    r1_silly = {it["sentence_id"] for it in run1["items"] if it["activity_type"] == "silly_match"}
    assert r1_switch == ["cap", "cape", "tape"]
    assert r1_silly == {"s_u2_1", "s_u2_2"}

    # Record a miss on word_doors:cape and finish Run 1 as effort_reward (no bookmark)
    client.post(
        "/api/profiles/sandbox/trials",
        json={
            "session_id": run1["session_id"],
            "node_id": "u2_l1",
            "skill_id": "a_e",
            "activity_type": "word_doors",
            "target_word": "cape",
            "prompt_text": "cape",
            "scaffold_level": 3,
            "response_json": {"item_id": "item_4", "chosen": "cap", "attempts": 1},
            "correct": False,
            "rt_ms": 4200,
            "first_tap_ms": 4200,
            "distractor_chosen": "cap",
            "confusion_tag": "a_e->a",
        },
    )
    comp1 = client.post(
        "/api/profiles/sandbox/lessons/u2_l1/complete",
        json={
            "session_id": run1["session_id"],
            "completion_mode": "effort_reward",
            "resume_index": 0,
            "items_completed": len(run1["items"]),
            "items_total": len(run1["items"]),
        },
    ).json()
    assert comp1["effort_reward"] is True

    # Run 2: fresh Switch-It window, fresh Silly Match sentences, fresh Word Doors + 1 missed door
    run2 = client.post("/api/profiles/sandbox/lessons/u2_l1/start", json={"resume": True}).json()
    assert run2["has_bookmark"] is False
    assert 8 <= len(run2["items"]) <= 9
    r2_switch = [it["target_word"] for it in run2["items"] if it["activity_type"] == "switch_it"]
    r2_doors = {it["target_word"] for it in run2["items"] if it["activity_type"] == "word_doors"}
    r2_silly = {it["sentence_id"] for it in run2["items"] if it["activity_type"] == "silly_match"}

    assert r2_switch == ["tame", "game", "gate"]
    assert r2_silly == {"s_u2_3", "s_u2_4"}
    assert r2_silly.isdisjoint(r1_silly)
    assert "cape" in r2_doors
    assert len(r2_doors - r1_doors) >= 2
    assert any(it["skill_id"] == "a_e" for it in run2["items"] if it["activity_type"] == "word_doors")

    # Complete Run 2 as effort_reward and verify Run 3 rotates again
    client.post(
        "/api/profiles/sandbox/lessons/u2_l1/complete",
        json={
            "session_id": run2["session_id"],
            "completion_mode": "effort_reward",
            "resume_index": 0,
            "items_completed": len(run2["items"]),
            "items_total": len(run2["items"]),
        },
    )
    run3 = client.post("/api/profiles/sandbox/lessons/u2_l1/start", json={"resume": True}).json()
    r3_switch = [it["target_word"] for it in run3["items"] if it["activity_type"] == "switch_it"]
    r3_silly = {it["sentence_id"] for it in run3["items"] if it["activity_type"] == "silly_match"}
    assert r3_switch != r2_switch
    assert r3_silly.isdisjoint(r2_silly)


def test_vowel_pop_matches_lesson_scaffold_and_sight_a_cache_bust(isolated_env) -> None:
    client: TestClient = isolated_env["client"]
    db_path: Path = isolated_env["db_path"]

    # Ensure sandbox has cvc_bd=3 and a_e=3 (matching Reader's live lesson scaffold levels)
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "UPDATE skill_state SET scaffold_level = 3 WHERE child_id = 'sandbox' AND skill_id IN ('cvc_bd', 'a_e', 'sh')"
        )
        conn.commit()

    # 1. Start vowel_pop -> word_choice items inherit S3 (not hardcoded S2)
    vp = client.post("/api/profiles/sandbox/solo/sessions/start", json={"game_type": "vowel_pop"})
    assert vp.status_code == 200
    vp_items = vp.json()["items"]
    wc_items = [it for it in vp_items if it["kind"] == "word_choice"]
    assert wc_items
    for it in wc_items:
        for ch in it["choices"]:
            assert ch["word_token"]["scaffold_level"] == 3
            if ch["word"] == "cape":
                assert any(
                    seg["kind"] == "long_vowel_target" and seg.get("macron") == "ā"
                    for seg in ch["word_token"]["segments"]
                )

    # 2. Simulate stale cached S2 playlist in SQLite -> start_solo_session auto-refreshes to S3
    stale_items = json.loads(json.dumps(vp_items))
    for it in stale_items:
        if it["kind"] == "word_choice":
            for ch in it["choices"]:
                ch["word_token"]["scaffold_level"] = 2
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "UPDATE solo_playlists SET items_json = ? WHERE child_id = 'sandbox' AND game_type = 'vowel_pop' AND status = 'ready'",
            (json.dumps(stale_items),),
        )
        conn.commit()

    vp_refreshed = client.post("/api/profiles/sandbox/solo/sessions/start", json={"game_type": "vowel_pop"})
    assert vp_refreshed.status_code == 200
    for it in vp_refreshed.json()["items"]:
        if it["kind"] == "word_choice":
            assert all(ch["word_token"]["scaffold_level"] == 3 for ch in it["choices"])

    # 3. Treasure Words (sight_pop) uses canonical unversioned Cloud Storage URLs (ETag-revalidated)
    sp = client.post("/api/profiles/sandbox/solo/sessions/start", json={"game_type": "sight_pop"})
    assert sp.status_code == 200
    saw_a = False
    for it in sp.json()["items"]:
        if it.get("target_word") == "a":
            saw_a = True
            assert it["target_audio_url"] == "/api/media/audio/words/a.mp3"
        for ch in it.get("choices", []):
            if ch["word"] == "a":
                saw_a = True
                assert ch["audio_url"] == "/api/media/audio/words/a.mp3"
                assert ch["word_token"]["audio_url"] == "/api/media/audio/words/a.mp3"
                assert ch["word_token"]["segments"][0]["audio_url"] == "/api/media/audio/words/a.mp3"
    assert saw_a, "Expected sight_pop warmup/anchor to include word 'a'"


def test_tts_fricative_lead_in_and_canonical_media_urls() -> None:
    import numpy as np

    from backend.curriculum import build_phonics_word, build_switch_it_chain
    from backend.media.generate_tts import (
        WORD_SPOKEN_OVERRIDES,
        _split_speech_bursts,
        _trim_and_normalize_array,
    )
    from backend.solo import _word_audio_url as solo_word_audio_url

    # 1. Media URLs stay canonical (no hardcoded ?v=N cache-busters; Cloud Storage ETag handles updates)
    fin_tok = build_phonics_word("fin", scaffold_level=3)
    assert fin_tok["audio_url"] == "/api/media/audio/words/fin.mp3"
    assert all("?v=" not in (seg.get("audio_url") or "") for seg in fin_tok["segments"])
    assert solo_word_audio_url("fin") == "/api/media/audio/words/fin.mp3"
    u3_l3_steps = build_switch_it_chain("u3_l3", scaffold_level=3, max_steps=3)
    fin_steps = [s for s in u3_l3_steps if s["target_word"] == "fin"]
    assert fin_steps and fin_steps[0]["target_audio_url"] == "/api/media/audio/words/fin.mp3"
    assert WORD_SPOKEN_OVERRIDES.get("fin") == "Fin."

    # 2. Quiet voiceless fricative (/f/ ~ 2% of vowel peak) is preserved in burst splitting and trimming,
    #    and lead_silence_ms prepends clean zero-amplitude lead-in samples.
    sr = 24000
    lead_sil = np.zeros(int(sr * 0.20), dtype=np.float32)
    t_fric = np.arange(int(sr * 0.10), dtype=np.float32)
    fric = 500.0 * np.sin(2.0 * np.pi * 6000.0 * t_fric / sr)  # ~2% of 25000 vowel peak
    t_vow = np.arange(int(sr * 0.25), dtype=np.float32)
    vow = 25000.0 * np.sin(2.0 * np.pi * 300.0 * t_vow / sr)
    tail_sil = np.zeros(int(sr * 0.20), dtype=np.float32)
    wave = np.concatenate([lead_sil, fric, vow, tail_sil])

    bursts = _split_speech_bursts(wave, sr, min_sil_ms=230)
    assert len(bursts) == 1
    # Burst must include the quiet 100ms fricative + 250ms vowel (at least 350ms)
    assert len(bursts[0]) / sr >= 0.35

    trimmed = _trim_and_normalize_array(bursts[0], sr, lead_silence_ms=70)
    pad_samples = int(sr * 0.070)
    assert float(np.max(np.abs(trimmed[: pad_samples - 1]))) == 0.0
    # After the 70ms lead-in pad, the quiet fricative onset is preserved before the vowel
    assert len(trimmed) / sr >= 0.42


def test_showtime_auto_rating_masters_final_node(isolated_env) -> None:
    """Already-read Showtime book offers quick 1-tap claim, unlocks Land 2 (u5_l1), and Chapter 2 finale completes cleanly."""
    client: TestClient = isolated_env["client"]

    # Unlock all nodes up to u4_show (keep u5_l1 locked initially to verify unlocking)
    from backend.db import ORDERED_NODE_IDS
    for nid in ORDERED_NODE_IDS[:16]:
        resp = client.post("/api/profiles/reader/lab/skills/th", json={"unlock_node_id": nid})
        assert resp.status_code == 200

    st = client.post("/api/profiles/reader/lessons/u4_show/start").json()
    assert st["node_type"] == "showtime"
    assert st["book"]["book_id"] == "book_u4"
    assert st["ready_to_claim_reward"] is False
    assert len(st["book"]["pages"]) == 5

    for pg in st["book"]["pages"]:
        pg_resp = client.post(
            "/api/profiles/reader/showtime/book_u4/page",
            json={
                "session_id": st["session_id"],
                "page_num": pg["page_num"],
                "page_text": pg["text"],
                "adult_rating": "auto",
                "missed_words": [],
                "skipped": False,
            },
        )
        assert pg_resp.status_code == 200

    # Re-opening u4_show before completing must offer quick 1-tap reward claim!
    st_claim = client.post("/api/profiles/reader/lessons/u4_show/start").json()
    assert st_claim["ready_to_claim_reward"] is True

    # One-tap claim completes u4_show without logging any new pages and unlocks Land 2 (u5_l1)
    comp = client.post(
        "/api/profiles/reader/lessons/u4_show/complete",
        json={
            "session_id": st_claim["session_id"],
            "completion_mode": "auto",
            "items_completed": 0,
            "items_total": 5,
        },
    ).json()
    assert comp["mastered"] is True
    assert comp["advanced"] is True
    assert comp["effort_reward"] is False
    assert comp["stars_earned"] == 1
    assert comp["next_node_id"] == "u5_l1"
    assert comp["reward"]["reward_type"] == "book_trophy"
    assert "Chapter 1 Complete" in comp["mastery_message"]

    # Verify u4_show is completed, u5_l1 (Land 2) is unlocked, and book_u4 is unlocked
    map_data = client.get("/api/profiles/reader/map").json()
    nodes_by_id = {n["node_id"]: n for n in map_data["nodes"]}
    assert nodes_by_id["u4_show"]["status"] == "completed"
    assert nodes_by_id["u5_l1"]["status"] == "unlocked"
    u4_book = next(b for b in map_data["books"] if b["book_id"] == "book_u4")
    assert u4_book["unlocked"] is True

    # Verify Chapter 2 finale (u8_show) masters with next_node_id=None
    client.post("/api/profiles/reader/lab/skills/wh_ng", json={"unlock_all": True})
    st8 = client.post("/api/profiles/reader/lessons/u8_show/start").json()
    for pg in st8["book"]["pages"]:
        client.post(
            "/api/profiles/reader/showtime/book_u8/page",
            json={
                "session_id": st8["session_id"],
                "page_num": pg["page_num"],
                "page_text": pg["text"],
                "adult_rating": "auto",
                "missed_words": [],
                "skipped": False,
            },
        )
    comp8 = client.post(
        "/api/profiles/reader/lessons/u8_show/complete",
        json={"session_id": st8["session_id"], "completion_mode": "auto"},
    ).json()
    assert comp8["mastered"] is True
    assert comp8["next_node_id"] is None
    assert "Chapter 2 Complete" in comp8["mastery_message"]


def test_retiring_grapheme_helper_propagates_across_lessons_books_and_solo(isolated_env) -> None:
    client: TestClient = isolated_env["client"]

    # Unlock all nodes and configure distinct scaffolds: retire 'ch' (0), set 'a_e' to S2, keep 'th' & 'sh' at S3
    client.post("/api/profiles/sandbox/lab/skills/th", json={"unlock_all": True})
    client.post("/api/profiles/sandbox/lab/skills/ch", json={"scaffold_level": 0})
    client.post("/api/profiles/sandbox/lab/skills/a_e", json={"scaffold_level": 2})
    client.post("/api/profiles/sandbox/lab/skills/sh", json={"scaffold_level": 3})
    client.post("/api/profiles/sandbox/lab/skills/th", json={"scaffold_level": 3})

    # 1. Lesson u4_l3 (th=3) includes Silly Match & Word Doors with 'ch' words -> 'ch' segments must be 0
    lesson = client.post("/api/profiles/sandbox/lessons/u4_l3/start", json={"resume": False}).json()
    saw_ch_seg = False
    saw_th_seg = False
    for item in lesson["items"]:
        if item["activity_type"] == "word_doors":
            for choice in item["choices"]:
                for seg in choice["word_token"]["segments"]:
                    if seg["grapheme_id"] == "ch":
                        assert seg["scaffold_level"] == 0
                        saw_ch_seg = True
                    elif seg["grapheme_id"] == "th":
                        assert seg["scaffold_level"] == 3
                        saw_th_seg = True
        elif item["activity_type"] == "silly_match":
            for tok in item["sentence_tokens"]:
                for seg in tok["word_token"]["segments"]:
                    if seg["grapheme_id"] == "ch":
                        assert seg["scaffold_level"] == 0
                        saw_ch_seg = True
                    elif seg["grapheme_id"] == "th":
                        assert seg["scaffold_level"] == 3
                        saw_th_seg = True
    assert saw_ch_seg and saw_th_seg

    # 2. Showtime book_u3 & Bookshelf GET /books/book_u3 emit identical per-grapheme scaffolds (ch=0, a_e=2, sh=3)
    show = client.post("/api/profiles/sandbox/lessons/u3_show/start", json={"resume": False}).json()
    shelf_book = client.get("/api/books/book_u3?child_id=sandbox").json()
    assert show["book"]["pages"][2]["tokens"] == shelf_book["pages"][2]["tokens"]
    p3_by_word = {t["clean_word"]: t["word_token"] for t in shelf_book["pages"][2]["tokens"]}
    assert p3_by_word["chop"]["scaffold_level"] == 0
    assert next(s for s in p3_by_word["chop"]["segments"] if s["grapheme_id"] == "ch")["scaffold_level"] == 0
    assert p3_by_word["cake"]["scaffold_level"] == 2
    assert all(
        s["scaffold_level"] == 2
        for s in p3_by_word["cake"]["segments"]
        if s["grapheme_id"] == "a_e"
    )
    assert p3_by_word["dish"]["scaffold_level"] == 3

    # 3. Solo vowel_pop includes word_token on vowel_slot items and reflects a_e=2 on word_choice segments
    vp = client.post("/api/profiles/sandbox/solo/sessions/start", json={"game_type": "vowel_pop"}).json()
    slot_items = [it for it in vp["items"] if it["kind"] == "vowel_slot"]
    assert slot_items
    for it in slot_items:
        assert "word_token" in it and it["word_token"]["segments"]
        for seg in it["word_token"]["segments"]:
            if seg["grapheme_id"] == "ch":
                assert seg["scaffold_level"] == 0

