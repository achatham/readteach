# ReadQuest Chapter 1 — Shared Contract (`readteach`)

This document is the single source of truth shared across `backend-engine`, `media-shorts`, and `tablet-pwa`. All three workers MUST adhere strictly to these IDs, paths, schemas, and endpoint payloads.

---

## 1. Gemini Model Policy (Late-2026 Verified IDs ONLY)
Load `GEMINI_API_KEY` from environment or `/home/user/.secrets/gemini.env`.
- **Art**: `gemini-nano-banana-3`
- **TTS**: `gemini-3.8-flash-lite-tts`
- **Multimodal LLM Pedagogical Judge**: `gemini-3.8-flash`
- **NEVER** use `gemini-3.1-*` models anywhere.

---

## 2. Canonical IDs & Media File Paths (relative to `/api/media/...` & `data/media/...`)

### 2.1 Bundled Fonts (already committed in `frontend/public/fonts/`)
- `/fonts/Andika-Regular.ttf`
- `/fonts/Andika-Bold.ttf`

### 2.2 Companions (`avatar_id`)
- `pam` — Pam (Rainbow Princess): `art/companions/pam.png`
- `pip` — Pip (Giggle Fairy): `art/companions/pip.png`
- `gus` — Gus (Fuzzy Blue Felt Puppet): `art/companions/gus.png`
- `mim` — Mim (Fuzzy Magenta Felt Puppet Diva): `art/companions/mim.png`

### 2.3 Realm & Castle Backdrops
- `art/realms/realm_1.png` (Rainbow Meadow — Unit 1 `sh`)
- `art/realms/realm_2.png` (Fairy Cake Castle — Unit 2 `a_e`)
- `art/realms/realm_3.png` (Fuzzy Puppet Theater — Unit 3 `ch`)
- `art/realms/sticker_castle.png` (Sticker Castle interactive scene)

### 2.4 Stickers (`reward_type: "sticker"`)
- `sticker_crown` -> `art/stickers/sticker_crown.png`
- `sticker_wand` -> `art/stickers/sticker_wand.png`
- `sticker_unicorn` -> `art/stickers/sticker_unicorn.png`
- `sticker_cupcake` -> `art/stickers/sticker_cupcake.png`
- `sticker_rainbow` -> `art/stickers/sticker_rainbow.png`
- `sticker_puppet` -> `art/stickers/sticker_puppet.png`
- `sticker_butterfly` -> `art/stickers/sticker_butterfly.png`
- `sticker_castle_flag` -> `art/stickers/sticker_castle_flag.png`

### 2.5 Companion Props (`reward_type: "prop"`)
- `prop_tiara` -> `art/props/prop_tiara.png`
- `prop_wings` -> `art/props/prop_wings.png`
- `prop_glasses` -> `art/props/prop_glasses.png`
- `prop_bowtie` -> `art/props/prop_bowtie.png`

### 2.6 Sesame-Street Abstract Animated Sound Shorts (`videos/<skill_id>.mp4`)
- `sh`: `videos/sh.mp4` (`/api/media/videos/sh.mp4`)
- `a_e`: `videos/a_e.mp4` (`/api/media/videos/a_e.mp4`)
- `ch`: `videos/ch.mp4` (`/api/media/videos/ch.mp4`)

### 2.7 Showtime Mini-Book Illustrations (`art/books/<book_id>_p<1..5>.png`)
- `book_u1` ("The Big Wish"): `art/books/book_u1_p1.png` .. `book_u1_p5.png`
- `book_u2` ("A Cake in a Cape"): `art/books/book_u2_p1.png` .. `art/books/book_u2_p5.png`
- `book_u3` ("Chick Chat on the Ship"): `art/books/book_u3_p1.png` .. `art/books/book_u3_p5.png`

