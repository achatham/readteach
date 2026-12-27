"""Adaptive LLM Reading Placement Test with Australian-English phonology awareness.

For each sentence turn:
1. The child reads the displayed sentence aloud and their audio clip is saved.
2. A fast multimodal Gemini LLM (`gemini-helium`, `thinking_level='medium'`) evaluates
   the recording using explicit accent-aware phonology guidance (e.g., Australian
   non-rhotic /r/, TRAP-BATH broad /ɑː/, raised DRESS/KIT vowels, FACE/GOAT diphthongs).
3. In the same structured call, the LLM generates the NEXT sentence calibrated
   to refine the child's exact decoding boundary (1..6 level ladder).
4. When the test completes, `complete_placement()` applies estimated skill
   mastery scores, scaffold levels, and starting map unlocks to the child's profile.
"""

from __future__ import annotations

import json
import logging
import os
import re
import uuid
from typing import Any, Literal

from google import genai
from google.genai import types
from pydantic import BaseModel, Field

from backend import judge
from backend.curriculum import NODE_BY_ID, build_sentence_tokens
from backend.db import INITIAL_SKILLS, ORDERED_NODE_IDS, utc_now_iso
from backend.storage import get_media_storage
from backend.store import DataStore, store_session

logger = logging.getLogger(__name__)

PLACEMENT_MODEL = os.environ.get("READTEACH_PLACEMENT_MODEL", "").strip() or "gemini-helium"
PLACEMENT_THINKING_LEVEL = os.environ.get("READTEACH_PLACEMENT_THINKING_LEVEL", "").strip() or "medium"
DEFAULT_TARGET_TURNS = 6
MAX_TURNS = 8
MIN_TURNS_FOR_EARLY_FINISH = 4

LEVEL_LABELS: dict[int, dict[str, str]] = {
    1: {"skill_focus": "cvc_basic", "label": "Level 1 — Early CVC Words"},
    2: {"skill_focus": "cvc_bd", "label": "Level 2 — CVC & b/d Polish"},
    3: {"skill_focus": "sh", "label": "Level 3 — Digraphs (sh / ch / th)"},
    4: {"skill_focus": "a_e", "label": "Level 4 — Magic-e Long Vowels"},
    5: {"skill_focus": "blends_endings", "label": "Level 5 — Blends & Word Endings"},
    6: {"skill_focus": "beyond_ch1", "label": "Level 6 — Vowel Teams & Fluent Stories"},
}

START_NODE_BY_LEVEL: dict[int, str] = {
    1: "u1_l1",
    2: "u1_l1",
    3: "u1_l1",
    4: "u2_l1",
    5: "u3_l1",
    6: "u4_l1",
}

DEFAULT_BOY_AU_INTERESTS = "dinosaurs, diggers, sharks, cricket, kangaroos, wombats, rockets, pirate ships"

# Curated fallback sentence bank tailored for a 5-year-old boy with an Australian accent
# (also works warmly for any child when offline / no API key is configured).
FALLBACK_SENTENCE_BANK: dict[int, list[dict[str, Any]]] = {
    1: [
        {
            "sentence": "A big red van ran up the hill.",
            "skill_focus": "cvc_basic",
            "target_words": ["van", "ran", "red", "hill"],
            "rationale": "Checks core short-vowel CVC decoding and basic sight words.",
        },
        {
            "sentence": "The dog sat on a log in the sun.",
            "skill_focus": "cvc_basic",
            "target_words": ["dog", "sat", "log", "sun"],
            "rationale": "Tests short /o/, /a/, and /u/ in simple CVC words.",
        },
        {
            "sentence": "A pup dug in the wet mud.",
            "skill_focus": "cvc_basic",
            "target_words": ["pup", "dug", "wet", "mud"],
            "rationale": "Probes short /u/ and /e/ fluency in an upbeat sentence.",
        },
    ],
    2: [
        {
            "sentence": "Dad had a big red bat in the bag.",
            "skill_focus": "cvc_bd",
            "target_words": ["dad", "had", "big", "bat", "bag"],
            "rationale": "Probes b/d discrimination and short /a/ vs /i/ vowels.",
        },
        {
            "sentence": "A fat bug hid on a wet bed.",
            "skill_focus": "cvc_bd",
            "target_words": ["bug", "hid", "bed", "wet"],
            "rationale": "Checks b/d/g confusions and short /e/ vs /i/ (with Australian accent tolerance).",
        },
        {
            "sentence": "Ben got a hot bun and fed the dog.",
            "skill_focus": "cvc_bd",
            "target_words": ["ben", "hot", "bun", "fed", "dog"],
            "rationale": "Tests mixed short vowels across a slightly longer sentence.",
        },
    ],
    3: [
        {
            "sentence": "The fish had a nap on the big ship.",
            "skill_focus": "sh",
            "target_words": ["fish", "ship", "nap"],
            "rationale": "Tests initial and final 'sh' digraph decoding.",
        },
        {
            "sentence": "Sam got hot chips at the fish shop.",
            "skill_focus": "ch",
            "target_words": ["chips", "shop", "fish", "hot"],
            "rationale": "Contrasts 'ch' and 'sh' digraphs in a classic Aussie fish-and-chips theme.",
        },
        {
            "sentence": "Chad can dash up the bush path.",
            "skill_focus": "th",
            "target_words": ["chad", "dash", "bush", "path"],
            "rationale": "Tests 'ch', 'sh', and 'th' together (broad /ɑː/ in 'path' accepted for AU accent).",
        },
    ],
    4: [
        {
            "sentence": "Jake made a big wave by the lake.",
            "skill_focus": "a_e",
            "target_words": ["jake", "made", "wave", "lake"],
            "rationale": "Probes Magic-e long 'a' (a_e), accepting AU /æɪ/ diphthong quality.",
        },
        {
            "sentence": "Kate can ride a bike past the gate.",
            "skill_focus": "a_e",
            "target_words": ["kate", "ride", "bike", "gate"],
            "rationale": "Checks both a_e and i_e Magic-e patterns in connected text.",
        },
        {
            "sentence": "My mate Dave put a red cape on the dog.",
            "skill_focus": "a_e",
            "target_words": ["mate", "dave", "cape"],
            "rationale": "Distinguishes short 'a' (cap) vs Magic-e 'a_e' (cape, mate).",
        },
    ],
    5: [
        {
            "sentence": "A fast crab crept past the rock pool.",
            "skill_focus": "blends_endings",
            "target_words": ["fast", "crab", "crept", "rock", "pool"],
            "rationale": "Tests consonant blends (cr-, st, pt) and 'ck' ending.",
        },
        {
            "sentence": "The green frog can jump into the pond.",
            "skill_focus": "blends_endings",
            "target_words": ["green", "frog", "jump", "pond"],
            "rationale": "Probes initial/final blends (fr-, mp, nd) and 'ee' vowel team.",
        },
        {
            "sentence": "Jack kicked his black ball across the park.",
            "skill_focus": "blends_endings",
            "target_words": ["jack", "kicked", "black", "park"],
            "rationale": "Checks blends, -ed ending, and non-rhotic 'park' tolerance.",
        },
    ],
    6: [
        {
            "sentence": "The sleepy koala naps high in the gum tree.",
            "skill_focus": "beyond_ch1",
            "target_words": ["sleepy", "koala", "high", "tree"],
            "rationale": "Tests multi-syllable words, vowel teams (ee, igh), and Aussie wildlife vocabulary.",
        },
        {
            "sentence": "Two kangaroos hop down the dusty red track.",
            "skill_focus": "beyond_ch1",
            "target_words": ["kangaroos", "down", "dusty", "track"],
            "rationale": "Evaluates multi-syllable fluency and blends with AU-friendly themes.",
        },
        {
            "sentence": "A brave wombat dug near the creek at dusk.",
            "skill_focus": "beyond_ch1",
            "target_words": ["brave", "wombat", "near", "creek", "dusk"],
            "rationale": "Checks fluency across blends, vowel teams, and r-controlled endings.",
        },
    ],
}

