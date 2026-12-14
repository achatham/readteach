"""Tests for adaptive engine, SQLite WAL persistence, FastAPI endpoints, media Range, and LLM Judge."""

from __future__ import annotations

import json
import struct
import wave
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend import judge
from backend.db import PROJECT_ROOT, db_session, get_connection, init_db
from backend.server import _INITIALIZED_DB_PATHS, app


@pytest.fixture()
def api_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_path = tmp_path / "readteach.db"
    clips_dir = tmp_path / "clips"
    media_dir = tmp_path / "media"
    dist_dir = tmp_path / "frontend_dist_missing"
    clips_dir.mkdir(parents=True, exist_ok=True)
    media_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setenv("READTEACH_DB_PATH", str(db_path))
    monkeypatch.setenv("READTEACH_CLIPS_DIR", str(clips_dir))
    monkeypatch.setenv("READTEACH_MEDIA_DIR", str(media_dir))
    monkeypatch.setenv("READTEACH_FRONTEND_DIST", str(dist_dir))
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


def _make_minimal_wav_bytes() -> bytes:
    """Create a tiny valid 0.1s mono 16kHz PCM WAV file in memory."""
    import io

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(struct.pack("<1600h", *([0] * 1600)))
    return buf.getvalue()


def test_db_wal_seed_and_profiles_api(api_env) -> None:
    client: TestClient = api_env["client"]
    db_path: Path = api_env["db_path"]

    conn = get_connection(db_path)
    try:
        mode = conn.execute("PRAGMA journal_mode;").fetchone()[0]
        fk = conn.execute("PRAGMA foreign_keys;").fetchone()[0]
        assert str(mode).lower() == "wal"
        assert int(fk) == 1
    finally:
        conn.close()

    assert client.get("/api/health").json() == {"ok": True, "version": "0.1.0"}

    profiles = client.get("/api/profiles").json()["profiles"]
    assert [p["id"] for p in profiles] == ["reader", "sandbox"]
    assert profiles[0]["avatar_id"] == "pam"
    assert profiles[1]["avatar_id"] == "gus"

    upd = client.post(
        "/api/profiles/reader/companion",
        json={"avatar_id": "pip", "equipped_props": ["prop_tiara", "prop_wings"]},
    )
    assert upd.status_code == 200
    assert upd.json()["avatar_id"] == "pip"
    assert upd.json()["equipped_props"] == ["prop_tiara", "prop_wings"]

    mp = client.get("/api/profiles/reader/map").json()
    assert len(mp["nodes"]) == 12
    assert mp["nodes"][0]["node_id"] == "u1_l1"
    assert mp["nodes"][0]["status"] == "unlocked"
    assert all(n["status"] == "locked" for n in mp["nodes"][1:])

    skills = {s["skill_id"]: s for s in mp["skills"]}
    assert skills["cvc_bd"]["mastery_score"] == 0.82
    assert skills["cvc_bd"]["scaffold_level"] == 0
    assert skills["sh"]["mastery_score"] == 0.15
    assert skills["sh"]["scaffold_level"] == 3
    assert skills["a_e"]["mastery_score"] == 0.65
    assert skills["a_e"]["scaffold_level"] == 3
    assert skills["ch"]["mastery_score"] == 0.10
    assert skills["ch"]["scaffold_level"] == 3

    assert client.post("/api/profiles/reader/lessons/u1_l2/start").status_code == 403


def test_lesson_length_and_choice_randomization(api_env) -> None:
    client: TestClient = api_env["client"]

    # Unlock all nodes on sandbox to test all 9 solo nodes
    client.post("/api/profiles/sandbox/lab/skills/sh", json={"unlock_all": True})

    for node_id in ["u1_l1", "u1_l2", "u1_l3", "u2_l1", "u2_l2", "u2_l3", "u3_l1", "u3_l2", "u3_l3"]:
        res = client.post(f"/api/profiles/sandbox/lessons/{node_id}/start").json()
        assert 8 <= len(res["items"]) <= 10, f"{node_id} had {len(res['items'])} items"

    # P0-2: Across multiple starts, target choice index and tile_bank ordering vary
    target_indices = set()
    tile_orders = set()
    for _ in range(18):
        st = client.post("/api/profiles/sandbox/lessons/u1_l1/start").json()
        switch_first = next(it for it in st["items"] if it["activity_type"] == "switch_it")
        tile_orders.add(tuple(t["text"] for t in switch_first["tile_bank"]))
        for door in (it for it in st["items"] if it["activity_type"] == "word_doors"):
            idx = next(i for i, c in enumerate(door["choices"]) if c["is_target"])
            target_indices.add(idx)

    assert len(target_indices) > 1, "WordDoors target always landed at the same index!"
    assert len(tile_orders) > 1, "SwitchIt tile_bank was never shuffled!"