### 2.8 Silly Sentence Minimal-Pair Illustrations (`art/silly/<scene_id>.png`) — 12 total
**Unit 1 (`sh`):**
- `silly_u1_fish_shop`: A cute pink cartoon fish wearing sunglasses inside a tiny sunny toy shop
- `silly_u1_fish_ship`: A cute pink cartoon fish steering a big bright red toy wooden ship
- `silly_u1_fish_dish`: A cute pink cartoon fish splashing happily inside a fancy red teacup dish
- `silly_u1_pip_shell`: A tiny giggle fairy sitting triumphantly on top of a giant pink and rainbow seashell
**Unit 2 (`a_e`):**
- `silly_u2_fish_cape`: A cute pink cartoon fish swooshing in a dramatic flowing red superhero cape
- `silly_u2_pam_cake`: A rainbow princess cheerfully frosting a huge towering party cake beside a sparkling lake
- `silly_u2_mim_gate`: A fuzzy magenta felt puppet diva waving a bright red party hat at a sparkly garden gate
- `silly_u2_gus_cave`: A fuzzy blue felt puppet playing a cheerful board game inside a glowing crystal cave
**Unit 3 (`ch`):**
- `silly_u3_chick_chip`: A plump cute yellow chick sitting proudly on top of a giant crunchy potato chip
- `silly_u3_gus_mim_cake`: A fuzzy blue felt puppet and a magenta puppet happily chopping a rich chocolate cake with wooden spoons
- `silly_u3_pip_chest`: A tiny giggle fairy guarding a big red treasure chest on a wooden ship deck
- `silly_u3_pam_chick`: A rainbow princess and a cute pink baby chick chatting and laughing by a golden gate

### 2.9 Audio Files (`audio/...`)
Normalized MP3s (`24kHz mono`, 64kbps):
- Pure phonemes: `audio/phonemes/<grapheme_id>.mp3` for:
  `s, t, p, n, m, d, g, c, k, r, h, b, f, l, w, j, v, x, y, z, a, e, i, o, u, sh, ch, ck, ll, ss, ff, a_e`
- Words: `audio/words/<word_lower>.mp3` for every word in curriculum + mini-books + distractors
- Silly sentences: `audio/sentences/<sentence_id>.mp3`
- Reusable kid prompts: `audio/prompts/<prompt_id>.mp3`
  - `tap_word` ("Tap the word!")
  - `build_word` ("Build the word!")
  - `change_one` ("Change just one sound!")
  - `read_match` ("Read and tap the picture!")
  - `showtime_cheer` ("Showtime! Go find a grown-up to hear you read!")
  - `present_yay` ("Hooray! Tap your present to open it!")
  - `hasty_slow` ("Whoa speedy! Let us look at every sound.")

---

## 3. Chapter 1 Nodes & Skills

### Skills (`skill_id`)
- `cvc_bd`: CVC + `b`/`d` polish (Reader initial seed: `mastery_score=0.82, scaffold_level=0`)
- `sh`: Digraph `sh` (Reader initial seed: `mastery_score=0.15, scaffold_level=3`)
- `a_e`: Magic-`e` `a_e` fade (Reader initial seed: `mastery_score=0.65, scaffold_level=3`)
- `ch`: Digraph `ch` + `sh`/`ch` contrast (Reader initial seed: `mastery_score=0.10, scaffold_level=3`)

*(Sandbox profile `sandbox` is seeded with identical initial scores so parents can test freely.)*

### 12 Map Nodes (ordered 1..12)
1. `u1_l1` (unit 1, skill `sh`, type `solo`, shows video `sh.mp4` on first play)
2. `u1_l2` (unit 1, skill `sh`, type `solo`)
3. `u1_l3` (unit 1, skill `sh`, type `solo`)
4. `u1_show` (unit 1, skill `sh`, type `showtime`, book `book_u1`)
5. `u2_l1` (unit 2, skill `a_e`, type `solo`, shows video `a_e.mp4` on first play)
6. `u2_l2` (unit 2, skill `a_e`, type `solo`)
7. `u2_l3` (unit 2, skill `a_e`, type `solo`)
8. `u2_show` (unit 2, skill `a_e`, type `showtime`, book `book_u2`)
9. `u3_l1` (unit 3, skill `ch`, type `solo`, shows video `ch.mp4` on first play)
10. `u3_l2` (unit 3, skill `ch`, type `solo`)
11. `u3_l3` (unit 3, skill `ch`, type `solo`)
12. `u3_show` (unit 3, skill `ch`, type `showtime`, book `book_u3`)

---

## 4. Word Token & Scaffold Schema (`PhonicsWord` Contract)

Every word rendered by `PhonicsWord` uses a structured token list returned by the backend (and a client fallback helper for mini-book pages if needed):

