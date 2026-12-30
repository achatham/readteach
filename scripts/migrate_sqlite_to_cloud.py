#!/usr/bin/env python3
"""Idempotent migration tool: SQLite + local media/clips -> Cloud Firestore + GCS.

Reads the live SQLite database strictly read-only (?mode=ro), upserts all 22 tables
and 8 AUTOINCREMENT counters into Firestore using batched writes, and syncs active
media (~125 MB) + private clips (~9.6 MB) into GCS with accurate Content-Type headers.

Examples:
    # Dry-run summary without writing to cloud:
    python3 scripts/migrate_sqlite_to_cloud.py --dry-run

    # Migrate everything (Firestore + GCS media/clips):
    python3 scripts/migrate_sqlite_to_cloud.py --project readquest-294 --bucket readquest-294-media

    # Verify cloud state matches SQLite + local media/clips:
    python3 scripts/migrate_sqlite_to_cloud.py --verify
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.storage import guess_content_type
from backend.store import (
    AUTOINCREMENT_TABLES,
    encode_firestore_doc_id,
    scaffold_fade_doc_id,
    ui_event_doc_id,
)

DEFAULT_SOURCE_DATA_DIR = Path(os.environ.get("READTEACH_DATA_DIR", "data"))
DEFAULT_SOURCE_DB_PATH = DEFAULT_SOURCE_DATA_DIR / "readteach.db"
DEFAULT_PROJECT = "readquest-294"
DEFAULT_BUCKET = "readquest-294-media"

ACTIVE_MEDIA_SUBDIRS: tuple[str, ...] = ("art", "audio", "videos")
SKIPPED_DIR_NAMES: frozenset[str] = frozenset({"reward_gallery_v2", "_preview", "reward_samples"})

CHILD_SCOPED_TABLES: tuple[str, ...] = (
    "skill_state",
    "node_progress",
    "book_unlocks",
    "lesson_sessions",
    "trials",
    "showtime_pages",
    "audio_clips",
    "rewards",
    "llm_judgments",
    "session_scaffold_fades",
    "srs_cards",
    "srs_reviews",
    "srs_plans",
    "srs_rewards",
    "srs_sessions",
    "ui_events",
    "learner_signals",
    "solo_playlists",
    "solo_sessions",
    "reward_video_unlocks",
)

ALL_TABLES: tuple[str, ...] = ("profiles", "reward_videos_catalog", *CHILD_SCOPED_TABLES)
BATCH_LIMIT = 400


def open_sqlite_readonly(db_path: Path) -> sqlite3.Connection:
    """Open SQLite strictly read-only so the live database is never mutated."""
    if not db_path.is_file():
        raise FileNotFoundError(f"SQLite DB not found: {db_path}")
    uri = f"file:{db_path.resolve()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def child_doc_id_for_row(table: str, row: dict[str, Any]) -> str:
    """Return the canonical Firestore document ID for a row in a child-scoped table."""
    if table == "skill_state":
        return encode_firestore_doc_id(str(row["skill_id"]))
    if table == "node_progress":
        return encode_firestore_doc_id(str(row["node_id"]))
    if table == "book_unlocks":
        return encode_firestore_doc_id(str(row["book_id"]))
    if table in ("lesson_sessions", "solo_sessions", "srs_sessions"):
        return encode_firestore_doc_id(str(row["session_id"]))
    if table in ("trials", "showtime_pages", "llm_judgments", "srs_reviews", "srs_plans", "solo_playlists"):
        return str(int(row["id"]))
    if table in ("audio_clips", "rewards", "srs_rewards"):
        return encode_firestore_doc_id(str(row["id"]))
    if table == "session_scaffold_fades":
        return scaffold_fade_doc_id(str(row["session_id"]), str(row["skill_id"]))
    if table == "srs_cards":
        return encode_firestore_doc_id(str(row["card_id"]))
    if table == "ui_events":
        return ui_event_doc_id(str(row.get("session_id") or ""), int(row.get("client_seq") or 0))
    if table == "learner_signals":
        return encode_firestore_doc_id(str(row["signal_key"]))
    if table == "reward_video_unlocks":
        return encode_firestore_doc_id(str(row["video_id"]))
    raise ValueError(f"Unsupported child table: {table}")


def read_sqlite_snapshot(conn: sqlite3.Connection) -> tuple[dict[str, list[dict[str, Any]]], dict[str, int]]:
    """Read all 22 tables and compute target values for the 8 AUTOINCREMENT counters."""
    data: dict[str, list[dict[str, Any]]] = {}
    for table in ALL_TABLES:
        rows = [dict(r) for r in conn.execute(f"SELECT * FROM {table}").fetchall()]
        data[table] = rows

    seq_map: dict[str, int] = {}
    try:
        for r in conn.execute("SELECT name, seq FROM sqlite_sequence").fetchall():
            seq_map[str(r["name"])] = int(r["seq"])
    except sqlite3.OperationalError:
        pass

    counters: dict[str, int] = {}
    for table in AUTOINCREMENT_TABLES:
        max_row_id = max((int(r["id"]) for r in data.get(table, []) if r.get("id") is not None), default=0)
        counters[table] = max(seq_map.get(table, 0), max_row_id)

    return data, counters


def collect_local_media_files(data_dir: Path) -> list[tuple[Path, str, int, str]]:
    """Collect active media (`media/{art,audio,videos}`) + private clips (`clips/`).

    Returns list of `(local_path, gcs_object_key, size_bytes, content_type)`.
    Excludes `reward_gallery_v2`, `_preview`, `reward_samples`, and hidden dotfiles.
    """
    items: list[tuple[Path, str, int, str]] = []

    media_root = data_dir / "media"
    if media_root.is_dir():
        for subdir in ACTIVE_MEDIA_SUBDIRS:
            base = media_root / subdir
            if not base.is_dir():
                continue
            for p in sorted(base.rglob("*")):
                if not p.is_file():
                    continue
                rel_parts = p.relative_to(media_root).parts
                if any(part in SKIPPED_DIR_NAMES or part.startswith(".") for part in rel_parts):
                    continue
                gcs_key = "media/" + p.relative_to(media_root).as_posix()
                items.append((p, gcs_key, p.stat().st_size, guess_content_type(p)))

    clips_root = data_dir / "clips"
    if clips_root.is_dir():
        for p in sorted(clips_root.rglob("*")):
            if not p.is_file():
                continue
            rel_parts = p.relative_to(clips_root).parts
            if any(part in SKIPPED_DIR_NAMES or part.startswith(".") for part in rel_parts):
                continue
            gcs_key = "clips/" + p.relative_to(clips_root).as_posix()
            items.append((p, gcs_key, p.stat().st_size, guess_content_type(p)))

    return items


def _load_optional_credentials(use_firebase_cli_token: bool, firebase_account: str | None = None) -> Any:
    if not use_firebase_cli_token:
        return None
    token_file = Path.home() / ".config" / "configstore" / "firebase-tools.json"
    if not token_file.is_file():
        raise FileNotFoundError(f"firebase-tools config not found at {token_file}")
    cfg = json.loads(token_file.read_text(encoding="utf-8"))

    tokens: dict[str, Any] = {}
    if firebase_account:
        target = firebase_account.strip().lower()
        primary_email = str((cfg.get("user") or {}).get("email") or "").strip().lower()
        if primary_email == target:
            tokens = cfg.get("tokens") or {}
        else:
            for entry in cfg.get("additionalAccounts") or []:
                email = str((entry.get("user") or {}).get("email") or "").strip().lower()
                if email == target:
                    tokens = entry.get("tokens") or {}
                    break
            else:
                raise RuntimeError(
                    f"Account {firebase_account!r} not found in {token_file}; run `npx firebase-tools login:add` first"
                )
    else:
        tokens = cfg.get("tokens") or {}

    access_token = tokens.get("access_token")
    if not access_token:
        acct_flag = f" --account {firebase_account}" if firebase_account else ""
        raise RuntimeError(
            f"No access_token in firebase-tools.json; run `npx firebase-tools projects:list{acct_flag}` first"
        )
    from google.oauth2.credentials import Credentials

    return Credentials(token=access_token)


def migrate_firestore(
    firestore_client: Any,
    data: dict[str, list[dict[str, Any]]],
    counters: dict[str, int],
    *,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Idempotently upsert all 22 tables and 8 counters into Firestore."""
    summary: dict[str, int] = {t: len(rows) for t, rows in data.items()}
    total_writes = sum(summary.values()) + len(counters)
    if dry_run:
        return {"dry_run": True, "tables": summary, "counters": counters, "total_writes": total_writes}

    pending_ops: list[tuple[Any, dict[str, Any]]] = []

    for row in data["profiles"]:
        doc_id = str(row["id"])
        pending_ops.append((firestore_client.collection("profiles").document(doc_id), dict(row)))

    for row in data["reward_videos_catalog"]:
        doc_id = str(row["video_id"])
        pending_ops.append(
            (firestore_client.collection("reward_videos_catalog").document(doc_id), dict(row))
        )

    for table in CHILD_SCOPED_TABLES:
        for row in data[table]:
            child_id = str(row["child_id"])
            doc_id = child_doc_id_for_row(table, row)
            ref = (
                firestore_client.collection("profiles")
                .document(child_id)
                .collection(table)
                .document(doc_id)
            )
            pending_ops.append((ref, dict(row)))

    for table, val in counters.items():
        ref = firestore_client.collection("counters").document(table)
        pending_ops.append((ref, {"value": int(val)}))

    batches_committed = 0
    for start in range(0, len(pending_ops), BATCH_LIMIT):
        chunk = pending_ops[start : start + BATCH_LIMIT]
        batch = firestore_client.batch()
        for ref, payload in chunk:
            batch.set(ref, payload)
        batch.commit()
        batches_committed += 1

    return {
        "dry_run": False,
        "tables": summary,
        "counters": counters,
        "total_writes": len(pending_ops),
        "batches_committed": batches_committed,
    }


