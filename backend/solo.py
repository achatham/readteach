"""Deterministic $0-LLM Solo Play playlist compiler, hub, and session runner."""

from __future__ import annotations

import json
import random
import sqlite3
import uuid
from pathlib import Path
from typing import Any

from backend import signals, srs
from backend.curriculum import (
    DANCE_STYLES,
    RAW_SWITCH_IT_CHAINS,
    WORD_DOORS_BY_NODE,
    _compute_single_edit,
    _enrich_tile_with_scaffold,
    _tile_dict_from_id,
    _word_tile_dicts,
    build_phonics_word,
    grapheme_skill_id,
    infer_word_skill_id,
    word_grapheme_tiles,
)
from backend.db import (
    DEFAULT_MEDIA_DIR,
    SRS_SIGHT_WORDS,
    get_media_dir,
    utc_now_iso,
)
from backend.storage import LocalMediaStorage, get_media_storage
from backend.store import DataStore, as_store, store_session

GAME_TYPES: tuple[str, ...] = ("vowel_pop", "sight_pop", "sound_builders")

GAME_META: dict[str, dict[str, Any]] = {
    "vowel_pop": {
        "game_type": "vowel_pop",
        "title": "Vowel Pop!",
        "subtitle": "Pop the vowel sound you hear",
        "item_count": 5,
        "prompt_audio_url": "/api/media/audio/prompts/solo_vowel_pop.mp3",
    },
    "sight_pop": {
        "game_type": "sight_pop",
        "title": "Treasure Words",
        "subtitle": "Open the hidden sight word chest",
        "item_count": 5,
        "prompt_audio_url": "/api/media/audio/prompts/solo_sight_pop.mp3",
    },
    "sound_builders": {
        "game_type": "sound_builders",
        "title": "Sound Builders",
        "subtitle": "Swap one sound & open word doors",
        "item_count": 5,
        "prompt_audio_url": "/api/media/audio/prompts/solo_builders.mp3",
    },
}

DEFAULT_AUDIO_LOCK_MS = 850
DEFAULT_ANTI_MASH_MS = 1200

_SIGHT_ANCHORS: tuple[str, ...] = ("a", "the", "is", "and", "big", "red", "pot", "mat")
_SIGHT_DEFAULT_LEECHES: tuple[str, ...] = (
    "blue", "one", "down", "find", "play", "me", "funny", "for", "go", "little", "come", "here",
)
_SIGHT_COLLISION_GROUPS: tuple[frozenset[str], ...] = (
    frozenset({"a", "the"}),
    frozenset({"me", "my"}),
    frozenset({"to", "two"}),
    frozenset({"no", "so", "go", "do"}),
    frozenset({"he", "we", "be", "me"}),
)

# (prefix, suffix, target_vowel, target_word, distractor_vowels, signal_key)
_VOWEL_SLOT_SPECS: tuple[tuple[str, str, str, str, tuple[str, ...], str], ...] = (
    ("b", "g", "i", "big", ("a", "o"), "short_vowel:i_a_swap"),
    ("b", "g", "a", "bag", ("i", "o"), "short_vowel:a"),
    ("b", "g", "o", "bog", ("a", "i"), "short_vowel:o"),
    ("b", "g", "u", "bug", ("a", "i"), "short_vowel:u"),
    ("s", "p", "i", "sip", ("a", "o"), "short_vowel:i_a_swap"),
    ("s", "p", "a", "sap", ("i", "o"), "short_vowel:a"),
    ("s", "p", "o", "sop", ("a", "i"), "short_vowel:o"),
    ("t", "p", "a", "tap", ("i", "o"), "short_vowel:a"),
    ("t", "p", "i", "tip", ("a", "o"), "short_vowel:i"),
    ("t", "p", "o", "top", ("a", "i"), "short_vowel:o"),
    ("h", "t", "a", "hat", ("o", "u"), "short_vowel:a"),
    ("h", "t", "o", "hot", ("a", "u"), "short_vowel:o"),
    ("h", "t", "u", "hut", ("a", "o"), "short_vowel:u"),
    ("c", "p", "a", "cap", ("o", "u"), "short_vowel:a"),
    ("c", "p", "o", "cop", ("a", "u"), "short_vowel:o"),
    ("c", "p", "u", "cup", ("a", "o"), "short_vowel:u"),
    ("d", "g", "i", "dig", ("o", "u"), "short_vowel:i"),
    ("d", "g", "o", "dog", ("i", "u"), "short_vowel:o"),
    ("ch", "p", "i", "chip", ("a", "o"), "short_vowel:i_a_swap"),
    ("ch", "p", "o", "chop", ("a", "i"), "short_vowel:o"),
)

# (target, distractors, signal_key)
_VOWEL_DOORS_TARGETS: tuple[tuple[str, tuple[str, str], str], ...] = (
    ("dish", ("dash", "did"), "short_vowel:i_a_swap"),
    ("dash", ("dish", "dad"), "short_vowel:i_a_swap"),
    ("bed", ("bad", "red"), "short_vowel:e"),
    ("red", ("rid", "bed"), "short_vowel:e"),
    ("fed", ("fat", "fit"), "short_vowel:e"),
    ("cap", ("cape", "cat"), "short_vs_long:a_e"),
    ("tap", ("tape", "top"), "short_vs_long:a_e"),
    ("mad", ("made", "mud"), "short_vs_long:a_e"),
    ("cape", ("cap", "tape"), "short_vs_long:a_e"),
    ("shop", ("ship", "sop"), "short_vowel:o"),
    ("top", ("tap", "tip"), "short_vowel:o"),
    ("bag", ("big", "bog"), "short_vowel:a"),
)