```json
{
  "word": "cake",
  "scaffold_level": 3,
  "audio_url": "/api/media/audio/words/cake.mp3",
  "segments": [
    { "text": "c", "grapheme_id": "c", "kind": "consonant", "audio_url": "/api/media/audio/phonemes/c.mp3" },
    { "text": "a", "grapheme_id": "a_e", "kind": "long_vowel_target", "macron": "ā", "link_group": 1, "audio_url": "/api/media/audio/phonemes/a_e.mp3" },
    { "text": "k", "grapheme_id": "k", "kind": "consonant", "audio_url": "/api/media/audio/phonemes/k.mp3" },
    { "text": "e", "grapheme_id": "a_e", "kind": "silent_e", "link_group": 1, "audio_url": null }
  ]
}
```

Segment `kind` values:
- `"consonant"` | `"short_vowel"` -> standard letter, dot underneath at `S3`
- `"digraph"` (`sh`, `ch`, `ck`, `ll`, `ss`, `ff`) -> tie-bar underneath at `S3` and light underline at `S2`, 1 shared phoneme dot
- `"long_vowel_target"` (`a` in `a_e`) -> displays macron `ā` at `S3` (and on `S1` hint fade-in), subtle highlight at `S2`
- `"silent_e"` (`e` in `a_e`) -> 60% size + muted slate + curved dotted arc back to `link_group` vowel at `S3`

Scaffold levels:
- `3` (`S3`): Full Reading.com guides + tappable phoneme dots
- `2` (`S2`): Light focal underline on target pattern (`sh`/`ch`/`a_e`), no dots unless tapped
- `1` (`S1`): Plain print initially; `S3` guides glow in after 6s hesitation OR tapping Pip's hint wand
- `0` (`S0`): Plain book print

---

## 5. FastAPI Endpoints & JSON Payloads

### `GET /api/health`
`{ "ok": true, "version": "0.1.0" }`

### `GET /api/profiles`
```json
{
  "profiles": [
    {
      "id": "reader",
      "name": "Reader",
      "avatar_id": "pam",
      "equipped_props": ["prop_tiara"],
      "stars": 0
    },
    { "id": "sandbox", "name": "Test Sandbox", "avatar_id": "gus", "equipped_props": [], "stars": 0 }
  ]
}
```

### `POST /api/profiles/{child_id}/companion`
Request: `{ "avatar_id": "gus", "equipped_props": ["prop_bowtie"] }`
Response: updated profile object.

### `GET /api/profiles/{child_id}/map`
```json
{
  "profile": { "id": "reader", "name": "Reader", "avatar_id": "pam", "equipped_props": [] },
  "companions": [
    { "id": "pam", "name": "Pam", "title": "Rainbow Princess", "image_url": "/api/media/art/companions/pam.png" }
  ],
  "nodes": [
    {
      "node_id": "u1_l1",
      "unit": 1,
      "title": "Ship & Fish",
      "skill_id": "sh",
      "node_type": "solo",
      "status": "unlocked",
      "stars": 0,
      "intro_video_url": "/api/media/videos/sh.mp4",
      "book_id": null
    }
  ],
  "videos": [
    { "skill_id": "sh", "title": "S + H = Sh!", "video_url": "/api/media/videos/sh.mp4", "unlocked": true }
  ],
  "skills": [
    { "skill_id": "sh", "mastery_score": 0.15, "scaffold_level": 3, "streak": 0, "total_trials": 0, "correct_trials": 0, "median_rt_ms": null }
  ],
  "books": [
    { "book_id": "book_u1", "title": "The Big Wish", "unit": 1, "unlocked": false, "cover_url": "/api/media/art/books/book_u1_p1.png" }
  ],
  "stickers": [
    { "id": "reward_row_id", "item_id": "sticker_crown", "name": "Rainbow Crown", "image_url": "/api/media/art/stickers/sticker_crown.png", "placed_x": 0.5, "placed_y": 0.4 }
  ],
  "props": [
    { "item_id": "prop_tiara", "name": "Star Tiara", "image_url": "/api/media/art/props/prop_tiara.png" }
  ],
  "total_stars": 0
}
```
Note: `status` is `"locked" | "unlocked" | "completed"`. (Parent Lab can unlock any node; naturally `u1_l1` starts `"unlocked"` and completing node `i` unlocks `i+1`. In `sandbox` profile, keep linear unlock PLUS a 1-tap "Unlock All" option in Parent Lab.)