def test_scaffold_fade_cap_per_session_hasty_tap_and_anti_leech(api_env) -> None:
    client: TestClient = api_env["client"]

    start1 = client.post("/api/profiles/reader/lessons/u1_l1/start").json()
    assert start1["show_intro_video"] is True
    assert start1["intro_video_url"] == "/api/media/videos/sh.mp4"
    assert start1["scaffold_level"] == 3
    session1 = start1["session_id"]

    # Second start of u1_l1 does not auto-force intro video again
    start2 = client.post("/api/profiles/reader/lessons/u1_l1/start").json()
    assert start2["show_intro_video"] is False
    session2 = start2["session_id"]

    # Assisted or slow (>6000ms) trials must NOT advance unassisted streak
    res_slow = client.post(
        "/api/profiles/reader/trials",
        json={
            "session_id": session1,
            "node_id": "u1_l1",
            "skill_id": "sh",
            "activity_type": "word_doors",
            "target_word": "ship",
            "prompt_text": "ship",
            "scaffold_level": 3,
            "response_json": {"chosen": "ship", "attempts": 1},
            "correct": True,
            "rt_ms": 6500,
            "first_tap_ms": 2000,
        },
    ).json()
    assert res_slow["skill_state"]["scaffold_level"] == 3
    assert res_slow["skill_state"]["streak"] == 0

    res_assisted = client.post(
        "/api/profiles/reader/trials",
        json={
            "session_id": session1,
            "node_id": "u1_l1",
            "skill_id": "sh",
            "activity_type": "silly_match",
            "target_word": "s_u1_1",
            "prompt_text": "A big fish is in a shop!",
            "scaffold_level": 3,
            "response_json": {"scene_id": "silly_u1_fish_shop", "assisted": True},
            "correct": True,
            "rt_ms": 2200,
            "first_tap_ms": 1500,
        },
    ).json()
    assert res_assisted["skill_state"]["scaffold_level"] == 3
    assert res_assisted["skill_state"]["streak"] == 0

    # Session 1: 3 fast unassisted successes fade S3 -> S2
    for step in range(3):
        r = client.post(
            "/api/profiles/reader/trials",
            json={
                "session_id": session1,
                "node_id": "u1_l1",
                "skill_id": "sh",
                "activity_type": "switch_it",
                "target_word": "fish",
                "prompt_text": "fish",
                "scaffold_level": 3,
                "response_json": {"chosen": "fish", "attempts": 1},
                "correct": True,
                "rt_ms": 3200,
                "first_tap_ms": 1800,
            },
        ).json()
        if step < 2:
            assert r["skill_state"]["scaffold_level"] == 3
        else:
            assert r["skill_state"]["scaffold_level"] == 2
            assert r["scaffold_changed"] == "S3->S2"

    # P1: Additional fast unassisted successes in THE SAME session1 do NOT drop S2 -> S1
    for _ in range(4):
        same_sess = client.post(
            "/api/profiles/reader/trials",
            json={
                "session_id": session1,
                "node_id": "u1_l1",
                "skill_id": "sh",
                "activity_type": "switch_it",
                "target_word": "wish",
                "prompt_text": "wish",
                "scaffold_level": 2,
                "response_json": {"chosen": "wish", "attempts": 1},
                "correct": True,
                "rt_ms": 2500,
                "first_tap_ms": 1600,
            },
        ).json()
        assert same_sess["skill_state"]["scaffold_level"] == 2
        assert same_sess["scaffold_changed"] is None

    # Session 2 & Session 3: 3 fast unassisted successes each fade S2 -> S1 -> S0
    session3 = client.post("/api/profiles/reader/lessons/u1_l1/start").json()["session_id"]
    for sess, expected_old, expected_new in [(session2, 2, 1), (session3, 1, 0)]:
        for step in range(3):
            r = client.post(
                "/api/profiles/reader/trials",
                json={
                    "session_id": sess,
                    "node_id": "u1_l1",
                    "skill_id": "sh",
                    "activity_type": "switch_it",
                    "target_word": "dish",
                    "prompt_text": "dish",
                    "scaffold_level": expected_old,
                    "response_json": {"chosen": "dish", "attempts": 1},
                    "correct": True,
                    "rt_ms": 2800,
                    "first_tap_ms": 1700,
                },
            ).json()
            if step == 2:
                assert r["skill_state"]["scaffold_level"] == expected_new
                assert r["scaffold_changed"] == f"S{expected_old}->S{expected_new}"

    # At S0: hasty tap (<1200ms and incorrect) -> hasty_tap=True, queue_retry=True
    miss1 = client.post(
        "/api/profiles/reader/trials",
        json={
            "session_id": session3,
            "node_id": "u1_l1",
            "skill_id": "sh",
            "activity_type": "word_doors",
            "target_word": "ship",
            "prompt_text": "ship",
            "scaffold_level": 0,
            "response_json": {"chosen": "sip", "attempts": 1},
            "correct": False,
            "rt_ms": 950,
            "first_tap_ms": 950,
            "distractor_chosen": "sip",
        },
    ).json()
    assert miss1["hasty_tap"] is True
    assert miss1["hasty_audio_url"] == "/api/media/audio/prompts/hasty_slow.mp3"
    assert miss1["queue_retry"] is True
    assert miss1["skill_state"]["scaffold_level"] == 0

    # 2nd miss in session3 -> anti-leech bumps S0 -> S1
    miss2 = client.post(
        "/api/profiles/reader/trials",
        json={
            "session_id": session3,
            "node_id": "u1_l1",
            "skill_id": "sh",
            "activity_type": "word_doors",
            "target_word": "shop",
            "prompt_text": "shop",
            "scaffold_level": 0,
            "response_json": {"chosen": "sop", "attempts": 1},
            "correct": False,
            "rt_ms": 2100,
            "first_tap_ms": 1400,
            "distractor_chosen": "sop",
        },
    ).json()
    assert miss2["hasty_tap"] is False
    assert miss2["queue_retry"] is True
    assert miss2["skill_state"]["scaffold_level"] == 1
    assert miss2["scaffold_changed"] == "S0->S1"

    ov = client.get("/api/profiles/reader/lab/overview").json()
    assert ov["hasty_taps_count"] == 1
    assert any(c["pair"] == "sh->s" and c["count"] == 2 for c in ov["confusions"])


