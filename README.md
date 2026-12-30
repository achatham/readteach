# ReadQuest (readteach)

## Human Intro

This is a vibe coded app I created with antigravity to help teach my youngest child to read. It's similar to other phonics apps, but the main difference is that I feed the audio recording and screenshots of the lesson into an LLM and have it use that to figure out what we should work on next. It's essentially a very smart and quick tutor that can rewrite the program in response to how well she's handling certain concepts.

I'm sharing this as inspiration and don't think others will be able to run it directly, but I'm sure if you point your favorite coding agent at this repository it'll be able to make a personal version for you. Here's the [rough prompt history](PROMPT_HISTORY.md) of how I built it.

It's inspired by a lot of the best practices in teaching children to read, such as the book "Teach Your Child to Read in 100 Easy Lessons". I've also gotten very interested in "Science of Learning" and incorporated a lot of things I picked up from reading substacks of reading and learning researchers. Standing on the shoulders of giants and all that. 

I taught my older kids to read based off of similar concepts but without LLMs. I was originally inspired by a now-deleted reddit post where a father talked about using Anki (a spaced repetition flashcard system) to teach his kids to read at a young age. I did the same, though Anki isn't very fun for kids so I made a version with AI generated images for my middle child.

But traditional spaced repetition systems have limits, and a quality human tutor can do better. SR systems treat each fact as independent and can't see patterns across facts. For example, if a child gets "hide" and "ride" wrong in the same way, a human tutor would know to focus on long-i and silent e, but a traditional SR system would just treat those as two independent failures. In the system in this repository, an LLM can reason about those connections directly.

It's working great for us so far and I hope others take this as inspiration. I use the app directly with my daughter, rather than an unattended teaching tool.

## AI Explanation

ReadQuest turns that "human tutor + spaced repetition" idea into a tablet-first, landscape Progressive Web App (PWA) for early readers. Traditional SRS treats each missed word as an isolated failure; here, **multimodal Gemini evaluation** listens to the child's raw read-aloud audio and inspects **WebP screen snapshots** of what was actually on screen—spotting shared patterns (like struggling with `hide` and `ride` together, or swapping `/ch/` for `/sh/`) and feeding structured adjustments back into the next lesson.

It pairs a structured phonics curriculum with **fading visual scaffolds (`S3` → `S0`)**, decodable mini-books, deterministic **`$0`-LLM solo games** shaped by those same error signals, and a full **Parent Lab** for review and overrides. Built on React 19 and FastAPI with dual SQLite/Firestore persistence and local/GCS media streaming, it runs on a laptop for local development or deploys serverless to Cloud Run and Firebase Hosting.

## Screenshots

*Captured from the live app running against a seeded demo profile (names and progress are synthetic).*

### World Map
![ReadQuest Land 1 World Map showing four storybook realms, quest nodes, companion avatar, stars, gems, and the bottom play shelf](docs/screenshots/world-map.webp)

Two chapters of storybook realms with sequential quest nodes, a dressed-up companion avatar, stars and gems counters, Land switcher, and quick-launch Play Shelf.

### Decodable Mini-Book Reader
![Interactive decodable mini-book page titled The Big Wish with illustration, Word Hunt prompt, and fading phonics scaffolds](docs/screenshots/bookshelf-reader.webp)

Full-page illustrated decodable mini-books (*The Big Wish* shown) with Word Hunt prompts and fading phonics scaffolds (heart-word outlines, digraph tie-bars, and phoneme dots).

### Solo Corner
![Solo Corner modal showing Vowel Pop, Treasure Words, Sound Builders, Read-Along Books, and Rainbow Gems counter](docs/screenshots/solo-corner.webp)

Independent, deterministic (`$0`-LLM) play hub offering *Vowel Pop!*, *Treasure Words*, *Sound Builders*, and *Read-Along Books*.

### Sticker Castle
![Interactive Sticker Castle reward scene with placed character stickers and sticker tray](docs/screenshots/sticker-castle.webp)

