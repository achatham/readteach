"""Chapter 1 phonics curriculum, grapheme segmenter, Switch-It chains, Word Doors, Silly Sentences, and Mini-Books."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

# Canonical phonemes (Chapter 1 + Chapter 2: Magic-e i_e/o_e/u_e, wh, ng)
PHONEME_IDS: tuple[str, ...] = (
    "s", "t", "p", "n", "m", "d", "g", "c", "k", "r", "h", "b", "f", "l",
    "w", "j", "v", "x", "y", "z",
    "a", "e", "i", "o", "u",
    "sh", "ch", "th", "ck", "ll", "ss", "ff", "wh", "ng",
    "a_e", "i_e", "o_e", "u_e",
)

SINGLE_VOWELS = frozenset({"a", "e", "i", "o", "u"})
SINGLE_CONSONANTS = frozenset({
    "s", "t", "p", "n", "m", "d", "g", "c", "k", "r", "h", "b", "f", "l",
    "w", "j", "v", "x", "y", "z",
})
DIGRAPHS: tuple[str, ...] = ("sh", "ch", "th", "ck", "ll", "ss", "ff", "wh", "ng")
VALID_SEGMENT_KINDS = frozenset({
    "consonant",
    "short_vowel",
    "digraph",
    "long_vowel_target",
    "silent_e",
    "sight",
})
VALID_SENTENCE_SEGMENT_KINDS = VALID_SEGMENT_KINDS | frozenset({"punctuation"})

# Explicit sight words (never sounded out letter-by-letter; e.g., 'A' must not play short /æ/)
SIGHT_WORDS = frozenset({"a", "the", "to", "is", "has", "of"})
VC_HIGH_FREQ = frozenset({"in", "on", "it"})
EXPLICIT_DEC_ALLOWLIST = frozenset({"and"})

# Book/story-only words with tied double-letter endings (NOT permitted in Chapter 1 drills)
BOOK_SPECIAL_WORDS: dict[str, int] = {
    "shell": 1,  # sh + e + ll
    "chick": 3,  # ch + i + ck
    "thick": 4,  # th + i + ck
}

NON_MAGIC_E_EXCEPTIONS = frozenset({
    "have", "are", "come", "some", "done", "gone", "love", "give", "live",
    "none", "one", "there", "where", "were", "here", "more", "sure", "blue", "true",
})

# Strict L55 drill graphemes per unit (Units 1-4 Chapter 1; Units 5-8 Chapter 2)
DRILL_GRAPHEMES_BY_UNIT: dict[int, frozenset[str]] = {
    1: SINGLE_CONSONANTS | SINGLE_VOWELS | frozenset({"sh"}),
    2: SINGLE_CONSONANTS | SINGLE_VOWELS | frozenset({"sh", "a_e"}),
    3: SINGLE_CONSONANTS | SINGLE_VOWELS | frozenset({"sh", "a_e", "ch"}),
    4: SINGLE_CONSONANTS | SINGLE_VOWELS | frozenset({"sh", "a_e", "ch", "th"}),
    5: SINGLE_CONSONANTS | SINGLE_VOWELS | frozenset({"sh", "a_e", "ch", "th", "i_e"}),
    6: SINGLE_CONSONANTS | SINGLE_VOWELS | frozenset({"sh", "a_e", "ch", "th", "i_e", "o_e", "u_e"}),
    7: SINGLE_CONSONANTS | SINGLE_VOWELS | frozenset({"sh", "a_e", "ch", "th", "i_e", "o_e", "u_e", "ck", "ll", "ss", "ff"}),
    8: SINGLE_CONSONANTS | SINGLE_VOWELS | frozenset({"sh", "a_e", "ch", "th", "i_e", "o_e", "u_e", "ck", "ll", "ss", "ff", "wh", "ng"}),
}

PROMPT_AUDIO_TEXTS: dict[str, str] = {
    "tap_word": "Tap the word!",
    "build_word": "Build the word!",
    "change_one": "Change just one sound!",
    "read_match": "Read and tap the picture!",
    "showtime_cheer": "Showtime! Go find a grown-up to hear you read!",
    "present_yay": "Hooray! Tap your present to open it!",
    "hasty_slow": "Whoa speedy! Let us look at every sound.",
}

COMPANIONS: list[dict[str, str]] = [
    {
        "id": "pam",
        "name": "Pam",
        "title": "Rainbow Princess",
        "image_url": "/api/media/art/companions/pam.webp",
    },
    {
        "id": "pip",
        "name": "Pip",
        "title": "Giggle Fairy",
        "image_url": "/api/media/art/companions/pip.webp",
    },
    {
        "id": "gus",
        "name": "Gus",
        "title": "Fuzzy Blue Felt Puppet",
        "image_url": "/api/media/art/companions/gus.webp",
    },
    {
        "id": "mim",
        "name": "Mim",
        "title": "Fuzzy Magenta Felt Puppet Diva",
        "image_url": "/api/media/art/companions/mim.webp",
    },
]
COMPANION_IDS = frozenset(c["id"] for c in COMPANIONS)

STICKERS: list[dict[str, str]] = [
    {"item_id": "sticker_crown", "name": "Sparkly Rainbow Crown", "image_url": "/api/media/art/stickers/sticker_crown.webp"},
    {"item_id": "sticker_wand", "name": "Starlight Sparkle Wand", "image_url": "/api/media/art/stickers/sticker_wand.webp"},
    {"item_id": "sticker_unicorn", "name": "Rainbow Unicorn", "image_url": "/api/media/art/stickers/sticker_unicorn.webp"},
    {"item_id": "sticker_cupcake", "name": "Party Cupcake", "image_url": "/api/media/art/stickers/sticker_cupcake.webp"},
    {"item_id": "sticker_rainbow", "name": "Double Rainbow", "image_url": "/api/media/art/stickers/sticker_rainbow.webp"},
    {"item_id": "sticker_puppet", "name": "Giggle Puppet Star", "image_url": "/api/media/art/stickers/sticker_puppet.webp"},
    {"item_id": "sticker_butterfly", "name": "Shimmer Butterfly", "image_url": "/api/media/art/stickers/sticker_butterfly.webp"},
    {"item_id": "sticker_castle_flag", "name": "Castle Banner Flag", "image_url": "/api/media/art/stickers/sticker_castle_flag.webp"},
    {"item_id": "sticker_mermaid", "name": "Sparkling Mermaid", "image_url": "/api/media/art/stickers/sticker_mermaid.webp"},
    {"item_id": "sticker_dragon", "name": "Friendly Baby Dragon", "image_url": "/api/media/art/stickers/sticker_dragon.webp"},
    {"item_id": "sticker_narwhal", "name": "Rainbow Narwhal", "image_url": "/api/media/art/stickers/sticker_narwhal.webp"},
    {"item_id": "sticker_kitty", "name": "Princess Kitty", "image_url": "/api/media/art/stickers/sticker_kitty.webp"},
    {"item_id": "sticker_puppy", "name": "Ribbon Puppy", "image_url": "/api/media/art/stickers/sticker_puppy.webp"},
    {"item_id": "sticker_balloon", "name": "Starry Hot Air Balloon", "image_url": "/api/media/art/stickers/sticker_balloon.webp"},
    {"item_id": "sticker_chest", "name": "Gem Treasure Chest", "image_url": "/api/media/art/stickers/sticker_chest.webp"},
    {"item_id": "sticker_teapot", "name": "Magic Fairy Teapot", "image_url": "/api/media/art/stickers/sticker_teapot.webp"},
    {"item_id": "sticker_book", "name": "Glowing Storybook", "image_url": "/api/media/art/stickers/sticker_book.webp"},
    {"item_id": "sticker_owl", "name": "Cozy Reading Owl", "image_url": "/api/media/art/stickers/sticker_owl.webp"},
    {"item_id": "sticker_toadstool", "name": "Fairy Toadstool House", "image_url": "/api/media/art/stickers/sticker_toadstool.webp"},
    {"item_id": "sticker_ice_cream", "name": "Rainbow Swirl Cone", "image_url": "/api/media/art/stickers/sticker_ice_cream.webp"},
]

# Pre-placed character friends in Sticker Castle so crowns/wands can go right on them!
STARTER_CHARACTER_STICKERS: list[tuple[str, str, float, float]] = [
    ("sticker_pam", "Princess Pam", 0.30, 0.73),
    ("sticker_pip", "Fairy Pip", 0.58, 0.50),
    ("sticker_gus", "Gus Puppet", 0.69, 0.75),
    ("sticker_mim", "Mim Puppet", 0.45, 0.79),
]

PROPS: list[dict[str, str]] = [
    {"item_id": "prop_tiara", "name": "Star Tiara", "image_url": "/api/media/art/props/prop_tiara.webp"},
    {"item_id": "prop_wings", "name": "Fairy Wings", "image_url": "/api/media/art/props/prop_wings.webp"},
    {"item_id": "prop_glasses", "name": "Silly Star Glasses", "image_url": "/api/media/art/props/prop_glasses.webp"},
    {"item_id": "prop_bowtie", "name": "Polka Bowtie", "image_url": "/api/media/art/props/prop_bowtie.webp"},
]
PROP_IDS = frozenset(p["item_id"] for p in PROPS)

DANCE_STYLES: tuple[str, ...] = ("rainbow_twirl", "muppet_wiggle", "fairy_spin")

VIDEOS: list[dict[str, Any]] = [
    {"skill_id": "sh", "unit": 1, "first_node_id": "u1_l1", "title": "S + H = Sh!", "video_url": "/api/media/videos/sh.mp4"},
    {"skill_id": "a_e", "unit": 2, "first_node_id": "u2_l1", "title": "Magic E Makes A Say Ā!", "video_url": "/api/media/videos/a_e.mp4"},
    {"skill_id": "ch", "unit": 3, "first_node_id": "u3_l1", "title": "C + H = Ch!", "video_url": "/api/media/videos/ch.mp4"},
    {"skill_id": "th", "unit": 4, "first_node_id": "u4_l1", "title": "T + H = Th!", "video_url": "/api/media/videos/th.mp4"},
    {"skill_id": "i_e", "unit": 5, "first_node_id": "u5_l1", "title": "Magic E Makes I Say Ī!", "video_url": "/api/media/videos/i_e.mp4"},
    {"skill_id": "o_e", "unit": 6, "first_node_id": "u6_l1", "title": "Magic E Makes O Say Ō & U Say Ū!", "video_url": "/api/media/videos/o_e.mp4"},
    {"skill_id": "ck_floss", "unit": 7, "first_node_id": "u7_l1", "title": "C + K = Ck & Double Friends!", "video_url": "/api/media/videos/ck_floss.mp4"},
    {"skill_id": "wh_ng", "unit": 8, "first_node_id": "u8_l1", "title": "W + H = Wh & N + G = Ng!", "video_url": "/api/media/videos/wh_ng.mp4"},
]

REWARD_VIDEOS: list[dict[str, str]] = [
    {
        "video_id": "reward_muppet_stars",
        "title": "Way to Go, Reader!",
        "subtitle": "Fuzzy Muppet Star Party",
        "video_url": "/api/media/videos/rewards/reward_muppet_stars.mp4",
        "poster_url": "/api/media/videos/rewards/reward_muppet_stars.webp",
    },
    {
        "video_id": "reward_zoo_picnic",
        "title": "Super Reader!",
        "subtitle": "Baby Zoo Meadow Picnic",
        "video_url": "/api/media/videos/rewards/reward_zoo_picnic.mp4",
        "poster_url": "/api/media/videos/rewards/reward_zoo_picnic.webp",
    },
    {
        "video_id": "reward_fairy_garden",
        "title": "You Did It!",
        "subtitle": "Fairy Garden Celebration",
        "video_url": "/api/media/videos/rewards/reward_fairy_garden.mp4",
        "poster_url": "/api/media/videos/rewards/reward_fairy_garden.webp",
    },
    {
        "video_id": "reward_unicorn_rainbow",
        "title": "Magical Reading!",
        "subtitle": "Rainbow Unicorn Cloud Slide",
        "video_url": "/api/media/videos/rewards/reward_unicorn_rainbow.mp4",
        "poster_url": "/api/media/videos/rewards/reward_unicorn_rainbow.webp",
    },
    {
        "video_id": "reward_puppy_parade",
        "title": "Hooray for You!",
        "subtitle": "Puppy & Kitten Balloon Parade",
        "video_url": "/api/media/videos/rewards/reward_puppy_parade.mp4",
        "poster_url": "/api/media/videos/rewards/reward_puppy_parade.webp",
    },
    {
        "video_id": "reward_mermaid_bubbles",
        "title": "Splash-tastic Reading!",
        "subtitle": "Mermaid Lagoon Bubble Dance",
        "video_url": "/api/media/videos/rewards/reward_mermaid_bubbles.mp4",
        "poster_url": "/api/media/videos/rewards/reward_mermaid_bubbles.webp",
    },
    {
        "video_id": "reward_princess_tea_party",
        "title": "Royal Reading!",
        "subtitle": "Princess & Unicorn Garden Tea Party",
        "video_url": "/api/media/videos/rewards/reward_princess_tea_party.mp4",
        "poster_url": "/api/media/videos/rewards/reward_princess_tea_party.webp",
    },
    {
        "video_id": "reward_princess_caring_unicorn",
        "title": "So Kind & Clever!",
        "subtitle": "Princess Caring for Her Unicorn",
        "video_url": "/api/media/videos/rewards/reward_princess_caring_unicorn.mp4",
        "poster_url": "/api/media/videos/rewards/reward_princess_caring_unicorn.webp",
    },
    {
        "video_id": "reward_princess_riding_unicorn",
        "title": "Gallop & Shine!",
        "subtitle": "Princess Riding a Magical Unicorn",
        "video_url": "/api/media/videos/rewards/reward_princess_riding_unicorn.mp4",
        "poster_url": "/api/media/videos/rewards/reward_princess_riding_unicorn.webp",
    },
    {
        "video_id": "reward_mermaid_riding_narwhal",
        "title": "Ocean Star!",
        "subtitle": "Mermaid Riding a Sparkling Narwhal",
        "video_url": "/api/media/videos/rewards/reward_mermaid_riding_narwhal.mp4",
        "poster_url": "/api/media/videos/rewards/reward_mermaid_riding_narwhal.webp",
    },
    {
        "video_id": "reward_mermaid_party",
        "title": "Mermaid Magic!",
        "subtitle": "Sparkling Coral Mermaid Party",
        "video_url": "/api/media/videos/rewards/reward_mermaid_party.mp4",
        "poster_url": "/api/media/videos/rewards/reward_mermaid_party.webp",
    },
    {
        "video_id": "reward_unicorn_tea_garden",
        "title": "Sparkly Tea Time!",
        "subtitle": "Princess & Baby Unicorn Tea Picnic",
        "video_url": "/api/media/videos/rewards/reward_unicorn_tea_garden.mp4",
        "poster_url": "/api/media/videos/rewards/reward_unicorn_tea_garden.webp",
    },
    {
        "video_id": "reward_princess_unicorn_tea_castle",
        "title": "Cheers, Reading Star!",
        "subtitle": "Royal Castle Unicorn Tea Party",
        "video_url": "/api/media/videos/rewards/reward_princess_unicorn_tea_castle.mp4",
        "poster_url": "/api/media/videos/rewards/reward_princess_unicorn_tea_castle.webp",
    },
    {
        "video_id": "reward_mermaid_shell_concert",
        "title": "Undersea Party!",
        "subtitle": "Mermaid Pearl Shell Dance",
        "video_url": "/api/media/videos/rewards/reward_mermaid_shell_concert.mp4",
        "poster_url": "/api/media/videos/rewards/reward_mermaid_shell_concert.webp",
    },
    {
        "video_id": "reward_castle_unicorns",
        "title": "Castle Star!",
        "subtitle": "Princess & Unicorns at the Castle",
        "video_url": "/api/media/videos/rewards/reward_castle_unicorns.mp4",
        "poster_url": "/api/media/videos/rewards/reward_castle_unicorns.webp",
    },
    {
        "video_id": "reward_castle_ballroom_party",
        "title": "Bravo, Reading Star!",
        "subtitle": "Crystal Castle Unicorn Party",
        "video_url": "/api/media/videos/rewards/reward_castle_ballroom_party.mp4",
        "poster_url": "/api/media/videos/rewards/reward_castle_ballroom_party.webp",
    },
    {
        "video_id": "reward_bunny_bakery",
        "title": "Sweet Job!",
        "subtitle": "Bunny Cupcake Confetti Party",
        "video_url": "/api/media/videos/rewards/reward_bunny_bakery.mp4",
        "poster_url": "/api/media/videos/rewards/reward_bunny_bakery.webp",
    },
    {
        "video_id": "reward_dragon_fireworks",
        "title": "You Shine!",
        "subtitle": "Friendly Dragon Star Fireworks",
        "video_url": "/api/media/videos/rewards/reward_dragon_fireworks.mp4",
        "poster_url": "/api/media/videos/rewards/reward_dragon_fireworks.webp",
    },
]
REWARD_VIDEO_BY_ID: dict[str, dict[str, str]] = {v["video_id"]: v for v in REWARD_VIDEOS}

NODES: list[dict[str, Any]] = [
    {"node_id": "u1_l1", "unit": 1, "title": "Ship & Fish", "skill_id": "sh", "node_type": "solo", "intro_video_url": "/api/media/videos/sh.mp4", "book_id": None},
    {"node_id": "u1_l2", "unit": 1, "title": "Wish in a Dish", "skill_id": "sh", "node_type": "solo", "intro_video_url": None, "book_id": None},
    {"node_id": "u1_l3", "unit": 1, "title": "Shop on the Ship", "skill_id": "sh", "node_type": "solo", "intro_video_url": None, "book_id": None},
    {"node_id": "u1_show", "unit": 1, "title": "The Big Wish", "skill_id": "sh", "node_type": "showtime", "intro_video_url": None, "book_id": "book_u1"},
    {"node_id": "u2_l1", "unit": 2, "title": "Cap to Cape", "skill_id": "a_e", "node_type": "solo", "intro_video_url": "/api/media/videos/a_e.mp4", "book_id": None},
    {"node_id": "u2_l2", "unit": 2, "title": "Bake a Cake", "skill_id": "a_e", "node_type": "solo", "intro_video_url": None, "book_id": None},
    {"node_id": "u2_l3", "unit": 2, "title": "Wave at the Gate", "skill_id": "a_e", "node_type": "solo", "intro_video_url": None, "book_id": None},
    {"node_id": "u2_show", "unit": 2, "title": "A Cake in a Cape", "skill_id": "a_e", "node_type": "showtime", "intro_video_url": None, "book_id": "book_u2"},
    {"node_id": "u3_l1", "unit": 3, "title": "Chip & Chop", "skill_id": "ch", "node_type": "solo", "intro_video_url": "/api/media/videos/ch.mp4", "book_id": None},
    {"node_id": "u3_l2", "unit": 3, "title": "Chick & Chat", "skill_id": "ch", "node_type": "solo", "intro_video_url": None, "book_id": None},
    {"node_id": "u3_l3", "unit": 3, "title": "Ship vs. Chip", "skill_id": "ch", "node_type": "solo", "intro_video_url": None, "book_id": None},
    {"node_id": "u3_show", "unit": 3, "title": "Chick Chat on the Ship", "skill_id": "ch", "node_type": "showtime", "intro_video_url": None, "book_id": "book_u3"},
    {"node_id": "u4_l1", "unit": 4, "title": "Path & Bath", "skill_id": "th", "node_type": "solo", "intro_video_url": "/api/media/videos/th.mp4", "book_id": None},
    {"node_id": "u4_l2", "unit": 4, "title": "Thin & With", "skill_id": "th", "node_type": "solo", "intro_video_url": None, "book_id": None},
    {"node_id": "u4_l3", "unit": 4, "title": "Digraph Dash", "skill_id": "th", "node_type": "solo", "intro_video_url": None, "book_id": None},
    {"node_id": "u4_show", "unit": 4, "title": "The Bath on the Path", "skill_id": "th", "node_type": "showtime", "intro_video_url": None, "book_id": "book_u4"},
    # Chapter 2 (Land 2) — Units 5-8
    {"node_id": "u5_l1", "unit": 5, "title": "Kit to Kite", "skill_id": "i_e", "node_type": "solo", "intro_video_url": "/api/media/videos/i_e.mp4", "book_id": None},
    {"node_id": "u5_l2", "unit": 5, "title": "Ride & Shine", "skill_id": "i_e", "node_type": "solo", "intro_video_url": None, "book_id": None},
    {"node_id": "u5_l3", "unit": 5, "title": "Pine & Five", "skill_id": "i_e", "node_type": "solo", "intro_video_url": None, "book_id": None},
    {"node_id": "u5_show", "unit": 5, "title": "A Kite in the Pine", "skill_id": "i_e", "node_type": "showtime", "intro_video_url": None, "book_id": "book_u5"},
    {"node_id": "u6_l1", "unit": 6, "title": "Hop to Hope", "skill_id": "o_e", "node_type": "solo", "intro_video_url": "/api/media/videos/o_e.mp4", "book_id": None},
    {"node_id": "u6_l2", "unit": 6, "title": "Rose & Cone", "skill_id": "o_e", "node_type": "solo", "intro_video_url": None, "book_id": None},
    {"node_id": "u6_l3", "unit": 6, "title": "Cube & Tune", "skill_id": "o_e", "node_type": "solo", "intro_video_url": None, "book_id": None},
    {"node_id": "u6_show", "unit": 6, "title": "The Rose in the Cove", "skill_id": "o_e", "node_type": "showtime", "intro_video_url": None, "book_id": "book_u6"},
    {"node_id": "u7_l1", "unit": 7, "title": "Duck & Sock", "skill_id": "ck_floss", "node_type": "solo", "intro_video_url": "/api/media/videos/ck_floss.mp4", "book_id": None},
    {"node_id": "u7_l2", "unit": 7, "title": "Bell & Shell", "skill_id": "ck_floss", "node_type": "solo", "intro_video_url": None, "book_id": None},
    {"node_id": "u7_l3", "unit": 7, "title": "Moss & Puff", "skill_id": "ck_floss", "node_type": "solo", "intro_video_url": None, "book_id": None},
    {"node_id": "u7_show", "unit": 7, "title": "The Duck and the Bell", "skill_id": "ck_floss", "node_type": "showtime", "intro_video_url": None, "book_id": "book_u7"},
    {"node_id": "u8_l1", "unit": 8, "title": "Whale & Whip", "skill_id": "wh_ng", "node_type": "solo", "intro_video_url": "/api/media/videos/wh_ng.mp4", "book_id": None},
    {"node_id": "u8_l2", "unit": 8, "title": "Ring & King", "skill_id": "wh_ng", "node_type": "solo", "intro_video_url": None, "book_id": None},
    {"node_id": "u8_l3", "unit": 8, "title": "Sing & Wing", "skill_id": "wh_ng", "node_type": "solo", "intro_video_url": None, "book_id": None},
    {"node_id": "u8_show", "unit": 8, "title": "A Song on the Wing", "skill_id": "wh_ng", "node_type": "showtime", "intro_video_url": None, "book_id": "book_u8"},
]
NODE_BY_ID: dict[str, dict[str, Any]] = {n["node_id"]: n for n in NODES}

_MAGIC_E_RE = re.compile(r"^([a-z]*)([aiou])([bcdfghjklmnpqrstvwxz])e(s?)$")
_MAGIC_E_INFO: dict[str, tuple[str, str]] = {
    "a": ("a_e", "ā"),
    "i": ("i_e", "ī"),
    "o": ("o_e", "ō"),
    "u": ("u_e", "ū"),
}
_TOKEN_STRIP_RE = re.compile(r"^([^A-Za-z]*?)([A-Za-z]+)([^A-Za-z]*?)$")


def _word_audio_url(word: str) -> str:
    lower = word.lower()
    return f"/api/media/audio/words/{lower}.mp3"


def strip_word_punctuation(raw_word: str) -> tuple[str, str, str]:
    """Split a surface token into (leading_punct, clean_word, trailing_punct)."""
    m = _TOKEN_STRIP_RE.match(raw_word.strip())
    if not m:
        return "", raw_word.strip(), ""
    return m.group(1), m.group(2), m.group(3)


def _segment_prefix(orig_slice: str, lower_slice: str) -> list[dict[str, Any]]:
    """Segment a non-Magic-e span left-to-right into digraphs, short vowels, and consonants."""
    segments: list[dict[str, Any]] = []
    i = 0
    n = len(lower_slice)
    while i < n:
        if i + 2 <= n and lower_slice[i : i + 2] in DIGRAPHS:
            dig = lower_slice[i : i + 2]
            segments.append({
                "text": orig_slice[i : i + 2],
                "grapheme_id": dig,
                "kind": "digraph",
                "audio_url": f"/api/media/audio/phonemes/{dig}.mp3",
            })
            i += 2
            continue

        ch_lower = lower_slice[i]
        ch_orig = orig_slice[i]
        if ch_lower in SINGLE_VOWELS:
            segments.append({
                "text": ch_orig,
                "grapheme_id": ch_lower,
                "kind": "short_vowel",
                "audio_url": f"/api/media/audio/phonemes/{ch_lower}.mp3",
            })
        else:
            audio = f"/api/media/audio/phonemes/{ch_lower}.mp3" if ch_lower in SINGLE_CONSONANTS else None
            segments.append({
                "text": ch_orig,
                "grapheme_id": ch_lower,
                "kind": "consonant",
                "audio_url": audio,
            })
        i += 1
    return segments


def segment_word(word: str) -> tuple[list[dict[str, Any]], bool]:
    """Segment a clean word into PhonicsWord segment dicts. Returns (segments, is_sight_word)."""
    _, clean, _ = strip_word_punctuation(word)
    if not clean:
        return [], False

    lower = clean.lower()

    # Sight words: explicit single whole-word segment so e.g. 'A' never plays /æ/
    if lower in SIGHT_WORDS or lower in {"i", "she", "he", "we", "me", "be", "you", "my", "by", "for", "are", "was", "have", "said", "go", "no", "so", "do"}:
        return [
            {
                "text": clean,
                "grapheme_id": lower,
                "kind": "sight",
                "audio_url": _word_audio_url(lower),
            }
        ], True

    # Magic-e `a_e`, `i_e`, `o_e`, `u_e` (including regular -s inflection like 'makes', 'rides', 'waves')
    if lower not in NON_MAGIC_E_EXCEPTIONS:
        m = _MAGIC_E_RE.match(lower)
        if m:
            prefix_lower = m.group(1)
            vowel_lower = m.group(2)
            prefix_len = len(prefix_lower)
            if not any(v in SINGLE_VOWELS for v in prefix_lower) and vowel_lower in _MAGIC_E_INFO:
                gid, macron = _MAGIC_E_INFO[vowel_lower]
                segments = _segment_prefix(clean[:prefix_len], prefix_lower)
                v_idx = prefix_len
                c_idx = prefix_len + 1
                e_idx = prefix_len + 2
                segments.append({
                    "text": clean[v_idx],
                    "grapheme_id": gid,
                    "kind": "long_vowel_target",
                    "macron": macron,
                    "link_group": 1,
                    "audio_url": f"/api/media/audio/phonemes/{gid}.mp3",
                })
                c_lower = lower[c_idx]
                segments.append({
                    "text": clean[c_idx],
                    "grapheme_id": c_lower,
                    "kind": "consonant",
                    "audio_url": f"/api/media/audio/phonemes/{c_lower}.mp3" if c_lower in SINGLE_CONSONANTS else None,
                })
                segments.append({
                    "text": clean[e_idx],
                    "grapheme_id": gid,
                    "kind": "silent_e",
                    "link_group": 1,
                    "audio_url": None,
                })
                if m.group(4):
                    s_idx = prefix_len + 3
                    segments.append({
                        "text": clean[s_idx],
                        "grapheme_id": "s",
                        "kind": "consonant",
                        "audio_url": "/api/media/audio/phonemes/s.mp3",
                    })
                return segments, False

    return _segment_prefix(clean, lower), False


def infer_word_skill_id(word: str) -> str | None:
    """Infer the primary phonics skill_id for a word (None for sight words)."""
    _, clean, _ = strip_word_punctuation(word)
    if not clean:
        return None
    segments, is_sight = segment_word(clean)
    if is_sight:
        return None
    gids = {seg["grapheme_id"] for seg in segments}
    if "wh" in gids or "ng" in gids:
        return "wh_ng"
    if "o_e" in gids or "u_e" in gids:
        return "o_e"
    if "i_e" in gids:
        return "i_e"
    if "a_e" in gids:
        return "a_e"
    if "th" in gids:
        return "th"
    if "ch" in gids:
        return "ch"
    if "sh" in gids:
        return "sh"
    if gids.intersection({"ck", "ll", "ss", "ff"}):
        return "ck_floss"
    return "cvc_bd"


GRAPHEME_TO_SKILL_ID: dict[str, str] = {
    "sh": "sh",
    "ch": "ch",
    "th": "th",
    "a_e": "a_e",
    "i_e": "i_e",
    "o_e": "o_e",
    "u_e": "o_e",
    "ck": "ck_floss",
    "ll": "ck_floss",
    "ss": "ck_floss",
    "ff": "ck_floss",
    "wh": "wh_ng",
    "ng": "wh_ng",
}


def grapheme_skill_id(grapheme_id: str) -> str | None:
    """Return the skill_id governing a pattern grapheme, or None for single CVC letters."""
    return GRAPHEME_TO_SKILL_ID.get(grapheme_id.lower())


def _resolve_word_scaffold_from_skills(
    segments: list[dict[str, Any]],
    is_sight: bool,
    fallback_scaffold: int,
    skill_scaffolds: dict[str, int],
) -> int:
    if is_sight:
        return 0
    pattern_levels = [
        int(skill_scaffolds.get(sk, fallback_scaffold))
        for seg in segments
        if (sk := grapheme_skill_id(str(seg.get("grapheme_id", "")))) is not None
    ]
    if pattern_levels:
        return max(0, min(3, max(pattern_levels)))
    return max(0, min(3, int(skill_scaffolds.get("cvc_bd", fallback_scaffold))))


def build_phonics_word(
    word: str,
    scaffold_level: int = 3,
    *,
    skill_scaffolds: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Build a PhonicsWord payload conforming strictly to CONTRACT.md §4.

    When ``skill_scaffolds`` is provided, each pattern segment (digraph, long_vowel_target,
    silent_e) carries its own per-grapheme ``scaffold_level`` so retiring one pattern
    (e.g. setting ``ch`` to S0) immediately retires its helper across every word and view.
    """
    _, clean, _ = strip_word_punctuation(word)
    lower = clean.lower()
    segments, is_sight = segment_word(clean)
    clamped = max(0, min(3, int(scaffold_level)))
    if skill_scaffolds is not None and not is_sight:
        enriched: list[dict[str, Any]] = []
        for seg in segments:
            seg_copy = dict(seg)
            if seg_copy["kind"] in ("digraph", "long_vowel_target", "silent_e"):
                sk = grapheme_skill_id(str(seg_copy["grapheme_id"]))
                if sk is not None and sk in skill_scaffolds:
                    seg_copy["scaffold_level"] = max(0, min(3, int(skill_scaffolds[sk])))
            enriched.append(seg_copy)
        segments = enriched
    payload: dict[str, Any] = {
        "word": clean,
        "scaffold_level": clamped,
        "audio_url": _word_audio_url(lower),
        "segments": segments,
    }
    if is_sight:
        payload["is_sight_word"] = True
    return payload