def test_progression_no_duplicate_replay_rewards_and_book_scaffolds(api_env) -> None:
    client: TestClient = api_env["client"]

    reward_items = []
    for node_id in ["u1_l1", "u1_l2", "u1_l3"]:
        st = client.post(f"/api/profiles/reader/lessons/{node_id}/start").json()
        comp = client.post(
            f"/api/profiles/reader/lessons/{node_id}/complete",
            json={"session_id": st["session_id"]},
        ).json()
        assert comp["stars_earned"] == 1
        reward_items.append(comp["reward"])

    assert reward_items[0]["reward_type"] == "sticker"
    assert reward_items[1]["reward_type"] == "prop"
    assert reward_items[2]["reward_type"] == "sticker"

    # P1: Replay of u1_l1 returns playful dance celebration & zero duplicate rows in rewards
    replay_st = client.post("/api/profiles/reader/lessons/u1_l1/start").json()
    replay_comp = client.post(
        "/api/profiles/reader/lessons/u1_l1/complete",
        json={"session_id": replay_st["session_id"]},
    ).json()
    assert replay_comp["stars_earned"] == 0
    assert replay_comp["reward"]["reward_type"] == "dance"

    mp = client.get("/api/profiles/reader/map").json()
    assert mp["total_stars"] == 3
    assert len(mp["stickers"]) == 6  # 4 starter character friends + 2 earned stickers
    earned_stickers = [s for s in mp["stickers"] if s["placed_x"] is None]
    assert len(earned_stickers) == 2
    assert len(mp["props"]) == 1

    sticker_id = earned_stickers[0]["id"]
    pl = client.post(
        "/api/profiles/reader/stickers/place",
        json={"reward_id": sticker_id, "placed_x": 0.42, "placed_y": 0.61},
    )
    assert pl.status_code == 200
    mp2 = client.get("/api/profiles/reader/map").json()
    placed = next(s for s in mp2["stickers"] if s["id"] == sticker_id)
    assert placed["placed_x"] == pytest.approx(0.42)
    assert placed["placed_y"] == pytest.approx(0.61)

    # Set distinct per-skill scaffolds on Reader: cvc_bd=0, sh=1, a_e=2, ch=3
    client.post("/api/profiles/reader/lab/skills/sh", json={"scaffold_level": 1})
    client.post("/api/profiles/reader/lab/skills/a_e", json={"scaffold_level": 2})

    # Start Showtime u1_show -> book_u1 uses per-word scaffolds (sh=1, cvc_bd=0, sight=0)
    show_start = client.post("/api/profiles/reader/lessons/u1_show/start").json()
    assert show_start["node_type"] == "showtime"
    assert show_start["items"] == []
    assert show_start["book"]["book_id"] == "book_u1"
    p1_toks = {t["clean_word"]: t["word_token"]["scaffold_level"] for t in show_start["book"]["pages"][0]["tokens"]}
    assert p1_toks["Pip"] == 0
    assert p1_toks["ship"] == 1
    assert p1_toks["a"] == 0

    # Log all 5 Showtime pages as 'got_it' to meet mastery requirement
    for pg_info in show_start["book"]["pages"]:
        pg_res = client.post(
            "/api/profiles/reader/showtime/book_u1/page",
            json={
                "session_id": show_start["session_id"],
                "page_num": pg_info["page_num"],
                "page_text": pg_info["text"],
                "adult_rating": "got_it",
                "missed_words": [],
                "audio_clip_id": None,
                "human_transcript": pg_info["text"],
            },
        )
        assert pg_res.status_code == 200

    show_comp = client.post(
        "/api/profiles/reader/lessons/u1_show/complete",
        json={"session_id": show_start["session_id"]},
    ).json()
    assert show_comp["next_node_id"] == "u2_l1"
    assert show_comp["reward"]["reward_type"] == "book_trophy"
    assert show_comp["reward"]["item_id"] == "trophy_book_u1"

    # GET /api/books/book_u3?child_id=reader uses Reader's per-word scaffolds (ch=3, a_e=2, sh=1, cvc=0)
    b3 = client.get("/api/books/book_u3?child_id=reader").json()
    p3_toks = {t["clean_word"]: t["word_token"]["scaffold_level"] for t in b3["pages"][2]["tokens"]}
    assert p3_toks["Gus"] == 0
    assert p3_toks["chop"] == 3
    assert p3_toks["cake"] == 2
    assert p3_toks["dish"] == 1


