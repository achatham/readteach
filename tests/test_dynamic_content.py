"""Unit tests for backend.dynamic_content (Options 2 & 4)."""

from __future__ import annotations

import io
from pathlib import Path

from PIL import Image

from backend import db, dynamic_content
from backend.storage import LocalMediaStorage, set_media_storage_override


def _make_png_bytes(color: tuple[int, int, int] = (255, 120, 180), size: tuple[int, int] = (64, 64)) -> bytes:
    img = Image.new("RGB", size, (255, 255, 255))
    # Draw a colored center square so border cutout preserves the subject
    cx0, cy0 = size[0] // 4, size[1] // 4
    cx1, cy1 = (size[0] * 3) // 4, (size[1] * 3) // 4
    for y in range(cy0, cy1):
        for x in range(cx0, cx1):
            img.putpixel((x, y), color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_dynamic_content_refill_and_consumption(tmp_path: Path, monkeypatch) -> None:
    db_path = tmp_path / "test.db"
    media_dir = tmp_path / "media"
    monkeypatch.setenv("READTEACH_DB_PATH", str(db_path))
    monkeypatch.setenv("READTEACH_MEDIA_DIR", str(media_dir))
    monkeypatch.setenv("READTEACH_STORAGE", "local")
    db.init_db()
    set_media_storage_override(LocalMediaStorage())

    try:
        child_id = "reader"

        # Interests persist
        st = dynamic_content.update_interests(child_id, "mermaids, friendly dragons")
        assert st["interests"] == "mermaids, friendly dragons"

        # Validation helpers
        assert dynamic_content._valid_switch_it_chain(["fish", "wish", "dish", "dash"], max_unit=1)
        assert not dynamic_content._valid_switch_it_chain(["fish", "cake", "dog", "sun"], max_unit=1)

        fake_png = _make_png_bytes()

        def fake_llm(_api_key: str, _prompt: str) -> dict:
            return {
                "new_characters": ["Dash", "Cash"],
                "silly_sentences": [
                    {
                        "skill_id": "sh",
                        "text": "Dash has a big fish in a shop!",
                        "image_prompt": "A playful fish in a toy shop",
                    },
                    {
                        "skill_id": "sh",
                        "text": "Cash hops on a red dish!",
                        "image_prompt": "A happy friend on a red dish",
                    },
                ],
                "word_doors": [
                    {
                        "skill_id": "sh",
                        "target": "ship",
                        "distractors": [
                            {"word": "sip", "tag": "sh->s"},
                            {"word": "shop", "tag": "i->o"},
                        ],
                    }
                ],
                "switch_it_chains": [
                    {"skill_id": "sh", "words": ["fish", "wish", "dish", "dash"]}
                ],
                "mini_books": [
                    {
                        "title": "Dash and the Fish",
                        "skill_id": "sh",
                        "pages": [
                            "Dash has a big fish.",
                            "The fish is in a shop.",
                            "Dash hops on a ship.",
                            "The fish is on a dish.",
                            "Dash and the fish rush!",
                        ],
                        "cover_prompt": "A cute fish on a toy ship",
                    }
                ],
                "stickers": [
                    {"name": "Sparkle Seahorse", "image_prompt": "A cute pastel seahorse"},
                ],
                "backgrounds": [
                    {"label": "Crystal Cove", "image_prompt": "A sunlit crystal cove"},
                ],
            }

        def fake_image(_client, _prompt: str, _aspect_ratio: str) -> tuple[bytes, str]:
            return fake_png, "image/png"

        result = dynamic_content.refill_dynamic_content(
            child_id,
            force=True,
            llm_fn=fake_llm,
            image_fn=fake_image,
        )
        assert result["ok"] is True
        assert result["added"]["silly"] == 2
        assert result["added"]["doors"] == 1
        assert result["added"]["chains"] == 1
        assert result["added"]["books"] == 1
        assert result["added"]["stickers"] == 1
        assert result["added"]["backgrounds"] == 1

        # Status reflects cast, counts, and dynamic background
        status = dynamic_content.get_dynamic_status(child_id)
        assert "Dash" in status["cast_memory"]
        assert len(status["backgrounds"]) == 1
        assert status["backgrounds"][0]["label"] == "Crystal Cove"

        # Dynamic sticker has transparent RGBA cutout WebP
        sticker = dynamic_content.claim_next_dynamic_sticker(child_id)
        assert sticker is not None
        assert sticker["name"] == "Sparkle Seahorse"
        sticker_file = media_dir / "art" / "stickers" / f"{sticker['item_id']}.webp"
        assert sticker_file.is_file()
        with Image.open(sticker_file) as sim:
            assert sim.format == "WEBP"
            assert sim.mode == "RGBA"
            assert sim.getpixel((0, 0))[3] == 0  # transparent corner

        # Pop silly & word_doors items
        silly_items = dynamic_content.pop_dynamic_silly_items(child_id, count=1)
        assert len(silly_items) == 1
        assert silly_items[0]["activity_type"] == "silly_match"
        assert silly_items[0]["is_dynamic"] is True

        door_items = dynamic_content.pop_dynamic_word_doors(child_id, count=1)
        assert len(door_items) == 1
        assert door_items[0]["activity_type"] == "word_doors"
        assert door_items[0]["is_dynamic"] is True
    finally:
        set_media_storage_override(None)
