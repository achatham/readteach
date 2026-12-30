# ReadQuest (`readteach`) — Curated Build Highlights Reel

> **Provenance note:** Curated verbatim user prompt excerpts below were recovered from local Antigravity coding-session transcripts (Dec 9–24, 2026) and lightly redacted to remove personal names, emails, private links, and API tokens. They are woven together with a git-history reconstruction covering the full 22-day build (Dec 9–30, 2026).

---

## Build Story: 6 Chapters in 22 Days

### 1. Day-One Prototype: Android Tablet PWA & Sesame-Style Shorts (Dec 9)
It started with a planning prompt to build an engaging, self-directed reading app for a 4.5-year-old on an Android tablet, informed by reading-science notes and prior spaced-repetition history:

> `/plan I want to make a reading app for my kid as a private web app. The goal is a reading app she can play by herself and progress through without me attending. It should be smart about mastery learning, spaced repetition, tiering and prerequisites, etc. and be fun. She's 4 and a half and we've done the reading.com lessons up to lesson 55 or so. She's through all the letters and can do long vowels when annotated. We haven't done th, sh, ch, etc. Also look at repread (my earlier FSRS flash card reading app) and her data for [child] to show how she's doing with spaced repetition and sight words. It needs to be compelling and entertaining on its own. I'm very into stats collection and optimization. Unlike fsrs but it's not a good fit for a kid learning that rapidly, but it's managed ok for teaching my other kids to read`

> `Android tablet. Preferably pwa but open to native if it gets us something`

> `Access my karakeep or read wise reader account to find relevant articles on the science of learning reading`

After the first research dump felt too sprawling, the scope quickly tightened around short, joyful lessons, Sesame-Street-style sound animations, grapheme spelling, scratch-reveal mini-books, and a skeptical review pass:

> `I feel like this is a random collection of things from my articles rather than trying to pick the best. Let's figure out how to start more modestly..I like the visual and reward plans . Let's discuss the learning content more  what could we focus on for the next 30-60m.of lessons to see if it works . Some asr could be good but can work terribly for kids voices. Research that. And I don't mind doing something with it, just also some independent. I think she'd like having to go find an adult to read to every few lessons and make a big deal out of it`

> `She definitely likes spelling with graphemes. And let's have you try making some abstract videos a la sesame Street showing the new sounds in a cute animated way once we get started. Let's do ch. Every 3 lessons sounds good. Have the background recorder and record all the q&a and let's use an LLM to judge where she needs repetition or scaffolding. Mini books are good. She likes rubbing her finger to reveal the pictures in reading.com, so maybe we could have a mechanism like that or similar. The reading.com books are a little too long for her tastes, so maybe something like 50 words total per story for now, and we can advance more later.`

> `Apply a skeptical pro subagent to review the plan and again when you have something working.`

- **`9ed2de7` → `5865f15`**: Started with a tight shared contract (`CONTRACT.md`) and bundled Andika reading fonts, then shipped the full Chapter 1 Android tablet PWA, adaptive engine, and abstract animated sound shorts in one day (~18.6k insertions across 47 files).
- **Early craft detail**: 4 companion avatars, Sticker Castle, Showtime mini-books, and Silly Match minimal-pair scenes were wired from the start against canonical media paths.

---

### 2. Real Playtest Iteration: Touch, Audio & PWA Reliability (Dec 10–11)
The moment a 4.5-year-old actually touched the tablet, real ergonomics took over—slider alignment, accidental Chrome long-press menus, confusing stickers, audio quality, and keeping the PWA fresh:

> `"change just one sound" gets repetitive`

> `It'd help to have the finger slider and a bigger font for this`

> `The sound for "I" sounds wrong, like "wi"`

> `And indicate the sight words differently, at least for now`

> `Getting a crown with no people isn't helpful!`

> `And let's record while she's reading, up to 5 minutes, and then analyze the audio with Gemini`

> `Add pwa auto update`

> `We don't really need "transcription* so much as checking whether her words matched a known transcript..does that work better?`