Reward scene where learners arrange earned character stickers and companion props unlocked through lessons and reviews.

### Parent Lab
![Parent Lab dashboard showing profile switcher, mic check, placement test launcher, activity stats, learner signals, and skill mastery controls](docs/screenshots/parent-lab.webp)

Guardian dashboard with profile switching/creation, microphone check, adaptive placement launcher, confusion stats, learner signals, and per-skill mastery and scaffold controls.

## Key Features & Learning Loop

- **Structured Phonics Curriculum**: **2 chapters**, **8 units**, and **32 map nodes** (`u1_l1`–`u8_show`) covering **9 skills** (`cvc_bd`, `sh`, `a_e`, `ch`, `th`, `i_e`, `o_e`, `ck_floss`, `wh_ng`) and **8 decodable mini-books** (`book_u1`–`book_u8`).
- **Fading Scaffolds (`S3` → `S0`)**: Uses the **Andika** font with progressively removed visual cues:
  - `S3`: full guides (phoneme dots, digraph tie-bars, macrons, silent-e arcs)
  - `S2`: light underline
  - `S1`: hint on demand
  - `S0`: plain print
- **Guided World Map Lessons**: Sound intro video shorts, **Switch-It** grapheme-tile chains, **Word Doors** minimal-pair decoding, **Silly Sentence Match**, **Showtime Reader** (parent-rated read-aloud with microphone capture), and **Present Unwrap** / **Sticker Castle** rewards (stickers, companion props, celebratory reward videos).
- **Solo Corner (`$0`-LLM Games)**: Deterministic independent playlists (*Vowel Pop!*, *Treasure Words* sight words, and *Sound Builders*) requiring zero AI calls.
- **Smart Review (SRS)**: Spaced-repetition decks planned by Gemini using relative-time prompts, with optional reward art generation.
- **Adaptive Placement Test**: Multimodal Gemini evaluates recorded read-aloud sentences (with accent-aware phonology guidance) to calibrate skill mastery and starting map unlocks.
- **Parent Lab**: Profile switcher/creator, skill mastery and scaffold controls, manual node unlocking, confusion stats, multimodal AI pedagogical judgments, audio clip review/labeling, JSONL dataset export, mic check, and SRS deck inspector.

## Example LLM Analysis (Pedagogical Judge)

After a reading session, [`backend/judge.py`](backend/judge.py) calls `gemini-helium` (`thinking_level='high'`) with the session's **known-script audio clips**, **lossy WebP screen snapshots** of what the learner actually saw on the tablet, recent trial/confusion telemetry, and compacted dated history from prior judgments. It returns a strictly typed `JudgeOutputSchema` JSON payload whose scaffold changes are clamped to `±1` step per review:

*Synthetic example output (demo learner data):*

