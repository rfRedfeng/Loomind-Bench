"""Browser sessions signed with the workspace's user token."""
from __future__ import annotations

import hmac
import secrets
import time
from typing import Optional

from fastapi import Request, Response

from loomind_bench.config import AuthConfig

SESSION_AGE = 365 * 24 * 60 * 60
RENEWAL_WINDOW = 30 * 24 * 60 * 60


def _signing_key(config: AuthConfig) -> str:
    if config.user_token:
        return config.user_token
    for user_id in sorted(config.users):
        return config.users[user_id].token
    return ""


def resolve_user_token(token: str, config: AuthConfig) -> Optional[str]:
    """Match a browser login token and return its stable user id."""
    candidate = (token or "").strip().encode()
    if not candidate:
        return None
    if config.user_token and hmac.compare_digest(candidate, config.user_token.encode()):
        return "workspace"
    for user_id in sorted(config.users):
        credential = config.users[user_id]
        if credential.token and hmac.compare_digest(candidate, credential.token.encode()):
            return user_id
    return None


def user_token_matches(token: str, config: AuthConfig) -> bool:
    return resolve_user_token(token, config) is not None


def _signature(payload: str, config: AuthConfig) -> str:
    key = _signing_key(config)
    return hmac.digest(key.encode(), ("loomind/user-session:" + payload).encode(), "sha256").hex()


def _cookie_payload(request: Request, config: AuthConfig) -> Optional[tuple[str, int]]:
    session = request.cookies.get(config.cookie_name, "")
    key = _signing_key(config)
    if not key or not session or len(session) > 192:
        return None
    payload, _, signature = session.rpartition(".")
    if not signature.isascii() or not hmac.compare_digest(_signature(payload, config), signature):
        return None
    parts = payload.split(".")
    try:
        if parts[0] == "v1" and len(parts) == 3:
            # Legacy workspace cookie: valid only while the legacy owner token exists.
            if not config.user_token:
                return None
            user_id = "workspace"
            expiry = int(parts[1])
        elif parts[0] == "v2" and len(parts) == 4:
            user_id = parts[1]
            expiry = int(parts[2])
            if user_id != "workspace" and user_id not in config.users:
                return None
            if user_id == "workspace" and not config.user_token:
                return None
        else:
            return None
    except (ValueError, IndexError):
        return None
    if expiry <= time.time():
        return None
    return user_id, expiry


def session_expiry(request: Request, config: AuthConfig) -> Optional[int]:
    resolved = _cookie_payload(request, config)
    return resolved[1] if resolved else None


def session_user(request: Request, config: AuthConfig) -> Optional[str]:
    resolved = _cookie_payload(request, config)
    return resolved[0] if resolved else None


def issue_user_session(request: Request, response: Response, config: AuthConfig,
                       user_id: str = "workspace") -> None:
    expiry = int(time.time()) + SESSION_AGE
    payload = f"v2.{user_id}.{expiry}.{secrets.token_urlsafe(16)}"
    response.set_cookie(
        config.cookie_name, f"{payload}.{_signature(payload, config)}",
        httponly=True, secure=request.url.scheme == "https", samesite="lax",
        max_age=SESSION_AGE,
    )