_VOWEL_DOORS_EASY: tuple[tuple[str, tuple[str, str], str], ...] = (
    ("ship", ("shop", "sip"), "short_vowel:i"),
    ("fish", ("wish", "fit"), "short_vowel:i"),
    ("cat", ("hat", "mat"), "short_vowel:a"),
    ("sun", ("fun", "run"), "short_vowel:u"),
    ("pot", ("pat", "hot"), "short_vowel:o"),
)

# (chain_id, words, extra_tiles, signal_key)
_BUILDER_CHAINS: tuple[tuple[str, tuple[str, str, str], tuple[str, ...], str], ...] = (
    ("solo_bdg_1", ("big", "dig", "dug"), ("b", "d", "g", "a"), "letter_discrim:b_d_g"),
    ("solo_bdg_2", ("bag", "big", "dig"), ("b", "d", "g", "o"), "letter_discrim:b_d_g"),
    ("solo_bdg_3", ("bad", "bed", "red"), ("b", "d", "g", "i"), "letter_discrim:b_d_g"),
    ("solo_coda_1", ("hop", "hot", "hat"), ("p", "t", "g", "i"), "coda_attention"),
    ("solo_coda_2", ("fish", "fit", "fat"), ("sh", "t", "n", "a"), "coda_attention"),
    ("solo_coda_3", ("cap", "cat", "hat"), ("p", "t", "b", "i"), "coda_attention"),
)

_BUILDER_DOORS_TARGETS: tuple[tuple[str, tuple[str, str], str], ...] = (
    ("big", ("dig", "bag"), "letter_discrim:b_d_g"),
    ("bed", ("bad", "red"), "letter_discrim:b_d_g"),
    ("bug", ("dug", "bag"), "letter_discrim:b_d_g"),
    ("dig", ("big", "dog"), "letter_discrim:b_d_g"),
    ("hop", ("hot", "hat"), "coda_attention"),
    ("cap", ("cat", "cup"), "coda_attention"),
    ("fish", ("fit", "dish"), "coda_attention"),
    ("chop", ("shop", "chip"), "digraph:ch"),
    ("chin", ("shin", "chip"), "digraph:ch"),
    ("chip", ("ship", "chop"), "digraph:ch"),
)

_BUILDER_DOORS_FINALE: tuple[tuple[str, tuple[str, str], str], ...] = (
    ("cat", ("hat", "mat"), "coda_attention"),
    ("dog", ("dig", "dug"), "letter_discrim:b_d_g"),
    ("red", ("fed", "bed"), "letter_discrim:b_d_g"),
    ("ship", ("shop", "sip"), "coda_attention"),
)


def _derive_curriculum_solo_pools() -> tuple[
    tuple[tuple[str, tuple[str, str], str], ...],
    tuple[tuple[str, tuple[str, str], str], ...],
    tuple[tuple[str, tuple[str, str, str], tuple[str, ...], str], ...],
]:
    """Automatically derive Solo Play Word Door and Switch-It drills for every skill in curriculum.py."""
    vowel_doors: list[tuple[str, tuple[str, str], str]] = list(_VOWEL_DOORS_TARGETS)
    seen_vowel: set[tuple[str, str]] = {(t.lower(), sig) for t, _, sig in vowel_doors}

    builder_doors: list[tuple[str, tuple[str, str], str]] = list(_BUILDER_DOORS_TARGETS)
    seen_builder: set[tuple[str, str]] = {(t.lower(), sig) for t, _, sig in builder_doors}

    for specs in WORD_DOORS_BY_NODE.values():
        for spec in specs:
            target = spec.target.lower()
            dists = tuple(w.lower() for w, _ in spec.distractors[:2])
            if len(dists) < 2:
                continue
            sig_key = signals.skill_id_to_primary_signal(spec.skill_id, target)
            entry = (target, (dists[0], dists[1]), sig_key)
            if sig_key.startswith(("short_vs_long:", "short_vowel:")):
                if (target, sig_key) not in seen_vowel:
                    seen_vowel.add((target, sig_key))
                    vowel_doors.append(entry)
            else:
                if (target, sig_key) not in seen_builder:
                    seen_builder.add((target, sig_key))
                    builder_doors.append(entry)

    builder_chains: list[tuple[str, tuple[str, str, str], tuple[str, ...], str]] = list(_BUILDER_CHAINS)
    seen_chains: set[tuple[str, str, str]] = {ch[1] for ch in builder_chains}

    for node_id, spec in RAW_SWITCH_IT_CHAINS.items():
        skill_id = str(spec.get("skill_id") or "cvc_bd")
        raw_words = [str(w).lower() for w in (spec.get("words") or [])]
        if len(raw_words) < 3:
            continue
        extras = tuple(str(t).lower() for t in (spec.get("extra_tiles") or [])[:4])
        for start in range(len(raw_words) - 2):
            tri = (raw_words[start], raw_words[start + 1], raw_words[start + 2])
            if tri in seen_chains:
                continue
            try:
                t0 = word_grapheme_tiles(tri[0])
                t1 = word_grapheme_tiles(tri[1])
                t2 = word_grapheme_tiles(tri[2])
                _compute_single_edit(t0, t1)
                _compute_single_edit(t1, t2)
            except ValueError:
                continue
            sig_key = signals.skill_id_to_primary_signal(skill_id, tri[-1])
            seen_chains.add(tri)
            builder_chains.append((f"solo_curr_{node_id}_{start}", tri, extras, sig_key))
            break

    return tuple(vowel_doors), tuple(builder_doors), tuple(builder_chains)