def test_audio_clips_upload_patch_and_export_jsonl(api_env) -> None:
    client: TestClient = api_env["client"]
    clips_dir: Path = api_env["clips_dir"]

    start = client.post("/api/profiles/reader/lessons/u1_l1/start").json()
    sid = start["session_id"]

    sample_bytes = b"WEBM_MOCK_AUDIO_BYTES_123456"
    up = client.post(
        "/api/profiles/reader/audio/clips",
        data={
            "session_id": sid,
            "node_id": "u1_l1",
            "context_type": "qa_trial",
            "expected_text": "ship",
            "duration_ms": "1850",
        },
        files={"file": ("clip.webm", sample_bytes, "audio/webm")},
    )
    assert up.status_code == 200
    up_data = up.json()
    clip_id = up_data["clip_id"]
    assert up_data["file_path"].startswith("clips/reader/")
    assert up_data["playback_url"] == f"/api/clips/reader/{Path(up_data['file_path']).name}"
    assert (clips_dir / "reader" / Path(up_data["file_path"]).name).read_bytes() == sample_bytes

    pb = client.get(up_data["playback_url"])
    assert pb.status_code == 200
    assert pb.content == sample_bytes
    assert pb.headers["content-type"].startswith("audio/webm")

    client.post(
        "/api/profiles/reader/trials",
        json={
            "session_id": sid,
            "node_id": "u1_l1",
            "skill_id": "sh",
            "activity_type": "word_doors",
            "target_word": "ship",
            "prompt_text": "ship",
            "scaffold_level": 3,
            "response_json": {"chosen": "sip"},
            "correct": False,
            "rt_ms": 2200,
            "first_tap_ms": 1800,
            "distractor_chosen": "sip",
            "audio_clip_id": clip_id,
        },
    )

    patch = client.patch(
        f"/api/profiles/reader/lab/clips/{clip_id}",
        json={"human_label_text": "sip", "adult_verdict": "missed"},
    )
    assert patch.status_code == 200

    exp = client.get("/api/profiles/reader/lab/export.jsonl")
    assert exp.status_code == 200
    lines = [json.loads(line) for line in exp.text.strip().splitlines() if line.strip()]
    assert len(lines) == 1
    row = lines[0]
    assert row["id"] == clip_id
    assert row["expected_text"] == "ship"
    assert row["human_label_text"] == "sip"
    assert row["adult_verdict"] == "missed"
    assert row["trial"]["distractor_chosen"] == "sip"
    assert row["trial"]["confusion_tag"] == "sh->s"

    # Defensive 15 MB clip size limit -> HTTP 413
    oversized = b"\x00" * (15 * 1024 * 1024 + 1)
    too_big = client.post(
        "/api/profiles/reader/audio/clips",
        data={
            "session_id": sid,
            "node_id": "u1_l1",
            "context_type": "qa_trial",
            "expected_text": "ship",
            "duration_ms": "5000",
        },
        files={"file": ("huge.webm", oversized, "audio/webm")},
    )
    assert too_big.status_code == 413