```json
{
  "summary_text": "Strong blending on CVC and short-vowel /sh/ words, with one self-corrected b/d flip on 'bad'. Silent-e ('a_e') words are decoded accurately with full guides (S3) and ready to fade to S2 light underlines, while /ch/ vs /sh/ minimal pairs need a few extra reps before advancing.",
  "skill_adjustments": {
    "cvc_bd": {
      "extra_rep_weight": 0.8,
      "recommended_scaffold": 0,
      "note": "Fluent on plain print; keep occasional b/d spiral review."
    },
    "sh": {
      "extra_rep_weight": 1.0,
      "recommended_scaffold": 1,
      "note": "Decoded 'ship', 'dish', and 'rush' independently; steady at hint-on-demand."
    },
    "a_e": {
      "extra_rep_weight": 1.2,
      "recommended_scaffold": 2,
      "note": "Reliably spots magic-e on 'cake' and 'tape'; fade from S3 guides to S2 underline."
    },
    "ch": {
      "extra_rep_weight": 1.6,
      "recommended_scaffold": 3,
      "note": "Initial /ch/ read as /sh/ on 'chip' once; keep S3 tie-bar and add contrast pairs."
    },
    "th": null
  },
  "recommended_words": ["chip", "chat", "chop", "ship", "bake", "cape"],
  "phonetic_signals": [
    {
      "signal_key": "digraph:ch",
      "category": "digraph_contrast",
      "severity": 0.6,
      "error_pattern": "Substitutes /sh/ for initial /ch/ under fast reading.",
      "evidence_words": ["chip", "chat"],
      "contrast_pairs": [["chip", "ship"], ["chop", "shop"]]
    },
    {
      "signal_key": "letter_discrim:b_d_g",
      "category": "letter_reversal",
      "severity": 0.25,
      "error_pattern": "Brief initial reversal on 'bad', immediately self-corrected.",
      "evidence_words": ["bad"],
      "contrast_pairs": [["bad", "dad"], ["bid", "did"]]
    }
  ],
  "word_observations": [
    {
      "word": "ship",
      "skill_id": "sh",
      "outcome": "independent",
      "child_said": "ship",
      "note": "Smooth blend, no hesitation."
    },
    {
      "word": "chip",
      "skill_id": "ch",
      "outcome": "substituted",
      "child_said": "ship",
      "note": "Replaced initial /ch/ affricate with /sh/ fricative."
    },
    {
      "word": "bad",
      "skill_id": "cvc_bd",
      "outcome": "self_corrected",
      "child_said": "dad -> bad",
      "note": "Caught initial consonant on second pass."
    },
    {
      "word": "cake",
      "skill_id": "a_e",
      "outcome": "independent",
      "child_said": "cake",
      "note": "Used magic-e macron guide smoothly."
    }
  ],
  "ready_to_advance": false,
  "mastery_rationale": "Hold Unit 3 advancement until /ch/ vs /sh/ minimal pairs reach consistent independent decoding without substitution."
}
```

How this drives the next session:
- **Scaffold fading**: `a_e` steps down from `S3` → `S2` (clamped to `±1` per judgment so cues never disappear abruptly).
- **Spaced repetition & weighting**: `extra_rep_weight` and `recommended_words` feed into the Gemini SRS planner (`backend/srs.py`) for the next Smart Review deck.
- **Zero-LLM Solo Play**: `phonetic_signals` (such as `digraph:ch` and `letter_discrim:b_d_g`) curate deterministic practice items in *Sound Builders* and *Vowel Pop!* without making any LLM calls during kid play.
- **Parent Lab visibility**: Parents see the summary, per-word audio observations, active signals, and scaffold rationale before confirming or overriding any change.

## Architecture & Tech Stack