_ALL_VOWEL_DOORS_TARGETS, _ALL_BUILDER_DOORS_TARGETS, _ALL_BUILDER_CHAINS = (
    _derive_curriculum_solo_pools()
)


def available_word_audio_set() -> set[str]:
    """Return lowercase word stems whose MP3 exists under media/audio/words (local or GCS).

    In isolated tests where READTEACH_MEDIA_DIR has no audio/words directory or 0 MP3s,
    falls back gracefully to DEFAULT_MEDIA_DIR/audio/words (if present) or curated core words.
    """
    storage = get_media_storage()
    if not isinstance(storage, LocalMediaStorage):
        keys = storage.list_prefix("media/audio/words/")
        stems = {Path(k).stem.lower() for k in keys if k.lower().endswith(".mp3")}
        if stems:
            return stems
    else:
        words_dir = get_media_dir() / "audio" / "words"
        if words_dir.is_dir():
            stems = {p.stem.lower() for p in words_dir.glob("*.mp3") if p.is_file()}
            if stems:
                return stems

        default_words_dir = DEFAULT_MEDIA_DIR / "audio" / "words"
        if default_words_dir.is_dir():
            stems = {p.stem.lower() for p in default_words_dir.glob("*.mp3") if p.is_file()}
            if stems:
                return stems

    fallback: set[str] = set(_SIGHT_ANCHORS) | set(_SIGHT_DEFAULT_LEECHES) | SRS_SIGHT_WORDS
    for _, _, _, w, _, _ in _VOWEL_SLOT_SPECS:
        fallback.add(w)
    for t, (d1, d2), _ in (
        *_ALL_VOWEL_DOORS_TARGETS,
        *_VOWEL_DOORS_EASY,
        *_ALL_BUILDER_DOORS_TARGETS,
        *_BUILDER_DOORS_FINALE,
    ):
        fallback.update((t, d1, d2))
    for _, words, _, _ in _ALL_BUILDER_CHAINS:
        fallback.update(words)
    return fallback


def _word_audio_url(word: str) -> str:
    lower = word.lower()
    return f"/api/media/audio/words/{lower}.mp3"


def _load_skill_scaffolds(conn: DataStore | sqlite3.Connection, child_id: str) -> dict[str, int]:
    store = as_store(conn)
    rows = store.list_skill_states(child_id)
    return {str(r["skill_id"]): int(r["scaffold_level"]) for r in rows}


def _resolve_solo_scaffold(
    skill_scaffolds: dict[str, int],
    signal_key: str,
    words: tuple[str, ...] | list[str],
) -> int:
    sig_skill = signals.signal_to_skill_id(signal_key)
    if sig_skill and sig_skill != "cvc_bd" and sig_skill in skill_scaffolds:
        return int(skill_scaffolds[sig_skill])
    non_cvc_levels = [
        int(skill_scaffolds[sk])
        for w in words
        if (sk := infer_word_skill_id(w)) and sk != "cvc_bd" and sk in skill_scaffolds
    ]
    if non_cvc_levels:
        return max(non_cvc_levels)
    cvc_level = int(skill_scaffolds.get("cvc_bd", 0))
    if cvc_level > 0:
        return cvc_level
    inferred_levels = [
        int(skill_scaffolds[sk])
        for w in words
        if (sk := infer_word_skill_id(w)) and sk in skill_scaffolds
    ]
    if inferred_levels and max(inferred_levels) > 0:
        return max(inferred_levels)
    if skill_scaffolds:
        return max(int(v) for v in skill_scaffolds.values())
    return 3


def _build_solo_word_token(
    word: str,
    scaffold_level: int = 2,
    skill_scaffolds: dict[str, int] | None = None,
) -> dict[str, Any]:
    lower = word.strip().lower()
    if lower in SRS_SIGHT_WORDS:
        return {
            "word": word,
            "scaffold_level": 0,
            "audio_url": _word_audio_url(lower),
            "is_sight_word": True,
            "segments": [
                {
                    "text": word,
                    "grapheme_id": lower,
                    "kind": "sight",
                    "audio_url": _word_audio_url(lower),
                }
            ],
        }
    return build_phonics_word(
        word,
        scaffold_level=scaffold_level,
        skill_scaffolds=skill_scaffolds,
    )


def _build_word_choice_item(
    *,
    item_id: str,
    role: str,
    signal_key: str,
    variant: str,
    target_word: str,
    distractors: tuple[str, ...],
    scaffold_level: int = 2,
    skill_scaffolds: dict[str, int] | None = None,
    rng: random.Random,
) -> dict[str, Any]:
    choices = [
        {
            "word": target_word,
            "is_target": True,
            "audio_url": _word_audio_url(target_word),
            "word_token": _build_solo_word_token(
                target_word,
                scaffold_level=scaffold_level,
                skill_scaffolds=skill_scaffolds,
            ),
        },
        *[
            {
                "word": dw,
                "is_target": False,
                "audio_url": _word_audio_url(dw),
                "word_token": _build_solo_word_token(
                    dw,
                    scaffold_level=scaffold_level,
                    skill_scaffolds=skill_scaffolds,
                ),
            }
            for dw in distractors
        ],
    ]
    rng.shuffle(choices)
    return {
        "item_id": item_id,
        "kind": "word_choice",
        "variant": variant,
        "role": role,
        "signal_key": signal_key,
        "target_word": target_word,
        "target_audio_url": _word_audio_url(target_word),
        "choices": choices,
    }


