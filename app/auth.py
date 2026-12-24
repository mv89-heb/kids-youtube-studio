"""Studio authentication: HTTP Basic, signed session cookie, rate limiting.

Extracted from app.main (2026-12-24); app.main re-exports these names so
existing imports keep working.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import threading
import time
from collections import defaultdict, deque
from typing import Optional

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPBasic, HTTPBasicCredentials


_basic_auth = HTTPBasic(auto_error=False)

# In-memory rate limiting for failed authentication attempts (login + API basic auth).
# Single-process deployment (Render Free) makes an in-memory store sufficient;
# no new dependency needed. Keyed by client IP + username.
_AUTH_FAILURE_LIMIT = 5
_AUTH_FAILURE_WINDOW_SECONDS = 300
_auth_failures: dict[str, deque] = defaultdict(deque)
_auth_failures_lock = threading.Lock()


def _client_ip(request: Request) -> str:
    forwarded = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
    if forwarded:
        return forwarded
    return request.client.host if request.client else "unknown"


def _auth_rate_limited(request: Request, username: str) -> bool:
    key = f"{_client_ip(request)}:{username.strip().lower()}"
    now = time.monotonic()
    with _auth_failures_lock:
        attempts = _auth_failures[key]
        while attempts and attempts[0] <= now - _AUTH_FAILURE_WINDOW_SECONDS:
            attempts.popleft()
        return len(attempts) >= _AUTH_FAILURE_LIMIT


def _record_auth_failure(request: Request, username: str) -> None:
    key = f"{_client_ip(request)}:{username.strip().lower()}"
    now = time.monotonic()
    with _auth_failures_lock:
        attempts = _auth_failures[key]
        while attempts and attempts[0] <= now - _AUTH_FAILURE_WINDOW_SECONDS:
            attempts.popleft()
        attempts.append(now)


def _clear_auth_failures(request: Request, username: str) -> None:
    key = f"{_client_ip(request)}:{username.strip().lower()}"
    with _auth_failures_lock:
        _auth_failures.pop(key, None)

_SESSION_COOKIE_NAME = "studio_session"
_SESSION_TTL_SECONDS = 12 * 60 * 60


def _session_signing_key(expected_password: str) -> bytes:
    return hmac.new(
        expected_password.encode("utf-8"),
        b"kids-youtube-studio-session-v1",
        hashlib.sha256,
    ).digest()


def _create_session_token(expected_password: str) -> str:
    expires_at = str(int(time.time()) + _SESSION_TTL_SECONDS)
    sig = hmac.new(
        _session_signing_key(expected_password),
        expires_at.encode("ascii"),
        hashlib.sha256,
    ).hexdigest()
    return f"{expires_at}.{sig}"


def _verify_session_token(token: Optional[str], expected_password: str) -> bool:
    if not token or "." not in token:
        return False
    expires_str, provided_sig = token.split(".", 1)
    if not expires_str.isdigit() or not provided_sig:
        return False
    if int(expires_str) < int(time.time()):
        return False
    expected_sig = hmac.new(
        _session_signing_key(expected_password),
        expires_str.encode("ascii"),
        hashlib.sha256,
    ).hexdigest()
    return secrets.compare_digest(provided_sig, expected_sig)


def _safe_next_path(next_path: Optional[str]) -> str:
    cleaned = (next_path or "/").strip()
    if cleaned.startswith("/") and not cleaned.startswith("//") and not cleaned.startswith("/login"):
        return cleaned
    return "/"


def _is_https_request(request: Request) -> bool:
    proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
    return request.url.scheme == "https" or proto == "https"


def require_studio_auth(
    request: Request,
    credentials: Optional[HTTPBasicCredentials] = Depends(_basic_auth),
) -> None:
    """Fail closed unless the operator supplies HTTP Basic credentials or a valid signed session cookie."""
    expected_password = os.getenv("STUDIO_ACCESS_PASSWORD", "").strip()
    if not expected_password:
        raise HTTPException(
            status_code=503,
            detail="הסטודיו נעול: מנהל המערכת חייב להגדיר STUDIO_ACCESS_PASSWORD ב-Render.",
        )

    basic_valid = (
        credentials is not None
        and secrets.compare_digest(credentials.username, "admin")
        and secrets.compare_digest(credentials.password, expected_password)
    )
    cookie_valid = _verify_session_token(request.cookies.get(_SESSION_COOKIE_NAME), expected_password)
    if basic_valid:
        _clear_auth_failures(request, credentials.username)
    elif credentials is not None:
        if _auth_rate_limited(request, credentials.username):
            raise HTTPException(
                status_code=429,
                detail="יותר מדי ניסיונות הזדהות כושלים. נסה שוב בעוד מספר דקות.",
                headers={"Retry-After": str(_AUTH_FAILURE_WINDOW_SECONDS)},
            )
        _record_auth_failure(request, credentials.username)
    if not (basic_valid or cookie_valid):
        raise HTTPException(
            status_code=401,
            detail="נדרשת הזדהות כדי לגשת לסטודיו.",
            headers={"WWW-Authenticate": 'Basic realm="Kids YouTube Studio", charset="UTF-8"'},
        )
