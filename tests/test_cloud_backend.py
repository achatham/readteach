"""Comprehensive cloud backend tests: Firebase Auth, GCS Storage, FirestoreStore, and Migration."""

from __future__ import annotations

import base64
import copy
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend import auth, judge, reward_videos, server, solo, srs
from backend.db import init_db
from backend.db_firestore import FirestoreStore, set_firestore_client_override
from backend.storage import GcsMediaStorage, set_media_storage_override
from backend.store import AUTOINCREMENT_TABLES

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import migrate_sqlite_to_cloud as migrator  # noqa: E402


# ---------------------------------------------------------------------------
# In-Memory Fake GCS Client
# ---------------------------------------------------------------------------

class FakeNotFound(Exception):
    code = 404


class FakeBlob:
    def __init__(self, bucket: FakeBucket, name: str) -> None:
        self._bucket = bucket
        self.name = name
        self.size: int | None = None
        self.content_type: str | None = None
        self.etag: str | None = None
        self.md5_hash: str | None = None
        self._sync_meta()

    def _sync_meta(self) -> None:
        entry = self._bucket._objects.get(self.name)
        if entry is not None:
            data, ct, etag, md5_b64 = entry
            self.size = len(data)
            self.content_type = ct
            self.etag = etag
            self.md5_hash = md5_b64

    def upload_from_string(self, data: bytes | str, content_type: str | None = None) -> None:
        raw = data.encode("utf-8") if isinstance(data, str) else bytes(data)
        digest = hashlib.md5(raw).digest()
        md5_b64 = base64.b64encode(digest).decode("ascii")
        etag = hashlib.md5(raw).hexdigest()
        ct = content_type or "application/octet-stream"
        self._bucket._objects[self.name] = (raw, ct, etag, md5_b64)
        self._sync_meta()

    def upload_from_filename(self, filename: str, content_type: str | None = None) -> None:
        raw = Path(filename).read_bytes()
        self.upload_from_string(raw, content_type=content_type)

    def reload(self) -> None:
        if self.name not in self._bucket._objects:
            raise FakeNotFound(f"Object not found: {self.name}")
        self._sync_meta()

    def download_as_bytes(self, start: int | None = None, end: int | None = None) -> bytes:
        if self.name not in self._bucket._objects:
            raise FakeNotFound(f"Object not found: {self.name}")
        raw = self._bucket._objects[self.name][0]
        if start is None and end is None:
            return raw
        s = 0 if start is None else int(start)
        e = (len(raw) - 1) if end is None else int(end)
        # Matches google-cloud-storage inclusive [start, end] semantics
        return raw[s : e + 1]

    def delete(self) -> None:
        if self.name not in self._bucket._objects:
            raise FakeNotFound(f"Object not found: {self.name}")
        del self._bucket._objects[self.name]


class FakeBucket:
    def __init__(self, name: str) -> None:
        self.name = name
        self._objects: dict[str, tuple[bytes, str, str, str]] = {}

    def blob(self, name: str) -> FakeBlob:
        return FakeBlob(self, name)


class FakeGcsClient:
    def __init__(self) -> None:
        self._buckets: dict[str, FakeBucket] = {}
        self.list_blobs_calls = 0

    def bucket(self, name: str) -> FakeBucket:
        if name not in self._buckets:
            self._buckets[name] = FakeBucket(name)
        return self._buckets[name]

    def list_blobs(self, bucket_name: str, prefix: str | None = None) -> list[FakeBlob]:
        self.list_blobs_calls += 1
        bkt = self.bucket(bucket_name)
        out: list[FakeBlob] = []
        for obj_name in sorted(bkt._objects.keys()):
            if prefix is None or obj_name.startswith(prefix):
                out.append(bkt.blob(obj_name))
        return out


# ---------------------------------------------------------------------------
# In-Memory Fake Firestore Client (full subcollections, batch, transactions)
# ---------------------------------------------------------------------------

class FakeDocSnapshot:
    def __init__(self, ref: FakeDocRef, data: dict[str, Any] | None) -> None:
        self.reference = ref
        self.id = ref.id
        self._data = copy.deepcopy(data) if data is not None else None
        self.exists = data is not None

    def to_dict(self) -> dict[str, Any] | None:
        return copy.deepcopy(self._data)


class FakeDocRef:
    def __init__(self, client: FakeFirestoreClient, path: tuple[str, ...]) -> None:
        self._client = client
        self._path = path
        self.id = path[-1]

    def collection(self, name: str) -> FakeCollectionRef:
        return FakeCollectionRef(self._client, (*self._path, name))

    def get(self, transaction: Any = None) -> FakeDocSnapshot:
        return FakeDocSnapshot(self, self._client._docs.get(self._path))

    def set(self, data: dict[str, Any], merge: bool = False) -> None:
        if merge and self._path in self._client._docs:
            merged = copy.deepcopy(self._client._docs[self._path])
            merged.update(copy.deepcopy(data))
            self._client._docs[self._path] = merged
        else:
            self._client._docs[self._path] = copy.deepcopy(data)

    def update(self, fields: dict[str, Any]) -> None:
        if self._path not in self._client._docs:
            raise KeyError(f"Document does not exist: {'/'.join(self._path)}")
        self._client._docs[self._path].update(copy.deepcopy(fields))

    def delete(self) -> None:
        self._client._docs.pop(self._path, None)


