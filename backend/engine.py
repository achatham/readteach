"""Adaptive mastery engine, scaffold tracker, lesson builder, and deterministic rewards."""

from __future__ import annotations

import json
import random
import statistics
import uuid
from typing import Any

from backend import dynamic_content, reward_videos, signals, srs
from backend.curriculum import (
    BOOK_BY_ID,
    COMPANIONS,
    CONFUSION_TAG_LOOKUP,
    DANCE_STYLES,
    MINI_BOOKS,
    NODE_BY_ID,
    NODE_SILLY_IDS,
    NODES,
    PROPS,
    SILLY_BY_ID,
    SILLY_SENTENCES,
    STICKERS,
    VIDEOS,
    WORD_DOORS_BY_NODE,
    build_book_payload,
    build_silly_match_item,
    build_switch_it_chain,
    build_word_door_item,
)
from backend.db import INITIAL_SKILLS, ORDERED_NODE_IDS, utc_now_iso
from backend.store import as_store, store_session

# Deterministic 24-item rotation interleaving all 20 stickers and all 4 companion props
SOLO_REWARD_SCHEDULE: list[tuple[str, dict[str, str]]] = [
    ("sticker", STICKERS[0]),   # sticker_crown
    ("sticker", STICKERS[8]),   # sticker_mermaid
    ("prop", PROPS[0]),         # prop_tiara
    ("sticker", STICKERS[1]),   # sticker_wand
    ("sticker", STICKERS[9]),   # sticker_dragon
    ("sticker", STICKERS[2]),   # sticker_unicorn
    ("sticker", STICKERS[10]),  # sticker_narwhal
    ("prop", PROPS[1]),         # prop_wings
    ("sticker", STICKERS[3]),   # sticker_cupcake
    ("sticker", STICKERS[11]),  # sticker_kitty
    ("sticker", STICKERS[4]),   # sticker_rainbow
    ("sticker", STICKERS[12]),  # sticker_puppy
    ("prop", PROPS[2]),         # prop_glasses
    ("sticker", STICKERS[5]),   # sticker_puppet
    ("sticker", STICKERS[13]),  # sticker_balloon
    ("sticker", STICKERS[6]),   # sticker_butterfly
    ("sticker", STICKERS[14]),  # sticker_chest
    ("prop", PROPS[3]),         # prop_bowtie
    ("sticker", STICKERS[7]),   # sticker_castle_flag
    ("sticker", STICKERS[15]),  # sticker_teapot
    ("sticker", STICKERS[16]),  # sticker_book
    ("sticker", STICKERS[17]),  # sticker_owl
    ("sticker", STICKERS[18]),  # sticker_toadstool
    ("sticker", STICKERS[19]),  # sticker_ice_cream
]


def _median_rt_for_skill(conn, child_id: str, skill_id: str) -> int | None:
    store = as_store(conn)
    rows = store.list_trials(child_id, skill_id=skill_id, mode="together", has_rt_ms=True)
    values = [int(r["rt_ms"]) for r in rows if r["rt_ms"] is not None]
    if not values:
        return None
    return int(round(statistics.median(values)))


def get_skills_summary(conn, child_id: str) -> list[dict[str, Any]]:
    """Return ordered skill summary dicts for map and Parent Lab."""
    store = as_store(conn)
    rows = {r["skill_id"]: r for r in store.list_skill_states(child_id)}
    skills: list[dict[str, Any]] = []
    for skill_id, _, _ in INITIAL_SKILLS:
        r = rows.get(skill_id)
        if not r:
            continue
        skills.append({
            "skill_id": skill_id,
            "mastery_score": round(float(r["mastery_score"]), 4),
            "scaffold_level": int(r["scaffold_level"]),
            "streak": int(r["streak"]),
            "total_trials": int(r["total_trials"]),
            "correct_trials": int(r["correct_trials"]),
            "extra_rep_weight": round(float(r["extra_rep_weight"]), 3),
            "median_rt_ms": _median_rt_for_skill(store, child_id, skill_id),
        })
    return skills


def _get_reward_videos_payload(conn, child_id: str) -> list[dict[str, Any]]:
    store = as_store(conn)
    rows = store.list_reward_video_unlocks(child_id)
    unlocked_by_id = {str(r["video_id"]): r for r in rows}
    catalog = reward_videos.get_catalog_reward_videos(store, unlocked_ids=set(unlocked_by_id))
    items: list[dict[str, Any]] = []
    for vid in catalog:
        row = unlocked_by_id.get(vid["video_id"])
        if row:
            items.append({
                "video_id": vid["video_id"],
                "title": vid["title"],
                "subtitle": vid["subtitle"],
                "video_url": vid["video_url"],
                "poster_url": vid["poster_url"],
                "unlocked": True,
                "unlocked_at": str(row["unlocked_at"]),
                "node_id": str(row["node_id"]),
            })
        else:
            items.append({
                "video_id": vid["video_id"],
                "title": "Mystery Celebration Movie",
                "subtitle": "Finish a lesson to unlock!",
                "video_url": None,
                "poster_url": None,
                "unlocked": False,
                "unlocked_at": None,
                "node_id": None,
            })
    return items


def get_reward_videos(child_id: str) -> dict[str, Any]:
    """Return unlocked and locked celebratory reward videos for `child_id`."""
    with store_session() as store:
        prof = store.get_profile(child_id)
        if not prof:
            raise KeyError(f"Unknown child_id: {child_id}")
        items = _get_reward_videos_payload(store, child_id)
        pending_count = reward_videos.count_pending_reward_videos(store)
    unlocked_count = sum(1 for item in items if item["unlocked"])
    return {
        "reward_videos": items,
        "unlocked_count": unlocked_count,
        "total_count": len(items),
        "remaining_count": max(0, len(items) - unlocked_count),
        "generating_count": pending_count,
    }