| Layer | Technology | Details |
| :--- | :--- | :--- |
| **Frontend** | React 19, TypeScript 5.8, Vite 6, Tailwind CSS v4 | Landscape PWA with custom service worker (`sw.js`), build-ID cache busting, wake lock, `lucide-react`, `modern-screenshot`, and Firebase Web SDK v12 (**Auth only** — never connects directly to Firestore). |
| **Backend** | Python 3.11+, FastAPI 0.115, Uvicorn, Pydantic v2 | REST API, lesson engine, SRS/placement orchestration, media serving, Pillow lossy WebP encoding (`quality=85`, `method=6`, `alpha_quality=90`), NumPy, `google-genai`, `firebase-admin`. |
| **Data Store** | SQLite (WAL) / Cloud Firestore | Dual `DataStore` abstraction (`backend/store.py`) toggled by `READTEACH_BACKEND` (`sqlite` \| `firestore`). Firestore is **server-only** behind strict default-deny `firestore.rules`. |
| **Media Storage** | Local Disk / Google Cloud Storage | Dual `MediaStorage` abstraction (`backend/storage.py`) toggled by `READTEACH_STORAGE` (`local` \| `gcs`). Served via `/api/media/{subpath}` and `/api/clips/{child_id}/{filename}` with HTTP `206` Range streaming and ETag `304` revalidation. |
| **AI / Media Models** | Google Gemini (`google-genai`) | Pedagogical judge (`backend/judge.py`): `gemini-helium` (`thinking_level='high'`). SRS planner & adaptive placement (`backend/srs.py`, `backend/placement.py`): `gemini-helium`. Media client (`backend/media/gemini_client.py`): art `gemini-nano-banana-3`, TTS fallback `gemini-3.8-flash-lite-tts` → `gemini-3.8-flash-tts` → `gemini-2.5-flash-preview-tts`, judge `gemini-helium`. Reward videos (`backend/media/generate_reward_videos.py`): `gemini-omni-1.2-flash` (+ `ffmpeg` for H.264/AAC faststart and poster thumbnails). |
| **Auth** | None (local) / Firebase Auth (prod) | `READTEACH_AUTH_MODE=none` disables auth for local dev/tests. `firebase` mode verifies Bearer ID tokens or 14-day `__session` cookies via Firebase Admin against an email allowlist. |
| **CI/CD & Hosting** | GitHub Actions, Cloud Run, Firebase Hosting | `.github/workflows/deploy.yml` runs backend pytest and frontend build on PR/push to `main`. On push/`workflow_dispatch`, uses GCP Workload Identity Federation to build/push to Artifact Registry, deploy `readteach-api` to Cloud Run (`us-west1`), and deploy `frontend/dist` plus Firestore rules/indexes to Firebase Hosting (rewriting `/api/**` → `readteach-api`). |

## Project Structure

```text
readteach/
├── backend/              # FastAPI server, dual store/storage, auth, curriculum, lesson engine,
│   └── media/            #   solo games, SRS, placement, judge, Gemini client, WebP/TTS/video tools
├── docs/
│   └── screenshots/      # WebP screenshots embedded in this README
├── frontend/
│   └── src/              # React 19 app (App.tsx, API/auth clients, 21 UI components,
│       └── pages/        #   ParentLab, audio/phonics/telemetry helpers)
├── scripts/              # migrate_sqlite_to_cloud.py (idempotent SQLite+local -> Firestore+GCS)
├── tests/                # Pytest suite (unit/API tests and Playwright tablet/loop tests)
├── tools/                # authdomain.py (Firebase Auth authorized domain helper)
├── Dockerfile            # Production container (includes ffmpeg for reward video processing)
├── firebase.json         # Firebase Hosting & Firestore configuration
├── firestore.rules       # Strict default-deny rules (all reads/writes are server-side)
└── requirements.txt      # Python backend dependencies
```

## Local Development

### Prerequisites

- Python 3.11+
- Node.js 22+
- Optional: `ffmpeg` (only needed for reward video generation)

### Install

```bash
# Backend
pip install -r requirements.txt pytest httpx

# Frontend
cd frontend && npm ci
```

### Run Dev Servers

Run the backend and frontend in separate terminals:

```bash
# Terminal 1 — FastAPI backend (SQLite, local media, auth disabled)
PYTHONPATH=. uvicorn backend.server:app --reload --port 8000

# Terminal 2 — Vite dev server on :5173 (proxies /api -> http://127.0.0.1:8000)
cd frontend && npm run dev
```

### Build

```bash
cd frontend && npm run build
```

This runs `tsc --noEmit && vite build` and writes the production bundle to `frontend/dist` (which FastAPI can also serve directly as an SPA fallback).

### Test (CI Command)

```bash
PYTHONPATH=. \
READTEACH_BACKEND=sqlite \
READTEACH_STORAGE=local \
READTEACH_AUTH_MODE=none \
READTEACH_DISABLE_REWARD_ART=1 \
READTEACH_DISABLE_AUTO_REWARD_VIDEOS=1 \
python -m pytest -q \
  tests/test_cloud_backend.py \
  tests/test_solo_and_parent_loop.py \
  tests/test_judge_snapshots_and_skills.py \
  -k "not zero_missing_mp3s"
```