def verify_firestore(
    firestore_client: Any,
    data: dict[str, list[dict[str, Any]]],
    counters: dict[str, int],
) -> tuple[bool, list[str], dict[str, Any]]:
    """Verify Firestore document counts, key profile fields, and counter values match SQLite."""
    errors: list[str] = []
    report: dict[str, Any] = {"tables": {}, "counters": {}}

    # 1. Verify profiles + key fields
    remote_profiles = {
        str(d["id"]): d
        for d in (snap.to_dict() for snap in firestore_client.collection("profiles").stream())
        if isinstance(d, dict) and "id" in d
    }
    expected_profiles = {str(r["id"]): r for r in data["profiles"]}
    report["tables"]["profiles"] = {"sqlite": len(expected_profiles), "firestore": len(remote_profiles)}
    if len(remote_profiles) != len(expected_profiles):
        errors.append(f"profiles count mismatch: sqlite={len(expected_profiles)} firestore={len(remote_profiles)}")
    for pid, exp in expected_profiles.items():
        got = remote_profiles.get(pid)
        if not got:
            errors.append(f"profiles/{pid} missing in Firestore")
            continue
        for field in ("name", "avatar_id", "equipped_props", "stars", "solo_stars"):
            if got.get(field) != exp.get(field):
                errors.append(f"profiles/{pid}.{field} mismatch: sqlite={exp.get(field)!r} firestore={got.get(field)!r}")

    # 2. Verify reward_videos_catalog
    remote_cat = list(firestore_client.collection("reward_videos_catalog").stream())
    report["tables"]["reward_videos_catalog"] = {
        "sqlite": len(data["reward_videos_catalog"]),
        "firestore": len(remote_cat),
    }
    if len(remote_cat) != len(data["reward_videos_catalog"]):
        errors.append(
            f"reward_videos_catalog count mismatch: sqlite={len(data['reward_videos_catalog'])} firestore={len(remote_cat)}"
        )

    # 3. Verify all 20 child-scoped tables
    profile_ids = sorted(expected_profiles.keys())
    for table in CHILD_SCOPED_TABLES:
        sqlite_rows = data[table]
        remote_count = 0
        remote_by_key: dict[tuple[str, str], dict[str, Any]] = {}
        for pid in profile_ids:
            snaps = list(
                firestore_client.collection("profiles").document(pid).collection(table).stream()
            )
            remote_count += len(snaps)
            for s in snaps:
                d = s.to_dict()
                if isinstance(d, dict):
                    remote_by_key[(pid, str(s.id))] = d

        report["tables"][table] = {"sqlite": len(sqlite_rows), "firestore": remote_count}
        if remote_count != len(sqlite_rows):
            errors.append(f"{table} count mismatch: sqlite={len(sqlite_rows)} firestore={remote_count}")

        # Spot-check key fields on every row
        for row in sqlite_rows:
            pid = str(row["child_id"])
            doc_id = child_doc_id_for_row(table, row)
            got = remote_by_key.get((pid, doc_id))
            if got is None:
                errors.append(f"{table}/{pid}/{doc_id} missing in Firestore")
                break
            if "id" in row and got.get("id") != row.get("id"):
                errors.append(f"{table}/{pid}/{doc_id}.id mismatch: sqlite={row.get('id')} firestore={got.get('id')}")
                break

    # 4. Verify counters
    for table, exp_val in counters.items():
        snap = firestore_client.collection("counters").document(table).get()
        got_val = int((snap.to_dict() or {}).get("value") or 0) if getattr(snap, "exists", False) else None
        report["counters"][table] = {"expected": exp_val, "firestore": got_val}
        if got_val is None or got_val < exp_val:
            errors.append(f"counters/{table} mismatch: expected>={exp_val} firestore={got_val}")

    return len(errors) == 0, errors, report


