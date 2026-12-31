"""Tests for ReadQuest Chapter 1 strict L55 curriculum integrity and PhonicsWord tokenization."""

from __future__ import annotations

from backend.curriculum import (
    MINI_BOOKS,
    NODES,
    PHONEME_IDS,
    RAW_SWITCH_IT_CHAINS,
    SILLY_BY_ID,
    SILLY_SENTENCES,
    VALID_SEGMENT_KINDS,
    WORD_DOORS_BY_NODE,
    build_book_payload,
    build_phonics_word,
    build_sentence_tokens,
    build_silly_match_item,
    build_switch_it_chain,
    build_word_door_item,
    get_all_curriculum_words,
    infer_word_skill_id,
    is_word_decodable_for_unit,
    strip_word_punctuation,
    validate_curriculum,
    word_grapheme_tiles,
)


def test_validate_curriculum_passes() -> None:
    report = validate_curriculum()
    assert report["ok"] is True
    assert report["silly_sentences_count"] == 48
    assert len(NODES) == 12
    assert len(MINI_BOOKS) == 3
    for bid, stats in report["books"].items():
        assert 45 <= stats["word_count"] <= 58, f"{bid} count={stats['word_count']}"
        assert stats["decodability"] == 1.0


def test_strict_l55_rejects_blends_and_drill_ck_ll() -> None:
    # Blends rejected everywhere
    for blend_word in ["splash", "clap", "crate", "pink", "chest", "best", "crunch", "munch", "bench", "rest", "bent"]:
        assert is_word_decodable_for_unit(blend_word, 3, allow_book_specials=False) is False
        assert is_word_decodable_for_unit(blend_word, 3, allow_book_specials=True) is False

    # ck / ll words rejected in drills, only shell & chick allowed in books/stories
    for drill_forbidden in ["shell", "chick", "back", "bell", "sell", "chill", "check", "deck"]:
        assert is_word_decodable_for_unit(drill_forbidden, 3, allow_book_specials=False) is False

    assert is_word_decodable_for_unit("shell", 1, allow_book_specials=True) is True
    assert is_word_decodable_for_unit("chick", 3, allow_book_specials=True) is True
    assert is_word_decodable_for_unit("chick", 1, allow_book_specials=True) is False

    # Zero blends across all Switch-It chains, Word Doors, Silly Sentences, and Mini-Books
    for node_id, spec in RAW_SWITCH_IT_CHAINS.items():
        unit = next(n["unit"] for n in NODES if n["node_id"] == node_id)
        for w in spec["words"]:
            assert is_word_decodable_for_unit(w, unit, allow_book_specials=False)

    for node_id, specs in WORD_DOORS_BY_NODE.items():
        unit = next(n["unit"] for n in NODES if n["node_id"] == node_id)
        for sp in specs:
            for w in (sp.target, sp.distractors[0][0], sp.distractors[1][0]):
                assert is_word_decodable_for_unit(w, unit, allow_book_specials=False)

    for s in SILLY_SENTENCES:
        for tok in s["text"].split():
            _, clean, _ = strip_word_punctuation(tok)
            if clean:
                assert is_word_decodable_for_unit(clean, s["unit"], allow_book_specials=True)

    for b in MINI_BOOKS:
        for page in b["pages"]:
            for tok in page.split():
                _, clean, _ = strip_word_punctuation(tok)
                if clean:
                    assert is_word_decodable_for_unit(clean, b["unit"], allow_book_specials=True)


def test_phonics_word_cake_and_sight_words() -> None:
    token = build_phonics_word("cake", scaffold_level=3)
    assert token == {
        "word": "cake",
        "scaffold_level": 3,
        "audio_url": "/api/media/audio/words/cake.mp3",
        "segments": [
            {
                "text": "c",
                "grapheme_id": "c",
                "kind": "consonant",
                "audio_url": "/api/media/audio/phonemes/c.mp3",
            },
            {
                "text": "a",
                "grapheme_id": "a_e",
                "kind": "long_vowel_target",
                "macron": "ā",
                "link_group": 1,
                "audio_url": "/api/media/audio/phonemes/a_e.mp3",
            },
            {
                "text": "k",
                "grapheme_id": "k",
                "kind": "consonant",
                "audio_url": "/api/media/audio/phonemes/k.mp3",
            },
            {
                "text": "e",
                "grapheme_id": "a_e",
                "kind": "silent_e",
                "link_group": 1,
                "audio_url": None,
            },
        ],
    }

    # Sight word 'A' must NEVER get phonemes/a.mp3
    for sw in ["A", "the", "to", "is", "has", "of"]:
        sw_tok = build_phonics_word(sw, scaffold_level=3)
        assert sw_tok["is_sight_word"] is True
        assert len(sw_tok["segments"]) == 1
        assert sw_tok["segments"][0]["kind"] == "sight"
        expected_audio = f"/api/media/audio/words/{sw.lower()}.mp3"
        assert sw_tok["segments"][0]["audio_url"] == expected_audio