def _build_vowel_slot_item(
    *,
    item_id: str,
    role: str,
    spec: tuple[str, str, str, str, tuple[str, ...], str],
    avail: set[str],
    skill_scaffolds: dict[str, int],
    rng: random.Random,
) -> dict[str, Any]:
    prefix, suffix, target_vowel, target_word, dist_vowels, sig_key = spec
    slot_scaffold = _resolve_solo_scaffold(skill_scaffolds, sig_key, (target_word,))
    options: list[dict[str, Any]] = [
        {
            "vowel": target_vowel,
            "formed_word": target_word,
            "formed_audio_url": _word_audio_url(target_word),
            "phoneme_audio_url": f"/api/media/audio/phonemes/{target_vowel}.mp3",
            "is_target": True,
        }
    ]
    for dv in dist_vowels:
        formed = f"{prefix}{dv}{suffix}".lower()
        if formed in avail:
            options.append({
                "vowel": dv,
                "formed_word": formed,
                "formed_audio_url": _word_audio_url(formed),
                "phoneme_audio_url": f"/api/media/audio/phonemes/{dv}.mp3",
                "is_target": False,
            })
    rng.shuffle(options)
    return {
        "item_id": item_id,
        "kind": "vowel_slot",
        "role": role,
        "signal_key": sig_key,
        "prefix": prefix,
        "suffix": suffix,
        "target_vowel": target_vowel,
        "target_word": target_word,
        "target_audio_url": _word_audio_url(target_word),
        "scaffold_level": slot_scaffold,
        "word_token": build_phonics_word(
            target_word,
            scaffold_level=slot_scaffold,
            skill_scaffolds=skill_scaffolds,
        ),
        "options": options,
    }


def _has_sight_collision(words: list[str]) -> bool:
    low = {w.lower() for w in words}
    return any(len(low & grp) >= 2 for grp in _SIGHT_COLLISION_GROUPS)


def _compile_sight_pop(
    conn: DataStore | sqlite3.Connection,
    child_id: str,
    avail: set[str],
    sig_rows: list[dict[str, Any]],
    round_idx: int,
    rng: random.Random,
) -> tuple[str, list[dict[str, Any]]]:
    store = as_store(conn)
    anchors = [w for w in _SIGHT_ANCHORS if w in avail]
    if len(anchors) < 3:
        anchors = sorted(avail)[:6]

    # Collect prioritized sight leeches from learner_signals + srs_cards + defaults
    leech_pool: list[tuple[str, str]] = []
    seen_words: set[str] = set()
    for s in sig_rows:
        sk = str(s["signal_key"])
        if sk.startswith("sight_leech:"):
            w = sk.split(":", 1)[1].lower()
            if w in avail and w not in seen_words and w not in anchors:
                leech_pool.append((w, sk))
                seen_words.add(w)

    card_rows = store.list_srs_cards(child_id, active_only=True, card_type="sight")
    card_rows.sort(
        key=lambda r: (-int(r.get("lapse_count") or 0), -float(r.get("difficulty") or 0.0), str(r.get("word") or ""))
    )
    for cr in card_rows:
        w = str(cr["word"]).strip().lower()
        if w in avail and w not in seen_words and w not in anchors:
            leech_pool.append((w, f"sight_leech:{w}"))
            seen_words.add(w)

    for dw in _SIGHT_DEFAULT_LEECHES:
        if dw in avail and dw not in seen_words and dw not in anchors:
            leech_pool.append((dw, f"sight_leech:{dw}"))
            seen_words.add(dw)

    if len(leech_pool) < 3:
        for w in sorted(avail):
            if w not in seen_words:
                leech_pool.append((w, f"sight_leech:{w}"))
                seen_words.add(w)
            if len(leech_pool) >= 5:
                break

    # Rotate window across top leeches on successive rounds while staying deterministic
    window_size = min(len(leech_pool), 6)
    offset = (round_idx * 2) % max(1, window_size)
    rotated = leech_pool[offset:window_size] + leech_pool[:offset]
    chosen_leeches = (rotated + leech_pool)[:3]

    def _pick_anchors_for(target: str, count: int = 2) -> tuple[str, ...]:
        picked: list[str] = []
        rot = (round_idx + len(target)) % max(1, len(anchors))
        ordered_anchors = anchors[rot:] + anchors[:rot]
        for a in ordered_anchors:
            if a == target or a in picked:
                continue
            if _has_sight_collision([target, *picked, a]):
                continue
            picked.append(a)
            if len(picked) >= count:
                break
        if len(picked) < count:
            for w in sorted(avail):
                if w != target and w not in picked and not _has_sight_collision([target, *picked, w]):
                    picked.append(w)
                    if len(picked) >= count:
                        break
        return tuple(picked)

    warmup_word = anchors[round_idx % len(anchors)]
    finale_word = anchors[(round_idx + 2) % len(anchors)]
    if finale_word == warmup_word and len(anchors) > 1:
        finale_word = anchors[(round_idx + 1) % len(anchors)]

    items: list[dict[str, Any]] = [
        _build_word_choice_item(
            item_id="solo_1",
            role="warmup",
            signal_key="sight_anchor",
            variant="sight_treasure",
            target_word=warmup_word,
            distractors=_pick_anchors_for(warmup_word, 2),
            scaffold_level=0,
            rng=rng,
        )
    ]
    for idx, (lw, lkey) in enumerate(chosen_leeches, start=2):
        items.append(
            _build_word_choice_item(
                item_id=f"solo_{idx}",
                role="target",
                signal_key=lkey,
                variant="sight_treasure",
                target_word=lw,
                distractors=_pick_anchors_for(lw, 2),
                scaffold_level=0,
                rng=rng,
            )
        )
    items.append(
        _build_word_choice_item(
            item_id="solo_5",
            role="finale",
            signal_key="sight_anchor",
            variant="sight_treasure",
            target_word=finale_word,
            distractors=_pick_anchors_for(finale_word, 2),
            scaffold_level=0,
            rng=rng,
        )
    )
    focus_signal = chosen_leeches[0][1] if chosen_leeches else "sight_leech:blue"
    return focus_signal, items


