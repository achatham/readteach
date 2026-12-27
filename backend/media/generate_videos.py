"""Sesame-Street-style abstract animated sound shorts generator for ReadQuest Chapter 1."""

from __future__ import annotations

import argparse
import io
import math
import subprocess
import sys
import tempfile
import wave
from pathlib import Path
from typing import Callable

import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.media.gemini_client import create_client, generate_tts_audio
from backend.media.generate_tts import (
    _array_to_wav,
    _encode_mp3_24k,
    _ensure_wav_bytes,
    _trim_and_normalize_array,
    _wav_to_array,
    is_valid_mp3,
)

MEDIA_DIR = ROOT_DIR / "data" / "media"
AUDIO_DIR = MEDIA_DIR / "audio"
VIDEO_DIR = MEDIA_DIR / "videos"
PREVIEW_DIR = VIDEO_DIR / "_preview"
CUE_DIR = AUDIO_DIR / "video_cues"

FONT_BOLD_PATH = ROOT_DIR / "frontend" / "public" / "fonts" / "Andika-Bold.ttf"
FONT_REG_PATH = ROOT_DIR / "frontend" / "public" / "fonts" / "Andika-Regular.ttf"

WIDTH = 1280
HEIGHT = 720
FPS = 24
DURATION_S = 15.0
TOTAL_FRAMES = int(FPS * DURATION_S)
AUDIO_SR = 44100


def _ease_out_back(u: float) -> float:
    u = max(0.0, min(1.0, u))
    c1 = 1.70158
    c3 = c1 + 1.0
    return 1.0 + c3 * ((u - 1.0) ** 3) + c1 * ((u - 1.0) ** 2)


def _ease_in_out(u: float) -> float:
    u = max(0.0, min(1.0, u))
    return u * u * (3.0 - 2.0 * u)


def _load_font(size: int, bold: bool = True) -> ImageFont.FreeTypeFont:
    path = FONT_BOLD_PATH if bold else FONT_REG_PATH
    return ImageFont.truetype(str(path), size=size)


def _ensure_cue_mp3(client, cue_id: str, spoken_text: str, voice_name: str = "Leda") -> Path:
    """Generate and cache a video narration cue MP3 via gemini-3.8-flash-lite-tts (or fallback)."""
    CUE_DIR.mkdir(parents=True, exist_ok=True)
    dest = CUE_DIR / f"{cue_id}.mp3"
    if is_valid_mp3(dest):
        return dest

    raw_audio, mime = generate_tts_audio(client, spoken_text, voice_name=voice_name)
    wav_bytes = _ensure_wav_bytes(raw_audio, mime)
    arr, sr = _wav_to_array(wav_bytes)
    arr = _trim_and_normalize_array(arr, sr, max_dur_s=None, tail_fade_ms=14)
    _encode_mp3_24k(_array_to_wav(arr, sr), dest)
    return dest


def _load_audio_mono_44k(path: Path) -> np.ndarray:
    """Decode any MP3/WAV file to float32 mono 44.1kHz samples in [-1, 1]."""
    proc = subprocess.run(
        [
            "ffmpeg",
            "-loglevel",
            "error",
            "-i",
            str(path),
            "-f",
            "f32le",
            "-ac",
            "1",
            "-ar",
            str(AUDIO_SR),
            "-",
        ],
        check=True,
        capture_output=True,
    )
    return np.frombuffer(proc.stdout, dtype=np.float32).copy()


def _synth_marimba_note(freq_hz: float, dur_s: float = 0.28, amp: float = 0.22) -> np.ndarray:
    """Synthesize a warm wooden marimba / xylophone strike note."""
    n = int(AUDIO_SR * dur_s)
    t = np.arange(n, dtype=np.float32) / AUDIO_SR
    attack = np.minimum(1.0, t / 0.006)
    decay = np.exp(-t * 11.5)
    body = (
        np.sin(2.0 * np.pi * freq_hz * t)
        + 0.35 * np.sin(2.0 * np.pi * freq_hz * 2.0 * t) * np.exp(-t * 18.0)
        + 0.14 * np.sin(2.0 * np.pi * freq_hz * 4.0 * t) * np.exp(-t * 32.0)
    )
    return (amp * attack * decay * body).astype(np.float32)


def _synth_boing(f0: float = 220.0, f1: float = 520.0, dur_s: float = 0.24, amp: float = 0.28) -> np.ndarray:
    """Synthesize a bouncy cartoon spring pop sound."""
    n = int(AUDIO_SR * dur_s)
    t = np.arange(n, dtype=np.float32) / AUDIO_SR
    freq = f0 + (f1 - f0) * (1.0 - np.exp(-t * 10.0)) + 28.0 * np.sin(2.0 * np.pi * 16.0 * t)
    phase = 2.0 * np.pi * np.cumsum(freq) / AUDIO_SR
    env = np.minimum(1.0, t / 0.008) * np.exp(-t * 9.0)
    return (amp * env * np.sin(phase)).astype(np.float32)


def _synth_sparkle(base_hz: float = 880.0, dur_s: float = 0.55, amp: float = 0.22) -> np.ndarray:
    """Synthesize a twinkling fairy sparkle arpeggio chime."""
    out = np.zeros(int(AUDIO_SR * dur_s), dtype=np.float32)
    ratios = (1.0, 1.25, 1.5, 2.0, 2.5)
    for idx, r in enumerate(ratios):
        start = int(idx * 0.065 * AUDIO_SR)
        note = _synth_marimba_note(base_hz * r, dur_s=0.30, amp=amp * 0.65)
        end = min(len(out), start + len(note))
        out[start:end] += note[: end - start]
    return out


def _synth_train_chug(dur_s: float = 4.2, bpm: float = 152.0, amp: float = 0.20) -> np.ndarray:
    """Synthesize a rhythmic steam-train chuff-chuff-chuff groove."""
    rng = np.random.default_rng(42)
    n = int(AUDIO_SR * dur_s)
    out = np.zeros(n, dtype=np.float32)
    step_s = 60.0 / bpm / 2.0
    t_step = 0.0
    beat_idx = 0
    while t_step < dur_s - 0.15:
        accent = 1.35 if beat_idx % 4 == 0 else (1.05 if beat_idx % 2 == 0 else 0.72)
        puff_n = int(AUDIO_SR * 0.14)
        t = np.arange(puff_n, dtype=np.float32) / AUDIO_SR
        noise = rng.normal(0.0, 1.0, puff_n).astype(np.float32)
        # Gentle low-pass smoothing for warm steam puff
        kernel = np.ones(18, dtype=np.float32) / 18.0
        soft_noise = np.convolve(noise, kernel, mode="same")
        env = np.minimum(1.0, t / 0.015) * np.exp(-t * 19.0)
        puff = amp * accent * env * soft_noise * 2.2
        s0 = int(t_step * AUDIO_SR)
        s1 = min(n, s0 + puff_n)
        out[s0:s1] += puff[: s1 - s0]
        t_step += step_s
        beat_idx += 1
    return out


def _synth_train_whistle(dur_s: float = 0.65, amp: float = 0.24) -> np.ndarray:
    """Synthesize a cheerful dual-tone wooden toy train whistle."""
    n = int(AUDIO_SR * dur_s)
    t = np.arange(n, dtype=np.float32) / AUDIO_SR
    env = np.minimum(1.0, t / 0.03) * np.minimum(1.0, np.maximum(0.0, (dur_s - t) / 0.08))
    tone = (
        0.55 * np.sin(2.0 * np.pi * 587.33 * t)
        + 0.45 * np.sin(2.0 * np.pi * 739.99 * t)
        + 0.22 * np.sin(2.0 * np.pi * 880.00 * t)
    )
    return (amp * env * tone).astype(np.float32)


def _mix_stereo_track(
    notes_hz: list[float],
    sfx_events: list[tuple[float, np.ndarray, float]],
    voice_events: list[tuple[float, Path]],
) -> np.ndarray:
    """Compose a 44.1kHz stereo soundtrack with music ducking behind voices."""
    total_n = int(AUDIO_SR * DURATION_S)
    music = np.zeros(total_n, dtype=np.float32)

    step_s = 0.25
    t = 0.0
    idx = 0
    while t < DURATION_S - 0.25:
        freq = notes_hz[idx % len(notes_hz)]
        note = _synth_marimba_note(freq, dur_s=0.32, amp=0.14)
        s0 = int(t * AUDIO_SR)
        s1 = min(total_n, s0 + len(note))
        music[s0:s1] += note[: s1 - s0]
        t += step_s
        idx += 1

    sfx_l = np.zeros(total_n, dtype=np.float32)
    sfx_r = np.zeros(total_n, dtype=np.float32)
    for t_s, arr, pan in sfx_events:
        s0 = int(max(0.0, t_s) * AUDIO_SR)
        if s0 >= total_n:
            continue
        s1 = min(total_n, s0 + len(arr))
        chunk = arr[: s1 - s0]
        l_gain = math.sqrt(max(0.0, min(1.0, 0.5 * (1.0 - pan))))
        r_gain = math.sqrt(max(0.0, min(1.0, 0.5 * (1.0 + pan))))
        sfx_l[s0:s1] += chunk * l_gain * 1.25
        sfx_r[s0:s1] += chunk * r_gain * 1.25

    voice = np.zeros(total_n, dtype=np.float32)
    voice_mask = np.ones(total_n, dtype=np.float32)
    prev_end_s = -1.0
    for t_s, path in voice_events:
        if not path.is_file():
            continue
        arr = _load_audio_mono_44k(path)
        if len(arr) == 0:
            continue
        peak = float(np.max(np.abs(arr)))
        if peak > 1e-4:
            arr = arr * (0.72 / peak)
        scheduled_s = max(t_s, prev_end_s + 0.40) if prev_end_s >= 0.0 else t_s
        s0 = int(max(0.0, scheduled_s) * AUDIO_SR)
        if s0 >= total_n:
            continue
        s1 = min(total_n, s0 + len(arr))
        voice[s0:s1] += arr[: s1 - s0]
        voice_mask[s0:s1] = 0.35
        prev_end_s = s1 / AUDIO_SR
        print(f"  [voice] {path.name}: {scheduled_s:.2f}s..{prev_end_s:.2f}s", flush=True)

    # Smooth ducking envelope over 60ms
    win = int(AUDIO_SR * 0.06)
    smooth_mask = np.convolve(voice_mask, np.ones(win, dtype=np.float32) / win, mode="same")

    left = music * smooth_mask + sfx_l * (0.55 + 0.45 * smooth_mask) + voice * 0.95
    right = music * smooth_mask + sfx_r * (0.55 + 0.45 * smooth_mask) + voice * 0.95

    stereo = np.stack([left, right], axis=1)
    max_amp = float(np.max(np.abs(stereo)))
    if max_amp > 0.85:
        stereo *= 0.85 / max_amp
    return stereo


