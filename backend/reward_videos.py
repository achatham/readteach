"""Unified reward video catalog and automatic background refill engine.

Ensures children never run out of celebratory reward videos:
- Serves curated `REWARD_VIDEOS` (only when their media files exist on disk)
  plus dynamically generated videos stored in `reward_videos_catalog`.
- Whenever a child's remaining unviewed ready videos drop to or below
  `REWARD_VIDEO_LOW_WATERMARK`, triggers a lock-guarded background refill
  using Gemini Omni 1.2 Flash until `REWARD_VIDEO_REFILL_TARGET` fresh
  unviewed videos are ready on disk.
"""

from __future__ import annotations

import logging
import os
import sqlite3
import tempfile
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from backend.curriculum import REWARD_VIDEO_BY_ID, REWARD_VIDEOS
from backend.db import get_media_dir, utc_now_iso
from backend.media.gemini_client import load_gemini_api_key
from backend.media.generate_reward_videos import generate_one_reward_video
from backend.storage import LocalMediaStorage, get_media_storage
from backend.store import DataStore, as_store, store_session

logger = logging.getLogger(__name__)

REWARD_VIDEO_LOW_WATERMARK = 3
REWARD_VIDEO_REFILL_TARGET = 5
REWARD_VIDEO_MAX_BATCH = 5
REWARD_VIDEO_SPACING_LESSONS = 2
_STALE_PENDING_MINUTES = 20

_REFILL_LOCK = threading.Lock()
_REFILL_IN_PROGRESS = False


