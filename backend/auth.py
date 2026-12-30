"""Firebase Authentication (Bearer ID token + __session cookie) and email allowlist gating."""

from __future__ import annotations

import logging
import os
import threading
import time
from datetime import timedelta
from typing import Any

from fastapi import Request
from fastapi.responses import JSONResponse

logger = logging.getLogger(__name__)

SESSION_COOKIE_NAME = "__session"
SESSION_COOKIE_MAX_AGE_SECONDS = 14 * 24 * 60 * 60  # 14 days
AUTH_CONFIG_CACHE_TTL_SECONDS = 60.0

# Optional test hook to inject a fake firebase_admin.auth-compatible object.
_FIREBASE_AUTH_OVERRIDE: Any = None
_AUTH_CONFIG_LOCK = threading.Lock()
_AUTH_CONFIG_CACHE: dict[str, Any] = {
    "fetched_at": 0.0,
    "allowed_emails": frozenset(),
    "default_child_id": "",
}


class AuthError(Exception):
    """Structured authentication or authorization failure."""

    def __init__(self, status_code: int, detail: str, *, email: str | None = None) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail
        self.email = email

    def to_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"detail": self.detail}
        if self.email is not None:
            payload["email"] = self.email
        return payload

    def to_response(self) -> JSONResponse:
        return JSONResponse(status_code=self.status_code, content=self.to_payload())


def get_auth_mode() -> str:
    """Return active auth mode: 'none' (default for local dev/tests) or 'firebase'."""
    mode = os.environ.get("READTEACH_AUTH_MODE", "none").strip().lower()
    return "firebase" if mode == "firebase" else "none"


def is_firebase_auth_enabled() -> bool:
    return get_auth_mode() == "firebase"


def _load_firestore_auth_config() -> tuple[frozenset[str], str]:
    """Read server-only Firestore doc config/auth with a 60s in-process TTL cache."""
    if os.environ.get("READTEACH_BACKEND", "sqlite").strip().lower() != "firestore":
        return frozenset(), ""

    now = time.monotonic()
    with _AUTH_CONFIG_LOCK:
        cached_at = float(_AUTH_CONFIG_CACHE["fetched_at"])
        if cached_at > 0.0 and (now - cached_at) < AUTH_CONFIG_CACHE_TTL_SECONDS:
            return _AUTH_CONFIG_CACHE["allowed_emails"], str(_AUTH_CONFIG_CACHE["default_child_id"])

        prev_emails: frozenset[str] = _AUTH_CONFIG_CACHE["allowed_emails"]
        prev_default_child = str(_AUTH_CONFIG_CACHE["default_child_id"])

    try:
        from backend.db_firestore import get_firestore_store

        client = get_firestore_store().client
        snap = client.collection("config").document("auth").get()
        data = snap.to_dict() if getattr(snap, "exists", False) else {}
        if not isinstance(data, dict):
            data = {}
        raw_emails = data.get("allowed_emails") or []
        if isinstance(raw_emails, list):
            emails = frozenset(
                str(e).strip().lower() for e in raw_emails if str(e).strip()
            )
        else:
            emails = frozenset()
        default_child = str(data.get("default_child_id") or "").strip()
    except Exception as exc:  # noqa: BLE001
        logger.warning("Failed to load Firestore config/auth doc; keeping cached values: %s", exc)
        return prev_emails, prev_default_child

    with _AUTH_CONFIG_LOCK:
        _AUTH_CONFIG_CACHE["fetched_at"] = now
        _AUTH_CONFIG_CACHE["allowed_emails"] = emails
        _AUTH_CONFIG_CACHE["default_child_id"] = default_child
    return emails, default_child


def reset_auth_config_cache() -> None:
    """Clear the cached Firestore config/auth values (useful for tests)."""
    with _AUTH_CONFIG_LOCK:
        _AUTH_CONFIG_CACHE["fetched_at"] = 0.0
        _AUTH_CONFIG_CACHE["allowed_emails"] = frozenset()
        _AUTH_CONFIG_CACHE["default_child_id"] = ""


def get_allowed_emails() -> frozenset[str]:
    """Return lowercased email allowlist from READTEACH_ALLOWED_EMAILS union Firestore config/auth.

    Fails closed (returns empty frozenset and logs a warning) if no emails are configured.
    """
    raw = os.environ.get("READTEACH_ALLOWED_EMAILS", "").strip()
    env_emails = frozenset(
        e.strip().lower() for e in raw.split(",") if e.strip()
    )
    fs_emails, _ = _load_firestore_auth_config()
    combined = env_emails | fs_emails
    if not combined and is_firebase_auth_enabled():
        logger.warning(
            "READTEACH_AUTH_MODE=firebase but no allowed emails are configured "
            "(set READTEACH_ALLOWED_EMAILS or Firestore config/auth.allowed_emails). Failing closed."
        )
    return combined


def get_default_child_id() -> str:
    """Return optional default child profile ID from env or Firestore config/auth, else ''."""
    env_val = os.environ.get("READTEACH_DEFAULT_CHILD_ID", "").strip()
    if env_val:
        return env_val
    _, fs_default = _load_firestore_auth_config()
    return fs_default