def build_sentence_tokens(
    text: str,
    scaffold_level: int = 3,
    skill_scaffolds: dict[str, int] | None = None,
) -> list[dict[str, Any]]:
    """Tokenize a sentence or mini-book page into clickable word tokens with punctuation segments."""
    tokens: list[dict[str, Any]] = []
    for raw_tok in text.split():
        leading, clean, trailing = strip_word_punctuation(raw_tok)
        if not clean:
            continue
        if skill_scaffolds is not None:
            raw_segs, is_sight = segment_word(clean)
            word_scaffold = _resolve_word_scaffold_from_skills(
                raw_segs, is_sight, scaffold_level, skill_scaffolds
            )
        else:
            word_scaffold = scaffold_level

        word_token = build_phonics_word(
            clean,
            scaffold_level=word_scaffold,
            skill_scaffolds=skill_scaffolds,
        )
        segments = list(word_token["segments"])
        if leading:
            segments.insert(0, {
                "text": leading,
                "grapheme_id": leading,
                "kind": "punctuation",
                "audio_url": None,
            })
        if trailing:
            segments.append({
                "text": trailing,
                "grapheme_id": trailing,
                "kind": "punctuation",
                "audio_url": None,
            })
        word_token["segments"] = segments
        tokens.append({
            "word": raw_tok,
            "clean_word": clean,
            "leading": leading,
            "trailing": trailing,
            "word_token": word_token,
        })
    return tokens