def test_media_http_range_cache_and_traversal_safety(api_env) -> None:
    client: TestClient = api_env["client"]
    media_dir: Path = api_env["media_dir"]

    vid = media_dir / "videos" / "sh.mp4"
    vid.parent.mkdir(parents=True, exist_ok=True)
    payload = bytes(range(256)) * 4
    vid.write_bytes(payload)

    full = client.get("/api/media/videos/sh.mp4")
    assert full.status_code == 200
    assert full.content == payload
    assert full.headers["cache-control"] == "public, max-age=31536000, immutable"
    assert full.headers["accept-ranges"] == "bytes"

    part = client.get("/api/media/videos/sh.mp4", headers={"Range": "bytes=100-199"})
    assert part.status_code == 206
    assert part.content == payload[100:200]
    assert part.headers["content-range"] == "bytes 100-199/1024"
    assert part.headers["content-length"] == "100"
    assert part.headers["cache-control"] == "public, max-age=31536000, immutable"

    bad_range = client.get("/api/media/videos/sh.mp4", headers={"Range": "bytes=2000-3000"})
    assert bad_range.status_code == 416
    assert client.get("/api/media/../../etc/passwd").status_code in (400, 404)


def test_judge_safety_guards_fallback_and_concurrency(api_env, monkeypatch: pytest.MonkeyPatch) -> None:
    client: TestClient = api_env["client"]
    clips_dir: Path = api_env["clips_dir"]

    # Record 1 trial on 'sh' ONLY (leave cvc_bd, a_e, ch at total_trials=0)
    start = client.post("/api/profiles/reader/lessons/u1_l1/start").json()
    wav_bytes = _make_minimal_wav_bytes()
    up = client.post(
        "/api/profiles/reader/audio/clips",
        data={
            "session_id": start["session_id"],
            "node_id": "u1_l1",
            "context_type": "qa_trial",
            "expected_text": "ship",
            "duration_ms": "1200",
        },
        files={"file": ("ship.wav", wav_bytes, "audio/wav")},
    ).json()

    client.post(
        "/api/profiles/reader/trials",
        json={
            "session_id": start["session_id"],
            "node_id": "u1_l1",
            "skill_id": "sh",
            "activity_type": "word_doors",
            "target_word": "ship",
            "prompt_text": "ship",
            "scaffold_level": 3,
            "response_json": {"chosen": "sip"},
            "correct": False,
            "rt_ms": 900,
            "first_tap_ms": 900,
            "distractor_chosen": "sip",
            "audio_clip_id": up["clip_id"],
        },
    )

    client.post(
        "/api/profiles/reader/trials",
        json={
            "session_id": start["session_id"],
            "node_id": "u1_l1",
            "skill_id": "sh",
            "activity_type": "silly_match",
            "target_word": "s_u1_1",
            "prompt_text": "A big fish is in a shop!",
            "scaffold_level": 3,
            "response_json": {"scene_id": "silly_u1_fish_ship"},
            "correct": False,
            "rt_ms": 1900,
            "first_tap_ms": 1500,
            "distractor_chosen": "silly_u1_fish_ship",
        },
    )

    # Also verify continuous reading_session clip upload with timeline markers
    sess_up = client.post(
        "/api/profiles/reader/audio/clips",
        data={
            "session_id": start["session_id"],
            "node_id": "u1_l1",
            "context_type": "reading_session",
            "expected_text": "[0:00] Switch-It: fish\n[0:18] Word Door: ship",
            "duration_ms": "45000",
        },
        files={"file": ("session.wav", wav_bytes, "audio/wav")},
    )
    assert sess_up.status_code == 200

    # 1. Missing API key -> graceful fallback; ONLY 'sh' (total_trials > 0) adjusted; audio_clips.judged stays 0;
    #    silly_match uses prompt_text ('A big fish is in a shop!') instead of leaking raw 's_u1_1'
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("READTEACH_GEMINI_ENV_PATH", str(api_env["tmp_path"] / "nonexistent.env"))
    fb_res = client.post("/api/profiles/reader/lab/judge")
    assert fb_res.status_code == 200
    fb_data = fb_res.json()
    assert fb_data["model_id"] == "gemini-4-neon"
    assert list(fb_data["skill_adjustments"].keys()) == ["sh"]
    assert "s_u1_1" not in fb_data["summary_text"]
    assert "s_u1_1" not in fb_data["recommended_words"]
    assert "A big fish is in a shop!" in fb_data["summary_text"]
    assert "fish" in fb_data["recommended_words"] and "shop" in fb_data["recommended_words"]

    with db_session(api_env["db_path"]) as conn:
        judged_flag = conn.execute(
            "SELECT judged FROM audio_clips WHERE id = ?", (up["clip_id"],)
        ).fetchone()["judged"]
        assert int(judged_flag) == 0, "Offline fallback must NOT mark audio_clips.judged=1"

    # 2. Mocked Gemini call: verify '4.5-year-old' prompt, +-1 scaffold clamp (S3 -> S2 max even if 0 suggested),
    #    untrained skill 'cvc_bd' (total_trials=0) ignored, and missing audio file handled gracefully.
    up_missing = client.post(
        "/api/profiles/reader/audio/clips",
        data={
            "session_id": start["session_id"],
            "node_id": "u1_l1",
            "context_type": "qa_trial",
            "expected_text": "fish",
            "duration_ms": "1000",
        },
        files={"file": ("fish.webm", b"dummy", "audio/webm")},
    ).json()
    (clips_dir / "reader" / Path(up_missing["file_path"]).name).unlink()

    captured_calls: list[dict] = []

    class FakeModels:
        def generate_content(self, *, model, contents, config):
            captured_calls.append({"model": model, "contents": contents, "config": config})
            return SimpleNamespace(
                text=json.dumps({
                    "summary_text": "Reader swapped sh and s on ship.",
                    "skill_adjustments": {
                        "sh": {"extra_rep_weight": 9.9, "recommended_scaffold": 0, "note": "Keep practicing sh."},
                        "cvc_bd": {"extra_rep_weight": 1.8, "recommended_scaffold": 3, "note": "Should be ignored."},
                    },
                    "recommended_words": ["ship", "fish"],
                })
            )

    class FakeClient:
        def __init__(self, api_key: str):
            self.api_key = api_key
            self.models = FakeModels()

    monkeypatch.setenv("GEMINI_API_KEY", "test-fake-key")
    monkeypatch.setattr(judge.genai, "Client", FakeClient)

    res = client.post("/api/profiles/reader/lab/judge")
    assert res.status_code == 200
    data = res.json()
    assert captured_calls[0]["model"] == "gemini-4-neon"
    assert "4.5-year-old" in captured_calls[0]["contents"][0]
    assert "s_u1_1" not in captured_calls[0]["contents"][0]
    assert "A big fish is in a shop!" in captured_calls[0]["contents"][0]
    assert "cvc_bd" not in data["skill_adjustments"]  # total_trials == 0 ignored
    assert data["skill_adjustments"]["sh"]["extra_rep_weight"] == 2.0
    assert data["skill_adjustments"]["sh"]["recommended_scaffold"] == 2  # clamped to +-1 from S3!

    with db_session(api_env["db_path"]) as conn:
        judged_flag = conn.execute(
            "SELECT judged FROM audio_clips WHERE id = ?", (up["clip_id"],)
        ).fetchone()["judged"]
        assert int(judged_flag) == 1

    # 3. Optimistic concurrency check: if a trial updates 'sh' while Gemini call is in-flight,
    #    judge does NOT overwrite the newer skill_state!
    class ConcurrentModels:
        def generate_content(self, *, model, contents, config):
            # Simulate newer trial arriving mid-inference updating sh scaffold_level to 1
            client.post(
                "/api/profiles/reader/lab/skills/sh",
                json={"scaffold_level": 1, "extra_rep_weight": 0.8},
            )
            return SimpleNamespace(
                text=json.dumps({
                    "summary_text": "Stale result.",
                    "skill_adjustments": {
                        "sh": {"extra_rep_weight": 1.9, "recommended_scaffold": 3, "note": "Stale"},
                    },
                    "recommended_words": ["ship"],
                })
            )

    class ConcurrentClient:
        def __init__(self, api_key: str):
            self.models = ConcurrentModels()

    monkeypatch.setattr(judge.genai, "Client", ConcurrentClient)
    client.post("/api/profiles/reader/lab/judge")
    ov_after = client.get("/api/profiles/reader/lab/overview").json()
    sh_after = next(s for s in ov_after["skills"] if s["skill_id"] == "sh")
    assert sh_after["scaffold_level"] == 1
    assert sh_after["extra_rep_weight"] == 0.8