# Rich rotating pool of kid-safe, whimsical fairytale/princess/unicorn/mermaid/narwhal concepts
# used when automatically replenishing the reward video buffer.
_AUTO_CONCEPT_BLUEPRINTS: tuple[dict[str, str], ...] = (
    {
        "title_tpl": "Royal Tea Star, {name}!",
        "subtitle": "Princess & Unicorn Starlight Conservatory Tea",
        "style": "live_action",
        "scene": (
            "Inside a sunlit glass fairytale conservatory draped with blooming pastel roses and twinkling "
            "golden fairy lights, a smiling young-adult live-action princess in a modest shimmering "
            "blush-pink satin gown and silver tiara pours sparkling berry tea into floral porcelain "
            "teacups beside two gentle snowy-white unicorns with pearlescent spiraling horns wearing "
            "pastel flower wreaths as rose petals and sunlit sparkles float around them"
        ),
        "audio": (
            "joyful upbeat harp and acoustic strings, gentle porcelain teacup clinks, warm laughter, "
            "and friendly princess voices clearly cheering: 'Royal reading, {name}! Cheers to you!'"
        ),
    },
    {
        "title_tpl": "Gentle Heart, {name}!",
        "subtitle": "Princess Braiding Her Unicorn's Mane",
        "style": "live_action",
        "scene": (
            "In a golden-hour wildflower meadow beside a mossy storybook castle garden arch, a kind "
            "smiling young-adult live-action princess in a modest lavender and cream silk ballgown "
            "gently weaves tiny pastel blossoms and golden ribbons into the silky pearl-white mane of "
            "a calm, affectionate snowy-white unicorn with a softly glowing horn while butterflies and "
            "golden dandelion sparkles dance through the warm sunlight"
        ),
        "audio": (
            "sweet gentle harp and celesta chimes, happy giggles, and a warm friendly princess voice "
            "clearly cheering: 'Amazing reading, {name}! You are so kind and clever!'"
        ),
    },
    {
        "title_tpl": "Ride the Rainbow, {name}!",
        "subtitle": "Princess Riding a Winged Unicorn Over Clouds",
        "style": "pixar_3d",
        "scene": (
            "A radiant Pixar-style 3D animated golden-hour sky filled with cotton-candy pastel clouds "
            "and a glowing translucent rainbow bridge: a joyful smiling storybook princess in a sparkly "
            "rose-and-gold riding gown rides happily atop a fluffy snowy-white winged unicorn with a "
            "rainbow mane and shimmering golden horn as they glide gracefully through sparkling stardust "
            "and floating star balloons, waving warmly toward the camera"
        ),
        "audio": (
            "soaring uplifting orchestral chimes, joyful harp cascade, happy giggles, and bright "
            "friendly voices clearly cheering: 'Way to fly, {name}! Magical reading!'"
        ),
    },
    {
        "title_tpl": "Narwhal Splash, {name}!",
        "subtitle": "Mermaid Riding a Narwhal Through Coral Arches",
        "style": "pixar_3d",
        "scene": (
            "A crystal-clear sunlit turquoise underwater coral kingdom in vibrant Pixar-style 3D "
            "animation with dancing golden sunbeams: a cheerful smiling storybook mermaid princess in a "
            "sparkly lavender tunic and glittery aqua tail sits happily on the back of a friendly smiling "
            "pastel-blue narwhal whale with a gleaming pearl-gold spiral tusk as they swim together under "
            "a glowing rainbow coral arch surrounded by playful baby sea turtles and shimmering silver bubbles"
        ),
        "audio": (
            "upbeat tropical marimba, sparkling harp and steel-drum adventure melody, bubbly giggles, "
            "and cheerful friendly voices clearly cheering: 'Hooray, {name}! Ocean star reading!'"
        ),
    },
    {
        "title_tpl": "Mermaid Sparkle, {name}!",
        "subtitle": "Mermaid & Baby Narwhal Pearl Picnic",
        "style": "pixar_3d",
        "scene": (
            "In a crystal-clear sunlit turquoise tropical lagoon underwater with dancing golden sunbeams, "
            "a cheerful smiling storybook mermaid princess in a sparkling seafoam gown and glistening "
            "iridescent aqua-and-pink tail gently pets a friendly, smiling baby narwhal whale beside "
            "a giant iridescent clamshell glowing with pastel pearls while colorful tropical fish and "
            "shimmering streams of bubbles swirl joyfully upward"
        ),
        "audio": (
            "sparkling underwater harp, gentle water chimes, warm bubbly laughter, and a friendly "
            "mermaid voice clearly cheering: 'Splash-tastic reading, {name}! You did it!'"
        ),
    },
    {
        "title_tpl": "Unicorn Parade, {name}!",
        "subtitle": "Princess Caring for Twin Baby Unicorns",
        "style": "pixar_3d",
        "scene": (
            "A sunny enchanted castle orchard in warm Pixar-style 3D animation with blooming peach trees "
            "and fluttering pastel ribbons: a cheerful smiling storybook princess in a buttercup-yellow "
            "and pink sparkle gown gently brushes and feeds sparkling rainbow berries to two adorable "
            "fluffy baby unicorn foals wearing tiny flower crowns as golden star sparkles and soap "
            "bubbles float joyfully around them"
        ),
        "audio": (
            "playful upbeat acoustic guitar, twinkling glockenspiel, happy giggles, and bright friendly "
            "voices clearly cheering: 'Super reading, {name}! You shine so bright!'"
        ),
    },
    {
        "title_tpl": "Castle Cheers, {name}!",
        "subtitle": "Princess Riding Her Unicorn Along a Starry Beach",
        "style": "live_action",
        "scene": (
            "Along a warm sunlit sparkling pastel seashore at golden hour with gentle turquoise waves "
            "and a fairytale castle glowing on a distant cliff, a joyful smiling young-adult live-action "
            "princess in a modest flowing peach-and-gold gown and delicate tiara rides smoothly atop a "
            "majestic snowy-white unicorn trotting through shallow glistening water splashes as golden "
            "sunlit sparkles drift on the sea breeze"
        ),
        "audio": (
            "uplifting magical strings, sparkling harp cascade, gentle ocean waves, happy laughter, and "
            "a bright warm princess voice clearly cheering: 'Awesome reading, {name}! Keep shining!'"
        ),
    },
    {
        "title_tpl": "Mermaid Melody, {name}!",
        "subtitle": "Mermaid Lagoon Dolphin & Starfish Dance",
        "style": "pixar_3d",
        "scene": (
            "A bright vibrant Pixar-style 3D animated shallow turquoise reef palace filled with dancing "
            "sunbeams: two adorable smiling storybook mermaids with glittery coral-pink and seafoam-green "
            "tails twirl joyfully alongside two playful smiling baby dolphins and a giggling starfish "
            "band tossing shimmering golden sea-star confetti and rainbow bubbles upward"
        ),
        "audio": (
            "upbeat joyful steel-drum, marimba, and twinkling harp fanfare, bubbly laughter, and "
            "cheerful voices clearly cheering: 'Woohoo, {name}! Fantastic reading!'"
        ),
    },
    {
        "title_tpl": "Tea Party Magic, {name}!",
        "subtitle": "Princess & Unicorn Rainbow Cupcake Tea Party",
        "style": "pixar_3d",
        "scene": (
            "A cozy sunlit storybook rose-garden courtyard in warm Pixar-style 3D animation draped with "
            "pastel fairy lights: two cheerful smiling storybook princesses and a fluffy pastel-pink "
            "unicorn wearing a tiny golden crown clink dainty porcelain teacups over a spinning tower of "
            "rainbow cupcakes while golden star confetti and floating heart bubbles fill the air"
        ),
        "audio": (
            "whimsical celesta chimes, cheerful ukulele and harp, gentle teacup clinks, joyful giggles, "
            "and friendly voices clearly cheering: 'Sweet reading, {name}! Tea party time!'"
        ),
    },
    {
        "title_tpl": "Crystal Lagoon, {name}!",
        "subtitle": "Mermaid Riding a Narwhal Past the Pearl Castle",
        "style": "pixar_3d",
        "scene": (
            "An enchanting Pixar-style 3D animated sunlit undersea kingdom overlooking a shimmering "
            "pastel pearl castle: a happy smiling storybook mermaid with a glittery rose-gold tail rides "
            "gracefully atop a friendly smiling lavender-blue narwhal with a glowing golden spiral horn "
            "as glowing jellyfish lanterns, friendly clownfish, and swirls of rainbow sparkles dance "
            "around them"
        ),
        "audio": (
            "magical shimmering harp and marimba celebration tune, bubbly giggles, and cheerful voices "
            "clearly cheering: 'Bravo, {name}! Super star reading!'"
        ),
    },
    {
        "title_tpl": "Fairy Meadow, {name}!",
        "subtitle": "Princess & Unicorn Lantern Garden Party",
        "style": "live_action",
        "scene": (
            "In a blooming pastel-lit fairytale garden gazebo at warm golden sunset, a beaming "
            "young-adult live-action princess in a modest shimmering emerald-and-gold gown waves warmly "
            "beside a gentle snowy-white unicorn with a sparkling pearl horn and tiny silk ribbons "
            "braided in its mane as glowing floating paper lanterns and soft golden firefly sparkles "
            "drift gently skyward"
        ),
        "audio": (
            "warm magical orchestral strings, twinkling glockenspiel, happy laughter, and a cheerful "
            "princess voice clearly cheering: 'Hooray for {name}! Magical reading!'"
        ),
    },
    {
        "title_tpl": "Star Reader, {name}!",
        "subtitle": "Fuzzy Muppet & Unicorn Castle Celebration",
        "style": "felt_puppet",
        "scene": (
            "A warm sunlit tactile stop-motion felt craft fairytale theater: adorable fuzzy felt puppet "
            "friends — a sunny yellow bunny in a tiny crown, a coral-pink bear, and a fluffy pastel felt "
            "baby unicorn with a glittery gold horn — hopping joyfully around a miniature pastel castle "
            "tossing golden star confetti and rainbow ribbons toward the camera"
        ),
        "audio": (
            "playful upbeat marimba, glockenspiel, and acoustic guitar celebration jingle, happy "
            "giggles, and cheerful puppet voices clearly cheering: 'Way to go, {name}! Super reading!'"
        ),
    },
)