# ---------------------------------------------------------------------------
# Sprite & vector helpers for playful Sesame-Street visuals
# ---------------------------------------------------------------------------

def _make_stage_backdrop(top_rgb: tuple[int, int, int], bot_rgb: tuple[int, int, int], curtain_rgb: tuple[int, int, int]) -> Image.Image:
    """Create a rich 1280x720 theatrical storybook stage backdrop."""
    y = np.linspace(0.0, 1.0, HEIGHT, dtype=np.float32)[:, None, None]
    x = np.linspace(-1.0, 1.0, WIDTH, dtype=np.float32)[None, :, None]
    top = np.array(top_rgb, dtype=np.float32)[None, None, :]
    bot = np.array(bot_rgb, dtype=np.float32)[None, None, :]
    grad = top * (1.0 - y) + bot * y
    # Soft warm stage spotlight in center
    radial = np.exp(-(x**2 * 1.4 + ((y - 0.52) * 2.1) ** 2))
    grad = grad + radial * 36.0
    bg = Image.fromarray(np.clip(grad, 0, 255).astype(np.uint8), mode="RGB")
    draw = ImageDraw.Draw(bg)

    # Warm wooden floor band at bottom
    draw.rectangle([0, HEIGHT - 104, WIDTH, HEIGHT], fill=(224, 178, 126))
    draw.rectangle([0, HEIGHT - 104, WIDTH, HEIGHT - 96], fill=(196, 144, 92))
    for px in range(0, WIDTH, 160):
        draw.line([(px, HEIGHT - 96), (px - 24, HEIGHT)], fill=(194, 142, 90), width=3)

    # Top scalloped theater curtain valence
    dark_curtain = tuple(max(0, c - 34) for c in curtain_rgb)
    for cx in range(-40, WIDTH + 80, 110):
        draw.ellipse([cx, -42, cx + 130, 62], fill=dark_curtain)
        draw.ellipse([cx + 4, -46, cx + 126, 54], fill=curtain_rgb)
    draw.rectangle([0, 0, WIDTH, 18], fill=dark_curtain)

    # Side curtain drapes
    for side in (0, 1):
        pts = (
            [(0, 0), (88, 0), (62, HEIGHT - 104), (0, HEIGHT - 104)]
            if side == 0
            else [(WIDTH, 0), (WIDTH - 88, 0), (WIDTH - 62, HEIGHT - 104), (WIDTH, HEIGHT - 104)]
        )
        draw.polygon(pts, fill=curtain_rgb)
    return bg


def _draw_twinkle_stars(draw: ImageDraw.ImageDraw, t: float, seed: int = 7) -> None:
    rng = np.random.default_rng(seed)
    xs = rng.integers(120, WIDTH - 120, size=14)
    ys = rng.integers(85, HEIGHT - 200, size=14)
    phases = rng.uniform(0, 2 * math.pi, size=14)
    for sx, sy, ph in zip(xs, ys, phases):
        pulse = 0.5 + 0.5 * math.sin(t * 3.4 + float(ph))
        r = int(4 + 6 * pulse)
        col = (255, 246, 185) if pulse > 0.5 else (255, 255, 235)
        draw.polygon(
            [
                (sx, sy - r),
                (sx + r * 0.3, sy - r * 0.3),
                (sx + r, sy),
                (sx + r * 0.3, sy + r * 0.3),
                (sx, sy + r),
                (sx - r * 0.3, sy + r * 0.3),
                (sx - r, sy),
                (sx - r * 0.3, sy - r * 0.3),
            ],
            fill=col,
        )


