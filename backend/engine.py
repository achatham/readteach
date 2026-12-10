"""Adaptive mastery engine, scaffold tracker, lesson builder, and deterministic rewards."""

from __future__ import annotations

import json
import random
import statistics
import uuid
from typing import Any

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
from backend.db import INITIAL_SKILLS, ORDERED_NODE_IDS, db_session, utc_now_iso

# Deterministic 12-item rotation interleaving all 8 stickers and all 4 companion props
SOLO_REWARD_SCHEDULE: list[tuple[str, dict[str, str]]] = [
    ("sticker", STICKERS[0]),  # sticker_crown
    ("prop", PROPS[0]),        # prop_tiara
    ("sticker", STICKERS[1]),  # sticker_wand
    ("sticker", STICKERS[2]),  # sticker_unicorn
    ("prop", PROPS[1]),        # prop_wings
    ("sticker", STICKERS[3]),  # sticker_cupcake
    ("sticker", STICKERS[4]),  # sticker_rainbow
    ("prop", PROPS[2]),        # prop_glasses
    ("sticker", STICKERS[5]),  # sticker_puppet
    ("sticker", STICKERS[6]),  # sticker_butterfly
    ("prop", PROPS[3]),        # prop_bowtie
    ("sticker", STICKERS[7]),  # sticker_castle_flag
]


def _median_rt_for_skill(conn, child_id: str, skill_id: str) -> int | None:
    rows = conn.execute(
        "SELECT rt_ms FROM trials WHERE child_id = ? AND skill_id = ? AND rt_ms IS NOT NULL",
        (child_id, skill_id),
    ).fetchall()
    values = [int(r["rt_ms"]) for r in rows if r["rt_ms"] is not None]
    if not values:
        return None
    return int(round(statistics.median(values)))


def get_skills_summary(conn, child_id: str) -> list[dict[str, Any]]:
    """Return ordered skill summary dicts for map and Parent Lab."""
    rows = {
        r["skill_id"]: r
        for r in conn.execute(
            "SELECT * FROM skill_state WHERE child_id = ?", (child_id,)
        ).fetchall()
    }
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
            "median_rt_ms": _median_rt_for_skill(conn, child_id, skill_id),
        })
    return skills


def get_map_payload(child_id: str) -> dict[str, Any]:
    """Assemble the World Map payload matching CONTRACT.md §5."""
    with db_session() as conn:
        prof = conn.execute("SELECT * FROM profiles WHERE id = ?", (child_id,)).fetchone()
        if not prof:
            raise KeyError(f"Unknown child_id: {child_id}")

        prog_rows = {
            r["node_id"]: r
            for r in conn.execute(
                "SELECT * FROM node_progress WHERE child_id = ?", (child_id,)
            ).fetchall()
        }
        book_rows = {
            r["book_id"]: bool(r["unlocked"])
            for r in conn.execute(
                "SELECT book_id, unlocked FROM book_unlocks WHERE child_id = ?", (child_id,)
            ).fetchall()
        }
        reward_rows = conn.execute(
            "SELECT * FROM rewards WHERE child_id = ? ORDER BY created_at ASC", (child_id,)
        ).fetchall()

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
                "cover_url": f"/api/media/art/books/{b['book_id']}_p1.png",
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
        skills_payload = get_skills_summary(conn, child_id)

        return {
            "profile": {
                "id": prof["id"],
                "name": prof["name"],
                "avatar_id": prof["avatar_id"],
                "equipped_props": equipped_props,
                "stars": int(prof["stars"]),
            },
            "companions": COMPANIONS,
            "nodes": nodes_payload,
            "videos": videos_payload,
            "skills": skills_payload,
            "books": books_payload,
            "stickers": stickers_payload,
            "props": props_payload,
            "total_stars": int(prof["stars"]),
        }