_FALLBACK_ADJECTIVES = (
    "Sparkling", "Sunlit", "Rainbow", "Starlight", "Crystal", "Golden", "Enchanted", "Shimmering",
)
_FALLBACK_ACTIVITIES = (
    ("Princess & Unicorn Tea Party", "two smiling storybook princesses hosting a magical porcelain tea party with two gentle pastel unicorns wearing tiny flower crowns"),
    ("Princess Caring for Her Unicorn", "a kind smiling storybook princess brushing the shimmering mane of a snowy-white unicorn and offering it sparkling rainbow berries"),
    ("Princess Riding a Magical Unicorn", "a joyful smiling storybook princess riding gracefully atop a snowy-white unicorn trotting across a blooming rainbow meadow beside a castle"),
    ("Mermaid Riding a Sparkling Narwhal", "a beaming storybook mermaid with a glittery pastel tail riding happily atop a friendly smiling pastel-blue narwhal with a golden spiral horn through a coral lagoon"),
    ("Mermaid Lagoon Celebration", "two cheerful smiling storybook mermaids dancing with playful baby dolphins and glowing sea stars under sunlit ocean beams"),
)


def _rewards_dir(media_dir: Path | None = None) -> Path:
    root = media_dir if media_dir is not None else get_media_dir()
    return root / "videos" / "rewards"