def word_grapheme_tiles(word: str) -> list[str]:
    """Return Switch-It tile texts for a word (chunky digraphs plus individual letter tiles)."""
    segments, _ = segment_word(word)
    return [seg["text"].lower() for seg in segments]


def _word_tile_dicts(word: str) -> list[dict[str, Any]]:
    """Return tile_bank dicts for a word, ensuring Magic-e emits grapheme_id='magic_e' and audio_url=None."""
    segments, _ = segment_word(word)
    tiles: list[dict[str, Any]] = []
    for seg in segments:
        if seg["kind"] == "silent_e":
            tiles.append({"grapheme_id": "magic_e", "text": "e", "audio_url": None})
        elif seg["kind"] == "long_vowel_target":
            gid = seg["grapheme_id"]
            tiles.append({
                "grapheme_id": gid,
                "text": seg["text"].lower(),
                "audio_url": f"/api/media/audio/phonemes/{gid}.mp3",
            })
        else:
            gid = seg["grapheme_id"]
            tiles.append({
                "grapheme_id": gid,
                "text": seg["text"].lower(),
                "audio_url": f"/api/media/audio/phonemes/{gid}.mp3",
            })
    return tiles


def _tile_dict_from_id(tile_id: str) -> dict[str, Any]:
    """Build a distractor tile_bank entry from a grapheme or 'magic_e' identifier."""
    if tile_id == "magic_e":
        return {"grapheme_id": "magic_e", "text": "e", "audio_url": None}
    if tile_id in {"a_e", "i_e", "o_e", "u_e"}:
        return {
            "grapheme_id": tile_id,
            "text": tile_id[0],
            "audio_url": f"/api/media/audio/phonemes/{tile_id}.mp3",
        }
    return {
        "grapheme_id": tile_id,
        "text": tile_id,
        "audio_url": f"/api/media/audio/phonemes/{tile_id}.mp3",
    }


def _compute_single_edit(prev_tiles: list[str], curr_tiles: list[str]) -> int:
    """Compute changed_index for a 1-grapheme substitution, insertion, or deletion; raises on >1 edit."""
    if prev_tiles == curr_tiles:
        raise ValueError(f"Duplicate adjacent Switch-It step: {prev_tiles}")

    if len(prev_tiles) == len(curr_tiles):
        diffs = [i for i, (a, b) in enumerate(zip(prev_tiles, curr_tiles)) if a != b]
        if len(diffs) != 1:
            raise ValueError(f"Expected 1 grapheme substitution between {prev_tiles} and {curr_tiles}, got {len(diffs)}")
        return diffs[0]

    if abs(len(prev_tiles) - len(curr_tiles)) == 1:
        shorter, longer = (prev_tiles, curr_tiles) if len(prev_tiles) < len(curr_tiles) else (curr_tiles, prev_tiles)
        for i in range(len(longer)):
            candidate = longer[:i] + longer[i + 1 :]
            if candidate == shorter:
                return i if len(curr_tiles) > len(prev_tiles) else min(i, len(curr_tiles) - 1)
        raise ValueError(f"Edit distance > 1 between {prev_tiles} and {curr_tiles}")

    raise ValueError(f"Length difference > 1 between {prev_tiles} and {curr_tiles}")