class FakeCollectionRef:
    def __init__(self, client: FakeFirestoreClient, path: tuple[str, ...]) -> None:
        self._client = client
        self._path = path

    def document(self, doc_id: str) -> FakeDocRef:
        return FakeDocRef(self._client, (*self._path, str(doc_id)))

    def stream(self) -> list[FakeDocSnapshot]:
        prefix_len = len(self._path)
        snaps: list[FakeDocSnapshot] = []
        for path, data in list(self._client._docs.items()):
            if len(path) == prefix_len + 1 and path[:prefix_len] == self._path:
                snaps.append(FakeDocSnapshot(FakeDocRef(self._client, path), data))
        return snaps


class FakeWriteBatch:
    def __init__(self, client: FakeFirestoreClient) -> None:
        self._client = client
        self._ops: list[tuple[str, FakeDocRef, dict[str, Any], bool]] = []

    def set(self, ref: FakeDocRef, data: dict[str, Any], merge: bool = False) -> None:
        self._ops.append(("set", ref, copy.deepcopy(data), merge))

    def update(self, ref: FakeDocRef, fields: dict[str, Any]) -> None:
        self._ops.append(("update", ref, copy.deepcopy(fields), False))

    def delete(self, ref: FakeDocRef) -> None:
        self._ops.append(("delete", ref, {}, False))

    def commit(self) -> None:
        for op, ref, data, merge in self._ops:
            if op == "set":
                ref.set(data, merge=merge)
            elif op == "update":
                ref.update(data)
            elif op == "delete":
                ref.delete()
        self._ops.clear()


class FakeTransaction:
    def __init__(self, client: FakeFirestoreClient) -> None:
        self._client = client

    def set(self, ref: FakeDocRef, data: dict[str, Any], merge: bool = False) -> None:
        ref.set(data, merge=merge)

    def update(self, ref: FakeDocRef, fields: dict[str, Any]) -> None:
        ref.update(fields)

    def run(self, fn: Any) -> Any:
        return fn(self)


class FakeFirestoreClient:
    def __init__(self) -> None:
        self._docs: dict[tuple[str, ...], dict[str, Any]] = {}

    def collection(self, name: str) -> FakeCollectionRef:
        return FakeCollectionRef(self, (name,))

    def batch(self) -> FakeWriteBatch:
        return FakeWriteBatch(self)

    def transaction(self) -> FakeTransaction:
        return FakeTransaction(self)

    def get_all(self, refs: list[FakeDocRef]) -> list[FakeDocSnapshot]:
        return [ref.get() for ref in refs]


# ---------------------------------------------------------------------------
# Fake Firebase Auth Module
# ---------------------------------------------------------------------------