def test_judge_live_gemini_smoke_if_key_present(api_env) -> None:
    """Optional live smoke test hitting gemini-4-neon when GEMINI_API_KEY is configured."""
    if not judge.load_gemini_api_key():
        pytest.skip("No GEMINI_API_KEY configured")

    client: TestClient = api_env["client"]
    start = client.post("/api/profiles/sandbox/lessons/u1_l1/start").json()
    up = client.post(
        "/api/profiles/sandbox/audio/clips",
        data={
            "session_id": start["session_id"],
            "node_id": "u1_l1",
            "context_type": "qa_trial",
            "expected_text": "ship",
            "duration_ms": "100",
        },
        files={"file": ("silence.wav", _make_minimal_wav_bytes(), "audio/wav")},
    ).json()

    client.post(
        "/api/profiles/sandbox/trials",
        json={
            "session_id": start["session_id"],
            "node_id": "u1_l1",
            "skill_id": "sh",
            "activity_type": "word_doors",
            "target_word": "ship",
            "prompt_text": "ship",
            "scaffold_level": 3,
            "response_json": {"chosen": "sip"},
            "correct": False,
            "rt_ms": 1800,
            "first_tap_ms": 1500,
            "distractor_chosen": "sip",
            "audio_clip_id": up["clip_id"],
        },
    )

    res = client.post("/api/profiles/sandbox/lab/judge")
    assert res.status_code == 200
    body = res.json()
    assert body["model_id"] == "gemini-4-neon"
    assert isinstance(body["summary_text"], str) and len(body["summary_text"]) > 10
    assert isinstance(body["skill_adjustments"], dict)
    assert isinstance(body["recommended_words"], list)


