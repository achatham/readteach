"""Media and private audio clip storage abstraction (Local filesystem vs Google Cloud Storage)."""

from __future__ import annotations

import logging
import mimetypes
import os
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator

from fastapi import HTTPException, Request, Response
from fastapi.responses import FileResponse, StreamingResponse

from backend.db import get_clips_dir, get_media_dir

logger = logging.getLogger(__name__)

MIME_BY_EXT: dict[str, str] = {
    ".webm": "audio/webm",
    ".m4a": "audio/mp4",
    ".mp4": "video/mp4",
    ".aac": "audio/aac",
    ".wav": "audio/wav",
    ".ogg": "audio/ogg",
    ".mp3": "audio/mpeg",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".svg": "image/svg+xml",
    ".ttf": "font/ttf",
    ".webmanifest": "application/manifest+json",
    ".js": "application/javascript",
    ".mjs": "application/javascript",
    ".css": "text/css",
    ".html": "text/html",
    ".json": "application/json",
    ".ico": "image/x-icon",
    ".txt": "text/plain",
}

_GCS_STREAM_CHUNK_BYTES = 1024 * 1024  # 1 MiB per ranged download chunk
_DEFAULT_LIST_CACHE_TTL_S = 120.0

_STORAGE_OVERRIDE: MediaStorage | None = None
_GCS_CACHE_LOCK = threading.Lock()
_GCS_STORAGE_CACHE: dict[str, GcsMediaStorage] = {}


@dataclass(frozen=True)
class MediaStat:
    size: int
    content_type: str
    etag: str | None = None


def get_storage_mode() -> str:
    """Return active storage mode: 'local' (default) or 'gcs'."""
    mode = os.environ.get("READTEACH_STORAGE", "local").strip().lower()
    return "gcs" if mode == "gcs" else "local"


def get_gcs_bucket_name() -> str:
    return os.environ.get("READTEACH_GCS_BUCKET", "").strip()


def normalize_storage_key(key: str) -> str:
    """Validate and normalize a relative storage key (e.g. 'media/audio/words/cat.mp3')."""
    raw = (key or "").strip().lstrip("/")
    if not raw or "\x00" in raw or "\\" in raw:
        raise ValueError(f"Invalid storage key: {key!r}")
    parts = [p for p in raw.split("/") if p != ""]
    if not parts or any(p in {".", ".."} for p in parts):
        raise ValueError(f"Invalid storage key: {key!r}")
    return "/".join(parts)


def guess_content_type(key_or_path: str | Path) -> str:
    ext = Path(str(key_or_path)).suffix.lower()
    if ext in MIME_BY_EXT:
        return MIME_BY_EXT[ext]
    guessed, _ = mimetypes.guess_type(str(key_or_path))
    return guessed or "application/octet-stream"


def parse_range_header(range_header: str, file_size: int) -> tuple[int, int]:
    """Parse RFC 7233 single-range header into inclusive (start, end) byte offsets."""
    m = re.match(r"^bytes=(\d*)-(\d*)$", range_header.strip())
    if not m or (m.group(1) == "" and m.group(2) == ""):
        raise HTTPException(
            status_code=416,
            detail="Invalid Range header",
            headers={"Content-Range": f"bytes */{file_size}"},
        )
    start_s, end_s = m.group(1), m.group(2)
    if file_size == 0:
        raise HTTPException(
            status_code=416,
            detail="Empty file range",
            headers={"Content-Range": "bytes */0"},
        )
    if start_s == "":
        suffix_len = int(end_s)
        if suffix_len <= 0:
            raise HTTPException(
                status_code=416,
                detail="Invalid suffix range",
                headers={"Content-Range": f"bytes */{file_size}"},
            )
        start = max(0, file_size - suffix_len)
        end = file_size - 1
    else:
        start = int(start_s)
        end = int(end_s) if end_s != "" else file_size - 1
        if start >= file_size or end < start:
            raise HTTPException(
                status_code=416,
                detail="Requested range not satisfiable",
                headers={"Content-Range": f"bytes */{file_size}"},
            )
        end = min(end, file_size - 1)
    return start, end