def _compile_vowel_pop(
    avail: set[str],
    sig_rows: list[dict[str, Any]],
    skill_scaffolds: dict[str, int],
    round_idx: int,
    rng: random.Random,
) -> tuple[str, list[dict[str, Any]]]:
    sig_priority = {
        str(s["signal_key"]): i
        for i, s in enumerate(sig_rows)
        if str(s["signal_key"]).startswith(("short_vowel:", "short_vs_long:"))
    }

    valid_slots = [
        sp
        for sp in _VOWEL_SLOT_SPECS
        if sp[3] in avail and all(f"{sp[0]}{dv}{sp[1]}" in avail for dv in sp[4])
    ]
    valid_doors = [
        sp for sp in _ALL_VOWEL_DOORS_TARGETS
        if sp[0] in avail and sp[1][0] in avail and sp[1][1] in avail
    ]
    valid_easy = [
        sp for sp in _VOWEL_DOORS_EASY
        if sp[0] in avail and sp[1][0] in avail and sp[1][1] in avail
    ]

    # Sort ZPD items by active signal priority
    valid_slots.sort(key=lambda sp: (sig_priority.get(sp[5], 99), sp[3]))
    valid_doors.sort(key=lambda sp: (sig_priority.get(sp[2], 99), sp[0]))

    # Fallback if an isolated test populated only a tiny word list
    if not valid_slots and avail:
        words = sorted(avail)
        w0 = words[0]
        valid_slots = [("b", "g", "i", w0, (), "short_vowel:i")]

    slot_1 = valid_slots[(round_idx) % len(valid_slots)]
    slot_2 = valid_slots[(round_idx + 1) % len(valid_slots)]
    if len(valid_slots) > 1 and slot_2[3] == slot_1[3]:
        slot_2 = valid_slots[(round_idx + 2) % len(valid_slots)]

    if valid_doors:
        door_zpd = valid_doors[round_idx % len(valid_doors)]
    elif valid_easy:
        door_zpd = valid_easy[0]
    else:
        w_pool = sorted(avail)
        t = w_pool[0]
        d1 = w_pool[1 % len(w_pool)]
        d2 = w_pool[2 % len(w_pool)]
        door_zpd = (t, (d1, d2), "short_vowel:a")

    if valid_easy:
        warmup = valid_easy[round_idx % len(valid_easy)]
        finale = valid_easy[(round_idx + 1) % len(valid_easy)]
    else:
        warmup = door_zpd
        finale = door_zpd

    items = [
        _build_word_choice_item(
            item_id="solo_1",
            role="warmup",
            signal_key=warmup[2],
            variant="vowel_doors",
            target_word=warmup[0],
            distractors=warmup[1],
            scaffold_level=_resolve_solo_scaffold(skill_scaffolds, warmup[2], (warmup[0], *warmup[1])),
            skill_scaffolds=skill_scaffolds,
            rng=rng,
        ),
        _build_vowel_slot_item(
            item_id="solo_2",
            role="target",
            spec=slot_1,
            avail=avail,
            skill_scaffolds=skill_scaffolds,
            rng=rng,
        ),
        _build_word_choice_item(
            item_id="solo_3",
            role="target",
            signal_key=door_zpd[2],
            variant="vowel_doors",
            target_word=door_zpd[0],
            distractors=door_zpd[1],
            scaffold_level=_resolve_solo_scaffold(skill_scaffolds, door_zpd[2], (door_zpd[0], *door_zpd[1])),
            skill_scaffolds=skill_scaffolds,
            rng=rng,
        ),
        _build_vowel_slot_item(
            item_id="solo_4",
            role="target",
            spec=slot_2,
            avail=avail,
            skill_scaffolds=skill_scaffolds,
            rng=rng,
        ),
        _build_word_choice_item(
            item_id="solo_5",
            role="finale",
            signal_key=finale[2],
            variant="vowel_doors",
            target_word=finale[0],
            distractors=finale[1],
            scaffold_level=_resolve_solo_scaffold(skill_scaffolds, finale[2], (finale[0], *finale[1])),
            skill_scaffolds=skill_scaffolds,
            rng=rng,
        ),
    ]
    focus_signal = slot_1[5] if sig_priority.get(slot_1[5], 99) <= sig_priority.get(door_zpd[2], 99) else door_zpd[2]
    return focus_signal, items


def _build_solo_switch_it_steps(
    chain_id: str,
    words: tuple[str, ...],
    extra_tiles: tuple[str, ...],
    signal_key: str,
    scaffold_level: int,
    skill_scaffolds: dict[str, int],
    rng: random.Random,
) -> list[dict[str, Any]]:
    steps: list[dict[str, Any]] = []
    all_chain_tds: list[dict[str, Any]] = []
    seen_global: set[str] = set()
    for w in words:
        for td in _word_tile_dicts(w):
            if td["text"] not in seen_global:
                all_chain_tds.append(td)
                seen_global.add(td["text"])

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

        for td in word_tiles:
            _add_tile(td)
        if idx + 1 < len(words):
            for td in _word_tile_dicts(words[idx + 1]):
                _add_tile(td)
        for ext_id in extra_tiles:
            if len(bank_order) >= 6:
                break
            _add_tile(_tile_dict_from_id(ext_id))
        for td in all_chain_tds:
            if len(bank_order) >= 6:
                break
            _add_tile(td)

        tile_bank = [bank_by_text[t] for t in bank_order]
        rng.shuffle(tile_bank)
        steps.append({
            "item_id": f"solo_{idx + 1}",
            "kind": "switch_it",
            "role": "warmup" if idx == 0 else "target",
            "signal_key": signal_key,
            "activity_type": "switch_it",
            "skill_id": word_skill or "cvc_bd",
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
            "tile_bank": tile_bank,
            "changed_index": changed_index,
        })
        prev_tiles = tiles
    return steps