def is_cookie_secure() -> bool:
    """Return whether __session cookie sets the Secure flag (default True)."""
    raw = os.environ.get("READTEACH_COOKIE_SECURE", "1").strip().lower()
    return raw not in {"0", "false", "no"}


def set_firebase_auth_override(fake_auth_module: Any | None) -> None:
    """Inject or clear a test double for firebase_admin.auth."""
    global _FIREBASE_AUTH_OVERRIDE
    _FIREBASE_AUTH_OVERRIDE = fake_auth_module


def _get_firebase_auth() -> Any:
    if _FIREBASE_AUTH_OVERRIDE is not None:
        return _FIREBASE_AUTH_OVERRIDE

    import firebase_admin
    from firebase_admin import auth as fb_auth

    try:
        firebase_admin.get_app()
    except ValueError:
        project_id = (
            os.environ.get("FIREBASE_PROJECT_ID")
            or os.environ.get("GOOGLE_CLOUD_PROJECT")
            or None
        )
        options = {"projectId": project_id} if project_id else None
        firebase_admin.initialize_app(options=options)
    return fb_auth


def extract_bearer_token(request: Request) -> str | None:
    """Extract Bearer token from Authorization header, if present."""
    header = request.headers.get("authorization") or ""
    parts = header.strip().split(None, 1)
    if len(parts) == 2 and parts[0].lower() == "bearer" and parts[1].strip():
        return parts[1].strip()
    return None


def _validate_claims_allowlist(claims: dict[str, Any]) -> dict[str, Any]:
    email = str(claims.get("email") or "").strip().lower()
    email_verified = bool(claims.get("email_verified") is True)
    if not email or not email_verified:
        raise AuthError(403, "not_authorized", email=email)
    if email not in get_allowed_emails():
        raise AuthError(403, "not_authorized", email=email)
    return {
        "email": email,
        "uid": str(claims.get("uid") or claims.get("sub") or ""),
        "name": str(claims.get("name") or ""),
    }


def verify_id_token_and_allowlist(id_token: str) -> dict[str, Any]:
    """Verify a Firebase ID token and enforce email_verified + allowlist."""
    fb_auth = _get_firebase_auth()
    try:
        claims = fb_auth.verify_id_token(id_token)
    except Exception as exc:  # noqa: BLE001
        logger.debug("Firebase ID token verification failed: %s", exc)
        raise AuthError(401, "unauthenticated") from exc
    if not isinstance(claims, dict):
        raise AuthError(401, "unauthenticated")
    return _validate_claims_allowlist(claims)


def verify_session_cookie_and_allowlist(cookie_value: str) -> dict[str, Any]:
    """Verify a Firebase __session cookie and enforce email_verified + allowlist."""
    fb_auth = _get_firebase_auth()
    try:
        claims = fb_auth.verify_session_cookie(cookie_value, check_revoked=False)
    except Exception as exc:  # noqa: BLE001
        logger.debug("Firebase session cookie verification failed: %s", exc)
        raise AuthError(401, "unauthenticated") from exc
    if not isinstance(claims, dict):
        raise AuthError(401, "unauthenticated")
    return _validate_claims_allowlist(claims)


def verify_request(request: Request) -> dict[str, Any]:
    """Authenticate a FastAPI request via Bearer ID token or __session cookie."""
    if not is_firebase_auth_enabled():
        return {"email": "local@dev", "uid": "local", "name": "Local Dev", "auth_source": "none"}

    bearer = extract_bearer_token(request)
    if bearer:
        user = verify_id_token_and_allowlist(bearer)
        return {**user, "auth_source": "bearer"}

    cookie_val = (request.cookies.get(SESSION_COOKIE_NAME) or "").strip()
    if cookie_val:
        user = verify_session_cookie_and_allowlist(cookie_val)
        return {**user, "auth_source": "cookie"}

    raise AuthError(401, "unauthenticated")


def create_session_cookie_from_id_token(id_token: str) -> tuple[str, dict[str, Any]]:
    """Verify Bearer ID token + allowlist, then mint a 14-day Firebase session cookie."""
    user = verify_id_token_and_allowlist(id_token)
    fb_auth = _get_firebase_auth()
    try:
        cookie_value = fb_auth.create_session_cookie(
            id_token,
            expires_in=timedelta(seconds=SESSION_COOKIE_MAX_AGE_SECONDS),
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("Failed to create Firebase session cookie: %s", exc)
        raise AuthError(401, "unauthenticated") from exc
    return str(cookie_value), user


def is_auth_exempt_path(path: str, method: str) -> bool:
    """Return True for endpoints exempt from Firebase auth gating."""
    if not path.startswith("/api/"):
        return True
    upper = method.upper()
    if upper == "OPTIONS":
        return True
    if path == "/api/health" and upper in {"GET", "HEAD"}:
        return True
    if path == "/api/auth/session" and upper == "POST":
        return True
    if path == "/api/auth/logout" and upper == "POST":
        return True
    return False