def test_segmenter_handles_inflections_and_punctuation() -> None:
    # Inflected Magic-e a_e
    makes = build_phonics_word("makes", scaffold_level=3)
    assert [s["kind"] for s in makes["segments"]] == [
        "consonant",
        "long_vowel_target",
        "consonant",
        "silent_e",
        "consonant",
    ]
    assert makes["segments"][1]["macron"] == "ā"
    assert makes["segments"][3]["audio_url"] is None

    # Tied ck in book word 'chick'
    chick = build_phonics_word("chick", scaffold_level=3)
    assert [s["grapheme_id"] for s in chick["segments"]] == ["ch", "i", "ck"]
    assert chick["segments"][2]["kind"] == "digraph"

    # Sentence tokenization preserves casing & punctuation segments
    tokens = build_sentence_tokens('Pip and Gus hop on a big red ship. "Rush!"', scaffold_level=3)
    assert [t["clean_word"] for t in tokens] == [
        "Pip", "and", "Gus", "hop", "on", "a", "big", "red", "ship", "Rush"
    ]
    assert tokens[8]["trailing"] == "."
    assert tokens[8]["word_token"]["audio_url"] == "/api/media/audio/words/ship.mp3"
    assert tokens[8]["word_token"]["segments"][-1]["kind"] == "punctuation"
    assert tokens[9]["leading"] == '"'
    assert tokens[9]["trailing"] == '!"'
    assert tokens[9]["word_token"]["segments"][0]["kind"] == "punctuation"
    assert tokens[9]["word_token"]["segments"][1]["text"] == "R"


def test_switch_it_chains_one_grapheme_and_magic_e_tiles() -> None:
    assert len(RAW_SWITCH_IT_CHAINS) == 9
    for node_id in RAW_SWITCH_IT_CHAINS:
        chain = build_switch_it_chain(node_id, scaffold_level=3)
        assert len(chain) >= 5
        assert chain[0]["changed_index"] is None
        for idx, item in enumerate(chain):
            bank_texts = {t["text"] for t in item["tile_bank"]}
            assert set(item["target_graphemes"]).issubset(bank_texts)
            if idx > 0:
                prev = word_grapheme_tiles(chain[idx - 1]["target_word"])
                curr = item["target_graphemes"]
                assert item["changed_index"] is not None
                if len(prev) == len(curr):
                    diffs = [i for i, (a, b) in enumerate(zip(prev, curr)) if a != b]
                    assert diffs == [item["changed_index"]]
                else:
                    assert abs(len(prev) - len(curr)) == 1

    # Verify u1_l1 step 0 matches CONTRACT.md §5
    u1 = build_switch_it_chain("u1_l1", scaffold_level=3)
    assert u1[0]["chain_id"] == "u1_chain_1"
    assert u1[0]["target_word"] == "fish"
    assert u1[0]["target_graphemes"] == ["f", "i", "sh"]
    assert any(t["grapheme_id"] == "w" for t in u1[0]["tile_bank"])

    # P0-3: Verify Unit 2 Magic-e tile has grapheme_id='magic_e', audio_url=None, and a has a_e.mp3
    for u2_node in ("u2_l1", "u2_l2", "u2_l3"):
        u2_chain = build_switch_it_chain(u2_node, scaffold_level=3)
        for step in u2_chain:
            for tile in step["tile_bank"]:
                assert not (tile["audio_url"] or "").startswith("/api/media/audio/phonemes/e.mp3")
            if step["target_word"].endswith("e"):
                e_tile = next(t for t in step["tile_bank"] if t["text"] == "e")
                a_tile = next(t for t in step["tile_bank"] if t["text"] == "a")
                assert e_tile["grapheme_id"] == "magic_e"
                assert e_tile["audio_url"] is None
                assert a_tile["grapheme_id"] == "a_e"
                assert a_tile["audio_url"] == "/api/media/audio/phonemes/a_e.mp3"
            else:
                assert all(t["grapheme_id"] != "magic_e" for t in step["tile_bank"])

    # Verify 3-step lesson slices preserve 1-grapheme edits, target skill, and clean CVC banks
    for node_id in RAW_SWITCH_IT_CHAINS:
        sliced = build_switch_it_chain(node_id, scaffold_level=3, max_steps=3)
        assert len(sliced) == 3
        assert sliced[0]["changed_index"] is None
        assert any(
            infer_word_skill_id(s["target_word"]) == s["skill_id"]
            for s in sliced
        )
        for idx, step in enumerate(sliced):
            bank_texts = {t["text"] for t in step["tile_bank"]}
            assert set(step["target_graphemes"]).issubset(bank_texts)
            if not step["target_word"].endswith("e"):
                assert all(t["grapheme_id"] != "magic_e" for t in step["tile_bank"])
            if idx > 0:
                prev = word_grapheme_tiles(sliced[idx - 1]["target_word"])
                curr = step["target_graphemes"]
                assert step["changed_index"] is not None
                if len(prev) == len(curr):
                    diffs = [i for i, (a, b) in enumerate(zip(prev, curr)) if a != b]
                    assert diffs == [step["changed_index"]]
                else:
                    assert abs(len(prev) - len(curr)) == 1