OPENING_HINTS: dict[str, int] = {
    "beginner": 1,
    "some_reading": 2,
    "reading_sentences": 4,
}


# ---------------------------------------------------------------------------
# Pydantic Schemas for Gemini Structured Output
# ---------------------------------------------------------------------------

class PlacementWordEvalSchema(BaseModel):
    word: str
    outcome: Literal["correct", "self_corrected", "hesitated", "substituted", "omitted"] = "correct"
    child_said: str = ""
    note: str = ""


class PlacementSkillEstimateSchema(BaseModel):
    mastery_score: float = Field(ge=0.0, le=1.0)
    scaffold_level: int = Field(ge=0, le=3)
    note: str = ""


class PlacementSkillEstimatesMapSchema(BaseModel):
    cvc_bd: PlacementSkillEstimateSchema | None = None
    sh: PlacementSkillEstimateSchema | None = None
    a_e: PlacementSkillEstimateSchema | None = None
    ch: PlacementSkillEstimateSchema | None = None
    th: PlacementSkillEstimateSchema | None = None
    i_e: PlacementSkillEstimateSchema | None = None
    o_e: PlacementSkillEstimateSchema | None = None
    ck_floss: PlacementSkillEstimateSchema | None = None
    wh_ng: PlacementSkillEstimateSchema | None = None


class PlacementOpeningSentenceSchema(BaseModel):
    sentence: str
    skill_focus: str
    target_words: list[str] = Field(default_factory=list)
    rationale: str = ""


class PlacementStepOutputSchema(BaseModel):
    transcript: str = ""
    accuracy: float = Field(ge=0.0, le=1.0)
    fluency: Literal["fluent", "steady", "halting", "struggled"] = "steady"
    word_evaluations: list[PlacementWordEvalSchema] = Field(default_factory=list)
    accent_notes: str = ""
    evaluation_summary: str = ""
    difficulty_decision: Literal["harder", "same", "easier", "finish"] = "same"
    next_level: int = Field(ge=1, le=6)
    next_skill_focus: str = "cvc_bd"
    next_sentence: str = ""
    next_target_words: list[str] = Field(default_factory=list)
    generation_rationale: str = ""
    should_finish: bool = False
    estimated_level: int = Field(ge=1, le=6)
    estimated_level_label: str = ""
    skill_estimates: PlacementSkillEstimatesMapSchema = Field(default_factory=PlacementSkillEstimatesMapSchema)
    recommended_start_node: str = "u1_l1"
    final_summary: str = ""


# ---------------------------------------------------------------------------
# Accent & Child Profile Guidance Helpers
# ---------------------------------------------------------------------------

def is_australian_accent(accent: str) -> bool:
    norm = (accent or "").strip().lower()
    return any(tok in norm for tok in ("aus", "aussie", "au-en", "en-au"))


def build_accent_guidance(accent: str) -> str:
    """Return explicit phonology guidance so the LLM never penalizes legitimate accents."""
    if is_australian_accent(accent):
        return (
            "ACCENT GUIDANCE — AUSTRALIAN ENGLISH (CRITICAL):\n"
            "- The child speaks with an Australian accent. DO NOT mark standard Australian English pronunciations as reading errors!\n"
            "- Non-rhotic /r/: post-vocalic /r/ is normally dropped (e.g., 'car' /kɑː/, 'park' /pɑːk/, 'shark' /ʃɑːk/, 'star', 'for', 'near', 'water', 'digger'). Count these as CORRECT.\n"
            "- TRAP-BATH split: words like 'bath', 'path', 'fast', 'grass', 'ask', 'laugh', 'past' naturally use broad /ɑː/ instead of American /æ/. Count as CORRECT.\n"
            "- Raised DRESS vowel: 'bed', 'red', 'wet', 'ten', 'Ben', 'pet' can sound slightly higher/closer to US /ɪ/. Do NOT misclassify as a short 'e' -> 'i' substitution unless the child clearly reads a different word.\n"
            "- Raised/fronted KIT vowel: 'fish', 'ship', 'big', 'dig', 'chip' may sound tense/bright. Count as CORRECT.\n"
            "- FACE diphthong: 'cake', 'cape', 'lake', 'wave', 'mate', 'made', 'gate', 'snake' naturally sound closer to /æɪ/. This IS the correct Magic-e long 'a' sound in Australian English.\n"
            "- GOAT diphthong: 'boat', 'home', 'go', 'rode', 'no' sound like /əʉ/. Count as CORRECT.\n"
            "- GOOSE fronting: 'pool', 'moon', 'zoo', 'bush' /ʊ/ variations are normal.\n"
            "- Prefer Australian-friendly spelling and natural vocabulary (mum, mate, chips, beach, reef, bush, kangaroo, wombat, koala, park, creek, footy, cricket, digger) when generating sentences."
        )
    norm = (accent or "").strip()
    if norm:
        return (
            f"ACCENT GUIDANCE: The child speaks with a {norm} accent. "
            "Distinguish natural accent/regional vowel or rhoticity differences from actual decoding errors, "
            "and note any accent-related adjustments in `accent_notes`."
        )
    return (
        "ACCENT GUIDANCE: Distinguish natural child speech development and regional accents "
        "from genuine phonics decoding errors."
    )