def _compile_sound_builders(
    avail: set[str],
    sig_rows: list[dict[str, Any]],
    skill_scaffolds: dict[str, int],
    round_idx: int,
    rng: random.Random,
) -> tuple[str, list[dict[str, Any]]]:
    sig_priority = {
        str(s["signal_key"]): i
        for i, s in enumerate(sig_rows)
        if (
            str(s["signal_key"]) in {"letter_discrim:b_d_g", "coda_attention", "short_vowel:o"}
            or str(s["signal_key"]).startswith(("digraph:", "phonics:", "short_vs_long:"))
        )
    }

    valid_chains = [
        ch for ch in _ALL_BUILDER_CHAINS if all(w in avail for w in ch[1])
    ]
    valid_doors = [
        d for d in _ALL_BUILDER_DOORS_TARGETS
        if d[0] in avail and d[1][0] in avail and d[1][1] in avail
    ]
    valid_finale = [
        d for d in _BUILDER_DOORS_FINALE
        if d[0] in avail and d[1][0] in avail and d[1][1] in avail
    ]

    valid_chains.sort(key=lambda ch: (sig_priority.get(ch[3], 99), ch[0]))
    valid_doors.sort(key=lambda d: (sig_priority.get(d[2], 99), d[0]))

    if not valid_chains:
        w0 = sorted(avail)[0] if avail else "big"
        valid_chains = [("solo_fallback", (w0, w0, w0), ("b", "d", "g"), "letter_discrim:b_d_g")]

    chain = valid_chains[round_idx % len(valid_chains)]
    chain_scaffold = _resolve_solo_scaffold(skill_scaffolds, chain[3], chain[1])
    # Safety check: if chain fell back to identical words in degenerate test, avoid _compute_single_edit error
    if len(set(chain[1])) == 1:
        items_sw = [
            {
                "item_id": f"solo_{i + 1}",
                "kind": "switch_it",
                "role": "warmup" if i == 0 else "target",
                "signal_key": chain[3],
                "activity_type": "switch_it",
                "skill_id": "cvc_bd",
                "chain_id": chain[0],
                "step_index": i,
                "target_word": chain[1][0],
                "scaffold_level": chain_scaffold,
                "word_token": build_phonics_word(
                    chain[1][0],
                    scaffold_level=chain_scaffold,
                    skill_scaffolds=skill_scaffolds,
                ),
                "prompt_audio_url": "/api/media/audio/prompts/build_word.mp3",
                "target_audio_url": _word_audio_url(chain[1][0]),
                "target_graphemes": word_grapheme_tiles(chain[1][0]),
                "tile_bank": [
                    _enrich_tile_with_scaffold(
                        td,
                        word_skill_id=infer_word_skill_id(chain[1][0]),
                        fallback_scaffold=chain_scaffold,
                        skill_scaffolds=skill_scaffolds,
                    )
                    for td in _word_tile_dicts(chain[1][0])
                ],
                "changed_index": None,
            }
            for i in range(3)
        ]
    else:
        items_sw = _build_solo_switch_it_steps(
            chain_id=chain[0],
            words=chain[1],
            extra_tiles=chain[2],
            signal_key=chain[3],
            scaffold_level=chain_scaffold,
            skill_scaffolds=skill_scaffolds,
            rng=rng,
        )

    if valid_doors:
        door_zpd = valid_doors[round_idx % len(valid_doors)]
    elif valid_finale:
        door_zpd = valid_finale[0]
    else:
        w_pool = sorted(avail)
        door_zpd = (w_pool[0], (w_pool[1 % len(w_pool)], w_pool[2 % len(w_pool)]), "letter_discrim:b_d_g")

    finale = valid_finale[round_idx % len(valid_finale)] if valid_finale else door_zpd

    items: list[dict[str, Any]] = [
        *items_sw,
        _build_word_choice_item(
            item_id="solo_4",
            role="target",
            signal_key=door_zpd[2],
            variant="bdg_doors",
            target_word=door_zpd[0],
            distractors=door_zpd[1],
            scaffold_level=_resolve_solo_scaffold(skill_scaffolds, door_zpd[2], (door_zpd[0], *door_zpd[1])),
            skill_scaffolds=skill_scaffolds,
            rng=rng,
        ),
        _build_word_choice_item(
            item_id="solo_5",
            role="finale",
            signal_key=finale[2],
            variant="bdg_doors",
            target_word=finale[0],
            distractors=finale[1],
            scaffold_level=_resolve_solo_scaffold(skill_scaffolds, finale[2], (finale[0], *finale[1])),
            skill_scaffolds=skill_scaffolds,
            rng=rng,
        ),
    ]
    return chain[3], items