def _claim_next_reward_video(
    conn,
    child_id: str,
    node_id: str,
    session_id: str,
    now: str,
) -> tuple[dict[str, Any] | None, bool]:
    """Select the next celebratory reward video with spacing and encore replays.

    - Always idempotent per `session_id` (if a video was already unlocked for `session_id`,
      return that same video).
    - Respects `reward_videos.REWARD_VIDEO_SPACING_LESSONS` so children do not get a movie
      on every single lesson.
    - When eligible to show a video:
      1. Prefers an unviewed ready video (recording it in `reward_video_unlocks`).
      2. If no unviewed ready videos exist, replays an older already-unlocked ready video
         (`is_replay=True`), rotating oldest-first through the unlocked library.
    - Returns `(reward_video_or_none, needs_refill)`.
    """
    store = as_store(conn)
    clean_sess = (session_id or "").strip()
    unlock_rows = store.list_reward_video_unlocks(child_id)
    unlocked_by_id = {str(r["video_id"]): r for r in unlock_rows}
    unlocked_ids = set(unlocked_by_id)
    catalog = reward_videos.get_catalog_reward_videos(store, unlocked_ids=unlocked_ids)
    unviewed_ready = [
        v
        for v in catalog
        if v["video_id"] not in unlocked_ids and reward_videos.reward_video_files_exist(v["video_id"])
    ]
    pending_cnt = reward_videos.count_pending_reward_videos(store)

    if clean_sess:
        already = store.get_reward_video_unlock_by_session(child_id, clean_sess)
        if already:
            meta = reward_videos.get_reward_video_meta(store, str(already["video_id"]))
            if not meta:
                return None, (len(unviewed_ready) + pending_cnt) <= reward_videos.REWARD_VIDEO_LOW_WATERMARK
            remaining = len(unviewed_ready)
            needs_refill = (remaining + pending_cnt) <= reward_videos.REWARD_VIDEO_LOW_WATERMARK
            return (
                {
                    **meta,
                    "unlocked": True,
                    "unlocked_at": str(already["unlocked_at"]),
                    "node_id": str(already["node_id"]),
                    "remaining_count": remaining,
                    "is_replay": False,
                },
                needs_refill,
            )

    spacing = max(1, int(reward_videos.REWARD_VIDEO_SPACING_LESSONS))
    recent_completed = store.list_recent_lesson_sessions(child_id, limit=200)
    completed_count = len(recent_completed)
    needs_refill = (len(unviewed_ready) + pending_cnt) <= reward_videos.REWARD_VIDEO_LOW_WATERMARK

    # Space out reward movies so they feel special (e.g. every 2nd completed lesson).
    # First lesson (completed_count <= 1) is always eligible.
    if completed_count > 1 and (completed_count % spacing) != 1:
        return None, needs_refill

    if unviewed_ready:
        next_vid = unviewed_ready[0]
        store.insert_reward_video_unlock(
            child_id,
            {
                "video_id": next_vid["video_id"],
                "node_id": node_id,
                "session_id": clean_sess,
                "unlocked_at": now,
            },
        )
        remaining = max(0, len(unviewed_ready) - 1)
        needs_refill = (remaining + pending_cnt) <= reward_videos.REWARD_VIDEO_LOW_WATERMARK
        return (
            {
                **next_vid,
                "unlocked": True,
                "unlocked_at": now,
                "node_id": node_id,
                "remaining_count": remaining,
                "is_replay": False,
            },
            needs_refill,
        )

    # Fallback: replay an older already-unlocked ready video, rotating oldest-first.
    replay_pool: list[dict[str, str]] = []
    seen_replay: set[str] = set()
    for row in unlock_rows:
        vid_id = str(row["video_id"])
        if vid_id in seen_replay:
            continue
        meta = reward_videos.get_reward_video_meta(store, vid_id)
        if meta and reward_videos.reward_video_files_exist(vid_id):
            replay_pool.append(meta)
            seen_replay.add(vid_id)

    if not replay_pool:
        return None, True

    slot_index = max(0, (completed_count - 1) // spacing)
    replay_vid = replay_pool[slot_index % len(replay_pool)]
    orig_row = unlocked_by_id.get(replay_vid["video_id"])
    return (
        {
            **replay_vid,
            "unlocked": True,
            "unlocked_at": str(orig_row["unlocked_at"]) if orig_row else now,
            "node_id": str(orig_row["node_id"]) if orig_row else node_id,
            "remaining_count": 0,
            "is_replay": True,
        },
        True,
    )


def get_map_payload(child_id: str) -> dict[str, Any]:
    """Assemble the World Map payload matching CONTRACT.md §5 plus solo_stars & resume_index."""
    with store_session() as store:
        prof = store.get_profile(child_id)
        if not prof:
            raise KeyError(f"Unknown child_id: {child_id}")

        prog_rows = {r["node_id"]: r for r in store.list_node_progress(child_id)}
        book_rows = {r["book_id"]: bool(r["unlocked"]) for r in store.list_book_unlocks(child_id)}
        reward_rows = store.list_rewards(child_id)

        nodes_payload = []
        for node in NODES:
            pr = prog_rows.get(node["node_id"])
            nodes_payload.append({
                "node_id": node["node_id"],
                "unit": node["unit"],
                "title": node["title"],
                "skill_id": node["skill_id"],
                "node_type": node["node_type"],
                "status": pr["status"] if pr else "locked",
                "stars": int(pr["stars"]) if pr else 0,
                "intro_video_url": node["intro_video_url"],
                "book_id": node["book_id"],
                "resume_index": int(pr.get("resume_index") or 0) if pr else 0,
            })

        status_by_node = {n["node_id"]: n["status"] for n in nodes_payload}
        videos_payload = [
            {
                "skill_id": v["skill_id"],
                "title": v["title"],
                "video_url": v["video_url"],
                "unlocked": status_by_node.get(v["first_node_id"]) in ("unlocked", "completed"),
            }
            for v in VIDEOS
        ]

        books_payload = [
            {
                "book_id": b["book_id"],
                "title": b["title"],
                "unit": b["unit"],
                "unlocked": book_rows.get(b["book_id"], False),
                "cover_url": f"/api/media/art/books/{b['book_id']}_p1.webp",
            }
            for b in MINI_BOOKS
        ]

        stickers_payload = [
            {
                "id": r["id"],
                "item_id": r["item_id"],
                "name": r["name"],
                "image_url": r["image_url"],
                "placed_x": r["placed_x"],
                "placed_y": r["placed_y"],
            }
            for r in reward_rows
            if r["reward_type"] == "sticker"
        ]

        seen_props: set[str] = set()
        props_payload = []
        for r in reward_rows:
            if r["reward_type"] == "prop" and r["item_id"] not in seen_props:
                seen_props.add(r["item_id"])
                props_payload.append({
                    "item_id": r["item_id"],
                    "name": r["name"],
                    "image_url": r["image_url"],
                })

        equipped_props = json.loads(prof["equipped_props"] or "[]")
        skills_payload = get_skills_summary(store, child_id)
        solo_stars = int(prof.get("solo_stars") or 0)
        reward_videos_payload = _get_reward_videos_payload(store, child_id)

        return {
            "profile": {
                "id": prof["id"],
                "name": prof["name"],
                "avatar_id": prof["avatar_id"],
                "equipped_props": equipped_props,
                "stars": int(prof["stars"]),
                "solo_stars": solo_stars,
                "age_years": prof.get("age_years"),
                "accent": prof.get("accent") or "",
                "pronouns": prof.get("pronouns") or "",
                "interests": prof.get("interests") or "",
                "placement_status": prof.get("placement_status") or "not_started",
                "placement_level": prof.get("placement_level") or "",
                "placement_summary": prof.get("placement_summary") or "",
            },
            "companions": COMPANIONS,
            "nodes": nodes_payload,
            "videos": videos_payload,
            "reward_videos": reward_videos_payload,
            "skills": skills_payload,
            "books": books_payload,
            "stickers": stickers_payload,
            "props": props_payload,
            "total_stars": int(prof["stars"]),
            "solo_stars": solo_stars,
        }


def _build_adaptive_lesson_items(
    node_id: str,
    node: dict[str, Any],
    skill_id: str,
    skill_rows: dict[str, Any],
    recommended_words: set[str],
    *,
    child_id: str = "",
    attempt_index: int = 0,
    last_switch_words: tuple[str, ...] = (),
    last_door_targets: set[str] | None = None,
    last_silly_ids: set[str] | None = None,
    recent_missed_doors: set[str] | None = None,
    recent_door_targets: set[str] | None = None,
    recent_silly_ids: set[str] | None = None,
) -> list[dict[str, Any]]:
    primary_skill = skill_rows[skill_id]
    scaffold_level = int(primary_skill["scaffold_level"])
    skill_scaffolds = {sid: int(r["scaffold_level"]) for sid, r in skill_rows.items()}
    extra_rep_weight = float(primary_skill["extra_rep_weight"])
    mastery_score = float(primary_skill["mastery_score"])

    last_doors = {w.lower() for w in (last_door_targets or set())}
    recent_doors = {w.lower() for w in (recent_door_targets or set())} | last_doors
    last_silly = set(last_silly_ids or set())
    recent_silly = set(recent_silly_ids or set()) | last_silly
    missed_doors = {w.lower() for w in (recent_missed_doors or set())}

    items: list[dict[str, Any]] = []
    # 1. Switch-It chain (3 items per lesson, rotating valid windows on replays)
    switch_items = build_switch_it_chain(
        node_id,
        scaffold_level=scaffold_level,
        max_steps=3,
        variation_index=attempt_index,
        avoid_words=last_switch_words if attempt_index > 0 else None,
        skill_scaffolds=skill_scaffolds,
    )
    items.extend(switch_items)
    switch_targets = {
        str(it.get("target_word") or "").lower()
        for it in switch_items
        if it.get("target_word")
    }

    # Budget total solo lesson strictly to 8-9 items (3 Switch-It + 3-4 Word Doors + 2 Silly Match)
    if extra_rep_weight >= 1.3 or mastery_score < 0.35:
        desired_total = 9
    else:
        desired_total = 8

    target_total = max(len(switch_items) + 3, desired_total)
    target_total = max(8, min(9, target_total))

    silly_budget = 2 if (target_total - len(switch_items)) >= 4 else 1
    door_budget = target_total - len(switch_items) - silly_budget

    # 2. Word Doors adapted by skill mastery, extra_rep_weight, LLM recommended_words,
    #    Switch-It deduplication, and cross-node recency history
    unit = node["unit"]
    node_doors = list(WORD_DOORS_BY_NODE[node_id])
    node_skill_doors = [d for d in node_doors if d.skill_id == skill_id]
    node_bd_doors = [d for d in node_doors if d.skill_id == "cvc_bd"]

    bd_state = skill_rows.get("cvc_bd")
    include_bd = bool(
        node_bd_doors
        and bd_state
        and door_budget >= 2
        and (float(bd_state["extra_rep_weight"]) > 1.15 or float(bd_state["mastery_score"]) < 0.75)
    )
    primary_door_count = door_budget - (1 if include_bd else 0)

    def _rec_rank(spec: Any) -> int:
        if not recommended_words:
            return 1
        return (
            0
            if (
                spec.target.lower() in recommended_words
                or any(w.lower() in recommended_words for w, _ in spec.distractors)
            )
            else 1
        )

    def _collect_unit_and_review_doors() -> tuple[list[Any], list[Any], list[Any]]:
        seen_targets: set[str] = set()
        dedup_node: list[Any] = []
        for spec in node_skill_doors:
            key = spec.target.lower()
            if key not in seen_targets:
                seen_targets.add(key)
                dedup_node.append(spec)

        dedup_sib: list[Any] = []
        for sib_id, sib_specs in WORD_DOORS_BY_NODE.items():
            if NODE_BY_ID[sib_id]["unit"] != unit or sib_id == node_id:
                continue
            for spec in sib_specs:
                key = spec.target.lower()
                if spec.skill_id == skill_id and key not in seen_targets:
                    seen_targets.add(key)
                    dedup_sib.append(spec)

        dedup_review: list[Any] = []
        for sib_id, sib_specs in WORD_DOORS_BY_NODE.items():
            if NODE_BY_ID[sib_id]["unit"] >= unit:
                continue
            for spec in sib_specs:
                key = spec.target.lower()
                if spec.skill_id != "cvc_bd" and key not in seen_targets:
                    seen_targets.add(key)
                    dedup_review.append(spec)
        return dedup_node, dedup_sib, dedup_review

    dedup_node_skill, dedup_sib_skill, dedup_review_doors = _collect_unit_and_review_doors()

    if attempt_index <= 0:
        # Prefer fresh node doors (not in Switch-It & not recently seen), then fresh sibling
        # doors, then fresh prior-unit review doors (at most 1), and only then allow repeats.
        selected_doors: list[Any] = []
        chosen_targets: set[str] = set()

        def _fill_from(pool: list[Any], *, max_add: int | None = None) -> None:
            added = 0
            ordered = sorted(pool, key=lambda d: _rec_rank(d))
            for spec in ordered:
                if len(selected_doors) >= primary_door_count:
                    break
                if max_add is not None and added >= max_add:
                    break
                key = spec.target.lower()
                if key not in chosen_targets:
                    selected_doors.append(spec)
                    chosen_targets.add(key)
                    added += 1

        fresh_node = [
            d for d in dedup_node_skill
            if d.target.lower() not in switch_targets and d.target.lower() not in recent_doors
        ]
        fresh_sib = [
            d for d in dedup_sib_skill
            if d.target.lower() not in switch_targets and d.target.lower() not in recent_doors
        ]
        fresh_review = [
            d for d in dedup_review_doors
            if d.target.lower() not in switch_targets and d.target.lower() not in recent_doors
        ]
        random.shuffle(fresh_review)

        _fill_from(fresh_node)
        _fill_from(fresh_sib)
        if len(selected_doors) < primary_door_count and fresh_review:
            _fill_from(fresh_review, max_add=1)
        # Fallback: non-Switch-It doors in current unit even if seen earlier
        _fill_from([d for d in dedup_node_skill if d.target.lower() not in switch_targets])
        _fill_from([d for d in dedup_sib_skill if d.target.lower() not in switch_targets])
        # Final fallback: any door in current unit
        _fill_from(dedup_node_skill)
        _fill_from(dedup_sib_skill)

        door_items = [
            build_word_door_item(spec, scaffold_level=scaffold_level, skill_scaffolds=skill_scaffolds)
            for spec in selected_doors
        ]
        if include_bd:
            bd_candidates = [
                d for d in node_bd_doors if d.target.lower() not in recent_doors and d.target.lower() not in switch_targets
            ]
            bd_spec = bd_candidates[0] if bd_candidates else node_bd_doors[0]
            door_items.append(
                build_word_door_item(
                    bd_spec,
                    scaffold_level=int(bd_state["scaffold_level"]),
                    skill_scaffolds=skill_scaffolds,
                )
            )
    else:
        seen_skill_targets: set[str] = set()
        dedup_node_skill: list[Any] = []
        for spec in node_skill_doors:
            key = spec.target.lower()
            if key not in seen_skill_targets:
                seen_skill_targets.add(key)
                dedup_node_skill.append(spec)

        dedup_sib_skill: list[Any] = []
        for sib_id, sib_specs in WORD_DOORS_BY_NODE.items():
            if NODE_BY_ID[sib_id]["unit"] != unit or sib_id == node_id:
                continue
            for spec in sib_specs:
                key = spec.target.lower()
                if spec.skill_id == skill_id and key not in seen_skill_targets:
                    seen_skill_targets.add(key)
                    dedup_sib_skill.append(spec)

        all_skill_pool = dedup_node_skill + dedup_sib_skill
        selected_doors = []
        chosen_targets: set[str] = set()

        # Keep at most 1 recently missed primary door for spaced reinforcement
        missed_matches = [d for d in all_skill_pool if d.target.lower() in missed_doors]
        if missed_matches and primary_door_count > 0:
            picked = missed_matches[(attempt_index - 1) % len(missed_matches)]
            selected_doors.append(picked)
            chosen_targets.add(picked.target.lower())

        tier1 = [
            d for d in dedup_node_skill
            if d.target.lower() not in recent_doors and d.target.lower() not in switch_targets and d.target.lower() not in chosen_targets
        ]
        tier2 = [
            d for d in dedup_sib_skill
            if d.target.lower() not in recent_doors and d.target.lower() not in switch_targets and d.target.lower() not in chosen_targets
        ]
        random.shuffle(tier1)
        random.shuffle(tier2)

        tier3 = [
            d for d in all_skill_pool
            if d.target.lower() not in switch_targets and d.target.lower() not in chosen_targets
        ]
        random.shuffle(tier3)
        if recommended_words:
            tier3.sort(key=lambda d: _rec_rank(d))

        tier4 = [d for d in all_skill_pool if d.target.lower() not in chosen_targets]
        random.shuffle(tier4)

        for pool in (tier1, tier2, tier3, tier4):
            for spec in pool:
                if len(selected_doors) >= primary_door_count:
                    break
                key = spec.target.lower()
                if key not in chosen_targets:
                    selected_doors.append(spec)
                    chosen_targets.add(key)
            if len(selected_doors) >= primary_door_count:
                break

        door_items = [
            build_word_door_item(spec, scaffold_level=scaffold_level, skill_scaffolds=skill_scaffolds)
            for spec in selected_doors
        ]

        if include_bd:
            seen_bd_targets: set[str] = set()
            unit_bd_doors: list[Any] = []
            for spec in node_bd_doors:
                key = spec.target.lower()
                if key not in seen_bd_targets:
                    seen_bd_targets.add(key)
                    unit_bd_doors.append(spec)
            for sib_id, sib_specs in WORD_DOORS_BY_NODE.items():
                if NODE_BY_ID[sib_id]["unit"] != unit or sib_id == node_id:
                    continue
                for spec in sib_specs:
                    key = spec.target.lower()
                    if spec.skill_id == "cvc_bd" and key not in seen_bd_targets:
                        seen_bd_targets.add(key)
                        unit_bd_doors.append(spec)
            if len(unit_bd_doors) < 2:
                for sib_id, sib_specs in WORD_DOORS_BY_NODE.items():
                    if NODE_BY_ID[sib_id]["unit"] > unit:
                        continue
                    for spec in sib_specs:
                        key = spec.target.lower()
                        if spec.skill_id == "cvc_bd" and key not in seen_bd_targets:
                            seen_bd_targets.add(key)
                            unit_bd_doors.append(spec)

            fresh_bd = [d for d in unit_bd_doors if d.target.lower() not in recent_doors and d.target.lower() not in switch_targets]
            if fresh_bd:
                random.shuffle(fresh_bd)
                bd_spec = fresh_bd[0]
            else:
                bd_spec = unit_bd_doors[attempt_index % len(unit_bd_doors)]
            door_items.append(
                build_word_door_item(
                    bd_spec,
                    scaffold_level=int(bd_state["scaffold_level"]),
                    skill_scaffolds=skill_scaffolds,
                )
            )

        random.shuffle(door_items)

    if child_id:
        dyn_doors = dynamic_content.pop_dynamic_word_doors(
            child_id,
            count=1,
            scaffold_level=scaffold_level,
            skill_scaffolds=skill_scaffolds,
        )
        if dyn_doors:
            if door_items:
                door_items[-1] = dyn_doors[0]
            else:
                door_items.extend(dyn_doors)

    items.extend(door_items)

    # 3. Silly Sentence match: avoid recently seen sentences across lessons, spiraling
    #    in fresh review sentences from earlier units when the current unit's 4 are exhausted.
    default_node_silly = list(NODE_SILLY_IDS[node_id])
    unit_silly_ids = [s["sentence_id"] for s in SILLY_SENTENCES if s["unit"] == unit]
    review_silly_ids = [s["sentence_id"] for s in SILLY_SENTENCES if s["unit"] < unit]

    if attempt_index <= 0:
        fresh_default = [sid for sid in default_node_silly if sid not in recent_silly]
        fresh_unit_rest = [
            sid for sid in unit_silly_ids
            if sid not in recent_silly and sid not in fresh_default
        ]
        fresh_review = [sid for sid in review_silly_ids if sid not in recent_silly]
        random.shuffle(fresh_review)

        silly_ids: list[str] = []
        for sid in fresh_default + fresh_unit_rest + fresh_review:
            if len(silly_ids) >= silly_budget:
                break
            if sid not in silly_ids:
                silly_ids.append(sid)
        # Fallback if even prior units were all seen recently
        if len(silly_ids) < silly_budget:
            fallback_pool = default_node_silly + [s for s in unit_silly_ids if s not in default_node_silly]
            for sid in fallback_pool:
                if len(silly_ids) >= silly_budget:
                    break
                if sid not in silly_ids:
                    silly_ids.append(sid)
    else:
        fresh_silly = [sid for sid in unit_silly_ids if sid not in recent_silly]
        fresh_review = [sid for sid in review_silly_ids if sid not in recent_silly]
        seen_silly = [sid for sid in unit_silly_ids if sid in recent_silly]
        random.shuffle(fresh_silly)
        random.shuffle(fresh_review)
        random.shuffle(seen_silly)
        silly_ids = (fresh_silly + fresh_review + seen_silly)[:silly_budget]

    dyn_silly = (
        dynamic_content.pop_dynamic_silly_items(
            child_id,
            count=min(1, silly_budget),
            scaffold_level=scaffold_level,
            skill_scaffolds=skill_scaffolds,
        )
        if child_id
        else []
    )
    items.extend(dyn_silly)
    remaining_silly = max(0, silly_budget - len(dyn_silly))

    for sid in silly_ids[:remaining_silly]:
        items.append(
            build_silly_match_item(
                sid,
                scaffold_level=scaffold_level,
                skill_scaffolds=skill_scaffolds,
            )
        )

    # Shuffle tile_bank and deal balanced, non-repeating target positions for choices
    def _place_target_at(choices: list[dict[str, Any]], target_idx: int) -> list[dict[str, Any]]:
        targets = [c for c in choices if c.get("is_target")]
        distractors = [c for c in choices if not c.get("is_target")]
        if len(targets) != 1 or not distractors:
            shuffled = list(choices)
            random.shuffle(shuffled)
            return shuffled
        random.shuffle(distractors)
        placed: list[dict[str, Any]] = []
        d_iter = iter(distractors)
        for i in range(len(choices)):
            if i == target_idx:
                placed.append(targets[0])
            else:
                placed.append(next(d_iter))
        return placed

    position_decks: dict[str, list[int]] = {}
    last_target_pos: dict[str, int] = {}

    for idx, item in enumerate(items, start=1):
        item["item_id"] = f"item_{idx}"
        act_type = item["activity_type"]
        if act_type == "switch_it":
            random.shuffle(item["tile_bank"])
        elif act_type in ("word_doors", "silly_match"):
            choices = item["choices"]
            n_choices = len(choices)
            if n_choices <= 1:
                continue
            deck = position_decks.get(act_type)
            if not deck or any(pos >= n_choices for pos in deck):
                deck = list(range(n_choices))
                random.shuffle(deck)
                prev_pos = last_target_pos.get(act_type)
                if prev_pos is not None and deck[0] == prev_pos and len(deck) > 1:
                    swap_i = random.randrange(1, len(deck))
                    deck[0], deck[swap_i] = deck[swap_i], deck[0]
                position_decks[act_type] = deck
            target_pos = deck.pop(0)
            last_target_pos[act_type] = target_pos
            item["choices"] = _place_target_at(choices, target_pos)

    return items


def start_lesson(child_id: str, node_id: str, *, resume: bool = True) -> dict[str, Any]:
    """Build or resume an adaptive 8-10 item Together lesson or Showtime book session."""
    if node_id not in NODE_BY_ID:
        raise KeyError(f"Unknown node_id: {node_id}")

    node = NODE_BY_ID[node_id]
    skill_id = node["skill_id"]

    with store_session() as store:
        prof = store.get_profile(child_id)
        if not prof:
            raise KeyError(f"Unknown child_id: {child_id}")

        prog = store.get_node_progress(child_id, node_id)
        if not prog:
            raise KeyError(f"Missing node_progress for {child_id}/{node_id}")
        if prog["status"] == "locked":
            raise PermissionError(f"Node {node_id} is locked for {child_id}")

        skill_rows = {r["skill_id"]: r for r in store.list_skill_states(child_id)}
        primary_skill = skill_rows[skill_id]
        scaffold_level = int(primary_skill["scaffold_level"])
        skill_scaffolds = {sid: int(r["scaffold_level"]) for sid, r in skill_rows.items()}

        latest_judgment = store.get_latest_llm_judgment(child_id)
        recommended_words: set[str] = set()
        if latest_judgment:
            try:
                rec_list = json.loads(latest_judgment["recommended_words_json"] or "[]")
                recommended_words = {str(w).lower() for w in rec_list}
            except json.JSONDecodeError:
                recommended_words = set()

        show_intro_video = bool(node["intro_video_url"] and int(prog["intro_watched"]) == 0)
        if show_intro_video:
            store.update_node_progress(child_id, node_id, {"intro_watched": 1})

        node_resume_idx = int(prog.get("resume_index") or 0)
        if not resume and node_resume_idx > 0:
            store.update_node_progress(child_id, node_id, {"resume_index": 0})
            node_resume_idx = 0

        latest_unfinished = store.get_latest_unfinished_lesson_session(child_id, node_id)

        items: list[dict[str, Any]] = []
        book_payload: dict[str, Any] | None = None
        resume_index = 0
        has_bookmark = False
        ready_to_claim_reward = False

        if node["node_type"] == "showtime":
            book_id = node["book_id"]
            b_row = store.get_book_unlock(child_id, book_id)
            book_payload = build_book_payload(
                book_id,
                scaffold_level=scaffold_level,
                unlocked=bool(b_row and b_row["unlocked"]),
                skill_scaffolds=skill_scaffolds,
            )
            items_total = len(book_payload["pages"])
            if prog["status"] != "completed" and _evaluate_showtime_mastery(store, child_id, book_id):
                ready_to_claim_reward = True
            if (
                resume
                and node_resume_idx > 0
                and latest_unfinished
                and int(latest_unfinished.get("resume_index") or 0) > 0
            ):
                sess_res = int(latest_unfinished["resume_index"])
                resume_index = max(0, min(items_total - 1, sess_res))
                has_bookmark = resume_index > 0
        else:
            reused_items: list[dict[str, Any]] | None = None
            if (
                resume
                and node_resume_idx > 0
                and latest_unfinished
                and int(latest_unfinished.get("resume_index") or 0) > 0
            ):
                try:
                    candidate = json.loads(latest_unfinished["items_json"] or "[]")
                    if (
                        isinstance(candidate, list)
                        and len(candidate) >= 1
                        and 0 < int(latest_unfinished["resume_index"]) < len(candidate)
                    ):
                        reused_items = candidate
                except (ValueError, TypeError):
                    reused_items = None

            if reused_items is not None:
                items = reused_items
                resume_index = int(latest_unfinished["resume_index"])
                has_bookmark = True
            else:
                prior_sessions = store.list_prior_lesson_sessions(child_id, node_id, limit=20)
                recent_sessions = store.list_recent_lesson_sessions(child_id, limit=4)

                attempt_index = len(prior_sessions)
                last_switch_words: tuple[str, ...] = ()
                last_door_targets: set[str] = set()
                last_silly_ids: set[str] = set()
                recent_missed_doors: set[str] = set()
                recent_door_targets: set[str] = set()
                recent_silly_ids: set[str] = set()

                for r_sess in recent_sessions:
                    try:
                        r_items = json.loads(r_sess["items_json"] or "[]")
                    except (ValueError, TypeError):
                        r_items = []
                    if isinstance(r_items, list):
                        for it in r_items:
                            if not isinstance(it, dict):
                                continue
                            at = it.get("activity_type")
                            if at == "word_doors" and it.get("target_word"):
                                recent_door_targets.add(str(it["target_word"]).lower())
                            elif at == "silly_match" and it.get("sentence_id"):
                                recent_silly_ids.add(str(it["sentence_id"]))

                if prior_sessions:
                    latest_prior = prior_sessions[0]
                    try:
                        prev_items = json.loads(latest_prior["items_json"] or "[]")
                    except (ValueError, TypeError):
                        prev_items = []
                    if isinstance(prev_items, list):
                        last_switch_words = tuple(
                            str(it.get("target_word") or "").lower()
                            for it in prev_items
                            if isinstance(it, dict) and it.get("activity_type") == "switch_it"
                        )
                        last_door_targets = {
                            str(it.get("target_word") or "").lower()
                            for it in prev_items
                            if isinstance(it, dict) and it.get("activity_type") == "word_doors"
                        }
                        last_silly_ids = {
                            str(it.get("sentence_id") or "")
                            for it in prev_items
                            if isinstance(it, dict) and it.get("activity_type") == "silly_match"
                        }

                    missed_rows = store.list_trials(
                        child_id,
                        session_id=str(latest_prior["session_id"]),
                        activity_type="word_doors",
                        correct=0,
                    )
                    recent_missed_doors = {
                        str(r["target_word"]).lower() for r in missed_rows if r.get("target_word")
                    }

                items = _build_adaptive_lesson_items(
                    node_id,
                    node,
                    skill_id,
                    skill_rows,
                    recommended_words,
                    child_id=child_id,
                    attempt_index=attempt_index,
                    last_switch_words=last_switch_words,
                    last_door_targets=last_door_targets,
                    last_silly_ids=last_silly_ids,
                    recent_missed_doors=recent_missed_doors,
                    recent_door_targets=recent_door_targets,
                    recent_silly_ids=recent_silly_ids,
                )
            items_total = len(items)

        session_id = str(uuid.uuid4())
        store.insert_lesson_session(
            child_id,
            {
                "session_id": session_id,
                "node_id": node_id,
                "skill_id": skill_id,
                "started_at": utc_now_iso(),
                "items_json": json.dumps(items),
                "status": "active",
                "resume_index": resume_index,
                "items_total": items_total,
            },
        )

        return {
            "session_id": session_id,
            "node_id": node_id,
            "node_type": node["node_type"],
            "skill_id": skill_id,
            "show_intro_video": show_intro_video,
            "intro_video_url": node["intro_video_url"],
            "scaffold_level": scaffold_level,
            "items": items,
            "book": book_payload,
            "resume_index": resume_index,
            "has_bookmark": has_bookmark,
            "items_total": items_total,
            "ready_to_claim_reward": ready_to_claim_reward,
        }


def record_trial(child_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Persist a single trial (mode='together'|'solo'), isolating solo trials from skill_state."""
    session_id = str(payload["session_id"])
    node_id = str(payload["node_id"])
    skill_id = str(payload["skill_id"])
    activity_type = str(payload["activity_type"])
    target_word = str(payload["target_word"])
    prompt_text = str(payload.get("prompt_text") or target_word)
    trial_scaffold = int(payload["scaffold_level"])
    response_json = payload.get("response_json") or {}
    correct = bool(payload["correct"])
    rt_ms = int(payload["rt_ms"]) if payload.get("rt_ms") is not None else None
    first_tap_ms = int(payload["first_tap_ms"]) if payload.get("first_tap_ms") is not None else None
    distractor_chosen = payload.get("distractor_chosen")
    audio_clip_id = payload.get("audio_clip_id")

    mode = str(payload.get("mode") or "together").strip().lower()
    if mode not in {"together", "solo"}:
        raise ValueError("mode must be 'together' or 'solo'")
    solo_game_type = str(payload.get("solo_game_type") or "").strip()
    signal_key = str(payload.get("signal_key") or "").strip()

    explicit_hasty = payload.get("hasty_tap")
    if explicit_hasty is None and isinstance(response_json, dict):
        explicit_hasty = response_json.get("hasty_tap")

    if mode == "solo":
        hasty_tap = bool(explicit_hasty) or (first_tap_ms is not None and first_tap_ms < 1200)
    else:
        hasty_tap = bool(explicit_hasty) or (first_tap_ms is not None and first_tap_ms < 1200 and not correct)

    assisted = bool(
        response_json.get("assisted") is True
        or response_json.get("hint_used") is True
        or int(response_json.get("attempts", 1)) > 1
    )

    confusion_tag: str | None = response_json.get("confusion_tag")
    if not correct and distractor_chosen and not confusion_tag:
        if activity_type == "silly_match" or target_word.startswith("s_u"):
            target_scene = SILLY_BY_ID.get(target_word, {}).get("scene_id", target_word)
            short_target = target_scene.split("_", 2)[-1] if target_scene.startswith("silly_u") else target_scene
            dist_s = str(distractor_chosen).strip().lower()
            short_dist = dist_s.split("_", 2)[-1] if dist_s.startswith("silly_u") else dist_s
            confusion_tag = f"{short_target}->{short_dist}"
        else:
            confusion_tag = CONFUSION_TAG_LOOKUP.get(
                (target_word.strip().lower(), str(distractor_chosen).strip().lower()),
                f"{target_word.strip().lower()}->{str(distractor_chosen).strip().lower()}",
            )

    now = utc_now_iso()
    with store_session() as store:
        prof = store.get_profile(child_id)
        if not prof:
            raise KeyError(f"Unknown child_id: {child_id}")

        skill_row = store.get_skill_state(child_id, skill_id)
        if mode == "together" and not skill_row:
            raise KeyError(f"Unknown skill_id: {skill_id} for {child_id}")

        trial_id = store.insert_trial(
            child_id,
            {
                "session_id": session_id,
                "node_id": node_id,
                "skill_id": skill_id,
                "activity_type": activity_type,
                "target_word": target_word,
                "prompt_text": prompt_text,
                "scaffold_level": trial_scaffold,
                "response_json": json.dumps(response_json),
                "correct": 1 if correct else 0,
                "rt_ms": rt_ms,
                "first_tap_ms": first_tap_ms,
                "hasty_tap": 1 if hasty_tap else 0,
                "distractor_chosen": distractor_chosen,
                "confusion_tag": confusion_tag,
                "audio_clip_id": audio_clip_id,
                "mode": mode,
                "solo_game_type": solo_game_type,
                "signal_key": signal_key,
                "created_at": now,
            },
        )

        if mode == "solo":
            sig_state = signals.record_solo_trial_signal(
                store,
                child_id,
                signal_key=signal_key,
                target_word=target_word,
                correct=correct,
                hasty_tap=hasty_tap,
                solo_game_type=solo_game_type,
                now_iso=now,
            )
            unchanged_skill = (
                {
                    "skill_id": skill_id,
                    "mastery_score": float(skill_row["mastery_score"]),
                    "scaffold_level": int(skill_row["scaffold_level"]),
                    "streak": int(skill_row["streak"]),
                }
                if skill_row
                else {
                    "skill_id": skill_id,
                    "mastery_score": 0.0,
                    "scaffold_level": trial_scaffold,
                    "streak": 0,
                }
            )
            return {
                "trial_id": trial_id,
                "skill_state": unchanged_skill,
                "scaffold_changed": None,
                "queue_retry": not correct,
                "hasty_tap": hasty_tap,
                "hasty_audio_url": "/api/media/audio/prompts/hasty_slow.mp3",
                "signal_state": sig_state,
            }

        assert skill_row is not None
        old_scaffold = int(skill_row["scaffold_level"])
        new_scaffold = old_scaffold
        streak = int(skill_row["streak"])
        mastery = float(skill_row["mastery_score"])
        total_trials = int(skill_row["total_trials"]) + 1
        correct_trials = int(skill_row["correct_trials"]) + (1 if correct else 0)
        scaffold_changed: str | None = None

        if correct:
            fast_unassisted = (
                not assisted
                and rt_ms is not None
                and rt_ms <= 6000
                and trial_scaffold == old_scaffold
            )
            session_fades = store.get_session_scaffold_fade(child_id, session_id, skill_id)

            if fast_unassisted:
                mastery = min(1.0, round(mastery + 0.04, 4))
                if session_fades >= 1:
                    # Cap scaffold drop to at most 1 step per session/lesson
                    streak = 0
                else:
                    streak += 1
                    if streak >= 3 and old_scaffold > 0:
                        new_scaffold = old_scaffold - 1
                        streak = 0
                        scaffold_changed = f"S{old_scaffold}->S{new_scaffold}"
                        store.increment_session_scaffold_fade(child_id, session_id, skill_id)
            else:
                streak = 0
                mastery = min(1.0, round(mastery + 0.02, 4))

            queue_retry = False
        else:
            streak = 0
            mastery = max(0.05, round(mastery - 0.01, 4))
            session_misses = store.count_trials(
                child_id,
                session_id=session_id,
                skill_id=skill_id,
                mode="together",
                correct=0,
            )
            if session_misses >= 2 and session_misses % 2 == 0 and old_scaffold < 3:
                new_scaffold = old_scaffold + 1
                scaffold_changed = f"S{old_scaffold}->S{new_scaffold}"
            queue_retry = True

        if not correct or hasty_tap:
            signals.record_together_trial_signal(
                store,
                child_id,
                target_word=target_word,
                distractor_chosen=distractor_chosen,
                confusion_tag=confusion_tag,
                hasty_tap=hasty_tap,
                skill_id=skill_id,
                now_iso=now,
            )

        store.update_skill_state(
            child_id,
            skill_id,
            {
                "mastery_score": mastery,
                "scaffold_level": new_scaffold,
                "streak": streak,
                "total_trials": total_trials,
                "correct_trials": correct_trials,
                "updated_at": now,
            },
        )

        return {
            "trial_id": trial_id,
            "skill_state": {
                "skill_id": skill_id,
                "mastery_score": mastery,
                "scaffold_level": new_scaffold,
                "streak": streak,
            },
            "scaffold_changed": scaffold_changed,
            "queue_retry": queue_retry,
            "hasty_tap": hasty_tap,
            "hasty_audio_url": "/api/media/audio/prompts/hasty_slow.mp3",
        }


def _evaluate_solo_mastery(
    sess_trials: list[Any],
    items_completed: int | None,
    items_total: int | None,
) -> bool:
    """Evaluate mastery for a solo-type lesson session: >=75% first-try OR >=80% total (with >=80% completion if items_total > 0)."""
    total = len(sess_trials)
    correct_total = sum(1 for r in sess_trials if int(r["correct"]) == 1)

    groups: list[list[tuple[bool, bool]]] = []
    groups_by_id: dict[str, int] = {}
    current_key: str | None = None
    last_was_correct = True

    for row in sess_trials:
        try:
            resp = json.loads(row["response_json"] or "{}")
            if not isinstance(resp, dict):
                resp = {}
        except (ValueError, TypeError):
            resp = {}

        is_correct = int(row["correct"]) == 1
        attempts = int(resp.get("attempts", 1) or 1)
        assisted = bool(resp.get("assisted") is True or resp.get("hint_used") is True)
        first_try_ok = is_correct and attempts <= 1 and not assisted

        raw_item_id = str(resp.get("item_id") or "").strip()
        if raw_item_id:
            item_key = f"id:{raw_item_id.removesuffix('_retry')}"
            if item_key not in groups_by_id:
                groups_by_id[item_key] = len(groups)
                groups.append([])
            groups[groups_by_id[item_key]].append((is_correct, first_try_ok))
            current_key = item_key
        else:
            fallback_key = f"{row['activity_type']}:{row['target_word']}"
            if fallback_key != current_key or last_was_correct:
                groups.append([])
                current_key = fallback_key
            groups[-1].append((is_correct, first_try_ok))
        last_was_correct = is_correct

    unique_items = len(groups)
    first_try_correct = sum(1 for g in groups if g and g[0][1])
    unique_solved = sum(1 for g in groups if any(ok for ok, _ in g))

    if items_total is not None and items_total > 0:
        completed_cnt = items_completed if items_completed is not None else unique_solved
        if (completed_cnt / items_total) < 0.80:
            return False

    if unique_items > 0 and (first_try_correct / unique_items) >= 0.75:
        return True
    if total > 0 and (correct_total / total) >= 0.80:
        return True
    return False


def _evaluate_showtime_mastery(conn, child_id: str, book_id: str) -> bool:
    """Evaluate Showtime mastery: all 5 distinct non-skipped pages graded, <=1 tricky, >=60% got_it/auto."""
    store = as_store(conn)
    total_book_pages = len(BOOK_BY_ID[book_id]["pages"])
    rows = store.list_showtime_pages(child_id, book_id=book_id, order_desc=False)

    latest_by_page: dict[int, str] = {}
    for r in rows:
        if int(r.get("skipped") or 0) == 1:
            continue
        latest_by_page[int(r["page_num"])] = str(r["adult_rating"])

    total_graded = len(latest_by_page)
    if total_graded < total_book_pages or total_graded == 0:
        return False

    tricky_count = sum(1 for rating in latest_by_page.values() if rating == "tricky")
    passing_count = sum(1 for rating in latest_by_page.values() if rating in {"got_it", "auto"})
    return tricky_count <= 1 and (passing_count / total_graded) >= 0.60


def complete_lesson(
    child_id: str,
    node_id: str,
    session_id: str | None = None,
    *,
    completion_mode: str = "auto",
    resume_index: int = 0,
    items_completed: int | None = None,
    items_total: int | None = None,
    parent_note: str = "",
) -> dict[str, Any]:
    """Complete a lesson/Showtime with mastery gating or effort_reward celebration without advancing."""
    if node_id not in NODE_BY_ID:
        raise KeyError(f"Unknown node_id: {node_id}")
    mode = (completion_mode or "auto").strip().lower()
    if mode not in {"auto", "effort_reward", "mastered"}:
        raise ValueError("completion_mode must be 'auto', 'effort_reward', or 'mastered'")

    node = NODE_BY_ID[node_id]
    now = utc_now_iso()
    clean_resume = max(0, int(resume_index or 0))
    needs_gen_id: str | None = None
    needs_refill = False

    with store_session() as store:
        prof = store.get_profile(child_id)
        if not prof:
            raise KeyError(f"Unknown child_id: {child_id}")

        prog = store.get_node_progress(child_id, node_id)
        if not prog:
            raise KeyError(f"Missing node_progress for {child_id}/{node_id}")
        if prog["status"] == "locked":
            raise PermissionError(f"Node {node_id} is locked for {child_id}")

        was_completed = prog["status"] == "completed"

        sess_trials: list[Any] = []
        sess_pages_count = 0
        if session_id:
            sess_trials = store.list_trials(
                child_id, session_id=session_id, mode="together", order_desc=False
            )
            sess_pages_count = store.count_showtime_pages(child_id, session_id=session_id)

        if mode == "effort_reward":
            mastered = False
        elif mode == "mastered":
            mastered = True
        else:
            # auto mode
            if node["node_type"] == "showtime" and _evaluate_showtime_mastery(store, child_id, node["book_id"]):
                mastered = True
            elif len(sess_trials) == 0 and sess_pages_count == 0:
                if (
                    items_total is not None
                    and items_total > 0
                    and items_completed is not None
                    and (items_completed / items_total) < 0.80
                ):
                    mastered = False
                else:
                    # Synthetic API completion without logged trials/pages
                    mastered = True
            elif node["node_type"] == "showtime":
                mastered = _evaluate_showtime_mastery(store, child_id, node["book_id"])
            else:
                mastered = _evaluate_solo_mastery(sess_trials, items_completed, items_total)

        activity_count = (
            store.count_trials(child_id)
            + store.count_showtime_pages(child_id)
            + store.count_audio_clips(child_id)
        )

        if not mastered:
            # Effort celebration: NEVER advance or unlock next_node_id
            stars_earned = 0
            new_total_stars = int(prof["stars"])
            solo_stars_earned = 1
            new_total_solo_stars = int(prof.get("solo_stars") or 0) + 1
            store.set_profile_solo_stars(child_id, new_total_solo_stars)

            saved_resume = clean_resume if mode == "effort_reward" else 0
            sess_status = "victory_early" if mode == "effort_reward" else "effort_reward"
            if not was_completed:
                store.update_node_progress(child_id, node_id, {"resume_index": saved_resume})

            if session_id:
                store.update_lesson_session(
                    child_id,
                    session_id,
                    {
                        "completed_at": now,
                        "ended_at": now,
                        "status": sess_status,
                        "completion_mode": mode,
                        "resume_index": saved_resume,
                        "items_completed": max(0, int(items_completed)) if items_completed is not None else 0,
                        "items_total": max(0, int(items_total)) if items_total is not None else 0,
                        "parent_note": parent_note.strip(),
                    },
                )

            if node["node_type"] == "showtime" and ((items_completed or 0) >= 2 or saved_resume >= 2):
                book_id = node["book_id"]
                store.unlock_book(child_id, book_id, now)

            reward_sess = session_id or f"early_{node_id}_{uuid.uuid4().hex[:8]}"
            scratch_reward = srs.claim_buffered_reward_for_source(
                child_id,
                session_id=reward_sess,
                words=[],
                reward_source="together_early",
                conn=store,
            )
            if scratch_reward.pop("_needs_generation", False):
                needs_gen_id = scratch_reward["reward_id"]
            needs_refill = bool(scratch_reward.pop("_needs_refill", False))
            scratch_reward.pop("buffered_remaining", None)

            reward = {
                "reward_type": "effort_celebration",
                "item_id": "effort_celebration",
                "name": "Amazing Effort!",
                "image_url": None,
                "dance_style": DANCE_STYLES[new_total_solo_stars % len(DANCE_STYLES)],
                "scratch_reward": scratch_reward,
            }

            if mode == "effort_reward":
                mastery_message = (
                    "Amazing effort! Your spot is saved — this step unlocks once mastered!"
                )
            elif node["node_type"] == "showtime":
                mastery_message = (
                    "Great reading! Finish all 5 pages with at most 1 tricky page to unlock the next adventure."
                )
            else:
                mastery_message = (
                    "Great effort! Let's practice these sounds a little more before moving on."
                )

            reward_video, needs_video_refill = _claim_next_reward_video(
                store, child_id, node_id, session_id or "", now
            )

            res: dict[str, Any] = {
                "node_id": node_id,
                "stars_earned": stars_earned,
                "total_stars": new_total_stars,
                "solo_stars_earned": solo_stars_earned,
                "total_solo_stars": new_total_solo_stars,
                "next_node_id": None,
                "advanced": False,
                "mastered": False,
                "effort_reward": True,
                "resume_index": saved_resume,
                "mastery_message": mastery_message,
                "reward": reward,
                "reward_video": reward_video,
                "judge_queued": activity_count > 0 or mode == "effort_reward",
            }
            if needs_gen_id:
                res["_reward_needs_generation_id"] = needs_gen_id
            if needs_refill:
                res["_reward_needs_refill"] = True
            if needs_video_refill:
                res["_reward_video_needs_refill"] = True
            return res

        # Mastered (or explicit completion_mode='mastered')
        stars_earned = 0 if was_completed else 1
        new_total_stars = int(prof["stars"]) + stars_earned
        solo_stars_earned = 0
        new_total_solo_stars = int(prof.get("solo_stars") or 0)

        if session_id:
            store.update_lesson_session(
                child_id,
                session_id,
                {
                    "completed_at": now,
                    "ended_at": now,
                    "status": "completed",
                    "completion_mode": mode,
                    "resume_index": 0,
                    "items_completed": max(0, int(items_completed)) if items_completed is not None else 0,
                    "items_total": max(0, int(items_total)) if items_total is not None else 0,
                    "parent_note": parent_note.strip(),
                },
            )

        store.update_node_progress(
            child_id,
            node_id,
            {
                "status": "completed",
                "stars": 1,
                "resume_index": 0,
                "completed_at": now,
            },
            keep_existing_completed_at=True,
        )
        if stars_earned:
            store.set_profile_stars(child_id, new_total_stars)

        idx = ORDERED_NODE_IDS.index(node_id)
        next_node_id = ORDERED_NODE_IDS[idx + 1] if idx + 1 < len(ORDERED_NODE_IDS) else None
        if next_node_id:
            store.unlock_node_if_locked(child_id, next_node_id)

        # Mastery-adaptive phoneme progression: when a child reads a drill lesson with
        # strong accuracy and the skill shows high mastery/accuracy, unlock the unit's
        # Showtime book and the next phoneme's first lesson early without skipping practice.
        fast_tracked_node_ids: list[str] = []
        if node["node_type"] == "solo" and len(sess_trials) >= 6:
            sess_correct = sum(1 for r in sess_trials if int(r["correct"]) == 1)
            sess_acc = sess_correct / len(sess_trials)
            skill_state = store.get_skill_state(child_id, node["skill_id"])
            skill_ready = False
            if skill_state:
                s_mastery = float(skill_state["mastery_score"])
                s_total = int(skill_state["total_trials"])
                s_correct = int(skill_state["correct_trials"])
                skill_ready = s_mastery >= 0.70 or (
                    s_total >= 14 and (s_correct / s_total) >= 0.85
                )
            if sess_acc >= 0.875 and skill_ready:
                unit_num = int(node["unit"])
                for cand_id in (f"u{unit_num}_show", f"u{unit_num + 1}_l1"):
                    if cand_id in NODE_BY_ID and cand_id != next_node_id:
                        cand_prog = store.get_node_progress(child_id, cand_id)
                        if cand_prog and cand_prog["status"] == "locked":
                            store.unlock_node_if_locked(child_id, cand_id)
                            fast_tracked_node_ids.append(cand_id)

        if node["node_type"] == "showtime":
            book_id = node["book_id"]
            store.unlock_book(child_id, book_id, now)

        if was_completed:
            reward = {
                "reward_type": "dance",
                "item_id": f"dance_{node_id}",
                "name": "Replay Dance Party!",
                "image_url": (
                    f"/api/media/art/books/{node['book_id']}_p1.webp"
                    if node["node_type"] == "showtime"
                    else None
                ),
                "dance_style": DANCE_STYLES[idx % len(DANCE_STYLES)],
                "scratch_reward": None,
            }
        elif node["node_type"] == "showtime":
            book_id = node["book_id"]
            book_info = BOOK_BY_ID[book_id]
            reward = {
                "reward_type": "book_trophy",
                "item_id": f"trophy_{book_id}",
                "name": f"Golden Book: {book_info['title']}",
                "image_url": f"/api/media/art/books/{book_id}_p1.webp",
                "dance_style": "fairy_spin",
                "scratch_reward": None,
            }
            store.insert_reward(
                child_id,
                {
                    "id": str(uuid.uuid4()),
                    "node_id": node_id,
                    "reward_type": reward["reward_type"],
                    "item_id": reward["item_id"],
                    "name": reward["name"],
                    "image_url": reward["image_url"],
                    "placed_x": None,
                    "placed_y": None,
                    "created_at": now,
                },
            )
        else:
            existing_count = store.count_non_starter_rewards(child_id)
            dyn_sticker = dynamic_content.claim_next_dynamic_sticker(child_id)
            if dyn_sticker is not None:
                r_type = "sticker"
                r_item = dyn_sticker
            else:
                r_type, r_item = SOLO_REWARD_SCHEDULE[existing_count % len(SOLO_REWARD_SCHEDULE)]
            dance_style = DANCE_STYLES[existing_count % len(DANCE_STYLES)]
            reward = {
                "reward_type": r_type,
                "item_id": r_item["item_id"],
                "name": r_item["name"],
                "image_url": r_item["image_url"],
                "dance_style": dance_style,
                "scratch_reward": None,
            }
            store.insert_reward(
                child_id,
                {
                    "id": str(uuid.uuid4()),
                    "node_id": node_id,
                    "reward_type": r_type,
                    "item_id": r_item["item_id"],
                    "name": r_item["name"],
                    "image_url": r_item["image_url"],
                    "placed_x": None,
                    "placed_y": None,
                    "created_at": now,
                },
            )

        reward_video, needs_video_refill = _claim_next_reward_video(
            store, child_id, node_id, session_id or "", now
        )
        needs_dyn_refill = dynamic_content.needs_refill(child_id)

        if was_completed:
            mastery_message = "Awesome replay! Keep shining!"
        elif node_id == "u4_show" and next_node_id == "u5_l1":
            mastery_message = "Chapter 1 Complete! Land 2 is unlocked!"
        elif next_node_id is None:
            mastery_message = "Chapter 2 Complete! You mastered every magical realm!"
        elif fast_tracked_node_ids:
            mastery_message = "Super mastery! You unlocked the next sound early!"
        else:
            mastery_message = "Mastered! Next step unlocked!"
        res_mastered: dict[str, Any] = {
            "node_id": node_id,
            "stars_earned": stars_earned,
            "total_stars": new_total_stars,
            "solo_stars_earned": solo_stars_earned,
            "total_solo_stars": new_total_solo_stars,
            "next_node_id": next_node_id,
            "fast_tracked_node_ids": fast_tracked_node_ids,
            "advanced": True,
            "mastered": True,
            "effort_reward": False,
            "resume_index": 0,
            "mastery_message": mastery_message,
            "reward": reward,
            "reward_video": reward_video,
            "judge_queued": activity_count > 0,
        }
        if needs_video_refill:
            res_mastered["_reward_video_needs_refill"] = True
        if needs_dyn_refill:
            res_mastered["_dynamic_content_needs_refill"] = True
        return res_mastered
