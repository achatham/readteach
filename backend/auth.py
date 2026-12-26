"""Firebase Authentication (Bearer ID token + __session cookie) and email allowlist gating."""

from __future__ import annotations

import logging
import os
from datetime import timedelta
from typing import Any

from fastapi import Request
from fastapi.responses import JSONResponse

logger = logging.getLogger(__name__)

SESSION_COOKIE_NAME = "__session"
SESSION_COOKIE_MAX_AGE_SECONDS = 14 * 24 * 60 * 60  # 14 days
DEFAULT_ALLOWED_EMAILS: tuple[str, ...] = (
    "andrew@andrewchatham.com",
    "chatham@gmail.com",
    "cipress@gmail.com",
    "truman.chatham@gmail.com",
    "iris.chatham@gmail.com",
)

# Optional test hook to inject a fake firebase_admin.auth-compatible object.
_FIREBASE_AUTH_OVERRIDE: Any = None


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


def get_allowed_emails() -> frozenset[str]:
    """Return lowercased email allowlist from READTEACH_ALLOWED_EMAILS or family default."""
    raw = os.environ.get("READTEACH_ALLOWED_EMAILS", "").strip()
    if not raw:
        return frozenset(DEFAULT_ALLOWED_EMAILS)
    parsed = {e.strip().lower() for e in raw.split(",") if e.strip()}
    return frozenset(parsed) if parsed else frozenset(DEFAULT_ALLOWED_EMAILS)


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
