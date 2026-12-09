"""Browser sessions signed with the workspace's user token."""
from __future__ import annotations

import hmac
import secrets
import time

from fastapi import Request, Response

from loomind_bench.config import AuthConfig

SESSION_AGE = 365 * 24 * 60 * 60
RENEWAL_WINDOW = 30 * 24 * 60 * 60


def user_token_matches(token: str, config: AuthConfig) -> bool:
    return bool(config.user_token) and hmac.compare_digest(
        token.strip().encode(), config.user_token.encode()
    )


def _signature(payload: str, config: AuthConfig) -> str:
    return hmac.digest(config.user_token.encode(), ("loomind/user-session:" + payload).encode(), "sha256").hex()


def session_expiry(request: Request, config: AuthConfig) -> int | None:
    session = request.cookies.get(config.cookie_name, "")
    if not config.user_token or len(session) > 128:
        return None
    payload, _, signature = session.rpartition(".")
    if not signature.isascii() or not hmac.compare_digest(_signature(payload, config), signature):
        return None
    version, expiry, _ = payload.split(".", 2)
    expires = int(expiry)
    return expires if version == "v1" and expires > time.time() else None


def issue_user_session(request: Request, response: Response, config: AuthConfig) -> None:
    expiry = int(time.time()) + SESSION_AGE
    payload = f"v1.{expiry}.{secrets.token_urlsafe(16)}"
    response.set_cookie(
        config.cookie_name, f"{payload}.{_signature(payload, config)}",
        httponly=True, secure=request.url.scheme == "https", samesite="lax",
        max_age=SESSION_AGE,
    )
