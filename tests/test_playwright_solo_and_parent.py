"""Playwright tablet E2E verification for Solo Lock, Reader Solo Corner, and Finish & Celebrate effort-only rewards."""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import sync_playwright

from tests.test_playwright_tablet import (
    PROJECT_ROOT,
    NetworkAndErrorRecorder,
    _find_chromium_executable,
    _pick_ephemeral_port,
    _wait_for_health,
)

VERIFY_SCREENSHOT_DIR = Path(
    os.environ.get(
        "READTEACH_VERIFY_SCREENSHOT_DIR",
        "/home/user/.gemini/antigravity-cli/brain/bc3b25aa-2ab1-42c4-9977-783501f0eec5/scratch",
    )
)


@pytest.fixture(scope="module")
def solo_live_server(tmp_path_factory: pytest.TempPathFactory):
    tmp_dir = tmp_path_factory.mktemp("readteach_solo_e2e")
    db_path = tmp_dir / "readteach_solo.db"
    clips_dir = tmp_dir / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)

    port = _pick_ephemeral_port(18096)
    base_url = f"http://127.0.0.1:{port}"

    env = os.environ.copy()
    env["READTEACH_DB_PATH"] = str(db_path)
    env["READTEACH_CLIPS_DIR"] = str(clips_dir)
    env["READTEACH_DISABLE_AUTO_TRANSCRIBE"] = "1"
    env.pop("READTEACH_MEDIA_DIR", None)
    env.pop("READTEACH_FRONTEND_DIST", None)

    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "backend.server:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--log-level",
            "warning",
        ],
        cwd=str(PROJECT_ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        _wait_for_health(base_url, proc)
        # Seed pre-buffered ready scratch reward rows pointing to existing local art for instant ScratchRevealCanvas test
        conn = sqlite3.connect(str(db_path))
        for idx, img in enumerate(
            (
                "/api/media/art/silly/silly_u1_fish_shop.png",
                "/api/media/art/silly/silly_u1_pip_shell.png",
                "/api/media/art/silly/silly_u2_pam_cake.png",
            ),
            start=1,
        ):
            conn.execute(
                """
                INSERT INTO srs_rewards (
                    id, child_id, session_id, words_json, prompt,
                    image_url, caption, status, reward_source, created_at
                ) VALUES (?, 'reader', '', '["dish","dash"]', 'test', ?, ?, 'ready', 'srs_round', '2026-12-13T17:00:00+00:00')
                """,
                (f"buf_e2e_{idx}", img, f"Surprise Picture #{idx}!"),
            )
        conn.commit()
        conn.close()
        yield {"base_url": base_url, "db_path": db_path}
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=3)


def _wait_solo_item_ready(page, item: dict[str, Any]) -> None:
    if item["kind"] == "vowel_slot":
        expected_prompt = "Pop in the missing vowel!"
        selector = f'button[data-vowel-option="{item["target_vowel"]}"]'
    elif item.get("variant") == "sight_treasure":
        expected_prompt = "Tap the matching treasure word!"
        selector = f'button[data-solo-choice="{item["target_word"]}"]'
    else:
        expected_prompt = "Tap the magic door!"
        selector = f'button[data-solo-choice="{item["target_word"]}"]'

    page.wait_for_function(
        """([promptText, sel]) => {
            const txt = document.body.innerText;
            const hasNext = Array.from(document.querySelectorAll('button')).some(
                (b) => b.innerText.trim() === 'Next'
            );
            return !hasNext && !txt.includes('Listen closely...') && txt.includes(promptText) && Boolean(document.querySelector(sel));
        }""",
        arg=[expected_prompt, selector],
        timeout=6000,
    )


