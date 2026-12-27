"""Idempotent TTS audio generator for ReadQuest Chapter 1 using gemini-3.8-flash-lite-tts (with 3.8-flash-tts fallback)."""

from __future__ import annotations

import argparse
import io
import subprocess
import sys
import tempfile
import wave
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import numpy as np

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.curriculum import (
    MINI_BOOKS,
    PHONEME_IDS,
    PROMPT_AUDIO_TEXTS,
    SILLY_SENTENCES,
    get_all_curriculum_words,
)
from backend.media.gemini_client import create_client, generate_tts_audio
from backend.storage import GcsMediaStorage, LocalMediaStorage, MediaStorage, get_media_storage

MEDIA_AUDIO_DIR = ROOT_DIR / "data" / "media" / "audio"
DEFAULT_VOICE = "Leda"

# Proper names & irregular single-letter words so TTS never spells them as acronyms
WORD_SPOKEN_OVERRIDES: dict[str, str] = {
    "pam": "Pam",
    "pip": "Pip",
    "gus": "Gus",
    "mim": "Mim",
    "i": "I",
    "a": "A",
    "bam": "Bam!",
    "yum": "Yum!",
    "crunch": "Crunch!",
    "splash": "Splash!",
    "fin": "Fin.",
}


@dataclass(frozen=True)
class PhonemeSpec:
    """Specification for generating a crisp isolated phoneme clip."""

    prompt_text: str
    mode: str = "direct"  # "direct" | "last_burst" | "stop_burst" | "word_slice"
    max_dur_s: float = 0.45
    slice_start_s: float = 0.0
    slice_end_s: float = 0.0