def build_child_context_description(profile: dict[str, Any]) -> str:
    name = str(profile.get("name") or "the child")
    age = profile.get("age_years")
    age_str = f"{float(age):g}-year-old" if age is not None else "young"
    pronouns = str(profile.get("pronouns") or "").strip().lower()
    if "he" in pronouns:
        role_noun = "boy"
    elif "she" in pronouns:
        role_noun = "girl"
    else:
        role_noun = "child"
    accent = str(profile.get("accent") or "").strip()
    accent_str = f" with a {accent} accent" if accent else ""
    interests = str(profile.get("interests") or "").strip()
    if not interests and is_australian_accent(accent) and role_noun == "boy":
        interests = DEFAULT_BOY_AU_INTERESTS
    interest_str = f" Interests: {interests}." if interests else ""
    return f"{name}, a {age_str} {role_noun}{accent_str}.{interest_str}"


def _pick_fallback_sentence(
    level: int,
    used_sentences: set[str],
    skill_focus: str | None = None,
) -> dict[str, Any]:
    lvl = max(1, min(6, int(level)))
    # Try target level first, preferring matching skill_focus
    candidates = list(FALLBACK_SENTENCE_BANK.get(lvl, []))
    if skill_focus:
        prioritized = [c for c in candidates if c["skill_focus"] == skill_focus]
        others = [c for c in candidates if c["skill_focus"] != skill_focus]
        candidates = prioritized + others

    for cand in candidates:
        if cand["sentence"].strip().lower() not in used_sentences:
            return cand

    # Expand to nearby levels if all exhausted
    for offset in (1, -1, 2, -2, 3, -3):
        adj = lvl + offset
        if adj in FALLBACK_SENTENCE_BANK:
            for cand in FALLBACK_SENTENCE_BANK[adj]:
                if cand["sentence"].strip().lower() not in used_sentences:
                    return cand

    return FALLBACK_SENTENCE_BANK[lvl][0]


def _default_skill_estimates(estimated_level: int) -> dict[str, dict[str, Any]]:
    lvl = max(1, min(6, int(estimated_level)))
    ch2_upcoming = {
        "i_e": {"mastery_score": 0.10, "scaffold_level": 3, "note": "Chapter 2 Magic-e unit."},
        "o_e": {"mastery_score": 0.10, "scaffold_level": 3, "note": "Chapter 2 Magic-e unit."},
        "ck_floss": {"mastery_score": 0.10, "scaffold_level": 3, "note": "Chapter 2 ending unit."},
        "wh_ng": {"mastery_score": 0.10, "scaffold_level": 3, "note": "Chapter 2 digraph unit."},
    }
    if lvl <= 1:
        return {
            "cvc_bd": {"mastery_score": 0.45, "scaffold_level": 3, "note": "Building CVC fluency."},
            "sh": {"mastery_score": 0.15, "scaffold_level": 3, "note": "Ready to introduce 'sh' soon."},
            "a_e": {"mastery_score": 0.10, "scaffold_level": 3, "note": "Will introduce after digraphs."},
            "ch": {"mastery_score": 0.10, "scaffold_level": 3, "note": "Upcoming unit."},
            "th": {"mastery_score": 0.10, "scaffold_level": 3, "note": "Upcoming unit."},
            **ch2_upcoming,
        }
    if lvl == 2:
        return {
            "cvc_bd": {"mastery_score": 0.65, "scaffold_level": 2, "note": "Developing steady CVC + b/d control."},
            "sh": {"mastery_score": 0.25, "scaffold_level": 3, "note": "Good starting point for digraph 'sh'."},
            "a_e": {"mastery_score": 0.15, "scaffold_level": 3, "note": "Upcoming unit."},
            "ch": {"mastery_score": 0.10, "scaffold_level": 3, "note": "Upcoming unit."},
            "th": {"mastery_score": 0.10, "scaffold_level": 3, "note": "Upcoming unit."},
            **ch2_upcoming,
        }
    if lvl == 3:
        return {
            "cvc_bd": {"mastery_score": 0.85, "scaffold_level": 1, "note": "Strong CVC decoding."},
            "sh": {"mastery_score": 0.55, "scaffold_level": 2, "note": "Solid start on digraph 'sh'."},
            "a_e": {"mastery_score": 0.25, "scaffold_level": 3, "note": "Ready to build Magic-e confidence."},
            "ch": {"mastery_score": 0.35, "scaffold_level": 3, "note": "Practice contrasting 'sh' and 'ch'."},
            "th": {"mastery_score": 0.20, "scaffold_level": 3, "note": "Will follow 'ch'."},
            **ch2_upcoming,
        }
    if lvl == 4:
        return {
            "cvc_bd": {"mastery_score": 0.90, "scaffold_level": 0, "note": "Fluent CVC reading."},
            "sh": {"mastery_score": 0.82, "scaffold_level": 1, "note": "Reads 'sh' reliably."},
            "a_e": {"mastery_score": 0.55, "scaffold_level": 2, "note": "Refining Magic-e (a_e) pattern."},
            "ch": {"mastery_score": 0.45, "scaffold_level": 2, "note": "Building 'ch' fluency."},
            "th": {"mastery_score": 0.25, "scaffold_level": 3, "note": "Next digraph unit."},
            "i_e": {"mastery_score": 0.25, "scaffold_level": 3, "note": "Ready for Magic-e 'i_e' next."},
            "o_e": {"mastery_score": 0.15, "scaffold_level": 3, "note": "Chapter 2 Magic-e unit."},
            "ck_floss": {"mastery_score": 0.15, "scaffold_level": 3, "note": "Chapter 2 ending unit."},
            "wh_ng": {"mastery_score": 0.10, "scaffold_level": 3, "note": "Chapter 2 digraph unit."},
        }
    return {
        "cvc_bd": {"mastery_score": 0.95, "scaffold_level": 0, "note": "Mastered CVC."},
        "sh": {"mastery_score": 0.90, "scaffold_level": 0, "note": "Mastered 'sh'."},
        "a_e": {"mastery_score": 0.82, "scaffold_level": 1, "note": "Comfortable with Magic-e."},
        "ch": {"mastery_score": 0.78, "scaffold_level": 1, "note": "Strong 'ch' decoding."},
        "th": {"mastery_score": 0.65, "scaffold_level": 2, "note": "Ready for 'th' and Chapter 2 stretch!"},
        "i_e": {"mastery_score": 0.45, "scaffold_level": 2, "note": "Ready for Chapter 2 Magic-e 'i_e'."},
        "o_e": {"mastery_score": 0.35, "scaffold_level": 3, "note": "Chapter 2 Magic-e 'o_e'/'u_e'."},
        "ck_floss": {"mastery_score": 0.30, "scaffold_level": 3, "note": "Chapter 2 ck & double endings."},
        "wh_ng": {"mastery_score": 0.25, "scaffold_level": 3, "note": "Chapter 2 wh & ng digraphs."},
    }