def _compile_playlist_items(
    conn: DataStore | sqlite3.Connection,
    child_id: str,
    game_type: str,
    *,
    round_idx: int = 0,
) -> tuple[str, list[dict[str, Any]]]:
    store = as_store(conn)
    avail = available_word_audio_set()
    sig_rows = signals.get_signals_summary(store, child_id, limit=30)
    skill_scaffolds = _load_skill_scaffolds(store, child_id)
    rng = random.Random(f"{child_id}:{game_type}:{round_idx}")

    if game_type == "sight_pop":
        return _compile_sight_pop(store, child_id, avail, sig_rows, round_idx, rng)
    if game_type == "vowel_pop":
        return _compile_vowel_pop(avail, sig_rows, skill_scaffolds, round_idx, rng)
    if game_type == "sound_builders":
        return _compile_sound_builders(avail, sig_rows, skill_scaffolds, round_idx, rng)
    raise ValueError(f"Unknown solo game_type: {game_type}")


def refresh_playlists_for_child(
    conn: DataStore | sqlite3.Connection,
    child_id: str,
    *,
    source_summary: str = "Deterministic adaptive refresh",
) -> list[dict[str, Any]]:
    """Deterministically recompile ready solo_playlists for all 3 game types ($0 LLM)."""
    store = as_store(conn)
    now = utc_now_iso()
    results: list[dict[str, Any]] = []

    for gtype in GAME_TYPES:
        round_cnt = store.count_non_abandoned_solo_sessions(child_id, gtype)
        focus_signal, items = _compile_playlist_items(store, child_id, gtype, round_idx=round_cnt)
        store.supersede_ready_solo_playlists(child_id, gtype, now)
        playlist_id = store.insert_solo_playlist(
            child_id,
            {
                "game_type": gtype,
                "focus_signal": focus_signal,
                "items_json": json.dumps(items),
                "source_summary": source_summary,
                "status": "ready",
                "created_at": now,
                "updated_at": now,
            },
        )
        results.append({
            "playlist_id": str(playlist_id),
            "game_type": gtype,
            "focus_signal": focus_signal,
            "item_count": len(items),
        })
    return results


def get_solo_hub(child_id: str) -> dict[str, Any]:
    """Return Solo Corner hub payload: solo_stars, buffered rewards, focus signals, and 3 games."""
    with store_session() as store:
        prof = store.get_profile(child_id)
        if not prof:
            raise KeyError(f"Unknown child_id: {child_id}")

        buffered_count = store.count_buffered_srs_rewards(child_id, ready_only=True)
        focus_signals = signals.get_signals_summary(store, child_id, limit=12)

    return {
        "child_id": child_id,
        "solo_stars": int(prof["solo_stars"]),
        "buffered_rewards_count": buffered_count,
        "focus_signals": focus_signals,
        "games": [dict(GAME_META[gt]) for gt in GAME_TYPES],
    }


def start_solo_session(child_id: str, game_type: str) -> dict[str, Any]:
    """Start a 5-item Confidence Sandwich solo mini-game session at $0 LLM cost."""
    gtype = (game_type or "").strip().lower()
    if gtype not in GAME_META:
        raise ValueError(f"Invalid game_type '{game_type}'; expected one of {GAME_TYPES}")

    now = utc_now_iso()
    with store_session() as store:
        prof = store.get_profile(child_id)
        if not prof:
            raise KeyError(f"Unknown child_id: {child_id}")

        pl_row = store.get_latest_ready_solo_playlist(child_id, gtype)
        if pl_row is None:
            refresh_playlists_for_child(store, child_id, source_summary="Initial solo playlist build")
            pl_row = store.get_latest_ready_solo_playlist(child_id, gtype)
        assert pl_row is not None

        items = json.loads(pl_row["items_json"] or "[]")
        skill_scaffolds = _load_skill_scaffolds(store, child_id)
        # Ensure items match current audio availability and lesson scaffold levels
        avail = available_word_audio_set()
        def _segments_match_scaffolds(word_token: dict[str, Any] | None) -> bool:
            if not word_token:
                return False
            for seg in word_token.get("segments") or []:
                if seg.get("kind") in ("digraph", "long_vowel_target", "silent_e"):
                    sk = grapheme_skill_id(str(seg.get("grapheme_id") or ""))
                    if sk is not None and sk in skill_scaffolds:
                        if seg.get("scaffold_level") != int(skill_scaffolds[sk]):
                            return False
            return True

        def _playlist_items_fresh(candidate_items: list[dict[str, Any]]) -> bool:
            if not candidate_items:
                return False
            chain_words_by_id: dict[str, list[str]] = {}
            for it in candidate_items:
                if it.get("kind") == "switch_it":
                    cid = str(it.get("chain_id") or "")
                    chain_words_by_id.setdefault(cid, []).append(str(it.get("target_word") or ""))
            for it in candidate_items:
                tword = str(it.get("target_word") or "").lower()
                if tword not in avail:
                    return False
                kind = it.get("kind")
                if kind == "word_choice":
                    choices = it.get("choices") or []
                    if it.get("variant") != "sight_treasure":
                        expected_scaffold = _resolve_solo_scaffold(
                            skill_scaffolds,
                            str(it.get("signal_key") or ""),
                            [str(c.get("word") or "") for c in choices],
                        )
                        if any(int((c.get("word_token") or {}).get("scaffold_level", -1)) != expected_scaffold for c in choices):
                            return False
                        if any(not _segments_match_scaffolds(c.get("word_token")) for c in choices):
                            return False
                elif kind == "vowel_slot":
                    if not _segments_match_scaffolds(it.get("word_token")):
                        return False
                elif kind == "switch_it":
                    cid = str(it.get("chain_id") or "")
                    expected_scaffold = _resolve_solo_scaffold(
                        skill_scaffolds,
                        str(it.get("signal_key") or ""),
                        chain_words_by_id.get(cid, [str(it.get("target_word") or "")]),
                    )
                    if int(it.get("scaffold_level", -1)) != expected_scaffold:
                        return False
                    if not _segments_match_scaffolds(it.get("word_token")):
                        return False
            return True

        items_valid = _playlist_items_fresh(items)
        if not items_valid:
            refresh_playlists_for_child(store, child_id, source_summary="Audio availability refresh")
            pl_row = store.get_latest_ready_solo_playlist(child_id, gtype)
            assert pl_row is not None
            items = json.loads(pl_row["items_json"] or "[]")

        session_id = f"solo_{gtype}_{uuid.uuid4().hex[:10]}"
        playlist_id = int(pl_row["id"])
        focus_signal = str(pl_row["focus_signal"] or "")
        store.insert_solo_session(
            child_id,
            {
                "session_id": session_id,
                "playlist_id": playlist_id,
                "game_type": gtype,
                "focus_signal": focus_signal,
                "items_json": json.dumps(items),
                "items_total": len(items),
                "items_completed": 0,
                "correct_count": 0,
                "hasty_count": 0,
                "abandoned": 0,
                "solo_stars_earned": 0,
                "reward_id": None,
                "status": "active",
                "started_at": now,
                "completed_at": None,
            },
        )

    return {
        "session_id": session_id,
        "playlist_id": str(playlist_id),
        "game_type": gtype,
        "focus_signal": focus_signal,
        "prompt_audio_url": GAME_META[gtype]["prompt_audio_url"],
        "audio_lock_ms": DEFAULT_AUDIO_LOCK_MS,
        "anti_mash_threshold_ms": DEFAULT_ANTI_MASH_MS,
        "items": items,
    }