# Calibrated per-phoneme prompts so every sound is a pure isolated phonics sound
# (never letter names like "tee"/"ess", and no heavy trailing schwa).
PHONEME_SPECS: dict[str, PhonemeSpec] = {
    # Unvoiced continuants (word-anchored sustained fricatives avoid whisper clicks/hallucinations)
    "s": PhonemeSpec("[whispering] sss", mode="direct", max_dur_s=0.38),
    "ss": PhonemeSpec("[whispering] sss", mode="direct", max_dur_s=0.38),
    "f": PhonemeSpec("fan, fish, fun.\n...\nffff.\n...\nffff.", mode="last_burst", max_dur_s=0.38),
    "ff": PhonemeSpec("fan, fish, fun.\n...\nffff.\n...\nffff.", mode="last_burst", max_dur_s=0.38),
    "sh": PhonemeSpec("shh", mode="direct", max_dur_s=0.40),
    "th": PhonemeSpec("bath, path, math.\n...\nthhhhh.\n...\nthhhhh.", mode="last_burst", max_dur_s=0.42),
    "h": PhonemeSpec("hat.\n...\nhuh.\n...\nhuh.", mode="last_burst", max_dur_s=0.18),
    # Voiced continuants
    "m": PhonemeSpec("map.\n...\nmmm.\n...\nmmm.", mode="last_burst", max_dur_s=0.38),
    "n": PhonemeSpec("net.\n...\nnnn.\n...\nnnn.", mode="last_burst", max_dur_s=0.36),
    "l": PhonemeSpec("lip, leg, lamp.\n...\nllll.\n...\nllll.", mode="last_burst", max_dur_s=0.34),
    "ll": PhonemeSpec("lip, leg, lamp.\n...\nllll.\n...\nllll.", mode="last_burst", max_dur_s=0.34),
    "r": PhonemeSpec("rat.\n...\nrrr.\n...\nrrr.", mode="last_burst", max_dur_s=0.34),
    "v": PhonemeSpec("van, vest, vine.\n...\nvvvv.\n...\nvvvv.", mode="last_burst", max_dur_s=0.38),
    "z": PhonemeSpec("zzz", mode="direct", max_dur_s=0.38),
    # Voiceless stops & affricate (crisp burst, short trim to avoid trailing schwa)
    "t": PhonemeSpec("top, tap, tent.\n...\ntuh.\n...\ntuh.", mode="last_burst", max_dur_s=0.16),
    "p": PhonemeSpec("pop, pig, pan.\n...\npuh.\n...\npuh.", mode="last_burst", max_dur_s=0.19),
    "c": PhonemeSpec("kuh", mode="stop_burst", max_dur_s=0.15),
    "k": PhonemeSpec("kuh", mode="stop_burst", max_dur_s=0.15),
    "ck": PhonemeSpec("kuh", mode="stop_burst", max_dur_s=0.15),
    "ch": PhonemeSpec("chip.\n...\nchuh.\n...\nchuh.", mode="last_burst", max_dur_s=0.16),
    "x": PhonemeSpec("box.\n...\nks.\n...\nks.", mode="last_burst", max_dur_s=0.28),
    # Voiced stops & glides (short crisp release without heavy schwa tail)
    "b": PhonemeSpec("ball.\n...\nbuh.\n...\nbuh.", mode="last_burst", max_dur_s=0.18),
    "d": PhonemeSpec("dog.\n...\nduh.\n...\nduh.", mode="last_burst", max_dur_s=0.18),
    "g": PhonemeSpec("go.\n...\nguh.\n...\nguh.", mode="last_burst", max_dur_s=0.18),
    "j": PhonemeSpec("jam.\n...\njuh.\n...\njuh.", mode="last_burst", max_dur_s=0.21),
    "w": PhonemeSpec("wet, win, wig.\n...\nwuh.\n...\nwuh.", mode="last_burst", max_dur_s=0.25),
    "wh": PhonemeSpec("whip, whale, white.\n...\nwhuh.\n...\nwhuh.", mode="last_burst", max_dur_s=0.24),
    "ng": PhonemeSpec("ring, sing, king.\n...\nnnnng.\n...\nnnnng.", mode="last_burst", max_dur_s=0.38),
    "y": PhonemeSpec("yellow, yes, yum.\n...\nyuh.\n...\nyuh.", mode="last_burst", max_dur_s=0.18),
    # Short vowels + Magic-e long vowels
    "a": PhonemeSpec("apple, ant, cat.\n...\næ.\n...\næ.", mode="last_burst", max_dur_s=0.30),
    "e": PhonemeSpec("bed, red, pen.\n...\neeh.\n...\neeh.", mode="last_burst", max_dur_s=0.34),
    "i": PhonemeSpec("itch, igloo, sit.\n...\nih.\n...\nih.", mode="last_burst", max_dur_s=0.30),
    "o": PhonemeSpec("octopus, hot, pot.\n...\nahh.\n...\nahh.", mode="last_burst", max_dur_s=0.34),
    "u": PhonemeSpec("up, cup, bug.\n...\nuhhh.\n...\nuhhh.", mode="last_burst", max_dur_s=0.34),
    "a_e": PhonemeSpec("A", mode="direct", max_dur_s=0.45),
    "i_e": PhonemeSpec("I", mode="direct", max_dur_s=0.45),
    "o_e": PhonemeSpec("O", mode="direct", max_dur_s=0.45),
    "u_e": PhonemeSpec("you.\n...\noooo.\n...\nyooo.", mode="last_burst", max_dur_s=0.45),
}


@dataclass(frozen=True)
class TTSSpec:
    group: str
    rel_path: str
    spoken_text: str
    phoneme_spec: PhonemeSpec | None = None
    voice_name: str = DEFAULT_VOICE


def _ensure_wav_bytes(raw_audio: bytes, mime_type: str) -> bytes:
    """Wrap raw PCM in a 24kHz 16-bit mono WAV header if Gemini returned headerless PCM."""
    if raw_audio[:4] == b"RIFF":
        return raw_audio
    rate = 24000
    if "rate=" in mime_type:
        try:
            rate = int(mime_type.split("rate=")[1].split(";")[0])
        except ValueError:
            rate = 24000
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(raw_audio)
    return buf.getvalue()


def _wav_to_array(wav_bytes: bytes) -> tuple[np.ndarray, int]:
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        sr = wf.getframerate()
        channels = wf.getnchannels()
        raw = np.frombuffer(wf.readframes(wf.getnframes()), dtype="<i2").astype(np.float32)
        if channels > 1:
            raw = raw.reshape(-1, channels).mean(axis=1)
        return raw, sr


def _array_to_wav(arr: np.ndarray, sr: int) -> bytes:
    buf = io.BytesIO()
    pcm = np.clip(arr, -32767.0, 32767.0).astype("<i2")
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    return buf.getvalue()


