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
from backend.media.image_utils import encode_bytes_to_webp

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
        "video_id": "reward_princess_tea_party",
        "title": "Royal Reading, Reader!",
        "subtitle": "Princess & Unicorn Garden Tea Party",
        "prompt": (
            "Single continuous unbroken shot, no scene cuts, no text or letters on screen. "
            "Photorealistic live-action fairytale cinema shot on a 35mm cinema lens in warm golden afternoon "
            "sunlight with soft bokeh. Inside a sunlit blooming rose-garden gazebo draped with pastel silk "
            "ribbons and twinkling warm fairy lights, two kind, smiling young-adult live-action fairytale "
            "princesses wearing modest shimmering blush-pink and lavender satin ballgowns and delicate silver "
            "tiaras sit at a lace-covered garden table set with floral porcelain teacups, tiered pastel "
            "macarons, and frosted berry cupcakes. Two gentle, majestic photorealistic snowy-white unicorns "
            "with shimmering pearlescent spiral horns and rosebud flower garlands stand happily right beside "
            "the tea table nodding affectionately as the princesses laugh joyfully, clink their porcelain "
            "teacups together, and wave warmly toward the camera while soft rose petals and golden sunlit "
            "sparkles drift on the breeze. Wholesome, bright, kid-safe magical live-action aesthetic. "
            "Audio: joyful upbeat harp and acoustic strings celebration melody, gentle porcelain teacup "
            "clinks, warm happy laughter, and friendly princess voices clearly cheering: "
            "'Cheers to you, Reader! Royal reading!'"
        ),
    },
    {
        "video_id": "reward_princess_caring_unicorn",
        "title": "So Kind & Clever, Reader!",
        "subtitle": "Princess Caring for Her Unicorn",
        "prompt": (
            "Single continuous unbroken shot, no scene cuts, no text or letters on screen. "
            "Photorealistic live-action fairytale cinema shot on a 35mm cinema lens in warm golden morning "
            "sunlight in a blooming wildflower garden beside an enchanting ivy-covered stone castle stable. "
            "A kind, beaming young-adult live-action fairytale princess wearing a modest shimmering rose-pink "
            "and cream satin gown with a delicate silver tiara gently brushes the silky flowing pearl-white "
            "mane of a majestic, affectionate snowy-white unicorn with a glowing opalescent spiraling horn "
            "using a sparkling golden hairbrush. The gentle unicorn leans happily into her touch as she places "
            "a tiny pastel daisy garland near its mane, offers it shiny red strawberries from a little woven "
            "basket, and turns to smile and wave warmly toward the camera while floating golden sparkles and "
            "butterflies drift through the sunlight. Wholesome, bright, kid-safe magical live-action cinema. "
            "Audio: warm enchanting harp, sweet acoustic guitar, sparkling celesta chimes, soft happy giggles, "
            "and a warm friendly princess voice clearly cheering: "
            "'So proud of you, Reader! Wonderful reading!'"
        ),
    },
    {
        "video_id": "reward_princess_riding_unicorn",
        "title": "Gallop & Shine, Reader!",
        "subtitle": "Princess Riding a Magical Unicorn",
        "prompt": (
            "Single continuous unbroken shot, no scene cuts, no text or letters on screen. "
            "Photorealistic live-action fairytale adventure cinema shot on a smooth tracking 35mm lens in "
            "radiant golden-hour sunlight across a lush flower-filled hillside path overlooking a glowing "
            "fairytale castle with pastel flags. A joyful, confident young-adult live-action fairytale princess "
            "in a modest shimmering sky-blue and silver-embroidered riding gown and sparkling tiara rides "
            "gracefully and joyfully atop a majestic snowy-white unicorn with a flowing rainbow-glinted mane "
            "and a gleaming pearlescent spiral horn. As the unicorn canters smoothly through sunlit meadow "
            "flowers, swirling trails of golden stardust, pastel petals, and a soft sunlit rainbow shimmer "
            "behind them while the princess beams and waves happily toward the camera. Wholesome, bright, "
            "kid-safe magical live-action cinema. "
            "Audio: uplifting soaring orchestral strings, triumphant sparkling harp cascade, gentle rhythmic "
            "hoofbeats on soft grass, joyful laughter, and a bright princess voice clearly cheering: "
            "'Way to go, Reader! You are a reading star!'"
        ),
    },
    {
        "video_id": "reward_mermaid_riding_narwhal",
        "title": "Ocean Star, Reader!",
        "subtitle": "Mermaid Riding a Sparkling Narwhal",
        "prompt": (
            "Single continuous unbroken shot, no scene cuts, no text or letters on screen. "
            "Warm vibrant Pixar-style 3D animated sunlit turquoise coral lagoon underwater with "
            "dancing golden sunbeams and colorful glowing coral arches: a cheerful smiling storybook "
            "mermaid princess wearing a sparkly pastel lavender tunic and glittery aqua tail sits "
            "happily on the back of a friendly, smiling plump pastel-blue narwhal whale with big "
            "expressive cartoon eyes and a gleaming golden spiral tusk. Together they swim joyfully "
            "forward through a glowing coral archway surrounded by happy baby dolphins, colorful "
            "clownfish, and shimmering rainbow bubbles as the mermaid waves cheerfully toward the camera. "
            "Audio: joyful upbeat tropical marimba, sparkling harp and steel-drum melody, bubbly "
            "giggles, and cheerful friendly cartoon voices clearly cheering: "
            "'Hooray for Reader! Splash-tastic reading!'"
        ),
    },
    {
        "video_id": "reward_princess_unicorn_tea_castle",
        "title": "Cheers, Princess Reader!",
        "subtitle": "Royal Castle Unicorn Tea Party",
        "prompt": (
            "Single continuous unbroken shot, no scene cuts, no text or letters on screen. "
            "Enchanting Pixar-style 3D animated sunlit fairytale castle balcony draped with pastel silk "
            "bunting, blooming climbing roses, and twinkling fairy lanterns: two adorable smiling storybook "
            "princesses in sparkly blush-pink and sky-blue gowns host a magical tea party at a round golden "
            "table piled with pastel rainbow macarons and star-shaped cupcakes alongside two fluffy baby "
            "unicorns wearing tiny golden crowns and shimmering rainbow manes. The princesses clink tiny "
            "glowing porcelain teacups together as the unicorns hop joyfully and puff clouds of glittery "
            "golden star confetti and floating pastel soap bubbles into the sunny sky. "
            "Audio: bright playful celesta, whimsical harp cascade, gentle teacup clinks, joyful giggles, "
            "and cheerful friendly voices clearly cheering: 'Cheers, Reader! Magical tea party reading!'"
        ),
    },
    {
        "video_id": "reward_mermaid_party",
        "title": "Mermaid Magic, Reader!",
        "subtitle": "Sparkling Coral Mermaid Party",
        "prompt": (
            "Single continuous unbroken shot, no scene cuts, no text or letters on screen. "
            "Photorealistic live-action magical underwater fairytale film in a crystal-clear sunlit turquoise "
            "tropical coral lagoon with dancing golden sunbeams piercing the water from above. Two cheerful, "
            "smiling young-adult live-action mermaids wearing modest shimmering pastel pearl-beaded tops, "
            "delicate floating flower crowns, and glistening iridescent turquoise and rose-gold sequined "
            "mermaid tails glide gracefully and spin joyfully around a colorful glowing coral reef "
            "celebration surrounded by bright tropical clownfish, a friendly swimming sea turtle, and rising "
            "streams of shimmering silver bubbles and soft golden underwater sparkles. Wholesome, bright, "
            "kid-safe magical live-action underwater cinema. "
            "Audio: joyful upbeat tropical harp and sparkling water chimes, happy bubbly laughter, and warm "
            "friendly mermaid voices clearly cheering: 'Hooray for Reader! Magical mermaid reading!'"
        ),
    },
    {
        "video_id": "reward_castle_unicorns",
        "title": "Castle Star, Reader!",
        "subtitle": "Princess & Unicorns at the Castle",
        "prompt": (
            "Single continuous unbroken shot, no scene cuts, no text or letters on screen. "
            "Photorealistic live-action fairytale film in warm golden-hour sunlight on the blooming stone "
            "courtyard of an enchanting ivy-draped white storybook castle with pastel flowerbeds and "
            "fluttering silk banners. A joyful, kind young-adult live-action princess in a modest shimmering "
            "sky-blue and gold embroidered gown and sparkling tiara stands beaming between two majestic, "
            "gentle photorealistic snowy-white unicorns with silky flowing manes, soft pearlescent spiraling "
            "horns, and pastel flower garlands around their necks. The gentle unicorns bob their heads "
            "affectionately beside her as she laughs, waves warmly toward the camera, and tosses a glittering "
            "shower of golden flower petals and sunlit sparkles into the air. Wholesome, bright, kid-safe "
            "live-action fantasy cinema. "
            "Audio: uplifting magical orchestral strings, bright harp cascade, sparkling chimes, happy "
            "laughter, and a warm cheerful princess voice clearly cheering: "
            "'Way to go, Reader! You are a castle reading star!'"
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
        "video_id": "reward_unicorn_tea_garden",
        "title": "Sparkly Tea Time, Reader!",
        "subtitle": "Princess & Baby Unicorn Picnic",
        "prompt": (
            "Single continuous unbroken shot, no scene cuts, no text or letters on screen. "
            "Photorealistic live-action magical fantasy film shot on a 35mm cinema lens in a sunlit "
            "wildflower meadow beside an enchanting stone fairytale castle archway. A kind, smiling "
            "young-adult live-action princess in a modest buttercup-yellow and lilac floral tulle ballgown "
            "with a tiny golden crown sits happily beside a lace picnic blanket set with pastel china teacups "
            "and rainbow berry tarts, laughing with delight as a fluffy photorealistic snowy-white baby "
            "unicorn foal with a tiny shimmering gold horn and starry daisy wreath playfully trots up, bows "
            "gently, and sends swirling golden dandelion fluff and iridescent rainbow soap bubbles drifting "
            "through the warm sunlight. Wholesome, bright, kid-safe magical live-action aesthetic. "
            "Audio: sweet bouncy acoustic guitar, celesta chimes, joyful giggles, and bright warm voices "
            "clearly cheering: 'Awesome reading, Reader! Time for a magical tea party!'"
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
        "video_id": "reward_castle_ballroom_party",
        "title": "Bravo, Princess Reader!",
        "subtitle": "Crystal Castle Unicorn Party",
        "prompt": (
            "Single continuous unbroken shot, no scene cuts, no text or letters on screen. "
            "Enchanting Pixar-style 3D animated grand sunlit fairytale castle terrace with pastel "
            "stained-glass arches, fluttering rainbow banners, and warm golden sunlight: a cheerful smiling "
            "storybook princess in a sparkly lavender-and-gold gown twirls happily with two adorable fluffy "
            "pastel unicorns with shimmering rainbow manes and tiny golden crowns as glowing star balloons, "
            "floating fairy lanterns, and cascades of golden confetti rise across the castle courtyard. "
            "Audio: triumphant playful orchestral chimes, twinkling glockenspiel, joyful harp cascade, "
            "happy cheers, and bright friendly voices clearly cheering: 'Bravo, Reader! Magical reading!'"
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
    {
        "video_id": "reward_mermaid_shell_concert",
        "title": "Undersea Party, Reader!",
        "subtitle": "Mermaid Pearl Shell Dance",
        "prompt": (
            "Single continuous unbroken shot, no scene cuts, no text or letters on screen. "
            "Warm vibrant Pixar-style 3D animated sunlit coral palace courtyard underwater with shimmering "
            "sunbeams: three adorable smiling storybook mermaid friends with glittery pastel pink, aqua, and "
            "sunny-gold tails dance happily around a giant glowing pearl clamshell stage while cheerful baby "
            "dolphins, a tiny seahorse blowing musical rainbow bubbles, and giggling starfish toss shimmering "
            "golden sea-star confetti upward toward the sunny turquoise surface. "
            "Audio: upbeat joyful steel-drum, marimba, and harp dance party fanfare, bubbly giggles, and "
            "cheerful friendly cartoon voices clearly cheering: 'Woohoo, Reader! Super star reading!'"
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
    out_dir: Path | None = None,
) -> dict[str, Any]:
    """Generate, H.264/AAC faststart-encode, and thumbnail one celebratory reward video."""
    target_dir = out_dir or REWARD_VIDEOS_DIR
    target_dir.mkdir(parents=True, exist_ok=True)
    vid_id = spec["video_id"]
    mp4_path = target_dir / f"{vid_id}.mp4"
    poster_path = target_dir / f"{vid_id}.webp"

    if not force and mp4_path.is_file() and mp4_path.stat().st_size > 10_000 and poster_path.is_file():
        print(f"[skip] {vid_id} already exists ({mp4_path.stat().st_size} bytes)")
        return {"video_id": vid_id, "status": "skipped", "mp4": str(mp4_path), "poster": str(poster_path)}

    t0 = time.monotonic()
    last_exc: Exception | None = None
    interaction: Any = None
    video_bytes = b""
    for attempt in range(1, 4):
        try:
            client = genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=600_000))
            print(f"[start] Generating {vid_id} with {OMNI_VIDEO_MODEL} (attempt {attempt}/3)...", flush=True)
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
            print(f"[retry] {vid_id} attempt {attempt} failed ({exc}); sleeping {wait_s}s...", flush=True)
            time.sleep(wait_s)
    if interaction is None or not video_bytes:
        assert last_exc is not None
        raise last_exc

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_root = Path(tmpdir)
        raw_path = tmp_root / f"{vid_id}_raw.mp4"
        raw_path.write_bytes(video_bytes)
        tmp_mp4 = tmp_root / f"{vid_id}.mp4"
        tmp_frame_png = tmp_root / f"{vid_id}_frame.png"
        subprocess.run(
            [
                "ffmpeg", "-y", "-loglevel", "error",
                "-i", str(raw_path),
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "medium", "-crf", "20",
                "-c:a", "aac", "-b:a", "128k",
                "-movflags", "+faststart",
                str(tmp_mp4),
            ],
            check=True,
        )
        subprocess.run(
            [
                "ffmpeg", "-y", "-loglevel", "error",
                "-ss", "1.5", "-i", str(tmp_mp4),
                "-vframes", "1",
                str(tmp_frame_png),
            ],
            check=True,
        )
        mp4_bytes = tmp_mp4.read_bytes()
        webp_bytes = encode_bytes_to_webp(tmp_frame_png.read_bytes())
        stage_mp4 = target_dir / f".{vid_id}.tmp.mp4"
        stage_webp = target_dir / f".{vid_id}.tmp.webp"
        try:
            stage_mp4.write_bytes(mp4_bytes)
            stage_webp.write_bytes(webp_bytes)
            stage_mp4.replace(mp4_path)
            stage_webp.replace(poster_path)
        finally:
            stage_mp4.unlink(missing_ok=True)
            stage_webp.unlink(missing_ok=True)

    elapsed = round(time.monotonic() - t0, 2)
    usage = _usage_summary(interaction)
    print(f"[done] {vid_id} in {elapsed}s ({mp4_path.stat().st_size} bytes) usage={usage}", flush=True)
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