def test_spa_serving_and_unlock_all(api_env, monkeypatch: pytest.MonkeyPatch) -> None:
    client: TestClient = api_env["client"]

    assert client.get("/").status_code == 404

    dist_dir = api_env["tmp_path"] / "frontend_dist_built"
    (dist_dir / "assets").mkdir(parents=True, exist_ok=True)
    (dist_dir / "index.html").write_text("<!doctype html><html><body>ReadQuest</body></html>", encoding="utf-8")
    (dist_dir / "assets" / "app.js").write_text("console.log('ok');", encoding="utf-8")
    monkeypatch.setenv("READTEACH_FRONTEND_DIST", str(dist_dir))

    root = client.get("/")
    assert root.status_code == 200
    assert "ReadQuest" in root.text
    assert root.headers["cache-control"] == "no-cache, no-store, must-revalidate"

    asset = client.get("/assets/app.js")
    assert asset.status_code == 200
    assert "console.log('ok')" in asset.text
    assert client.get("/api/nonexistent").status_code == 404

    res = client.post("/api/profiles/sandbox/lab/skills/sh", json={"unlock_all": True})
    assert res.status_code == 200
    mp = client.get("/api/profiles/sandbox/map").json()
    assert all(n["status"] != "locked" for n in mp["nodes"])
    assert all(b["unlocked"] is True for b in mp["books"])


def test_pwa_update_manifest_and_cache_headers(api_env, monkeypatch: pytest.MonkeyPatch) -> None:
    client: TestClient = api_env["client"]

    dist_dir = api_env["tmp_path"] / "frontend_dist_pwa"
    (dist_dir / "assets").mkdir(parents=True, exist_ok=True)
    (dist_dir / "index.html").write_text("<!doctype html><html><body>ReadQuest</body></html>", encoding="utf-8")
    (dist_dir / "sw.js").write_text('const BUILD_ID = "abc123";', encoding="utf-8")
    (dist_dir / "version.json").write_text('{"buildId": "abc123"}', encoding="utf-8")
    (dist_dir / "manifest.webmanifest").write_text('{"name": "ReadQuest"}', encoding="utf-8")
    (dist_dir / "assets" / "app.js").write_text("console.log('ok');", encoding="utf-8")
    monkeypatch.setenv("READTEACH_FRONTEND_DIST", str(dist_dir))

    for path in ("/", "/index.html", "/sw.js", "/version.json", "/manifest.webmanifest"):
        resp = client.get(path)
        assert resp.status_code == 200, f"Unexpected status on {path}: {resp.status_code}"
        cc = resp.headers.get("cache-control", "")
        assert "no-cache" in cc and "no-store" in cc, f"Expected no-cache/no-store for {path}, got {cc!r}"

    asset = client.get("/assets/app.js")
    assert asset.status_code == 200
    assert "immutable" in asset.headers.get("cache-control", "")

    real_dist = PROJECT_ROOT / "frontend" / "dist"
    if real_dist.is_dir():
        version_data = json.loads((real_dist / "version.json").read_text(encoding="utf-8"))
        build_id = version_data.get("buildId")
        assert isinstance(build_id, str) and len(build_id) > 0
        sw_text = (real_dist / "sw.js").read_text(encoding="utf-8")
        assert "__READQUEST_BUILD_ID__" not in sw_text
        assert build_id in sw_text
        assert "SKIP_WAITING" in sw_text
        assert 'MEDIA_CACHE = "readquest-media-v2"' in sw_text


