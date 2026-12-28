"""Playwright tablet-landscape (1280x800 & 900x600, touch enabled) end-to-end test suite.

Exercises the full ReadQuest Chapter 1 PWA against a real uvicorn FastAPI server
using isolated temporary SQLite DB and audio clips directories while serving real
generated media assets (`data/media/`) and production frontend bundle (`frontend/dist/`).
"""

from __future__ import annotations

import io
import json
import math
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import time
import urllib.error
import urllib.request
import wave
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Locator, Page, Response, sync_playwright

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DOUBLE_PUNCT_RE = re.compile(r"!!|(?<!\.)\.\.(?!\.)|\?\?|,,|!\.|\.\!")


def _pick_ephemeral_port(preferred: int = 18094) -> int:
    """Return preferred port if free, otherwise ask the OS for an ephemeral free port."""
    for candidate in (preferred, 0):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind(("127.0.0.1", candidate))
                return int(sock.getsockname()[1])
            except OSError:
                continue
    raise RuntimeError("Could not allocate an ephemeral port")


def _find_chromium_executable(default_path: str | None) -> str | None:
    """Resolve an installed Chromium binary when Playwright's pinned revision isn't present."""
    if default_path and Path(default_path).is_file():
        return default_path

    cache_root = Path.home() / ".cache" / "ms-playwright"
    if cache_root.is_dir():
        for pattern in (
            "chromium-*/chrome-linux*/chrome",
            "chromium_headless_shell-*/chrome-headless-shell-linux*/chrome-headless-shell",
            "chromium_headless_shell-*/chrome-linux/headless_shell",
        ):
            matches = sorted(cache_root.glob(pattern), reverse=True)
            for match in matches:
                if match.is_file() and os.access(match, os.X_OK):
                    return str(match)

    for binary in ("google-chrome", "chromium", "chromium-browser", "/snap/bin/chromium"):
        resolved = shutil.which(binary) if not binary.startswith("/") else binary
        if resolved and Path(resolved).is_file() and os.access(resolved, os.X_OK):
            return resolved
    return None


def _make_synthetic_wav_bytes(duration_sec: float = 0.25, freq_hz: float = 440.0) -> bytes:
    """Generate a tiny valid 16kHz mono PCM WAV file in memory."""
    sample_rate = 16000
    n_samples = int(sample_rate * duration_sec)
    samples = [
        int(8000 * math.sin(2.0 * math.pi * freq_hz * i / sample_rate))
        for i in range(n_samples)
    ]
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(struct.pack(f"<{n_samples}h", *samples))
    return buf.getvalue()


def _wait_for_health(base_url: str, proc: subprocess.Popen[str], timeout_s: float = 15.0) -> None:
    deadline = time.monotonic() + timeout_s
    last_err: str | None = None
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            stdout, stderr = proc.communicate(timeout=2)
            raise RuntimeError(
                f"Test uvicorn exited prematurely (code {proc.returncode}).\n"
                f"STDOUT:\n{stdout}\nSTDERR:\n{stderr}"
            )
        try:
            with urllib.request.urlopen(f"{base_url}/api/health", timeout=1.0) as resp:
                if resp.status == 200:
                    data = json.loads(resp.read().decode("utf-8"))
                    if data.get("ok") is True:
                        return
        except Exception as exc:  # noqa: BLE001
            last_err = str(exc)
        time.sleep(0.15)
    raise RuntimeError(f"Server at {base_url} did not become healthy within {timeout_s}s: {last_err}")


@pytest.fixture(scope="module")
def live_server(tmp_path_factory: pytest.TempPathFactory):
    """Run FastAPI app via uvicorn on an ephemeral localhost port with isolated temp DB & clips."""
    tmp_dir = tmp_path_factory.mktemp("readteach_qa_env")
    db_path = tmp_dir / "readteach_qa.db"
    clips_dir = tmp_dir / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)

    port = _pick_ephemeral_port(18094)
    base_url = f"http://127.0.0.1:{port}"

    env = os.environ.copy()
    env["READTEACH_DB_PATH"] = str(db_path)
    env["READTEACH_CLIPS_DIR"] = str(clips_dir)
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
        yield {
            "base_url": base_url,
            "db_path": db_path,
            "clips_dir": clips_dir,
            "tmp_dir": tmp_dir,
        }
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=3)


