"""Tests for one-time celebratory reward video unlocks, media Range serving, and E2E gallery flow."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from playwright.sync_api import sync_playwright

from backend import engine, reward_videos
from backend.curriculum import REWARD_VIDEOS
from backend.db import PROJECT_ROOT, db_session, init_db
from backend.server import _INITIALIZED_DB_PATHS, app
from tests.test_playwright_tablet import (
    NetworkAndErrorRecorder,
    _find_chromium_executable,
    _pick_ephemeral_port,
    _wait_for_health,
)


@pytest.fixture()
def reward_api_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_path = tmp_path / "readteach_rewards.db"
    clips_dir = tmp_path / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("READTEACH_DB_PATH", str(db_path))
    monkeypatch.setenv("READTEACH_CLIPS_DIR", str(clips_dir))
    monkeypatch.setenv("READTEACH_DISABLE_REWARD_ART", "1")
    monkeypatch.delenv("READTEACH_MEDIA_DIR", raising=False)
    monkeypatch.delenv("READTEACH_FRONTEND_DIST", raising=False)
    _INITIALIZED_DB_PATHS.clear()
    init_db(db_path)

    with TestClient(app) as client:
        yield client


def test_reward_videos_sequential_unlock_once_and_idempotency(reward_api_client: TestClient) -> None:
    total_videos = len(REWARD_VIDEOS)
    assert total_videos == 18

    # 0. Initial state: 0/total unlocked, locked entries hide media URLs
    map_resp = reward_api_client.get("/api/profiles/reader/map")
    assert map_resp.status_code == 200
    map_rv = map_resp.json()["reward_videos"]
    assert len(map_rv) == total_videos
    assert all(not item["unlocked"] and item["video_url"] is None and item["poster_url"] is None for item in map_rv)

    rv_resp = reward_api_client.get("/api/profiles/reader/reward-videos")
    assert rv_resp.status_code == 200
    assert rv_resp.json()["unlocked_count"] == 0
    assert rv_resp.json()["total_count"] == total_videos

    # 1. First lesson completion (mastered) unlocks #1
    s1 = reward_api_client.post("/api/profiles/reader/lessons/u1_l1/start", json={"resume": False}).json()
    c1 = reward_api_client.post(
        "/api/profiles/reader/lessons/u1_l1/complete",
        json={"session_id": s1["session_id"], "completion_mode": "mastered", "items_completed": 4, "items_total": 4},
    )
    assert c1.status_code == 200
    d1 = c1.json()
    assert d1["reward_video"] is not None
    assert d1["reward_video"]["video_id"] == REWARD_VIDEOS[0]["video_id"]
    assert d1["reward_video"]["unlocked"] is True
    assert d1["reward_video"]["remaining_count"] == total_videos - 1

    # Idempotent retry with same session_id returns #1 without consuming #2
    c1_retry = reward_api_client.post(
        "/api/profiles/reader/lessons/u1_l1/complete",
        json={"session_id": s1["session_id"], "completion_mode": "mastered", "items_completed": 4, "items_total": 4},
    )
    assert c1_retry.status_code == 200
    assert c1_retry.json()["reward_video"]["video_id"] == REWARD_VIDEOS[0]["video_id"]
    assert reward_api_client.get("/api/profiles/reader/reward-videos").json()["unlocked_count"] == 1

    # 2. Second lesson completion (effort_reward) unlocks #2
    s2 = reward_api_client.post("/api/profiles/reader/lessons/u1_l2/start", json={"resume": False}).json()
    c2 = reward_api_client.post(
        "/api/profiles/reader/lessons/u1_l2/complete",
        json={"session_id": s2["session_id"], "completion_mode": "effort_reward", "resume_index": 1, "items_completed": 1, "items_total": 4},
    )
    assert c2.status_code == 200
    d2 = c2.json()
    assert d2["reward_video"] is not None
    assert d2["reward_video"]["video_id"] == REWARD_VIDEOS[1]["video_id"]
    assert d2["reward_video"]["remaining_count"] == total_videos - 2

    # 3..N. Remaining lesson completions unlock #3..#total sequentially
    for idx in range(2, total_videos):
        resp = reward_api_client.post(
            "/api/profiles/reader/lessons/u1_l2/complete",
            json={
                "session_id": f"sess_unlock_{idx + 1}",
                "completion_mode": "mastered",
                "items_completed": 4,
                "items_total": 4,
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["reward_video"] is not None
        assert data["reward_video"]["video_id"] == REWARD_VIDEOS[idx]["video_id"]
        assert data["reward_video"]["remaining_count"] == total_videos - idx - 1

    # (N+1)th completion returns None (zero repeats!)
    c_extra = reward_api_client.post(
        "/api/profiles/reader/lessons/u1_l3/complete",
        json={"session_id": "sess_extra_none", "completion_mode": "mastered", "items_completed": 4, "items_total": 4},
    )
    assert c_extra.status_code == 200
    assert c_extra.json()["reward_video"] is None

    final_rv = reward_api_client.get("/api/profiles/reader/reward-videos").json()
    assert final_rv["unlocked_count"] == total_videos
    assert all(item["unlocked"] and item["video_url"] for item in final_rv["reward_videos"])


def test_reward_videos_media_and_range_serving(reward_api_client: TestClient) -> None:
    for rv in REWARD_VIDEOS:
        mp4_head = reward_api_client.head(rv["video_url"])
        assert mp4_head.status_code == 200
        assert mp4_head.headers.get("accept-ranges") == "bytes"

        mp4_range = reward_api_client.get(rv["video_url"], headers={"Range": "bytes=0-1023"})
        assert mp4_range.status_code == 206
        assert len(mp4_range.content) == 1024

        jpg_get = reward_api_client.get(rv["poster_url"])
        assert jpg_get.status_code == 200
        assert jpg_get.headers.get("content-type", "").startswith("image/jpeg")
        assert len(jpg_get.content) > 5000


def test_reward_videos_skip_missing_files_and_auto_refill(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Missing MP4s are never unlocked; running low triggers auto-refill and unlocks new videos."""
    db_path = tmp_path / "readteach_refill.db"
    clips_dir = tmp_path / "clips"
    media_dir = tmp_path / "media"
    rewards_dir = media_dir / "videos" / "rewards"
    clips_dir.mkdir(parents=True, exist_ok=True)
    rewards_dir.mkdir(parents=True, exist_ok=True)

    # Only place 2 curated videos on disk to simulate an almost-empty library
    for rv in REWARD_VIDEOS[:2]:
        (rewards_dir / f"{rv['video_id']}.mp4").write_bytes(b"\x00" * 4096)
        (rewards_dir / f"{rv['video_id']}.jpg").write_bytes(b"\xff\xd8" + b"\x00" * 1024)

    monkeypatch.setenv("READTEACH_DB_PATH", str(db_path))
    monkeypatch.setenv("READTEACH_CLIPS_DIR", str(clips_dir))
    monkeypatch.setenv("READTEACH_MEDIA_DIR", str(media_dir))
    monkeypatch.setenv("READTEACH_DISABLE_REWARD_ART", "1")
    monkeypatch.setenv("READTEACH_DISABLE_AUTO_REWARD_VIDEOS", "1")
    _INITIALIZED_DB_PATHS.clear()
    init_db(db_path)

    # 1) Only the 2 videos that exist on disk are visible/unlockable (missing ones skipped)
    initial = engine.get_reward_videos("reader")
    assert initial["total_count"] == 2
    assert initial["remaining_count"] == 2

    # 2) Completing 1st lesson unlocks #1 and signals low-watermark refill (1 <= 3 remaining)
    c1 = engine.complete_lesson(
        "reader",
        "u1_l1",
        session_id="sess_low_1",
        completion_mode="mastered",
        items_completed=4,
        items_total=4,
    )
    assert c1["reward_video"] is not None
    assert c1["reward_video"]["video_id"] == REWARD_VIDEOS[0]["video_id"]
    assert c1.get("_reward_video_needs_refill") is True

    # 3) Completing 2nd lesson unlocks #2 (now 0 remaining!)
    c2 = engine.complete_lesson(
        "reader",
        "u1_l1",
        session_id="sess_low_2",
        completion_mode="mastered",
        items_completed=4,
        items_total=4,
    )
    assert c2["reward_video"]["video_id"] == REWARD_VIDEOS[1]["video_id"]
    assert c2["reward_video"]["remaining_count"] == 0
    assert c2.get("_reward_video_needs_refill") is True

    # 4) Completing 3rd lesson before refill finishes returns None (never a 404 missing file!)
    c3 = engine.complete_lesson(
        "reader",
        "u1_l1",
        session_id="sess_low_3",
        completion_mode="mastered",
        items_completed=4,
        items_total=4,
    )
    assert c3["reward_video"] is None
    assert c3.get("_reward_video_needs_refill") is True

    # 5) Run auto-refill with a stubbed generator that writes valid fake mp4+jpg files
    generated_specs: list[dict[str, str]] = []

    def _fake_generator(spec, *, api_key, force=False, out_dir=None):
        target = out_dir or rewards_dir
        target.mkdir(parents=True, exist_ok=True)
        (target / f"{spec['video_id']}.mp4").write_bytes(b"\x00" * 8192)
        (target / f"{spec['video_id']}.jpg").write_bytes(b"\xff\xd8" + b"\x00" * 1024)
        generated_specs.append(spec)
        return {"video_id": spec["video_id"], "status": "generated"}

    refill_res = reward_videos.refill_reward_videos(
        "reader",
        target_unviewed=4,
        max_generate=4,
        generator_fn=_fake_generator,
        media_dir=media_dir,
    )
    assert refill_res["ok"] is True
    assert len(refill_res["generated_ids"]) == 4
    assert refill_res["unviewed_ready"] == 4
    assert len({s["subtitle"] for s in generated_specs}) == 4
    assert all("Reader" in s["title"] and "Reader" in s["prompt"] for s in generated_specs)

    # 6) Catalog now includes the 4 auto-generated videos and next lesson immediately unlocks one
    after = engine.get_reward_videos("reader")
    assert after["total_count"] == 6
    assert after["unlocked_count"] == 2
    assert after["remaining_count"] == 4

    c4 = engine.complete_lesson(
        "reader",
        "u1_l1",
        session_id="sess_after_refill_1",
        completion_mode="mastered",
        items_completed=4,
        items_total=4,
    )
    assert c4["reward_video"] is not None
    assert c4["reward_video"]["video_id"] == refill_res["generated_ids"][0]
    assert c4["reward_video"]["remaining_count"] == 3

    # 7) Verify API refill endpoint triggers background task when auto-gen is enabled
    monkeypatch.setenv("READTEACH_FORCE_AUTO_REWARD_VIDEOS", "1")
    called: list[str] = []
    monkeypatch.setattr(
        reward_videos,
        "refill_reward_videos_background",
        lambda cid, target_unviewed=5: called.append(cid),
    )
    with TestClient(app) as client:
        resp = client.post("/api/profiles/reader/reward-videos/refill")
        assert resp.status_code == 200
        body = resp.json()
        assert body["ok"] is True