def test_word_doors_silly_sentences_and_books_integrity() -> None:
    expected_scenes = {
        "silly_u1_fish_shop",
        "silly_u1_fish_ship",
        "silly_u1_fish_dish",
        "silly_u1_pip_shell",
        "silly_u2_fish_cape",
        "silly_u2_pam_cake",
        "silly_u2_mim_gate",
        "silly_u2_gus_cave",
        "silly_u3_chick_chip",
        "silly_u3_gus_mim_cake",
        "silly_u3_pip_chest",
        "silly_u3_pam_chick",
    }
    actual_scenes = {s["scene_id"] for s in SILLY_SENTENCES}
    assert expected_scenes.issubset(actual_scenes)
    assert len(SILLY_SENTENCES) == 48
    assert len(actual_scenes) == 48

    # P0-8: s_u2_1 fish cape uses fish ship & fish dish decoys
    assert set(SILLY_BY_ID["s_u2_1"]["distractor_scenes"]) == {
        "silly_u1_fish_ship",
        "silly_u1_fish_dish",
    }

    for node_id, specs in WORD_DOORS_BY_NODE.items():
        for spec in specs:
            door = build_word_door_item(spec, scaffold_level=3)
            assert len(door["choices"]) == 3
            assert sum(1 for c in door["choices"] if c["is_target"]) == 1
            for c in door["choices"]:
                if not c["is_target"]:
                    assert c["confusion_tag"]
                for seg in c["word_token"]["segments"]:
                    assert seg["kind"] in VALID_SEGMENT_KINDS

    # Per-word skill scaffolds in build_book_payload
    b3 = build_book_payload(
        "book_u3",
        scaffold_level=3,
        unlocked=True,
        skill_scaffolds={"cvc_bd": 0, "sh": 1, "a_e": 2, "ch": 3},
    )
    assert len(b3["pages"]) == 5
    assert 45 <= b3["word_count"] <= 58
    p3_tokens = {t["clean_word"]: t["word_token"]["scaffold_level"] for t in b3["pages"][2]["tokens"]}
    assert p3_tokens["Gus"] == 0
    assert p3_tokens["chop"] == 3
    assert p3_tokens["cake"] == 2
    assert p3_tokens["dish"] == 1
    assert p3_tokens["a"] == 0

    all_words = get_all_curriculum_words()
    assert {"fish", "ship", "cake", "chip", "makes", "waves", "shush"}.issubset(set(all_words))
    assert len(PHONEME_IDS) == 32