### Key Environment Variables

| Variable | Scope | Purpose |
| :--- | :--- | :--- |
| `READTEACH_BACKEND` | Backend | Storage backend: `sqlite` (default) or `firestore` |
| `READTEACH_STORAGE` | Backend | Media backend: `local` (default) or `gcs` |
| `READTEACH_GCS_BUCKET` | Backend | GCS bucket name when `READTEACH_STORAGE=gcs` |
| `READTEACH_AUTH_MODE` | Backend | Auth mode: `none` (local default) or `firebase` |
| `READTEACH_ALLOWED_EMAILS` | Backend | Comma-separated email allowlist for Firebase Auth |
| `READTEACH_COOKIE_SECURE` | Backend | Set secure flag on `__session` auth cookies |
| `FIREBASE_PROJECT_ID` / `FIRESTORE_PROJECT_ID` / `GOOGLE_CLOUD_PROJECT` | Backend | GCP/Firebase project identifiers for cloud services |
| `READTEACH_DB_PATH` | Backend | Custom SQLite database file path |
| `READTEACH_MEDIA_DIR` / `READTEACH_CLIPS_DIR` | Backend | Local directories for media assets and recorded audio clips |
| `READTEACH_FRONTEND_DIST` | Backend | Path to built `frontend/dist` for SPA serving |
| `PORT` | Backend | HTTP listen port |
| `GEMINI_API_KEY` | AI | API key for Gemini judge, SRS, placement, art, TTS, and video |
| `READTEACH_GEMINI_ENV_PATH` | AI | Optional path to an env file containing `GEMINI_API_KEY` |
| `READTEACH_PLACEMENT_MODEL` / `READTEACH_PLACEMENT_THINKING_LEVEL` | AI | Overrides for adaptive placement model and thinking level |
| `READTEACH_DISABLE_REWARD_ART` / `READTEACH_DISABLE_AUTO_REWARD_VIDEOS` / `READTEACH_FORCE_AUTO_REWARD_VIDEOS` / `READTEACH_DISABLE_STARTUP_REFILL` | Features | Toggle background art/video generation and startup refill |
| `VITE_AUTH_MODE` | Frontend | Frontend auth mode (`none` or `firebase`) |
| `VITE_FIREBASE_API_KEY` / `VITE_FIREBASE_AUTH_DOMAIN` / `VITE_FIREBASE_PROJECT_ID` / `VITE_FIREBASE_STORAGE_BUCKET` / `VITE_FIREBASE_MESSAGING_SENDER_ID` / `VITE_FIREBASE_APP_ID` | Frontend | Firebase Web SDK configuration overrides |
| `READQUEST_BUILD_ID` | Frontend | Build identifier injected for service worker cache busting |

## Deployment & Public-Repo Notes

- **Media lives outside git**: Art, audio, clips, and generated videos are excluded by `.gitignore` and stored in Google Cloud Storage in production. A fresh clone starts without media binaries unless you populate `data/media/` or generate assets with a `GEMINI_API_KEY`.
- **Production stack**: Runs on **Cloud Run** + **Firebase Hosting** + **Cloud Firestore**. `firestore.rules` enforces strict default-deny (`allow read, write: if false;`) because all Firestore access happens server-side via the FastAPI backend.
- **Self-hosting checklist**: Supply your own Firebase project (and Web SDK config), Google Cloud Storage bucket, `READTEACH_ALLOWED_EMAILS` allowlist, and `GEMINI_API_KEY` (via environment variables or Secret Manager), and update the project/bucket/WIF settings in `.github/workflows/deploy.yml`, `.firebaserc`, and `firebase.json` before deploying.
- **Note on docs**: Some older internal design notes in `CONTRACT.md` predate the current 8-unit curriculum, WebP media format, and Gemini model lineup; the codebase and this README reflect the current implementation.
