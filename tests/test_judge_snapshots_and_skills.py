"""Tests for dynamic skill expansion, lossy WebP screen snapshots in Judge, and SRS breather gating."""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from backend import curriculum, db, judge, signals, solo, srs
from backend.db_firestore import FirestoreStore
from backend.server import app
from backend.store import SqliteStore
from tests.test_cloud_backend import FakeFirestoreClient


def _make_png_bytes(width: int = 1400, height: int = 900) -> bytes:
    img = Image.new("RGB", (width, height), color=(255, 240, 220))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture()
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("READTEACH_BACKEND", "sqlite")
    monkeypatch.setenv("READTEACH_STORAGE", "local")
    monkeypatch.setenv("READTEACH_AUTH_MODE", "none")
    monkeypatch.setenv("READTEACH_DB_PATH", str(tmp_path / "test.db"))
    monkeypatch.setenv("READTEACH_CLIPS_DIR", str(tmp_path / "clips"))
    monkeypatch.setenv("READTEACH_MEDIA_DIR", str(tmp_path / "media"))
    monkeypatch.setenv("READTEACH_DISABLE_REWARD_ART", "1")
    monkeypatch.setenv("READTEACH_DISABLE_AUTO_REWARD_VIDEOS", "1")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("READTEACH_GEMINI_ENV_PATH", str(tmp_path / "missing.env"))
    db.init_db()
    return tmp_path


# ---------------------------------------------------------------------------
# 1. Dynamic Skill Expansion Invariants (auto-fails when new content is missing)
# ---------------------------------------------------------------------------

def test_all_curriculum_skills_are_in_judge_schema_and_signals() -> None:
    """Any skill added to INITIAL_SKILLS or curriculum.NODES must auto-wire into Judge, Signals, and Solo."""
    initial_ids = [sid for sid, _, _ in db.INITIAL_SKILLS]
    node_skill_ids = {n["skill_id"] for n in curriculum.NODES}

    # Every node skill must be in INITIAL_SKILLS
    assert node_skill_ids.issubset(set(initial_ids))

    # Judge schema must accept adjustments for every skill in INITIAL_SKILLS
    schema_fields = set(judge.SkillAdjustmentsMapSchema.model_fields.keys())
    assert set(initial_ids) == schema_fields
    assert set(initial_ids) == set(judge.VALID_SKILL_IDS)

    # Every skill must map to >=1 canonical signal key that round-trips back to skill_id
    for sid in initial_ids:
        canon_sigs = signals.canonical_signals_for_skill(sid)
        assert canon_sigs, f"No canonical signals defined for skill {sid}"
        for sk in canon_sigs:
            assert sk in signals.CANONICAL_SIGNAL_KEYS, f"{sk} missing from CANONICAL_SIGNAL_KEYS"
            assert signals.signal_to_skill_id(sk) == sid, f"{sk} did not round-trip to {sid}"

    # Solo Play dynamic pools must include drills for every non-cvc unit skill in curriculum
    solo_signals = {
        *(sig for _, _, sig in solo._ALL_VOWEL_DOORS_TARGETS),
        *(sig for _, _, sig in solo._ALL_BUILDER_DOORS_TARGETS),
        *(sig for _, _, _, sig in solo._ALL_BUILDER_CHAINS),
    }
    solo_skills = {signals.signal_to_skill_id(sk) for sk in solo_signals}
    for sid in node_skill_ids:
        assert sid in solo_skills, f"Solo Play missing auto-derived drills for unit skill {sid}"