def test_reward_videos_spacing_and_encore_replays(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reward movies respect spacing, prefer new videos, and cycle older ones as encores."""
    db_path = tmp_path / "readteach_spacing.db"
    clips_dir = tmp_path / "clips"
    media_dir = tmp_path / "media"
    rewards_dir = media_dir / "videos" / "rewards"
    clips_dir.mkdir(parents=True, exist_ok=True)
    rewards_dir.mkdir(parents=True, exist_ok=True)

    for rv in REWARD_VIDEOS[:2]:
        (rewards_dir / f"{rv['video_id']}.mp4").write_bytes(b"\x00" * 4096)
        (rewards_dir / f"{rv['video_id']}.webp").write_bytes(b"RIFF" + b"\x00" * 1024)

    monkeypatch.setenv("READTEACH_DB_PATH", str(db_path))
    monkeypatch.setenv("READTEACH_CLIPS_DIR", str(clips_dir))
    monkeypatch.setenv("READTEACH_MEDIA_DIR", str(media_dir))
    monkeypatch.setenv("READTEACH_DISABLE_REWARD_ART", "1")
    monkeypatch.setenv("READTEACH_DISABLE_AUTO_REWARD_VIDEOS", "1")
    _INITIALIZED_DB_PATHS.clear()
    init_db(db_path)

    with TestClient(app) as client:
        def _finish(idx: int):
            s = client.post("/api/profiles/reader/lessons/u1_l1/start", json={"resume": False}).json()
            r = client.post(
                "/api/profiles/reader/lessons/u1_l1/complete",
                json={
                    "session_id": s["session_id"],
                    "completion_mode": "mastered",
                    "items_completed": 4,
                    "items_total": 4,
                },
            )
            assert r.status_code == 200, idx
            return s["session_id"], r.json()

        # Lesson 1: shows new video #1
        s1, d1 = _finish(1)
        assert d1["reward_video"] is not None
        assert d1["reward_video"]["video_id"] == REWARD_VIDEOS[0]["video_id"]
        assert d1["reward_video"]["is_replay"] is False

        # Idempotent retry of lesson 1 returns the exact same video
        r1_retry = client.post(
            "/api/profiles/reader/lessons/u1_l1/complete",
            json={"session_id": s1, "completion_mode": "mastered", "items_completed": 4, "items_total": 4},
        ).json()
        assert r1_retry["reward_video"]["video_id"] == REWARD_VIDEOS[0]["video_id"]

        # Lesson 2: skipped for spacing
        _, d2 = _finish(2)
        assert d2["reward_video"] is None

        # Lesson 3: shows new video #2
        _, d3 = _finish(3)
        assert d3["reward_video"] is not None
        assert d3["reward_video"]["video_id"] == REWARD_VIDEOS[1]["video_id"]
        assert d3["reward_video"]["is_replay"] is False

        # Lesson 4: skipped for spacing
        _, d4 = _finish(4)
        assert d4["reward_video"] is None

        # Lesson 5: no new videos left -> encore replay of oldest (#1)
        _, d5 = _finish(5)
        assert d5["reward_video"] is not None
        assert d5["reward_video"]["video_id"] == REWARD_VIDEOS[0]["video_id"]
        assert d5["reward_video"]["is_replay"] is True

        # Lesson 6: skipped for spacing
        _, d6 = _finish(6)
        assert d6["reward_video"] is None

        # Lesson 7: encore replay rotates to #2
        _, d7 = _finish(7)
        assert d7["reward_video"] is not None
        assert d7["reward_video"]["video_id"] == REWARD_VIDEOS[1]["video_id"]
        assert d7["reward_video"]["is_replay"] is True

    # 8) Verify infinite non-repeating spec generator works well past base blueprints
    used: set[str] = set()
    for idx in range(25):
        spec = reward_videos.build_next_auto_video_spec("Reader", used, idx)
        assert spec["subtitle"].lower() not in used
        used.add(spec["subtitle"].lower())
        assert "no text or letters" in spec["prompt"].lower()
        assert "Reader" in spec["prompt"]


@pytest.fixture(scope="module")
def reward_e2e_server(tmp_path_factory: pytest.TempPathFactory):
    tmp_dir = tmp_path_factory.mktemp("readteach_reward_e2e")
    db_path = tmp_dir / "readteach_reward_e2e.db"
    clips_dir = tmp_dir / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)
    port = _pick_ephemeral_port(18099)
    base_url = f"http://127.0.0.1:{port}"

    env = os.environ.copy()
    env["READTEACH_DB_PATH"] = str(db_path)
    env["READTEACH_CLIPS_DIR"] = str(clips_dir)
    env["READTEACH_DISABLE_AUTO_TRANSCRIBE"] = "1"
    env["READTEACH_DISABLE_REWARD_ART"] = "1"
    env.pop("READTEACH_MEDIA_DIR", None)
    env.pop("READTEACH_FRONTEND_DIST", None)

    proc = subprocess.Popen(
        [
            sys.executable, "-m", "uvicorn", "backend.server:app",
            "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning",
        ],
        cwd=str(PROJECT_ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        _wait_for_health(base_url, proc)
        yield {"base_url": base_url}
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)


def test_reward_videos_e2e_unlock_and_gallery(reward_e2e_server: dict[str, str]) -> None:
    base_url = reward_e2e_server["base_url"]
    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            executable_path=_find_chromium_executable(p.chromium.executable_path),
        )
        context = browser.new_context(viewport={"width": 1024, "height": 768}, has_touch=True)
        page = context.new_page()
        recorder = NetworkAndErrorRecorder()
        recorder.attach(page)
        try:
            page.goto(base_url, wait_until="networkidle")
            page.locator('button[aria-label="Sound Theater"]').wait_for(state="visible", timeout=8000)

            total_videos = len(REWARD_VIDEOS)
            # Initially 0/total unlocked in Theater
            page.locator('button[aria-label="Sound Theater"]').tap()
            gallery = page.locator('[data-testid="reward-video-gallery"]')
            gallery.wait_for(state="visible", timeout=5000)
            assert gallery.get_by_text(f"0 / {total_videos} Unlocked").is_visible()
            assert page.locator('[data-testid="reward-video-unlocked"]').count() == 0
            assert page.locator('[data-testid="reward-video-locked"]').count() == total_videos
            page.locator('[role="dialog"][aria-label="Sound Theater"]').get_by_role("button", name="Close").tap()

            # Start u1_l1, skip intro video, then tap Finish & Celebrate (effort_reward)
            page.locator('button[data-node-id="u1_l1"]').tap()
            start_quest = page.locator('[role="dialog"]').get_by_role("button", name="Start Quest!")
            start_quest.wait_for(state="visible", timeout=5000)
            start_quest.tap()

            finish_btn = page.locator('[data-testid="finish-celebrate-btn"]')
            finish_btn.wait_for(state="visible", timeout=5000)
            finish_btn.tap()

            # Celebration video card appears and loads valid video metadata
            rv_card = page.locator('[data-testid="lesson-reward-video-card"]')
            rv_card.wait_for(state="visible", timeout=8000)
            assert rv_card.get_by_text(REWARD_VIDEOS[0]["title"]).is_visible()
            rv_video = rv_card.locator("video")
            page.wait_for_function(
                "el => el && el.readyState >= 1 && el.duration > 3",
                arg=rv_video.element_handle(),
                timeout=8000,
            )

            page.get_by_role("button", name="Back to Map").tap()
            badge = page.locator('[data-testid="reward-video-badge"]')
            badge.wait_for(state="visible", timeout=5000)
            assert badge.inner_text().strip() == "1"

            # Open Theater -> badge clears on open/re-check, shows 1 unlocked + (total - 1) locked
            page.locator('button[aria-label="Sound Theater"]').tap()
            gallery.wait_for(state="visible", timeout=5000)
            assert gallery.get_by_text(f"1 / {total_videos} Unlocked").is_visible()
            assert page.locator('[data-testid="reward-video-unlocked"]').count() == 1
            assert page.locator('[data-testid="reward-video-locked"]').count() == total_videos - 1

            # Play unlocked celebration movie in SoundVideoModal
            page.locator('[data-testid="reward-video-unlocked"]').first.tap()
            modal = page.locator(f'[role="dialog"][aria-label="{REWARD_VIDEOS[0]["title"]}"]')
            modal.wait_for(state="visible", timeout=5000)
            modal_video = modal.locator("video")
            page.wait_for_function(
                "el => el && el.readyState >= 1 && el.duration > 3",
                arg=modal_video.element_handle(),
                timeout=8000,
            )
            modal.get_by_role("button", name="Back to Map").tap()
            assert page.locator('[data-testid="reward-video-badge"]').count() == 0

            recorder.assert_zero_errors()
        finally:
            context.close()
            browser.close()
