# ReadQuest (`readteach`) — Curated Build Highlights Reel

> **TODO (repo owner):** Earlier verbatim session prompt transcripts were not available on this remote VM. Paste or replace this section with curated verbatim prompt excerpts from your local coding machine (redacting any personal names, emails, or secrets) if you want the original prompts included alongside this git-history reconstruction.

> **Provenance note:** No verbatim user prompt transcripts from prior coding sessions are present on this remote VM. This draft is a **reconstruction from git history** (51 commits across 22 days, Dec 9 – Dec 30, 2026) along with `CONTRACT.md` and `AGENTS.md` in `achatham/readteach`. If you want verbatim prompt excerpts folded in later, share the exported session logs from your local machine.

---

## Sources Checked on This VM

| Location | Result |
| --- | --- |
| `/home/antigravity/.gemini/` | Only the current remote session directory (`jetski/brain/...`); no `.system_generated/logs/` or prior transcripts |
| `/home/antigravity/.claude/` | Does not exist |
| `/home/antigravity/.codex/` | Does not exist |
| `/home/antigravity/` dotfiles & other dirs | No `readteach`/`readquest` files outside the repo |
| `achatham/readteach` docs | `CONTRACT.md` (shared architecture/media contract), `AGENTS.md` (repo conventions) |
| `achatham/readteach` git log | **51 commits** (`9ed2de7` on 2026-12-09 through `c2cd191` on 2026-12-30) |

---

## Build Story: 6 Chapters in 22 Days

### 1. Day-One Prototype: Android Tablet PWA & Sesame-Style Shorts (Dec 9)
- **`9ed2de7` → `5865f15`**: Started with a tight shared contract (`CONTRACT.md`) and bundled Andika reading fonts, then shipped the full Chapter 1 Android tablet PWA, adaptive engine, and abstract animated sound shorts in one day (~18.6k insertions across 47 files).
- **Early craft detail**: 4 companion avatars, Sticker Castle, Showtime mini-books, and Silly Match minimal-pair scenes were wired from the start against canonical media paths.

### 2. Real Playtest Iteration: Touch, Audio & PWA Reliability (Dec 10–11)
- **`4c373a3`**: Playtest UX & audio pass—continuous reading recorder, Sticker Castle friends, sight words, Silly Match slider, and `/i/` vs `/e/` audio polish.
- **`e643eb4` → `32b5362`**: Kid-safe PWA auto-update with per-build service-worker stamping and upload-safe deferral, plus credentialed manifest/font preload links for OAuth-gated installs.
- **`9ccfcaa` → `0e47251`**: Small-hands tablet polish—2-second hold hint on the Parent button, aligned slider dots directly under words, disabled accidental word-tap audio, and suppressed long-press context menus.

### 3. Adaptive AI Pedagogy & Effort Rewards (Dec 11–18)
- **`c4b00dd` → `544ff7e`**: First added auto-transcription in Parent Lab, then quickly switched clip checking and the Pedagogical Judge to known-script multimodal verification.
- **`c930d74` → `ded71f4`**: Built LLM-driven Smart Review spaced repetition seeded from a young reader's prior practice history, Reading.com-style sight-word cues, hesitation/regime guards, and a 5-image pre-generated scratch-reveal reward buffer for instant Word Cards reveals.
- **`ca579dd` → `27c0615`**: Upgraded audio/judge reasoning, added Showtime early-victory button, World Map music toggle, segmented sentence slider, Parent-in-the-Loop effort rewards, mastery gating, Solo Play mode, and chunked telemetry (~8.8k insertions).
- **`4a99c73`**: Swapped SRS and media judge defaults to a faster model tier.

### 4. Re-architecting the Reading Loop & Replayability (Dec 19–24)
- **`7cb9ecd`**: **Big pivot**—removed the clip transcription layer completely so raw audio chunks + `[mm:ss]` markers go straight to the multimodal judge. Also introduced unified `sliderGeometry.ts` for per-letter sequential highlighting across all 5 slider views, added reward videos, and wrote `AGENTS.md`.
- **`ae6f60c` → `87700a3`**: Replay rotation for Switch-It windows, Word Doors, and Silly Match; fullscreen scroll lock; gated Silly Match images; macrons kept visible in Read Together mode; full-width horizontal reading lines.
- **`2306e13` → `fae3121`**: Redesigned present opening with 10 fairytale reward videos (and auto-refill when low), removed redundant Showtime rating buttons / word-tap speech / parent-read option, added build timestamp/ID to Parent Lab, shipped **Unit 4** (`th` digraph + consolidation), and paused/muted World Map music immediately on background/blur/pagehide.

### 5. Serverless Migration, Multi-Child Profiles & Placement Test (Dec 26–27)
- **`a88cd09` → `b1c85db` (PR #1)**: Migrated the entire app to **Firebase Hosting + Cloud Run + Firestore + Google Cloud Storage** with HTTP 206 Range streaming, dual Firebase ID token / `__session` cookie auth, keyless WIF GitHub Actions CI/CD, and an idempotent SQLite-to-cloud migration script.
- **`e8a367b` → `90a5e01`**: Deep audio QA—improved `fin` fricative clarity and fixed the `th` phoneme TTS spec to pure unvoiced `/th/` (instead of `"thuck"`).
- **`8e552f1` → `2930dfc`**: ETag (`304`) media revalidation without hardcoded `?v=N` query strings, fullscreen default videos, plain Word Cards, a 3-second local/cloud mic round-trip self-test card in Parent Lab, and Docker layer caching in CI.
- **`d30be07` → `55b4fac` (PR #3)**: Added **multi-child profiles** and an **adaptive LLM placement test** with Australian accent support, tuned for low latency.

### 6. Chapter 2, Visual Unification & Anti-Overfitting Judge (Dec 27–30)
- **`fda21d8` → `8e2c6d4`**: Fixed ShowtimeReader word visibility/slider spacing and auto-mastery, then shipped **Chapter 2 (Land 2, Units 5–8)** with a 1-tap Chapter 1 reward claim.
- **`3eb7734`**: Converted all image generation, storage, and references to lossy high-quality WebP (`quality=85`, `method=6`).
- **`bd8b611` → `7ad72fa`**: Fixed magic-e macron display with full-size gray silent `e`, then unified letter/grapheme rendering and per-grapheme helper config across all views.
- **`b5d0a03` → `136d877`**: Auto-expanded skills across Judge/Signals/Solo, attached **WebP screen snapshots** directly to the Pedagogical Judge, deduplicated lesson items across activities/nodes, added spiral review sentences, and added mastery-adaptive phoneme unlocking.
- **`c2cd191`**: Fed **dated judgment summaries with weekly compaction and anti-overfitting guidance** into the Judge so long-term memory stays accurate without overfitting to noisy early sessions.

---

## Key Themes Worth Highlighting
1. **Direct multimodal feedback over brittle intermediate steps**: Dropping STT transcription in favor of raw audio chunks + timestamps + WebP screen snapshots.
2. **Real kid-in-the-loop ergonomics**: Every major UX fix reads like an actual tablet playtest—context-menu suppression, hold-to-open Parent Lab, instant pre-buffered rewards, per-letter slider geometry, background music muting.
3. **Obsessive phonics/TTS precision**: Iterating on individual phonemes (`a`, `i`, `e`, `fin`, pure unvoiced `/th/`), macrons, and silent-`e` styling.
4. **From local SQLite prototype to multi-child cloud PWA in under 3 weeks**: Full serverless stack, ETag-revalidated GCS media, CI/CD, placement test, and 2 chapters / 8 units.