def reward_video_files_exist(video_id: str, media_dir: Path | None = None) -> bool:
    """Return True iff the reward video's MP4 exists and is non-empty in storage."""
    if media_dir is not None:
        mp4_path = _rewards_dir(media_dir) / f"{video_id}.mp4"
        return mp4_path.is_file() and mp4_path.stat().st_size > 1000

    storage = get_media_storage()
    if isinstance(storage, LocalMediaStorage):
        mp4_path = _rewards_dir(None) / f"{video_id}.mp4"
        return mp4_path.is_file() and mp4_path.stat().st_size > 1000

    sizes = storage.list_sizes_prefix("media/videos/rewards/")
    return sizes.get(f"media/videos/rewards/{video_id}.mp4", 0) > 1000


def _has_gemini_api_key() -> bool:
    try:
        return bool(load_gemini_api_key())
    except Exception:  # noqa: BLE001
        return False


def auto_generation_enabled() -> bool:
    """Return True if automatic background reward video generation is allowed."""
    if os.environ.get("READTEACH_FORCE_AUTO_REWARD_VIDEOS") == "1":
        return True
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return False
    if os.environ.get("READTEACH_DISABLE_AUTO_REWARD_VIDEOS") == "1":
        return False
    if os.environ.get("READTEACH_DISABLE_REWARD_ART") == "1":
        return False
    return _has_gemini_api_key()


def get_catalog_reward_videos(
    conn: DataStore | sqlite3.Connection,
    *,
    unlocked_ids: set[str] | None = None,
    include_missing_files: bool = False,
    media_dir: Path | None = None,
) -> list[dict[str, str]]:
    """Return the ordered unified catalog of curated + auto-generated ready reward videos.

    Only includes videos whose MP4 actually exists in storage (or that the child has already
    unlocked, or when `include_missing_files=True`), preventing 404 playback errors.
    """
    store = as_store(conn)
    keep_unlocked = unlocked_ids or set()
    catalog: list[dict[str, str]] = []
    seen_ids: set[str] = set()

    for vid in REWARD_VIDEOS:
        vid_id = vid["video_id"]
        if include_missing_files or vid_id in keep_unlocked or reward_video_files_exist(vid_id, media_dir):
            catalog.append(dict(vid))
            seen_ids.add(vid_id)

    rows = store.list_reward_videos_catalog(status="ready")
    for row in rows:
        vid_id = str(row["video_id"])
        if vid_id in seen_ids:
            continue
        if include_missing_files or vid_id in keep_unlocked or reward_video_files_exist(vid_id, media_dir):
            catalog.append(
                {
                    "video_id": vid_id,
                    "title": str(row["title"]),
                    "subtitle": str(row["subtitle"]),
                    "video_url": str(row["video_url"]),
                    "poster_url": str(row["poster_url"]),
                }
            )
            seen_ids.add(vid_id)

    return catalog


