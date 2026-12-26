"""Account authentication with signed, expiring and persistently revocable sessions.

Accounts are provisioned by an operator with ``python -m app.core.user_admin``;
the application intentionally has no public registration endpoint. A legacy
single-operator password remains supported during a controlled transition.
"""
import base64
import hashlib
import hmac
import os
import secrets
import sqlite3
import time
from getpass import getpass

from app.core import audit
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from app.core.rate_limit import limiter

COOKIE_NAME = "sg_insight_session"
SESSION_TTL_SECONDS = 8 * 60 * 60
LEGACY_USER_ID = "legacy-operator"
router = APIRouter(prefix="/api/auth", tags=["authentication"])


def auth_enabled() -> bool:
    if not os.getenv("SG_INSIGHT_SESSION_SECRET"):
        return False
    if os.getenv("SG_INSIGHT_AUTH_PASSWORD_HASH"):
        return True
    if len(os.getenv("SG_INSIGHT_BOOTSTRAP_TOKEN", "").encode("utf-8")) >= 32:
        return True
    try:
        from app.core import persistence
        return persistence.account_store_configured()
    except (OSError, sqlite3.Error, RuntimeError):
        return False


def _secret() -> bytes:
    value = os.getenv("SG_INSIGHT_SESSION_SECRET", "")
    if len(value.encode("utf-8")) < 32:
        raise RuntimeError("SG_INSIGHT_SESSION_SECRET must contain at least 32 bytes")
    return value.encode("utf-8")


def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return "scrypt$16384$8$1${}${}".format(
        base64.urlsafe_b64encode(salt).decode().rstrip("="),
        base64.urlsafe_b64encode(digest).decode().rstrip("="),
    )


def verify_password_hash(password: str, encoded: str) -> bool:
    try:
        algorithm, n, r, p, salt_value, expected_value = encoded.split("$")
        if algorithm != "scrypt":
            return False
        salt = base64.urlsafe_b64decode(salt_value + "=" * (-len(salt_value) % 4))
        expected = base64.urlsafe_b64decode(expected_value + "=" * (-len(expected_value) % 4))
        actual = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=int(n), r=int(r), p=int(p), dklen=len(expected))
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError, MemoryError):
        return False


def _verify_password(password: str) -> bool:
    """Backward-compatible verifier for the configured legacy operator account."""
    encoded = os.getenv("SG_INSIGHT_AUTH_PASSWORD_HASH", "")
    return bool(encoded) and verify_password_hash(password, encoded)


def _password_stamp(user_id: str) -> str:
    if user_id == LEGACY_USER_ID:
        value = os.getenv("SG_INSIGHT_AUTH_PASSWORD_HASH", "")
    else:
        from app.core import persistence
        value = persistence.get_password_hash(user_id) or ""
    return hashlib.sha256(value.encode()).hexdigest()[:16]


def _make_session(user_id: str = LEGACY_USER_ID) -> str:
    expires = int(time.time()) + SESSION_TTL_SECONDS
    # The signed id carries a fingerprint of the current password hash, so a password change ends older sessions.
    session_id = f"{secrets.token_urlsafe(24)}~{_password_stamp(user_id)}"
    payload = f"v2.{expires}.{user_id}.{session_id}"
    signature = hmac.new(_secret(), payload.encode(), hashlib.sha256).digest()
    return payload + "." + base64.urlsafe_b64encode(signature).decode().rstrip("=")


def _parse_session(token: str | None) -> tuple[str, str, int] | None:
    """Return signed user/session claims. Old v1 cookies require a fresh login."""
    if not token:
        return None
    try:
        version, expires_value, user_id, session_id, signature_value = token.split(".")
        expires = int(expires_value)
        if version != "v2" or not user_id or not session_id:
            return None
        payload = f"{version}.{expires}.{user_id}.{session_id}"
        signature = base64.urlsafe_b64decode(signature_value + "=" * (-len(signature_value) % 4))
        expected = hmac.new(_secret(), payload.encode(), hashlib.sha256).digest()
        if not hmac.compare_digest(signature, expected):
            return None
        return user_id, session_id, expires
    except (ValueError, RuntimeError):
        return None