def _clean_sentence(raw: str) -> str:
    text = re.sub(r"\s+", " ", (raw or "").strip())
    return text


def _serialize_session(session: dict[str, Any], turns: list[dict[str, Any]]) -> dict[str, Any]:
    sentence = str(session.get("current_sentence") or "")
    skill_estimates = json.loads(session.get("skill_estimates_json") or "{}")
    if not skill_estimates and session.get("estimated_level"):
        skill_estimates = _default_skill_estimates(int(session["estimated_level"]))
    return {
        "session_id": session["session_id"],
        "child_id": session["child_id"],
        "status": session["status"],
        "current_level": int(session.get("current_level") or 2),
        "current_level_label": LEVEL_LABELS.get(int(session.get("current_level") or 2), {}).get("label", ""),
        "target_turns": int(session.get("target_turns") or DEFAULT_TARGET_TURNS),
        "completed_turns": int(session.get("completed_turns") or 0),
        "current_sentence": sentence,
        "current_sentence_tokens": build_sentence_tokens(sentence, scaffold_level=0) if sentence else [],
        "current_skill_focus": str(session.get("current_skill_focus") or ""),
        "current_rationale": str(session.get("current_rationale") or ""),
        "current_target_words": json.loads(session.get("current_target_words_json") or "[]"),
        "estimated_level": int(session["estimated_level"]) if session.get("estimated_level") is not None else None,
        "estimated_level_label": str(session.get("estimated_level_label") or ""),
        "recommended_start_node": str(session.get("recommended_start_node") or ""),
        "summary_text": str(session.get("summary_text") or ""),
        "skill_estimates": skill_estimates,
        "phonetic_notes": json.loads(session.get("phonetic_notes_json") or "[]"),
        "model_id": str(session.get("model_id") or ""),
        "created_at": session["created_at"],
        "updated_at": session["updated_at"],
        "completed_at": session.get("completed_at"),
        "turns": [
            {
                "id": int(t["id"]),
                "turn_index": int(t["turn_index"]),
                "sentence_text": t["sentence_text"],
                "level": int(t["level"]),
                "skill_focus": t["skill_focus"],
                "target_words": json.loads(t.get("target_words_json") or "[]"),
                "generation_rationale": t.get("generation_rationale") or "",
                "audio_clip_id": t.get("audio_clip_id"),
                "duration_ms": int(t.get("duration_ms") or 0),
                "parent_rating": t.get("parent_rating") or "",
                "parent_note": t.get("parent_note") or "",
                "transcript": t.get("transcript") or "",
                "accuracy": float(t["accuracy"]) if t.get("accuracy") is not None else None,
                "fluency": t.get("fluency") or "",
                "word_evaluations": json.loads(t.get("word_evaluations_json") or "[]"),
                "accent_notes": t.get("accent_notes") or "",
                "evaluation_summary": t.get("evaluation_summary") or "",
                "difficulty_decision": t.get("difficulty_decision") or "",
                "next_level": int(t["next_level"]) if t.get("next_level") is not None else None,
                "next_skill_focus": t.get("next_skill_focus") or "",
                "model_id": t.get("model_id") or "",
                "used_fallback": bool(t.get("used_fallback") or 0),
                "created_at": t["created_at"],
            }
            for t in turns
        ],
    }


def _call_gemini_opening_sentence(
    api_key: str,
    profile: dict[str, Any],
    start_level: int,
) -> tuple[dict[str, Any], str]:
    if PLACEMENT_MODEL.startswith("gemini-3.1"):
        raise RuntimeError(f"Forbidden model ID: {PLACEMENT_MODEL}")

    client = genai.Client(api_key=api_key)
    level_meta = LEVEL_LABELS.get(start_level, LEVEL_LABELS[2])
    prompt = (
        f"You are creating the opening sentence of a friendly, adaptive reading placement test for "
        f"{build_child_context_description(profile)}\n\n"
        f"{build_accent_guidance(str(profile.get('accent') or ''))}\n\n"
        f"TARGET LEVEL: {level_meta['label']} (focus: {level_meta['skill_focus']}).\n"
        "Generate ONE fun, natural, decodable sentence (6 to 9 words) that this child will enjoy reading aloud.\n"
        "Keep vocabulary concrete, playful, and age-appropriate. No quotation marks around the sentence."
    )
    response = client.models.generate_content(
        model=PLACEMENT_MODEL,
        contents=[prompt],
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=PlacementOpeningSentenceSchema,
            temperature=0.6,
            thinking_config=types.ThinkingConfig(thinking_level=PLACEMENT_THINKING_LEVEL),
        ),
    )
    parsed = json.loads(response.text or "{}")
    return parsed, PLACEMENT_MODEL