def get_reward_video_meta(conn: DataStore | sqlite3.Connection, video_id: str) -> dict[str, str] | None:
    """Look up metadata for a reward video ID across curated and dynamic catalogs."""
    if video_id in REWARD_VIDEO_BY_ID:
        return dict(REWARD_VIDEO_BY_ID[video_id])
    store = as_store(conn)
    row = store.get_reward_video_catalog_item(video_id)
    if not row:
        return None
    return {
        "video_id": str(row["video_id"]),
        "title": str(row["title"]),
        "subtitle": str(row["subtitle"]),
        "video_url": str(row["video_url"]),
        "poster_url": str(row["poster_url"]),
    }


def _cleanup_stale_pending(conn: DataStore | sqlite3.Connection) -> None:
    store = as_store(conn)
    cutoff = (datetime.now(timezone.utc) - timedelta(minutes=_STALE_PENDING_MINUTES)).isoformat()
    store.fail_stale_pending_reward_videos(cutoff)


def count_pending_reward_videos(conn: DataStore | sqlite3.Connection) -> int:
    store = as_store(conn)
    _cleanup_stale_pending(store)
    return len(store.list_reward_videos_catalog(status="pending"))


def count_unviewed_ready_videos(
    conn: DataStore | sqlite3.Connection,
    child_id: str,
    *,
    media_dir: Path | None = None,
) -> int:
    store = as_store(conn)
    unlocked_ids = {
        str(r["video_id"])
        for r in store.list_reward_video_unlocks(child_id)
    }
    catalog = get_catalog_reward_videos(store, unlocked_ids=unlocked_ids, media_dir=media_dir)
    return sum(
        1
        for v in catalog
        if v["video_id"] not in unlocked_ids and reward_video_files_exist(v["video_id"], media_dir)
    )


def _format_auto_prompt(style: str, scene: str, audio: str) -> str:
    prefix = "Single continuous unbroken shot, no scene cuts, no text or letters on screen. "
    if style == "live_action":
        style_clause = (
            "Photorealistic live-action fairytale cinema shot on a 35mm cinema lens in warm golden "
            "sunlight with soft bokeh. "
        )
        safety_clause = " Wholesome, bright, kid-safe magical live-action aesthetic. "
    elif style == "felt_puppet":
        style_clause = "Warm tactile stop-motion felt craft storybook cinematography with rich felt textures. "
        safety_clause = " Wholesome, bright, joyful kid-safe puppet aesthetic. "
    else:
        style_clause = "Warm vibrant Pixar-style 3D animated storybook cinema in bright magical sunlight. "
        safety_clause = " Wholesome, bright, kid-safe animated fairytale aesthetic. "
    return f"{prefix}{style_clause}{scene}.{safety_clause}Audio: {audio}"