def start_lesson(child_id: str, node_id: str) -> dict[str, Any]:
    """Build a randomized, adaptive 8-10 item solo lesson or Showtime book session."""
    if node_id not in NODE_BY_ID:
        raise KeyError(f"Unknown node_id: {node_id}")

    node = NODE_BY_ID[node_id]
    skill_id = node["skill_id"]

    with db_session() as conn:
        prof = conn.execute("SELECT id FROM profiles WHERE id = ?", (child_id,)).fetchone()
        if not prof:
            raise KeyError(f"Unknown child_id: {child_id}")

        prog = conn.execute(
            "SELECT * FROM node_progress WHERE child_id = ? AND node_id = ?",
            (child_id, node_id),
        ).fetchone()
        if not prog:
            raise KeyError(f"Missing node_progress for {child_id}/{node_id}")
        if prog["status"] == "locked":
            raise PermissionError(f"Node {node_id} is locked for {child_id}")

        skill_rows = {
            r["skill_id"]: r
            for r in conn.execute(
                "SELECT * FROM skill_state WHERE child_id = ?", (child_id,)
            ).fetchall()
        }
        primary_skill = skill_rows[skill_id]
        scaffold_level = int(primary_skill["scaffold_level"])
        extra_rep_weight = float(primary_skill["extra_rep_weight"])
        mastery_score = float(primary_skill["mastery_score"])
        skill_scaffolds = {sid: int(r["scaffold_level"]) for sid, r in skill_rows.items()}

        latest_judgment = conn.execute(
            "SELECT * FROM llm_judgments WHERE child_id = ? ORDER BY id DESC LIMIT 1",
            (child_id,),
        ).fetchone()
        recommended_words: set[str] = set()
        if latest_judgment:
            try:
                rec_list = json.loads(latest_judgment["recommended_words_json"] or "[]")
                recommended_words = {str(w).lower() for w in rec_list}
            except json.JSONDecodeError:
                recommended_words = set()

        show_intro_video = bool(node["intro_video_url"] and int(prog["intro_watched"]) == 0)
        if show_intro_video:
            conn.execute(
                "UPDATE node_progress SET intro_watched = 1 WHERE child_id = ? AND node_id = ?",
                (child_id, node_id),
            )

        items: list[dict[str, Any]] = []
        book_payload: dict[str, Any] | None = None

        if node["node_type"] == "showtime":
            book_id = node["book_id"]
            b_row = conn.execute(
                "SELECT unlocked FROM book_unlocks WHERE child_id = ? AND book_id = ?",
                (child_id, book_id),
            ).fetchone()
            book_payload = build_book_payload(
                book_id,
                scaffold_level=scaffold_level,
                unlocked=bool(b_row and b_row["unlocked"]),
                skill_scaffolds=skill_scaffolds,
            )
        else:
            # 1. Switch-It chain (5-6 items)
            switch_items = build_switch_it_chain(node_id, scaffold_level=scaffold_level)
            items.extend(switch_items)

            # Budget total solo lesson strictly to 8-10 items
            if extra_rep_weight >= 1.3 or mastery_score < 0.35:
                desired_total = 10
            elif extra_rep_weight < 0.85 and mastery_score > 0.7:
                desired_total = 8
            else:
                desired_total = 9

            target_total = max(len(switch_items) + 3, desired_total)
            target_total = max(8, min(10, target_total))

            silly_budget = 2 if (target_total - len(switch_items)) >= 4 else 1
            door_budget = target_total - len(switch_items) - silly_budget

            # 2. Word Doors adapted by skill mastery, extra_rep_weight, and LLM recommended_words
            node_doors = list(WORD_DOORS_BY_NODE[node_id])
            skill_doors = [d for d in node_doors if d.skill_id == skill_id]
            bd_doors = [d for d in node_doors if d.skill_id == "cvc_bd"]

            if recommended_words:
                skill_doors.sort(
                    key=lambda d: (
                        0
                        if (
                            d.target.lower() in recommended_words
                            or any(w.lower() in recommended_words for w, _ in d.distractors)
                        )
                        else 1
                    )
                )

            bd_state = skill_rows.get("cvc_bd")
            include_bd = bool(
                bd_doors
                and bd_state
                and door_budget >= 2
                and (float(bd_state["extra_rep_weight"]) > 1.15 or float(bd_state["mastery_score"]) < 0.75)
            )
            primary_door_count = door_budget - (1 if include_bd else 0)
            selected_doors = list(skill_doors[:primary_door_count])

            if len(selected_doors) < primary_door_count:
                seen_targets = {d.target for d in selected_doors}
                unit = node["unit"]
                for sib_id, sib_specs in WORD_DOORS_BY_NODE.items():
                    if NODE_BY_ID[sib_id]["unit"] != unit or sib_id == node_id:
                        continue
                    for spec in sib_specs:
                        if spec.skill_id == skill_id and spec.target not in seen_targets:
                            selected_doors.append(spec)
                            seen_targets.add(spec.target)
                            if len(selected_doors) >= primary_door_count:
                                break
                    if len(selected_doors) >= primary_door_count:
                        break

            for spec in selected_doors:
                items.append(build_word_door_item(spec, scaffold_level=scaffold_level))
            if include_bd:
                items.append(build_word_door_item(bd_doors[0], scaffold_level=int(bd_state["scaffold_level"])))

            # 3. Silly Sentence match
            silly_ids = list(NODE_SILLY_IDS[node_id])[:silly_budget]
            for sid in silly_ids:
                items.append(build_silly_match_item(sid, scaffold_level=scaffold_level))

            # P0-2: Shuffle tile_bank and choices so index 0 is never deterministically the answer
            for idx, item in enumerate(items, start=1):
                item["item_id"] = f"item_{idx}"
                if item["activity_type"] == "switch_it":
                    random.shuffle(item["tile_bank"])
                elif item["activity_type"] in ("word_doors", "silly_match"):
                    random.shuffle(item["choices"])

        session_id = str(uuid.uuid4())
        conn.execute(
            """
            INSERT INTO lesson_sessions (session_id, child_id, node_id, skill_id, started_at, items_json)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (session_id, child_id, node_id, skill_id, utc_now_iso(), json.dumps(items)),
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
        }


def record_trial(child_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Persist a single trial, update adaptive mastery & scaffold fading/bumping, and flag hasty taps."""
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

    hasty_tap = first_tap_ms is not None and first_tap_ms < 1200 and not correct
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
    with db_session() as conn:
        prof = conn.execute("SELECT id FROM profiles WHERE id = ?", (child_id,)).fetchone()
        if not prof:
            raise KeyError(f"Unknown child_id: {child_id}")

        skill_row = conn.execute(
            "SELECT * FROM skill_state WHERE child_id = ? AND skill_id = ?",
            (child_id, skill_id),
        ).fetchone()
        if not skill_row:
            raise KeyError(f"Unknown skill_id: {skill_id} for {child_id}")

        cur = conn.execute(
            """
            INSERT INTO trials (
                child_id, session_id, node_id, skill_id, activity_type,
                target_word, prompt_text, scaffold_level, response_json,
                correct, rt_ms, first_tap_ms, hasty_tap, distractor_chosen,
                confusion_tag, audio_clip_id, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                child_id,
                session_id,
                node_id,
                skill_id,
                activity_type,
                target_word,
                prompt_text,
                trial_scaffold,
                json.dumps(response_json),
                1 if correct else 0,
                rt_ms,
                first_tap_ms,
                1 if hasty_tap else 0,
                distractor_chosen,
                confusion_tag,
                audio_clip_id,
                now,
            ),
        )
        trial_id = int(cur.lastrowid)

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
            fade_row = conn.execute(
                """
                SELECT fade_count FROM session_scaffold_fades
                WHERE child_id = ? AND session_id = ? AND skill_id = ?
                """,
                (child_id, session_id, skill_id),
            ).fetchone()
            session_fades = int(fade_row["fade_count"]) if fade_row else 0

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
                        conn.execute(
                            """
                            INSERT INTO session_scaffold_fades (child_id, session_id, skill_id, fade_count)
                            VALUES (?, ?, ?, 1)
                            ON CONFLICT(child_id, session_id, skill_id)
                            DO UPDATE SET fade_count = fade_count + 1
                            """,
                            (child_id, session_id, skill_id),
                        )
            else:
                streak = 0
                mastery = min(1.0, round(mastery + 0.02, 4))

            queue_retry = False
        else:
            streak = 0
            mastery = max(0.05, round(mastery - 0.01, 4))
            session_misses = int(
                conn.execute(
                    """
                    SELECT COUNT(*) AS cnt FROM trials
                    WHERE child_id = ? AND session_id = ? AND skill_id = ? AND correct = 0
                    """,
                    (child_id, session_id, skill_id),
                ).fetchone()["cnt"]
            )
            if session_misses >= 2 and session_misses % 2 == 0 and old_scaffold < 3:
                new_scaffold = old_scaffold + 1
                scaffold_changed = f"S{old_scaffold}->S{new_scaffold}"
            queue_retry = True

        conn.execute(
            """
            UPDATE skill_state
            SET mastery_score = ?, scaffold_level = ?, streak = ?,
                total_trials = ?, correct_trials = ?, updated_at = ?
            WHERE child_id = ? AND skill_id = ?
            """,
            (mastery, new_scaffold, streak, total_trials, correct_trials, now, child_id, skill_id),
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


def complete_lesson(child_id: str, node_id: str, session_id: str | None = None) -> dict[str, Any]:
    """Mark a node completed, unlock next node / Showtime book, and award deterministic Present (no duplicates on replay)."""
    if node_id not in NODE_BY_ID:
        raise KeyError(f"Unknown node_id: {node_id}")
    node = NODE_BY_ID[node_id]
    now = utc_now_iso()

    with db_session() as conn:
        prof = conn.execute("SELECT * FROM profiles WHERE id = ?", (child_id,)).fetchone()
        if not prof:
            raise KeyError(f"Unknown child_id: {child_id}")

        prog = conn.execute(
            "SELECT * FROM node_progress WHERE child_id = ? AND node_id = ?",
            (child_id, node_id),
        ).fetchone()
        if not prog:
            raise KeyError(f"Missing node_progress for {child_id}/{node_id}")
        if prog["status"] == "locked":
            raise PermissionError(f"Node {node_id} is locked for {child_id}")

        was_completed = prog["status"] == "completed"
        stars_earned = 0 if was_completed else 1
        new_total_stars = int(prof["stars"]) + stars_earned

        if session_id:
            conn.execute(
                "UPDATE lesson_sessions SET completed_at = ? WHERE session_id = ? AND child_id = ?",
                (now, session_id, child_id),
            )

        conn.execute(
            """
            UPDATE node_progress
            SET status = 'completed', stars = 1, completed_at = COALESCE(completed_at, ?)
            WHERE child_id = ? AND node_id = ?
            """,
            (now, child_id, node_id),
        )
        if stars_earned:
            conn.execute(
                "UPDATE profiles SET stars = ? WHERE id = ?",
                (new_total_stars, child_id),
            )

        idx = ORDERED_NODE_IDS.index(node_id)
        next_node_id = ORDERED_NODE_IDS[idx + 1] if idx + 1 < len(ORDERED_NODE_IDS) else None
        if next_node_id:
            conn.execute(
                """
                UPDATE node_progress
                SET status = 'unlocked'
                WHERE child_id = ? AND node_id = ? AND status = 'locked'
                """,
                (child_id, next_node_id),
            )

        # Ensure book unlock on Showtime even on replay
        if node["node_type"] == "showtime":
            book_id = node["book_id"]
            conn.execute(
                """
                UPDATE book_unlocks
                SET unlocked = 1, unlocked_at = COALESCE(unlocked_at, ?)
                WHERE child_id = ? AND book_id = ?
                """,
                (now, child_id, book_id),
            )

        if was_completed:
            # No duplicate rows in `rewards` on replay
            reward = {
                "reward_type": "dance",
                "item_id": f"dance_{node_id}",
                "name": "Replay Dance Party!",
                "image_url": (
                    f"/api/media/art/books/{node['book_id']}_p1.png"
                    if node["node_type"] == "showtime"
                    else None
                ),
                "dance_style": DANCE_STYLES[idx % len(DANCE_STYLES)],
            }
        elif node["node_type"] == "showtime":
            book_id = node["book_id"]
            book_info = BOOK_BY_ID[book_id]
            reward = {
                "reward_type": "book_trophy",
                "item_id": f"trophy_{book_id}",
                "name": f"Golden Book: {book_info['title']}",
                "image_url": f"/api/media/art/books/{book_id}_p1.png",
                "dance_style": "fairy_spin",
            }
            conn.execute(
                """
                INSERT INTO rewards (id, child_id, node_id, reward_type, item_id, name, image_url, placed_x, placed_y, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, NULL, NULL, ?)
                """,
                (
                    str(uuid.uuid4()),
                    child_id,
                    node_id,
                    reward["reward_type"],
                    reward["item_id"],
                    reward["name"],
                    reward["image_url"],
                    now,
                ),
            )
        else:
            existing_count = int(
                conn.execute(
                    """
                    SELECT COUNT(*) AS cnt FROM rewards
                    WHERE child_id = ? AND reward_type IN ('sticker', 'prop') AND node_id != 'starter'
                    """,
                    (child_id,),
                ).fetchone()["cnt"]
            )
            r_type, r_item = SOLO_REWARD_SCHEDULE[existing_count % len(SOLO_REWARD_SCHEDULE)]
            dance_style = DANCE_STYLES[existing_count % len(DANCE_STYLES)]
            reward = {
                "reward_type": r_type,
                "item_id": r_item["item_id"],
                "name": r_item["name"],
                "image_url": r_item["image_url"],
                "dance_style": dance_style,
            }
            conn.execute(
                """
                INSERT INTO rewards (id, child_id, node_id, reward_type, item_id, name, image_url, placed_x, placed_y, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, NULL, NULL, ?)
                """,
                (
                    str(uuid.uuid4()),
                    child_id,
                    node_id,
                    r_type,
                    r_item["item_id"],
                    r_item["name"],
                    r_item["image_url"],
                    now,
                ),
            )

        activity_count = int(
            conn.execute(
                """
                SELECT
                    (SELECT COUNT(*) FROM trials WHERE child_id = ?)
                    + (SELECT COUNT(*) FROM showtime_pages WHERE child_id = ?)
                    + (SELECT COUNT(*) FROM audio_clips WHERE child_id = ?) AS cnt
                """,
                (child_id, child_id, child_id),
            ).fetchone()["cnt"]
        )

        return {
            "node_id": node_id,
            "stars_earned": stars_earned,
            "total_stars": new_total_stars,
            "next_node_id": next_node_id,
            "reward": reward,
            "judge_queued": activity_count > 0,
        }