def _call_gemini_evaluate_and_generate(
    api_key: str,
    profile: dict[str, Any],
    session: dict[str, Any],
    history_turns: list[dict[str, Any]],
    current_sentence: str,
    current_level: int,
    current_skill_focus: str,
    parent_rating: str,
    parent_note: str,
    audio_bytes: bytes | None,
    audio_mime_type: str,
) -> tuple[dict[str, Any], str]:
    if PLACEMENT_MODEL.startswith("gemini-3.1"):
        raise RuntimeError(f"Forbidden model ID: {PLACEMENT_MODEL}")

    client = genai.Client(api_key=api_key)
    turn_number = int(session.get("completed_turns") or 0) + 1
    target_turns = int(session.get("target_turns") or DEFAULT_TARGET_TURNS)
    used_sentences = [t["sentence_text"] for t in history_turns] + [current_sentence]

    compact_history = [
        {
            "turn": int(t["turn_index"]) + 1,
            "level": int(t["level"]),
            "skill_focus": t["skill_focus"],
            "sentence": t["sentence_text"],
            "transcript": t.get("transcript") or "",
            "accuracy": t.get("accuracy"),
            "fluency": t.get("fluency") or "",
            "parent_rating": t.get("parent_rating") or "",
            "difficulty_decision": t.get("difficulty_decision") or "",
        }
        for t in history_turns
    ]

    prompt_text = (
        f"You are an expert, warm early-literacy reading assessor running an adaptive placement test for:\n"
        f"{build_child_context_description(profile)}\n\n"
        f"{build_accent_guidance(str(profile.get('accent') or ''))}\n\n"
        "READING LEVEL LADDER:\n"
        "- Level 1 (cvc_basic): Simple CVC words (van, dog, sun, mud, hill)\n"
        "- Level 2 (cvc_bd): CVC + tricky vowels & b/d discrimination (big, dig, bed, bad, bag)\n"
        "- Level 3 (sh/ch/th): Consonant digraphs sh, ch, th (fish, ship, shop, chip, path, bath)\n"
        "- Level 4 (a_e): Magic-e long vowels a_e / i_e / o_e (cake, wave, lake, bike, gate, mate)\n"
        "- Level 5 (blends_endings): Consonant blends & ck/ll/ng/nk (crab, frog, jump, rock, park)\n"
        "- Level 6 (beyond_ch1): Vowel teams, r-controlled vowels & multi-syllable words (koala, kangaroo, creek, tree)\n\n"
        f"CURRENT TURN: {turn_number} of ~{target_turns} (max {MAX_TURNS})\n"
        f"CURRENT SENTENCE (Level {current_level}, focus '{current_skill_focus}'): \"{current_sentence}\"\n"
        f"PARENT RATING HINT (optional): {parent_rating or 'none'}\n"
        f"PARENT NOTE (optional): {parent_note or 'none'}\n"
        f"PRIOR TURNS:\n{json.dumps(compact_history, indent=2)}\n\n"
        f"PREVIOUSLY USED SENTENCES (do NOT repeat):\n{json.dumps(used_sentences)}\n\n"
        "TASK:\n"
        "1) Evaluate the child's reading of the current sentence from the attached audio recording (if provided) and/or parent rating.\n"
        "2) Record exact `transcript`, `accuracy` (0.0-1.0), `fluency` ('fluent'|'steady'|'halting'|'struggled'), `word_evaluations`, "
        "and `accent_notes` explaining any accent features you rightly accepted as correct.\n"
        "3) Decide `difficulty_decision` ('harder'|'same'|'easier'|'finish') and `next_level` (1..6) to narrow down their true instructional level.\n"
        "4) Generate ONE brand-new, engaging `next_sentence` (5-10 words) calibrated to `next_level` and `next_skill_focus`, tailored to the child's age, accent, and interests.\n"
        "   - Put 2-5 key probe words in `next_target_words`.\n"
        "   - Explain in `generation_rationale` why this sentence refines our placement estimate.\n"
        f"5) Set `should_finish: true` ONLY if turn_number >= {target_turns} OR (turn_number >= {MIN_TURNS_FOR_EARLY_FINISH} and the boundary is completely clear).\n"
        "6) Always provide updated `estimated_level` (1..6), `estimated_level_label`, `skill_estimates` for cvc_bd/sh/a_e/ch/th, "
        f"and `recommended_start_node` (one of {list(ORDERED_NODE_IDS)}). Provide a warm `final_summary` when finishing."
    )

    contents: list[Any] = [prompt_text]
    if audio_bytes:
        contents.append(
            f"Child reading recording for sentence: \"{current_sentence}\""
        )
        contents.append(
            types.Part.from_bytes(
                data=audio_bytes,
                mime_type=audio_mime_type or "audio/webm",
            )
        )

    response = client.models.generate_content(
        model=PLACEMENT_MODEL,
        contents=contents,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=PlacementStepOutputSchema,
            temperature=0.35,
            thinking_config=types.ThinkingConfig(thinking_level=PLACEMENT_THINKING_LEVEL),
        ),
    )
    parsed = json.loads(response.text or "{}")
    return parsed, PLACEMENT_MODEL