def _session_claims(token: str | None) -> tuple[str, int] | None:
    claims = _parse_session(token)
    return (claims[1], claims[2]) if claims else None


def _revocation_db():
    from app.core import persistence
    return persistence


def _is_revoked(session_id: str, now: int) -> bool:
    persistence = _revocation_db()
    with persistence._connect() as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS revoked_sessions (session_id TEXT PRIMARY KEY, expires_at INTEGER NOT NULL)")
        return conn.execute(
            "SELECT 1 FROM revoked_sessions WHERE session_id = ? AND expires_at > ?",
            (session_id, now),
        ).fetchone() is not None


def _cleanup_expired_revocations(now: int) -> None:
    persistence = _revocation_db()
    with persistence._connect() as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS revoked_sessions (session_id TEXT PRIMARY KEY, expires_at INTEGER NOT NULL)")
        conn.execute("DELETE FROM revoked_sessions WHERE expires_at <= ?", (now,))


def _revoke_session(session_id: str, expires_at: int, now: int) -> None:
    persistence = _revocation_db()
    with persistence._connect() as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS revoked_sessions (session_id TEXT PRIMARY KEY, expires_at INTEGER NOT NULL)")
        conn.execute("DELETE FROM revoked_sessions WHERE expires_at <= ?", (now,))
        if expires_at > now:
            conn.execute("INSERT OR REPLACE INTO revoked_sessions(session_id, expires_at) VALUES (?, ?)", (session_id, expires_at))


def valid_session(token: str | None) -> bool:
    claims = _parse_session(token)
    if claims is None:
        return False
    _, session_id, expires = claims
    now = int(time.time())
    if expires <= now:
        try:
            _cleanup_expired_revocations(now)
        except (OSError, sqlite3.Error, RuntimeError):
            pass
        return False
    try:
        return not _is_revoked(session_id, now)
    except (OSError, sqlite3.Error, RuntimeError):
        return False  # fail closed if durable revocation cannot be checked


def authenticated_user_id(token: str | None) -> str | None:
    claims = _parse_session(token)
    if claims is None or not valid_session(token):
        return None
    user_id = claims[0]
    if user_id == LEGACY_USER_ID:
        return user_id if os.getenv("SG_INSIGHT_AUTH_PASSWORD_HASH") else None
    try:
        from app.core import persistence
        user = persistence.get_user_by_id(user_id)
        current = bool(user and user["active"]) and claims[1].rpartition("~")[2] == _password_stamp(user_id)
    except (OSError, sqlite3.Error):
        return None
    return user_id if current else None


def authenticated_username(token: str | None) -> str | None:
    user_id = authenticated_user_id(token)
    if not user_id:
        return None
    if user_id == LEGACY_USER_ID:
        return "operator"
    from app.core import persistence
    user = persistence.get_user_by_id(user_id)
    return user["username"] if user else None


def is_secure_cookie() -> bool:
    return os.getenv("SG_INSIGHT_COOKIE_SECURE", "").lower() in {"1", "true", "yes"} or os.getenv("ENVIRONMENT", "").lower() == "production" or os.getenv("RENDER", "").lower() == "true"


class LoginRequest(BaseModel):
    username: str | None = Field(default=None, min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=1024)


class BootstrapRequest(BaseModel):
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=12, max_length=1024)
    bootstrap_token: str = Field(min_length=32, max_length=256)


def _verify_login(username: str | None, password: str) -> tuple[str, str] | None:
    if username:
        try:
            from app.core import persistence
            user = persistence.get_user(username)
        except (OSError, sqlite3.Error):
            user = None
        if user and user["active"] and verify_password_hash(password, user["password_hash"]):
            return user["user_id"], user["username"]
        # Support the legacy operator only under the explicit name "operator".
        if username.casefold() == "operator" and _verify_password(password):
            return LEGACY_USER_ID, "operator"
        return None
    if _verify_password(password):
        return LEGACY_USER_ID, "operator"
    return None