def build_next_auto_video_spec(
    child_name: str,
    used_subtitles: set[str],
    serial_index: int,
) -> dict[str, str]:
    """Build a fresh, non-repeating celebratory reward video spec personalized for `child_name`."""
    safe_name = (child_name or "Reader").strip() or "Reader"
    video_id = f"reward_auto_{uuid.uuid4().hex[:10]}"

    for bp in _AUTO_CONCEPT_BLUEPRINTS:
        if bp["subtitle"].lower() not in used_subtitles:
            title = bp["title_tpl"].format(name=safe_name)
            audio = bp["audio"].format(name=safe_name)
            prompt = _format_auto_prompt(bp["style"], bp["scene"], audio)
            return {
                "video_id": video_id,
                "title": title,
                "subtitle": bp["subtitle"],
                "prompt": prompt,
                "video_url": f"/api/media/videos/rewards/{video_id}.mp4",
                "poster_url": f"/api/media/videos/rewards/{video_id}.webp",
            }

    # Combinatorial infinite fallback once all base blueprints have been generated
    adj = _FALLBACK_ADJECTIVES[serial_index % len(_FALLBACK_ADJECTIVES)]
    act_label, act_scene = _FALLBACK_ACTIVITIES[
        (serial_index // len(_FALLBACK_ADJECTIVES)) % len(_FALLBACK_ACTIVITIES)
    ]
    style = "live_action" if serial_index % 2 == 0 else "pixar_3d"
    subtitle = f"{adj} {act_label} #{serial_index + 1}"
    title = f"Magical Reading, {safe_name}!"
    audio = (
        f"joyful upbeat harp, sparkling glockenspiel chimes, warm happy laughter, and friendly "
        f"voices clearly cheering: 'Way to go, {safe_name}! Super star reading!'"
    )
    prompt = _format_auto_prompt(
        style,
        f"In a {adj.lower()} magical fairytale world bathed in warm sunlight, {act_scene} while "
        f"golden star confetti and rainbow sparkles drift joyfully toward the camera",
        audio,
    )
    return {
        "video_id": video_id,
        "title": title,
        "subtitle": subtitle,
        "prompt": prompt,
        "video_url": f"/api/media/videos/rewards/{video_id}.mp4",
        "poster_url": f"/api/media/videos/rewards/{video_id}.webp",
    }


def refill_reward_videos(
    child_id: str,
    *,
    target_unviewed: int = REWARD_VIDEO_REFILL_TARGET,
    max_generate: int = REWARD_VIDEO_MAX_BATCH,
    generator_fn: Callable[..., dict[str, Any]] | None = None,
    media_dir: Path | None = None,
) -> dict[str, Any]:
    """Top up the reward video catalog until `child_id` has `target_unviewed` ready videos."""
    global _REFILL_IN_PROGRESS

    if generator_fn is None and not auto_generation_enabled():
        with store_session() as store:
            rem = count_unviewed_ready_videos(store, child_id, media_dir=media_dir)
        return {
            "ok": True,
            "skipped": True,
            "reason": "auto_generation_disabled",
            "child_id": child_id,
            "unviewed_ready": rem,
            "generated_ids": [],
        }

    generated_ids: list[str] = []
    consecutive_failures = 0

    with _REFILL_LOCK:
        _REFILL_IN_PROGRESS = True
        try:
            api_key = "" if generator_fn is not None else load_gemini_api_key()
            storage = get_media_storage()
            use_cloud_upload = media_dir is None and not isinstance(storage, LocalMediaStorage)
            out_dir = _rewards_dir(media_dir)

            while len(generated_ids) < max_generate:
                with store_session() as store:
                    prof = store.get_profile(child_id)
                    if not prof:
                        raise KeyError(f"Unknown child_id: {child_id}")
                    child_name = str(prof["name"])

                    unviewed_ready = count_unviewed_ready_videos(
                        store, child_id, media_dir=media_dir
                    )
                    pending_cnt = count_pending_reward_videos(store)
                    if unviewed_ready + pending_cnt >= target_unviewed:
                        return {
                            "ok": True,
                            "child_id": child_id,
                            "unviewed_ready": unviewed_ready,
                            "pending_count": pending_cnt,
                            "generated_ids": generated_ids,
                        }

                    used_subtitles = {v["subtitle"].lower() for v in REWARD_VIDEOS}
                    cat_rows = store.list_reward_videos_catalog(statuses=("ready", "pending"))
                    used_subtitles.update(str(r["subtitle"]).lower() for r in cat_rows)
                    serial_index = len(cat_rows)

                    spec = build_next_auto_video_spec(child_name, used_subtitles, serial_index)
                    now_iso = utc_now_iso()
                    store.insert_reward_video_catalog_item({
                        "video_id": spec["video_id"],
                        "title": spec["title"],
                        "subtitle": spec["subtitle"],
                        "prompt": spec["prompt"],
                        "video_url": spec["video_url"],
                        "poster_url": spec["poster_url"],
                        "source": "auto",
                        "status": "pending",
                        "child_id": child_id,
                        "created_at": now_iso,
                    })

                try:
                    gen = generator_fn or generate_one_reward_video
                    if use_cloud_upload:
                        with tempfile.TemporaryDirectory(prefix="rt_reward_vid_") as tmpdir:
                            tmp_out = Path(tmpdir)
                            gen(spec, api_key=api_key, force=False, out_dir=tmp_out)
                            mp4_file = tmp_out / f"{spec['video_id']}.mp4"
                            poster_file = tmp_out / f"{spec['video_id']}.webp"
                            if not mp4_file.is_file() or mp4_file.stat().st_size <= 1000:
                                raise RuntimeError(
                                    f"Generator finished without producing {spec['video_id']}.mp4"
                                )
                            storage.write_bytes(
                                f"media/videos/rewards/{spec['video_id']}.mp4",
                                mp4_file.read_bytes(),
                                content_type="video/mp4",
                            )
                            if poster_file.is_file():
                                storage.write_bytes(
                                    f"media/videos/rewards/{spec['video_id']}.webp",
                                    poster_file.read_bytes(),
                                    content_type="image/webp",
                                )
                    else:
                        gen(spec, api_key=api_key, force=False, out_dir=out_dir)
                        if not reward_video_files_exist(spec["video_id"], media_dir):
                            raise RuntimeError(
                                f"Generator finished without producing {spec['video_id']}.mp4"
                            )
                    with store_session() as store:
                        store.update_reward_video_catalog_status(spec["video_id"], "ready")
                    generated_ids.append(spec["video_id"])
                    consecutive_failures = 0
                except Exception as exc:  # noqa: BLE001
                    logger.warning(
                        "Auto reward video generation failed for %s: %s", spec["video_id"], exc
                    )
                    with store_session() as store:
                        store.update_reward_video_catalog_status(spec["video_id"], "failed")
                    consecutive_failures += 1
                    if consecutive_failures >= 2:
                        break

            with store_session() as store:
                unviewed_ready = count_unviewed_ready_videos(store, child_id, media_dir=media_dir)
                pending_cnt = count_pending_reward_videos(store)
            return {
                "ok": True,
                "child_id": child_id,
                "unviewed_ready": unviewed_ready,
                "pending_count": pending_cnt,
                "generated_ids": generated_ids,
            }
        finally:
            _REFILL_IN_PROGRESS = False


def refill_reward_videos_background(
    child_id: str,
    *,
    target_unviewed: int = REWARD_VIDEO_REFILL_TARGET,
) -> None:
    """Safe BackgroundTasks wrapper that replenishes reward videos when running low."""
    try:
        refill_reward_videos(child_id, target_unviewed=target_unviewed)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Background reward video refill error for %s: %s", child_id, exc)


def trigger_startup_refill_if_needed(child_id: str | None = None) -> None:
    """Kick off a non-blocking daemon refill on startup if `child_id` is below watermark."""
    if os.environ.get("READTEACH_DISABLE_STARTUP_REFILL") == "1":
        return
    if not auto_generation_enabled():
        return
    try:
        from backend.auth import get_default_child_id

        with store_session() as store:
            resolved_id = (child_id or get_default_child_id() or "").strip()
            prof = store.get_profile(resolved_id) if resolved_id else None
            if not prof and not child_id:
                profiles = store.list_profiles()
                prof = profiles[0] if profiles else None
                resolved_id = str(prof["id"]) if prof else ""
            if not prof or not resolved_id:
                return
            child_id = resolved_id
            unviewed = count_unviewed_ready_videos(store, child_id)
            pending = count_pending_reward_videos(store)
            if unviewed + pending > REWARD_VIDEO_LOW_WATERMARK:
                return
    except Exception as exc:  # noqa: BLE001
        logger.warning("Startup reward video buffer check skipped: %s", exc)
        return

    t = threading.Thread(
        target=refill_reward_videos_background,
        args=(child_id,),
        kwargs={"target_unviewed": REWARD_VIDEO_REFILL_TARGET},
        name=f"reward-video-refill-{child_id}",
        daemon=True,
    )
    t.start()