def test_infer_signals_does_not_pollute_bdg_or_short_i_for_chapter2_words() -> None:
    """Magic-e i_e, coda drops, and digraph misses must map cleanly without polluting b_d_g or short_vowel:i."""
    # rides -> ride: coda_attention ONLY, NOT letter_discrim:b_d_g or short_vowel:i
    sigs_rides = signals.infer_signals_from_word_error("rides", "ride")
    keys_rides = {k for k, _, _ in sigs_rides}
    assert "coda_attention" in keys_rides
    assert "letter_discrim:b_d_g" not in keys_rides
    assert "short_vowel:i" not in keys_rides

    # bite -> "bit -> bite": short_vs_long:i_e with clean contrast pair ["bite", "bit"]
    sigs_bite = signals.infer_signals_from_word_error("bite", "bit -> bite")
    assert any(k == "short_vs_long:i_e" and pairs == [["bite", "bit"]] for k, _, pairs in sigs_bite)
    assert all(k != "letter_discrim:b_d_g" for k, _, _ in sigs_bite)
    assert all(k != "short_vowel:i" for k, _, _ in sigs_bite)

    # pine -> "pin -> pine": short_vs_long:i_e
    sigs_pine = signals.infer_signals_from_word_error("pine", "pin -> pine")
    assert any(k == "short_vs_long:i_e" and pairs == [["pine", "pin"]] for k, _, pairs in sigs_pine)

    # bath -> "b-a-": digraph:th (NOT letter_discrim:b_d_g or short_vowel:a)
    sigs_bath = signals.infer_signals_from_word_error("bath", "b-a-")
    assert any(k == "digraph:th" for k, _, _ in sigs_bath)
    assert all(k != "letter_discrim:b_d_g" for k, _, _ in sigs_bath)

    # Actual b/d reversal (dig -> big) MUST still map to letter_discrim:b_d_g
    sigs_dig = signals.infer_signals_from_word_error("dig", "big -> dig")
    assert any(k == "letter_discrim:b_d_g" and pairs == [["dig", "big"]] for k, _, pairs in sigs_dig)


# ---------------------------------------------------------------------------
# 2. Lossy WebP Screen Snapshots: Upload, Serving, Firestore & Judge Multimodal
# ---------------------------------------------------------------------------

