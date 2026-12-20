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
    {
        "video_id": "reward_unicorn_rainbow",
        "title": "Magical Reading, Reader!",
        "subtitle": "Rainbow Unicorn Cloud Slide",
        "prompt": (
            "Single continuous unbroken shot, no scene cuts, no text or letters on screen. "
            "Joyful Pixar-style 3D animated storybook sky: an adorable fluffy pastel-pink baby unicorn "
            "with a shimmering gold horn and rainbow mane sliding giggling down a glowing translucent "
            "rainbow slide onto a soft cotton-candy cloud while tiny sparkling butterflies and golden star "
            "sparkles burst around her in warm sunlit golden-hour light. "
            "Audio: bright cheerful celesta and harp cascade, happy giggles, sparkling chimes, and joyful "
            "cartoon voices clearly cheering: 'Magical reading, Reader! Woohoo!'"
        ),
    },
    {
        "video_id": "reward_puppy_parade",
        "title": "Hooray for Reader!",
        "subtitle": "Puppy & Kitten Balloon Parade",
        "prompt": (
            "Single continuous unbroken shot, no scene cuts, no text or letters on screen. "
            "Warm tactile stop-motion felt craft meadow: a bouncy golden-brown fuzzy felt puppy wearing "
            "a tiny starry party hat, a fluffy cream felt kitten holding a bunch of floating pastel rainbow "
            "balloons, and a cheerful mint-green felt frog dancing and hopping happily in a circle as shiny "
            "gold star confetti rains gently down in bright sunny storybook lighting. "
            "Audio: playful upbeat kazoo and marimba parade tune, happy barks and giggles, and cheerful "
            "puppet voices clearly cheering: 'Hooray for Reader! You are a reading star!'"
        ),
    },
    {
        "video_id": "reward_mermaid_bubbles",
        "title": "Splash-tastic, Reader!",
        "subtitle": "Mermaid Lagoon Bubble Dance",
        "prompt": (
            "Single continuous unbroken shot, no scene cuts, no text or letters on screen. "
            "Warm colorful Pixar-style 3D animated shallow turquoise coral lagoon illuminated by dancing "
            "sunbeams: a cute smiling little storybook mermaid with sparkly lavender tail fins, a cheerful "
            "baby sea turtle, and a giggly pink baby octopus spinning happily together as hundreds of "
            "shimmering iridescent rainbow bubbles and glowing starfish sparkles rise toward the sunlit "
            "water surface. "
            "Audio: playful bubbly steel-drum and marimba melody, cheerful splashy giggles, and bright "
            "friendly voices clearly cheering: 'Awesome reading, Reader! Splash-tastic job!'"
        ),
    },
    {
        "video_id": "reward_bunny_bakery",
        "title": "Sweet Job, Reader!",
        "subtitle": "Bunny Cupcake Confetti Party",
        "prompt": (
            "Single continuous unbroken shot, no scene cuts, no text or letters on screen. "
            "Warm cozy tactile felt-puppet storybook kitchen bathed in golden morning sunlight: two adorable "
            "fuzzy felt bunnies in pastel polka-dot aprons and a tiny plump felt bear happily tossing colorful "
            "rainbow sprinkles and shimmering star confetti over a giant frosted rainbow berry cake as "
            "twinkling fairy lights glow behind them. "
            "Audio: bouncy whimsical xylophone and acoustic guitar jingle, joyful laughter, and cheerful "
            "puppet voices clearly cheering: 'Sweet reading, Reader! You are amazing!'"
        ),
    },
    {
        "video_id": "reward_dragon_fireworks",
        "title": "You Shine, Reader!",
        "subtitle": "Friendly Dragon Star Fireworks",
        "prompt": (
            "Single continuous unbroken shot, no scene cuts, no text or letters on screen. "
            "Enchanting Pixar-style 3D animated twilight hilltop overlooking a fairy-tale castle: a cute "
            "chubby pastel-teal baby dragon with tiny glittery wings and rosy cheeks hopping excitedly and "
            "puffing gentle puffs of harmless golden star-shaped sparkles and pastel rainbow flower-fireworks "
            "up into a starry lavender-blue sky, smiling warmly toward the camera. "
            "Audio: triumphant playful orchestral chimes and twinkling glockenspiel fanfare, happy giggles, "
            "and warm cheerful voices clearly cheering: 'You shine so bright, Reader! Great reading!'"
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
    last_exc: Exception | None = None
    interaction: Any = None
    video_bytes = b""
    for attempt in range(1, 4):
        try:
            client = genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=600_000))
            print(f"[start] Generating {vid_id} with {OMNI_VIDEO_MODEL} (attempt {attempt}/3)...")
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
            break
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            if attempt >= 3:
                raise
            wait_s = 5 * attempt
            print(f"[retry] {vid_id} attempt {attempt} failed ({exc}); sleeping {wait_s}s...")
            time.sleep(wait_s)
    if interaction is None or not video_bytes:
        assert last_exc is not None
        raise last_exc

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
    parser = argparse.ArgumentParser(description="Generate celebratory Gemini Omni 1.2 Flash reward videos.")
    parser.add_argument("--force", action="store_true", help="Regenerate even if files exist")
    parser.add_argument("--only", help="Generate only the specified video_id")
    args = parser.parse_args()

    api_key = load_gemini_api_key()
    specs = [s for s in REWARD_VIDEO_SPECS if not args.only or s["video_id"] == args.only]
    if not specs:
        raise SystemExit(f"Unknown video_id: {args.only}")

    results: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=min(3, len(specs))) as pool:
        futures = {
            pool.submit(generate_one_reward_video, spec, api_key=api_key, force=args.force): spec["video_id"]
            for spec in specs
        }
        for fut in as_completed(futures):
            results.append(fut.result())

    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