def test_switch_it_replay_variation_windows_all_nodes() -> None:
    assert len(RAW_SWITCH_IT_CHAINS) == 9
    for node_id in RAW_SWITCH_IT_CHAINS:
        base = build_switch_it_chain(node_id, scaffold_level=3, max_steps=3, variation_index=0)
        base_words = tuple(s["target_word"] for s in base)
        alt = build_switch_it_chain(
            node_id,
            scaffold_level=3,
            max_steps=3,
            variation_index=1,
            avoid_words=base_words,
        )
        alt_words = tuple(s["target_word"] for s in alt)
        assert len(alt) == 3
        assert alt_words != base_words, f"{node_id} replay returned identical Switch-It words: {alt_words}"
        assert alt[0]["changed_index"] is None
        assert any(
            infer_word_skill_id(s["target_word"]) == s["skill_id"]
            for s in alt
        ), f"{node_id} replay dropped target skill {alt[0]['skill_id']}: {alt_words}"
        for step in alt:
            bank_texts = {t["text"] for t in step["tile_bank"]}
            assert set(step["target_graphemes"]).issubset(bank_texts)
            if infer_word_skill_id(step["target_word"]) == "a_e":
                assert any(t["grapheme_id"] == "magic_e" for t in step["tile_bank"])
            else:
                assert all(t["grapheme_id"] != "magic_e" for t in step["tile_bank"])


def test_per_grapheme_scaffold_retirement_across_builders() -> None:
    scaffolds = {
        "cvc_bd": 0,
        "sh": 3,
        "a_e": 2,
        "ch": 0,  # retired helper underline for 'ch'
        "th": 3,
        "i_e": 3,
        "o_e": 3,
        "ck_floss": 3,
        "wh_ng": 3,
    }

    # Multi-pattern word 'chick' (ch=0 retired, ck=3 active): word scaffold stays 3, ch segment is 0, ck is 3
    chick_tok = build_sentence_tokens("chick", scaffold_level=3, skill_scaffolds=scaffolds)[0]["word_token"]
    assert chick_tok["scaffold_level"] == 3
    seg_by_gid = {s["grapheme_id"]: s for s in chick_tok["segments"]}
    assert seg_by_gid["ch"]["scaffold_level"] == 0
    assert seg_by_gid["ck"]["scaffold_level"] == 3

    # Multi-pattern word 'whale' (wh=3 active, a_e=2 light macron): each pattern keeps its own scaffold
    whale_tok = build_sentence_tokens("whale", scaffold_level=3, skill_scaffolds=scaffolds)[0]["word_token"]
    assert whale_tok["scaffold_level"] == 3
    wh_seg = next(s for s in whale_tok["segments"] if s["grapheme_id"] == "wh")
    ae_segs = [s for s in whale_tok["segments"] if s["grapheme_id"] == "a_e"]
    assert wh_seg["scaffold_level"] == 3
    assert len(ae_segs) == 2
    assert all(s["scaffold_level"] == 2 for s in ae_segs)

    # Silly Match respects per-word and per-grapheme scaffolds identically to books
    silly = build_silly_match_item("s_u3_2", scaffold_level=3, skill_scaffolds=scaffolds)
    silly_by_word = {t["clean_word"]: t["word_token"] for t in silly["sentence_tokens"]}
    assert silly_by_word["Gus"]["scaffold_level"] == 0
    assert silly_by_word["chop"]["scaffold_level"] == 0
    assert next(s for s in silly_by_word["chop"]["segments"] if s["grapheme_id"] == "ch")["scaffold_level"] == 0
    assert silly_by_word["cake"]["scaffold_level"] == 2
    assert next(s for s in silly_by_word["cake"]["segments"] if s["grapheme_id"] == "a_e")["scaffold_level"] == 2

    # Word Doors keeps uniform word-level scaffold across choices while marking retired 'ch' segment as 0
    th_door_spec = next(d for d in WORD_DOORS_BY_NODE["u4_l3"] if d.target == "that")
    door = build_word_door_item(th_door_spec, scaffold_level=3, skill_scaffolds=scaffolds)
    by_choice = {c["word"]: c["word_token"] for c in door["choices"]}
    assert all(tok["scaffold_level"] == 3 for tok in by_choice.values())
    assert next(s for s in by_choice["that"]["segments"] if s["grapheme_id"] == "th")["scaffold_level"] == 3
    assert next(s for s in by_choice["chat"]["segments"] if s["grapheme_id"] == "ch")["scaffold_level"] == 0

    # Switch-It enriches both word_token segments and tile_bank tiles with per-grapheme scaffolds
    sw_items = build_switch_it_chain("u4_l1", scaffold_level=3, max_steps=3, skill_scaffolds=scaffolds)
    assert sw_items
    for item in sw_items:
        for tile in item["tile_bank"]:
            if tile["grapheme_id"] == "ch":
                assert tile["scaffold_level"] == 0
            elif tile["grapheme_id"] == "th":
                assert tile["scaffold_level"] == 3