def test_solo_lock_solo_games_and_effort_celebration_non_advancement(
    solo_live_server: dict[str, Any],
) -> None:
    base_url = solo_live_server["base_url"]
    recorder = NetworkAndErrorRecorder()
    VERIFY_SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as p:
        executable = _find_chromium_executable(p.chromium.executable_path)
        browser = p.chromium.launch(executable_path=executable, headless=True)
        context = browser.new_context(
            viewport={"width": 1280, "height": 800},
            has_touch=True,
            is_mobile=False,
        )
        page = context.new_page()
        recorder.attach(page)

        try:
            page.goto(base_url, wait_until="networkidle")
            page.locator('button[data-node-id="u1_l1"]').wait_for(state="visible", timeout=10000)
            page.screenshot(path=str(VERIFY_SCREENSHOT_DIR / "verify_world_map.png"), full_page=False)

            # 1. Solo Lock: 1-tap locks Trail & Word Cards; 1s hold unlocks
            lock_btn = page.locator('[data-testid="solo-lock-btn"]')
            lock_btn.tap()
            assert lock_btn.get_attribute("aria-pressed") == "true"

            page.locator('button[data-node-id="u1_l1"]').tap()
            page.get_by_text("Save for Together Time! Tap Solo Play below!", exact=False).wait_for(
                state="visible", timeout=3000
            )
            assert page.locator('button[data-node-id="u1_l1"]').is_visible()

            lbox = lock_btn.bounding_box()
            assert lbox is not None
            page.mouse.move(lbox["x"] + lbox["width"] / 2, lbox["y"] + lbox["height"] / 2)
            page.mouse.down()
            page.wait_for_timeout(1200)
            page.mouse.up()
            assert lock_btn.get_attribute("aria-pressed") == "false"

            # 2. Open Reader Solo Corner & play Vowel Pop! (5-item burst -> Rainbow Gem + ScratchRevealCanvas)
            page.locator('[data-testid="solo-play-btn"]').tap()
            solo_dialog = page.locator('[role="dialog"][aria-label="Reader Solo Corner"]')
            solo_dialog.wait_for(state="visible", timeout=5000)
            page.wait_for_timeout(150)
            page.screenshot(path=str(VERIFY_SCREENSHOT_DIR / "verify_solo_hub.png"), full_page=False)

            with page.expect_response(
                lambda r: r.url.endswith("/api/profiles/reader/solo/sessions/start") and r.status == 200
            ) as vowel_start_info:
                solo_dialog.locator('[data-testid="solo-game-vowel_pop"]').tap()

            vowel_data = vowel_start_info.value.json()
            assert len(vowel_data["items"]) == 5

            captured_vowel_shot = False
            for idx, item in enumerate(vowel_data["items"]):
                _wait_solo_item_ready(page, item)
                if not captured_vowel_shot and item["kind"] == "vowel_slot":
                    page.screenshot(
                        path=str(VERIFY_SCREENSHOT_DIR / "verify_vowel_pop.png"),
                        full_page=False,
                    )
                    captured_vowel_shot = True

                if item["kind"] == "vowel_slot":
                    target_v = item["target_vowel"]
                    page.locator(f'button[data-vowel-option="{target_v}"]').tap()
                else:
                    target_w = item["target_word"]
                    target_btn = page.locator(f'button[data-solo-choice="{target_w}"]')
                    expected_scaffold = str(item["choices"][0]["word_token"]["scaffold_level"])
                    assert target_btn.locator("[data-word]").get_attribute("data-scaffold") == expected_scaffold
                    target_btn.tap()

                next_btn = page.get_by_role("button", name="Next")
                next_btn.wait_for(state="visible", timeout=4000)
                if next_btn.is_visible():
                    try:
                        next_btn.click(timeout=1000)
                    except Exception:
                        pass

            page.get_by_text("+1 Rainbow Gem!", exact=False).wait_for(state="visible", timeout=5000)
            page.locator("[data-revealed][data-locked]").wait_for(state="visible", timeout=4000)
            page.get_by_role("button", name="Play Shelf").tap()

            # 3. Play Treasure Words (sight_pop) -> verify main-trail Stars stays 0 while solo_stars increments
            page.locator('[data-testid="solo-play-btn"]').tap()
            solo_dialog = page.locator('[role="dialog"][aria-label="Reader Solo Corner"]')
            solo_dialog.wait_for(state="visible", timeout=5000)

            with page.expect_response(
                lambda r: r.url.endswith("/api/profiles/reader/solo/sessions/start") and r.status == 200
            ) as sight_start_info:
                solo_dialog.locator('[data-testid="solo-game-sight_pop"]').tap()

            sight_data = sight_start_info.value.json()
            assert len(sight_data["items"]) == 5

            captured_sight_shot = False
            for idx, item in enumerate(sight_data["items"]):
                _wait_solo_item_ready(page, item)
                if not captured_sight_shot:
                    page.screenshot(
                        path=str(VERIFY_SCREENSHOT_DIR / "verify_treasure_words.png"),
                        full_page=False,
                    )
                    captured_sight_shot = True

                target_w = item["target_word"]
                page.locator(f'button[data-solo-choice="{target_w}"]').tap()
                next_btn = page.get_by_role("button", name="Next")
                next_btn.wait_for(state="visible", timeout=4000)
                if next_btn.is_visible():
                    try:
                        next_btn.click(timeout=1000)
                    except Exception:
                        pass

            page.get_by_text("+1 Rainbow Gem!", exact=False).wait_for(state="visible", timeout=5000)
            page.get_by_text("(2 Total)", exact=False).wait_for(state="visible", timeout=4000)
            page.get_by_role("button", name="Play Shelf").tap()

            # Main-trail Golden Stars must STILL be 0 after 2 completed solo bursts!
            assert page.locator('[aria-label="Stars earned: 0"]').is_visible()

            # 4. Effort-Only Finish & Celebrate in u1_l1 must reward effort WITHOUT advancing u1_l2
            with page.expect_response(
                lambda r: r.url.endswith("/api/profiles/reader/lessons/u1_l1/start") and r.status == 200
            ) as lesson_start_info:
                page.locator('button[data-node-id="u1_l1"]').tap()

            lesson_data = lesson_start_info.value.json()
            start_quest = page.locator('[role="dialog"]').get_by_role("button", name="Start Quest!")
            start_quest.wait_for(state="visible", timeout=5000)
            start_quest.tap()
            start_quest.wait_for(state="hidden", timeout=4000)

            # Complete just 1 Switch-It item, then tap Finish & Celebrate
            first_item = lesson_data["items"][0]
            assert first_item["activity_type"] == "switch_it"
            for slot_i, g in enumerate(first_item["target_graphemes"]):
                slot_btn = page.locator(f'button[data-elkonin-slot="{slot_i}"]')
                if "empty" not in (slot_btn.get_attribute("aria-label") or ""):
                    continue
                tile_btn = page.locator(f'button[data-tile="{g}"]').first
                tbox = tile_btn.bounding_box()
                assert tbox is not None
                page.mouse.click(tbox["x"] + tbox["width"] / 2, tbox["y"] + tbox["height"] / 2)

            slider = page.locator('[data-testid="sound-slider"][data-mode="word"]')
            slider.wait_for(state="visible", timeout=4000)
            track = slider.locator('[role="slider"]').bounding_box()
            assert track is not None
            page.mouse.move(track["x"] + 28, track["y"] + track["height"] / 2)
            page.mouse.down()
            page.mouse.move(track["x"] + track["width"] - 14, track["y"] + track["height"] / 2, steps=12)
            page.mouse.up()
            page.get_by_text("2 / ", exact=False).wait_for(state="visible", timeout=4000)

            with page.expect_response(
                lambda r: r.url.endswith("/api/profiles/reader/lessons/u1_l1/complete") and r.status == 200
            ) as effort_comp_info:
                page.locator('[data-testid="finish-celebrate-btn"]').tap()

            effort_comp = effort_comp_info.value.json()
            assert effort_comp["advanced"] is False
            assert effort_comp["mastered"] is False
            assert effort_comp["effort_reward"] is True
            assert effort_comp["stars_earned"] == 0
            assert effort_comp["next_node_id"] is None
            assert effort_comp["resume_index"] == 1
            assert effort_comp["reward"]["reward_type"] == "effort_celebration"

            page.get_by_text("+1 Rainbow Gem!", exact=False).wait_for(state="visible", timeout=5000)
            page.get_by_role("button", name="Back to Map").tap()

            # u1_l1 stays unlocked (with bookmark pip), u1_l2 stays locked, Stars earned stays 0!
            u1_l1_btn = page.locator('button[data-node-id="u1_l1"]')
            u1_l1_btn.wait_for(state="visible", timeout=5000)
            assert u1_l1_btn.get_attribute("data-status") == "unlocked"
            assert page.locator('button[data-node-id="u1_l2"]').get_attribute("data-status") == "locked"
            assert u1_l1_btn.locator('[aria-label="Saved spot"]').is_visible()
            assert page.locator('[aria-label="Stars earned: 0"]').is_visible()

            # 5. Showtime u1_show effort-only Finish & Celebrate verification (via API unlock u1_show on sandbox)
            page.request.post(
                f"{base_url}/api/profiles/sandbox/lab/skills/sh",
                data=json.dumps({"unlock_node_id": "u1_show"}),
                headers={"Content-Type": "application/json"},
            )
            page.evaluate("() => window.localStorage.setItem('readquest_active_child', 'sandbox')")
            page.reload(wait_until="networkidle")
            page.locator('button[data-node-id="u1_show"]').wait_for(state="visible", timeout=6000)
            page.locator('button[data-node-id="u1_show"]').tap()
            page.get_by_role("button", name="Open Curtain").tap()
            page.get_by_role("button", name="Got it").wait_for(state="visible", timeout=5000)
            page.get_by_role("button", name="Got it").tap()
            page.wait_for_timeout(150)
            page.screenshot(
                path=str(VERIFY_SCREENSHOT_DIR / "verify_showtime_parent.png"),
                full_page=False,
            )

            with page.expect_response(
                lambda r: r.url.endswith("/api/profiles/sandbox/lessons/u1_show/complete") and r.status == 200
            ) as show_effort_info:
                page.locator('[data-testid="finish-celebrate-btn"]').tap()

            show_effort = show_effort_info.value.json()
            assert show_effort["advanced"] is False
            assert show_effort["next_node_id"] is None
            assert show_effort["stars_earned"] == 0
            page.get_by_role("button", name="Back to Map").tap()
            page.locator('button[data-node-id="u1_show"]').wait_for(state="visible", timeout=5000)
            assert page.locator('button[data-node-id="u1_show"]').get_attribute("data-status") == "unlocked"
            assert page.locator('button[data-node-id="u2_l1"]').get_attribute("data-status") == "locked"

            recorder.assert_zero_errors()
        finally:
            context.close()
            browser.close()
