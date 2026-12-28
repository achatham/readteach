"""Shared high-quality lossy WebP image encoding utilities for ReadQuest."""

from __future__ import annotations

import io
from pathlib import Path

from PIL import Image

WEBP_QUALITY = 85
WEBP_ALPHA_QUALITY = 90
WEBP_METHOD = 6


def save_image_as_webp(
    img: Image.Image,
    dest: Path,
    *,
    quality: int = WEBP_QUALITY,
    alpha_quality: int = WEBP_ALPHA_QUALITY,
    method: int = WEBP_METHOD,
) -> None:
    """Save a PIL Image atomically as a high-quality lossy WebP (preserving alpha if RGBA)."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    has_alpha = img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info)
    target = img.convert("RGBA") if has_alpha else img.convert("RGB")
    save_kwargs: dict[str, object] = {
        "format": "WEBP",
        "lossless": False,
        "quality": quality,
        "method": method,
    }
    if has_alpha:
        save_kwargs["alpha_quality"] = alpha_quality
    tmp_path = dest.with_suffix(".tmp.webp")
    try:
        target.save(tmp_path, **save_kwargs)
        tmp_path.replace(dest)
    finally:
        tmp_path.unlink(missing_ok=True)


def encode_bytes_to_webp(
    raw_bytes: bytes,
    *,
    quality: int = WEBP_QUALITY,
    alpha_quality: int = WEBP_ALPHA_QUALITY,
    method: int = WEBP_METHOD,
) -> bytes:
    """Decode arbitrary raster image bytes (PNG/JPEG/WebP) and re-encode as lossy high-quality WebP."""
    with Image.open(io.BytesIO(raw_bytes)) as img:
        img.load()
        has_alpha = img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info)
        target = img.convert("RGBA") if has_alpha else img.convert("RGB")
        buf = io.BytesIO()
        save_kwargs: dict[str, object] = {
            "format": "WEBP",
            "lossless": False,
            "quality": quality,
            "method": method,
        }
        if has_alpha:
            save_kwargs["alpha_quality"] = alpha_quality
        target.save(buf, **save_kwargs)
        return buf.getvalue()


def encode_screenshot_to_webp(
    raw_bytes: bytes,
    *,
    max_width: int = 1024,
    max_height: int = 1024,
    quality: int = WEBP_QUALITY,
    alpha_quality: int = WEBP_ALPHA_QUALITY,
    method: int = WEBP_METHOD,
) -> tuple[bytes, int, int]:
    """Decode a browser screenshot (WebP/PNG/JPEG), bound dimensions, and encode as lossy high-quality WebP."""
    with Image.open(io.BytesIO(raw_bytes)) as img:
        img.load()
        has_alpha = img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info)
        target = img.convert("RGBA") if has_alpha else img.convert("RGB")
        if max_width > 0 and max_height > 0 and (target.width > max_width or target.height > max_height):
            target.thumbnail((max_width, max_height), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        save_kwargs: dict[str, object] = {
            "format": "WEBP",
            "lossless": False,
            "quality": quality,
            "method": method,
        }
        if has_alpha:
            save_kwargs["alpha_quality"] = alpha_quality
        target.save(buf, **save_kwargs)
        return buf.getvalue(), target.width, target.height