> `The slider doesn't line up, and we often pull.up the chrome right click menu by holding too long. Can we fix that?`

> `Don't read the word when we tap it on that screen`

- **`4c373a3`**: Playtest UX & audio pass—continuous reading recorder, Sticker Castle friends, sight words, Silly Match slider, and `/i/` vs `/e/` audio polish.
- **`e643eb4` → `32b5362`**: Kid-safe PWA auto-update with per-build service-worker stamping and upload-safe deferral, plus credentialed manifest/font preload links for OAuth-gated installs.
- **`9ccfcaa` → `0e47251`**: Small-hands tablet polish—2-second hold hint on the Parent button, aligned slider dots directly under words, disabled accidental word-tap audio, and suppressed long-press context menus.
- **`c4b00dd` → `544ff7e`**: First added auto-transcription in Parent Lab, then quickly switched clip checking and the Pedagogical Judge to known-script multimodal verification.

---

### 3. Adaptive AI Pedagogy, Spaced Repetition & Effort Rewards (Dec 11–18)
Instead of a rigid flashcard scheduler, the next leap was an LLM-driven Smart Review seeded from `repread` (my earlier FSRS flash card reading app) history, pre-buffered reward art, and a graceful parent-in-the-loop rhythm:

> `/swarm design a spaced repetition section that uses an LLM to assess how they did and choose what to prioritize. A typical fsrs system can't reason about the relationship between items and what's hard. Eg, some words are sight words. But in other cases she might mess up b and d and need practice on that. Research online and then design and prototype. We'll try a round and see what the LLM concludes..use her repread (my earlier FSRS flash card reading app) state to seed things. Have the LLM review her past review history. Express review dates as days ago`

> `Also look at [older sibling]'s review history which is much longer and further ahead. She eventually went vertical`

> `We definitely need buffering, at least 5 images. Some words she'll get quickly`

Real lessons also sharpened the phonics, audio, and fatigue-friendly UX:

> `Soft "I" still doesn't sound right. Check all the phonemes`

> `Add some whimsical background music to the map view, a few tracks` → `Only on the map view not when reading` → `Weird the music kept playing on my android tablet after I closed the app and tablet`

> `The word slider should always be right under the words and have gaps between words.`

> `And don't even have the easy hard buttons..the LLM should hear if she needed help and assess`

> `Let's formalize this way of updating the content so it's dynamic based on what she struggles with. Have a place for me to review the judgment and plan.`

> `And I mentioned this but [child] "gets tired" after a few pages of the stories. [older sibling] had the same at first and eventually blazed through everything. So we need a way to gracefully exit when she's tired.`

> `I'd like like a way to declare victory and stop at my choice. I want her to get the reward if she put in enough effort.. realistically this is now an app with a parent in the loop and plan for that, with some independent side content`

> `Finish and celebrate shouldn't necessarily advance, just reward. We should advance content on mastery. Go ahead as you see fit`

> `Add a delay before enabling the buttons on this screen. She keeps accidentally hitting them early.`

> `Make the magic e bigger in sentence reading`

> `The short "a" sound isn't right`

- **`c930d74` → `ded71f4`**: Built LLM-driven Smart Review spaced repetition seeded from a young reader's prior practice history, Reading.com-style sight-word cues, hesitation/regime guards, and a 5-image pre-generated scratch-reveal reward buffer for instant Word Cards reveals.
- **`ca579dd` → `27c0615`**: Upgraded audio/judge reasoning, added Showtime early-victory button, World Map music toggle, segmented sentence slider, Parent-in-the-Loop effort rewards, mastery gating, Solo Play mode, and chunked telemetry (~8.8k insertions).
- **`4a99c73`**: Swapped SRS and media judge defaults to a faster model tier.

---

### 4. Re-architecting the Reading Loop, Reward Videos & Replayability (Dec 19–24)
The biggest architectural pivot dropped intermediate transcripts altogether—feeding raw audio chunks straight to the multimodal judge—while adding celebratory fairytale reward videos, per-letter slider alignment, and replay rotation:

> `Let's do Omni for now. Generate 3 reward videos to show after the lesson, and we'll use each once and have a gallery of ones she's already unlocked. Maybe them all celebartory. If they can say something like congratulating [child] or great reading (use variety) that'd be great.`

> `We don't want transcripts anymore right? I don't think they're useful. Also the slider still isn't aligned with the words and I'd like each letter highlighted in sequence not just the word.`

> `It just had us do the same lesson again. Analyze it but why?` → `Yes shuffle or somehow make it a bit different`

> `Don't show the images until after they read..I think she cheated with the pictures`

> `We should still show the lines over long vowels in read together mode. Also we can't unlock the picture after reading` → `Oh we had to press "got it". Just do it off the slider being at the end`

> `Improve how the present opening looks significantly and add more reward videos..it seems we ran out..make 10 more and add logic to make more when we run our.`

> `Analyze the latest lesson..did we run out of content? We need the next thing to learn I think`

> `Remove the got it helped buttons. The ai should figure it out from audio`

> `It underlined ch but not sh`

> `Add a version or build date to the parent view`

> `The music keeps playing when I close the app or my tablet. Is it configured as background music? I'd like to fix that`

- **`7cb9ecd`**: **Big pivot**—removed the clip transcription layer completely so raw audio chunks + `[mm:ss]` markers go straight to the multimodal judge. Also introduced unified `sliderGeometry.ts` for per-letter sequential highlighting across all 5 slider views, added reward videos, and wrote `AGENTS.md`.
- **`ae6f60c` → `87700a3`**: Replay rotation for Switch-It windows, Word Doors, and Silly Match; fullscreen scroll lock; gated Silly Match images; macrons kept visible in Read Together mode; full-width horizontal reading lines.
- **`2306e13` → `fae3121`**: Redesigned present opening with 10 fairytale reward videos (and auto-refill when low), removed redundant Showtime rating buttons / word-tap speech / parent-read option, added build timestamp/ID to Parent Lab, shipped **Unit 4** (`th` digraph + consolidation), and paused/muted World Map music immediately on background/blur/pagehide.

---

### 5. Serverless Migration, Multi-Child Profiles & Placement Test (Dec 26–27)
*(No verbatim prompt transcripts archived locally for this phase—reconstructed from git history.)*
- **`a88cd09` → `b1c85db` (PR #1)**: Migrated the entire app to **Firebase Hosting + Cloud Run + Firestore + Google Cloud Storage** with HTTP 206 Range streaming, dual Firebase ID token / `__session` cookie auth, keyless WIF GitHub Actions CI/CD, and an idempotent SQLite-to-cloud migration script.
- **`e8a367b` → `90a5e01`**: Deep audio QA—improved `fin` fricative clarity and fixed the `th` phoneme TTS spec to pure unvoiced `/th/` (instead of `"thuck"`).
- **`8e552f1` → `2930dfc`**: ETag (`304`) media revalidation without hardcoded `?v=N` query strings, fullscreen default videos, plain Word Cards, a 3-second local/cloud mic round-trip self-test card in Parent Lab, and Docker layer caching in CI.
- **`d30be07` → `55b4fac` (PR #3)**: Added **multi-child profiles** and an **adaptive LLM placement test** with Australian accent support, tuned for low latency.

---

### 6. Chapter 2, Visual Unification & Anti-Overfitting Judge (Dec 27–30)
*(Reconstructed from git history.)*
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

---

## Sources Checked

| Location | Result |
| --- | --- |
| Local Antigravity transcripts (`~/.gemini/antigravity-cli/brain/`) | Recovered 113 verbatim user prompts across 22 ReadQuest sessions (Dec 9–24, 2026); curated and redacted before inclusion above |
| `achatham/readteach` docs | `CONTRACT.md` (shared architecture/media contract), `AGENTS.md` (repo conventions) |
| `achatham/readteach` git log | **51 commits** (`9ed2de7` on 2026-12-09 through `c2cd191` on 2026-12-30) |