### `POST /api/profiles/{child_id}/lessons/{node_id}/start`
Returns either a solo lesson (`node_type == "solo"`) or Showtime book (`node_type == "showtime"`):
```json
{
  "session_id": "uuid",
  "node_id": "u1_l1",
  "node_type": "solo",
  "skill_id": "sh",
  "show_intro_video": true,
  "intro_video_url": "/api/media/videos/sh.mp4",
  "scaffold_level": 3,
  "items": [
    {
      "item_id": "item_1",
      "activity_type": "switch_it",
      "skill_id": "sh",
      "chain_id": "u1_chain_1",
      "step_index": 0,
      "target_word": "fish",
      "scaffold_level": 3,
      "word_token": { "...": "PhonicsWord schema" },
      "prompt_audio_url": "/api/media/audio/prompts/build_word.mp3",
      "target_audio_url": "/api/media/audio/words/fish.mp3",
      "target_graphemes": ["f", "i", "sh"],
      "tile_bank": [
        { "grapheme_id": "f", "text": "f", "audio_url": "/api/media/audio/phonemes/f.mp3" },
        { "grapheme_id": "i", "text": "i", "audio_url": "/api/media/audio/phonemes/i.mp3" },
        { "grapheme_id": "sh", "text": "sh", "audio_url": "/api/media/audio/phonemes/sh.mp3" },
        { "grapheme_id": "w", "text": "w", "audio_url": "/api/media/audio/phonemes/w.mp3" }
      ],
      "changed_index": null
    },
    {
      "item_id": "item_2",
      "activity_type": "word_doors",
      "skill_id": "sh",
      "target_word": "ship",
      "scaffold_level": 3,
      "prompt_audio_url": "/api/media/audio/prompts/tap_word.mp3",
      "target_audio_url": "/api/media/audio/words/ship.mp3",
      "choices": [
        { "word": "ship", "is_target": true, "confusion_tag": null, "word_token": {} },
        { "word": "sip", "is_target": false, "confusion_tag": "sh->s", "word_token": {} },
        { "word": "shop", "is_target": false, "confusion_tag": "i->o", "word_token": {} }
      ]
    },
    {
      "item_id": "item_3",
      "activity_type": "silly_match",
      "skill_id": "sh",
      "sentence_id": "s_u1_1",
      "sentence_text": "A pink fish is in a shop!",
      "sentence_tokens": [ { "word": "A", "word_token": {} } ],
      "scaffold_level": 3,
      "prompt_audio_url": "/api/media/audio/prompts/read_match.mp3",
      "sentence_audio_url": "/api/media/audio/sentences/s_u1_1.mp3",
      "choices": [
        { "scene_id": "silly_u1_fish_shop", "is_target": true, "image_url": "/api/media/art/silly/silly_u1_fish_shop.png", "caption": "A pink fish is in a shop!" },
        { "scene_id": "silly_u1_fish_ship", "is_target": false, "image_url": "/api/media/art/silly/silly_u1_fish_ship.png", "caption": "Gus has a big red ship!" },
        { "scene_id": "silly_u1_fish_dish", "is_target": false, "image_url": "/api/media/art/silly/silly_u1_fish_dish.png", "caption": "A pink fish is in a dish!" }
      ]
    }
  ],
  "book": null
}
```
When `node_type == "showtime"`, `items` is `[]` and `book` is populated:
```json
{
  "book_id": "book_u1",
  "title": "The Big Wish",
  "unit": 1,
  "word_count": 49,
  "pages": [
    {
      "page_num": 1,
      "text": "Pip and Gus hop on a big red ship. Splash!",
      "image_url": "/api/media/art/books/book_u1_p1.png",
      "audio_url": "/api/media/audio/sentences/book_u1_p1.mp3",
      "tokens": [ { "word": "Pip", "word_token": {} } ]
    }
  ]
}
```

### `POST /api/profiles/{child_id}/trials`
Request:
```json
{
  "session_id": "uuid",
  "node_id": "u1_l1",
  "skill_id": "sh",
  "activity_type": "word_doors",
  "target_word": "ship",
  "prompt_text": "ship",
  "scaffold_level": 3,
  "response_json": { "chosen": "sip", "attempts": 1 },
  "correct": false,
  "rt_ms": 2100,
  "first_tap_ms": 950,
  "distractor_chosen": "sip",
  "audio_clip_id": null
}
```
Response:
```json
{
  "trial_id": 42,
  "skill_state": { "skill_id": "sh", "mastery_score": 0.14, "scaffold_level": 3, "streak": 0 },
  "scaffold_changed": null,
  "queue_retry": true,
  "hasty_tap": false,
  "hasty_audio_url": "/api/media/audio/prompts/hasty_slow.mp3"
}
```