def _make_letter_sprite(
    text: str,
    fill_rgb: tuple[int, int, int],
    font_size: int = 220,
    outline_rgb: tuple[int, int, int] = (255, 252, 244),
    border_rgb: tuple[int, int, int] = (54, 42, 68),
) -> Image.Image:
    """Render a crisp 2x supersampled cutout letter sticker sprite."""
    font = _load_font(font_size * 2, bold=True)
    tmp = Image.new("RGBA", (10, 10), (0, 0, 0, 0))
    d_tmp = ImageDraw.Draw(tmp)
    bbox = d_tmp.textbbox((0, 0), text, font=font, stroke_width=24)
    pad = 48
    w = (bbox[2] - bbox[0]) + pad * 2
    h = (bbox[3] - bbox[1]) + pad * 2
    hi = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(hi)
    ox = pad - bbox[0]
    oy = pad - bbox[1]
    # Drop shadow
    draw.text((ox + 8, oy + 12), text, font=font, fill=(30, 20, 45, 70), stroke_width=24, stroke_fill=(30, 20, 45, 70))
    # Outer dark border
    draw.text((ox, oy), text, font=font, fill=border_rgb, stroke_width=24, stroke_fill=border_rgb)
    # Thick white cutout border
    draw.text((ox, oy), text, font=font, fill=outline_rgb, stroke_width=16, stroke_fill=outline_rgb)
    # Bright colored body
    draw.text((ox, oy), text, font=font, fill=fill_rgb, stroke_width=2, stroke_fill=fill_rgb)
    return hi.resize((w // 2, h // 2), Image.Resampling.LANCZOS)


def _paste_character_letter(
    canvas: Image.Image,
    sprite: Image.Image,
    cx: float,
    cy: float,
    *,
    scale_x: float = 1.0,
    scale_y: float = 1.0,
    angle_deg: float = 0.0,
    look_dx: float = 0.0,
    look_dy: float = 0.0,
    mouth_open: float = 0.0,
    eyes: bool = True,
    alpha: float = 1.0,
    eye_offset_y: float = -0.06,
) -> None:
    """Composite a bouncy cutout letter with tracking googly eyes and expressive mouth."""
    sw = max(8, int(sprite.width * scale_x))
    sh = max(8, int(sprite.height * scale_y))
    scaled = sprite.resize((sw, sh), Image.Resampling.BICUBIC)
    if alpha < 0.999:
        r, g, b, a = scaled.split()
        a = a.point(lambda p: int(p * alpha))
        scaled = Image.merge("RGBA", (r, g, b, a))
    if abs(angle_deg) > 0.2:
        scaled = scaled.rotate(angle_deg, resample=Image.Resampling.BICUBIC, expand=True)

    px = int(cx - scaled.width / 2)
    py = int(cy - scaled.height / 2)
    canvas.paste(scaled, (px, py), scaled)

    if not eyes:
        return

    draw = ImageDraw.Draw(canvas)
    eye_y = cy + sh * eye_offset_y
    sep = min(22.0, sw * 0.16)
    er = max(13.0, min(19.0, sw * 0.14))
    for ex in (cx - sep, cx + sep):
        draw.ellipse([ex - er, eye_y - er * 1.12, ex + er, eye_y + er * 1.12], fill=(255, 255, 255), outline=(45, 35, 58), width=3)
        pr = er * 0.48
        px_c = ex + max(-er * 0.34, min(er * 0.34, look_dx * er * 0.36))
        py_c = eye_y + max(-er * 0.32, min(er * 0.32, look_dy * er * 0.32))
        draw.ellipse([px_c - pr, py_c - pr, px_c + pr, py_c + pr], fill=(32, 26, 44))
        draw.ellipse([px_c - pr * 0.45, py_c - pr * 0.55, px_c - pr * 0.05, py_c - pr * 0.15], fill=(255, 255, 255))

    # Cheerful talking/smiling mouth below eyes
    my = eye_y + er * 1.55
    mw = er * 0.95
    if mouth_open > 0.15:
        mh = er * (0.45 + 0.55 * min(1.0, mouth_open))
        draw.ellipse([cx - mw, my - mh * 0.5, cx + mw, my + mh], fill=(170, 34, 66), outline=(45, 35, 58), width=3)
        draw.chord([cx - mw * 0.65, my, cx + mw * 0.65, my + mh * 0.95], 0, 180, fill=(255, 130, 150))
    else:
        draw.arc([cx - mw, my - er * 0.4, cx + mw, my + er * 0.55], 15, 165, fill=(45, 35, 58), width=4)


def _draw_tie_bar(draw: ImageDraw.ImageDraw, x0: float, x1: float, y: float, color: tuple[int, int, int] = (255, 175, 45)) -> None:
    """Draw a Reading.com style digraph tie-bar arc + shared phoneme dot underneath."""
    draw.arc([x0, y - 12, x1, y + 26], 15, 165, fill=color, width=8)
    mx = (x0 + x1) / 2.0
    draw.ellipse([mx - 10, y + 32, mx + 10, y + 52], fill=color, outline=(54, 42, 68), width=3)


def _draw_dotted_magic_arc(
    draw: ImageDraw.ImageDraw,
    x_from: float,
    x_to: float,
    y_base: float,
    progress: float,
    color: tuple[int, int, int] = (255, 214, 72),
    arc_height: float = 140.0,
) -> None:
    """Draw an animated curved dotted Magic-e arc from silent e back to target vowel a."""
    steps = 16
    max_step = int(steps * max(0.0, min(1.0, progress)))
    for i in range(max_step + 1):
        u = i / steps
        x = x_from + (x_to - x_from) * u
        y = y_base - math.sin(math.pi * u) * arc_height
        r = max(4, int(arc_height * 0.055)) if i < max_step else max(6, int(arc_height * 0.08))
        draw.ellipse([x - r, y - r, x + r, y + r], fill=color, outline=(255, 255, 255), width=2)


def _draw_word_card(
    canvas: Image.Image,
    font: ImageFont.FreeTypeFont,
    word: str,
    highlight_span: tuple[int, int] | None,
    cx: float,
    cy: float,
    scale: float = 1.0,
    accent: tuple[int, int, int] = (255, 140, 66),
    macron_idx: int | None = None,
) -> None:
    """Draw a floating Reading.com phonics word card with tie-bar / dots / Magic-e arc strictly inside the card."""
    w = int(440 * scale)
    h = int((210 if macron_idx is not None else 175) * scale)
    x0, y0 = int(cx - w / 2), int(cy - h / 2)
    draw = ImageDraw.Draw(canvas)
    draw.rounded_rectangle([x0 + 6, y0 + 8, x0 + w + 6, y0 + h + 8], radius=34, fill=(35, 25, 50))
    draw.rounded_rectangle([x0, y0, x0 + w, y0 + h], radius=34, fill=(255, 251, 240), outline=accent, width=6)

    disp = word
    if macron_idx is not None and 0 <= macron_idx < len(word) and word[macron_idx] == "a":
        disp = word[:macron_idx] + "ā" + word[macron_idx + 1 :]

    bbox = draw.textbbox((0, 0), disp, font=font)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]
    tx = cx - tw / 2 - bbox[0]
    y_shift = (8 if macron_idx is not None else -12) * scale
    ty = cy - th / 2 - bbox[1] + y_shift

    cur_x = tx
    char_boxes: list[tuple[float, float]] = []
    for idx, ch in enumerate(disp):
        cw = draw.textlength(ch, font=font)
        in_hi = highlight_span is not None and highlight_span[0] <= idx < highlight_span[1]
        is_silent = macron_idx is not None and idx == len(disp) - 1 and ch == "e"
        col = accent if in_hi else ((155, 150, 172) if is_silent else (48, 42, 68))
        draw.text((cur_x, ty), ch, font=font, fill=col)
        char_boxes.append((cur_x, cur_x + cw))
        cur_x += cw

    dot_y = cy + (52 if macron_idx is not None else 44) * scale
    if highlight_span is not None:
        hx0 = char_boxes[highlight_span[0]][0]
        hx1 = char_boxes[highlight_span[1] - 1][1]
        if highlight_span[1] - highlight_span[0] >= 2:
            # Digraph tie-bar only when spanning 2+ characters (never under single ā)
            draw.line([(hx0 + 4, dot_y - 10), (hx1 - 4, dot_y - 10)], fill=accent, width=6)
            _draw_tie_bar(draw, hx0, hx1, dot_y - 12, color=accent)
        else:
            # Single long vowel highlight underline + dot
            draw.line([(hx0 + 4, dot_y - 10), (hx1 - 4, dot_y - 10)], fill=accent, width=6)
            mx = (hx0 + hx1) / 2.0
            draw.ellipse([mx - 8, dot_y + 12, mx + 8, dot_y + 28], fill=accent, outline=(54, 42, 68), width=2)

    if macron_idx is not None and len(char_boxes) >= 4 and scale > 0.35:
        arc_base = y0 + 46 * scale
        _draw_dotted_magic_arc(
            draw,
            (char_boxes[-1][0] + char_boxes[-1][1]) / 2,
            (char_boxes[macron_idx][0] + char_boxes[macron_idx][1]) / 2,
            arc_base,
            1.0,
            color=accent,
            arc_height=26.0 * scale,
        )


def _draw_sail_ship_icon(draw: ImageDraw.ImageDraw, cx: float, cy: float, bob: float = 0.0) -> None:
    y = cy + bob
    draw.polygon([(cx - 75, y), (cx + 75, y), (cx + 50, y + 42), (cx - 50, y + 42)], fill=(230, 74, 74), outline=(54, 42, 68), width=4)
    draw.line([(cx, y), (cx, y - 82)], fill=(120, 82, 50), width=6)
    draw.polygon([(cx + 4, y - 76), (cx + 58, y - 14), (cx + 4, y - 14)], fill=(255, 250, 236), outline=(54, 42, 68), width=3)
    draw.polygon([(cx - 4, y - 64), (cx - 46, y - 14), (cx - 4, y - 14)], fill=(255, 218, 108), outline=(54, 42, 68), width=3)


def _draw_pink_fish_icon(draw: ImageDraw.ImageDraw, cx: float, cy: float, swim: float = 0.0) -> None:
    y = cy + swim
    draw.polygon([(cx - 70, y), (cx - 102, y - 28), (cx - 102, y + 28)], fill=(255, 118, 168), outline=(54, 42, 68), width=4)
    draw.ellipse([cx - 72, y - 42, cx + 62, y + 42], fill=(255, 146, 186), outline=(54, 42, 68), width=4)
    draw.ellipse([cx + 18, y - 18, cx + 38, y + 2], fill=(255, 255, 255), outline=(54, 42, 68), width=3)
    draw.ellipse([cx + 26, y - 12, cx + 34, y - 4], fill=(32, 26, 44))
    draw.arc([cx + 10, y + 4, cx + 44, y + 24], 15, 165, fill=(54, 42, 68), width=4)


def _draw_cap_icon(draw: ImageDraw.ImageDraw, cx: float, cy: float) -> None:
    draw.chord([cx - 58, cy - 36, cx + 58, cy + 44], 180, 360, fill=(232, 74, 74), outline=(54, 42, 68), width=4)
    draw.chord([cx + 12, cy - 8, cx + 96, cy + 24], 180, 360, fill=(204, 48, 56), outline=(54, 42, 68), width=4)
    draw.ellipse([cx - 8, cy - 42, cx + 8, cy - 28], fill=(255, 214, 72), outline=(54, 42, 68), width=3)


def _draw_cape_icon(draw: ImageDraw.ImageDraw, cx: float, cy: float, t: float) -> None:
    wave = math.sin(t * 8.0) * 14.0
    draw.polygon(
        [
            (cx - 26, cy - 44),
            (cx + 26, cy - 44),
            (cx + 88, cy + 52 + wave),
            (cx + 22, cy + 40 - wave * 0.5),
            (cx - 46, cy + 58 + wave * 0.7),
        ],
        fill=(228, 58, 72),
        outline=(54, 42, 68),
        width=4,
    )
    draw.arc([cx - 28, cy - 52, cx + 28, cy - 30], 0, 180, fill=(255, 214, 72), width=6)


# ---------------------------------------------------------------------------
# Episode 1: sh.mp4 ("S + H = Sh!")
# ---------------------------------------------------------------------------

def render_sh_video(client, out_path: Path) -> None:
    bg = _make_stage_backdrop((214, 246, 250), (255, 246, 224), (218, 72, 92))
    spr_s = _make_letter_sprite("s", (244, 96, 134), font_size=210)
    spr_h = _make_letter_sprite("h", (66, 158, 232), font_size=210)
    spr_sh = _make_letter_sprite("sh", (46, 188, 172), font_size=230)
    card_font = _load_font(86, bold=True)
    title_font = _load_font(44, bold=True)

    cue_1 = _ensure_cue_mp3(client, "sh_cue_1", "Watch S and H sneak together!")

    rng = np.random.default_rng(11)
    bubbles = [
        (rng.uniform(220, 1060), rng.uniform(140, 520), rng.uniform(18, 42), rng.uniform(0.7, 1.5), rng.uniform(0, 6.28))
        for _ in range(18)
    ]

    def draw_frame(idx: int) -> Image.Image:
        t = idx / FPS
        frame = bg.copy()
        draw = ImageDraw.Draw(frame)
        _draw_twinkle_stars(draw, t, seed=11)

        # Header banner pill
        draw.rounded_rectangle([390, 26, 890, 90], radius=32, fill=(255, 252, 244), outline=(46, 188, 172), width=5)
        draw.text((640, 58), "s + h = sh", font=title_font, fill=(48, 42, 68), anchor="mm")

        if t < 5.6:
            # Phase 1: s and h bounce in and sneak together
            s_enter = _ease_out_back(t / 0.7)
            h_enter = _ease_out_back((t - 1.1) / 0.7) if t >= 1.1 else 0.0
            sneak = _ease_in_out((t - 2.8) / 2.6) if t >= 2.8 else 0.0

            sx_pos = 340 + sneak * 235
            hx_pos = 940 - sneak * 235
            s_hop = abs(math.sin(t * 7.0)) * (26.0 if t < 2.8 else 14.0)
            h_hop = abs(math.sin(t * 7.0 + 1.2)) * (26.0 if t < 2.8 else 14.0)

            if s_enter > 0.01:
                mouth_s = 1.0 if (0.5 <= t <= 1.1) else 0.0
                _paste_character_letter(
                    frame,
                    spr_s,
                    sx_pos,
                    410 - s_hop - (1.0 - s_enter) * 180,
                    scale_x=1.0 + 0.08 * math.sin(t * 7.0),
                    scale_y=1.0 - 0.08 * math.sin(t * 7.0),
                    angle_deg=math.sin(t * 8.0) * 6.0 if t >= 2.8 else 0.0,
                    look_dx=1.0 if t >= 2.6 else 0.2,
                    mouth_open=mouth_s,
                    eye_offset_y=-0.10,
                )
            if h_enter > 0.01:
                mouth_h = 1.0 if (1.6 <= t <= 2.2) else 0.0
                _paste_character_letter(
                    frame,
                    spr_h,
                    hx_pos,
                    385 - h_hop - (1.0 - h_enter) * 180,
                    scale_x=1.0 + 0.08 * math.sin(t * 7.0 + 1.2),
                    scale_y=1.0 - 0.08 * math.sin(t * 7.0 + 1.2),
                    angle_deg=-math.sin(t * 8.0) * 6.0 if t >= 2.8 else 0.0,
                    look_dx=-1.0 if t >= 2.6 else -0.2,
                    mouth_open=mouth_h,
                    eye_offset_y=0.05,
                )
        elif t < 9.8:
            # Phase 2: Fuse into glowing sh with quiet bubbles!
            pop_u = _ease_out_back((t - 5.6) / 0.45)
            squash = 1.0 + 0.22 * math.exp(-(t - 5.6) * 4.5) * math.cos((t - 5.6) * 14.0)
            cx_sh, cy_sh = 640.0, 385.0 - abs(math.sin((t - 5.6) * 3.0)) * 18.0
            # Expanding fusion glow ring
            if t < 6.4:
                ring_r = 40 + (t - 5.6) * 440
                draw.ellipse([cx_sh - ring_r, cy_sh - ring_r, cx_sh + ring_r, cy_sh + ring_r], outline=(255, 214, 72), width=8)

            _paste_character_letter(
                frame,
                spr_sh,
                cx_sh,
                cy_sh,
                scale_x=pop_u * squash,
                scale_y=pop_u / max(0.7, squash),
                mouth_open=0.7 if (6.1 <= t <= 6.8 or 8.0 <= t <= 8.7) else 0.0,
                eye_offset_y=-0.02,
            )
            _draw_tie_bar(draw, 485, 795, 535, color=(255, 175, 45))

            # Floating translucent rainbow bubbles
            for bx, by0, br, spd, ph in bubbles:
                by = (by0 - (t - 5.6) * 90.0 * spd) % 520 + 80
                bx_wob = bx + math.sin(t * 3.0 + ph) * 18.0
                draw.ellipse([bx_wob - br, by - br, bx_wob + br, by + br], outline=(120, 215, 245), width=4)
                draw.arc([bx_wob - br * 0.65, by - br * 0.65, bx_wob + br * 0.65, by + br * 0.65], 200, 260, fill=(255, 255, 255), width=3)
        else:
            # Phase 3: Showcase cards ('ship', 'fish') and celebratory finale
            _paste_character_letter(frame, spr_sh, 290, 370 - abs(math.sin(t * 5.0)) * 14.0, scale_x=0.88, scale_y=0.88, eye_offset_y=-0.02)
            _draw_tie_bar(draw, 165, 415, 505, color=(255, 175, 45))

            if t < 11.6:
                u = _ease_out_back((t - 9.8) / 0.45)
                _draw_word_card(frame, card_font, "ship", (0, 2), 860, 440, scale=u, accent=(46, 188, 172))
                _draw_sail_ship_icon(draw, 860, 250, bob=math.sin(t * 6.0) * 10.0)
            elif t < 13.4:
                u = _ease_out_back((t - 11.6) / 0.45)
                _draw_word_card(frame, card_font, "fish", (2, 4), 860, 440, scale=u, accent=(244, 96, 134))
                _draw_pink_fish_icon(draw, 860, 255, swim=math.sin(t * 7.0) * 10.0)
            else:
                u = _ease_out_back((t - 13.4) / 0.4)
                _draw_word_card(frame, card_font, "wish", (2, 4), 860, 400, scale=u, accent=(120, 110, 235))

        return frame

    notes = [523.25, 659.25, 783.99, 1046.50, 783.99, 659.25, 587.33, 698.46]
    sfx = [
        (0.45, _synth_boing(260, 520), -0.5),
        (1.55, _synth_boing(240, 490), 0.5),
        (5.58, _synth_sparkle(784.0), 0.0),
        (9.80, _synth_boing(320, 620), 0.3),
        (11.60, _synth_boing(320, 620), 0.3),
    ]
    voices = [
        (0.45, AUDIO_DIR / "phonemes" / "s.mp3"),
        (1.55, AUDIO_DIR / "phonemes" / "h.mp3"),
        (2.65, cue_1),
        (6.10, AUDIO_DIR / "phonemes" / "sh.mp3"),
        (7.90, AUDIO_DIR / "phonemes" / "sh.mp3"),
        (9.90, AUDIO_DIR / "words" / "ship.mp3"),
        (11.70, AUDIO_DIR / "words" / "fish.mp3"),
        (13.50, AUDIO_DIR / "words" / "wish.mp3"),
    ]
    stereo = _mix_stereo_track(notes, sfx, voices)
    _encode_video(draw_frame, stereo, out_path, "sh")


# ---------------------------------------------------------------------------
# Episode 2: a_e.mp4 ("Magic E Makes A Say Ā!")
# ---------------------------------------------------------------------------

def render_ae_video(client, out_path: Path) -> None:
    bg = _make_stage_backdrop((236, 224, 252), (255, 244, 218), (156, 86, 206))
    spr_c = _make_letter_sprite("c", (68, 168, 226), font_size=195)
    spr_a = _make_letter_sprite("a", (245, 134, 62), font_size=195)
    spr_a_macron = _make_letter_sprite("ā", (245, 168, 32), font_size=195)
    spr_p = _make_letter_sprite("p", (94, 194, 128), font_size=195)
    spr_e = _make_letter_sprite("e", (222, 76, 178), font_size=195)
    card_font = _load_font(86, bold=True)
    title_font = _load_font(44, bold=True)

    cue_1 = _ensure_cue_mp3(client, "ae_cue_1", "Here comes Magic E!")
    cue_2 = _ensure_cue_mp3(client, "ae_cue_2", "Magic E makes A say A!")

    def draw_frame(idx: int) -> Image.Image:
        t = idx / FPS
        frame = bg.copy()
        draw = ImageDraw.Draw(frame)
        _draw_twinkle_stars(draw, t, seed=22)

        draw.rounded_rectangle([320, 26, 960, 90], radius=32, fill=(255, 252, 244), outline=(156, 86, 206), width=5)
        draw.text((640, 58), "Magic e: cap → cāpe", font=title_font, fill=(48, 42, 68), anchor="mm")

        if t < 11.25:
            shift = _ease_in_out((t - 3.6) / 1.0) if t >= 3.6 else 0.0
            cx_c = 440 - shift * 95
            cx_a = 620 - shift * 95
            cx_p = 800 - shift * 95

            u_c = _ease_out_back(t / 0.5)
            u_a = _ease_out_back((t - 0.5) / 0.5) if t >= 0.5 else 0.0
            u_p = _ease_out_back((t - 1.0) / 0.5) if t >= 1.0 else 0.0

            magic_hit = t >= 6.80
            if u_c > 0.01:
                _paste_character_letter(frame, spr_c, cx_c, 430 - (1.0 - u_c) * 160, eye_offset_y=-0.04)
            if u_a > 0.01:
                bounce_a = abs(math.sin((t - 6.80) * 8.0)) * 22.0 if magic_hit else 0.0
                _paste_character_letter(
                    frame,
                    spr_a_macron if magic_hit else spr_a,
                    cx_a,
                    (408 if magic_hit else 430) - bounce_a - (1.0 - u_a) * 160,
                    scale_x=1.08 if magic_hit else 1.0,
                    scale_y=1.08 if magic_hit else 1.0,
                    mouth_open=0.8 if (6.8 <= t <= 8.5 or 10.5 <= t <= 11.1) else 0.0,
                    eye_offset_y=0.04 if magic_hit else -0.04,
                )
            if u_p > 0.01:
                _paste_character_letter(frame, spr_p, cx_p, 448 - (1.0 - u_p) * 160, eye_offset_y=-0.12)

            # Cap icon before magic zap, morphs into red superhero cape!
            if 1.5 <= t < 6.80:
                _draw_cap_icon(draw, 620, 210 + math.sin(t * 4.0) * 6.0)
            elif magic_hit:
                _draw_cape_icon(draw, cx_a + 90, 215, t)

            # Magic e swooping in from right with fairy wing & wand
            if t >= 3.6:
                fly_u = _ease_out_back((t - 3.6) / 1.6)
                ex = 1190 + (900 - 1190) * fly_u + math.sin(fly_u * 2 * math.pi) * 45.0
                ey = 150 + (430 - 150) * fly_u - math.sin(fly_u * math.pi) * 90.0
                # Fairy wings behind Magic e
                wing_flap = math.sin(t * 22.0) * 14.0
                draw.ellipse([ex - 88, ey - 55 + wing_flap * 0.4, ex - 12, ey + 5], fill=(228, 244, 255), outline=(156, 86, 206), width=3)
                draw.ellipse([ex + 12, ey - 55 + wing_flap * 0.4, ex + 88, ey + 5], fill=(228, 244, 255), outline=(156, 86, 206), width=3)
                _paste_character_letter(
                    frame,
                    spr_e,
                    ex,
                    ey,
                    alpha=0.72 if magic_hit else 1.0,
                    look_dx=-0.8,
                    mouth_open=0.6 if (3.7 <= t <= 5.5) else 0.0,
                    eye_offset_y=-0.06,
                )
                # Star wand
                draw.line([(ex + 54, ey + 15), (ex + 96, ey - 44)], fill=(180, 128, 62), width=6)
                draw.ellipse([ex + 82, ey - 60, ex + 112, ey - 30], fill=(255, 224, 72), outline=(218, 146, 32), width=3)

            # Rainbow Magic-e arc shooting from e to a
            if t >= 6.05:
                arc_p = (t - 6.05) / 0.85
                _draw_dotted_magic_arc(draw, 900, cx_a, 340, arc_p, color=(255, 198, 52))
        else:
            # Phase 3: Encore Magic-e word cards ('cake', 'lake')
            _paste_character_letter(frame, spr_a_macron, 265, 360 - abs(math.sin(t * 5.0)) * 14.0, scale_x=0.92, scale_y=0.92, eye_offset_y=0.04)
            _paste_character_letter(frame, spr_e, 415, 385, scale_x=0.76, scale_y=0.76, alpha=0.72, eye_offset_y=-0.06)
            _draw_dotted_magic_arc(draw, 415, 265, 285, 1.0, color=(255, 198, 52))

            if t < 13.10:
                u = _ease_out_back((t - 11.25) / 0.40)
                _draw_word_card(frame, card_font, "cake", (1, 2), 880, 420, scale=u, accent=(222, 76, 178), macron_idx=1)
            else:
                u = _ease_out_back((t - 13.10) / 0.40)
                _draw_word_card(frame, card_font, "lake", (1, 2), 880, 420, scale=u, accent=(68, 168, 226), macron_idx=1)

        return frame

    notes = [587.33, 698.46, 880.00, 1046.50, 880.00, 783.99, 698.46, 587.33]
    sfx = [
        (0.05, _synth_boing(280, 520), -0.4),
        (0.55, _synth_boing(300, 560), 0.0),
        (1.05, _synth_boing(320, 600), 0.4),
        (3.65, _synth_sparkle(740.0), 0.5),
        (6.80, _synth_sparkle(987.77), 0.0),
    ]
    voices = [
        (1.65, AUDIO_DIR / "words" / "cap.mp3"),
        (3.70, cue_1),
        (6.25, cue_2),
        (10.55, AUDIO_DIR / "words" / "cape.mp3"),
        (11.50, AUDIO_DIR / "words" / "cake.mp3"),
        (13.35, AUDIO_DIR / "words" / "lake.mp3"),
    ]
    stereo = _mix_stereo_track(notes, sfx, voices)
    _encode_video(draw_frame, stereo, out_path, "a_e")


# ---------------------------------------------------------------------------
# Episode 3: ch.mp4 ("C + H = Ch!")
# ---------------------------------------------------------------------------

def render_ch_video(client, out_path: Path) -> None:
    bg = _make_stage_backdrop((255, 240, 206), (255, 225, 198), (224, 92, 54))
    spr_c = _make_letter_sprite("c", (245, 164, 34), font_size=210)
    spr_h = _make_letter_sprite("h", (64, 184, 128), font_size=210)
    spr_ch = _make_letter_sprite("ch", (236, 98, 52), font_size=210)
    card_font = _load_font(86, bold=True)
    title_font = _load_font(44, bold=True)

    cue_1 = _ensure_cue_mp3(client, "ch_cue_1", "C and H ride the choo-choo train!")

    def draw_train(draw: ImageDraw.ImageDraw, tx: float, ty: float, wheel_ang: float, bob: float) -> None:
        # Railroad ties
        for rx in range(0, WIDTH, 68):
            draw.rectangle([rx, HEIGHT - 114, rx + 42, HEIGHT - 102], fill=(134, 88, 52))
        draw.line([(0, HEIGHT - 114), (WIDTH, HEIGHT - 114)], fill=(96, 88, 102), width=6)

        y = ty + bob
        # Boiler & cab
        draw.rounded_rectangle([tx - 190, y - 40, tx + 160, y + 70], radius=24, fill=(56, 134, 218), outline=(54, 42, 68), width=5)
        draw.rounded_rectangle([tx - 190, y - 140, tx - 30, y + 60], radius=18, fill=(238, 86, 78), outline=(54, 42, 68), width=5)
        # Smokestack
        draw.polygon([(tx + 70, y - 40), (tx + 120, y - 40), (tx + 135, y - 115), (tx + 55, y - 115)], fill=(250, 194, 48), outline=(54, 42, 68), width=5)
        # Cowcatcher
        draw.polygon([(tx + 160, y + 10), (tx + 215, y + 72), (tx + 160, y + 72)], fill=(250, 194, 48), outline=(54, 42, 68), width=5)
        # Wheels
        for wx in (tx - 135, tx - 35, tx + 85):
            wy = y + 74
            draw.ellipse([wx - 34, wy - 34, wx + 34, wy + 34], fill=(246, 200, 62), outline=(54, 42, 68), width=5)
            dx = math.cos(wheel_ang) * 26.0
            dy = math.sin(wheel_ang) * 26.0
            draw.line([(wx - dx, wy - dy), (wx + dx, wy + dy)], fill=(54, 42, 68), width=5)
            draw.ellipse([wx - 9, wy - 9, wx + 9, wy + 9], fill=(238, 86, 78))

    def draw_frame(idx: int) -> Image.Image:
        t = idx / FPS
        frame = bg.copy()
        draw = ImageDraw.Draw(frame)
        _draw_twinkle_stars(draw, t, seed=33)

        draw.rounded_rectangle([390, 26, 890, 90], radius=32, fill=(255, 252, 244), outline=(236, 98, 52), width=5)
        draw.text((640, 58), "c + h = ch", font=title_font, fill=(48, 42, 68), anchor="mm")

        if t < 5.6:
            u_c = _ease_out_back(t / 0.65)
            u_h = _ease_out_back((t - 1.1) / 0.65) if t >= 1.1 else 0.0
            join = _ease_in_out((t - 3.0) / 2.3) if t >= 3.0 else 0.0
            cx_c = 340 + join * 225
            cx_h = 940 - join * 225
            if u_c > 0.01:
                _paste_character_letter(frame, spr_c, cx_c, 420 - abs(math.sin(t * 7.0)) * 24.0 - (1.0 - u_c) * 170, look_dx=0.8, mouth_open=0.8 if (0.5 <= t <= 1.1) else 0.0, eye_offset_y=-0.04)
            if u_h > 0.01:
                _paste_character_letter(frame, spr_h, cx_h, 395 - abs(math.sin(t * 7.0 + 1.0)) * 24.0 - (1.0 - u_h) * 170, look_dx=-0.8, mouth_open=0.8 if (1.6 <= t <= 2.2) else 0.0, eye_offset_y=0.05)
        elif t < 10.2:
            # Phase 2: ch rides the choo-choo train across the tracks puffing steam!
            train_u = (t - 5.6) / 4.6
            tx = 280 + train_u * 640
            bob = abs(math.sin(t * 12.0)) * 8.0
            draw_train(draw, tx, 515, wheel_ang=t * 10.0, bob=bob)

            # Puffing steam clouds rising from smokestack
            for p_idx in range(4):
                age = (t - 5.8 - p_idx * 0.95) % 1.9
                if t > 5.8 + p_idx * 0.3:
                    px = tx + 95 - age * 80.0
                    py = 370 - age * 145.0
                    pr = 26 + age * 28.0
                    draw.ellipse([px - pr, py - pr * 0.75, px + pr, py + pr * 0.75], fill=(255, 253, 248), outline=(188, 198, 214), width=3)

            _paste_character_letter(frame, spr_ch, tx - 110, 248 + bob, scale_x=0.72, scale_y=0.72, mouth_open=0.7 if int(t * 2) % 2 == 0 else 0.0, eye_offset_y=-0.02)
            _draw_tie_bar(draw, tx - 210, tx - 10, 336 + bob, color=(250, 194, 48))
        else:
            # Phase 3: ch word boxcars ('chip', 'chop', 'chat')
            draw_train(draw, 250, 515, wheel_ang=t * 7.0, bob=abs(math.sin(t * 9.0)) * 5.0)
            _paste_character_letter(frame, spr_ch, 140, 250, scale_x=0.70, scale_y=0.70, eye_offset_y=-0.02)
            _draw_tie_bar(draw, 45, 235, 336, color=(250, 194, 48))

            if t < 11.7:
                u = _ease_out_back((t - 10.2) / 0.4)
                _draw_word_card(frame, card_font, "chip", (0, 2), 860, 390, scale=u, accent=(236, 98, 52))
            elif t < 13.3:
                u = _ease_out_back((t - 11.7) / 0.4)
                _draw_word_card(frame, card_font, "chop", (0, 2), 860, 390, scale=u, accent=(64, 184, 128))
            else:
                u = _ease_out_back((t - 13.3) / 0.4)
                _draw_word_card(frame, card_font, "chat", (0, 2), 860, 390, scale=u, accent=(245, 164, 34))

        return frame

    notes = [392.00, 493.88, 587.33, 783.99, 587.33, 493.88, 440.00, 523.25]
    sfx = [
        (0.45, _synth_boing(250, 510), -0.5),
        (1.55, _synth_boing(240, 480), 0.5),
        (5.65, _synth_train_whistle(0.65), -0.2),
        (5.90, _synth_train_chug(4.2), 0.0),
        (13.30, _synth_train_whistle(0.55), 0.2),
    ]
    voices = [
        (0.45, AUDIO_DIR / "phonemes" / "c.mp3"),
        (1.55, AUDIO_DIR / "phonemes" / "h.mp3"),
        (2.70, cue_1),
        (6.40, AUDIO_DIR / "phonemes" / "ch.mp3"),
        (7.60, AUDIO_DIR / "phonemes" / "ch.mp3"),
        (8.80, AUDIO_DIR / "phonemes" / "ch.mp3"),
        (10.30, AUDIO_DIR / "words" / "chip.mp3"),
        (11.80, AUDIO_DIR / "words" / "chop.mp3"),
        (13.40, AUDIO_DIR / "words" / "chat.mp3"),
    ]
    stereo = _mix_stereo_track(notes, sfx, voices)
    _encode_video(draw_frame, stereo, out_path, "ch")


# ---------------------------------------------------------------------------
# Episode 4: th.mp4 ("T + H = Th!")
# ---------------------------------------------------------------------------

def render_th_video(client, out_path: Path) -> None:
    bg = _make_stage_backdrop((216, 250, 240), (226, 244, 255), (20, 148, 136))
    spr_t = _make_letter_sprite("t", (14, 165, 160), font_size=210)
    spr_h = _make_letter_sprite("h", (64, 184, 128), font_size=210)
    spr_th = _make_letter_sprite("th", (15, 118, 110), font_size=210)
    card_font = _load_font(86, bold=True)
    title_font = _load_font(44, bold=True)

    cue_1 = _ensure_cue_mp3(client, "th_cue_1", "T and H blow warm bubbles together!")

    def draw_frame(idx: int) -> Image.Image:
        t = idx / FPS
        frame = bg.copy()
        draw = ImageDraw.Draw(frame)
        _draw_twinkle_stars(draw, t, seed=44)

        draw.rounded_rectangle([390, 26, 890, 90], radius=32, fill=(255, 252, 244), outline=(15, 118, 110), width=5)
        draw.text((640, 58), "t + h = th", font=title_font, fill=(48, 42, 68), anchor="mm")

        if t < 5.6:
            u_t = _ease_out_back(t / 0.65)
            u_h = _ease_out_back((t - 1.1) / 0.65) if t >= 1.1 else 0.0
            join = _ease_in_out((t - 3.0) / 2.3) if t >= 3.0 else 0.0
            cx_t = 340 + join * 225
            cx_h = 940 - join * 225
            if u_t > 0.01:
                _paste_character_letter(frame, spr_t, cx_t, 415 - abs(math.sin(t * 7.0)) * 22.0 - (1.0 - u_t) * 165, look_dx=0.8, mouth_open=0.8 if (0.5 <= t <= 1.1) else 0.0)
            if u_h > 0.01:
                _paste_character_letter(frame, spr_h, cx_h, 395 - abs(math.sin(t * 7.0 + 1.0)) * 22.0 - (1.0 - u_h) * 165, look_dx=-0.8, mouth_open=0.8 if (1.6 <= t <= 2.2) else 0.0)
        elif t < 10.2:
            # Phase 2: th floats gently blowing iridescent bubbles across the garden
            bob = math.sin(t * 4.5) * 18.0
            _paste_character_letter(frame, spr_th, 420, 390 + bob, scale_x=0.92, scale_y=0.92, mouth_open=0.6 if int(t * 2) % 2 == 0 else 0.0)
            _draw_tie_bar(draw, 290, 550, 508 + bob, color=(20, 184, 166))
            for b_idx in range(6):
                age = (t - 5.6 - b_idx * 0.65) % 2.6
                if t > 5.6 + b_idx * 0.25:
                    bx = 590 + age * 210.0 + math.sin(age * 4.0 + b_idx) * 20.0
                    by = 380 - age * 70.0 + math.cos(age * 3.0 + b_idx) * 25.0
                    br = 22 + (b_idx % 3) * 12
                    draw.ellipse([bx - br, by - br, bx + br, by + br], fill=(220, 252, 252), outline=(45, 212, 191), width=4)
                    draw.ellipse([bx - br * 0.55, by - br * 0.55, bx - br * 0.2, by - br * 0.2], fill=(255, 255, 255))
        else:
            # Phase 3: th word cards ('bath', 'path', 'thin')
            _paste_character_letter(frame, spr_th, 220, 390 + math.sin(t * 4.0) * 10.0, scale_x=0.80, scale_y=0.80)
            _draw_tie_bar(draw, 110, 330, 495 + math.sin(t * 4.0) * 10.0, color=(20, 184, 166))

            if t < 11.7:
                u = _ease_out_back((t - 10.2) / 0.4)
                _draw_word_card(frame, card_font, "bath", (2, 4), 820, 390, scale=u, accent=(15, 118, 110))
            elif t < 13.3:
                u = _ease_out_back((t - 11.7) / 0.4)
                _draw_word_card(frame, card_font, "path", (2, 4), 820, 390, scale=u, accent=(14, 165, 160))
            else:
                u = _ease_out_back((t - 13.3) / 0.4)
                _draw_word_card(frame, card_font, "thin", (0, 2), 820, 390, scale=u, accent=(64, 184, 128))

        return frame

    notes = [392.00, 440.00, 523.25, 659.25, 587.33, 523.25, 440.00, 392.00]
    sfx = [
        (0.45, _synth_boing(260, 500), -0.5),
        (1.55, _synth_boing(240, 470), 0.5),
    ]
    voices = [
        (0.45, AUDIO_DIR / "phonemes" / "t.mp3"),
        (1.55, AUDIO_DIR / "phonemes" / "h.mp3"),
        (2.70, cue_1),
        (6.40, AUDIO_DIR / "phonemes" / "th.mp3"),
        (7.60, AUDIO_DIR / "phonemes" / "th.mp3"),
        (8.80, AUDIO_DIR / "phonemes" / "th.mp3"),
        (10.30, AUDIO_DIR / "words" / "bath.mp3"),
        (11.80, AUDIO_DIR / "words" / "path.mp3"),
        (13.40, AUDIO_DIR / "words" / "thin.mp3"),
    ]
    stereo = _mix_stereo_track(notes, sfx, voices)
    _encode_video(draw_frame, stereo, out_path, "th")


# ---------------------------------------------------------------------------
# Episode 5: i_e.mp4 ("Magic E Makes I Say Ī!")
# ---------------------------------------------------------------------------

def render_ie_video(client, out_path: Path) -> None:
    bg = _make_stage_backdrop((220, 242, 255), (242, 234, 255), (56, 134, 224))
    spr_k = _make_letter_sprite("k", (245, 152, 34), font_size=195)
    spr_i = _make_letter_sprite("i", (94, 108, 228), font_size=195)
    spr_i_macron = _make_letter_sprite("ī", (228, 54, 134), font_size=195)
    spr_t = _make_letter_sprite("t", (40, 174, 148), font_size=195)
    spr_e = _make_letter_sprite("e", (148, 160, 184), font_size=150)
    card_font = _load_font(86, bold=True)
    title_font = _load_font(42, bold=True)

    cue_1 = _ensure_cue_mp3(client, "ie_cue_1", "Here comes Magic E!")
    cue_2 = _ensure_cue_mp3(client, "ie_cue_2", "Magic E makes I say its name! I!")

    def draw_frame(idx: int) -> Image.Image:
        t = idx / FPS
        frame = bg.copy()
        draw = ImageDraw.Draw(frame)
        _draw_twinkle_stars(draw, t, seed=55)

        draw.rounded_rectangle([300, 24, 980, 90], radius=32, fill=(255, 252, 244), outline=(56, 134, 224), width=5)
        draw.text((640, 57), "Magic e makes i say ī!", font=title_font, fill=(48, 42, 68), anchor="mm")

        if t < 11.2:
            magic_hit = t >= 6.8
            shift = _ease_in_out((t - 3.6) / 1.2) * 85.0 if t >= 3.6 else 0.0
            cx_k, cx_i, cx_t = 440 - shift, 640 - shift, 840 - shift
            u_k = _ease_out_back(t / 0.5)
            u_i = _ease_out_back((t - 0.5) / 0.5) if t >= 0.5 else 0.0
            u_t = _ease_out_back((t - 1.0) / 0.5) if t >= 1.0 else 0.0
            if u_k > 0.01:
                _paste_character_letter(frame, spr_k, cx_k, 430 - (1.0 - u_k) * 160)
            if u_i > 0.01:
                bounce = abs(math.sin((t - 6.8) * 6.0)) * 24.0 if magic_hit else 0.0
                _paste_character_letter(frame, spr_i_macron if magic_hit else spr_i, cx_i, 430 - bounce - (1.0 - u_i) * 160, mouth_open=0.7 if (6.8 <= t <= 9.2) else 0.0)
            if u_t > 0.01:
                _paste_character_letter(frame, spr_t, cx_t, 430 - (1.0 - u_t) * 160)
            if t >= 3.6:
                fly_u = _ease_out_back((t - 3.6) / 1.6)
                ex = 1190 + (910 - 1190) * fly_u
                ey = 160 + (440 - 160) * fly_u - math.sin(fly_u * math.pi) * 85.0
                _paste_character_letter(frame, spr_e, ex, ey, alpha=0.72 if magic_hit else 1.0, look_dx=-0.8)
            if t >= 6.05:
                _draw_dotted_magic_arc(draw, 910, cx_i, 330, (t - 6.05) / 0.85, color=(255, 198, 52))
        else:
            _paste_character_letter(frame, spr_i_macron, 265, 360 - abs(math.sin(t * 5.0)) * 14.0, scale_x=0.92, scale_y=0.92)
            _paste_character_letter(frame, spr_e, 415, 385, scale_x=0.76, scale_y=0.76, alpha=0.72)
            _draw_dotted_magic_arc(draw, 415, 265, 285, 1.0, color=(255, 198, 52))
            if t < 13.1:
                u = _ease_out_back((t - 11.2) / 0.4)
                _draw_word_card(frame, card_font, "bike", (1, 2), 880, 420, scale=u, accent=(228, 54, 134), macron_idx=1)
            else:
                u = _ease_out_back((t - 13.1) / 0.4)
                _draw_word_card(frame, card_font, "pine", (1, 2), 880, 420, scale=u, accent=(40, 174, 148), macron_idx=1)
        return frame

    notes = [523.25, 659.25, 783.99, 1046.50, 783.99, 659.25, 587.33, 523.25]
    sfx = [(0.05, _synth_boing(280, 520), -0.4), (3.65, _synth_sparkle(740.0), 0.5), (6.80, _synth_sparkle(987.77), 0.0)]
    voices = [
        (1.65, AUDIO_DIR / "words" / "kit.mp3"),
        (3.70, cue_1),
        (6.25, cue_2),
        (10.35, AUDIO_DIR / "words" / "kite.mp3"),
        (11.45, AUDIO_DIR / "words" / "bike.mp3"),
        (13.30, AUDIO_DIR / "words" / "pine.mp3"),
    ]
    stereo = _mix_stereo_track(notes, sfx, voices)
    _encode_video(draw_frame, stereo, out_path, "i_e")


# ---------------------------------------------------------------------------
# Episode 6: o_e.mp4 ("Magic E Makes O Say Ō & U Say Ū!")
# ---------------------------------------------------------------------------

def render_oe_video(client, out_path: Path) -> None:
    bg = _make_stage_backdrop((255, 236, 244), (226, 248, 255), (218, 66, 132))
    spr_h = _make_letter_sprite("h", (54, 166, 136), font_size=195)
    spr_o = _make_letter_sprite("o", (245, 144, 34), font_size=195)
    spr_o_macron = _make_letter_sprite("ō", (228, 54, 128), font_size=195)
    spr_p = _make_letter_sprite("p", (68, 126, 224), font_size=195)
    spr_e = _make_letter_sprite("e", (148, 160, 184), font_size=150)
    card_font = _load_font(86, bold=True)
    title_font = _load_font(40, bold=True)

    cue_1 = _ensure_cue_mp3(client, "oe_cue_1", "Magic E makes O say O, and U say you!")

    def draw_frame(idx: int) -> Image.Image:
        t = idx / FPS
        frame = bg.copy()
        draw = ImageDraw.Draw(frame)
        _draw_twinkle_stars(draw, t, seed=66)

        draw.rounded_rectangle([240, 24, 1040, 90], radius=32, fill=(255, 252, 244), outline=(218, 66, 132), width=5)
        draw.text((640, 57), "Magic e: hop → hope, cub → cube!", font=title_font, fill=(48, 42, 68), anchor="mm")

        if t < 9.5:
            magic_hit = t >= 5.2
            shift = _ease_in_out((t - 2.6) / 1.2) * 85.0 if t >= 2.6 else 0.0
            cx_h, cx_o, cx_p = 440 - shift, 640 - shift, 840 - shift
            _paste_character_letter(frame, spr_h, cx_h, 430)
            bounce = abs(math.sin((t - 5.2) * 6.0)) * 22.0 if magic_hit else 0.0
            _paste_character_letter(frame, spr_o_macron if magic_hit else spr_o, cx_o, 430 - bounce, mouth_open=0.7 if (5.2 <= t <= 7.8) else 0.0)
            _paste_character_letter(frame, spr_p, cx_p, 430)
            if t >= 2.6:
                fly_u = _ease_out_back((t - 2.6) / 1.5)
                ex = 1190 + (910 - 1190) * fly_u
                ey = 160 + (440 - 160) * fly_u - math.sin(fly_u * math.pi) * 80.0
                _paste_character_letter(frame, spr_e, ex, ey, alpha=0.72 if magic_hit else 1.0, look_dx=-0.8)
            if t >= 4.5:
                _draw_dotted_magic_arc(draw, 910, cx_o, 330, (t - 4.5) / 0.8, color=(255, 198, 52))
        else:
            _paste_character_letter(frame, spr_o_macron, 245, 365 - abs(math.sin(t * 5.0)) * 12.0, scale_x=0.88, scale_y=0.88)
            _paste_character_letter(frame, spr_e, 390, 390, scale_x=0.74, scale_y=0.74, alpha=0.72)
            _draw_dotted_magic_arc(draw, 390, 245, 290, 1.0, color=(255, 198, 52))
            if t < 11.4:
                u = _ease_out_back((t - 9.5) / 0.4)
                _draw_word_card(frame, card_font, "rose", (1, 2), 860, 415, scale=u, accent=(218, 66, 132), macron_idx=1)
            elif t < 13.2:
                u = _ease_out_back((t - 11.4) / 0.4)
                _draw_word_card(frame, card_font, "cone", (1, 2), 860, 415, scale=u, accent=(245, 144, 34), macron_idx=1)
            else:
                u = _ease_out_back((t - 13.2) / 0.4)
                _draw_word_card(frame, card_font, "cube", (1, 2), 860, 415, scale=u, accent=(106, 90, 205), macron_idx=1)
        return frame

    notes = [440.00, 523.25, 659.25, 783.99, 659.25, 587.33, 523.25, 440.00]
    sfx = [(0.1, _synth_boing(260, 500), 0.0), (2.7, _synth_sparkle(740.0), 0.5), (5.2, _synth_sparkle(987.77), 0.0)]
    voices = [
        (0.80, AUDIO_DIR / "words" / "hop.mp3"),
        (2.80, cue_1),
        (7.80, AUDIO_DIR / "words" / "hope.mp3"),
        (9.70, AUDIO_DIR / "words" / "rose.mp3"),
        (11.60, AUDIO_DIR / "words" / "cone.mp3"),
        (13.40, AUDIO_DIR / "words" / "cube.mp3"),
    ]
    stereo = _mix_stereo_track(notes, sfx, voices)
    _encode_video(draw_frame, stereo, out_path, "o_e")


# ---------------------------------------------------------------------------
# Episode 7: ck_floss.mp4 ("C + K = Ck & Double Friends!")
# ---------------------------------------------------------------------------

def render_ck_floss_video(client, out_path: Path) -> None:
    bg = _make_stage_backdrop((255, 248, 214), (222, 250, 236), (224, 140, 24))
    spr_c = _make_letter_sprite("c", (245, 152, 34), font_size=205)
    spr_k = _make_letter_sprite("k", (15, 138, 130), font_size=205)
    spr_ck = _make_letter_sprite("ck", (15, 118, 110), font_size=205)
    card_font = _load_font(86, bold=True)
    title_font = _load_font(42, bold=True)

    cue_1 = _ensure_cue_mp3(client, "ck_cue_1", "C and K team up to make one crisp sound! Double letters make one sound too!")

    def draw_frame(idx: int) -> Image.Image:
        t = idx / FPS
        frame = bg.copy()
        draw = ImageDraw.Draw(frame)
        _draw_twinkle_stars(draw, t, seed=77)

        draw.rounded_rectangle([290, 24, 990, 90], radius=32, fill=(255, 252, 244), outline=(15, 118, 110), width=5)
        draw.text((640, 57), "ck, ll, ss, ff = One Team Sound!", font=title_font, fill=(48, 42, 68), anchor="mm")

        if t < 5.5:
            join = _ease_in_out((t - 2.6) / 2.2) if t >= 2.6 else 0.0
            _paste_character_letter(frame, spr_c, 360 + join * 210, 410 - abs(math.sin(t * 6.5)) * 18.0, look_dx=0.8)
            _paste_character_letter(frame, spr_k, 920 - join * 210, 410 - abs(math.sin(t * 6.5 + 1.0)) * 18.0, look_dx=-0.8)
        elif t < 9.5:
            bob = math.sin(t * 5.0) * 16.0
            _paste_character_letter(frame, spr_ck, 640, 390 + bob, mouth_open=0.7 if int(t * 2) % 2 == 0 else 0.0)
            _draw_tie_bar(draw, 505, 775, 515 + bob, color=(15, 118, 110))
        else:
            _paste_character_letter(frame, spr_ck, 230, 395 + math.sin(t * 4.0) * 10.0, scale_x=0.80, scale_y=0.80)
            _draw_tie_bar(draw, 120, 340, 498 + math.sin(t * 4.0) * 10.0, color=(15, 118, 110))
            if t < 11.4:
                u = _ease_out_back((t - 9.5) / 0.4)
                _draw_word_card(frame, card_font, "duck", (2, 4), 830, 395, scale=u, accent=(224, 140, 24))
            elif t < 13.2:
                u = _ease_out_back((t - 11.4) / 0.4)
                _draw_word_card(frame, card_font, "bell", (2, 4), 830, 395, scale=u, accent=(15, 118, 110))
            else:
                u = _ease_out_back((t - 13.2) / 0.4)
                _draw_word_card(frame, card_font, "puff", (2, 4), 830, 395, scale=u, accent=(218, 66, 132))
        return frame

    notes = [392.00, 493.88, 587.33, 783.99, 659.25, 587.33, 493.88, 392.00]
    sfx = [(0.45, _synth_boing(260, 520), -0.5), (1.45, _synth_boing(240, 480), 0.5)]
    voices = [
        (0.45, AUDIO_DIR / "phonemes" / "c.mp3"),
        (1.45, AUDIO_DIR / "phonemes" / "k.mp3"),
        (2.40, cue_1),
        (7.80, AUDIO_DIR / "phonemes" / "ck.mp3"),
        (9.70, AUDIO_DIR / "words" / "duck.mp3"),
        (11.60, AUDIO_DIR / "words" / "bell.mp3"),
        (13.40, AUDIO_DIR / "words" / "puff.mp3"),
    ]
    stereo = _mix_stereo_track(notes, sfx, voices)
    _encode_video(draw_frame, stereo, out_path, "ck_floss")


# ---------------------------------------------------------------------------
# Episode 8: wh_ng.mp4 ("W + H = Wh & N + G = Ng!")
# ---------------------------------------------------------------------------

def render_wh_ng_video(client, out_path: Path) -> None:
    bg = _make_stage_backdrop((236, 232, 255), (222, 246, 255), (124, 58, 237))
    spr_wh = _make_letter_sprite("wh", (56, 134, 224), font_size=195)
    spr_ng = _make_letter_sprite("ng", (124, 58, 237), font_size=195)
    card_font = _load_font(86, bold=True)
    title_font = _load_font(42, bold=True)

    cue_1 = _ensure_cue_mp3(client, "whng_cue_1", "W and H whisper together like whale! And N and G ring like a bell!")

    def draw_frame(idx: int) -> Image.Image:
        t = idx / FPS
        frame = bg.copy()
        draw = ImageDraw.Draw(frame)
        _draw_twinkle_stars(draw, t, seed=88)

        draw.rounded_rectangle([290, 24, 990, 90], radius=32, fill=(255, 252, 244), outline=(124, 58, 237), width=5)
        draw.text((640, 57), "wh & ng = Whisper and Ring!", font=title_font, fill=(48, 42, 68), anchor="mm")

        if t < 9.5:
            bob1 = math.sin(t * 4.5) * 16.0
            bob2 = math.sin(t * 4.5 + 1.4) * 16.0
            _paste_character_letter(frame, spr_wh, 400, 400 + bob1, mouth_open=0.6 if (2.5 <= t <= 5.5) else 0.0)
            _draw_tie_bar(draw, 255, 545, 515 + bob1, color=(56, 134, 224))
            _paste_character_letter(frame, spr_ng, 880, 400 + bob2, mouth_open=0.6 if (5.5 <= t <= 9.0) else 0.0)
            _draw_tie_bar(draw, 745, 1015, 515 + bob2, color=(124, 58, 237))
        else:
            _paste_character_letter(frame, spr_ng, 230, 395 + math.sin(t * 4.0) * 10.0, scale_x=0.80, scale_y=0.80)
            _draw_tie_bar(draw, 120, 340, 498 + math.sin(t * 4.0) * 10.0, color=(124, 58, 237))
            if t < 11.4:
                u = _ease_out_back((t - 9.5) / 0.4)
                _draw_word_card(frame, card_font, "whale", (0, 2), 830, 395, scale=u, accent=(56, 134, 224))
            elif t < 13.2:
                u = _ease_out_back((t - 11.4) / 0.4)
                _draw_word_card(frame, card_font, "ring", (2, 4), 830, 395, scale=u, accent=(124, 58, 237))
            else:
                u = _ease_out_back((t - 13.2) / 0.4)
                _draw_word_card(frame, card_font, "sing", (2, 4), 830, 395, scale=u, accent=(218, 66, 132))
        return frame

    notes = [523.25, 587.33, 659.25, 783.99, 880.00, 783.99, 659.25, 523.25]
    sfx = [(0.3, _synth_sparkle(660.0), -0.4), (5.5, _synth_sparkle(880.0), 0.4)]
    voices = [
        (0.50, cue_1),
        (6.80, AUDIO_DIR / "phonemes" / "wh.mp3"),
        (8.00, AUDIO_DIR / "phonemes" / "ng.mp3"),
        (9.70, AUDIO_DIR / "words" / "whale.mp3"),
        (11.60, AUDIO_DIR / "words" / "ring.mp3"),
        (13.40, AUDIO_DIR / "words" / "sing.mp3"),
    ]
    stereo = _mix_stereo_track(notes, sfx, voices)
    _encode_video(draw_frame, stereo, out_path, "wh_ng")


def _encode_video(
    frame_fn: Callable[[int], Image.Image],
    stereo: np.ndarray,
    out_path: Path,
    skill_id: str,
) -> None:
    """Pipe RGB frames + mixed 44.1kHz stereo WAV into ffmpeg H.264/AAC and extract 3 keyframes."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    PREVIEW_DIR.mkdir(parents=True, exist_ok=True)

    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp_wav:
        wav_path = Path(tmp_wav.name)
    pcm16 = np.clip(stereo * 32767.0, -32767.0, 32767.0).astype("<i2")
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(AUDIO_SR)
        wf.writeframes(pcm16.tobytes())

    tmp_mp4 = out_path.with_suffix(".tmp.mp4")
    key_indices = {int(2.0 * FPS): 1, int(7.5 * FPS): 2, int(12.2 * FPS): 3}

    try:
        cmd = [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-s",
            f"{WIDTH}x{HEIGHT}",
            "-r",
            str(FPS),
            "-i",
            "-",
            "-i",
            str(wav_path),
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "20",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-shortest",
            str(tmp_mp4),
        ]
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
        assert proc.stdin is not None
        for idx in range(TOTAL_FRAMES):
            frame = frame_fn(idx)
            if frame.mode != "RGB":
                frame = frame.convert("RGB")
            proc.stdin.write(frame.tobytes())
            if idx in key_indices:
                knum = key_indices[idx]
                frame.save(PREVIEW_DIR / f"{skill_id}_k{knum}.png", format="PNG")
        proc.stdin.close()
        ret = proc.wait()
        if ret != 0:
            raise RuntimeError(f"ffmpeg failed for {out_path} with exit code {ret}")
        tmp_mp4.replace(out_path)
    finally:
        wav_path.unlink(missing_ok=True)
        tmp_mp4.unlink(missing_ok=True)


def is_valid_mp4(path: Path) -> bool:
    if not path.is_file() or path.stat().st_size < 10_000:
        return False
    res = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)],
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        return False
    try:
        return float(res.stdout.strip()) >= 12.0
    except ValueError:
        return False


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate ReadQuest animated sound short MP4s.")
    parser.add_argument("--force", action="store_true", help="Regenerate even if valid MP4 exists.")
    parser.add_argument("--only", default=None, help="Comma-separated skill IDs (sh,a_e,ch).")
    args = parser.parse_args()

    renderers = {
        "sh": render_sh_video,
        "a_e": render_ae_video,
        "ch": render_ch_video,
        "th": render_th_video,
        "i_e": render_ie_video,
        "o_e": render_oe_video,
        "ck_floss": render_ck_floss_video,
        "wh_ng": render_wh_ng_video,
    }
    targets = (
        [s.strip() for s in args.only.split(",")]
        if args.only
        else ["sh", "a_e", "ch", "th", "i_e", "o_e", "ck_floss", "wh_ng"]
    )
    client = create_client()

    for skill_id in targets:
        if skill_id not in renderers:
            raise ValueError(f"Unknown video skill_id: {skill_id}")
        out_path = VIDEO_DIR / f"{skill_id}.mp4"
        if not args.force and is_valid_mp4(out_path):
            print(f"[cached] videos/{skill_id}.mp4")
            continue
        print(f"[rendering] videos/{skill_id}.mp4 ...")
        renderers[skill_id](client, out_path)
        print(f"[generated] videos/{skill_id}.mp4")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