# ---------------------------------------------------------------------------
# Strict L55 Switch-It Chains (ZERO blends, ZERO ck/ll, 1 grapheme/step)
# ---------------------------------------------------------------------------

RAW_SWITCH_IT_CHAINS: dict[str, dict[str, Any]] = {
    "u1_l1": {
        "chain_id": "u1_chain_1",
        "skill_id": "sh",
        "words": ["fish", "wish", "dish", "dash", "cash"],
        "extra_tiles": ["w", "s", "b"],
    },
    "u1_l2": {
        "chain_id": "u1_chain_2",
        "skill_id": "sh",
        "words": ["ship", "shop", "shot", "shut", "shush"],
        "extra_tiles": ["s", "b", "d"],
    },
    "u1_l3": {
        "chain_id": "u1_chain_3",
        "skill_id": "sh",
        "words": ["big", "dig", "dish", "wish", "fish"],
        "extra_tiles": ["s", "p", "b"],
    },
    "u2_l1": {
        "chain_id": "u2_chain_1",
        "skill_id": "a_e",
        "words": ["cap", "cape", "tape", "tame", "game", "gate"],
        "extra_tiles": ["magic_e", "b", "s"],
    },
    "u2_l2": {
        "chain_id": "u2_chain_2",
        "skill_id": "a_e",
        "words": ["mad", "made", "make", "cake", "lake", "bake"],
        "extra_tiles": ["magic_e", "t", "p"],
    },
    "u2_l3": {
        "chain_id": "u2_chain_3",
        "skill_id": "a_e",
        "words": ["cat", "cap", "cape", "cave", "wave"],
        "extra_tiles": ["magic_e", "m", "d"],
        "lesson_start": 1,
    },
    "u3_l1": {
        "chain_id": "u3_chain_1",
        "skill_id": "ch",
        "words": ["cat", "chat", "chap", "chip", "ship", "shop"],
        "extra_tiles": ["ch", "sh", "s"],
    },
    "u3_l2": {
        "chain_id": "u3_chain_2",
        "skill_id": "ch",
        "words": ["shop", "chop", "chip", "chin", "shin"],
        "extra_tiles": ["ch", "sh", "s"],
    },
    "u3_l3": {
        "chain_id": "u3_chain_3",
        "skill_id": "ch",
        "words": ["dish", "wish", "fish", "fin", "chin", "chip"],
        "extra_tiles": ["ch", "sh", "s"],
        "lesson_start": 3,
    },
    "u4_l1": {
        "chain_id": "u4_chain_1",
        "skill_id": "th",
        "words": ["bad", "bat", "bath", "path", "math", "mash"],
        "extra_tiles": ["th", "sh", "d"],
    },
    "u4_l2": {
        "chain_id": "u4_chain_2",
        "skill_id": "th",
        "words": ["pin", "tin", "thin", "then", "them", "hem"],
        "extra_tiles": ["th", "sh", "ch"],
    },
    "u4_l3": {
        "chain_id": "u4_chain_3",
        "skill_id": "th",
        "words": ["dish", "dash", "mash", "math", "path", "bath"],
        "extra_tiles": ["th", "sh", "d"],
    },
    # Chapter 2 — Unit 5 (i_e)
    "u5_l1": {
        "chain_id": "u5_chain_1",
        "skill_id": "i_e",
        "words": ["kit", "kite", "bite", "bike", "like", "line"],
        "extra_tiles": ["magic_e", "d", "sh"],
    },
    "u5_l2": {
        "chain_id": "u5_chain_2",
        "skill_id": "i_e",
        "words": ["rid", "ride", "hide", "hive", "five", "fine"],
        "extra_tiles": ["magic_e", "b", "ch"],
    },
    "u5_l3": {
        "chain_id": "u5_chain_3",
        "skill_id": "i_e",
        "words": ["pin", "pine", "fine", "dine", "line", "shine"],
        "extra_tiles": ["magic_e", "ch", "b"],
    },
    # Chapter 2 — Unit 6 (o_e & u_e)
    "u6_l1": {
        "chain_id": "u6_chain_1",
        "skill_id": "o_e",
        "words": ["hop", "hope", "rope", "rode", "code", "cone"],
        "extra_tiles": ["magic_e", "b", "d"],
    },
    "u6_l2": {
        "chain_id": "u6_chain_2",
        "skill_id": "o_e",
        "words": ["not", "note", "nose", "rose", "hose", "hole"],
        "extra_tiles": ["magic_e", "p", "c"],
    },
    "u6_l3": {
        "chain_id": "u6_chain_3",
        "skill_id": "o_e",
        "words": ["cut", "cute", "cube", "tube", "tune", "dune"],
        "extra_tiles": ["magic_e", "b", "m"],
    },
    # Chapter 2 — Unit 7 (ck & Floss ll/ss/ff)
    "u7_l1": {
        "chain_id": "u7_chain_1",
        "skill_id": "ck_floss",
        "words": ["duck", "buck", "back", "pack", "pick", "chick"],
        "extra_tiles": ["ck", "ch", "sh"],
    },
    "u7_l2": {
        "chain_id": "u7_chain_2",
        "skill_id": "ck_floss",
        "words": ["bell", "shell", "sell", "well", "will", "hill"],
        "extra_tiles": ["ll", "sh", "ch"],
    },
    "u7_l3": {
        "chain_id": "u7_chain_3",
        "skill_id": "ck_floss",
        "words": ["fill", "hill", "hiss", "miss", "moss", "boss"],
        "extra_tiles": ["ss", "ff", "d"],
    },
    # Chapter 2 — Unit 8 (wh & ng)
    "u8_l1": {
        "chain_id": "u8_chain_1",
        "skill_id": "wh_ng",
        "words": ["hip", "whip", "chip", "ship", "shin", "thin"],
        "extra_tiles": ["wh", "ch", "sh", "th"],
    },
    "u8_l2": {
        "chain_id": "u8_chain_2",
        "skill_id": "wh_ng",
        "words": ["ring", "king", "wing", "sing", "song", "long"],
        "extra_tiles": ["ng", "wh", "th"],
    },
    "u8_l3": {
        "chain_id": "u8_chain_3",
        "skill_id": "wh_ng",
        "words": ["bang", "rang", "sang", "song", "long", "gong"],
        "extra_tiles": ["ng", "wh", "b", "d"],
    },
}


def _enrich_tile_with_scaffold(
    td: dict[str, Any],
    *,
    word_skill_id: str | None,
    fallback_scaffold: int,
    skill_scaffolds: dict[str, int] | None,
) -> dict[str, Any]:
    if skill_scaffolds is None:
        return td
    gid = str(td.get("grapheme_id", ""))
    sk = word_skill_id if gid == "magic_e" else grapheme_skill_id(gid)
    if sk is not None and sk in skill_scaffolds:
        return {**td, "scaffold_level": max(0, min(3, int(skill_scaffolds[sk])))}
    return {**td, "scaffold_level": max(0, min(3, int(fallback_scaffold)))}


def build_switch_it_chain(
    node_id: str,
    scaffold_level: int = 3,
    *,
    max_steps: int | None = None,
    variation_index: int = 0,
    avoid_words: tuple[str, ...] | list[str] | None = None,
    skill_scaffolds: dict[str, int] | None = None,
) -> list[dict[str, Any]]:
    """Construct validated Switch-It items for a solo node, with optional replay rotation."""
    spec = RAW_SWITCH_IT_CHAINS[node_id]
    chain_id = spec["chain_id"]
    skill_id = spec["skill_id"]
    full_words = list(spec["words"])
    extra_tiles = spec["extra_tiles"]

    all_chain_tile_dicts: list[dict[str, Any]] = []
    seen_texts_global: set[str] = set()
    for w in full_words:
        for td in _word_tile_dicts(w):
            if td["text"] not in seen_texts_global:
                all_chain_tile_dicts.append(td)
                seen_texts_global.add(td["text"])

    words = full_words
    if max_steps is not None and 0 < max_steps < len(full_words):
        canonical_start = min(int(spec.get("lesson_start", 0)), max(0, len(full_words) - max_steps))
        canonical = full_words[canonical_start : canonical_start + max_steps]
        if variation_index <= 0 and not avoid_words:
            words = canonical
        else:
            canonical_tuple = tuple(w.lower() for w in canonical)
            canonical_set = set(canonical_tuple)
            seen_candidates: set[tuple[str, ...]] = {canonical_tuple}
            alt_candidates: list[tuple[bool, int, int, list[str]]] = []

            for i in range(0, len(full_words) - max_steps + 1):
                fwd = full_words[i : i + max_steps]
                fwd_tuple = tuple(w.lower() for w in fwd)
                if fwd_tuple not in seen_candidates and any(
                    infer_word_skill_id(w) == skill_id for w in fwd
                ):
                    seen_candidates.add(fwd_tuple)
                    overlap = len(canonical_set.intersection(fwd_tuple))
                    alt_candidates.append((False, overlap, -i, fwd))

                rev = list(reversed(fwd))
                rev_tuple = tuple(w.lower() for w in rev)
                same_len = len({len(word_grapheme_tiles(w)) for w in rev}) == 1
                if (
                    same_len
                    and rev_tuple not in seen_candidates
                    and any(infer_word_skill_id(w) == skill_id for w in rev)
                ):
                    seen_candidates.add(rev_tuple)
                    overlap = len(canonical_set.intersection(rev_tuple))
                    alt_candidates.append((True, overlap, -i, rev))

            alt_candidates.sort(key=lambda entry: (entry[0], entry[1], entry[2]))
            ordered_pool = [entry[3] for entry in alt_candidates] + [canonical]

            avoid_tuple = tuple(w.lower() for w in (avoid_words or ()))
            if avoid_tuple:
                filtered = [cand for cand in ordered_pool if tuple(w.lower() for w in cand) != avoid_tuple]
                if filtered:
                    ordered_pool = filtered

            words = ordered_pool[(max(1, variation_index) - 1) % len(ordered_pool)]

    items: list[dict[str, Any]] = []
    prev_tiles: list[str] | None = None
    for idx, word in enumerate(words):
        tiles = word_grapheme_tiles(word)
        changed_index = None if prev_tiles is None else _compute_single_edit(prev_tiles, tiles)

        bank_by_text: dict[str, dict[str, Any]] = {}
        bank_order: list[str] = []
        word_tiles = _word_tile_dicts(word)
        word_needs_magic_e = any(td["grapheme_id"] == "magic_e" for td in word_tiles)
        word_skill = infer_word_skill_id(word)

        def _add_tile(td: dict[str, Any]) -> None:
            if not word_needs_magic_e and td["grapheme_id"] == "magic_e":
                return
            txt = td["text"]
            if txt not in bank_by_text:
                bank_by_text[txt] = _enrich_tile_with_scaffold(
                    td,
                    word_skill_id=word_skill,
                    fallback_scaffold=scaffold_level,
                    skill_scaffolds=skill_scaffolds,
                )
                bank_order.append(txt)

        # Target word's own tiles determine exact phoneme/magic_e metadata first
        for td in word_tiles:
            _add_tile(td)

        # Include next step's new tile (when not leaking silent magic_e into CVC steps)
        if idx + 1 < len(words):
            for td in _word_tile_dicts(words[idx + 1]):
                _add_tile(td)

        # Fill up to 7 tiles with curated distractors
        for ext_id in extra_tiles:
            if len(bank_order) >= 7:
                break
            _add_tile(_tile_dict_from_id(ext_id))
        for td in all_chain_tile_dicts:
            if len(bank_order) >= 7:
                break
            _add_tile(td)

        items.append({
            "activity_type": "switch_it",
            "skill_id": skill_id,
            "chain_id": chain_id,
            "step_index": idx,
            "target_word": word,
            "scaffold_level": scaffold_level,
            "word_token": build_phonics_word(
                word,
                scaffold_level=scaffold_level,
                skill_scaffolds=skill_scaffolds,
            ),
            "prompt_audio_url": (
                "/api/media/audio/prompts/build_word.mp3"
                if idx == 0
                else "/api/media/audio/prompts/change_one.mp3"
            ),
            "target_audio_url": _word_audio_url(word),
            "target_graphemes": tiles,
            "tile_bank": [bank_by_text[t] for t in bank_order],
            "changed_index": changed_index,
        })
        prev_tiles = tiles

    return items