def _split_speech_bursts(arr: np.ndarray, sr: int, min_sil_ms: int = 230) -> list[np.ndarray]:
    """Split audio into speech bursts separated by genuine inter-word silence gaps."""
    if len(arr) == 0:
        return []
    win = max(1, int(sr * 0.01))
    env = np.sqrt(np.convolve(arr**2, np.ones(win, dtype=np.float32) / win, mode="same"))
    peak = float(np.max(env))
    if peak < 1e-3:
        return [arr]
    # Keep threshold low and left-pad generous so quiet voiceless fricatives (/f/, /th/, /s/, /h/)
    # are never clipped when a batch shares a louder vowel peak.
    th = max(peak * 0.015, 90.0)
    active = env > th
    gap = int(sr * min_sil_ms / 1000)
    segs: list[np.ndarray] = []
    in_seg = False
    s0 = 0
    sil = 0
    pad_l = int(0.055 * sr)
    pad_r = int(0.035 * sr)
    for i, a in enumerate(active):
        if a:
            if not in_seg:
                s0 = i
                in_seg = True
            sil = 0
        elif in_seg:
            sil += 1
            if sil >= gap:
                seg = arr[max(0, s0 - pad_l) : min(len(arr), i - sil + pad_r)]
                if len(seg) > int(0.06 * sr):
                    segs.append(seg)
                in_seg = False
    if in_seg:
        seg = arr[max(0, s0 - pad_l) : len(arr)]
        if len(seg) > int(0.06 * sr):
            segs.append(seg)
    return segs or [arr]