def test_auto_transcribe_on_upload_and_manual_retranscribe(
    api_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend import transcribe

    # 1) Verify reading_check normalization & JSON parser
    norm = transcribe.normalize_reading_check(
        {
            "overall_summary": "Read 'ship' cleanly; substituted 'sip' on 'shop'.",
            "items": [
                {
                    "expected": "ship",
                    "status": "matched",
                    "child_actually_said": "ship",
                    "adult_helped": False,
                    "timestamp": "00:02",
                    "note": "Clear digraph sh.",
                },
                {
                    "expected": "shop",
                    "status": "mismatch",
                    "child_actually_said": "sop",
                    "adult_helped": True,
                    "timestamp": "00:08",
                    "note": "Dropped /h/ into /s/.",
                },
            ],
        }
    )
    assert len(norm["items"]) == 2
    assert transcribe.parse_reading_check(json.dumps(norm)) == norm
    assert transcribe.parse_reading_check("legacy plain text") is None

    # 2) Mock verify_reading_clip_file + API key check so background task runs deterministically
    calls: list[tuple[str, str]] = []

    def fake_verify(
        file_path: Path,
        expected_text: str = "",
        context_type: str = "reading_session",
        mime_type: str = "audio/webm",
        api_key: str | None = None,
    ) -> dict:
        calls.append((file_path.name, expected_text))
        return norm

    monkeypatch.setattr(transcribe, "verify_reading_clip_file", fake_verify)
    monkeypatch.setattr(transcribe, "load_gemini_api_key", lambda: "fake-key")
    monkeypatch.delenv("READTEACH_DISABLE_AUTO_TRANSCRIBE", raising=False)

    client: TestClient = api_env["client"]
    wav_bytes = _make_minimal_wav_bytes()  # ~3.2 KB

    up = client.post(
        "/api/profiles/sandbox/audio/clips",
        data={
            "session_id": "sess-tr-1",
            "node_id": "u1_l1",
            "context_type": "reading_session",
            "expected_text": "[0:01] ship\n[0:07] shop",
            "duration_ms": "1500",
        },
        files={"file": ("session.wav", wav_bytes, "audio/wav")},
    )
    assert up.status_code == 200
    body = up.json()
    assert body["transcript_queued"] is True
    clip_id = body["clip_id"]
    assert len(calls) == 1
    assert "ship" in calls[0][1]

    overview = client.get("/api/profiles/sandbox/lab/overview").json()
    clip = next(c for c in overview["clips"] if c["id"] == clip_id)
    assert clip["transcript_status"] == "done"
    assert clip["transcript_model"] == "gemini-4-neon"
    assert clip["reading_check"]["items"][0]["status"] == "matched"
    assert clip["reading_check"]["items"][1]["status"] == "mismatch"

    # 3) Verify manual re-check endpoint updates reading_check cleanly
    updated = {
        "overall_summary": "Matched both words.",
        "items": [
            {
                "expected": "fish",
                "status": "matched",
                "child_actually_said": "fish",
                "adult_helped": False,
                "timestamp": "00:03",
                "note": "Spot on.",
            }
        ],
    }
    monkeypatch.setattr(transcribe, "verify_reading_clip_file", lambda *_a, **_kw: updated)
    re_tr = client.post(f"/api/profiles/sandbox/lab/clips/{clip_id}/transcribe")
    assert re_tr.status_code == 200
    assert re_tr.json()["reading_check"] == updated
    assert re_tr.json()["transcript_model"] == "gemini-4-neon"

    # 4) Verify JSONL export carries reading_check and transcript_model
    exported = client.get("/api/profiles/sandbox/lab/export.jsonl").text.strip().splitlines()
    records = [json.loads(line) for line in exported]
    rec = next(r for r in records if r["id"] == clip_id)
    assert rec["reading_check"] == updated
    assert rec["transcript_model"] == "gemini-4-neon"