class FakeFirebaseAuth:
    def __init__(self) -> None:
        self.id_tokens: dict[str, dict[str, Any]] = {}
        self.session_cookies: dict[str, dict[str, Any]] = {}
        self.created_cookies: list[tuple[str, int]] = []

    def register_id_token(self, token: str, email: str, *, email_verified: bool = True, uid: str = "u1") -> None:
        self.id_tokens[token] = {
            "email": email,
            "email_verified": email_verified,
            "uid": uid,
            "name": email.split("@")[0],
        }

    def verify_id_token(self, token: str) -> dict[str, Any]:
        if token not in self.id_tokens:
            raise ValueError("Invalid ID token")
        return dict(self.id_tokens[token])

    def create_session_cookie(self, id_token: str, expires_in: Any) -> str:
        claims = self.verify_id_token(id_token)
        secs = int(expires_in.total_seconds())
        cookie_val = f"sess_{claims['uid']}_{claims['email']}"
        self.session_cookies[cookie_val] = claims
        self.created_cookies.append((cookie_val, secs))
        return cookie_val

    def verify_session_cookie(self, cookie_val: str, check_revoked: bool = False) -> dict[str, Any]:
        if cookie_val not in self.session_cookies:
            raise ValueError("Invalid session cookie")
        return dict(self.session_cookies[cookie_val])


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture()
def cloud_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Wire FastAPI to in-memory FakeFirestoreClient + FakeGcsClient + FakeFirebaseAuth."""
    fs_client = FakeFirestoreClient()
    gcs_client = FakeGcsClient()
    gcs_storage = GcsMediaStorage("demo-project-media", client=gcs_client, cache_ttl_seconds=60.0)
    fb_auth = FakeFirebaseAuth()

    # Seed sample audio & video assets in fake GCS
    for w in (
        "a", "the", "is", "and", "big", "red", "pot", "mat", "blue", "one", "down",
        "find", "play", "me", "funny", "for", "go", "little", "come", "here",
        "bag", "bog", "bug", "sip", "sap", "sop", "tap", "tip", "top", "hat",
        "hot", "hut", "cap", "cop", "cup", "dig", "dog", "chip", "chop",
        "dish", "dash", "did", "dad", "bed", "bad", "rid", "fed", "fat", "fit",
        "cape", "tape", "mad", "made", "mud", "shop", "ship", "fish", "wish",
        "cat", "sun", "fun", "run", "pat", "dug", "hop", "said", "cake", "two",
    ):
        gcs_storage.write_bytes(f"media/audio/words/{w}.mp3", b"ID3fake-mp3-" + w.encode(), "audio/mpeg")
    gcs_storage.write_bytes("media/videos/rewards/reward_muppet_stars.mp4", b"\x00\x00\x00\x18ftyp" + b"A" * 2048, "video/mp4")
    gcs_storage.write_bytes("media/videos/rewards/reward_muppet_stars.jpg", b"\xff\xd8\xff\xe0" + b"B" * 200, "image/jpeg")
    gcs_storage.write_bytes("media/art/books/book_u1_p5.png", b"\x89PNG\r\n\x1a\n" + b"P" * 100, "image/png")

    monkeypatch.setenv("READTEACH_BACKEND", "firestore")
    monkeypatch.setenv("READTEACH_STORAGE", "gcs")
    monkeypatch.setenv("READTEACH_GCS_BUCKET", "demo-project-media")
    monkeypatch.setenv("READTEACH_AUTH_MODE", "none")
    monkeypatch.setenv("READTEACH_DISABLE_STARTUP_REFILL", "1")
    monkeypatch.setenv("READTEACH_DISABLE_REWARD_ART", "1")
    monkeypatch.setenv("READTEACH_GEMINI_ENV_PATH", str(tmp_path / "no_gemini.env"))
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    set_firestore_client_override(fs_client)
    set_media_storage_override(gcs_storage)
    auth.set_firebase_auth_override(fb_auth)

    try:
        with TestClient(server.app) as client:
            yield {
                "client": client,
                "fs_client": fs_client,
                "gcs_client": gcs_client,
                "gcs_storage": gcs_storage,
                "fb_auth": fb_auth,
                "tmp_path": tmp_path,
            }
    finally:
        set_firestore_client_override(None)
        set_media_storage_override(None)
        auth.set_firebase_auth_override(None)


# ---------------------------------------------------------------------------
# 1. Firebase Auth Tests
# ---------------------------------------------------------------------------

def test_auth_none_mode_and_firebase_gating(cloud_env, monkeypatch: pytest.MonkeyPatch) -> None:
    client: TestClient = cloud_env["client"]
    fb_auth: FakeFirebaseAuth = cloud_env["fb_auth"]

    # Mode = none: /api/auth/me returns local@dev and endpoints work without auth
    me_none = client.get("/api/auth/me")
    assert me_none.status_code == 200
    assert me_none.json() == {"ok": True, "email": "local@dev", "auth_mode": "none"}
    assert client.get("/api/profiles").status_code == 200

    # Enable Firebase Auth mode
    monkeypatch.setenv("READTEACH_AUTH_MODE", "firebase")
    monkeypatch.setenv("READTEACH_COOKIE_SECURE", "0")  # TestClient runs over http://testserver

    fb_auth.register_id_token("tok_andrew", "parent@example.com", email_verified=True, uid="uid_andrew")
    fb_auth.register_id_token("tok_iris", "Reader.reader@example.com", email_verified=True, uid="uid_iris")
    fb_auth.register_id_token("tok_unverified", "parent@example.com", email_verified=False, uid="uid_unver")
    fb_auth.register_id_token("tok_stranger", "stranger@example.com", email_verified=True, uid="uid_bad")

    # /api/health is exempt
    assert client.get("/api/health").status_code == 200

    # Unauthenticated -> 401 across API + media + clips + /api/auth/me
    for path in (
        "/api/profiles",
        "/api/auth/me",
        "/api/media/art/books/book_u1_p5.png",
        "/api/clips/reader/nonexistent.webm",
    ):
        r = client.get(path)
        assert r.status_code == 401, f"Expected 401 for {path}, got {r.status_code}"
        assert r.json()["detail"] == "unauthenticated"

    # Bad Bearer token -> 401
    r_bad = client.get("/api/profiles", headers={"Authorization": "Bearer bogus"})
    assert r_bad.status_code == 401

    # Unlisted email -> 403 with clear JSON + email
    r_403 = client.get("/api/profiles", headers={"Authorization": "Bearer tok_stranger"})
    assert r_403.status_code == 403
    assert r_403.json() == {"detail": "not_authorized", "email": "stranger@example.com"}

    # Unverified email -> 403
    r_unver = client.get("/api/profiles", headers={"Authorization": "Bearer tok_unverified"})
    assert r_unver.status_code == 403
    assert r_unver.json()["detail"] == "not_authorized"

    # Allowlisted Bearer token -> 200
    r_ok = client.get("/api/auth/me", headers={"Authorization": "Bearer tok_iris"})
    assert r_ok.status_code == 200
    assert r_ok.json() == {"ok": True, "email": "reader.reader@example.com", "auth_mode": "firebase"}
    assert client.get("/api/profiles", headers={"Authorization": "Bearer tok_andrew"}).status_code == 200

    # Custom READTEACH_ALLOWED_EMAILS override
    monkeypatch.setenv("READTEACH_ALLOWED_EMAILS", "custom@family.org")
    fb_auth.register_id_token("tok_custom", "custom@family.org", email_verified=True, uid="uid_c")
    assert client.get("/api/profiles", headers={"Authorization": "Bearer tok_andrew"}).status_code == 403
    assert client.get("/api/profiles", headers={"Authorization": "Bearer tok_custom"}).status_code == 200
    monkeypatch.delenv("READTEACH_ALLOWED_EMAILS", raising=False)

    # POST /api/auth/session rejects missing/invalid (401) and unlisted (403)
    assert client.post("/api/auth/session").status_code == 401
    assert client.post("/api/auth/session", headers={"Authorization": "Bearer tok_stranger"}).status_code == 403

    # POST /api/auth/session with allowlisted Bearer mints 14-day HttpOnly SameSite=Lax __session cookie
    monkeypatch.setenv("READTEACH_COOKIE_SECURE", "1")
    sess_resp = client.post("/api/auth/session", headers={"Authorization": "Bearer tok_andrew"})
    assert sess_resp.status_code == 200
    assert sess_resp.json() == {"ok": True, "email": "parent@example.com"}
    set_cookie_hdr = sess_resp.headers.get("set-cookie", "")
    assert "__session=" in set_cookie_hdr
    assert "HttpOnly" in set_cookie_hdr
    assert "Secure" in set_cookie_hdr
    assert "SameSite=lax" in set_cookie_hdr.lower() or "samesite=lax" in set_cookie_hdr.lower()
    assert f"Max-Age={14 * 24 * 3600}" in set_cookie_hdr
    assert fb_auth.created_cookies[-1][1] == 14 * 24 * 3600

    # Requests using ONLY __session cookie (simulating <audio>/<video>/<img>/export.jsonl) succeed
    cookie_val = fb_auth.created_cookies[-1][0]
    client.cookies.set("__session", cookie_val)
    r_cookie_me = client.get("/api/auth/me")
    assert r_cookie_me.status_code == 200
    assert r_cookie_me.json()["email"] == "parent@example.com"

    r_cookie_media = client.get("/api/media/art/books/book_u1_p5.png")
    assert r_cookie_media.status_code == 200
    assert r_cookie_media.content.startswith(b"\x89PNG")

    # POST /api/auth/logout clears __session cookie
    logout_resp = client.post("/api/auth/logout")
    assert logout_resp.status_code == 200
    assert logout_resp.json() == {"ok": True}
    assert "__session=" in logout_resp.headers.get("set-cookie", "")
    client.cookies.clear()
    assert client.get("/api/auth/me").status_code == 401


# ---------------------------------------------------------------------------
# 2. GCS Media Storage, Range 206, HEAD, Caching & Clips Tests
# ---------------------------------------------------------------------------

def test_gcs_storage_range_head_cache_and_clips(cloud_env) -> None:
    client: TestClient = cloud_env["client"]
    gcs_client: FakeGcsClient = cloud_env["gcs_client"]
    gcs_storage: GcsMediaStorage = cloud_env["gcs_storage"]

    payload = bytes(range(256))
    gcs_storage.write_bytes("media/videos/test_range.mp4", payload, content_type="video/mp4")

    # HEAD full
    r_head = client.head("/api/media/videos/test_range.mp4")
    assert r_head.status_code == 200
    assert r_head.headers["accept-ranges"] == "bytes"
    assert r_head.headers["content-length"] == "256"
    assert r_head.headers["content-type"] == "video/mp4"
    assert r_head.headers["cache-control"] == "private, no-cache"
    etag_v1 = r_head.headers.get("etag")
    assert etag_v1
    assert r_head.content == b""

    # Conditional GET with matching ETag -> 304 Not Modified (zero bytes streamed)
    r_304 = client.get("/api/media/videos/test_range.mp4", headers={"If-None-Match": etag_v1})
    assert r_304.status_code == 304
    assert r_304.headers.get("etag") == etag_v1
    assert r_304.content == b""

    # Overwriting a GCS media object (e.g. regenerated fin.mp3) changes ETag and immediately serves fresh 200
    gcs_storage.write_bytes("media/audio/words/fin.mp3", b"ID3fin_v1_bytes", content_type="audio/mpeg")
    r_fin1 = client.get("/api/media/audio/words/fin.mp3")
    assert r_fin1.status_code == 200
    assert r_fin1.content == b"ID3fin_v1_bytes"
    fin_etag1 = r_fin1.headers["etag"]
    assert client.get("/api/media/audio/words/fin.mp3", headers={"If-None-Match": fin_etag1}).status_code == 304

    gcs_storage.write_bytes("media/audio/words/fin.mp3", b"ID3fin_v2_fresh_bytes", content_type="audio/mpeg")
    r_fin2 = client.get("/api/media/audio/words/fin.mp3", headers={"If-None-Match": fin_etag1})
    assert r_fin2.status_code == 200
    assert r_fin2.content == b"ID3fin_v2_fresh_bytes"
    assert r_fin2.headers["etag"] != fin_etag1

    # GET Range 0-15
    r_206 = client.get("/api/media/videos/test_range.mp4", headers={"Range": "bytes=0-15"})
    assert r_206.status_code == 206
    assert r_206.headers["content-range"] == "bytes 0-15/256"
    assert r_206.headers["content-length"] == "16"
    assert r_206.content == payload[0:16]

    # GET Suffix Range -10
    r_suf = client.get("/api/media/videos/test_range.mp4", headers={"Range": "bytes=-10"})
    assert r_suf.status_code == 206
    assert r_suf.headers["content-range"] == "bytes 246-255/256"
    assert r_suf.content == payload[-10:]

    # HEAD Range
    r_h206 = client.head("/api/media/videos/test_range.mp4", headers={"Range": "bytes=10-19"})
    assert r_h206.status_code == 206
    assert r_h206.headers["content-range"] == "bytes 10-19/256"
    assert r_h206.headers["content-length"] == "10"
    assert r_h206.content == b""

    # Invalid Range -> 416
    r_416 = client.get("/api/media/videos/test_range.mp4", headers={"Range": "bytes=999-1000"})
    assert r_416.status_code == 416
    assert r_416.headers["content-range"] == "bytes */256"

    # Missing file -> 404; traversal -> 400
    assert client.get("/api/media/videos/nope.mp4").status_code == 404
    assert client.get("/api/media/videos/..%2F..%2Fsecret.txt").status_code == 400

    # Prefix listing cache: available_word_audio_set hits list_blobs once across calls, invalidates on write
    gcs_storage.clear_cache()
    calls_before = gcs_client.list_blobs_calls
    s1 = solo.available_word_audio_set()
    s2 = solo.available_word_audio_set()
    assert "ship" in s1 and s1 == s2
    assert gcs_client.list_blobs_calls == calls_before + 1

    gcs_storage.write_bytes("media/audio/words/zebra.mp3", b"ID3zebra", "audio/mpeg")
    s3 = solo.available_word_audio_set()
    assert "zebra" in s3
    assert gcs_client.list_blobs_calls == calls_before + 2

    # Upload private clip -> stored in GCS clips/reader/... + dedup + Range streaming
    clip_bytes = b"OggS" + b"\x11\x22\x33\x44" * 64
    up1 = client.post(
        "/api/profiles/reader/audio/clips",
        data={
            "session_id": "sess_gcs_1",
            "node_id": "u1_l1",
            "context_type": "reading_session",
            "expected_text": "ship fish",
            "duration_ms": "3200",
            "client_clip_key": "dedup-key-1",
        },
        files={"file": ("clip.webm", clip_bytes, "audio/webm")},
    )
    assert up1.status_code == 200
    c1 = up1.json()
    assert c1["file_path"].startswith("clips/reader/")
    assert gcs_storage.read_bytes(c1["file_path"]) == clip_bytes

    # Duplicate client_clip_key returns same clip_id
    up2 = client.post(
        "/api/profiles/reader/audio/clips",
        data={
            "session_id": "sess_gcs_1",
            "node_id": "u1_l1",
            "context_type": "reading_session",
            "client_clip_key": "dedup-key-1",
        },
        files={"file": ("clip.webm", clip_bytes, "audio/webm")},
    )
    assert up2.status_code == 200
    assert up2.json()["clip_id"] == c1["clip_id"]
    assert up2.json()["deduplicated"] is True

    # Range-stream clip from GCS
    r_clip = client.get(c1["playback_url"], headers={"Range": "bytes=0-19"})
    assert r_clip.status_code == 206
    assert r_clip.content == clip_bytes[:20]


def test_reward_videos_refill_uploads_to_gcs(cloud_env) -> None:
    gcs_storage: GcsMediaStorage = cloud_env["gcs_storage"]

    def fake_gen(spec: dict[str, Any], *, api_key: str, force: bool, out_dir: Path) -> dict[str, Any]:
        (out_dir / f"{spec['video_id']}.mp4").write_bytes(b"\x00\x00\x00\x18ftyp" + b"V" * 3000)
        (out_dir / f"{spec['video_id']}.webp").write_bytes(b"RIFF" + b"\x00" * 4 + b"WEBP" + b"W" * 300)
        return {"video_id": spec["video_id"], "status": "generated"}

    res = reward_videos.refill_reward_videos(
        "reader", target_unviewed=3, max_generate=2, generator_fn=fake_gen
    )
    assert res["ok"] is True
    assert len(res["generated_ids"]) == 2
    for vid in res["generated_ids"]:
        assert gcs_storage.exists(f"media/videos/rewards/{vid}.mp4", min_size=1001)
        assert gcs_storage.exists(f"media/videos/rewards/{vid}.webp", min_size=100)
        assert reward_videos.reward_video_files_exist(vid)


# ---------------------------------------------------------------------------
# 3. Full Firestore API Round-Trip Tests
# ---------------------------------------------------------------------------

def test_full_firestore_api_roundtrip(cloud_env, monkeypatch: pytest.MonkeyPatch) -> None:
    client: TestClient = cloud_env["client"]
    fs_client: FakeFirestoreClient = cloud_env["fs_client"]

    # 1. Profiles & Companion
    profs = client.get("/api/profiles").json()["profiles"]
    assert [p["id"] for p in profs] == ["reader", "sandbox"]
    upd = client.post(
        "/api/profiles/reader/companion",
        json={"avatar_id": "pip", "equipped_props": ["prop_wings", "prop_tiara"]},
    )
    assert upd.status_code == 200
    assert upd.json()["avatar_id"] == "pip"
    assert upd.json()["equipped_props"] == ["prop_wings", "prop_tiara"]

    # 2. World Map & Reward Videos
    mp = client.get("/api/profiles/reader/map").json()
    assert len(mp["nodes"]) == 32
    assert mp["nodes"][0]["status"] == "unlocked"
    assert mp["nodes"][1]["status"] == "locked"
    assert len(mp["skills"]) == 9
    assert len(mp["stickers"]) >= 1

    rv = client.get("/api/profiles/reader/reward-videos").json()
    assert rv["total_count"] >= 1
    assert rv["unlocked_count"] == 0

    # 3. Lesson start -> trials (scaffold fade + miss + hasty) -> effort_reward -> resume -> mastered
    start1 = client.post("/api/profiles/reader/lessons/u1_l1/start").json()
    sess1 = start1["session_id"]
    assert start1["show_intro_video"] is True
    assert len(start1["items"]) >= 8

    # 3 fast unassisted correct trials -> scaffold drops 3 -> 2 once (session_scaffold_fades)
    for i in range(3):
        tr = client.post(
            "/api/profiles/reader/trials",
            json={
                "session_id": sess1,
                "node_id": "u1_l1",
                "skill_id": "sh",
                "activity_type": "word_doors",
                "target_word": "ship",
                "scaffold_level": 3,
                "response_json": {"item_id": f"item_{i+1}", "attempts": 1},
                "correct": True,
                "rt_ms": 2200,
                "first_tap_ms": 1800,
            },
        )
        assert tr.status_code == 200
    assert tr.json()["scaffold_changed"] == "S3->S2"
    assert tr.json()["skill_state"]["scaffold_level"] == 2

    # 1 missed hasty trial with distractor -> records confusion & learner signal
    tr_miss = client.post(
        "/api/profiles/reader/trials",
        json={
            "session_id": sess1,
            "node_id": "u1_l1",
            "skill_id": "sh",
            "activity_type": "word_doors",
            "target_word": "dish",
            "scaffold_level": 2,
            "response_json": {"item_id": "item_4"},
            "correct": False,
            "rt_ms": 900,
            "first_tap_ms": 900,
            "distractor_chosen": "dash",
        },
    ).json()
    assert tr_miss["hasty_tap"] is True
    assert tr_miss["queue_retry"] is True

    # Effort reward completion saves bookmark & grants solo_star without unlocking u1_l2
    early = client.post(
        "/api/profiles/reader/lessons/u1_l1/complete",
        json={"session_id": sess1, "completion_mode": "effort_reward", "resume_index": 4, "items_completed": 4, "items_total": 8},
    ).json()
    assert early["effort_reward"] is True
    assert early["advanced"] is False
    assert early["solo_stars_earned"] == 1
    assert early["resume_index"] == 4
    assert early["reward_video"]["video_id"] == "reward_muppet_stars"

    # Resume picks up bookmark at index 4
    start2 = client.post("/api/profiles/reader/lessons/u1_l1/start", json={"resume": True}).json()
    assert start2["has_bookmark"] is True
    assert start2["resume_index"] == 4

    # Mastered completion unlocks u1_l2, awards star + sticker
    done = client.post(
        "/api/profiles/reader/lessons/u1_l1/complete",
        json={"session_id": start2["session_id"], "completion_mode": "mastered", "items_completed": 8, "items_total": 8},
    ).json()
    assert done["mastered"] is True
    assert done["stars_earned"] == 1
    assert done["next_node_id"] == "u1_l2"

    # Place sticker
    mp_after = client.get("/api/profiles/reader/map").json()
    sticker_id = mp_after["stickers"][0]["id"]
    assert client.post(
        "/api/profiles/reader/stickers/place",
        json={"reward_id": sticker_id, "placed_x": 0.42, "placed_y": 0.68},
    ).status_code == 200
    assert client.post(
        "/api/profiles/reader/stickers/place",
        json={"reward_id": "missing_id", "placed_x": 0.5, "placed_y": 0.5},
    ).status_code == 404

    # 4. Clips, Showtime pages, UI Events (with dedup), Export JSONL
    clip_resp = client.post(
        "/api/profiles/reader/audio/clips",
        data={
            "session_id": sess1,
            "node_id": "u1_show",
            "context_type": "showtime_page",
            "expected_text": "Pam has a big fish.",
            "duration_ms": "4100",
        },
        files={"file": ("st.webm", b"webm-audio-data", "audio/webm")},
    ).json()
    clip_id = clip_resp["clip_id"]

    pg = client.post(
        "/api/profiles/reader/showtime/book_u1/page",
        json={
            "session_id": sess1,
            "page_num": 1,
            "page_text": "Pam has a big fish.",
            "adult_rating": "got_it",
            "missed_words": [],
            "audio_clip_id": clip_id,
            "human_transcript": "Pam has a big fish",
        },
    )
    assert pg.status_code == 200
    assert pg.json()["page_id"] == 1

    # Patch clip
    assert client.patch(
        f"/api/profiles/reader/lab/clips/{clip_id}",
        json={"adult_verdict": "got_it", "human_label_text": "clear read"},
    ).status_code == 200

    # UI Events batch + duplicate batch -> deduped cleanly!
    ev_batch = {
        "events": [
            {"session_id": sess1, "client_seq": 1, "client_ts_ms": 1000, "event_type": "tap", "target_id": "door_1"},
            {"session_id": sess1, "client_seq": 2, "client_ts_ms": 2000, "event_type": "tap", "target_id": "door_2"},
            {"session_id": sess1, "client_seq": 2, "client_ts_ms": 2001, "event_type": "tap", "target_id": "door_2"},
        ]
    }
    e1 = client.post("/api/profiles/reader/events", json=ev_batch).json()
    assert e1 == {"ok": True, "inserted": 2}
    e2 = client.post("/api/profiles/reader/events", json=ev_batch).json()
    assert e2 == {"ok": True, "inserted": 0}

    # Export JSONL includes showtime_page joined by audio_clip_id
    exp = client.get("/api/profiles/reader/lab/export.jsonl")
    assert exp.status_code == 200
    lines = [json.loads(ln) for ln in exp.text.strip().splitlines()]
    assert len(lines) == 1
    assert lines[0]["id"] == clip_id
    assert lines[0]["showtime_page"]["book_id"] == "book_u1"

    # 5. Parent Lab Overview, Skill Override, and Mocked Gemini Judge (reads clip from GCS!)
    ov = client.get("/api/profiles/reader/lab/overview").json()
    assert ov["recent_trials_count"] == 4
    assert ov["hasty_taps_count"] == 1
    assert ov["ui_events_count"] == 2
    assert len(ov["clips"]) == 1
    assert any(c["pair"] for c in ov["confusions"])

    sk_ov = client.post(
        "/api/profiles/reader/lab/skills/sh",
        json={"scaffold_level": 1, "extra_rep_weight": 1.4, "unlock_node_id": "u1_show"},
    ).json()
    assert sk_ov["ok"] is True
    assert sk_ov["skill"]["scaffold_level"] == 1
    assert sk_ov["skill"]["extra_rep_weight"] == 1.4

    # Books endpoint
    books = client.get("/api/profiles/reader/books").json()["books"]
    assert len(books) == 8
    assert client.get("/api/books/book_u1?child_id=reader").status_code == 200

    # Mock Gemini Judge to verify audio clip read from GCS + judged=1 + signal/SRS/playlist sync
    captured_parts: list[Any] = []

    class FakeJudgeResponse:
        text = json.dumps({
            "summary_text": "Reader read ship clearly and swapped i/a on dish.",
            "skill_adjustments": {
                "sh": {"extra_rep_weight": 1.3, "recommended_scaffold": 2, "note": "Keep practicing sh."},
                "cvc_bd": {"extra_rep_weight": 1.2, "recommended_scaffold": 1, "note": "Watch b/d."},
            },
            "recommended_words": ["dish", "dash", "big"],
            "phonetic_signals": [
                {
                    "signal_key": "short_vowel:i_a_swap",
                    "category": "short_vowel",
                    "severity": 0.8,
                    "error_pattern": "Swapped i and a on dish",
                    "evidence_words": ["dish"],
                    "contrast_pairs": [["dish", "dash"]],
                }
            ],
            "word_observations": [
                {"word": "dish", "skill_id": "sh", "outcome": "substituted", "child_said": "dash", "note": "vowel swap"}
            ],
            "ready_to_advance": True,
            "mastery_rationale": "Strong overall decoding.",
        })

    class FakeJudgeClient:
        def __init__(self, api_key: str) -> None:
            self.models = self

        def generate_content(self, *, model: str, contents: list[Any], config: Any) -> FakeJudgeResponse:
            captured_parts.extend(contents)
            return FakeJudgeResponse()

    monkeypatch.setenv("GEMINI_API_KEY", "fake-key-for-test")
    monkeypatch.setattr(judge.genai, "Client", FakeJudgeClient)

    jres = client.post("/api/profiles/reader/lab/judge")
    assert jres.status_code == 200
    jdata = jres.json()
    # Two prior complete_lesson calls ran background fallback judgments (#1, #2), so this is #3
    assert jdata["id"] == 3
    assert jdata["ready_to_advance"] is True
    # Confirm binary clip bytes were fetched from GCS and attached to prompt
    assert any(getattr(p, "inline_data", None) is not None for p in captured_parts)
    # Confirm clip was marked judged=1 in Firestore
    clip_doc = fs_client.collection("profiles").document("reader").collection("audio_clips").document(clip_id).get().to_dict()
    assert clip_doc["judged"] == 1

    # 6. SRS Full Loop
    deck = client.get("/api/profiles/reader/srs/deck").json()
    assert 8 <= len(deck["cards"]) <= 10
    first_card = deck["cards"][0]

    rev = client.post(
        "/api/profiles/reader/srs/review",
        json={
            "card_id": first_card["card_id"],
            "rating": "got_it",
            "plan_id": deck["plan_id"],
            "session_id": deck["session_id"],
            "rt_ms": 2100,
        },
    ).json()
    assert rev["ok"] is True
    assert rev["review_id"] >= 1

    up_card = client.post(
        "/api/profiles/reader/srs/cards",
        json={"word": "splash", "card_type": "phonics", "active": True},
    ).json()
    assert up_card["ok"] is True
    assert up_card["card"]["word"] == "splash"

    srs_done = client.post(
        "/api/profiles/reader/srs/complete",
        json={"plan_id": deck["plan_id"], "session_id": deck["session_id"], "completion_mode": "full", "cards_completed": 8},
    ).json()
    assert srs_done["ok"] is True
    assert srs_done["stars_earned"] == 1
    assert srs_done["scratch_reward"]["reward_id"]

    srs_lab = client.get("/api/profiles/reader/srs/lab").json()
    assert srs_lab["stats"]["total_cards"] >= 17
    assert srs_lab["stats"]["total_reviews"] >= 1

    rew_start = client.post(
        "/api/profiles/reader/srs/reward/start",
        json={"session_id": "srs_manual_1", "words": ["ship", "fish"]},
    ).json()
    assert client.get(f"/api/profiles/reader/srs/rewards/{rew_start['reward_id']}").status_code == 200
    assert len(client.get("/api/profiles/reader/srs/rewards").json()["rewards"]) >= 1

    # 7. Solo Play Full Loop
    hub = client.get("/api/profiles/reader/solo/hub").json()
    assert len(hub["games"]) == 3
    for gtype in ("vowel_pop", "sight_pop", "sound_builders"):
        ss = client.post("/api/profiles/reader/solo/sessions/start", json={"game_type": gtype}).json()
        assert len(ss["items"]) == 5

    solo_s = client.post("/api/profiles/reader/solo/sessions/start", json={"game_type": "vowel_pop"}).json()
    skills_before = client.get("/api/profiles/reader/map").json()["skills"]
    # Log solo trial -> isolates skill_state, updates learner_signals
    solo_tr = client.post(
        "/api/profiles/reader/trials",
        json={
            "session_id": solo_s["session_id"],
            "node_id": "solo_vowel_pop",
            "skill_id": "cvc_bd",
            "activity_type": "vowel_slot",
            "target_word": "big",
            "scaffold_level": 2,
            "correct": True,
            "rt_ms": 2400,
            "first_tap_ms": 2000,
            "mode": "solo",
            "solo_game_type": "vowel_pop",
            "signal_key": "short_vowel:i_a_swap",
        },
    ).json()
    assert solo_tr["signal_state"]["solo_non_hasty_attempts"] >= 1
    skills_after = client.get("/api/profiles/reader/map").json()["skills"]
    assert skills_before == skills_after

    solo_done = client.post(
        f"/api/profiles/reader/solo/sessions/{solo_s['session_id']}/complete",
        json={"items_completed": 5, "correct_count": 5, "hasty_count": 0, "abandoned": False},
    ).json()
    assert solo_done["ok"] is True
    assert solo_done["solo_stars_earned"] == 1
    # Idempotent replay gives 0 additional stars
    solo_replay = client.post(
        f"/api/profiles/reader/solo/sessions/{solo_s['session_id']}/complete",
        json={"items_completed": 5, "correct_count": 5, "hasty_count": 0, "abandoned": False},
    ).json()
    assert solo_replay["solo_stars_earned"] == 0

    # Verify counters exist in Firestore for used AUTOINCREMENT tables
    for tbl in ("trials", "showtime_pages", "llm_judgments", "srs_reviews", "srs_plans", "ui_events", "solo_playlists", "reward_video_unlocks"):
        csnap = fs_client.collection("counters").document(tbl).get()
        assert csnap.exists and csnap.to_dict()["value"] >= 1


# ---------------------------------------------------------------------------
# 4. Migration Script End-to-End & Idempotency Tests
# ---------------------------------------------------------------------------

def test_migration_script_live_sqlite_and_media(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    live_db = Path("/home/user/src/readteach/data/readteach.db")
    if not live_db.is_file():
        # Fallback: create a populated SQLite DB in tmp_path if live DB absent (e.g., CI)
        live_db = tmp_path / "fallback.db"
        init_db(live_db)

    conn = migrator.open_sqlite_readonly(live_db)
    try:
        data, counters = migrator.read_sqlite_snapshot(conn)
    finally:
        conn.close()

    fs_client = FakeFirestoreClient()

    # Pass 1: migrate all 22 tables + 8 counters
    res1 = migrator.migrate_firestore(fs_client, data, counters, dry_run=False)
    assert res1["total_writes"] == sum(len(v) for v in data.values()) + len(AUTOINCREMENT_TABLES)

    ok, errors, report = migrator.verify_firestore(fs_client, data, counters)
    assert ok is True, f"Firestore verification errors: {errors}"
    assert errors == []

    # Pass 2: idempotent re-run produces identical verified counts
    migrator.migrate_firestore(fs_client, data, counters, dry_run=False)
    ok2, errors2, _ = migrator.verify_firestore(fs_client, data, counters)
    assert ok2 is True and errors2 == []

    # Query FastAPI directly against the migrated Firestore data!
    monkeypatch.setenv("READTEACH_BACKEND", "firestore")
    monkeypatch.setenv("READTEACH_AUTH_MODE", "none")
    monkeypatch.setenv("READTEACH_DISABLE_STARTUP_REFILL", "1")
    set_firestore_client_override(fs_client)
    try:
        with TestClient(server.app) as client:
            profs = client.get("/api/profiles").json()["profiles"]
            assert [p["id"] for p in profs] == ["reader", "sandbox"]
            iris_sqlite = next(r for r in data["profiles"] if r["id"] == "reader")
            assert profs[0]["stars"] == int(iris_sqlite["stars"])
            assert profs[0]["solo_stars"] == int(iris_sqlite["solo_stars"])

            ov = client.get("/api/profiles/reader/lab/overview").json()
            iris_trials = [r for r in data["trials"] if r["child_id"] == "reader"]
            iris_clips = [r for r in data["audio_clips"] if r["child_id"] == "reader"]
            assert ov["recent_trials_count"] == len(iris_trials)
            assert len(ov["clips"]) == min(100, len(iris_clips))

            srs_lab = client.get("/api/profiles/reader/srs/lab").json()
            iris_cards = [r for r in data["srs_cards"] if r["child_id"] == "reader"]
            assert srs_lab["stats"]["total_cards"] == len(iris_cards)
    finally:
        set_firestore_client_override(None)

    # Media migration test: skips reward_gallery_v2, _preview, reward_samples; idempotent re-run
    fake_data = tmp_path / "data"
    (fake_data / "media" / "art" / "books").mkdir(parents=True)
    (fake_data / "media" / "art" / "books" / "book_u1_p1.png").write_bytes(b"\x89PNGtest")
    (fake_data / "media" / "audio" / "words").mkdir(parents=True)
    (fake_data / "media" / "audio" / "words" / "ship.mp3").write_bytes(b"ID3ship")
    (fake_data / "media" / "videos" / "rewards").mkdir(parents=True)
    (fake_data / "media" / "videos" / "rewards" / "r1.mp4").write_bytes(b"mp4bytes")
    # Excluded scratch dirs
    (fake_data / "media" / "reward_gallery_v2").mkdir(parents=True)
    (fake_data / "media" / "reward_gallery_v2" / "junk.mp4").write_bytes(b"skipme")
    (fake_data / "media" / "videos" / "_preview").mkdir(parents=True)
    (fake_data / "media" / "videos" / "_preview" / "tmp.mp4").write_bytes(b"skipme2")
    (fake_data / "reward_samples").mkdir(parents=True)
    (fake_data / "reward_samples" / "sample.png").write_bytes(b"skipme3")
    # Private clips
    (fake_data / "clips" / "reader").mkdir(parents=True)
    (fake_data / "clips" / "reader" / "c1.webm").write_bytes(b"webmclip")

    files = migrator.collect_local_media_files(fake_data)
    keys = [k for _, k, _, _ in files]
    assert keys == [
        "media/art/books/book_u1_p1.png",
        "media/audio/words/ship.mp3",
        "media/videos/rewards/r1.mp4",
        "clips/reader/c1.webm",
    ]

    gcs_client = FakeGcsClient()
    m1 = migrator.migrate_media(gcs_client, "demo-project-media", files)
    assert m1["uploaded_files"] == 4
    assert m1["skipped_unchanged"] == 0
    assert gcs_client.bucket("demo-project-media").blob("media/audio/words/ship.mp3").content_type == "audio/mpeg"
    assert gcs_client.bucket("demo-project-media").blob("clips/reader/c1.webm").content_type == "audio/webm"

    ok_m, m_errs, m_rep = migrator.verify_media(gcs_client, "demo-project-media", files)
    assert ok_m is True and m_errs == []
    assert m_rep["matched_files"] == 4

    # Second run skips all 4 unchanged files
    m2 = migrator.migrate_media(gcs_client, "demo-project-media", files)
    assert m2["uploaded_files"] == 0
    assert m2["skipped_unchanged"] == 4