def _etag_matches(if_none_match: str | None, current_etag: str | None) -> bool:
    """Return True if an HTTP If-None-Match header matches current_etag (RFC 9110 weak comparison)."""
    if not if_none_match or not current_etag:
        return False
    norm_cur = current_etag.strip()
    if norm_cur.startswith("W/"):
        norm_cur = norm_cur[2:].strip()
    for raw_tag in if_none_match.split(","):
        tag = raw_tag.strip()
        if not tag:
            continue
        if tag == "*":
            return True
        if tag.startswith("W/"):
            tag = tag[2:].strip()
        if tag == norm_cur:
            return True
    return False


class MediaStorage:
    """Abstract storage interface for active media (`media/...`) and private clips (`clips/...`)."""

    def read_bytes(self, key: str) -> bytes | None:
        raise NotImplementedError

    def write_bytes(self, key: str, data: bytes, content_type: str | None = None) -> None:
        raise NotImplementedError

    def delete(self, key: str) -> None:
        raise NotImplementedError

    def stat(self, key: str) -> MediaStat | None:
        raise NotImplementedError

    def exists(self, key: str, *, min_size: int = 0) -> bool:
        st = self.stat(key)
        return st is not None and st.size >= min_size

    def list_prefix(self, prefix: str) -> list[str]:
        return sorted(self.list_sizes_prefix(prefix).keys())

    def list_sizes_prefix(self, prefix: str) -> dict[str, int]:
        raise NotImplementedError

    def serve_range(
        self,
        request: Request,
        key: str,
        *,
        cache_control: str | None = None,
    ) -> Response:
        raise NotImplementedError


def _iter_file_range(file_path: Path, start: int, end: int, chunk_size: int = 65536) -> Iterator[bytes]:
    remaining = end - start + 1
    with file_path.open("rb") as fh:
        fh.seek(start)
        while remaining > 0:
            data = fh.read(min(chunk_size, remaining))
            if not data:
                break
            remaining -= len(data)
            yield data


class LocalMediaStorage(MediaStorage):
    """Filesystem-backed storage resolving clips/ -> get_clips_dir() and media/ -> get_media_dir()."""

    def _resolve_path(self, key: str) -> Path:
        norm = normalize_storage_key(key)
        head, _, rest = norm.partition("/")
        if head == "clips":
            root = get_clips_dir().resolve()
        elif head == "media":
            root = get_media_dir().resolve()
        else:
            raise ValueError(f"Unsupported storage prefix '{head}' in key {key!r}")
        if not rest:
            return root
        target = (root / rest).resolve()
        if not target.is_relative_to(root):
            raise ValueError(f"Path traversal blocked for key {key!r}")
        return target

    def read_bytes(self, key: str) -> bytes | None:
        path = self._resolve_path(key)
        if not path.is_file():
            return None
        return path.read_bytes()

    def write_bytes(self, key: str, data: bytes, content_type: str | None = None) -> None:
        path = self._resolve_path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def delete(self, key: str) -> None:
        path = self._resolve_path(key)
        path.unlink(missing_ok=True)

    def stat(self, key: str) -> MediaStat | None:
        path = self._resolve_path(key)
        if not path.is_file():
            return None
        st = path.stat()
        return MediaStat(
            size=st.st_size,
            content_type=guess_content_type(path),
            etag=f'"{st.st_size}-{st.st_mtime_ns}"',
        )

    def list_sizes_prefix(self, prefix: str) -> dict[str, int]:
        norm = normalize_storage_key(prefix.rstrip("/"))
        head, _, rest = norm.partition("/")
        if head == "clips":
            root = get_clips_dir().resolve()
        elif head == "media":
            root = get_media_dir().resolve()
        else:
            return {}
        target_dir = (root / rest).resolve() if rest else root
        if not target_dir.is_relative_to(root) or not target_dir.is_dir():
            return {}
        out: dict[str, int] = {}
        for p in target_dir.rglob("*"):
            if p.is_file():
                rel = p.relative_to(root).as_posix()
                out[f"{head}/{rel}"] = p.stat().st_size
        return out

    def serve_range(
        self,
        request: Request,
        key: str,
        *,
        cache_control: str | None = None,
    ) -> Response:
        try:
            file_path = self._resolve_path(key)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        if not file_path.is_file():
            raise HTTPException(status_code=404, detail="File not found")

        st = file_path.stat()
        file_size = st.st_size
        media_type = guess_content_type(file_path)
        base_headers: dict[str, str] = {
            "Accept-Ranges": "bytes",
            "ETag": f'"{file_size}-{st.st_mtime_ns}"',
        }
        if cache_control:
            base_headers["Cache-Control"] = cache_control

        range_header = request.headers.get("range")
        if not range_header and _etag_matches(
            request.headers.get("if-none-match"), base_headers.get("ETag")
        ):
            return Response(status_code=304, headers=base_headers)
        if range_header:
            start, end = parse_range_header(range_header, file_size)
            content_length = end - start + 1
            headers = {
                **base_headers,
                "Content-Range": f"bytes {start}-{end}/{file_size}",
                "Content-Length": str(content_length),
            }
            if request.method == "HEAD":
                return Response(status_code=206, headers=headers, media_type=media_type)
            return StreamingResponse(
                _iter_file_range(file_path, start, end),
                status_code=206,
                headers=headers,
                media_type=media_type,
            )

        headers = {**base_headers, "Content-Length": str(file_size)}
        if request.method == "HEAD":
            return Response(status_code=200, headers=headers, media_type=media_type)
        return FileResponse(file_path, media_type=media_type, headers=headers)