# ---------------------------------------------------------------------------
# Strict L55 Word Doors (Minimal-pair CVC + sh/a_e/ch; ZERO ll/ck/blends)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class WordDoorSpec:
    skill_id: str
    target: str
    distractors: tuple[tuple[str, str], tuple[str, str]]


WORD_DOORS_BY_NODE: dict[str, list[WordDoorSpec]] = {
    "u1_l1": [
        WordDoorSpec("sh", "ship", (("sip", "sh->s"), ("shop", "i->o"))),
        WordDoorSpec("sh", "fish", (("fit", "sh->t"), ("dish", "f->d"))),
        WordDoorSpec("sh", "wish", (("win", "sh->n"), ("dish", "w->d"))),
        WordDoorSpec("cvc_bd", "big", (("dig", "b->d"), ("bag", "i->a"))),
    ],
    "u1_l2": [
        WordDoorSpec("sh", "shop", (("sop", "sh->s"), ("ship", "o->i"))),
        WordDoorSpec("sh", "shut", (("hut", "sh->h"), ("shot", "u->o"))),
        WordDoorSpec("sh", "rush", (("rug", "sh->g"), ("rash", "u->a"))),
        WordDoorSpec("sh", "shed", (("red", "sh->r"), ("bed", "sh->b"))),
        WordDoorSpec("cvc_bd", "bed", (("bad", "e->a"), ("red", "b->r"))),
    ],
    "u1_l3": [
        WordDoorSpec("sh", "dish", (("did", "sh->d"), ("dash", "i->a"))),
        WordDoorSpec("sh", "dash", (("dad", "sh->d"), ("dish", "a->i"))),
        WordDoorSpec("sh", "cash", (("cat", "sh->t"), ("mash", "c->m"))),
        WordDoorSpec("sh", "mash", (("mat", "sh->t"), ("cash", "m->c"))),
        WordDoorSpec("cvc_bd", "dad", (("bad", "d->b"), ("did", "a->i"))),
    ],
    "u2_l1": [
        WordDoorSpec("a_e", "cape", (("cap", "a_e->a"), ("tape", "c->t"))),
        WordDoorSpec("a_e", "tape", (("tap", "a_e->a"), ("cape", "t->c"))),
        WordDoorSpec("a_e", "cap", (("cape", "a->a_e"), ("cat", "p->t"))),
        WordDoorSpec("a_e", "tap", (("tape", "a->a_e"), ("top", "a->o"))),
        WordDoorSpec("a_e", "tame", (("tap", "a_e->a"), ("game", "t->g"))),
        WordDoorSpec("a_e", "gate", (("get", "a_e->e"), ("game", "t->m"))),
        WordDoorSpec("cvc_bd", "bug", (("dug", "b->d"), ("bag", "u->a"))),
    ],
    "u2_l2": [
        WordDoorSpec("a_e", "made", (("mad", "a_e->a"), ("make", "d->k"))),
        WordDoorSpec("a_e", "make", (("mat", "a_e->a"), ("cake", "m->c"))),
        WordDoorSpec("a_e", "cake", (("cat", "a_e->a"), ("bake", "c->b"))),
        WordDoorSpec("a_e", "lake", (("lap", "a_e->a"), ("bake", "l->b"))),
        WordDoorSpec("cvc_bd", "bad", (("dad", "b->d"), ("bed", "a->e"))),
    ],
    "u2_l3": [
        WordDoorSpec("a_e", "cave", (("cab", "a_e->a"), ("wave", "c->w"))),
        WordDoorSpec("a_e", "wave", (("wag", "a_e->a"), ("cave", "w->c"))),
        WordDoorSpec("a_e", "bake", (("bat", "a_e->a"), ("lake", "b->l"))),
        WordDoorSpec("a_e", "game", (("gum", "a_e->u"), ("gate", "m->t"))),
        WordDoorSpec("cvc_bd", "dig", (("big", "d->b"), ("dog", "i->o"))),
    ],
    "u3_l1": [
        WordDoorSpec("ch", "chat", (("cat", "ch->c"), ("chap", "t->p"))),
        WordDoorSpec("ch", "chip", (("ship", "ch->sh"), ("chop", "i->o"))),
        WordDoorSpec("ch", "chop", (("shop", "ch->sh"), ("hop", "ch->h"))),
        WordDoorSpec("cvc_bd", "big", (("dig", "b->d"), ("bog", "i->o"))),
    ],
    "u3_l2": [
        WordDoorSpec("ch", "chin", (("shin", "ch->sh"), ("win", "ch->w"))),
        WordDoorSpec("ch", "chap", (("cap", "ch->c"), ("chip", "a->i"))),
        WordDoorSpec("ch", "rich", (("rush", "ch->sh"), ("dish", "r->d"))),
        WordDoorSpec("ch", "much", (("mud", "ch->d"), ("mug", "ch->g"))),
    ],
    "u3_l3": [
        WordDoorSpec("ch", "such", (("sun", "ch->n"), ("shut", "ch->t"))),
        WordDoorSpec("ch", "chip", (("sip", "ch->s"), ("ship", "ch->sh"))),
        WordDoorSpec("ch", "chop", (("shop", "ch->sh"), ("cop", "ch->c"))),
        WordDoorSpec("ch", "rich", (("rip", "ch->p"), ("dish", "ch->sh"))),
    ],
    "u4_l1": [
        WordDoorSpec("th", "bath", (("bash", "th->sh"), ("bat", "th->t"))),
        WordDoorSpec("th", "path", (("pat", "th->t"), ("rash", "th->sh"))),
        WordDoorSpec("th", "math", (("mash", "th->sh"), ("mat", "th->t"))),
        WordDoorSpec("cvc_bd", "big", (("dig", "b->d"), ("bag", "i->a"))),
    ],
    "u4_l2": [
        WordDoorSpec("th", "thin", (("tin", "th->t"), ("shin", "th->sh"))),
        WordDoorSpec("th", "then", (("ten", "th->t"), ("than", "e->a"))),
        WordDoorSpec("th", "this", (("his", "th->h"), ("thin", "s->n"))),
        WordDoorSpec("sh", "dish", (("fish", "d->f"), ("dash", "i->a"))),
    ],
    "u4_l3": [
        WordDoorSpec("th", "with", (("wish", "th->sh"), ("win", "th->n"))),
        WordDoorSpec("th", "that", (("chat", "th->ch"), ("hat", "th->h"))),
        WordDoorSpec("th", "moth", (("mop", "th->p"), ("pot", "th->t"))),
        WordDoorSpec("ch", "rich", (("dish", "ch->sh"), ("rip", "ch->p"))),
    ],
    # Chapter 2 — Unit 5 (i_e)
    "u5_l1": [
        WordDoorSpec("i_e", "kite", (("kit", "i_e->i"), ("bite", "k->b"))),
        WordDoorSpec("i_e", "bike", (("bit", "i_e->i"), ("bake", "i_e->a_e"))),
        WordDoorSpec("i_e", "bite", (("bit", "i_e->i"), ("kite", "b->k"))),
        WordDoorSpec("cvc_bd", "dig", (("big", "d->b"), ("dog", "i->o"))),
    ],
    "u5_l2": [
        WordDoorSpec("i_e", "ride", (("rid", "i_e->i"), ("hide", "r->h"))),
        WordDoorSpec("i_e", "hide", (("hid", "i_e->i"), ("hive", "d->v"))),
        WordDoorSpec("i_e", "shine", (("shin", "i_e->i"), ("chin", "sh->ch"))),
        WordDoorSpec("ch", "chop", (("shop", "ch->sh"), ("chip", "o->i"))),
    ],
    "u5_l3": [
        WordDoorSpec("i_e", "pine", (("pin", "i_e->i"), ("fine", "p->f"))),
        WordDoorSpec("i_e", "five", (("fin", "i_e->i"), ("hive", "f->h"))),
        WordDoorSpec("i_e", "dime", (("dim", "i_e->i"), ("time", "d->t"))),
        WordDoorSpec("cvc_bd", "bad", (("dad", "b->d"), ("bed", "a->e"))),
    ],
    # Chapter 2 — Unit 6 (o_e & u_e)
    "u6_l1": [
        WordDoorSpec("o_e", "hope", (("hop", "o_e->o"), ("rope", "h->r"))),
        WordDoorSpec("o_e", "rope", (("rob", "o_e->o"), ("hope", "r->h"))),
        WordDoorSpec("o_e", "bone", (("box", "o_e->o"), ("cone", "b->c"))),
        WordDoorSpec("cvc_bd", "bed", (("bad", "e->a"), ("red", "b->r"))),
    ],
    "u6_l2": [
        WordDoorSpec("o_e", "rose", (("rod", "o_e->o"), ("nose", "r->n"))),
        WordDoorSpec("o_e", "cone", (("cot", "o_e->o"), ("bone", "c->b"))),
        WordDoorSpec("o_e", "cove", (("cob", "o_e->o"), ("cave", "o_e->a_e"))),
        WordDoorSpec("ch", "chin", (("shin", "ch->sh"), ("chip", "n->p"))),
    ],
    "u6_l3": [
        WordDoorSpec("o_e", "cube", (("cub", "u_e->u"), ("tube", "c->t"))),
        WordDoorSpec("o_e", "cute", (("cut", "u_e->u"), ("cube", "t->b"))),
        WordDoorSpec("o_e", "tune", (("tub", "u_e->u"), ("dune", "t->d"))),
        WordDoorSpec("o_e", "mule", (("mud", "u_e->u"), ("mole", "u_e->o_e"))),
    ],
    # Chapter 2 — Unit 7 (ck & Floss ll/ss/ff)
    "u7_l1": [
        WordDoorSpec("ck_floss", "duck", (("buck", "d->b"), ("dock", "u->o"))),
        WordDoorSpec("ck_floss", "sock", (("lock", "s->l"), ("sack", "o->a"))),
        WordDoorSpec("ck_floss", "chick", (("shack", "ch->sh"), ("thick", "ch->th"))),
        WordDoorSpec("ck_floss", "back", (("pack", "b->p"), ("buck", "a->u"))),
    ],
    "u7_l2": [
        WordDoorSpec("ck_floss", "bell", (("shell", "b->sh"), ("bill", "e->i"))),
        WordDoorSpec("ck_floss", "shell", (("sell", "sh->s"), ("bell", "sh->b"))),
        WordDoorSpec("ck_floss", "hill", (("fill", "h->f"), ("mill", "h->m"))),
        WordDoorSpec("ck_floss", "well", (("bell", "w->b"), ("will", "e->i"))),
    ],
    "u7_l3": [
        WordDoorSpec("ck_floss", "moss", (("boss", "m->b"), ("miss", "o->i"))),
        WordDoorSpec("ck_floss", "puff", (("huff", "p->h"), ("cuff", "p->c"))),
        WordDoorSpec("ck_floss", "mess", (("miss", "e->i"), ("less", "m->l"))),
        WordDoorSpec("ck_floss", "rock", (("lock", "r->l"), ("rack", "o->a"))),
    ],
    # Chapter 2 — Unit 8 (wh & ng)
    "u8_l1": [
        WordDoorSpec("wh_ng", "whip", (("chip", "wh->ch"), ("ship", "wh->sh"))),
        WordDoorSpec("wh_ng", "whale", (("tale", "wh->t"), ("while", "a_e->i_e"))),
        WordDoorSpec("wh_ng", "white", (("bite", "wh->b"), ("kite", "wh->k"))),
        WordDoorSpec("wh_ng", "when", (("then", "wh->th"), ("hen", "wh->h"))),
    ],
    "u8_l2": [
        WordDoorSpec("wh_ng", "king", (("ring", "k->r"), ("wing", "k->w"))),
        WordDoorSpec("wh_ng", "ring", (("sing", "r->s"), ("rang", "i->a"))),
        WordDoorSpec("wh_ng", "thing", (("sing", "th->s"), ("king", "th->k"))),
        WordDoorSpec("wh_ng", "hang", (("bang", "h->b"), ("rang", "h->r"))),
    ],
    "u8_l3": [
        WordDoorSpec("wh_ng", "sing", (("song", "i->o"), ("wing", "s->w"))),
        WordDoorSpec("wh_ng", "wing", (("king", "w->k"), ("win", "ng->n"))),
        WordDoorSpec("wh_ng", "long", (("song", "l->s"), ("log", "ng->g"))),
        WordDoorSpec("wh_ng", "song", (("sing", "o->i"), ("gong", "s->g"))),
    ],
}