def _trim_and_normalize_array(
    arr: np.ndarray,
    sr: int,
    max_dur_s: float | None = None,
    tail_fade_ms: int = 20,
    lead_silence_ms: int = 0,
) -> np.ndarray:
    """Trim leading/trailing silence safely, optionally cap duration, fade edges, pad lead-in, and peak-normalize."""
    if len(arr) == 0:
        return arr
    win = max(1, int(sr * 0.008))
    env = np.sqrt(np.convolve(arr**2, np.ones(win, dtype=np.float32) / win, mode="same"))
    peak_env = float(np.max(env))
    if peak_env < 1e-3:
        return arr

    # Very gentle start threshold and generous pre-roll so quiet voiceless consonants (/f/, /s/, /sh/, /th/, /h/) are preserved
    start_th = peak_env * 0.008
    end_th = peak_env * 0.025
    idx_start = np.where(env > start_th)[0]
    idx_end = np.where(env > end_th)[0]
    if len(idx_start) and len(idx_end):
        s0 = max(0, int(idx_start[0]) - int(0.035 * sr))
        s1 = min(len(arr), int(idx_end[-1]) + int(0.030 * sr))
        if s1 > s0:
            arr = arr[s0:s1].copy()

    if max_dur_s is not None:
        cap = int(sr * max_dur_s)
        if len(arr) > cap:
            arr = arr[:cap].copy()

    fade_in = min(len(arr) // 8, int(sr * 0.005))
    fade_out = min(len(arr) // 3, int(sr * (tail_fade_ms / 1000.0)))
    if fade_in > 0:
        arr[:fade_in] *= np.linspace(0.0, 1.0, fade_in, dtype=np.float32)
    if fade_out > 0:
        arr[-fade_out:] *= np.linspace(1.0, 0.0, fade_out, dtype=np.float32)

    peak = float(np.max(np.abs(arr)))
    if peak > 1.0:
        arr = arr * (27500.0 / peak)

    # Prepend clean leading silence so tablet/Bluetooth audio wake-up and MP3 priming
    # never swallow initial voiceless consonants like /f/ in "fin".
    if lead_silence_ms > 0:
        pad = np.zeros(int(sr * (lead_silence_ms / 1000.0)), dtype=np.float32)
        arr = np.concatenate([pad, arr])
    return arr


def _process_phoneme_wav(wav_bytes: bytes, pspec: PhonemeSpec) -> bytes:
    """Extract and trim isolated phoneme sound according to PhonemeSpec."""
    arr, sr = _wav_to_array(wav_bytes)
    if pspec.mode == "last_burst":
        segs = _split_speech_bursts(arr, sr, min_sil_ms=220)
        arr = segs[-1]
    elif pspec.mode == "word_slice":
        s0 = int(pspec.slice_start_s * sr)
        s1 = min(len(arr), int(pspec.slice_end_s * sr))
        arr = arr[s0:s1].copy()
        fade = min(len(arr) // 3, int(0.022 * sr))
        if fade > 0:
            arr[:fade] *= np.linspace(0.0, 1.0, fade, dtype=np.float32)
            arr[-fade:] *= np.linspace(1.0, 0.0, fade, dtype=np.float32)
    arr = _trim_and_normalize_array(arr, sr, max_dur_s=pspec.max_dur_s, tail_fade_ms=26)
    return _array_to_wav(arr, sr)


def _encode_mp3_24k_bytes(wav_bytes: bytes) -> bytes:
    """Convert WAV bytes to normalized 24kHz mono 64kbps MP3 bytes via ffmpeg."""
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp_in:
        tmp_in.write(wav_bytes)
        in_path = Path(tmp_in.name)
    with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tmp_out:
        out_path = Path(tmp_out.name)
    try:
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-loglevel",
                "error",
                "-i",
                str(in_path),
                "-ar",
                "24000",
                "-ac",
                "1",
                "-c:a",
                "libmp3lame",
                "-b:a",
                "64k",
                str(out_path),
            ],
            check=True,
        )
        return out_path.read_bytes()
    finally:
        in_path.unlink(missing_ok=True)
        out_path.unlink(missing_ok=True)


def _encode_mp3_24k(wav_bytes: bytes, dest: Path) -> None:
    """Convert WAV bytes to normalized 24kHz mono 64kbps MP3 atomically via ffmpeg."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    mp3_bytes = _encode_mp3_24k_bytes(wav_bytes)
    tmp_out = dest.with_suffix(".tmp.mp3")
    try:
        tmp_out.write_bytes(mp3_bytes)
        tmp_out.replace(dest)
    finally:
        tmp_out.unlink(missing_ok=True)


def is_valid_mp3_bytes(data: bytes | None) -> bool:
    """Fast sanity check that MP3 bytes are non-trivial and have a valid MP3/ID3 header."""
    if not data or len(data) < 600:
        return False
    hdr = data[:4]
    return hdr.startswith(b"ID3") or (len(hdr) >= 2 and hdr[0] == 0xFF and (hdr[1] & 0xE0) == 0xE0)


def is_valid_mp3(path: Path) -> bool:
    """Fast sanity check that an MP3 file exists, is non-trivial, and has valid MP3/ID3 header."""
    if not path.is_file() or path.stat().st_size < 600:
        return False
    with path.open("rb") as f:
        hdr = f.read(4)
    return hdr.startswith(b"ID3") or (len(hdr) >= 2 and hdr[0] == 0xFF and (hdr[1] & 0xE0) == 0xE0)


def _audio_storage_key(rel_path: str) -> str:
    return f"media/audio/{rel_path.lstrip('/')}"


def _is_cached_mp3(storage: MediaStorage, rel_path: str) -> bool:
    if isinstance(storage, LocalMediaStorage):
        return is_valid_mp3(MEDIA_AUDIO_DIR / rel_path)
    return storage.exists(_audio_storage_key(rel_path), min_size=600)


def _write_mp3_to_storage(storage: MediaStorage, rel_path: str, wav_bytes: bytes) -> None:
    mp3_bytes = _encode_mp3_24k_bytes(wav_bytes)
    if isinstance(storage, LocalMediaStorage):
        dest = MEDIA_AUDIO_DIR / rel_path
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp_out = dest.with_suffix(".tmp.mp3")
        try:
            tmp_out.write_bytes(mp3_bytes)
            tmp_out.replace(dest)
        finally:
            tmp_out.unlink(missing_ok=True)
        return
    storage.write_bytes(_audio_storage_key(rel_path), mp3_bytes, content_type="audio/mpeg")


def build_tts_specs() -> list[TTSSpec]:
    """Assemble all phoneme, word, silly-sentence, mini-book, and prompt TTS specs."""
    specs: list[TTSSpec] = []

    # 1. Pure phonemes (32)
    for pid in PHONEME_IDS:
        pspec = PHONEME_SPECS[pid]
        specs.append(
            TTSSpec(
                group="phonemes",
                rel_path=f"phonemes/{pid}.mp3",
                spoken_text=pspec.prompt_text,
                phoneme_spec=pspec,
            )
        )

    # 2. All curriculum + mini-book + distractor words (130)
    for w in get_all_curriculum_words():
        spoken = WORD_SPOKEN_OVERRIDES.get(w, w)
        specs.append(
            TTSSpec(
                group="words",
                rel_path=f"words/{w}.mp3",
                spoken_text=spoken,
                phoneme_spec=PHONEME_SPECS["a_e"] if w == "a" else None,
            )
        )

    # 3. Silly sentences (12) + Mini-book pages (15)
    for s in SILLY_SENTENCES:
        specs.append(
            TTSSpec(
                group="sentences",
                rel_path=f"sentences/{s['sentence_id']}.mp3",
                spoken_text=s["text"],
            )
        )
    for book in MINI_BOOKS:
        bid = book["book_id"]
        for idx, page_text in enumerate(book["pages"], start=1):
            specs.append(
                TTSSpec(
                    group="sentences",
                    rel_path=f"sentences/{bid}_p{idx}.mp3",
                    spoken_text=page_text,
                )
            )

    # 4. Reusable kid prompts (7)
    for pid, text in PROMPT_AUDIO_TEXTS.items():
        specs.append(
            TTSSpec(
                group="prompts",
                rel_path=f"prompts/{pid}.mp3",
                spoken_text=text,
            )
        )

    return specs


def generate_one(
    client,
    spec: TTSSpec,
    force: bool = False,
    storage: MediaStorage | None = None,
) -> tuple[str, str]:
    store = storage or get_media_storage()
    if not force and _is_cached_mp3(store, spec.rel_path):
        return spec.rel_path, "cached"

    if spec.phoneme_spec is not None and spec.phoneme_spec.mode == "word_slice":
        src_rel = f"words/{spec.phoneme_spec.prompt_text}.mp3"
        src_bytes = store.read_bytes(_audio_storage_key(src_rel))
        if is_valid_mp3_bytes(src_bytes):
            assert src_bytes is not None
            with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tmp_src:
                tmp_src.write(src_bytes)
                tmp_src_path = Path(tmp_src.name)
            try:
                raw_f32 = subprocess.check_output(
                    ["ffmpeg", "-loglevel", "error", "-i", str(tmp_src_path), "-f", "f32le", "-ac", "1", "-ar", "24000", "-"]
                )
            finally:
                tmp_src_path.unlink(missing_ok=True)
            arr = np.frombuffer(raw_f32, dtype=np.float32).copy() * 26000.0
            wav_bytes = _process_phoneme_wav(_array_to_wav(arr, 24000), spec.phoneme_spec)
            _write_mp3_to_storage(store, spec.rel_path, wav_bytes)
            return spec.rel_path, "generated"

    raw_bytes, mime = generate_tts_audio(
        client, spec.spoken_text, voice_name=spec.voice_name
    )
    wav_bytes = _ensure_wav_bytes(raw_bytes, mime)

    if spec.phoneme_spec is not None:
        wav_bytes = _process_phoneme_wav(wav_bytes, spec.phoneme_spec)
    else:
        arr, sr = _wav_to_array(wav_bytes)
        arr = _trim_and_normalize_array(
            arr, sr, max_dur_s=None, tail_fade_ms=14, lead_silence_ms=70
        )
        wav_bytes = _array_to_wav(arr, sr)

    _write_mp3_to_storage(store, spec.rel_path, wav_bytes)
    return spec.rel_path, "generated"


def generate_word_batch(
    client,
    batch: list[TTSSpec],
    force: bool = False,
    storage: MediaStorage | None = None,
) -> list[tuple[str, str]]:
    """Generate a batch of words in 1 TTS request split cleanly by silence; fallback per-word on mismatch."""
    store = storage or get_media_storage()
    todo = [s for s in batch if force or not _is_cached_mp3(store, s.rel_path)]
    results: list[tuple[str, str]] = [
        (s.rel_path, "cached") for s in batch if s not in todo
    ]
    if not todo:
        return results
    if len(todo) == 1:
        results.append(generate_one(client, todo[0], force=force, storage=store))
        return results

    prompt = "\n...\n".join(s.spoken_text for s in todo) + "."
    raw_bytes, mime = generate_tts_audio(client, prompt, voice_name=todo[0].voice_name)
    arr, sr = _wav_to_array(_ensure_wav_bytes(raw_bytes, mime))
    bursts = _split_speech_bursts(arr, sr, min_sil_ms=250)

    valid_durs = all(0.16 <= (len(b) / sr) <= 1.35 for b in bursts)
    if len(bursts) == len(todo) and valid_durs:
        for spec, seg in zip(todo, bursts):
            norm = _trim_and_normalize_array(
                seg, sr, max_dur_s=None, tail_fade_ms=14, lead_silence_ms=70
            )
            _write_mp3_to_storage(store, spec.rel_path, _array_to_wav(norm, sr))
            results.append((spec.rel_path, "generated"))
        return results

    # Fallback: individual calls if burst split didn't match exact batch size
    print(
        f"[batch-fallback] expected {len(todo)} bursts, got {len(bursts)} — generating individually",
        flush=True,
    )
    for spec in todo:
        results.append(generate_one(client, spec, force=force, storage=store))
    return results


def collect_specs(groups: Iterable[str], only: str | None = None) -> list[TTSSpec]:
    gset = {g.strip() for g in groups if g.strip()}
    specs = build_tts_specs()
    if "all" not in gset:
        specs = [s for s in specs if s.group in gset]
    if only:
        specs = [s for s in specs if only in s.rel_path]
    return specs


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate ReadQuest Chapter 1 TTS MP3 files.")
    parser.add_argument("--force", action="store_true", help="Regenerate existing valid MP3s.")
    parser.add_argument("--limit", type=int, default=0, help="Maximum files to process (0 = all).")
    parser.add_argument("--workers", type=int, default=6, help="Worker thread pool size.")
    parser.add_argument("--batch-size", type=int, default=10, help="Word batch size for pause-split synthesis.")
    parser.add_argument(
        "--group",
        default="all",
        help="Comma-separated groups: all,phonemes,words,sentences,prompts",
    )
    parser.add_argument("--only", default=None, help="Substring filter on relative path.")
    parser.add_argument(
        "--gcs-bucket",
        default=None,
        help="Optional GCS bucket name (e.g. readquest-294-media) to write audio directly to Cloud Storage.",
    )
    parser.add_argument(
        "--spoken-text",
        default=None,
        help="Optional spoken prompt override when regenerating a single matched clip (e.g. 'Fin.').",
    )
    args = parser.parse_args()

    specs = collect_specs(args.group.split(","), only=args.only)
    if args.limit > 0:
        specs = specs[: args.limit]
    if not specs:
        print("No matching TTS specs found.")
        return 0
    if args.spoken_text:
        if len(specs) != 1:
            print("--spoken-text requires --only to match exactly 1 clip.", file=sys.stderr)
            return 2
        s = specs[0]
        specs = [
            TTSSpec(
                group=s.group,
                rel_path=s.rel_path,
                spoken_text=args.spoken_text,
                phoneme_spec=s.phoneme_spec,
                voice_name=s.voice_name,
            )
        ]

    storage: MediaStorage = (
        GcsMediaStorage(args.gcs_bucket) if args.gcs_bucket else get_media_storage()
    )
    target_desc = f"gs://{args.gcs_bucket}/media/audio" if args.gcs_bucket else type(storage).__name__

    client = create_client()
    word_specs = [s for s in specs if s.group == "words"]
    other_specs = [s for s in specs if s.group != "words"]
    word_batches = [
        word_specs[i : i + max(1, args.batch_size)]
        for i in range(0, len(word_specs), max(1, args.batch_size))
    ]
    print(
        f"Processing {len(specs)} TTS clips into {target_desc} ({len(word_batches)} word batches + {len(other_specs)} individual) with {args.workers} workers...",
        flush=True,
    )

    counts = {"generated": 0, "cached": 0}
    failures: list[tuple[str, str]] = []
    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        futs: dict = {}
        for batch in word_batches:
            futs[pool.submit(generate_word_batch, client, batch, args.force, storage)] = [
                s.rel_path for s in batch
            ]
        for spec in other_specs:
            futs[pool.submit(generate_one, client, spec, args.force, storage)] = [spec.rel_path]

        for fut in as_completed(futs):
            label_list = futs[fut]
            try:
                res = fut.result()
                items = res if isinstance(res, list) else [res]
                for rel, status in items:
                    counts[status] += 1
                    print(f"[{status}] {rel}", flush=True)
            except Exception as exc:  # noqa: BLE001
                for rel in label_list:
                    failures.append((rel, str(exc)))
                print(f"[FAILED] {label_list}: {exc}", file=sys.stderr, flush=True)

    print(
        f"TTS summary: generated={counts['generated']} cached={counts['cached']} failed={len(failures)}",
        flush=True,
    )
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