@pytest.fixture(scope="module")
def screenshot_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Directory for full-window 1280x800 QA screenshots (env-overridable)."""
    env_dir = os.environ.get("READTEACH_QA_SCREENSHOT_DIR")
    if env_dir:
        out = Path(env_dir)
        out.mkdir(parents=True, exist_ok=True)
        return out
    return tmp_path_factory.mktemp("readteach_qa_screenshots")


class NetworkAndErrorRecorder:
    """Collects console errors, uncaught page errors, and all HTTP responses."""

    def __init__(self) -> None:
        self.console_errors: list[str] = []
        self.page_errors: list[str] = []
        self.http_errors: list[tuple[int, str]] = []
        self.responses: list[tuple[int, str]] = []

    def attach(self, page: Page) -> None:
        page.on("console", self._on_console)
        page.on("pageerror", self._on_pageerror)
        page.on("response", self._on_response)

    def _on_console(self, msg) -> None:
        if msg.type == "error":
            self.console_errors.append(msg.text)

    def _on_pageerror(self, err) -> None:
        self.page_errors.append(str(err))

    def _on_response(self, resp: Response) -> None:
        status = resp.status
        url = resp.url
        self.responses.append((status, url))
        if status >= 400:
            self.http_errors.append((status, url))

    def assert_zero_errors(self) -> None:
        assert not self.console_errors, f"Console errors detected: {self.console_errors}"
        assert not self.page_errors, f"Uncaught page errors detected: {self.page_errors}"
        assert not self.http_errors, f"HTTP >=400 responses detected: {self.http_errors}"

    def has_ok_status(self, substring: str) -> bool:
        return any(
            status in (200, 206) and substring in url for status, url in self.responses
        )


def _drag_pointer(
    page: Page,
    start_x: float,
    start_y: float,
    end_x: float,
    end_y: float,
    steps: int = 12,
) -> None:
    """Perform a smooth pointer drag (mouse/pointer events used by React PointerEvent handlers)."""
    page.mouse.move(start_x, start_y)
    page.mouse.down()
    for i in range(1, steps + 1):
        nx = start_x + (end_x - start_x) * (i / steps)
        ny = start_y + (end_y - start_y) * (i / steps)
        page.mouse.move(nx, ny)
        page.wait_for_timeout(12)
    page.mouse.up()


def _slide_sound_slider(
    page: Page,
    slider_root: Locator,
    *,
    check_last_word_locator: Locator | None = None,
) -> None:
    """Drag across a SoundSlider from left inset to right end and assert data-completed='true'.

    If `check_last_word_locator` is provided (for sentence mode), pauses around 91%
    progression (before 94% completion threshold) to verify the final word illuminates
    before completion clears it.
    """
    slider_root.wait_for(state="visible", timeout=5000)
    track = slider_root.locator('[role="slider"]')
    box = track.bounding_box()
    assert box is not None, "SoundSlider track has no bounding box"

    rail_left = box["x"] + 28
    usable = max(1.0, box["width"] - 56)
    mid_y = box["y"] + box["height"] / 2

    if check_last_word_locator is not None:
        page.mouse.move(rail_left + usable * 0.04, mid_y)
        page.mouse.down()
        for frac in (0.15, 0.35, 0.55, 0.75, 0.91):
            page.mouse.move(rail_left + usable * frac, mid_y)
            page.wait_for_timeout(20)
        # At 91% (for 9-word sentence, 8/9 = 88.9%..94%), final word must be highlighted!
        cls = check_last_word_locator.get_attribute("class") or ""
        assert "ring-amber-300" in cls, (
            f"Expected final sentence word to highlight around 91% slide; class={cls!r}"
        )
        assert slider_root.get_attribute("data-completed") == "false"
        page.mouse.move(rail_left + usable * 0.98, mid_y)
        page.wait_for_timeout(20)
        page.mouse.up()
    else:
        _drag_pointer(page, rail_left, mid_y, rail_left + usable * 0.99, mid_y, steps=16)

    page.wait_for_function(
        """(el) => el && el.getAttribute('data-completed') === 'true'""",
        arg=slider_root.element_handle(),
        timeout=4000,
    )
    assert slider_root.get_attribute("data-completed") == "true"


def _assert_no_double_punctuation(page: Page, label: str) -> None:
    body_text = page.evaluate("() => document.body.innerText")
    bad = DOUBLE_PUNCT_RE.findall(body_text)
    assert not bad, f"Double punctuation {bad} found in DOM text on {label}:\n{body_text}"


def _assert_all_images_loaded(locator: Locator, label: str) -> None:
    count = locator.count()
    assert count > 0, f"Expected at least one image for {label}"
    for i in range(count):
        img = locator.nth(i)
        img.wait_for(state="visible", timeout=5000)
        handle = img.element_handle()
        assert handle is not None, f"Missing element handle ({label} #{i})"
        img.page.wait_for_function(
            "(el) => Boolean(el && el.complete && el.naturalWidth > 0)",
            arg=handle,
            timeout=8000,
        )


def _open_parent_lab_via_gate(page: Page) -> None:
    """Hold the World Map Parent button for >=2.15s and solve the arithmetic check."""
    parent_btn = page.locator('button[aria-label="Parent Lab (Hold 2 seconds)"]')
    parent_btn.wait_for(state="visible", timeout=5000)
    box = parent_btn.bounding_box()
    assert box is not None, "Parent hold button has no bounding box"

    cx = box["x"] + box["width"] / 2
    cy = box["y"] + box["height"] / 2
    page.mouse.move(cx, cy)
    page.mouse.down()
    page.wait_for_timeout(2250)
    page.mouse.up()

    dialog = page.locator('[role="dialog"][aria-label="Parent check"]')
    dialog.wait_for(state="visible", timeout=4000)
    dialog_text = dialog.inner_text()
    match = re.search(r"(\d+)\s*\+\s*(\d+)\s*=\s*\?", dialog_text)
    assert match, f"Could not parse arithmetic question from dialog text: {dialog_text!r}"
    answer = int(match.group(1)) + int(match.group(2))

    dialog.locator('input[aria-label="Math answer"]').fill(str(answer))
    dialog.get_by_role("button", name="Enter Lab").click()
    page.get_by_role("heading", name="ReadQuest Parent Lab").wait_for(
        state="visible", timeout=5000
    )


def _rub_scratch_canvas_to_reveal(
    page: Page,
    container: Locator,
    mid_screenshot_path: Path | None = None,
) -> None:
    """Simulate back-and-forth finger-rubbing pointer gestures until data-revealed='true'."""
    canvas = container.locator("canvas")
    canvas.wait_for(state="visible", timeout=5000)
    box = canvas.bounding_box()
    assert box is not None, "ScratchRevealCanvas has no bounding box"

    # Sweep horizontal zig-zag bands covering ~100% of the canvas
    rows = 7
    took_mid = False
    for pass_idx in range(2):
        for r in range(rows):
            if container.get_attribute("data-revealed") == "true":
                break
            frac_y = (r + 0.5) / rows
            y = box["y"] + box["height"] * frac_y
            x_left = box["x"] + 20
            x_right = box["x"] + box["width"] - 20
            if (r + pass_idx) % 2 == 0:
                _drag_pointer(page, x_left, y, x_right, y, steps=10)
            else:
                _drag_pointer(page, x_right, y, x_left, y, steps=10)

            pct = int(container.get_attribute("data-percent") or "0")
            if (
                mid_screenshot_path is not None
                and not took_mid
                and pct >= 18
                and container.get_attribute("data-revealed") == "false"
            ):
                page.screenshot(path=str(mid_screenshot_path), full_page=False)
                took_mid = True

        if container.get_attribute("data-revealed") == "true":
            break

    page.wait_for_function(
        "(el) => el && el.getAttribute('data-revealed') === 'true'",
        arg=container.element_handle(),
        timeout=5000,
    )
    assert container.get_attribute("data-revealed") == "true"


def test_tablet_end_to_end_full_journey(live_server: dict[str, Any], screenshot_dir: Path) -> None:
    """Flows 1-7: World Map, sh.mp4 Video, Full u1_l1 Lesson + Sound Slider + Present Unwrap,
    Sticker Castle persistence, Parent Lab (hold+math, unlock all, WAV upload, JSONL, Judge),
    Showtime u1_show + finger-rub scratch-to-reveal + Bookshelf unlock.
    """
    base_url = live_server["base_url"]
    recorder = NetworkAndErrorRecorder()

    with sync_playwright() as p:
        executable = _find_chromium_executable(p.chromium.executable_path)
        browser = p.chromium.launch(
            executable_path=executable,
            headless=True,
        )
        context = browser.new_context(
            viewport={"width": 1280, "height": 800},
            has_touch=True,
            is_mobile=False,
        )
        page = context.new_page()
        recorder.attach(page)

        try:
            # ===============================================================
            # FLOW 2: WORLD MAP (1280x800, Andika font, Reader profile, trail)
            # ===============================================================
            page.goto(base_url, wait_until="networkidle")
            page.locator('button[data-node-id="u1_l1"]').wait_for(state="visible", timeout=10000)

            # Verify Andika font loaded
            andika_loaded = page.evaluate(
                "async () => { await document.fonts.ready; return document.fonts.check('16px Andika'); }"
            )
            assert andika_loaded is True, "Andika font failed to load (document.fonts.check('16px Andika') was False)"

            # Verify Reader profile, companion portrait, star sky, dock buttons, parent hold button
            assert page.locator('[aria-label="Active profile: Reader"]').is_visible()
            _assert_all_images_loaded(
                page.locator('img[src*="/api/media/art/companions/"]'), "companion portrait"
            )
            _assert_all_images_loaded(
                page.locator('img[src*="/api/media/art/realms/"]'), "realm backdrops"
            )
            assert page.locator('[aria-label^="Stars earned:"]').is_visible()
            assert page.locator('button[aria-label="Sound Theater"]').is_visible()
            assert page.locator('button[aria-label="Sticker Castle"]').is_visible()
            assert page.locator('button[aria-label="Bookshelf"]').is_visible()
            assert page.locator('button[aria-label="Parent Lab (Hold 2 seconds)"]').is_visible()

            # Verify 12 stepping-stone nodes with only u1_l1 unlocked
            node_buttons = page.locator("button[data-node-id]")
            assert node_buttons.count() == 12
            assert page.locator('button[data-node-id="u1_l1"]').get_attribute("data-status") == "unlocked"
            assert page.locator('button[data-node-id="u1_l2"]').get_attribute("data-status") == "locked"

            page.screenshot(path=str(screenshot_dir / "01_world_map.png"), full_page=False)

            # ===============================================================
            # FLOW 3: SOUND VIDEO MODAL (sh.mp4)
            # ===============================================================
            with page.expect_response(
                lambda r: r.url.endswith("/api/profiles/reader/lessons/u1_l1/start") and r.status == 200
            ) as start_resp_info:
                page.locator('button[data-node-id="u1_l1"]').tap()

            lesson_data = start_resp_info.value.json()
            assert lesson_data["show_intro_video"] is True
            assert lesson_data["intro_video_url"] == "/api/media/videos/sh.mp4"
            assert 8 <= len(lesson_data["items"]) <= 10

            video_dialog = page.locator('[role="dialog"]').filter(has=page.locator("video"))
            video_dialog.wait_for(state="visible", timeout=5000)
            # P0 lifecycle check: Switch-It activity MUST NOT mount underneath SoundVideoModal
            assert page.locator("button[data-elkonin-slot]").count() == 0, (
                "SwitchItActivity mounted underneath SoundVideoModal while showIntro=true!"
            )
            video_el = video_dialog.locator("video")
            video_el.wait_for(state="visible", timeout=5000)

            # Wait for video metadata + decoded frame
            page.wait_for_function(
                """() => {
                    const v = document.querySelector('[role="dialog"] video');
                    return v && v.readyState >= 2 && v.videoWidth > 0 && v.duration > 10;
                }""",
                timeout=10000,
            )
            video_meta = video_el.evaluate(
                """(v) => ({
                    src: v.getAttribute('src'),
                    readyState: v.readyState,
                    duration: v.duration,
                    videoWidth: v.videoWidth,
                    videoHeight: v.videoHeight
                })"""
            )
            assert video_meta["src"] == "/api/media/videos/sh.mp4"
            assert video_meta["readyState"] >= 2
            assert video_meta["duration"] > 10.0
            assert video_meta["videoWidth"] > 0 and video_meta["videoHeight"] > 0

            # Seek to Phase 2 (~7.5s) and wait for a painted frame so screenshot displays sh character
            video_el.evaluate(
                """(v) => new Promise((resolve) => {
                    v.pause();
                    const done = () => requestAnimationFrame(() => requestAnimationFrame(() => resolve(true)));
                    const onSeeked = () => { v.removeEventListener('seeked', onSeeked); done(); };
                    v.addEventListener('seeked', onSeeked);
                    v.currentTime = 7.5;
                    setTimeout(done, 2500);
                })"""
            )
            page.wait_for_timeout(150)
            page.screenshot(path=str(screenshot_dir / "02_sound_video_modal.png"), full_page=False)

            # Click Skip/Continue ("Start Quest!")
            video_dialog.get_by_role("button", name="Start Quest!").tap()
            video_dialog.wait_for(state="hidden", timeout=4000)

            # ===============================================================
            # FLOW 4: FULL u1_l1 SOLO LESSON + SOUND SLIDER + PRESENT UNWRAP
            # ===============================================================
            captured_switch_shot = False
            captured_doors_shot = False
            captured_silly_shot = False
            tested_drag_drop = False
            tested_tap_place = False

            for item_idx, item in enumerate(lesson_data["items"]):
                act_type = item["activity_type"]

                if act_type == "switch_it":
                    target_graphemes: list[str] = item["target_graphemes"]
                    # Wait until expected number of Elkonin boxes render
                    page.locator("button[data-elkonin-slot]").first.wait_for(
                        state="visible", timeout=5000
                    )
                    assert page.locator("button[data-elkonin-slot]").count() == len(target_graphemes)

                    # Fill any currently empty slots in order
                    for slot_i, expected_g in enumerate(target_graphemes):
                        slot_btn = page.locator(f'button[data-elkonin-slot="{slot_i}"]')
                        aria = slot_btn.get_attribute("aria-label") or ""
                        if "empty" not in aria:
                            continue

                        tile_btn = page.locator(f'button[data-tile="{expected_g}"]').first
                        tile_btn.wait_for(state="visible", timeout=4000)

                        # Test BOTH pointer drag-and-drop AND tap-to-place!
                        if not tested_drag_drop:
                            tbox = tile_btn.bounding_box()
                            sbox = slot_btn.bounding_box()
                            assert tbox and sbox
                            _drag_pointer(
                                page,
                                tbox["x"] + tbox["width"] / 2,
                                tbox["y"] + tbox["height"] / 2,
                                sbox["x"] + sbox["width"] / 2,
                                sbox["y"] + sbox["height"] / 2,
                                steps=12,
                            )
                            tested_drag_drop = True
                        else:
                            # Tap-to-place via pointerdown/pointerup without drag movement
                            tbox = tile_btn.bounding_box()
                            assert tbox
                            page.mouse.click(
                                tbox["x"] + tbox["width"] / 2,
                                tbox["y"] + tbox["height"] / 2,
                            )
                            tested_tap_place = True

                        # Confirm slot now displays the placed grapheme
                        page.wait_for_function(
                            """([idx, text]) => {
                                const el = document.querySelector(`button[data-elkonin-slot="${idx}"]`);
                                return el && el.innerText.trim().toLowerCase() === text.toLowerCase();
                            }""",
                            arg=[slot_i, expected_g],
                            timeout=3000,
                        )

                    # Post-build Reading.com Sound Slider appears
                    slider = page.locator('[data-testid="sound-slider"][data-mode="word"]')
                    slider.wait_for(state="visible", timeout=4000)
                    assert slider.get_attribute("data-completed") == "false"

                    # On first Switch-It item, verify single right-edge tap does NOT complete slider
                    if not captured_switch_shot:
                        track_box = slider.locator('[role="slider"]').bounding_box()
                        assert track_box is not None
                        page.mouse.click(
                            track_box["x"] + track_box["width"] - 14,
                            track_box["y"] + track_box["height"] / 2,
                        )
                        page.wait_for_timeout(120)
                        assert slider.get_attribute("data-completed") == "false", (
                            "SoundSlider falsely completed on single right-edge tap!"
                        )

                    # Slide left -> right and verify data-completed="true"
                    _slide_sound_slider(page, slider)

                    if not captured_switch_shot:
                        # Capture screenshot showing lit Elkonin boxes + completed rainbow Sound Slider
                        page.screenshot(
                            path=str(screenshot_dir / "03_switch_it_sound_slider.png"),
                            full_page=False,
                        )
                        captured_switch_shot = True

                    # Advance cleanly (click Next if still on this item, else auto-advance handled it)
                    next_btn = page.get_by_role("button", name="Next")
                    if next_btn.is_visible():
                        try:
                            next_btn.click(timeout=1000)
                        except Exception:
                            pass

                    # Wait until lesson counter advances or present opens
                    expected_counter = f"{item_idx + 2} / {len(lesson_data['items'])}"
                    if item_idx + 1 < len(lesson_data["items"]):
                        page.get_by_text(expected_counter, exact=True).wait_for(
                            state="visible", timeout=5000
                        )

                elif act_type == "word_doors":
                    doors = page.locator("button[data-door-word]")
                    doors.first.wait_for(state="visible", timeout=5000)
                    assert doors.count() == 3, f"Expected 3 Word Doors, got {doors.count()}"
                    # Strict phonics rule: ZERO pre-decode images inside Word Doors
                    assert page.locator("button[data-door-word] img").count() == 0

                    if not captured_doors_shot:
                        assert doors.first.is_disabled()
                        assert doors.first.get_attribute("data-doors-ready") == "false"
                        page.get_by_text("Listen closely...", exact=True).wait_for(
                            state="visible", timeout=2000
                        )

                    page.locator('button[data-door-word][data-doors-ready="true"]').first.wait_for(
                        state="visible", timeout=4000
                    )
                    page.get_by_text("Tap the magic door!", exact=True).wait_for(
                        state="visible", timeout=2000
                    )
                    assert not doors.first.is_disabled()

                    if not captured_doors_shot:
                        page.screenshot(
                            path=str(screenshot_dir / "04_word_doors.png"),
                            full_page=False,
                        )
                        captured_doors_shot = True

                    target_word = item["target_word"]
                    page.locator(f'button[data-door-word="{target_word}"]').tap()
                    page.get_by_text("Open!", exact=True).wait_for(state="visible", timeout=3000)

                    next_btn = page.get_by_role("button", name="Next")
                    if next_btn.is_visible():
                        try:
                            next_btn.click(timeout=1000)
                        except Exception:
                            pass

                    if item_idx + 1 < len(lesson_data["items"]):
                        expected_counter = f"{item_idx + 2} / {len(lesson_data['items'])}"
                        page.get_by_text(expected_counter, exact=True).wait_for(
                            state="visible", timeout=5000
                        )

                elif act_type == "silly_match":
                    # Pictures MUST stay hidden until after the child reads (slider complete or parent reveal)
                    curtains = page.locator('[data-testid="silly-picture-curtain"]')
                    curtains.first.wait_for(state="visible", timeout=5000)
                    assert curtains.count() == 3, f"Expected 3 mystery curtains before reading, got {curtains.count()}"
                    assert page.locator("button[data-scene-id]").count() == 0, (
                        "Silly Match picture choices must be hidden before reading!"
                    )
                    assert page.locator('[data-testid="reveal-pictures-btn"]').is_visible()
                    _assert_no_double_punctuation(page, f"Silly Picture Match #{item_idx}")

                    # Verify bigger font, distinct sight-word heart indicator, and SoundSlider on Silly Match
                    silly_slider = page.locator('[data-testid="sound-slider"][data-mode="sentence"]')
                    silly_slider.wait_for(state="visible", timeout=4000)
                    sight_words = page.locator('[data-sight="true"]')
                    assert sight_words.count() >= 1, "Expected sight-word heart indicator in Silly Match"
                    font_px = page.evaluate(
                        """() => {
                            const el = document.querySelector('[data-word]');
                            return el ? parseFloat(getComputedStyle(el).fontSize) : 0;
                        }"""
                    )
                    assert font_px >= 36, f"Expected larger Silly Match font >=36px, got {font_px}"

                    track = silly_slider.locator('[role="slider"]')
                    tbox = track.bounding_box()
                    assert tbox
                    sentence_card = page.locator('[data-testid="silly-sentence-card"]')
                    card_box = sentence_card.bounding_box()
                    assert card_box and card_box["width"] >= 1200, (
                        f"Expected full-width Silly Match sentence card (>=1200px), got {card_box}"
                    )
                    assert tbox["width"] >= 950, (
                        f"Expected Silly Match reading line/slider to span screen horizontally (>=950px), got {tbox}"
                    )
                    page.locator('[data-slider-word-idx]').first.wait_for(state="visible", timeout=4000)

                    # Verify every proportional slider pill center aligns within <= 10px of its word above
                    word_els = page.locator("span[data-word]")
                    pill_els = page.locator("[data-slider-word-idx]")
                    assert pill_els.count() == word_els.count(), (
                        f"Expected {word_els.count()} slider pills, got {pill_els.count()}"
                    )
                    for wi in range(word_els.count()):
                        wbox = word_els.nth(wi).bounding_box()
                        pbox = pill_els.nth(wi).bounding_box()
                        assert wbox and pbox
                        w_center = wbox["x"] + wbox["width"] / 2
                        p_center = pbox["x"] + pbox["width"] / 2
                        assert abs(w_center - p_center) <= 10, (
                            f"Word {wi} misaligned with slider pill: word_cx={w_center:.1f}, "
                            f"pill_cx={p_center:.1f}, diff={abs(w_center - p_center):.1f}px"
                        )

                    # Drag incrementally from 0.02..0.94 to verify sequential per-letter highlighting + pointer alignment
                    rail_left = tbox["x"] + 28
                    usable = max(1.0, tbox["width"] - 56)
                    mid_y = tbox["y"] + tbox["height"] / 2
                    seen_segments: list[tuple[str, str, float]] = []
                    segs_by_word: dict[str, set[str]] = {}
                    page.mouse.move(rail_left + usable * 0.02, mid_y)
                    page.mouse.down()
                    for step_i in range(25):
                        frac = 0.02 + (0.94 - 0.02) * (step_i / 24)
                        px = rail_left + usable * frac
                        page.mouse.move(px, mid_y)
                        page.wait_for_timeout(15)
                        active_info = page.evaluate(
                            """() => {
                                const seg = document.querySelector('[data-active-segment="true"]');
                                if (!seg) return null;
                                const wordEl = seg.closest('[data-word]');
                                const r = seg.getBoundingClientRect();
                                return {
                                    word: wordEl ? wordEl.getAttribute('data-word') : '',
                                    unit: seg.getAttribute('data-phonics-unit') || '',
                                    text: seg.textContent || '',
                                    left: r.left,
                                    right: r.right,
                                    center: (r.left + r.right) / 2,
                                };
                            }"""
                        )
                        if active_info:
                            key = (active_info["word"], active_info["unit"])
                            if not seen_segments or (seen_segments[-1][0], seen_segments[-1][1]) != key:
                                seen_segments.append((key[0], key[1], active_info["center"]))
                            segs_by_word.setdefault(active_info["word"], set()).add(active_info["unit"])
                            assert active_info["left"] - 12 <= px <= active_info["right"] + 12, (
                                f"Pointer x={px:.1f} outside active letter '{active_info['text']}' "
                                f"in '{active_info['word']}' [{active_info['left']:.1f}, {active_info['right']:.1f}]"
                            )

                    assert len(seen_segments) >= 6, (
                        f"Expected multiple per-letter active segments, saw {seen_segments}"
                    )
                    centers = [c for _, _, c in seen_segments]
                    assert all(centers[i] <= centers[i + 1] + 2 for i in range(len(centers) - 1)), (
                        f"Active segments did not progress left-to-right: {seen_segments}"
                    )
                    assert any(len(units) >= 2 for units in segs_by_word.values()), (
                        f"Expected >=2 sequential highlighted units inside a multi-letter word, got {segs_by_word}"
                    )

                    page.mouse.move(rail_left + usable * 0.99, mid_y)
                    page.wait_for_timeout(20)
                    page.mouse.up()
                    assert silly_slider.get_attribute("data-completed") == "true"
                    assert page.locator('[data-active-segment="true"]').count() == 0

                    # Completing the SoundSlider reveals the 3 Silly Match picture choices
                    scene_btns = page.locator("button[data-scene-id]")
                    scene_btns.first.wait_for(state="visible", timeout=5000)
                    assert scene_btns.count() == 3, f"Expected 3 Silly Match cards after slider, got {scene_btns.count()}"
                    assert page.locator('[data-testid="silly-picture-curtain"]').count() == 0
                    _assert_all_images_loaded(
                        page.locator("button[data-scene-id] img"),
                        f"silly_match item {item_idx}",
                    )
                    for idx_card in range(scene_btns.count()):
                        cbox = scene_btns.nth(idx_card).bounding_box()
                        assert cbox and cbox["y"] + cbox["height"] <= 800, f"Silly Match card clipped: {cbox}"

                    if not captured_silly_shot:
                        page.screenshot(
                            path=str(screenshot_dir / "05_silly_match.png"),
                            full_page=False,
                        )
                        captured_silly_shot = True

                    target_choice = next(c for c in item["choices"] if c["is_target"])
                    page.locator(f'button[data-scene-id="{target_choice["scene_id"]}"]').tap()
                    page.get_by_text(target_choice["caption"], exact=True).wait_for(
                        state="visible", timeout=3000
                    )

                    next_btn = page.get_by_role("button", name="Next")
                    if next_btn.is_visible():
                        try:
                            next_btn.click(timeout=1000)
                        except Exception:
                            pass

                    if item_idx + 1 < len(lesson_data["items"]):
                        expected_counter = f"{item_idx + 2} / {len(lesson_data['items'])}"
                        page.get_by_text(expected_counter, exact=True).wait_for(
                            state="visible", timeout=5000
                        )
                else:
                    raise AssertionError(f"Unexpected activity_type: {act_type}")

            assert tested_drag_drop, "Never exercised pointer drag-and-drop in Switch-It!"
            assert tested_tap_place, "Never exercised tap-to-place in Switch-It!"
            assert captured_switch_shot and captured_doors_shot and captured_silly_shot

            # 3-Tap Present Unwrapping
            present_btn = page.locator('button[aria-label^="Open present"]')
            present_btn.wait_for(state="visible", timeout=8000)
            assert present_btn.get_attribute("data-tap-count") == "0"

            present_btn.tap()
            page.locator('button[data-tap-count="1"]').wait_for(state="visible", timeout=3000)

            present_btn = page.locator('button[data-tap-count="1"]')
            present_btn.tap()
            page.locator('button[data-tap-count="2"]').wait_for(state="visible", timeout=3000)

            present_btn = page.locator('button[data-tap-count="2"]')
            present_btn.tap()

            # Verify confetti + reward reveal + Back to Map button
            back_to_map_btn = page.get_by_role("button", name="Back to Map")
            back_to_map_btn.wait_for(state="visible", timeout=4000)
            assert page.locator(".animate-confetti").count() >= 10
            reward_heading = page.locator("h2").first
            reward_heading.wait_for(state="visible", timeout=3000)
            reward_name = reward_heading.inner_text().strip()
            assert reward_name, "Unwrapped reward name was empty"
            _assert_all_images_loaded(
                page.locator('img[src*="/api/media/art/stickers/"]'), "unwrapped sticker reward"
            )

            page.wait_for_timeout(200)
            page.screenshot(path=str(screenshot_dir / "06_present_unwrap.png"), full_page=False)

            back_to_map_btn.tap()
            page.locator('button[data-node-id="u1_l1"][data-status="completed"]').wait_for(
                state="visible", timeout=5000
            )
            assert page.locator('button[data-node-id="u1_l2"]').get_attribute("data-status") == "unlocked"
            assert page.locator('[aria-label="Stars earned: 1"]').is_visible()
            # Unseen newly earned crown triggers badge '1' before visiting Sticker Castle
            badge = page.locator('[data-testid="sticker-badge"]')
            badge.wait_for(state="visible", timeout=4000)
            assert badge.inner_text().strip() == "1"

            # ===============================================================
            # FLOW 5: STICKER CASTLE (people present, layer crown on top, badge clears)
            # ===============================================================
            page.locator('button[aria-label="Sticker Castle"]').tap()
            page.get_by_role("heading", name="Sticker Castle").wait_for(state="visible", timeout=5000)
            castle_img = page.locator('img[alt="Sticker Castle"]')
            _assert_all_images_loaded(castle_img, "sticker castle backdrop")

            # Verify Pam, Pip, Gus, Mim starter character friends are already standing in the castle!
            for person_id in ("sticker_pam", "sticker_pip", "sticker_gus", "sticker_mim"):
                p_loc = page.locator(f'button[data-sticker-item="{person_id}"]')
                p_loc.wait_for(state="visible", timeout=4000)
            _assert_all_images_loaded(
                page.locator("button[data-placed-sticker] img"), "starter castle friends"
            )

            tray_sticker = page.locator(f'button[aria-label="Sticker {reward_name}"]')
            tray_sticker.wait_for(state="visible", timeout=4000)

            tbox = tray_sticker.bounding_box()
            sbox = castle_img.bounding_box()
            assert tbox and sbox

            with page.expect_response(
                lambda r: r.url.endswith("/api/profiles/reader/stickers/place") and r.status == 200
            ):
                _drag_pointer(
                    page,
                    tbox["x"] + tbox["width"] / 2,
                    tbox["y"] + tbox["height"] / 2,
                    sbox["x"] + sbox["width"] * 0.30,
                    sbox["y"] + sbox["height"] * 0.56,
                    steps=14,
                )

            placed_crown = page.locator('button[data-sticker-item="sticker_crown"]')
            placed_crown.wait_for(state="visible", timeout=4000)
            placed_style_before = placed_crown.get_attribute("style") or ""
            page.wait_for_timeout(150)
            page.screenshot(path=str(screenshot_dir / "07_sticker_castle.png"), full_page=False)

            # Verify persistence across full page reload AND badge cleared on World Map
            page.reload(wait_until="networkidle")
            assert page.locator('[data-testid="sticker-badge"]').count() == 0, (
                "Sticker badge stayed visible after sticker was seen & placed!"
            )
            page.locator('button[aria-label="Sticker Castle"]').tap()
            page.locator('button[data-sticker-item="sticker_crown"]').wait_for(state="visible", timeout=5000)
            placed_style_after = (
                page.locator('button[data-sticker-item="sticker_crown"]').get_attribute("style") or ""
            )
            assert placed_style_before == placed_style_after, (
                f"Placed sticker position did not persist: {placed_style_before} vs {placed_style_after}"
            )
            page.locator('button[aria-label="Back to Map"]').tap()
            page.locator('button[data-node-id="u1_l1"]').wait_for(state="visible", timeout=5000)

            # ===============================================================
            # FLOW 6: PARENT LAB (Hold-2s + Arithmetic Gate, sandbox, Unlock All,
            #         WAV upload, Audio Clip Inbox, JSONL export, Run Judge Now)
            # ===============================================================
            _open_parent_lab_via_gate(page)

            # Switch to sandbox profile and assert Parent Lab stays open (no kickback to World Map)
            with page.expect_response(
                lambda r: r.url.endswith("/api/profiles/sandbox/lab/overview") and r.status == 200
            ):
                page.get_by_role("button", name="Test Sandbox").click()
            assert page.get_by_role("heading", name="ReadQuest Parent Lab").is_visible(), (
                "Switching profile inside Parent Lab unexpectedly closed Parent Lab!"
            )

            # Click Unlock All Nodes on sandbox
            with page.expect_response(
                lambda r: "/api/profiles/sandbox/lab/skills/" in r.url and r.status == 200
            ):
                page.get_by_role("button", name="Unlock All Nodes").click()

            # Wait until all 12 node tiles show unlocked/completed (zero "Tap to Unlock")
            page.wait_for_function(
                """() => {
                    const txt = document.body.innerText;
                    return txt.includes('u3_show') && !txt.includes('Tap to Unlock');
                }""",
                timeout=5000,
            )

            # Upload tiny synthetic WAV via API for sandbox
            wav_bytes = _make_synthetic_wav_bytes()
            upload_resp = page.request.post(
                f"{base_url}/api/profiles/sandbox/audio/clips",
                multipart={
                    "file": {
                        "name": "qa_ship.wav",
                        "mimeType": "audio/wav",
                        "buffer": wav_bytes,
                    },
                    "session_id": "qa_session_1",
                    "node_id": "u1_l1",
                    "context_type": "qa_trial",
                    "expected_text": "ship",
                    "duration_ms": "250",
                },
            )
            assert upload_resp.status == 200, f"WAV upload failed: {upload_resp.status} {upload_resp.text()}"
            upload_json = upload_resp.json()
            clip_id = upload_json["clip_id"]
            playback_url = upload_json["playback_url"]

            # Verify playback_url returns 200 and non-empty WAV bytes
            clip_fetch = page.request.get(f"{base_url}{playback_url}")
            assert clip_fetch.status == 200
            assert len(clip_fetch.body()) == len(wav_bytes)

            # Verify /lab/export.jsonl returns valid JSONL containing the uploaded clip
            jsonl_resp = page.request.get(f"{base_url}/api/profiles/sandbox/lab/export.jsonl")
            assert jsonl_resp.status == 200
            jsonl_lines = [ln for ln in jsonl_resp.text().splitlines() if ln.strip()]
            assert len(jsonl_lines) >= 1, "export.jsonl returned zero lines"
            parsed_rows = [json.loads(ln) for ln in jsonl_lines]
            assert any(r["id"] == clip_id and r["expected_text"] == "ship" for r in parsed_rows)

            # Click "Run Judge Now" (also refreshes Parent Lab overview so uploaded clip renders!)
            with page.expect_response(
                lambda r: r.url.endswith("/api/profiles/sandbox/lab/judge") and r.status == 200,
                timeout=30000,
            ):
                page.get_by_role("button", name="Run Judge Now").click()

            # Verify LLM Judgment rendered AND uploaded WAV clip renders in Audio Clip Inbox
            page.get_by_text("Model:", exact=False).wait_for(state="visible", timeout=10000)
            clip_card = page.locator(f'[data-clip-id="{clip_id}"]')
            clip_card.wait_for(state="visible", timeout=5000)
            assert "ship" in clip_card.inner_text()
            assert clip_card.locator(f'audio[src="{playback_url}"]').count() == 1

            # Scroll down slightly so Judge + Audio Clip Inbox are visible in Parent Lab screenshot?
            # Actually capture top of Parent Lab cleanly, or scroll so both Judge & Inbox appear!
            clip_card.scroll_into_view_if_needed()
            page.wait_for_timeout(150)
            page.screenshot(path=str(screenshot_dir / "08_parent_lab.png"), full_page=False)

            # Return to Map and confirm all 12 stepping stones unlocked on sandbox
            page.get_by_role("button", name="Back to Map").click()
            page.locator('button[data-node-id="u1_show"]').wait_for(state="visible", timeout=5000)
            assert page.locator('button[data-node-id][data-status="locked"]').count() == 0

            # ===============================================================
            # FLOW 7: ADULT SHOWTIME + FINGER-RUB SCRATCH-TO-REVEAL (u1_show)
            # ===============================================================
            with page.expect_response(
                lambda r: r.url.endswith("/api/profiles/sandbox/lessons/u1_show/start") and r.status == 200
            ) as show_resp_info:
                page.locator('button[data-node-id="u1_show"]').tap()

            show_data = show_resp_info.value.json()
            book = show_data["book"]
            assert book["book_id"] == "book_u1"
            assert book["title"] == "The Big Wish"
            assert len(book["pages"]) == 5
            total_book_words = sum(len(pg["text"].split()) for pg in book["pages"])
            assert 35 <= total_book_words <= 70, f"Expected ~50-word book, got {total_book_words} words"

            # Verify puppet curtain screen
            page.get_by_text("Showtime!", exact=True).wait_for(state="visible", timeout=5000)
            page.get_by_text("Together Showtime! Ready to read together?", exact=True).wait_for(
                state="visible", timeout=5000
            )
            page.wait_for_timeout(150)
            page.screenshot(path=str(screenshot_dir / "09_showtime_curtain.png"), full_page=False)

            page.get_by_role("button", name="Open Curtain").tap()

            # Page 1: verify clean punctuation, Andika font, under-sentence SoundSlider, locked ScratchRevealCanvas
            scratch_box = page.locator("[data-revealed][data-locked]")
            scratch_box.wait_for(state="visible", timeout=5000)
            assert scratch_box.get_attribute("data-locked") == "true"
            assert scratch_box.get_attribute("data-revealed") == "false"

            _assert_no_double_punctuation(page, "Showtime page 1")
            assert page.evaluate("() => document.fonts.check('16px Andika')") is True

            sentence_slider = page.locator('[data-testid="sound-slider"][data-mode="sentence"]')
            sentence_slider.wait_for(state="visible", timeout=4000)
            last_word_el = page.locator("span[data-word]").last
            _slide_sound_slider(page, sentence_slider, check_last_word_locator=last_word_el)
            # Verify no sentence word stays stuck highlighted after SoundSlider completes
            stuck_highlights = page.locator('span[data-word].ring-amber-300\\/90').count()
            assert stuck_highlights == 0, f"Expected 0 lingering highlighted words after SoundSlider, got {stuck_highlights}"

            # Verify re-sliding works cleanly on mode="sentence"
            _slide_sound_slider(page, sentence_slider, check_last_word_locator=last_word_el)
            assert page.locator('span[data-word].ring-amber-300\\/90').count() == 0

            # Tap "Got it" on Grown-Up Check bar -> unlocks ScratchRevealCanvas & disables "Tag words"
            page.get_by_role("button", name="Got it").tap()
            assert page.get_by_role("button", name="Tag words").is_disabled()
            page.wait_for_function(
                "(el) => el && el.getAttribute('data-locked') === 'false'",
                arg=scratch_box.element_handle(),
                timeout=3000,
            )

            # Finger-rub pointer gestures back-and-forth until >=65% auto-clear!
            _rub_scratch_canvas_to_reveal(
                page,
                scratch_box,
                mid_screenshot_path=screenshot_dir / "10_showtime_scratch_mid.png",
            )
            page.wait_for_timeout(200)
            page.screenshot(path=str(screenshot_dir / "11_showtime_revealed.png"), full_page=False)

            # Advance through pages 2..5
            for pg_num in range(2, 6):
                page.get_by_role("button", name="Next Page").tap()
                page.get_by_text(f"{pg_num} / 5", exact=True).wait_for(state="visible", timeout=4000)
                _assert_no_double_punctuation(page, f"Showtime page {pg_num}")

                page.get_by_role("button", name="Got it").tap()
                scratch_box = page.locator("[data-revealed][data-locked]")
                page.wait_for_function(
                    "(el) => el && el.getAttribute('data-locked') === 'false'",
                    arg=scratch_box.element_handle(),
                    timeout=3000,
                )
                # Use finger-rub on page 2 as well, Magic Reveal on pages 3-5 for speed
                if pg_num == 2:
                    _rub_scratch_canvas_to_reveal(page, scratch_box)
                else:
                    page.locator('button[aria-label="Magic reveal picture"]').tap()
                    page.wait_for_function(
                        "(el) => el && el.getAttribute('data-revealed') === 'true'",
                        arg=scratch_box.element_handle(),
                        timeout=3000,
                    )

            # Finish Book! -> Golden Present Trophy
            with page.expect_response(
                lambda r: r.url.endswith("/api/profiles/sandbox/lessons/u1_show/complete") and r.status == 200
            ) as show_complete_info:
                page.get_by_role("button", name="Finish Book!").tap()

            show_completion = show_complete_info.value.json()
            assert show_completion["node_id"] == "u1_show"
            assert show_completion["reward"]["reward_type"] == "book_trophy"
            assert show_completion["reward"]["item_id"] == "trophy_book_u1"

            # Unwrap Golden Present Trophy (3 taps)
            for tap_i in range(3):
                btn = page.locator(f'button[data-tap-count="{tap_i}"]')
                btn.wait_for(state="visible", timeout=5000)
                btn.tap()

            page.get_by_role("button", name="Back to Map").wait_for(state="visible", timeout=4000)
            page.get_by_role("button", name="Back to Map").tap()
            page.locator('button[data-node-id="u1_show"][data-status="completed"]').wait_for(
                state="visible", timeout=5000
            )

            # Verify book_u1 ("The Big Wish") appears unlocked in Bookshelf and opens cleanly
            page.locator('button[aria-label="Bookshelf"]').tap()
            bookshelf_dialog = page.locator('[role="dialog"][aria-label="Bookshelf"]')
            bookshelf_dialog.wait_for(state="visible", timeout=4000)
            book_u1_btn = bookshelf_dialog.get_by_role("button", name="The Big Wish")
            book_u1_btn.wait_for(state="visible", timeout=4000)
            # Confirm no lock SVG overlay on The Big Wish
            assert book_u1_btn.locator("svg.lucide-lock").count() == 0
            _assert_all_images_loaded(book_u1_btn.locator("img"), "book_u1 cover")
            book_u1_btn.tap()

            book_reader = page.locator('[role="dialog"][aria-label="The Big Wish"]')
            book_reader.wait_for(state="visible", timeout=4000)
            assert book_reader.locator('[data-testid="sound-slider"][data-mode="sentence"]').is_visible()
            _assert_all_images_loaded(book_reader.locator("img"), "Bookshelf reader page 1")
            page.screenshot(path=str(screenshot_dir / "12_bookshelf_reader.png"), full_page=False)

            book_reader.get_by_role("button", name="Bookshelf").tap()
            bookshelf_dialog.locator('button[aria-label="Close bookshelf"]').tap()

            # ===============================================================
            # FLOW 1: ZERO ERRORS & REQUIRED MEDIA HTTP 200/206 ASSERTIONS
            # ===============================================================
            recorder.assert_zero_errors()
            assert recorder.has_ok_status("/fonts/Andika-Regular.ttf"), "Missing 200 for /fonts/Andika-Regular.ttf"
            assert recorder.has_ok_status("/api/media/art/"), "Missing 200 for /api/media/art/*"
            assert recorder.has_ok_status("/api/media/audio/"), "Missing 200/206 for /api/media/audio/*"
            assert recorder.has_ok_status("/api/media/videos/sh.mp4"), "Missing 200/206 for /api/media/videos/sh.mp4"
        finally:
            context.close()
            browser.close()


def test_showtime_responsive_900x600(live_server: dict[str, Any], tmp_path: Path) -> None:
    """Flow 8: Smaller landscape tablet (900x600) must NOT clip ScratchRevealCanvas or adult bar."""
    base_url = live_server["base_url"]
    recorder = NetworkAndErrorRecorder()

    with sync_playwright() as p:
        executable = _find_chromium_executable(p.chromium.executable_path)
        browser = p.chromium.launch(
            executable_path=executable,
            headless=True,
        )
        context = browser.new_context(
            viewport={"width": 900, "height": 600},
            has_touch=True,
            is_mobile=False,
        )
        page = context.new_page()
        recorder.attach(page)

        try:
            # Ensure sandbox has all nodes unlocked and select sandbox via localStorage
            unlock_resp = page.request.post(
                f"{base_url}/api/profiles/sandbox/lab/skills/sh",
                data=json.dumps({"unlock_all": True}),
                headers={"Content-Type": "application/json"},
            )
            assert unlock_resp.status == 200

            page.add_init_script("window.localStorage.setItem('readquest_active_child', 'sandbox');")
            page.goto(base_url, wait_until="networkidle")
            page.locator('button[data-node-id="u1_show"]').wait_for(state="visible", timeout=8000)
            page.locator('button[data-node-id="u1_show"]').tap()
            page.get_by_role("button", name="Open Curtain").wait_for(state="visible", timeout=5000)
            page.get_by_role("button", name="Open Curtain").tap()

            scratch_box = page.locator("[data-revealed][data-locked]")
            scratch_box.wait_for(state="visible", timeout=5000)
            got_it_btn = page.get_by_role("button", name="Got it")
            helped_btn = page.get_by_role("button", name="Helped")
            tricky_btn = page.get_by_role("button", name="Tricky")
            slider = page.locator('[data-testid="sound-slider"][data-mode="sentence"]')

            page.wait_for_timeout(200)
            diag_shot = tmp_path / "showtime_900x600.png"
            page.screenshot(path=str(diag_shot), full_page=False)

            s_rect = scratch_box.bounding_box()
            g_rect = got_it_btn.bounding_box()
            h_rect = helped_btn.bounding_box()
            t_rect = tricky_btn.bounding_box()
            sl_rect = slider.bounding_box()

            assert s_rect is not None, "ScratchRevealCanvas missing bounding box at 900x600"
            assert g_rect is not None, "Got it button missing bounding box at 900x600"
            assert h_rect is not None, "Helped button missing bounding box at 900x600"
            assert t_rect is not None, "Tricky button missing bounding box at 900x600"
            assert sl_rect is not None, "SoundSlider missing bounding box at 900x600"

            # Check ScratchRevealCanvas is visible, reasonably tall, and not clipped outside 900x600
            assert s_rect["y"] >= 0 and s_rect["x"] >= 0, f"ScratchRevealCanvas off top/left: {s_rect}"
            assert s_rect["height"] >= 160, f"ScratchRevealCanvas too short at 900x600: {s_rect}"
            assert s_rect["y"] + s_rect["height"] <= 600, (
                f"ScratchRevealCanvas clipped below 600px viewport: {s_rect} (diag: {diag_shot})"
            )
            assert s_rect["x"] + s_rect["width"] <= 900, (
                f"ScratchRevealCanvas clipped right of 900px viewport: {s_rect}"
            )

            # Check all adult grading bar buttons are fully inside 900x600 and BELOW ScratchRevealCanvas
            for name, rect in (("Got it", g_rect), ("Helped", h_rect), ("Tricky", t_rect)):
                assert rect["y"] >= 0 and rect["x"] >= 0, f"Adult button '{name}' off top/left: {rect}"
                assert rect["y"] + rect["height"] <= 600, (
                    f"Adult button '{name}' clipped below 600px viewport! rect={rect}, "
                    f"scratch_rect={s_rect} (diag: {diag_shot})"
                )
                assert rect["x"] + rect["width"] <= 900, (
                    f"Adult button '{name}' clipped right of 900px viewport: {rect}"
                )
                assert rect["y"] >= s_rect["y"] + s_rect["height"] - 1, (
                    f"Adult button '{name}' overlaps ScratchRevealCanvas: btn={rect}, scratch={s_rect}"
                )

            # Check SoundSlider fits inside 900x600 too
            assert sl_rect["y"] + sl_rect["height"] <= 600, (
                f"SoundSlider clipped below 600px viewport: {sl_rect}"
            )

            recorder.assert_zero_errors()
        finally:
            context.close()
            browser.close()


def test_unit2_magic_e_wrong_door_retry_and_auth_overlay(
    live_server: dict[str, Any], screenshot_dir: Path
) -> None:
    """Verify Unit 2 (u2_l1) a_e.mp4 + Magic-e Switch-It SVG arc/macron + PhonicsWord arc,
    intentional wrong Word Door wobble + appended _retry item, and 401 X-Auth-Login AuthOverlay.
    """
    base_url = live_server["base_url"]
    recorder = NetworkAndErrorRecorder()

    with sync_playwright() as p:
        executable = _find_chromium_executable(p.chromium.executable_path)
        browser = p.chromium.launch(
            executable_path=executable,
            headless=True,
        )

        # Part A: Unit 2 (u2_l1) Magic-e + Wrong Word Door wobble & retry
        context = browser.new_context(
            viewport={"width": 1280, "height": 800},
            has_touch=True,
            is_mobile=False,
        )
        page = context.new_page()
        recorder.attach(page)

        try:
            unlock_resp = page.request.post(
                f"{base_url}/api/profiles/sandbox/lab/skills/a_e",
                data=json.dumps({"unlock_all": True, "scaffold_level": 3}),
                headers={"Content-Type": "application/json"},
            )
            assert unlock_resp.status == 200

            page.add_init_script("window.localStorage.setItem('readquest_active_child', 'sandbox');")
            page.goto(base_url, wait_until="networkidle")
            page.locator('button[data-node-id="u2_l1"]').wait_for(state="visible", timeout=8000)

            with page.expect_response(
                lambda r: r.url.endswith("/api/profiles/sandbox/lessons/u2_l1/start") and r.status == 200
            ) as u2_start_info:
                page.locator('button[data-node-id="u2_l1"]').tap()

            lesson_data = u2_start_info.value.json()
            assert lesson_data["intro_video_url"] == "/api/media/videos/a_e.mp4"
            assert lesson_data["show_intro_video"] is True

            # Verify a_e.mp4 loads cleanly AND SwitchItActivity is NOT mounted underneath the modal
            video_dialog = page.locator('[role="dialog"]').filter(has=page.locator("video"))
            video_dialog.wait_for(state="visible", timeout=5000)
            assert page.locator("button[data-elkonin-slot]").count() == 0, (
                "SwitchItActivity mounted underneath a_e SoundVideoModal!"
            )

            page.wait_for_function(
                """() => {
                    const v = document.querySelector('[role="dialog"] video');
                    return v && v.readyState >= 2 && v.videoWidth > 0 && v.duration > 10;
                }""",
                timeout=10000,
            )
            video_dialog.get_by_role("button", name="Start Quest!").tap()
            video_dialog.wait_for(state="hidden", timeout=4000)

            # Drive all lesson items, injecting a wrong door tap on the first Word Doors item
            queue: list[dict[str, Any]] = list(lesson_data["items"])
            verified_magic_e_switch_it = False
            verified_magic_e_phonics_word = False
            verified_sentence_silent_e = False
            verified_wrong_door_retry = False

            idx = 0
            while idx < len(queue):
                item = queue[idx]
                act_type = item["activity_type"]

                if act_type == "switch_it":
                    target_graphemes: list[str] = item["target_graphemes"]
                    page.locator("button[data-elkonin-slot]").first.wait_for(
                        state="visible", timeout=5000
                    )
                    assert page.locator("button[data-elkonin-slot]").count() == len(target_graphemes)

                    for slot_i, expected_g in enumerate(target_graphemes):
                        slot_btn = page.locator(f'button[data-elkonin-slot="{slot_i}"]')
                        aria = slot_btn.get_attribute("aria-label") or ""
                        if "empty" not in aria:
                            continue
                        tile_btn = page.locator(f'button[data-tile="{expected_g}"]').first
                        tile_btn.wait_for(state="visible", timeout=4000)
                        tbox = tile_btn.bounding_box()
                        assert tbox is not None
                        page.mouse.click(
                            tbox["x"] + tbox["width"] / 2,
                            tbox["y"] + tbox["height"] / 2,
                        )
                        page.wait_for_function(
                            """([sIdx, expected]) => {
                                const el = document.querySelector(`button[data-elkonin-slot="${sIdx}"]`);
                                if (!el) return false;
                                const txt = el.innerText.trim().toLowerCase();
                                return txt === expected.toLowerCase() || (expected.toLowerCase() === 'a' && txt === 'ā');
                            }""",
                            arg=[slot_i, expected_g],
                            timeout=3000,
                        )

                    slider = page.locator('[data-testid="sound-slider"][data-mode="word"]')
                    slider.wait_for(state="visible", timeout=4000)

                    # On first a_e Switch-It word (e.g. 'cape'), verify Magic-e SVG arc + macron 'ā'
                    if (
                        not verified_magic_e_switch_it
                        and item["target_word"].endswith("e")
                        and "a" in item["target_word"]
                    ):
                        assert page.locator('svg[data-magic-arc="true"] path[stroke-dasharray="4 4"]').count() >= 1, (
                            f"Missing Magic-e SVG arc above Switch-It boxes for {item['target_word']}"
                        )
                        slot_texts = [
                            page.locator(f'button[data-elkonin-slot="{i}"]').inner_text().strip()
                            for i in range(len(target_graphemes))
                        ]
                        assert "ā" in slot_texts, (
                            f"Expected macron 'ā' in solved Switch-It boxes for {item['target_word']}, got {slot_texts}"
                        )
                        page.screenshot(
                            path=str(screenshot_dir / "13_unit2_magic_e.png"),
                            full_page=False,
                        )
                        verified_magic_e_switch_it = True

                    _slide_sound_slider(page, slider)
                    next_btn = page.get_by_role("button", name="Next")
                    if next_btn.is_visible():
                        try:
                            next_btn.click(timeout=1000)
                        except Exception:
                            pass

                elif act_type == "word_doors":
                    doors = page.locator("button[data-door-word]")
                    doors.first.wait_for(state="visible", timeout=5000)
                    assert doors.count() == 3
                    page.locator('button[data-door-word][data-doors-ready="true"]').first.wait_for(
                        state="visible", timeout=4000
                    )

                    # Verify PhonicsWord Magic-e SVG arc + macron 'ā' render on a_e door choices
                    if not verified_magic_e_phonics_word:
                        has_arc = page.locator('button[data-door-word] svg[data-magic-arc="true"] path[stroke-dasharray="4 4"]').count() >= 1
                        door_text = " ".join(doors.all_inner_texts())
                        if has_arc and "ā" in door_text:
                            verified_magic_e_phonics_word = True

                    # Intentionally tap a WRONG door once to verify wobble + queue_retry append
                    if not verified_wrong_door_retry:
                        wrong_choice = next(c for c in item["choices"] if not c["is_target"])
                        wrong_btn = page.locator(f'button[data-door-word="{wrong_choice["word"]}"]')
                        with page.expect_response(
                            lambda r: r.url.endswith("/api/profiles/sandbox/trials") and r.status == 200
                        ) as wrong_trial_info:
                            wrong_btn.tap()

                        wrong_trial_res = wrong_trial_info.value.json()
                        assert wrong_trial_res["queue_retry"] is True, (
                            f"Expected queue_retry=True after wrong door tap, got {wrong_trial_res}"
                        )
                        # Neutral visual feedback: dimmed wrong door, no punitive modal
                        page.wait_for_function(
                            """(w) => {
                                const el = document.querySelector(`button[data-door-word="${w}"]`);
                                return el && el.className.includes('opacity-55');
                            }""",
                            arg=wrong_choice["word"],
                            timeout=2000,
                        )
                        # Wait past the 450ms wobble cooldown before tapping the target door
                        page.wait_for_timeout(550)
                        queue.append({**item, "item_id": f"{item['item_id']}_retry"})
                        verified_wrong_door_retry = True

                    target_word = item["target_word"]
                    page.locator(f'button[data-door-word="{target_word}"]').tap()
                    page.get_by_text("Open!", exact=True).wait_for(state="visible", timeout=3000)
                    next_btn = page.get_by_role("button", name="Next")
                    if next_btn.is_visible():
                        try:
                            next_btn.click(timeout=1000)
                        except Exception:
                            pass

                elif act_type == "silly_match":
                    # Pictures start hidden behind mystery curtains; reveal via parent button path
                    curtains = page.locator('[data-testid="silly-picture-curtain"]')
                    curtains.first.wait_for(state="visible", timeout=5000)
                    assert curtains.count() == 3
                    assert page.locator("button[data-scene-id]").count() == 0
                    page.locator('[data-testid="reveal-pictures-btn"]').tap()
                    scene_btns = page.locator("button[data-scene-id]")
                    scene_btns.first.wait_for(state="visible", timeout=5000)
                    assert scene_btns.count() == 3
                    silent_e_metrics = page.evaluate(
                        """() => {
                            const silentEl = document.querySelector('[data-word] [data-segment-kind="silent_e"]');
                            if (!silentEl) return null;
                            const wordEl = silentEl.closest('[data-word]');
                            const baseEl = wordEl?.querySelector('[data-segment-kind="consonant"], [data-segment-kind="long_vowel_target"]');
                            const silentSize = parseFloat(getComputedStyle(silentEl).fontSize);
                            const baseSize = baseEl ? parseFloat(getComputedStyle(baseEl).fontSize) : parseFloat(getComputedStyle(wordEl).fontSize);
                            return {
                                silentSize,
                                baseSize,
                                ratio: baseSize > 0 ? silentSize / baseSize : 0,
                                scrollWidth: document.documentElement.scrollWidth,
                                innerWidth: window.innerWidth,
                            };
                        }"""
                    )
                    if silent_e_metrics:
                        assert silent_e_metrics["ratio"] >= 0.82, (
                            f"Expected prominent Magic e in sentence reading (>=0.82x), got {silent_e_metrics}"
                        )
                        assert silent_e_metrics["scrollWidth"] <= silent_e_metrics["innerWidth"], (
                            f"Horizontal overflow in u2_l1 silly_match: {silent_e_metrics}"
                        )
                        verified_sentence_silent_e = True
                    target_choice = next(c for c in item["choices"] if c["is_target"])
                    page.locator(f'button[data-scene-id="{target_choice["scene_id"]}"]').tap()
                    page.get_by_text(target_choice["caption"], exact=True).wait_for(
                        state="visible", timeout=3000
                    )
                    next_btn = page.get_by_role("button", name="Next")
                    if next_btn.is_visible():
                        try:
                            next_btn.click(timeout=1000)
                        except Exception:
                            pass
                else:
                    raise AssertionError(f"Unexpected activity_type in u2_l1: {act_type}")

                idx += 1
                if idx < len(queue):
                    expected_counter = f"{idx + 1} / {len(queue)}"
                    page.get_by_text(expected_counter, exact=True).wait_for(
                        state="visible", timeout=6000
                    )

            assert verified_magic_e_switch_it, "Never verified Magic-e SVG arc + macron 'ā' in Switch-It!"
            assert verified_magic_e_phonics_word, "Never verified Magic-e SVG arc + macron 'ā' in PhonicsWord!"
            assert verified_sentence_silent_e, "Never verified prominent Magic e size in u2_l1 sentence reading!"
            assert verified_wrong_door_retry, "Never verified wrong Word Door wobble + _retry queue!"

            # Confirm Present Unwrap opens cleanly after finishing the appended retry item
            page.locator('button[aria-label^="Open present"]').wait_for(state="visible", timeout=8000)
            recorder.assert_zero_errors()
            assert recorder.has_ok_status("/api/media/videos/a_e.mp4"), (
                "Missing HTTP 200/206 for /api/media/videos/a_e.mp4"
            )
        finally:
            context.close()

        # Part B: Simulated 401 + X-Auth-Login header -> AuthOverlay sign-in prompt
        auth_ctx = browser.new_context(
            viewport={"width": 1280, "height": 800},
            has_touch=True,
            is_mobile=False,
            service_workers="block",
        )
        auth_page = auth_ctx.new_page()
        auth_page_errors: list[str] = []
        auth_page.on("pageerror", lambda err: auth_page_errors.append(str(err)))

        try:
            auth_page.add_init_script("window.localStorage.setItem('readquest_active_child', 'sandbox');")
            auth_page.goto(base_url, wait_until="networkidle")
            auth_page.locator('button[aria-label="Bookshelf"]').wait_for(state="visible", timeout=8000)

            # Intercept /api/profiles/sandbox/books with simulated oauth2-proxy 401 + X-Auth-Login
            auth_page.route(
                "**/api/profiles/sandbox/books",
                lambda route: route.fulfill(
                    status=401,
                    headers={"X-Auth-Login": "https://auth.example.com/login"},
                    body="Unauthorized",
                ),
            )
            intercepted_login_urls: list[str] = []
            auth_page.route(
                "https://auth.example.com/**",
                lambda route: (
                    intercepted_login_urls.append(route.request.url),
                    route.fulfill(status=200, content_type="text/html", body="<html><body>Mock Login</body></html>"),
                )[1],
            )

            auth_page.locator('button[aria-label="Bookshelf"]').tap()

            overlay = auth_page.locator('#auth-overlay[role="dialog"]')
            overlay.wait_for(state="visible", timeout=5000)
            assert overlay.get_by_text("Your session expired").is_visible()
            sign_in_btn = overlay.get_by_role("button", name="Sign In")
            assert sign_in_btn.is_visible()

            sign_in_btn.tap()
            auth_page.wait_for_url("https://auth.example.com/login*", timeout=5000)
            assert intercepted_login_urls, "Sign In did not navigate to X-Auth-Login URL"
            assert "rd=" in intercepted_login_urls[0], (
                f"Expected ?rd= return param on login URL, got {intercepted_login_urls[0]}"
            )
            assert not auth_page_errors, f"Uncaught page errors during AuthOverlay flow: {auth_page_errors}"
        finally:
            auth_ctx.close()
            browser.close()


def test_pwa_auto_update_defers_in_lesson_and_reloads_on_map(live_server: dict[str, Any]) -> None:
    """Verify SW registration doesn't reload on first install, defers auto-reload during an
    active lesson, auto-reloads on returning to the World Map, avoids reload loops for the same
    buildId, and shows a manual 'Update ready — Reload' banner in Parent Lab without auto-reloading.
    """
    base_url = live_server["base_url"]
    recorder = NetworkAndErrorRecorder()
    dist_sw_path = PROJECT_ROOT / "frontend" / "dist" / "sw.js"
    dist_version_path = PROJECT_ROOT / "frontend" / "dist" / "version.json"
    dist_build_id = json.loads(dist_version_path.read_text(encoding="utf-8"))["buildId"]
    dist_sw_text = dist_sw_path.read_text(encoding="utf-8")

    with sync_playwright() as p:
        executable = _find_chromium_executable(p.chromium.executable_path)
        browser = p.chromium.launch(
            executable_path=executable,
            headless=True,
        )
        context = browser.new_context(
            viewport={"width": 1280, "height": 800},
            has_touch=True,
            is_mobile=False,
            service_workers="allow",
        )
        page = context.new_page()
        recorder.attach(page)

        try:
            page.add_init_script("window.localStorage.setItem('readquest_active_child', 'sandbox');")
            page.goto(base_url, wait_until="networkidle")
            page.locator('button[aria-label="Bookshelf"]').wait_for(state="visible", timeout=10000)

            # Set boot marker AFTER initial load; confirm first-time SW install does NOT reload
            page.evaluate("() => { window.__bootMarker = 'boot-1'; }")
            page.wait_for_function(
                """async () => {
                    if (!('serviceWorker' in navigator)) return false;
                    const reg = await navigator.serviceWorker.ready;
                    return Boolean(reg && reg.active);
                }""",
                timeout=8000,
            )
            page.wait_for_timeout(600)
            assert page.evaluate("() => window.__bootMarker") == "boot-1", (
                "First-time SW install unexpectedly triggered a page reload!"
            )

            # Enter u1_l1 lesson so safeToReload becomes false
            with page.expect_response(
                lambda r: r.url.endswith("/api/profiles/sandbox/lessons/u1_l1/start") and r.status == 200
            ):
                page.locator('button[data-node-id="u1_l1"]').tap()

            start_quest_btn = page.locator('[role="dialog"]').get_by_role("button", name="Start Quest!")
            try:
                start_quest_btn.wait_for(state="visible", timeout=2500)
                start_quest_btn.tap()
                start_quest_btn.wait_for(state="hidden", timeout=4000)
            except Exception:
                pass

            page.locator('button[aria-label="Back to Map"]').wait_for(state="visible", timeout=5000)

            # Intercept /version.json and /sw.js to advertise a newer build while Reader is in a lesson
            mock_build = {"id": "e2e-next-build-1"}

            def handle_version(route) -> None:
                route.fulfill(
                    status=200,
                    headers={"Cache-Control": "no-store"},
                    content_type="application/json; charset=utf-8",
                    body=json.dumps({"buildId": mock_build["id"]}),
                )

            def handle_sw(route) -> None:
                route.fulfill(
                    status=200,
                    headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
                    content_type="application/javascript; charset=utf-8",
                    body=dist_sw_text.replace(dist_build_id, mock_build["id"]),
                )

            context.route("**/version.json*", handle_version)
            context.route("**/sw.js", handle_sw)

            # Force immediate update check while inside active lesson
            page.evaluate("() => window.dispatchEvent(new Event('online'))")
            page.wait_for_timeout(1500)
            assert page.evaluate("() => window.__bootMarker") == "boot-1", (
                "PWA auto-reloaded while child was inside an active lesson!"
            )
            assert page.locator('button[aria-label="Back to Map"]').is_visible()

            # Exit back to World Map -> safeToReload becomes true and triggers automatic reload
            with page.expect_event("load", timeout=10000):
                page.locator('button[aria-label="Back to Map"]').tap()

            page.locator('button[aria-label="Bookshelf"]').wait_for(state="visible", timeout=8000)
            assert page.evaluate("() => window.__bootMarker === undefined"), (
                "Expected full page reload upon returning to World Map with pending update!"
            )

            # Anti-reload-loop check: set boot-2, fire online again for same buildId -> no loop
            page.evaluate("() => { window.__bootMarker = 'boot-2'; }")
            page.evaluate("() => window.dispatchEvent(new Event('online'))")
            page.wait_for_timeout(1200)
            assert page.evaluate("() => window.__bootMarker") == "boot-2", (
                "PWA reloaded again for the same buildId within cooldown (reload loop)!"
            )

            # Open Parent Lab, advertise another newer buildId -> must defer reload & show banner
            _open_parent_lab_via_gate(page)
            page.evaluate("() => { window.sessionStorage.removeItem('readquest_pwa_reload_at'); window.sessionStorage.removeItem('readquest_pwa_reload_build'); }")
            mock_build["id"] = "e2e-next-build-2"
            page.evaluate("() => window.dispatchEvent(new Event('online'))")

            banner = page.locator('[data-testid="pwa-update-banner"]')
            banner.wait_for(state="visible", timeout=5000)
            page.wait_for_timeout(800)
            assert page.evaluate("() => window.__bootMarker") == "boot-2", (
                "PWA auto-reloaded inside Parent Lab instead of showing the manual reload banner!"
            )

            # Clicking the Parent Lab banner triggers manual reload
            with page.expect_event("load", timeout=10000):
                banner.tap()

            page.locator('button[aria-label="Bookshelf"]').wait_for(state="visible", timeout=8000)
            assert page.evaluate("() => window.__bootMarker === undefined"), (
                "Expected reload after clicking Parent Lab update banner!"
            )
            recorder.assert_zero_errors()
        finally:
            context.close()
            browser.close()


def test_viewport_scroll_lock_and_fairy_wings(live_server: dict[str, Any]) -> None:
    """Verify root viewport cannot scroll, ParentLab scrolls internally, and fairy wings clear portrait bubble."""
    base_url = live_server["base_url"]

    def _assert_root_locked(page: Page, screen_label: str) -> None:
        metrics = page.evaluate(
            """() => {
                const de = document.documentElement;
                const body = document.body;
                const root = document.getElementById("root");
                return {
                    deOverflowY: getComputedStyle(de).overflowY,
                    bodyOverflowY: getComputedStyle(body).overflowY,
                    rootPosition: root ? getComputedStyle(root).position : "",
                    rootOverflowY: root ? getComputedStyle(root).overflowY : "",
                    deScrollH: de.scrollHeight,
                    deClientH: de.clientHeight,
                    deScrollW: de.scrollWidth,
                    deClientW: de.clientWidth,
                };
            }"""
        )
        assert metrics["deOverflowY"] == "hidden", f"{screen_label}: html overflow-y={metrics['deOverflowY']}"
        assert metrics["bodyOverflowY"] == "hidden", f"{screen_label}: body overflow-y={metrics['bodyOverflowY']}"
        assert metrics["rootPosition"] == "fixed", f"{screen_label}: #root position={metrics['rootPosition']}"
        assert metrics["rootOverflowY"] == "hidden", f"{screen_label}: #root overflow-y={metrics['rootOverflowY']}"
        assert metrics["deScrollH"] == metrics["deClientH"], f"{screen_label}: vertical root overflow {metrics}"
        assert metrics["deScrollW"] == metrics["deClientW"], f"{screen_label}: horizontal root overflow {metrics}"

    # Ensure sandbox has prop_wings equipped for the wing-clearance check
    req = urllib.request.Request(
        f"{base_url}/api/profiles/sandbox/companion",
        data=json.dumps({"avatar_id": "pam", "equipped_props": ["prop_wings", "prop_tiara"]}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=5) as resp:
        assert resp.status == 200

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            executable_path=_find_chromium_executable(p.chromium.executable_path),
        )
        context = browser.new_context(viewport={"width": 1280, "height": 800}, has_touch=True)
        page = context.new_page()
        recorder = NetworkAndErrorRecorder()
        recorder.attach(page)
        try:
            # Select sandbox profile so equipped prop_wings renders on WorldMap and Dress-Up Closet
            page.add_init_script("window.localStorage.setItem('readquest_active_child', 'sandbox');")
            page.goto(base_url, wait_until="networkidle")
            page.locator('button[aria-label="Bookshelf"]').wait_for(state="visible", timeout=8000)

            _assert_root_locked(page, "WorldMap")

            # Verify fairy wings extend generously beyond both sides of the circular portrait
            page.locator('button[aria-label="Companion & Props Closet"]').tap()
            closet = page.locator('[role="dialog"][aria-label="Companion & Props Closet"]')
            closet.wait_for(state="visible", timeout=5000)
            wing_img = closet.locator('[data-testid="companion-prop-wings"]').first
            wing_img.wait_for(state="visible", timeout=5000)
            wing_metrics = page.evaluate(
                """() => {
                    const wing = document.querySelector('[role="dialog"] [data-testid="companion-prop-wings"]');
                    const avatar = wing?.parentElement?.querySelector('img[alt]:not([alt=""])');
                    if (!wing || !avatar) return null;
                    const wb = wing.getBoundingClientRect();
                    const ab = avatar.getBoundingClientRect();
                    return {
                        wingW: wb.width,
                        avatarW: ab.width,
                        leftClear: ab.left - wb.left,
                        rightClear: wb.right - ab.right,
                    };
                }"""
            )
            assert wing_metrics is not None
            assert wing_metrics["wingW"] >= wing_metrics["avatarW"] * 1.75, f"Wings too small: {wing_metrics}"
            assert wing_metrics["leftClear"] > 20 and wing_metrics["rightClear"] > 20, (
                f"Wings blocked by portrait bubble: {wing_metrics}"
            )
            closet.get_by_role("button", name="Close closet").tap()

            # Enter LessonRunner and verify root viewport stays locked
            page.locator('button[data-node-id="u1_l1"]').tap()
            start_quest = page.locator('[role="dialog"]').get_by_role("button", name="Start Quest!")
            if start_quest.is_visible():
                start_quest.tap()
            page.locator('button[aria-label="Back to Map"]').wait_for(state="visible", timeout=5000)
            _assert_root_locked(page, "LessonRunner")
            page.locator('button[aria-label="Back to Map"]').tap()
            page.locator('button[aria-label="Bookshelf"]').wait_for(state="visible", timeout=5000)

            # Enter ParentLab and verify root stays locked while inner .scroll-contain scrolls
            _open_parent_lab_via_gate(page)
            page.get_by_text("ReadQuest Parent Lab", exact=True).wait_for(state="visible", timeout=5000)
            page.wait_for_timeout(400)
            _assert_root_locked(page, "ParentLab")
            inner_metrics = page.evaluate(
                """() => {
                    const el = document.querySelector('#root .scroll-contain');
                    if (!el) return null;
                    return {
                        overflowY: getComputedStyle(el).overflowY,
                        scrollH: el.scrollHeight,
                        clientH: el.clientHeight,
                    };
                }"""
            )
            assert inner_metrics is not None
            assert inner_metrics["overflowY"] == "auto", f"ParentLab inner overflowY={inner_metrics}"
            assert inner_metrics["scrollH"] > inner_metrics["clientH"], (
                f"Expected ParentLab inner container to be scrollable: {inner_metrics}"
            )

            recorder.assert_zero_errors()
        finally:
            context.close()
            browser.close()