def _fallback_evaluate_and_generate(
    profile: dict[str, Any],
    session: dict[str, Any],
    history_turns: list[dict[str, Any]],
    current_sentence: str,
    current_level: int,
    parent_rating: str,
    parent_note: str,
) -> dict[str, Any]:
    turn_number = int(session.get("completed_turns") or 0) + 1
    target_turns = int(session.get("target_turns") or DEFAULT_TARGET_TURNS)

    rating = (parent_rating or "").strip().lower()
    if rating == "got_it":
        accuracy = 0.92
        fluency = "fluent"
        next_level = min(6, current_level + 1)
        decision = "harder" if next_level > current_level else "same"
        summary = f"Read smoothly and accurately at Level {current_level}. Stepping up to test the next pattern!"
    elif rating == "tricky":
        accuracy = 0.42
        fluency = "struggled"
        next_level = max(1, current_level - 1)
        decision = "easier" if next_level < current_level else "same"
        summary = f"Found a few words tricky at Level {current_level}. Stepping back to find a comfortable sweet spot."
    else:
        accuracy = 0.72
        fluency = "steady"
        next_level = current_level
        decision = "same"
        summary = f"Steady effort at Level {current_level} with some support. Checking one more sentence at this boundary."

    if parent_note:
        summary = f"{summary} ({parent_note.strip()})"

    should_finish = turn_number >= target_turns
    if should_finish:
        decision = "finish"

    # Weighted average estimate from history + current turn
    acc_pairs = [(int(t["level"]), float(t["accuracy"])) for t in history_turns if t.get("accuracy") is not None]
    acc_pairs.append((current_level, accuracy))
    strong_levels = [lvl for lvl, acc in acc_pairs if acc >= 0.75]
    if strong_levels:
        estimated_level = max(1, min(6, max(strong_levels)))
    else:
        estimated_level = max(1, min(6, min(lvl for lvl, _ in acc_pairs)))

    used = {t["sentence_text"].strip().lower() for t in history_turns}
    used.add(current_sentence.strip().lower())
    next_spec = _pick_fallback_sentence(next_level, used)

    accent_notes = (
        "Australian English accent tolerance enabled (non-rhotic /r/, broad TRAP-BATH /ɑː/, raised DRESS/KIT, and FACE /æɪ/ accepted)."
        if is_australian_accent(str(profile.get("accent") or ""))
        else ""
    )

    child_name = str(profile.get("name") or "Reader")
    level_label = LEVEL_LABELS.get(estimated_level, LEVEL_LABELS[2])["label"]
    start_node = START_NODE_BY_LEVEL.get(estimated_level, "u1_l1")

    return {
        "transcript": "",
        "accuracy": round(accuracy, 3),
        "fluency": fluency,
        "word_evaluations": [],
        "accent_notes": accent_notes,
        "evaluation_summary": f"{summary} (Offline adaptive fallback — connect GEMINI_API_KEY for audio scoring.)",
        "difficulty_decision": decision,
        "next_level": next_level,
        "next_skill_focus": next_spec["skill_focus"],
        "next_sentence": next_spec["sentence"],
        "next_target_words": next_spec["target_words"],
        "generation_rationale": next_spec["rationale"],
        "should_finish": should_finish,
        "estimated_level": estimated_level,
        "estimated_level_label": level_label,
        "skill_estimates": _default_skill_estimates(estimated_level),
        "recommended_start_node": start_node,
        "final_summary": (
            f"{child_name} completed {turn_number} placement sentences and landed around {level_label}. "
            f"Recommended starting lesson: {NODE_BY_ID.get(start_node, {}).get('title', start_node)}."
        ),
    }


# ---------------------------------------------------------------------------
# Public API Operations
# ---------------------------------------------------------------------------

def get_placement_overview(child_id: str) -> dict[str, Any]:
    with store_session() as store:
        prof = store.get_profile(child_id)
        if not prof:
            raise KeyError(f"Unknown child_id: {child_id}")
        sessions = store.list_placement_sessions(child_id, limit=10)
        active = next((s for s in sessions if s["status"] == "active"), None)
        latest_completed = next((s for s in sessions if s["status"] == "completed"), None)
        active_payload = (
            _serialize_session(active, store.list_placement_turns(child_id, active["session_id"]))
            if active
            else None
        )
        completed_payload = (
            _serialize_session(
                latest_completed,
                store.list_placement_turns(child_id, latest_completed["session_id"]),
            )
            if latest_completed
            else None
        )
        return {
            "child_id": child_id,
            "placement_status": str(prof.get("placement_status") or "not_started"),
            "placement_level": str(prof.get("placement_level") or ""),
            "placement_summary": str(prof.get("placement_summary") or ""),
            "active_session": active_payload,
            "latest_completed_session": completed_payload,
            "levels": [
                {"level": lvl, **meta}
                for lvl, meta in sorted(LEVEL_LABELS.items())
            ],
        }


def start_placement(
    child_id: str,
    *,
    starting_hint: str = "some_reading",
    target_turns: int = DEFAULT_TARGET_TURNS,
    restart: bool = False,
) -> dict[str, Any]:
    with store_session() as store:
        prof = store.get_profile(child_id)
        if not prof:
            raise KeyError(f"Unknown child_id: {child_id}")

        existing_sessions = store.list_placement_sessions(child_id, limit=5)
        active = next((s for s in existing_sessions if s["status"] == "active"), None)
        if active and not restart:
            turns = store.list_placement_turns(child_id, active["session_id"])
            return _serialize_session(active, turns)
        if active and restart:
            store.update_placement_session(
                child_id,
                active["session_id"],
                {"status": "abandoned", "updated_at": utc_now_iso()},
            )

    start_level = OPENING_HINTS.get((starting_hint or "").strip().lower(), 2)
    clamped_turns = max(3, min(MAX_TURNS, int(target_turns or DEFAULT_TARGET_TURNS)))
    api_key = judge.load_gemini_api_key()
    model_used = "fallback"
    opening_sentence = ""
    opening_skill = LEVEL_LABELS[start_level]["skill_focus"]
    opening_words: list[str] = []
    opening_rationale = ""

    if api_key:
        try:
            parsed, model_used = _call_gemini_opening_sentence(api_key, prof, start_level)
            opening_sentence = _clean_sentence(str(parsed.get("sentence") or ""))
            opening_skill = str(parsed.get("skill_focus") or opening_skill).strip() or opening_skill
            opening_words = [str(w).strip().lower() for w in (parsed.get("target_words") or []) if str(w).strip()][:6]
            opening_rationale = str(parsed.get("rationale") or "").strip()
        except Exception as exc:  # noqa: BLE001
            logger.warning("Gemini opening sentence failed; using curated fallback: %s", exc)
            model_used = "fallback"

    if not opening_sentence:
        spec = _pick_fallback_sentence(start_level, set())
        opening_sentence = spec["sentence"]
        opening_skill = spec["skill_focus"]
        opening_words = list(spec["target_words"])
        opening_rationale = spec["rationale"]

    session_id = str(uuid.uuid4())
    now = utc_now_iso()
    row = {
        "session_id": session_id,
        "child_id": child_id,
        "status": "active",
        "current_level": start_level,
        "target_turns": clamped_turns,
        "completed_turns": 0,
        "current_sentence": opening_sentence,
        "current_skill_focus": opening_skill,
        "current_rationale": opening_rationale,
        "current_target_words_json": json.dumps(opening_words),
        "estimated_level": None,
        "estimated_level_label": "",
        "recommended_start_node": "",
        "summary_text": "",
        "skill_estimates_json": "{}",
        "phonetic_notes_json": "[]",
        "model_id": model_used,
        "created_at": now,
        "updated_at": now,
        "completed_at": None,
    }
    with store_session() as store:
        store.insert_placement_session(child_id, row)
        if str(prof.get("placement_status") or "not_started") != "completed":
            store.update_profile_metadata(child_id, {"placement_status": "in_progress"})
        created = store.get_placement_session(child_id, session_id)
        assert created is not None
        return _serialize_session(created, [])