CONFUSION_TAG_LOOKUP: dict[tuple[str, str], str] = {}
for _specs in WORD_DOORS_BY_NODE.values():
    for _spec in _specs:
        for _dist_word, _tag in _spec.distractors:
            CONFUSION_TAG_LOOKUP[(_spec.target.lower(), _dist_word.lower())] = _tag


def build_word_door_item(
    spec: WordDoorSpec,
    scaffold_level: int = 3,
    *,
    skill_scaffolds: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Build a single Word Doors payload item."""
    choices = [
        {
            "word": spec.target,
            "is_target": True,
            "confusion_tag": None,
            "word_token": build_phonics_word(
                spec.target,
                scaffold_level=scaffold_level,
                skill_scaffolds=skill_scaffolds,
            ),
        },
        *[
            {
                "word": dist_word,
                "is_target": False,
                "confusion_tag": tag,
                "word_token": build_phonics_word(
                    dist_word,
                    scaffold_level=scaffold_level,
                    skill_scaffolds=skill_scaffolds,
                ),
            }
            for dist_word, tag in spec.distractors
        ],
    ]
    return {
        "activity_type": "word_doors",
        "skill_id": spec.skill_id,
        "target_word": spec.target,
        "scaffold_level": scaffold_level,
        "prompt_audio_url": "/api/media/audio/prompts/tap_word.mp3",
        "target_audio_url": _word_audio_url(spec.target),
        "choices": choices,
    }


# ---------------------------------------------------------------------------
# Silly Sentences (12 total, ZERO blends, matching CONTRACT.md §2.8 scenes)
# ---------------------------------------------------------------------------

SILLY_SENTENCES: list[dict[str, Any]] = [
    # Unit 1 (sh)
    {
        "sentence_id": "s_u1_1",
        "unit": 1,
        "skill_id": "sh",
        "scene_id": "silly_u1_fish_shop",
        "text": "A big fish is in a shop!",
        "distractor_scenes": ["silly_u1_fish_ship", "silly_u1_fish_dish"],
    },
    {
        "sentence_id": "s_u1_2",
        "unit": 1,
        "skill_id": "sh",
        "scene_id": "silly_u1_fish_ship",
        "text": "A big fish is on a red ship!",
        "distractor_scenes": ["silly_u1_fish_shop", "silly_u1_fish_dish"],
    },
    {
        "sentence_id": "s_u1_3",
        "unit": 1,
        "skill_id": "sh",
        "scene_id": "silly_u1_fish_dish",
        "text": "A big fish is in a red dish!",
        "distractor_scenes": ["silly_u1_fish_shop", "silly_u1_fish_ship"],
    },
    {
        "sentence_id": "s_u1_4",
        "unit": 1,
        "skill_id": "sh",
        "scene_id": "silly_u1_pip_shell",
        "text": "Pip sits on a big shell!",
        "distractor_scenes": ["silly_u1_fish_dish", "silly_u1_fish_shop"],
    },
    # Unit 2 (a_e)
    {
        "sentence_id": "s_u2_1",
        "unit": 2,
        "skill_id": "a_e",
        "scene_id": "silly_u2_fish_cape",
        "text": "A big fish has a red cape!",
        # P0-8: Both decoys show the same fish so child must decode cape vs ship vs dish
        "distractor_scenes": ["silly_u1_fish_ship", "silly_u1_fish_dish"],
    },
    {
        "sentence_id": "s_u2_2",
        "unit": 2,
        "skill_id": "a_e",
        "scene_id": "silly_u2_pam_cake",
        "text": "Pam makes a big cake at the lake!",
        "distractor_scenes": ["silly_u2_fish_cape", "silly_u2_mim_gate"],
    },
    {
        "sentence_id": "s_u2_3",
        "unit": 2,
        "skill_id": "a_e",
        "scene_id": "silly_u2_mim_gate",
        "text": "Mim waves a red hat at the gate!",
        "distractor_scenes": ["silly_u2_pam_cake", "silly_u2_gus_cave"],
    },
    {
        "sentence_id": "s_u2_4",
        "unit": 2,
        "skill_id": "a_e",
        "scene_id": "silly_u2_gus_cave",
        "text": "Gus has a fun game in a cave!",
        "distractor_scenes": ["silly_u2_mim_gate", "silly_u2_fish_cape"],
    },
    # Unit 3 (ch)
    {
        "sentence_id": "s_u3_1",
        "unit": 3,
        "skill_id": "ch",
        "scene_id": "silly_u3_chick_chip",
        "text": "A fat chick sits on a big chip!",
        "distractor_scenes": ["silly_u3_pip_chest", "silly_u3_pam_chick"],
    },
    {
        "sentence_id": "s_u3_2",
        "unit": 3,
        "skill_id": "ch",
        "scene_id": "silly_u3_gus_mim_cake",
        "text": "Gus and Mim chop a rich cake!",
        "distractor_scenes": ["silly_u3_chick_chip", "silly_u3_pam_chick"],
    },
    {
        "sentence_id": "s_u3_3",
        "unit": 3,
        "skill_id": "ch",
        "scene_id": "silly_u3_pip_chest",
        "text": "Pip has a rich red box on a ship!",
        "distractor_scenes": ["silly_u3_chick_chip", "silly_u3_gus_mim_cake"],
    },
    {
        "sentence_id": "s_u3_4",
        "unit": 3,
        "skill_id": "ch",
        "scene_id": "silly_u3_pam_chick",
        "text": "Pam and a fun chick chat at the gate!",
        "distractor_scenes": ["silly_u3_gus_mim_cake", "silly_u3_pip_chest"],
    },
    {
        "sentence_id": "s_u4_1",
        "unit": 4,
        "skill_id": "th",
        "scene_id": "silly_u4_gus_bath",
        "text": "Gus takes a fun bath in a big dish!",
        "distractor_scenes": ["silly_u4_pam_path", "silly_u4_pip_math"],
    },
    {
        "sentence_id": "s_u4_2",
        "unit": 4,
        "skill_id": "th",
        "scene_id": "silly_u4_pam_path",
        "text": "Pam has a red moth on that path!",
        "distractor_scenes": ["silly_u4_gus_bath", "silly_u4_chick_bath"],
    },
    {
        "sentence_id": "s_u4_3",
        "unit": 4,
        "skill_id": "th",
        "scene_id": "silly_u4_pip_math",
        "text": "Pip sits on a thick mat with Mim!",
        "distractor_scenes": ["silly_u4_gus_bath", "silly_u4_chick_bath"],
    },
    {
        "sentence_id": "s_u4_4",
        "unit": 4,
        "skill_id": "th",
        "scene_id": "silly_u4_chick_bath",
        "text": "Then a thin chick hops in the bath!",
        "distractor_scenes": ["silly_u4_pam_path", "silly_u4_pip_math"],
    },
    # Chapter 2 — Unit 5 (i_e)
    {
        "sentence_id": "s_u5_1",
        "unit": 5,
        "skill_id": "i_e",
        "scene_id": "silly_u5_pam_kite",
        "text": "Pam has a big red kite in a pine!",
        "distractor_scenes": ["silly_u5_gus_bike", "silly_u5_pip_hive"],
    },
    {
        "sentence_id": "s_u5_2",
        "unit": 5,
        "skill_id": "i_e",
        "scene_id": "silly_u5_gus_bike",
        "text": "Gus rides a big red bike on the path!",
        "distractor_scenes": ["silly_u5_pam_kite", "silly_u5_fish_dime"],
    },
    {
        "sentence_id": "s_u5_3",
        "unit": 5,
        "skill_id": "i_e",
        "scene_id": "silly_u5_pip_hive",
        "text": "Pip hides five rich cakes in a hive!",
        "distractor_scenes": ["silly_u5_pam_kite", "silly_u5_fish_dime"],
    },
    {
        "sentence_id": "s_u5_4",
        "unit": 5,
        "skill_id": "i_e",
        "scene_id": "silly_u5_fish_dime",
        "text": "A big fish shines a dime in a dish!",
        "distractor_scenes": ["silly_u5_gus_bike", "silly_u5_pip_hive"],
    },
    # Chapter 2 — Unit 6 (o_e & u_e)
    {
        "sentence_id": "s_u6_1",
        "unit": 6,
        "skill_id": "o_e",
        "scene_id": "silly_u6_gus_cone",
        "text": "Gus has a big red cone in a cove!",
        "distractor_scenes": ["silly_u6_pam_rose", "silly_u6_pip_bone"],
    },
    {
        "sentence_id": "s_u6_2",
        "unit": 6,
        "skill_id": "o_e",
        "scene_id": "silly_u6_pam_rose",
        "text": "Pam has a red rose on a cute mule!",
        "distractor_scenes": ["silly_u6_gus_cone", "silly_u6_mim_tune"],
    },
    {
        "sentence_id": "s_u6_3",
        "unit": 6,
        "skill_id": "o_e",
        "scene_id": "silly_u6_pip_bone",
        "text": "Pip digs up a big bone by a pole!",
        "distractor_scenes": ["silly_u6_gus_cone", "silly_u6_mim_tune"],
    },
    {
        "sentence_id": "s_u6_4",
        "unit": 6,
        "skill_id": "o_e",
        "scene_id": "silly_u6_mim_tune",
        "text": "Mim has a fun tune on a big cube!",
        "distractor_scenes": ["silly_u6_pam_rose", "silly_u6_pip_bone"],
    },
    # Chapter 2 — Unit 7 (ck & Floss ll/ss/ff)
    {
        "sentence_id": "s_u7_1",
        "unit": 7,
        "skill_id": "ck_floss",
        "scene_id": "silly_u7_duck_sock",
        "text": "A cute duck has a red sock on a rock!",
        "distractor_scenes": ["silly_u7_pam_bell", "silly_u7_gus_moss"],
    },
    {
        "sentence_id": "s_u7_2",
        "unit": 7,
        "skill_id": "ck_floss",
        "scene_id": "silly_u7_pam_bell",
        "text": "Pam taps a big bell on top of a hill!",
        "distractor_scenes": ["silly_u7_duck_sock", "silly_u7_pip_puff"],
    },
    {
        "sentence_id": "s_u7_3",
        "unit": 7,
        "skill_id": "ck_floss",
        "scene_id": "silly_u7_gus_moss",
        "text": "Gus sits on thick moss by a well!",
        "distractor_scenes": ["silly_u7_duck_sock", "silly_u7_pip_puff"],
    },
    {
        "sentence_id": "s_u7_4",
        "unit": 7,
        "skill_id": "ck_floss",
        "scene_id": "silly_u7_pip_puff",
        "text": "Pip makes a big puff in a shell!",
        "distractor_scenes": ["silly_u7_pam_bell", "silly_u7_gus_moss"],
    },
    # Chapter 2 — Unit 8 (wh & ng)
    {
        "sentence_id": "s_u8_1",
        "unit": 8,
        "skill_id": "wh_ng",
        "scene_id": "silly_u8_whale_ring",
        "text": "A big white whale has a cute ring!",
        "distractor_scenes": ["silly_u8_duck_king", "silly_u8_pip_wing"],
    },
    {
        "sentence_id": "s_u8_2",
        "unit": 8,
        "skill_id": "wh_ng",
        "scene_id": "silly_u8_duck_king",
        "text": "A cute duck is a king with a gong!",
        "distractor_scenes": ["silly_u8_whale_ring", "silly_u8_gus_bang"],
    },
    {
        "sentence_id": "s_u8_3",
        "unit": 8,
        "skill_id": "wh_ng",
        "scene_id": "silly_u8_pip_wing",
        "text": "Pip sings a long song on a big wing!",
        "distractor_scenes": ["silly_u8_whale_ring", "silly_u8_gus_bang"],
    },
    {
        "sentence_id": "s_u8_4",
        "unit": 8,
        "skill_id": "wh_ng",
        "scene_id": "silly_u8_gus_bang",
        "text": "Gus bangs a big gong when Mim sings!",
        "distractor_scenes": ["silly_u8_duck_king", "silly_u8_pip_wing"],
    },
    # Extra variety — Unit 1 (sh)
    {
        "sentence_id": "s_u1_5",
        "unit": 1,
        "skill_id": "sh",
        "scene_id": "silly_u1_gus_shed",
        "text": "Gus has a big fish in a shed!",
        "distractor_scenes": ["silly_u1_fish_shop", "silly_u1_fish_ship"],
    },
    {
        "sentence_id": "s_u1_6",
        "unit": 1,
        "skill_id": "sh",
        "scene_id": "silly_u1_mim_dish",
        "text": "Mim hops on a dish in a shop!",
        "distractor_scenes": ["silly_u1_fish_dish", "silly_u1_pip_shell"],
    },
    # Extra variety — Unit 2 (a_e)
    {
        "sentence_id": "s_u2_5",
        "unit": 2,
        "skill_id": "a_e",
        "scene_id": "silly_u2_pip_cape",
        "text": "Pip has a red cape in a big ship!",
        "distractor_scenes": ["silly_u2_fish_cape", "silly_u1_fish_ship"],
    },
    {
        "sentence_id": "s_u2_6",
        "unit": 2,
        "skill_id": "a_e",
        "scene_id": "silly_u2_fish_cake",
        "text": "A big fish bakes a cake at the gate!",
        "distractor_scenes": ["silly_u2_pam_cake", "silly_u2_mim_gate"],
    },
    # Extra variety — Unit 3 (ch)
    {
        "sentence_id": "s_u3_5",
        "unit": 3,
        "skill_id": "ch",
        "scene_id": "silly_u3_gus_chip",
        "text": "Gus has a red chip on a big ship!",
        "distractor_scenes": ["silly_u3_chick_chip", "silly_u3_pip_chest"],
    },
    {
        "sentence_id": "s_u3_6",
        "unit": 3,
        "skill_id": "ch",
        "scene_id": "silly_u3_mim_chick",
        "text": "Mim taps a big chick on a red dish!",
        "distractor_scenes": ["silly_u3_pam_chick", "silly_u3_gus_mim_cake"],
    },
    # Extra variety — Unit 4 (th)
    {
        "sentence_id": "s_u4_5",
        "unit": 4,
        "skill_id": "th",
        "scene_id": "silly_u4_fish_bath",
        "text": "A big fish takes a bath in a shed!",
        "distractor_scenes": ["silly_u4_gus_bath", "silly_u4_chick_bath"],
    },
    {
        "sentence_id": "s_u4_6",
        "unit": 4,
        "skill_id": "th",
        "scene_id": "silly_u4_mim_moth",
        "text": "Mim waves at a big moth in the shop!",
        "distractor_scenes": ["silly_u4_pam_path", "silly_u4_pip_math"],
    },
    # Extra variety — Unit 5 (i_e)
    {
        "sentence_id": "s_u5_5",
        "unit": 5,
        "skill_id": "i_e",
        "scene_id": "silly_u5_mim_kite",
        "text": "Mim rides a big bike with a red kite!",
        "distractor_scenes": ["silly_u5_pam_kite", "silly_u5_gus_bike"],
    },
    {
        "sentence_id": "s_u5_6",
        "unit": 5,
        "skill_id": "i_e",
        "scene_id": "silly_u5_chick_pine",
        "text": "A fat chick hides five chips in a pine!",
        "distractor_scenes": ["silly_u5_pip_hive", "silly_u5_fish_dime"],
    },
    # Extra variety — Unit 6 (o_e, u_e)
    {
        "sentence_id": "s_u6_5",
        "unit": 6,
        "skill_id": "o_e",
        "scene_id": "silly_u6_gus_rope",
        "text": "Gus hops on a cute cube with a rope!",
        "distractor_scenes": ["silly_u6_mim_tune", "silly_u6_pip_bone"],
    },
    {
        "sentence_id": "s_u6_6",
        "unit": 6,
        "skill_id": "o_e",
        "scene_id": "silly_u6_fish_rose",
        "text": "A big fish has a cute rose on a nose!",
        "distractor_scenes": ["silly_u6_pam_rose", "silly_u6_gus_cone"],
    },
    # Extra variety — Unit 7 (ck, ll, ss, ff)
    {
        "sentence_id": "s_u7_5",
        "unit": 7,
        "skill_id": "ck_floss",
        "scene_id": "silly_u7_mim_duck",
        "text": "Mim has a red duck in a big shell!",
        "distractor_scenes": ["silly_u7_duck_sock", "silly_u7_pip_puff"],
    },
    {
        "sentence_id": "s_u7_6",
        "unit": 7,
        "skill_id": "ck_floss",
        "scene_id": "silly_u7_fish_sock",
        "text": "A big fish hops with a red sock on a hill!",
        "distractor_scenes": ["silly_u7_pam_bell", "silly_u7_gus_moss"],
    },
    # Extra variety — Unit 8 (wh, ng)
    {
        "sentence_id": "s_u8_5",
        "unit": 8,
        "skill_id": "wh_ng",
        "scene_id": "silly_u8_pam_whale",
        "text": "Pam waves at a big white whale with a bell!",
        "distractor_scenes": ["silly_u8_whale_ring", "silly_u8_pip_wing"],
    },
    {
        "sentence_id": "s_u8_6",
        "unit": 8,
        "skill_id": "wh_ng",
        "scene_id": "silly_u8_mim_king",
        "text": "Mim sings a song to a cute duck king!",
        "distractor_scenes": ["silly_u8_duck_king", "silly_u8_gus_bang"],
    },
]

SILLY_BY_ID: dict[str, dict[str, Any]] = {s["sentence_id"]: s for s in SILLY_SENTENCES}
SILLY_BY_SCENE: dict[str, dict[str, Any]] = {s["scene_id"]: s for s in SILLY_SENTENCES}

NODE_SILLY_IDS: dict[str, list[str]] = {
    "u1_l1": ["s_u1_1", "s_u1_2"],
    "u1_l2": ["s_u1_3", "s_u1_4"],
    "u1_l3": ["s_u1_5", "s_u1_6"],
    "u2_l1": ["s_u2_1", "s_u2_2"],
    "u2_l2": ["s_u2_3", "s_u2_4"],
    "u2_l3": ["s_u2_5", "s_u2_6"],
    "u3_l1": ["s_u3_1", "s_u3_2"],
    "u3_l2": ["s_u3_3", "s_u3_4"],
    "u3_l3": ["s_u3_5", "s_u3_6"],
    "u4_l1": ["s_u4_1", "s_u4_2"],
    "u4_l2": ["s_u4_3", "s_u4_4"],
    "u4_l3": ["s_u4_5", "s_u4_6"],
    "u5_l1": ["s_u5_1", "s_u5_2"],
    "u5_l2": ["s_u5_3", "s_u5_4"],
    "u5_l3": ["s_u5_5", "s_u5_6"],
    "u6_l1": ["s_u6_1", "s_u6_2"],
    "u6_l2": ["s_u6_3", "s_u6_4"],
    "u6_l3": ["s_u6_5", "s_u6_6"],
    "u7_l1": ["s_u7_1", "s_u7_2"],
    "u7_l2": ["s_u7_3", "s_u7_4"],
    "u7_l3": ["s_u7_5", "s_u7_6"],
    "u8_l1": ["s_u8_1", "s_u8_2"],
    "u8_l2": ["s_u8_3", "s_u8_4"],
    "u8_l3": ["s_u8_5", "s_u8_6"],
}


def build_silly_match_item(
    sentence_id: str,
    scaffold_level: int = 3,
    *,
    skill_scaffolds: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Build a Silly Sentence picture-matching item."""
    entry = SILLY_BY_ID[sentence_id]
    choices = [
        {
            "scene_id": entry["scene_id"],
            "is_target": True,
            "image_url": f"/api/media/art/silly/{entry['scene_id']}.webp",
            "caption": entry["text"],
        }
    ]
    for dist_scene in entry["distractor_scenes"]:
        dist_entry = SILLY_BY_SCENE[dist_scene]
        choices.append({
            "scene_id": dist_scene,
            "is_target": False,
            "image_url": f"/api/media/art/silly/{dist_scene}.webp",
            "caption": dist_entry["text"],
        })

    return {
        "activity_type": "silly_match",
        "skill_id": entry["skill_id"],
        "sentence_id": sentence_id,
        "target_word": entry["text"],
        "sentence_text": entry["text"],
        "sentence_tokens": build_sentence_tokens(
            entry["text"],
            scaffold_level=scaffold_level,
            skill_scaffolds=skill_scaffolds,
        ),
        "scaffold_level": scaffold_level,
        "prompt_audio_url": "/api/media/audio/prompts/read_match.mp3",
        "sentence_audio_url": f"/api/media/audio/sentences/{sentence_id}.mp3",
        "choices": choices,
    }


# ---------------------------------------------------------------------------
# 3 Decodable ~48-51w Mini-Books (ZERO blends, matching generated art)
# ---------------------------------------------------------------------------

MINI_BOOKS: list[dict[str, Any]] = [
    {
        "book_id": "book_u1",
        "title": "The Big Wish",
        "unit": 1,
        "skill_id": "sh",
        "pages": [
            "Pip and Gus hop on a big red ship. Rush!",
            "Gus has a big wish. Gus taps a fun shell.",
            "A big fish pops up in a red dish!",
            "Pip and Gus dash in the fish shop.",
            "Gus, Pip, and the fish hop! The wish is fun!",
        ],
    },
    {
        "book_id": "book_u2",
        "title": "A Cake in a Cape",
        "unit": 2,
        "skill_id": "a_e",
        "pages": [
            "Pam makes a big cake at the lake. Yum!",
            "Gus waves a red cape at the gate. Bam!",
            "A big fish in a cape hops up on a box!",
            "Gus takes the big cake in a safe cave!",
            "Pam, Mim, and Gus hop! A cake in a cape is fun!",
        ],
    },
    {
        "book_id": "book_u3",
        "title": "Chick Chat on the Ship",
        "unit": 3,
        "skill_id": "ch",
        "pages": [
            "Pam and a fun chick chat on a big ship.",
            "A fat chick sits on a big chip. Yum!",
            "Gus and Mim chop a rich cake in a dish.",
            "Pip has a big red box on the ship.",
            "The chick, Pip, Pam, Gus, and Mim chat! Much fun!",
        ],
    },
    {
        "book_id": "book_u4",
        "title": "The Bath on the Path",
        "unit": 4,
        "skill_id": "th",
        "pages": [
            "Pam has a big red bath on that fun path.",
            "Gus and Mim hop in with a dish and a ship!",
            "Then a thin moth sits on a thick mat!",
            "This chick chats with Pip and Gus on the path.",
            "Pip, Pam, Gus, Mim, and the chick hop on that path! Much fun!",
        ],
    },
    # Chapter 2 Mini-Books
    {
        "book_id": "book_u5",
        "title": "A Kite in the Pine",
        "unit": 5,
        "skill_id": "i_e",
        "pages": [
            "Pam and Pip ride a big red bike on the path.",
            "Gus has a fine red kite. The kite shines!",
            "The big kite hides up in a fine pine!",
            "Mim has five cakes and a dime on a dish.",
            "Pam, Pip, Gus, and Mim dine with that kite! Much fun!",
        ],
    },
    {
        "book_id": "book_u6",
        "title": "The Rose in the Cove",
        "unit": 6,
        "skill_id": "o_e",
        "pages": [
            "Pam and Mim hike on a path to the cove.",
            "A cute mole sits in a hole by a rose!",
            "Gus has a big rope and a red cone.",
            "Pip taps a cube and hums a fun tune!",
            "Pam, Pip, Gus, and the cute mole joke in the cove! Yum!",
        ],
    },
    {
        "book_id": "book_u7",
        "title": "The Duck and the Bell",
        "unit": 7,
        "skill_id": "ck_floss",
        "pages": [
            "A cute duck sits on a big rock by the hill.",
            "The duck has a red sock and a fun shell!",
            "Gus and Mim hike up the hill to a well.",
            "Pip picks up a big bell on the moss.",
            "The duck, Pip, Pam, Gus, and Mim toss a puff! Much fun!",
        ],
    },
    {
        "book_id": "book_u8",
        "title": "A Song on the Wing",
        "unit": 8,
        "skill_id": "wh_ng",
        "pages": [
            "A big white whale waves in the cove when Pam sings!",
            "Pip has a fine ring on a long wing.",
            "A cute duck is a king with a red cape!",
            "Gus and Mim bang a big gong and sing a fun song.",
            "Pam, Pip, Gus, Mim, and the whale sing! A fine thing!",
        ],
    },
]
BOOK_BY_ID: dict[str, dict[str, Any]] = {b["book_id"]: b for b in MINI_BOOKS}


def count_words_in_text(text: str) -> int:
    """Count clean alphabetic words in a text string."""
    return len([t for t in text.split() if strip_word_punctuation(t)[1]])


def build_book_payload(
    book_id: str,
    scaffold_level: int = 3,
    unlocked: bool = False,
    skill_scaffolds: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Return full Showtime/Bookshelf payload with per-word skill scaffolds when provided."""
    book = BOOK_BY_ID[book_id]
    pages_payload: list[dict[str, Any]] = []
    total_words = 0
    for idx, page_text in enumerate(book["pages"], start=1):
        total_words += count_words_in_text(page_text)
        pages_payload.append({
            "page_num": idx,
            "text": page_text,
            "image_url": f"/api/media/art/books/{book_id}_p{idx}.webp",
            "audio_url": f"/api/media/audio/sentences/{book_id}_p{idx}.mp3",
            "tokens": build_sentence_tokens(
                page_text,
                scaffold_level=scaffold_level,
                skill_scaffolds=skill_scaffolds,
            ),
        })

    return {
        "book_id": book_id,
        "title": book["title"],
        "unit": book["unit"],
        "unlocked": unlocked,
        "cover_url": f"/api/media/art/books/{book_id}_p1.webp",
        "word_count": total_words,
        "pages": pages_payload,
    }


def _has_strict_cvc_or_cve_shape(segments: list[dict[str, Any]], unit: int) -> bool:
    """Verify strict <=1 onset consonant/digraph + vowel/(a_e/i_e/o_e/u_e) + <=1 coda consonant/digraph."""
    allowed = DRILL_GRAPHEMES_BY_UNIT[unit]
    if not segments:
        return False
    if any(seg["grapheme_id"] not in allowed for seg in segments):
        return False

    vowel_indices = [
        i for i, seg in enumerate(segments) if seg["kind"] in ("short_vowel", "long_vowel_target")
    ]
    if len(vowel_indices) != 1:
        return False

    v_idx = vowel_indices[0]
    onset = segments[:v_idx]
    if len(onset) > 1 or any(s["kind"] not in ("consonant", "digraph") for s in onset):
        return False

    if segments[v_idx]["kind"] == "long_vowel_target":
        # Must be CVe: [long_vowel_target, single_consonant, silent_e]
        tail = segments[v_idx:]
        return (
            len(tail) == 3
            and tail[1]["kind"] == "consonant"
            and tail[2]["kind"] == "silent_e"
        )

    coda = segments[v_idx + 1 :]
    if len(coda) > 1 or any(s["kind"] not in ("consonant", "digraph") for s in coda):
        return False
    return True


def is_word_decodable_for_unit(
    word: str,
    unit: int,
    *,
    allow_book_specials: bool = False,
) -> bool:
    """Enforce strict L55 CVC/CVe syllable decodability (zero untaught consonant blends)."""
    _, clean, _ = strip_word_punctuation(word)
    if not clean:
        return False
    lower = clean.lower()

    if lower in SIGHT_WORDS or lower in VC_HIGH_FREQ or lower in EXPLICIT_DEC_ALLOWLIST or lower == "i":
        return True

    if allow_book_specials:
        req_unit = BOOK_SPECIAL_WORDS.get(lower)
        if req_unit is not None and unit >= req_unit:
            return True

    segments, is_sight = segment_word(clean)
    if is_sight:
        return True

    if _has_strict_cvc_or_cve_shape(segments, unit):
        return True

    # Allow regular 3rd-person -s inflection on valid CVC/CVe verbs in books & sentences only
    if (
        allow_book_specials
        and len(segments) >= 4
        and segments[-1]["grapheme_id"] == "s"
        and segments[-2]["kind"] in ("consonant", "digraph", "silent_e")
    ):
        return _has_strict_cvc_or_cve_shape(segments[:-1], unit)

    return False


def get_all_curriculum_words() -> list[str]:
    """Return sorted unique lowercase words across chains, doors, sentences, books, and inflections."""
    words: set[str] = {"makes", "waves", "taps", "sits", "hits"}

    for spec in RAW_SWITCH_IT_CHAINS.values():
        for w in spec["words"]:
            words.add(w.lower())

    for specs in WORD_DOORS_BY_NODE.values():
        for spec in specs:
            words.add(spec.target.lower())
            for dist_word, _ in spec.distractors:
                words.add(dist_word.lower())

    for s in SILLY_SENTENCES:
        for tok in s["text"].split():
            _, clean, _ = strip_word_punctuation(tok)
            if clean:
                words.add(clean.lower())

    for book in MINI_BOOKS:
        for page in book["pages"]:
            for tok in page.split():
                _, clean, _ = strip_word_punctuation(tok)
                if clean:
                    words.add(clean.lower())

    return sorted(words)


def validate_curriculum() -> dict[str, Any]:
    """Validate book word counts, strict L55 decodability, segment integrity, and 1-grapheme chains."""
    if len(NODES) != 32:
        raise ValueError(f"Expected 32 map nodes, got {len(NODES)}")
    if len(SILLY_SENTENCES) != 48:
        raise ValueError(f"Expected 48 silly sentences, got {len(SILLY_SENTENCES)}")
    if len(MINI_BOOKS) != 8:
        raise ValueError(f"Expected 8 mini-books, got {len(MINI_BOOKS)}")
    if len(STICKERS) != 20 or len(PROPS) != 4 or len(COMPANIONS) != 4:
        raise ValueError("Canonical reward/companion counts mismatch CONTRACT.md")

    book_stats: dict[str, dict[str, Any]] = {}
    for book in MINI_BOOKS:
        bid = book["book_id"]
        unit = book["unit"]
        if len(book["pages"]) != 5:
            raise ValueError(f"{bid} must have 5 pages")
        words: list[str] = []
        for page in book["pages"]:
            for tok in page.split():
                _, clean, _ = strip_word_punctuation(tok)
                if clean:
                    words.append(clean)
        wc = len(words)
        if not (45 <= wc <= 58):
            raise ValueError(f"{bid} word count {wc} outside 45..58 range")

        decodable_count = sum(
            1 for w in words if is_word_decodable_for_unit(w, unit, allow_book_specials=True)
        )
        ratio = decodable_count / wc
        if ratio < 0.98:
            non_dec = [
                w for w in words if not is_word_decodable_for_unit(w, unit, allow_book_specials=True)
            ]
            raise ValueError(f"{bid} decodability {ratio:.3f} < 0.98; non-decodable: {non_dec}")

        for page in book["pages"]:
            for tok in build_sentence_tokens(page, scaffold_level=3):
                wt = tok["word_token"]
                segs = wt["segments"]
                if "".join(s["text"] for s in segs) != tok["word"]:
                    raise ValueError(f"Segment join mismatch for {tok['word']} in {bid}")
                for s in segs:
                    if s["kind"] not in VALID_SENTENCE_SEGMENT_KINDS:
                        raise ValueError(f"Invalid segment kind {s['kind']} in {wt['word']}")

        book_stats[bid] = {"word_count": wc, "decodability": ratio}

    # Check Silly Sentences strict decodability and segment integrity
    for entry in SILLY_SENTENCES:
        unit = entry["unit"]
        words = [strip_word_punctuation(t)[1] for t in entry["text"].split() if strip_word_punctuation(t)[1]]
        dec = sum(
            1 for w in words if is_word_decodable_for_unit(w, unit, allow_book_specials=True)
        ) / len(words)
        if dec < 0.98:
            non_dec = [
                w for w in words if not is_word_decodable_for_unit(w, unit, allow_book_specials=True)
            ]
            raise ValueError(f"{entry['sentence_id']} decodability {dec:.3f} < 0.98; bad={non_dec}")
        for tok in build_sentence_tokens(entry["text"], scaffold_level=3):
            wt = tok["word_token"]
            if "".join(s["text"] for s in wt["segments"]) != tok["word"]:
                raise ValueError(f"Segment join mismatch in silly sentence {entry['sentence_id']}")

    # Check Switch-It chains: strict L55 decodability, 1-grapheme edits, magic_e rules
    chain_stats: dict[str, int] = {}
    for node_id in RAW_SWITCH_IT_CHAINS:
        unit = NODE_BY_ID[node_id]["unit"]
        steps = build_switch_it_chain(node_id, scaffold_level=3)
        if len(steps) < 4:
            raise ValueError(f"Switch-It chain {node_id} has < 4 steps")
        for idx, step in enumerate(steps):
            w = step["target_word"]
            if not is_word_decodable_for_unit(w, unit, allow_book_specials=False):
                raise ValueError(f"Switch-It word '{w}' in {node_id} fails strict L55 decodability for unit {unit}")
            bank_texts = {t["text"] for t in step["tile_bank"]}
            for g in step["target_graphemes"]:
                if g not in bank_texts:
                    raise ValueError(f"Tile '{g}' missing from tile_bank in {node_id} step {idx}")
            if idx == 0 and step["changed_index"] is not None:
                raise ValueError(f"First step of {node_id} must have changed_index=None")
            if idx > 0 and step["changed_index"] is None:
                raise ValueError(f"Step {idx} of {node_id} missing changed_index")
            if unit in (2, 5, 6):
                for tile in step["tile_bank"]:
                    if tile["audio_url"] and tile["audio_url"].startswith("/api/media/audio/phonemes/e.mp3"):
                        raise ValueError(f"Unit {unit} tile_bank leaked short phonemes/e.mp3 in {node_id}")
        chain_stats[node_id] = len(steps)

    # Check Word Doors strict L55 decodability
    door_count = 0
    for node_id, specs in WORD_DOORS_BY_NODE.items():
        unit = NODE_BY_ID[node_id]["unit"]
        for spec in specs:
            door_count += 1
            for w in (spec.target, spec.distractors[0][0], spec.distractors[1][0]):
                if not is_word_decodable_for_unit(w, unit, allow_book_specials=False):
                    raise ValueError(f"Word Door '{w}' in {node_id} fails strict L55 decodability for unit {unit}")

    return {
        "ok": True,
        "books": book_stats,
        "chains": chain_stats,
        "word_doors_count": door_count,
        "silly_sentences_count": len(SILLY_SENTENCES),
        "total_unique_words": len(get_all_curriculum_words()),
    }
