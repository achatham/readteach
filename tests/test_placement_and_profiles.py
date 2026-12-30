"""Tests for multi-child profile management and adaptive LLM placement test."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from backend import placement
from backend.server import app


@pytest.fixture()
def isolated_client(tmp_path, monkeypatch):
    db_path = tmp_path / "test_readteach.db"
    clips_dir = tmp_path / "clips"
    media_dir = tmp_path / "media"
    monkeypatch.setenv("READTEACH_BACKEND", "sqlite")
    monkeypatch.setenv("READTEACH_STORAGE", "local")
    monkeypatch.setenv("READTEACH_AUTH_MODE", "none")
    monkeypatch.setenv("READTEACH_DB_PATH", str(db_path))
    monkeypatch.setenv("READTEACH_CLIPS_DIR", str(clips_dir))
    monkeypatch.setenv("READTEACH_MEDIA_DIR", str(media_dir))
    monkeypatch.setenv("READTEACH_DISABLE_STARTUP_REFILL", "1")
    monkeypatch.setenv("READTEACH_DISABLE_REWARD_ART", "1")
    monkeypatch.setenv("READTEACH_DISABLE_AUTO_REWARD_VIDEOS", "1")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    with TestClient(app) as client:
        yield client


def test_accent_guidance_australian():
    guide = placement.build_accent_guidance("australian")
    assert "AUSTRALIAN ENGLISH" in guide
    assert "Non-rhotic" in guide
    assert "TRAP-BATH" in guide
    assert "FACE diphthong" in guide
    assert "DRESS" in guide


def test_create_and_update_child_profile(isolated_client):
    # Default Reader profile uses neutral metadata (no hardcoded PII)
    res = isolated_client.get("/api/profiles")
    assert res.status_code == 200
    profiles = res.json()["profiles"]
    reader = next(p for p in profiles if p["id"] == "reader")
    assert reader["age_years"] is None
    assert reader["accent"] == ""
    assert reader["placement_status"] == "not_started"

    # Create a new 5-year-old boy with an Australian accent
    create_res = isolated_client.post(
        "/api/profiles",
        json={
            "name": "Liam",
            "avatar_id": "gus",
            "age_years": 5,
            "accent": "australian",
            "pronouns": "he/him",
            "interests": "sharks, diggers, cricket, kangaroos",
        },
    )
    assert create_res.status_code == 200
    liam = create_res.json()["profile"]
    assert liam["id"] == "liam"
    assert liam["name"] == "Liam"
    assert liam["avatar_id"] == "gus"
    assert liam["age_years"] == 5
    assert liam["accent"] == "australian"
    assert liam["pronouns"] == "he/him"
    assert liam["placement_status"] == "not_started"

    # Map payload exposes metadata
    map_res = isolated_client.get("/api/profiles/liam/map")
    assert map_res.status_code == 200
    assert map_res.json()["profile"]["accent"] == "australian"
    assert map_res.json()["profile"]["placement_status"] == "not_started"

    # Creating a duplicate name generates a unique slug
    dup_res = isolated_client.post(
        "/api/profiles",
        json={"name": "Liam", "avatar_id": "pip"},
    )
    assert dup_res.status_code == 200
    assert dup_res.json()["profile"]["id"] == "liam_2"

    # PATCH updates metadata
    patch_res = isolated_client.patch(
        "/api/profiles/liam",
        json={"interests": "dinosaurs, space, footy"},
    )
    assert patch_res.status_code == 200
    assert patch_res.json()["profile"]["interests"] == "dinosaurs, space, footy"


def test_placement_test_offline_adaptive_flow(isolated_client):
    create_res = isolated_client.post(
        "/api/profiles",
        json={
            "name": "Jack",
            "avatar_id": "gus",
            "age_years": 5,
            "accent": "australian",
            "pronouns": "he/him",
        },
    )
    assert create_res.status_code == 200

    # Start placement
    start_res = isolated_client.post(
        "/api/profiles/jack/placement/start",
        json={"starting_hint": "some_reading", "target_turns": 4},
    )
    assert start_res.status_code == 200
    session = start_res.json()
    session_id = session["session_id"]
    assert session["status"] == "active"
    assert session["current_level"] == 2
    assert session["current_sentence"]

    # Turn 1: Got it -> steps up to Level 3
    t1 = isolated_client.post(
        f"/api/profiles/jack/placement/{session_id}/turns",
        data={"parent_rating": "got_it", "duration_ms": "3200"},
        files={"file": ("t1.webm", b"fake-audio-bytes-1", "audio/webm")},
    )
    assert t1.status_code == 200
    t1_data = t1.json()
    assert t1_data["used_fallback"] is True
    assert t1_data["turn"]["difficulty_decision"] == "harder"
    assert t1_data["turn"]["audio_clip_id"] is not None
    assert "Australian English" in t1_data["turn"]["accent_notes"]
    assert t1_data["session"]["current_level"] == 3

    # Turn 2: Got it -> steps up to Level 4
    t2 = isolated_client.post(
        f"/api/profiles/jack/placement/{session_id}/turns",
        data={"parent_rating": "got_it", "duration_ms": "2900"},
    )
    assert t2.status_code == 200
    assert t2.json()["session"]["current_level"] == 4

    # Turn 3: Tricky -> steps back down to Level 3
    t3 = isolated_client.post(
        f"/api/profiles/jack/placement/{session_id}/turns",
        data={"parent_rating": "tricky", "duration_ms": "6100"},
    )
    assert t3.status_code == 200
    assert t3.json()["turn"]["difficulty_decision"] == "easier"
    assert t3.json()["session"]["current_level"] == 3

    # Turn 4: Helped -> reaches target_turns and ready_to_finish
    t4 = isolated_client.post(
        f"/api/profiles/jack/placement/{session_id}/turns",
        data={"parent_rating": "helped", "duration_ms": "4500"},
    )
    assert t4.status_code == 200
    assert t4.json()["ready_to_finish"] is True

    # Apply placement to profile
    done_res = isolated_client.post(
        f"/api/profiles/jack/placement/{session_id}/complete",
        json={"apply_to_profile": True},
    )
    assert done_res.status_code == 200
    done = done_res.json()
    assert done["ok"] is True
    assert done["profile"]["placement_status"] == "completed"
    assert done["profile"]["placement_level"]
    assert done["session"]["status"] == "completed"

    # Overview reflects completed session
    ov = isolated_client.get("/api/profiles/jack/placement")
    assert ov.status_code == 200
    assert ov.json()["placement_status"] == "completed"
    assert ov.json()["latest_completed_session"]["session_id"] == session_id
    assert len(ov.json()["latest_completed_session"]["turns"]) == 4


def test_placement_test_with_mocked_gemini_llm(isolated_client):
    assert placement.PLACEMENT_MODEL == "gemini-helium"
    assert placement.PLACEMENT_THINKING_LEVEL == "medium"

    isolated_client.post(
        "/api/profiles",
        json={
            "name": "Noah",
            "avatar_id": "gus",
            "age_years": 5,
            "accent": "australian",
            "pronouns": "he/him",
            "interests": "sharks and cricket",
        },
    )

    mock_opening = {
        "sentence": "A big shark swam past the ship.",
        "skill_focus": "sh",
        "target_words": ["shark", "ship"],
        "rationale": "Engaging Aussie ocean theme probing 'sh'.",
    }
    mock_step = {
        "transcript": "A big shark swam past the ship.",
        "accuracy": 0.96,
        "fluency": "fluent",
        "word_evaluations": [
            {"word": "shark", "outcome": "correct", "child_said": "shaak", "note": "Non-rhotic AU pronunciation"}
        ],
        "accent_notes": "Accepted non-rhotic 'shark' as completely correct for Australian English.",
        "evaluation_summary": "Noah read smoothly and handled 'sh' confidently.",
        "difficulty_decision": "harder",
        "next_level": 4,
        "next_skill_focus": "a_e",
        "next_sentence": "Jake made a big wave by the lake.",
        "next_target_words": ["jake", "made", "wave", "lake"],
        "generation_rationale": "Checking Magic-e long 'a' after strong 'sh' fluency.",
        "should_finish": False,
        "estimated_level": 4,
        "estimated_level_label": "Level 4 — Magic-e Long Vowels",
        "skill_estimates": {
            "cvc_bd": {"mastery_score": 0.92, "scaffold_level": 0, "note": "Solid CVC."},
            "sh": {"mastery_score": 0.88, "scaffold_level": 1, "note": "Fluent 'sh'."},
            "a_e": {"mastery_score": 0.50, "scaffold_level": 2, "note": "Testing next."},
        },
        "recommended_start_node": "u2_l1",
        "final_summary": "",
    }

    with (
        patch("backend.placement.judge.load_gemini_api_key", return_value="test-key"),
        patch("backend.placement._call_gemini_opening_sentence", return_value=(mock_opening, "gemini-helium")),
        patch("backend.placement._call_gemini_evaluate_and_generate", return_value=(mock_step, "gemini-helium")),
    ):
        start_res = isolated_client.post(
            "/api/profiles/noah/placement/start",
            json={"starting_hint": "some_reading", "target_turns": 5},
        )
        assert start_res.status_code == 200
        sess = start_res.json()
        assert sess["current_sentence"] == "A big shark swam past the ship."
        assert sess["model_id"] == "gemini-helium"

        turn_res = isolated_client.post(
            f"/api/profiles/noah/placement/{sess['session_id']}/turns",
            data={"duration_ms": "3500"},
            files={"file": ("noah.webm", b"audio-payload", "audio/webm")},
        )
        assert turn_res.status_code == 200
        data = turn_res.json()
        assert data["used_fallback"] is False
        assert data["turn"]["model_id"] == "gemini-helium"
        assert data["turn"]["transcript"] == "A big shark swam past the ship."
        assert "Non-rhotic" in data["turn"]["accent_notes"] or "non-rhotic" in data["turn"]["accent_notes"]
        assert data["session"]["current_sentence"] == "Jake made a big wave by the lake."
        assert data["session"]["recommended_start_node"] == "u2_l1"

        # Finalize applies u2_l1 unlock!
        comp_res = isolated_client.post(
            f"/api/profiles/noah/placement/{sess['session_id']}/complete",
            json={"apply_to_profile": True},
        )
        assert comp_res.status_code == 200
        assert comp_res.json()["applied_start_node"] == "u2_l1"

        map_res = isolated_client.get("/api/profiles/noah/map")
        nodes = {n["node_id"]: n for n in map_res.json()["nodes"]}
        assert nodes["u2_l1"]["status"] == "unlocked"
        assert nodes["u1_l1"]["status"] == "unlocked"