def submit_placement_turn(
    child_id: str,
    session_id: str,
    *,
    audio_clip_id: str | None = None,
    audio_bytes: bytes | None = None,
    audio_mime_type: str = "audio/webm",
    duration_ms: int = 0,
    parent_rating: str = "",
    parent_note: str = "",
) -> dict[str, Any]:
    with store_session() as store:
        prof = store.get_profile(child_id)
        if not prof:
            raise KeyError(f"Unknown child_id: {child_id}")
        session = store.get_placement_session(child_id, session_id)
        if not session:
            raise KeyError(f"Unknown placement session_id: {session_id}")
        if session["status"] != "active":
            raise ValueError(f"Placement session is already {session['status']}")
        history = store.list_placement_turns(child_id, session_id)

        if audio_clip_id and audio_bytes is None:
            clip = store.get_audio_clip(child_id, audio_clip_id)
            if clip:
                audio_mime_type = str(clip.get("mime_type") or audio_mime_type)
                filename = os.path.basename(str(clip["file_path"]))
                audio_bytes = get_media_storage().read_bytes(f"clips/{child_id}/{filename}")

    current_sentence = str(session["current_sentence"])
    current_level = int(session.get("current_level") or 2)
    current_skill_focus = str(session.get("current_skill_focus") or "cvc_bd")
    turn_index = len(history)

    api_key = judge.load_gemini_api_key()
    used_fallback = False
    model_used = "fallback"
    result: dict[str, Any] | None = None

    if api_key:
        try:
            result, model_used = _call_gemini_evaluate_and_generate(
                api_key=api_key,
                profile=prof,
                session=session,
                history_turns=history,
                current_sentence=current_sentence,
                current_level=current_level,
                current_skill_focus=current_skill_focus,
                parent_rating=parent_rating,
                parent_note=parent_note,
                audio_bytes=audio_bytes,
                audio_mime_type=audio_mime_type,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("Gemini placement step failed; using adaptive fallback: %s", exc)
            result = None

    if result is None:
        used_fallback = True
        model_used = "fallback"
        result = _fallback_evaluate_and_generate(
            profile=prof,
            session=session,
            history_turns=history,
            current_sentence=current_sentence,
            current_level=current_level,
            parent_rating=parent_rating,
            parent_note=parent_note,
        )

    # Normalize & validate key fields
    accuracy = round(max(0.0, min(1.0, float(result.get("accuracy", 0.7)))), 3)
    fluency = str(result.get("fluency") or "steady").strip().lower()
    if fluency not in {"fluent", "steady", "halting", "struggled"}:
        fluency = "steady"
    next_level = max(1, min(6, int(result.get("next_level") or current_level)))
    estimated_level = max(1, min(6, int(result.get("estimated_level") or next_level)))
    target_turns = int(session.get("target_turns") or DEFAULT_TARGET_TURNS)
    should_finish = bool(result.get("should_finish")) or (turn_index + 1 >= MAX_TURNS)
    if turn_index + 1 >= target_turns and result.get("should_finish") is None:
        should_finish = True

    decision = str(result.get("difficulty_decision") or ("finish" if should_finish else "same")).strip().lower()
    if decision not in {"harder", "same", "easier", "finish"}:
        decision = "same"

    next_sentence = _clean_sentence(str(result.get("next_sentence") or ""))
    next_skill_focus = str(result.get("next_skill_focus") or LEVEL_LABELS[next_level]["skill_focus"]).strip()
    next_target_words = [
        str(w).strip().lower() for w in (result.get("next_target_words") or []) if str(w).strip()
    ][:6]
    gen_rationale = str(result.get("generation_rationale") or "").strip()

    if not should_finish and not next_sentence:
        used_set = {t["sentence_text"].strip().lower() for t in history}
        used_set.add(current_sentence.strip().lower())
        spec = _pick_fallback_sentence(next_level, used_set, next_skill_focus)
        next_sentence = spec["sentence"]
        next_skill_focus = spec["skill_focus"]
        next_target_words = list(spec["target_words"])
        gen_rationale = gen_rationale or spec["rationale"]

    start_node = str(result.get("recommended_start_node") or "").strip()
    if start_node not in NODE_BY_ID:
        start_node = START_NODE_BY_LEVEL.get(estimated_level, "u1_l1")

    est_label = str(result.get("estimated_level_label") or "").strip() or LEVEL_LABELS.get(estimated_level, LEVEL_LABELS[2])["label"]

    raw_skill_est = result.get("skill_estimates") or {}
    norm_skill_est: dict[str, dict[str, Any]] = {}
    defaults = _default_skill_estimates(estimated_level)
    for sid, init_mastery, init_scaffold in INITIAL_SKILLS:
        fallback_est = defaults.get(
            sid,
            {"mastery_score": init_mastery, "scaffold_level": init_scaffold, "note": "Upcoming unit."},
        )
        entry = raw_skill_est.get(sid) if isinstance(raw_skill_est, dict) else None
        if isinstance(entry, dict):
            norm_skill_est[sid] = {
                "mastery_score": round(max(0.0, min(1.0, float(entry.get("mastery_score", fallback_est["mastery_score"])))), 3),
                "scaffold_level": max(0, min(3, int(entry.get("scaffold_level", fallback_est["scaffold_level"])))),
                "note": str(entry.get("note") or fallback_est["note"]).strip(),
            }
        else:
            norm_skill_est[sid] = fallback_est

    word_evals = result.get("word_evaluations") or []
    accent_notes = str(result.get("accent_notes") or "").strip()
    eval_summary = str(result.get("evaluation_summary") or "").strip()
    final_summary = str(result.get("final_summary") or "").strip() or eval_summary

    now = utc_now_iso()
    with store_session() as store:
        turn_id = store.insert_placement_turn(
            child_id,
            {
                "session_id": session_id,
                "turn_index": turn_index,
                "sentence_text": current_sentence,
                "level": current_level,
                "skill_focus": current_skill_focus,
                "target_words_json": session.get("current_target_words_json") or "[]",
                "generation_rationale": session.get("current_rationale") or "",
                "audio_clip_id": audio_clip_id,
                "duration_ms": max(0, int(duration_ms or 0)),
                "parent_rating": parent_rating,
                "parent_note": parent_note,
                "transcript": str(result.get("transcript") or ""),
                "accuracy": accuracy,
                "fluency": fluency,
                "word_evaluations_json": json.dumps(word_evals),
                "accent_notes": accent_notes,
                "evaluation_summary": eval_summary,
                "difficulty_decision": decision,
                "next_level": next_level,
                "next_skill_focus": next_skill_focus,
                "model_id": model_used,
                "used_fallback": 1 if used_fallback else 0,
                "created_at": now,
            },
        )

        existing_notes = json.loads(session.get("phonetic_notes_json") or "[]")
        if accent_notes and accent_notes not in existing_notes:
            existing_notes.append(accent_notes)

        store.update_placement_session(
            child_id,
            session_id,
            {
                "current_level": next_level,
                "completed_turns": turn_index + 1,
                "current_sentence": next_sentence if not should_finish else current_sentence,
                "current_skill_focus": next_skill_focus,
                "current_rationale": gen_rationale,
                "current_target_words_json": json.dumps(next_target_words),
                "estimated_level": estimated_level,
                "estimated_level_label": est_label,
                "recommended_start_node": start_node,
                "summary_text": final_summary,
                "skill_estimates_json": json.dumps(norm_skill_est),
                "phonetic_notes_json": json.dumps(existing_notes[-10:]),
                "model_id": model_used,
                "updated_at": now,
            },
        )

        updated_session = store.get_placement_session(child_id, session_id)
        updated_turns = store.list_placement_turns(child_id, session_id)
        assert updated_session is not None
        serialized_session = _serialize_session(updated_session, updated_turns)
        latest_turn = next((t for t in serialized_session["turns"] if t["id"] == turn_id), serialized_session["turns"][-1])

        return {
            "session": serialized_session,
            "turn": latest_turn,
            "ready_to_finish": should_finish,
            "used_fallback": used_fallback,
        }


def complete_placement(
    child_id: str,
    session_id: str,
    *,
    apply_to_profile: bool = True,
) -> dict[str, Any]:
    now = utc_now_iso()
    with store_session() as store:
        prof = store.get_profile(child_id)
        if not prof:
            raise KeyError(f"Unknown child_id: {child_id}")
        session = store.get_placement_session(child_id, session_id)
        if not session:
            raise KeyError(f"Unknown placement session_id: {session_id}")
        turns = store.list_placement_turns(child_id, session_id)

        est_level = int(session["estimated_level"]) if session.get("estimated_level") is not None else int(session.get("current_level") or 2)
        est_label = str(session.get("estimated_level_label") or "") or LEVEL_LABELS.get(est_level, LEVEL_LABELS[2])["label"]
        start_node = str(session.get("recommended_start_node") or "")
        if start_node not in NODE_BY_ID:
            start_node = START_NODE_BY_LEVEL.get(est_level, "u1_l1")

        skill_estimates = json.loads(session.get("skill_estimates_json") or "{}")
        if not skill_estimates:
            skill_estimates = _default_skill_estimates(est_level)

        summary = str(session.get("summary_text") or "").strip()
        if not summary:
            summary = f"{prof['name']} placed at {est_label}. Starting at {NODE_BY_ID.get(start_node, {}).get('title', start_node)}."

        store.update_placement_session(
            child_id,
            session_id,
            {
                "status": "completed",
                "estimated_level": est_level,
                "estimated_level_label": est_label,
                "recommended_start_node": start_node,
                "summary_text": summary,
                "skill_estimates_json": json.dumps(skill_estimates),
                "updated_at": now,
                "completed_at": now,
            },
        )

        if apply_to_profile:
            for sid, est in skill_estimates.items():
                if not isinstance(est, dict):
                    continue
                if store.get_skill_state(child_id, sid) is not None:
                    store.update_skill_state(
                        child_id,
                        sid,
                        {
                            "mastery_score": round(max(0.0, min(1.0, float(est.get("mastery_score", 0.2)))), 4),
                            "scaffold_level": max(0, min(3, int(est.get("scaffold_level", 3)))),
                            "updated_at": now,
                        },
                    )

            # Gently unlock nodes up to recommended_start_node so child can jump right in or revisit earlier units
            start_idx = ORDERED_NODE_IDS.index(start_node) if start_node in ORDERED_NODE_IDS else 0
            for idx, nid in enumerate(ORDERED_NODE_IDS):
                if idx <= start_idx:
                    store.unlock_node_if_locked(child_id, nid)
                    node_meta = NODE_BY_ID.get(nid)
                    if node_meta and node_meta.get("book_id") and idx < start_idx:
                        store.unlock_book(child_id, str(node_meta["book_id"]), now)

            store.update_profile_metadata(
                child_id,
                {
                    "placement_status": "completed",
                    "placement_level": est_label,
                    "placement_summary": summary,
                },
            )

        updated_session = store.get_placement_session(child_id, session_id)
        updated_prof = store.get_profile(child_id)
        assert updated_session is not None and updated_prof is not None
        return {
            "ok": True,
            "session": _serialize_session(updated_session, turns),
            "profile": {
                "id": updated_prof["id"],
                "name": updated_prof["name"],
                "avatar_id": updated_prof["avatar_id"],
                "equipped_props": json.loads(updated_prof["equipped_props"] or "[]"),
                "stars": int(updated_prof["stars"]),
                "solo_stars": int(updated_prof.get("solo_stars") or 0),
                "age_years": updated_prof.get("age_years"),
                "accent": updated_prof.get("accent") or "",
                "pronouns": updated_prof.get("pronouns") or "",
                "interests": updated_prof.get("interests") or "",
                "placement_status": updated_prof.get("placement_status") or "completed",
                "placement_level": updated_prof.get("placement_level") or "",
                "placement_summary": updated_prof.get("placement_summary") or "",
            },
            "applied_start_node": start_node,
        }
