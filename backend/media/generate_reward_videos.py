"""Celebratory ReadQuest reward video generator using Gemini Omni 1.2 Flash."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from google import genai
from google.genai import types

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.media.gemini_client import load_gemini_api_key

REWARD_VIDEOS_DIR = ROOT_DIR / "data" / "media" / "videos" / "rewards"
OMNI_VIDEO_MODEL = "gemini-omni-1.2-flash"

REWARD_VIDEO_SPECS: list[dict[str, Any]] = [
    {
        "video_id": "reward_muppet_stars",
        "title": "Way to Go, Reader!",
        "subtitle": "Fuzzy Muppet Star Party",
        "prompt": (
            "Single continuous unbroken shot, no scene cuts, no text or letters on screen. "
            "Three adorable fuzzy tactile felt muppet puppet friends — a cheerful sky-blue furry monster, "
            "a sunny yellow fluffy bunny, and a coral-pink teddy bear — jumping joyfully and tossing "
            "glowing golden stars and rainbow confetti toward the camera in a warm sunlit fairy-lit craft theater. "
            "Rich felt fiber texture, bright expressive smiling faces, warm golden lighting. "
            "Audio: upbeat celebratory marimba and glockenspiel fanfare, happy giggles, and cheerful "
            "playful puppet voices clearly cheering: 'Way to go, Reader! Amazing reading!'"
        ),
    },
    {
        "video_id": "reward_zoo_picnic",
        "title": "Super Reader, Reader!",
        "subtitle": "Baby Zoo Meadow Picnic",
        "prompt": (
            "Single continuous unbroken shot, no scene cuts, no text or letters on screen. "
            "Warm joyful Pixar-style 3D animated storybook meadow picnic: an adorable fluffy baby red panda "
            "wearing a tiny blue bow tie, a plump happy baby penguin with rosy cheeks, and a cute little spotted "
            "giraffe bouncing happily, clapping their paws, and celebrating around a sparkling golden star cupcake "
            "while iridescent rainbow soap bubbles and pastel star confetti float upward into a bright sunlit sky. "
            "Audio: joyful upbeat ukulele and sparkling chimes with bright cheerful cartoon voices clearly cheering: "
            "'Hooray, Reader! Super reading!'"
        ),
    },
    {
        "video_id": "reward_fairy_garden",
        "title": "You Did It, Reader!",
        "subtitle": "Fairy Garden Celebration",
        "prompt": (
            "Single continuous unbroken shot, no scene cuts, no text or letters on screen. "
            "Warm tactile lavender and sunny-yellow fuzzy felt puppet friends dancing joyfully beside a tiny "
            "glowing pastel winged unicorn in a magical sunlit fairy garden with twinkling lanterns, "
            "glowing pastel mushrooms, and swirling golden stars rising into the air. "
            "Audio: warm magical harp fanfare, sparkling chimes, soft happy giggles, and cheerful friendly voices "
            "clearly saying: 'Great reading, Reader! You did it!'"
        ),
    },
]


def _usage_summary(interaction: Any) -> dict[str, int]:
    usage = getattr(interaction, "usage", None)
    if usage is None:
        return {}
    out: dict[str, int] = {}
    for field in ("total_input_tokens", "total_thought_tokens", "total_output_tokens", "total_tokens"):
        val = getattr(usage, field, None)
        if val is not None:
            out[field] = int(val)
    return out


def generate_one_reward_video(
    spec: dict[str, Any],
    *,
    api_key: str,
    force: bool = False,
) -> dict[str, Any]:
    """Generate, H.264/AAC faststart-encode, and thumbnail one celebratory reward video."""
    REWARD_VIDEOS_DIR.mkdir(parents=True, exist_ok=True)
    vid_id = spec["video_id"]
    mp4_path = REWARD_VIDEOS_DIR / f"{vid_id}.mp4"
    jpg_path = REWARD_VIDEOS_DIR / f"{vid_id}.jpg"

    if not force and mp4_path.is_file() and mp4_path.stat().st_size > 10_000 and jpg_path.is_file():
        print(f"[skip] {vid_id} already exists ({mp4_path.stat().st_size} bytes)")
        return {"video_id": vid_id, "status": "skipped", "mp4": str(mp4_path), "jpg": str(jpg_path)}

    t0 = time.monotonic()
    client = genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=600_000))
    print(f"[start] Generating {vid_id} with {OMNI_VIDEO_MODEL}...")
    interaction = client.interactions.create(
        model=OMNI_VIDEO_MODEL,
        input=[{"type": "text", "text": spec["prompt"]}],
        response_format={
            "type": "video",
            "delivery": "uri",
            "aspect_ratio": "16:9",
            "resolution": "720p",
            "duration": "6s",
        },
    )
    output_video = getattr(interaction, "output_video", None)
    if not output_video or not getattr(output_video, "uri", None):
        raise RuntimeError(f"No output_video returned for {vid_id}: {interaction}")

    video_bytes = client.files.download(file=output_video.uri)
    with tempfile.TemporaryDirectory() as tmpdir:
        raw_path = Path(tmpdir) / f"{vid_id}_raw.mp4"
        raw_path.write_bytes(video_bytes)

        subprocess.run(
            [
                "ffmpeg", "-y", "-loglevel", "error",
                "-i", str(raw_path),
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "medium", "-crf", "20",
                "-c:a", "aac", "-b:a", "128k",
                "-movflags", "+faststart",
                str(mp4_path),
            ],
            check=True,
        )
        subprocess.run(
            [
                "ffmpeg", "-y", "-loglevel", "error",
                "-ss", "1.5", "-i", str(mp4_path),
                "-vframes", "1", "-q:v", "2",
                str(jpg_path),
            ],
            check=True,
        )

    elapsed = round(time.monotonic() - t0, 2)
    usage = _usage_summary(interaction)
    print(f"[done] {vid_id} in {elapsed}s ({mp4_path.stat().st_size} bytes) usage={usage}")
    return {
        "video_id": vid_id,
        "status": "generated",
        "elapsed_s": elapsed,
        "size_bytes": mp4_path.stat().st_size,
        "usage": usage,
        "mp4": str(mp4_path),
        "jpg": str(jpg_path),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate 3 celebratory Gemini Omni 1.2 Flash reward videos.")
    parser.add_argument("--force", action="store_true", help="Regenerate even if files exist")
    parser.add_argument("--only", help="Generate only the specified video_id")
    args = parser.parse_args()

    api_key = load_gemini_api_key()
    specs = [s for s in REWARD_VIDEO_SPECS if not args.only or s["video_id"] == args.only]
    if not specs:
        raise SystemExit(f"Unknown video_id: {args.only}")

    results: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=len(specs)) as pool:
        futures = {
            pool.submit(generate_one_reward_video, spec, api_key=api_key, force=args.force): spec["video_id"]
            for spec in specs
        }
        for fut in as_completed(futures):
            results.append(fut.result())

    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