class GcsMediaStorage(MediaStorage):
    """Google Cloud Storage backend with HTTP 206 Range streaming and cached prefix listings."""

    def __init__(
        self,
        bucket_name: str,
        *,
        client: Any = None,
        cache_ttl_seconds: float = _DEFAULT_LIST_CACHE_TTL_S,
    ) -> None:
        if not bucket_name:
            raise ValueError("READTEACH_GCS_BUCKET must be configured when READTEACH_STORAGE=gcs")
        self.bucket_name = bucket_name
        self._client = client
        self._bucket: Any = None
        self._cache_ttl_seconds = max(0.0, float(cache_ttl_seconds))
        self._cache_lock = threading.Lock()
        self._prefix_cache: dict[str, tuple[float, dict[str, int]]] = {}

    def _get_client(self) -> Any:
        if self._client is None:
            from google.cloud import storage

            self._client = storage.Client()
        return self._client

    def _get_bucket(self) -> Any:
        if self._bucket is None:
            self._bucket = self._get_client().bucket(self.bucket_name)
        return self._bucket

    def _invalidate_cache_for_key(self, norm_key: str) -> None:
        with self._cache_lock:
            stale = [
                pref
                for pref in self._prefix_cache
                if norm_key.startswith(pref) or pref.startswith(norm_key)
            ]
            for pref in stale:
                self._prefix_cache.pop(pref, None)

    def clear_cache(self) -> None:
        with self._cache_lock:
            self._prefix_cache.clear()

    def _is_not_found(self, exc: Exception) -> bool:
        code = getattr(exc, "code", None)
        if code == 404:
            return True
        name = type(exc).__name__
        return name in {"NotFound", "FileNotFoundError"}

    def read_bytes(self, key: str) -> bytes | None:
        norm = normalize_storage_key(key)
        blob = self._get_bucket().blob(norm)
        try:
            return bytes(blob.download_as_bytes())
        except Exception as exc:  # noqa: BLE001
            if self._is_not_found(exc):
                return None
            raise

    def write_bytes(self, key: str, data: bytes, content_type: str | None = None) -> None:
        norm = normalize_storage_key(key)
        ct = content_type or guess_content_type(norm)
        blob = self._get_bucket().blob(norm)
        blob.upload_from_string(data, content_type=ct)
        self._invalidate_cache_for_key(norm)

    def delete(self, key: str) -> None:
        norm = normalize_storage_key(key)
        blob = self._get_bucket().blob(norm)
        try:
            blob.delete()
        except Exception as exc:  # noqa: BLE001
            if not self._is_not_found(exc):
                raise
        self._invalidate_cache_for_key(norm)

    def stat(self, key: str) -> MediaStat | None:
        norm = normalize_storage_key(key)
        blob = self._get_bucket().blob(norm)
        try:
            blob.reload()
        except Exception as exc:  # noqa: BLE001
            if self._is_not_found(exc):
                return None
            raise
        size = int(blob.size or 0)
        ct = str(blob.content_type or "") or guess_content_type(norm)
        raw_etag = getattr(blob, "etag", None)
        etag = f'"{raw_etag}"' if raw_etag and not str(raw_etag).startswith('"') else raw_etag
        return MediaStat(size=size, content_type=ct, etag=etag)

    def list_sizes_prefix(self, prefix: str) -> dict[str, int]:
        norm_prefix = normalize_storage_key(prefix.rstrip("/")) + "/"
        now = time.monotonic()
        with self._cache_lock:
            cached = self._prefix_cache.get(norm_prefix)
            if cached is not None and (now - cached[0]) < self._cache_ttl_seconds:
                return dict(cached[1])

        blobs = self._get_client().list_blobs(self.bucket_name, prefix=norm_prefix)
        result: dict[str, int] = {}
        for b in blobs:
            name = str(getattr(b, "name", "") or "")
            if name and not name.endswith("/"):
                result[name] = int(getattr(b, "size", 0) or 0)

        with self._cache_lock:
            self._prefix_cache[norm_prefix] = (now, result)
        return dict(result)

    def _iter_blob_range(
        self,
        blob: Any,
        start: int,
        end: int,
        chunk_size: int = _GCS_STREAM_CHUNK_BYTES,
    ) -> Iterator[bytes]:
        pos = start
        while pos <= end:
            chunk_end = min(end, pos + chunk_size - 1)
            data = bytes(blob.download_as_bytes(start=pos, end=chunk_end))
            if not data:
                break
            yield data
            pos += len(data)

    def serve_range(
        self,
        request: Request,
        key: str,
        *,
        cache_control: str | None = None,
    ) -> Response:
        try:
            norm = normalize_storage_key(key)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        blob = self._get_bucket().blob(norm)
        try:
            blob.reload()
        except Exception as exc:  # noqa: BLE001
            if self._is_not_found(exc):
                raise HTTPException(status_code=404, detail="File not found") from exc
            raise

        file_size = int(blob.size or 0)
        media_type = str(blob.content_type or "") or guess_content_type(norm)
        raw_etag = getattr(blob, "etag", None)
        base_headers: dict[str, str] = {"Accept-Ranges": "bytes"}
        if raw_etag:
            etag_str = str(raw_etag)
            base_headers["ETag"] = etag_str if etag_str.startswith('"') else f'"{etag_str}"'
        if cache_control:
            base_headers["Cache-Control"] = cache_control

        range_header = request.headers.get("range")
        if not range_header and _etag_matches(
            request.headers.get("if-none-match"), base_headers.get("ETag")
        ):
            return Response(status_code=304, headers=base_headers)
        if range_header:
            start, end = parse_range_header(range_header, file_size)
            content_length = end - start + 1
            headers = {
                **base_headers,
                "Content-Range": f"bytes {start}-{end}/{file_size}",
                "Content-Length": str(content_length),
            }
            if request.method == "HEAD":
                return Response(status_code=206, headers=headers, media_type=media_type)
            return StreamingResponse(
                self._iter_blob_range(blob, start, end),
                status_code=206,
                headers=headers,
                media_type=media_type,
            )

        headers = {**base_headers, "Content-Length": str(file_size)}
        if request.method == "HEAD":
            return Response(status_code=200, headers=headers, media_type=media_type)
        if file_size == 0:
            return Response(content=b"", status_code=200, headers=headers, media_type=media_type)
        return StreamingResponse(
            self._iter_blob_range(blob, 0, file_size - 1),
            status_code=200,
            headers=headers,
            media_type=media_type,
        )


def set_media_storage_override(storage: MediaStorage | None) -> None:
    """Inject or clear a test storage instance."""
    global _STORAGE_OVERRIDE
    _STORAGE_OVERRIDE = storage


def get_media_storage() -> MediaStorage:
    """Return the active MediaStorage (LocalMediaStorage by default, or GcsMediaStorage)."""
    if _STORAGE_OVERRIDE is not None:
        return _STORAGE_OVERRIDE
    if get_storage_mode() == "gcs":
        bucket = get_gcs_bucket_name()
        with _GCS_CACHE_LOCK:
            cached = _GCS_STORAGE_CACHE.get(bucket)
            if cached is None:
                cached = GcsMediaStorage(bucket)
                _GCS_STORAGE_CACHE[bucket] = cached
            return cached
    return LocalMediaStorage()