def complete_solo_session(
    child_id: str,
    session_id: str,
    *,
    items_completed: int = 0,
    correct_count: int = 0,
    hasty_count: int = 0,
    abandoned: bool = False,
) -> dict[str, Any]:
    """Finish or abandon a solo session; award solo_star + instant scratch reward + refresh playlists."""
    now = utc_now_iso()
    needs_gen_id: str | None = None
    needs_refill = False

    with store_session() as store:
        prof = store.get_profile(child_id)
        if not prof:
            raise KeyError(f"Unknown child_id: {child_id}")

        sess = store.get_solo_session(child_id, session_id)
        if not sess:
            raise KeyError(f"Solo session '{session_id}' not found for '{child_id}'")

        cur_solo_stars = int(prof["solo_stars"])

        # Idempotent replay if already completed
        if str(sess["status"]) != "active":
            existing_reward = None
            if sess["reward_id"]:
                r_row = store.get_srs_reward(child_id, str(sess["reward_id"]))
                if r_row:
                    existing_reward = {
                        "reward_id": str(r_row["id"]),
                        "status": str(r_row["status"]),
                        "caption": str(r_row["caption"]),
                        "image_url": str(r_row["image_url"]),
                        "words": json.loads(r_row["words_json"] or "[]"),
                        "created_at": str(r_row["created_at"]),
                    }
            return {
                "ok": True,
                "solo_stars_earned": 0,
                "total_solo_stars": cur_solo_stars,
                "scratch_reward": existing_reward,
                "dance_style": DANCE_STYLES[cur_solo_stars % len(DANCE_STYLES)] if not sess["abandoned"] else None,
                "focus_updated": False,
            }

        if abandoned:
            store.update_solo_session(
                child_id,
                session_id,
                {
                    "status": "abandoned",
                    "abandoned": 1,
                    "items_completed": max(0, int(items_completed)),
                    "correct_count": max(0, int(correct_count)),
                    "hasty_count": max(0, int(hasty_count)),
                    "completed_at": now,
                },
            )
            return {
                "ok": True,
                "solo_stars_earned": 0,
                "total_solo_stars": cur_solo_stars,
                "scratch_reward": None,
                "dance_style": None,
                "focus_updated": False,
            }

        new_solo_stars = cur_solo_stars + 1
        store.set_profile_solo_stars(child_id, new_solo_stars)

        items = json.loads(sess["items_json"] or "[]")
        target_words = [str(it.get("target_word") or "").strip() for it in items if it.get("target_word")]
        claimed = srs.claim_buffered_reward_for_source(
            child_id,
            session_id=session_id,
            words=target_words,
            reward_source="solo_scratch",
            conn=store,
        )
        if claimed.pop("_needs_generation", False):
            needs_gen_id = claimed["reward_id"]
        needs_refill = bool(claimed.pop("_needs_refill", False))
        claimed.pop("buffered_remaining", None)

        store.update_solo_session(
            child_id,
            session_id,
            {
                "status": "completed",
                "abandoned": 0,
                "items_completed": max(0, int(items_completed)),
                "correct_count": max(0, int(correct_count)),
                "hasty_count": max(0, int(hasty_count)),
                "solo_stars_earned": 1,
                "reward_id": claimed["reward_id"],
                "completed_at": now,
            },
        )

        refresh_playlists_for_child(
            store,
            child_id,
            source_summary=f"Post solo {sess['game_type']} session",
        )

    res: dict[str, Any] = {
        "ok": True,
        "solo_stars_earned": 1,
        "total_solo_stars": new_solo_stars,
        "scratch_reward": claimed,
        "dance_style": DANCE_STYLES[new_solo_stars % len(DANCE_STYLES)],
        "focus_updated": True,
    }
    if needs_gen_id:
        res["_reward_needs_generation_id"] = needs_gen_id
    if needs_refill:
        res["_reward_needs_refill"] = True
    return res