def _file_md5_b64(path: Path) -> str:
    h = hashlib.md5()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return base64.b64encode(h.digest()).decode("ascii")


def migrate_media(
    storage_client: Any,
    bucket_name: str,
    files: list[tuple[Path, str, int, str]],
    *,
    dry_run: bool = False,
    force: bool = False,
    workers: int = 8,
) -> dict[str, Any]:
    """Idempotently upload active media and private clips to GCS."""
    total_bytes = sum(sz for _, _, sz, _ in files)
    media_count = sum(1 for _, k, _, _ in files if k.startswith("media/"))
    clips_count = sum(1 for _, k, _, _ in files if k.startswith("clips/"))

    if dry_run:
        return {
            "dry_run": True,
            "media_files": media_count,
            "clip_files": clips_count,
            "total_files": len(files),
            "total_bytes": total_bytes,
        }

    existing: dict[str, tuple[int, str | None]] = {}
    for blob in storage_client.list_blobs(bucket_name):
        existing[str(blob.name)] = (int(getattr(blob, "size", 0) or 0), getattr(blob, "md5_hash", None))

    to_upload: list[tuple[Path, str, int, str]] = []
    skipped = 0
    for item in files:
        local_path, gcs_key, size_bytes, ct = item
        if not force and gcs_key in existing:
            rem_size, rem_md5 = existing[gcs_key]
            if rem_size == size_bytes and (not rem_md5 or rem_md5 == _file_md5_b64(local_path)):
                skipped += 1
                continue
        to_upload.append(item)

    bucket = storage_client.bucket(bucket_name)

    def _upload_one(entry: tuple[Path, str, int, str]) -> int:
        local_path, gcs_key, size_bytes, ct = entry
        blob = bucket.blob(gcs_key)
        blob.upload_from_filename(str(local_path), content_type=ct)
        return size_bytes

    uploaded_bytes = 0
    if to_upload:
        with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
            futs = [pool.submit(_upload_one, entry) for entry in to_upload]
            for fut in as_completed(futs):
                uploaded_bytes += fut.result()

    return {
        "dry_run": False,
        "media_files": media_count,
        "clip_files": clips_count,
        "total_files": len(files),
        "total_bytes": total_bytes,
        "uploaded_files": len(to_upload),
        "uploaded_bytes": uploaded_bytes,
        "skipped_unchanged": skipped,
    }