def test_snapshot_upload_converts_to_lossy_webp_and_serves(isolated_env: Path) -> None:
    client = TestClient(app)
    png_bytes = _make_png_bytes(1600, 1000)

    resp = client.post(
        "/api/profiles/reader/audio/snapshots",
        data={
            "session_id": "sess-snap-1",
            "node_id": "u5_l1",
            "context_type": "reading_session",
            "label": "Word Door: bike [bake, bit, bike]",
            "offset_ms": "95000",
            "chunk_index": "0",
            "client_snapshot_key": "sess-snap-1:item_5",
        },
        files={"file": ("screen.png", png_bytes, "image/png")},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["mime_type"] == "image/webp"
    assert body["file_path"].endswith(".webp")
    assert body["width"] <= 1024
    assert body["height"] <= 1024

    # Verify idempotent deduplication
    dup = client.post(
        "/api/profiles/reader/audio/snapshots",
        data={
            "session_id": "sess-snap-1",
            "node_id": "u5_l1",
            "context_type": "reading_session",
            "label": "Word Door: bike [bake, bit, bike]",
            "client_snapshot_key": "sess-snap-1:item_5",
        },
        files={"file": ("screen.png", png_bytes, "image/png")},
    )
    assert dup.status_code == 200
    assert dup.json()["deduplicated"] is True
    assert dup.json()["snapshot_id"] == body["snapshot_id"]

    # Verify serving returns valid lossy WebP bytes (RIFF...WEBP, not lossless VP8L)
    img_resp = client.get(body["image_url"])
    assert img_resp.status_code == 200
    assert img_resp.headers["content-type"] == "image/webp"
    raw = img_resp.content
    assert raw[:4] == b"RIFF" and raw[8:12] == b"WEBP"
    assert b"VP8L" not in raw[:24]


def test_judge_attaches_webp_snapshots_and_updates_chapter2_skills(
    isolated_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = TestClient(app)

    # Seed one audio clip + one screen snapshot for the same session
    clip_resp = client.post(
        "/api/profiles/reader/audio/clips",
        data={
            "session_id": "sess-u5-vis",
            "node_id": "u5_l1",
            "context_type": "reading_session",
            "expected_text": "[0:00] Word Door: bike [bake, bit, bike]",
            "duration_ms": "15000",
            "chunk_index": "0",
            "is_final": "1",
            "client_clip_key": "sess-u5-vis:0",
        },
        files={"file": ("clip.webm", b"\x1a\x45\xdf\xa3" + b"\x00" * 400, "audio/webm")},
    )
    assert clip_resp.status_code == 200

    snap_resp = client.post(
        "/api/profiles/reader/audio/snapshots",
        data={
            "session_id": "sess-u5-vis",
            "node_id": "u5_l1",
            "context_type": "reading_session",
            "label": "Word Door: bike [bake, bit, bike]",
            "offset_ms": "1000",
            "chunk_index": "0",
            "client_snapshot_key": "sess-u5-vis:snap0",
        },
        files={"file": ("screen.png", _make_png_bytes(800, 600), "image/png")},
    )
    assert snap_resp.status_code == 200
    snap_id = snap_resp.json()["snapshot_id"]

    # Record a trial on i_e so i_e has total_trials > 0
    with db.db_session() as conn:
        store = SqliteStore(conn)
        store.update_skill_state(
            "reader",
            "i_e",
            {"total_trials": 5, "correct_trials": 4, "mastery_score": 0.6, "scaffold_level": 3},
        )

    captured_contents: list[Any] = []
    captured_schema: list[Any] = []

    class _FakeModels:
        def generate_content(self, *, model: str, contents: list[Any], config: Any) -> Any:
            captured_contents.extend(contents)
            captured_schema.append(config.response_schema)
            payload = {
                "summary_text": "Reader decoded bake and bike cleanly after checking the screenshot!",
                "skill_adjustments": {
                    "i_e": {
                        "extra_rep_weight": 1.35,
                        "recommended_scaffold": 2,
                        "note": "Ready to fade i_e guides to level 2.",
                    },
                    "th": {
                        "extra_rep_weight": 1.1,
                        "recommended_scaffold": 2,
                        "note": "Decoded path cleanly.",
                    },
                },
                "recommended_words": ["kite", "bike", "pine"],
                "phonetic_signals": [
                    {
                        "signal_key": "short_vs_long:i_e",
                        "category": "short_vs_long",
                        "severity": 0.55,
                        "error_pattern": "Needed brief cue on magic-e i_e.",
                        "evidence_words": ["bike", "pine"],
                        "contrast_pairs": [["pin", "pine"]],
                    }
                ],
                "word_observations": [
                    {
                        "word": "bike",
                        "skill_id": "i_e",
                        "outcome": "self_corrected",
                        "child_said": "bick -> bike",
                        "note": "Self-corrected bike.",
                    },
                    {
                        "word": "path",
                        "skill_id": "th",
                        "outcome": "independent",
                        "child_said": "path",
                        "note": "Read path independently.",
                    },
                ],
                "ready_to_advance": False,
                "mastery_rationale": "Keep building i_e fluency.",
            }
            return type("Resp", (), {"text": json.dumps(payload)})()

    class _FakeGenAIClient:
        def __init__(self, api_key: str) -> None:
            self.models = _FakeModels()

    monkeypatch.setenv("GEMINI_API_KEY", "test-fake-key")
    monkeypatch.setattr(judge.genai, "Client", _FakeGenAIClient)

    result = judge.run_judgment("reader")
    assert "i_e" in result["skill_adjustments"]
    assert result["skill_adjustments"]["i_e"]["recommended_scaffold"] == 2
    assert "th" in result["skill_adjustments"]

    # Verify both audio/webm and image/webp parts were passed to Gemini
    mime_types = [
        getattr(getattr(part, "inline_data", None), "mime_type", None)
        for part in captured_contents
        if hasattr(part, "inline_data") and part.inline_data is not None
    ]
    assert "audio/webm" in mime_types
    assert "image/webp" in mime_types

    # Verify snapshot was marked judged=1 and i_e skill_state updated to scaffold 2
    with db.db_session() as conn:
        store = SqliteStore(conn)
        unjudged = store.list_session_snapshots("reader", judged=0)
        assert all(s["id"] != snap_id for s in unjudged)
        ie_skill = store.get_skill_state("reader", "i_e")
        assert ie_skill is not None
        assert int(ie_skill["scaffold_level"]) == 2
        assert abs(float(ie_skill["extra_rep_weight"]) - 1.35) < 1e-6


def test_firestore_store_session_snapshots_roundtrip() -> None:
    store = FirestoreStore(FakeFirestoreClient())
    store.ensure_seeded()
    store.insert_session_snapshot(
        "reader",
        {
            "id": "snap-fs-1",
            "session_id": "sess-fs",
            "node_id": "u5_l1",
            "context_type": "reading_session",
            "label": "Word Door: kite",
            "offset_ms": 1200,
            "chunk_index": 0,
            "file_path": "clips/reader/screens/snap-fs-1.webp",
            "image_url": "/api/clips/reader/screens/snap-fs-1.webp",
            "mime_type": "image/webp",
            "width": 1024,
            "height": 640,
            "byte_size": 24000,
            "client_snapshot_key": "sess-fs:0",
            "judged": 0,
            "created_at": "2026-12-28T22:00:00+00:00",
        },
    )
    found = store.get_session_snapshot_by_client_key("reader", "sess-fs:0")
    assert found is not None and found["id"] == "snap-fs-1"
    unjudged = store.list_session_snapshots("reader", session_id="sess-fs", judged=0)
    assert len(unjudged) == 1
    store.update_session_snapshot("reader", "snap-fs-1", {"judged": 1})
    assert store.list_session_snapshots("reader", session_id="sess-fs", judged=0) == []


# ---------------------------------------------------------------------------
# 3. SRS Breather Gating & SRS Completion Judge Chaining
# ---------------------------------------------------------------------------

def test_srs_breather_gating_rejects_helped_lapsed_cards() -> None:
    """Cards like 'said' (last_rating='helped', lapse_count>=1) must NEVER be picked as breathers."""
    cards_by_id: dict[str, dict[str, Any]] = {
        "card_mat": {
            "card_id": "card_mat", "word": "mat", "card_type": "phonics", "skill_id": "cvc_bd",
            "scaffold_level": 0, "stability_days": 14.0, "streak": 4, "lapse_count": 0,
            "total_reviews": 5, "last_rating": "got_it", "is_due": False,
        },
        "card_s": {
            "card_id": "card_s", "word": "s", "card_type": "phonics", "skill_id": "cvc_bd",
            "scaffold_level": 0, "stability_days": 20.0, "streak": 4, "lapse_count": 0,
            "total_reviews": 4, "last_rating": "got_it", "is_due": False,
        },
        "card_m": {
            "card_id": "card_m", "word": "m", "card_type": "phonics", "skill_id": "cvc_bd",
            "scaffold_level": 0, "stability_days": 20.0, "streak": 4, "lapse_count": 0,
            "total_reviews": 4, "last_rating": "got_it", "is_due": False,
        },
        "card_pot": {
            "card_id": "card_pot", "word": "pot", "card_type": "phonics", "skill_id": "cvc_bd",
            "scaffold_level": 0, "stability_days": 18.0, "streak": 5, "lapse_count": 0,
            "total_reviews": 5, "last_rating": "got_it", "is_due": False,
        },
        "card_chop": {
            "card_id": "card_chop", "word": "chop", "card_type": "phonics", "skill_id": "ch",
            "scaffold_level": 3, "stability_days": 1.0, "streak": 0, "lapse_count": 4,
            "total_reviews": 5, "last_rating": "tricky", "is_due": True,
        },
        "card_blue": {
            "card_id": "card_blue", "word": "blue", "card_type": "sight", "skill_id": "sight",
            "scaffold_level": 0, "stability_days": 1.0, "streak": 0, "lapse_count": 19,
            "total_reviews": 22, "last_rating": "tricky", "is_due": True,
        },
        "card_one": {
            "card_id": "card_one", "word": "one", "card_type": "sight", "skill_id": "sight",
            "scaffold_level": 0, "stability_days": 1.0, "streak": 0, "lapse_count": 17,
            "total_reviews": 19, "last_rating": "tricky", "is_due": True,
        },
        "card_said": {
            "card_id": "card_said", "word": "said", "card_type": "sight", "skill_id": "sight",
            "scaffold_level": 0, "stability_days": 3.0, "streak": 0, "lapse_count": 1,
            "total_reviews": 4, "last_rating": "helped", "is_due": True,
        },
        "card_cape": {
            "card_id": "card_cape", "word": "cape", "card_type": "phonics", "skill_id": "a_e",
            "scaffold_level": 3, "stability_days": 1.0, "streak": 0, "lapse_count": 5,
            "total_reviews": 8, "last_rating": "tricky", "is_due": True,
        },
    }

    assert srs._is_effortful_card(cards_by_id["card_said"]) is True
    assert srs._is_breather_card(cards_by_id["card_said"]) is False
    assert srs._is_anchor_card(cards_by_id["card_said"]) is False
    assert srs._is_breather_card(cards_by_id["card_pot"]) is True

    # Simulate an LLM deck stacking chop, blue, one, said (claiming said is 'interleave')
    raw_plan = {
        "diagnosis_summary": "test",
        "parent_tip": "test",
        "pattern_clusters": [],
        "deck": [
            {"card_id": "card_mat", "role": "warmup", "target_scaffold": 0, "rationale": "anchor"},
            {"card_id": "card_chop", "role": "target", "target_scaffold": 3, "rationale": "ch"},
            {"card_id": "card_blue", "role": "sight_drill", "target_scaffold": 0, "rationale": "sight"},
            {"card_id": "card_one", "role": "sight_drill", "target_scaffold": 0, "rationale": "sight"},
            {"card_id": "card_said", "role": "interleave", "target_scaffold": 0, "rationale": "breather"},
            {"card_id": "card_cape", "role": "target", "target_scaffold": 3, "rationale": "magic-e"},
            {"card_id": "card_s", "role": "anchor", "target_scaffold": 0, "rationale": "anchor"},
            {"card_id": "card_m", "role": "cooldown", "target_scaffold": 0, "rationale": "cooldown"},
        ],
    }

    guarded = srs._apply_deck_guardrails(raw_plan, cards_by_id)
    deck = guarded["deck"]

    # Never >2 consecutive effortful cards (tricky OR helped-with-lapses)
    consec = 0
    for item in deck:
        card = cards_by_id[item["card_id"]]
        if srs._is_effortful_card(card):
            consec += 1
            assert consec <= 2, f"Found >2 consecutive effortful cards in {[d['card_id'] for d in deck]}"
        else:
            consec = 0
        # And 'said' must never keep role 'interleave' or 'anchor'
        if item["card_id"] == "card_said":
            assert item["role"] not in ("interleave", "anchor", "warmup", "cooldown")


def test_srs_complete_chains_judge_before_plan_generation(
    isolated_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = TestClient(app)
    deck_resp = client.get("/api/profiles/reader/srs/deck")
    assert deck_resp.status_code == 200
    deck_data = deck_resp.json()

    call_order: list[str] = []

    def _fake_judge(child_id: str) -> dict[str, Any]:
        call_order.append(f"judge:{child_id}")
        return {"id": 99}

    def _fake_plan(child_id: str, use_llm: bool = True) -> dict[str, Any]:
        call_order.append(f"srs_plan:{child_id}:{use_llm}")
        return {"plan_id": 99}

    monkeypatch.setattr(judge, "run_judgment", _fake_judge)
    monkeypatch.setattr(srs, "generate_srs_plan", _fake_plan)

    done_resp = client.post(
        "/api/profiles/reader/srs/complete",
        json={
            "plan_id": deck_data["plan_id"],
            "session_id": deck_data["session_id"],
            "completion_mode": "full",
            "cards_completed": len(deck_data["cards"]),
        },
    )
    assert done_resp.status_code == 200
    assert call_order == ["judge:reader", "srs_plan:reader:True"]


def test_build_prior_analysis_history_compacts_older_and_skips_fallbacks() -> None:
    rows: list[dict[str, Any]] = []
    # 12 non-fallback judgments across 4 weeks + 1 offline fallback
    dates = [
        "2026-11-02T10:00:00+00:00",  # W45
        "2026-11-04T10:00:00+00:00",  # W45
        "2026-11-10T10:00:00+00:00",  # W46
        "2026-11-12T10:00:00+00:00",  # W46
        "2026-11-17T10:00:00+00:00",  # W47
        "2026-11-19T10:00:00+00:00",  # W47
        "2026-11-24T10:00:00+00:00",  # W48
        "2026-11-25T10:00:00+00:00",  # W48
        "2026-11-26T10:00:00+00:00",  # W48
        "2026-11-27T10:00:00+00:00",  # W48
        "2026-11-28T10:00:00+00:00",  # W48
        "2026-11-29T10:00:00+00:00",  # W48
    ]
    for idx, ts in enumerate(dates, start=1):
        rows.append(
            {
                "id": idx,
                "created_at": ts,
                "summary_text": f"Summary {idx}: Steady decoding practice with focus on word {idx}.",
                "mastery_rationale": f"Rationale {idx}",
                "ready_to_advance": 1 if idx in (2, 11) else 0,
                "phonetic_signals_json": json.dumps(
                    [{"signal_key": "short_vs_long:i_e" if idx % 2 == 0 else "letter_discrim:b_d_g"}]
                ),
                "recommended_words_json": json.dumps(["pine", "kite"] if idx % 2 == 0 else ["bad", "dig"]),
                "raw_response": '{"ok": true}',
            }
        )
    # Offline fallback row should be ignored
    rows.append(
        {
            "id": 99,
            "created_at": "2026-11-29T12:00:00+00:00",
            "summary_text": "Offline heuristic fallback summary.",
            "raw_response": '{"fallback_reason": "missing_api_key"}',
        }
    )

    hist = judge.build_prior_analysis_history(rows, recent_limit=5, max_compacted_buckets=2)
    assert hist["total_prior_analyses"] == 12
    assert len(hist["recent_summaries"]) == 5
    assert [r["id"] for r in hist["recent_summaries"]] == [8, 9, 10, 11, 12]
    assert hist["recent_summaries"][-1]["date"] == "2026-11-29"
    assert hist["recent_summaries"][-2]["ready_to_advance"] is True

    # 3 older weeks (W45, W46, W47) + W48 partial folded into max_compacted_buckets=2:
    # first bucket is "earlier", last bucket is latest older week (2026-W48)
    compacted = hist["compacted_older_summaries"]
    assert len(compacted) == 2
    assert compacted[0]["period"] == "earlier"
    assert compacted[0]["analysis_count"] == 6
    assert compacted[0]["ready_to_advance_count"] == 1
    assert compacted[0]["date_range"] == "2026-11-02 to 2026-11-19"
    assert compacted[1]["period"] == "2026-W48"
    assert compacted[1]["analysis_count"] == 1
    assert "2026-11-24:" in compacted[1]["digest"]
    assert "Offline heuristic fallback" not in json.dumps(hist)


def test_run_judgment_feeds_prior_analysis_history_into_prompt(
    isolated_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with db.db_session() as conn:
        store = SqliteStore(conn)
        store.insert_llm_judgment(
            "reader",
            {
                "created_at": "2026-12-20T10:00:00+00:00",
                "model_id": judge.JUDGE_MODEL,
                "summary_text": "Reader decoded sh words strongly and started i_e.",
                "skill_adjustments_json": "{}",
                "recommended_words_json": json.dumps(["pine", "bike"]),
                "raw_response": '{"ok": true}',
                "phonetic_signals_json": json.dumps([{"signal_key": "short_vs_long:i_e"}]),
                "word_observations_json": "[]",
                "ready_to_advance": 0,
                "mastery_rationale": "Needs more i_e reps.",
            },
        )

    captured_prompt: list[str] = []

    class _FakeModels:
        def generate_content(self, *, model: str, contents: list[Any], config: Any) -> Any:
            captured_prompt.append(str(contents[0]))
            payload = {
                "summary_text": "Trend-aware summary noting steady progress.",
                "skill_adjustments": {},
                "recommended_words": ["pine", "kite"],
                "phonetic_signals": [],
                "word_observations": [],
                "ready_to_advance": False,
                "mastery_rationale": "Continuing i_e practice.",
            }
            return type("_Resp", (), {"text": json.dumps(payload)})()

    class _FakeClient:
        def __init__(self, api_key: str) -> None:
            self.models = _FakeModels()

    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(judge.genai, "Client", _FakeClient)

    result = judge.run_judgment("reader")
    assert result["summary_text"] == "Trend-aware summary noting steady progress."
    assert len(captured_prompt) == 1
    prompt_text = captured_prompt[0]
    assert "prior_analysis_history" in prompt_text
    assert "Reader decoded sh words strongly and started i_e." in prompt_text
    assert "2026-12-20" in prompt_text
    assert "tired, distracted" in prompt_text
    assert "do NOT overfit" in prompt_text