@router.get("/status")
async def status(request: Request):
    enabled = auth_enabled()
    token = request.cookies.get(COOKIE_NAME)
    user_id = authenticated_user_id(token) if enabled else None
    try:
        from app.core import persistence
        multi_user = persistence.account_store_configured()
    except (OSError, sqlite3.Error):
        multi_user = False
    return {
        "enabled": enabled,
        "authenticated": (not enabled) or bool(user_id),
        "username": authenticated_username(token) if user_id else None,
        "login_mode": "accounts" if multi_user else ("bootstrap" if len(os.getenv("SG_INSIGHT_BOOTSTRAP_TOKEN", "").encode("utf-8")) >= 32 else "legacy"),
    }


@router.post("/bootstrap")
@limiter.limit("3/minute")
async def bootstrap_account(request: Request, body: BootstrapRequest, response: Response):
    """One-time first-account setup guarded by a high-entropy operator secret."""
    expected = os.getenv("SG_INSIGHT_BOOTSTRAP_TOKEN", "")
    if len(expected.encode("utf-8")) < 32 or not hmac.compare_digest(body.bootstrap_token.encode("utf-8"), expected.encode("utf-8")):
        raise HTTPException(status_code=404, detail="Initial account setup is unavailable.")
    try:
        from app.core import persistence
        user = persistence.create_first_user(body.username, hash_password(body.password))
    except ValueError:
        raise HTTPException(status_code=404, detail="Initial account setup is unavailable.")
    except (OSError, sqlite3.Error):
        raise HTTPException(status_code=503, detail="Account storage is unavailable.")
    try:
        _cleanup_expired_revocations(int(time.time()))
    except (OSError, sqlite3.Error, RuntimeError):
        raise HTTPException(status_code=503, detail="Session storage is unavailable.")
    response.set_cookie(
        COOKIE_NAME, _make_session(user["user_id"]), max_age=SESSION_TTL_SECONDS, httponly=True,
        secure=is_secure_cookie(), samesite="strict", path="/",
    )
    return {"authenticated": True}


@router.post("/login")
@limiter.limit("5/minute")
async def login(request: Request, body: LoginRequest, response: Response):
    if not auth_enabled():
        raise HTTPException(status_code=503, detail="Authentication is not configured on this server.")
    try:
        result = _verify_login(body.username, body.password)
    except (OSError, sqlite3.Error):
        raise HTTPException(status_code=503, detail="Account storage is unavailable.")
    if result is None:
        audit.record("login_failed")
        raise HTTPException(status_code=401, detail="Invalid username or password.")
    user_id, _username = result
    audit.record("login", user_id)
    try:
        _cleanup_expired_revocations(int(time.time()))
    except (OSError, sqlite3.Error, RuntimeError):
        raise HTTPException(status_code=503, detail="Session storage is unavailable.")
    response.set_cookie(
        COOKIE_NAME, _make_session(user_id), max_age=SESSION_TTL_SECONDS, httponly=True,
        secure=is_secure_cookie(), samesite="strict", path="/",
    )
    return {"authenticated": True}


@router.post("/logout")
async def logout(request: Request, response: Response):
    claims = _parse_session(request.cookies.get(COOKIE_NAME))
    if claims:
        _, session_id, expires = claims
        try:
            _revoke_session(session_id, expires, int(time.time()))
        except (OSError, sqlite3.Error, RuntimeError):
            raise HTTPException(status_code=503, detail="Session revocation storage is unavailable.")
        audit.record("logout", claims[0])
    response.delete_cookie(COOKIE_NAME, httponly=True, secure=is_secure_cookie(), samesite="strict", path="/")
    return {"authenticated": False}


if __name__ == "__main__":
    value = getpass("Password to hash: ")
    if len(value) < 12:
        raise SystemExit("Use a password with at least 12 characters.")
    print(hash_password(value))