def verify_media(
    storage_client: Any,
    bucket_name: str,
    files: list[tuple[Path, str, int, str]],
) -> tuple[bool, list[str], dict[str, Any]]:
    """Verify every expected active media & clip file exists in GCS with exact byte size."""
    remote: dict[str, int] = {}
    for blob in storage_client.list_blobs(bucket_name):
        remote[str(blob.name)] = int(getattr(blob, "size", 0) or 0)

    errors: list[str] = []
    matched = 0
    total_local_bytes = 0
    total_remote_matched_bytes = 0
    for _, gcs_key, size_bytes, _ in files:
        total_local_bytes += size_bytes
        if gcs_key not in remote:
            errors.append(f"Missing GCS object: gs://{bucket_name}/{gcs_key}")
            continue
        if remote[gcs_key] != size_bytes:
            errors.append(
                f"Size mismatch for gs://{bucket_name}/{gcs_key}: local={size_bytes} gcs={remote[gcs_key]}"
            )
            continue
        matched += 1
        total_remote_matched_bytes += remote[gcs_key]

    report = {
        "expected_files": len(files),
        "matched_files": matched,
        "local_bytes": total_local_bytes,
        "gcs_matched_bytes": total_remote_matched_bytes,
        "gcs_total_objects_in_bucket": len(remote),
    }
    return len(errors) == 0, errors, report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Migrate ReadQuest SQLite + media/clips to Firestore + GCS.")
    parser.add_argument("--db-path", type=Path, default=DEFAULT_SOURCE_DB_PATH)
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_SOURCE_DATA_DIR)
    parser.add_argument("--project", default=os.environ.get("GOOGLE_CLOUD_PROJECT", DEFAULT_PROJECT))
    parser.add_argument("--bucket", default=os.environ.get("READTEACH_GCS_BUCKET", DEFAULT_BUCKET))
    parser.add_argument("--dry-run", action="store_true", help="Print migration plan without writing to cloud")
    parser.add_argument("--firestore-only", action="store_true", help="Only migrate/verify Firestore")
    parser.add_argument("--media-only", action="store_true", help="Only migrate/verify GCS media & clips")
    parser.add_argument("--verify", action="store_true", help="Verify cloud state matches SQLite + local files")
    parser.add_argument("--force-media", action="store_true", help="Re-upload media even when size/MD5 matches")
    parser.add_argument("--workers", type=int, default=8, help="Concurrent GCS upload threads")
    parser.add_argument(
        "--use-firebase-cli-token",
        action="store_true",
        help="Use OAuth access token from ~/.config/configstore/firebase-tools.json if ADC is absent",
    )
    parser.add_argument(
        "--firebase-account",
        default=None,
        help="Account email to read from ~/.config/configstore/firebase-tools.json (checks primary user + additionalAccounts)",
    )
    args = parser.parse_args(argv)

    if args.firestore_only and args.media_only:
        parser.error("Cannot combine --firestore-only and --media-only")

    do_firestore = not args.media_only
    do_media = not args.firestore_only

    data: dict[str, list[dict[str, Any]]] = {}
    counters: dict[str, int] = {}
    if do_firestore:
        conn = open_sqlite_readonly(args.db_path)
        try:
            data, counters = read_sqlite_snapshot(conn)
        finally:
            conn.close()

    media_files: list[tuple[Path, str, int, str]] = []
    if do_media:
        media_files = collect_local_media_files(args.data_dir)

    if args.dry_run and not args.verify:
        out: dict[str, Any] = {"mode": "dry_run", "project": args.project, "bucket": args.bucket}
        if do_firestore:
            out["firestore"] = migrate_firestore(None, data, counters, dry_run=True)
        if do_media:
            out["media"] = migrate_media(None, args.bucket, media_files, dry_run=True)
        print(json.dumps(out, indent=2))
        return 0

    creds = _load_optional_credentials(args.use_firebase_cli_token, args.firebase_account)

    firestore_client = None
    storage_client = None
    if do_firestore:
        from google.cloud import firestore

        firestore_client = firestore.Client(project=args.project, credentials=creds)
    if do_media:
        from google.cloud import storage

        storage_client = storage.Client(project=args.project, credentials=creds)

    if args.verify:
        all_ok = True
        result: dict[str, Any] = {"mode": "verify", "project": args.project, "bucket": args.bucket}
        if do_firestore:
            ok_fs, fs_errors, fs_report = verify_firestore(firestore_client, data, counters)
            result["firestore"] = {"ok": ok_fs, "errors": fs_errors[:25], "report": fs_report}
            all_ok = all_ok and ok_fs
        if do_media:
            ok_m, m_errors, m_report = verify_media(storage_client, args.bucket, media_files)
            result["media"] = {"ok": ok_m, "errors": m_errors[:25], "report": m_report}
            all_ok = all_ok and ok_m
        result["ok"] = all_ok
        print(json.dumps(result, indent=2))
        return 0 if all_ok else 1

    out = {"mode": "migrate", "project": args.project, "bucket": args.bucket}
    if do_firestore:
        out["firestore"] = migrate_firestore(firestore_client, data, counters, dry_run=False)
    if do_media:
        out["media"] = migrate_media(
            storage_client,
            args.bucket,
            media_files,
            dry_run=False,
            force=args.force_media,
            workers=args.workers,
        )
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