### `POST /api/profiles/{child_id}/lessons/{node_id}/complete`
Request: `{ "session_id": "uuid" }`
Response:
```json
{
  "node_id": "u1_l1",
  "stars_earned": 1,
  "total_stars": 1,
  "next_node_id": "u1_l2",
  "reward": {
    "reward_type": "sticker",
    "item_id": "sticker_crown",
    "name": "Sparkly Rainbow Crown",
    "image_url": "/api/media/art/stickers/sticker_crown.png",
    "dance_style": "rainbow_twirl"
  },
  "judge_queued": true
}
```

### `POST /api/profiles/{child_id}/showtime/{book_id}/page`
Request:
```json
{
  "session_id": "uuid",
  "page_num": 1,
  "page_text": "Pip and Gus hop on a big red ship. Splash!",
  "adult_rating": "got_it",
  "missed_words": [],
  "audio_clip_id": "clip_uuid",
  "human_transcript": ""
}
```
`adult_rating` in `["got_it", "helped", "tricky"]`.

### `POST /api/profiles/{child_id}/audio/clips`
Multipart form fields: `file` (UploadFile), `session_id`, `node_id`, `context_type` (`"qa_trial" | "showtime_page"`), `expected_text`, `duration_ms` (int).
Response: `{ "clip_id": "uuid", "file_path": "clips/reader/uuid.webm", "playback_url": "/api/clips/reader/uuid.webm" }`

### `GET /api/clips/{child_id}/{filename}`
Serves recorded audio clip bytes with appropriate `audio/webm` / `audio/mp4` / `audio/wav` content type.

### `GET /api/profiles/{child_id}/books` & `GET /api/books/{book_id}`
Returns list of unlocked/all Chapter 1 books or single book with `pages` + `tokens`.

### `POST /api/profiles/{child_id}/stickers/place`
Request: `{ "reward_id": "id", "placed_x": 0.42, "placed_y": 0.61 }` -> `{ "ok": true }`

### `GET /api/profiles/{child_id}/lab/overview`
Returns:
```json
{
  "profile": {},
  "skills": [],
  "confusions": [ { "pair": "sh->s", "count": 2 } ],
  "recent_trials_count": 24,
  "hasty_taps_count": 1,
  "judgments": [
    {
      "id": 1,
      "created_at": "...",
      "model_id": "gemini-3.8-flash",
      "summary_text": "...",
      "skill_adjustments": { "sh": { "extra_rep_weight": 1.3, "recommended_scaffold": 3, "note": "..." } },
      "recommended_words": ["ship", "shell"]
    }
  ],
  "clips": [
    {
      "id": "uuid",
      "node_id": "u1_show",
      "context_type": "showtime_page",
      "expected_text": "...",
      "playback_url": "/api/clips/reader/uuid.webm",
      "duration_ms": 3400,
      "human_label_text": "",
      "adult_verdict": "got_it",
      "created_at": "..."
    }
  ]
}
```

### `POST /api/profiles/{child_id}/lab/judge`
Runs `backend/judge.py` synchronously (`gemini-3.8-flash` multimodal over recent trial history + unjudged/recent audio clips) and returns the newly created judgment record.

### `PATCH /api/profiles/{child_id}/lab/clips/{clip_id}`
Request: `{ "human_label_text": "sip", "adult_verdict": "missed" }` -> `{ "ok": true }`

### `POST /api/profiles/{child_id}/lab/skills/{skill_id}`
Request: `{ "scaffold_level": 2, "extra_rep_weight": 1.0, "unlock_node_id": "u2_l1" }` (all fields optional) -> `{ "ok": true, "skill": {} }`

### `GET /api/profiles/{child_id}/lab/export.jsonl`
Streams newline-delimited JSON of all `audio_clips` merged with trial/showtime metadata (`id`, `context_type`, `expected_text`, `human_label_text`, `adult_verdict`, `file_path`, `playback_url`, `duration_ms`, `created_at`).
