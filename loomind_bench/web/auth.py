"""Authentication and CSRF helpers for Loomind web routes and Streamable HTTP MCP."""
from __future__ import annotations

import hmac
from http.cookies import SimpleCookie
from typing import Optional, Tuple
from urllib.parse import parse_qs, urlparse

from fastapi import HTTPException, Request

from loomind_bench.config import SiteConfig
from loomind_bench.agent.mcp import auth_actor_var, auth_role_var


def resolve_token_role(token: str, config: SiteConfig) -> Optional[str]:
    if not config.auth.enabled:
        return "write"
    cand = (token or "").strip()
    if not cand:
        return None
    if config.auth.write_token and hmac.compare_digest(cand, config.auth.write_token):
        return "write"
    if config.auth.read_token and hmac.compare_digest(cand, config.auth.read_token):
        return "read"
    return None


def extract_role_from_request(request: Request, config: SiteConfig) -> Tuple[Optional[str], str]:
    if not config.auth.enabled:
        return "write", "open"

    auth_hdr = request.headers.get("authorization") or ""
    if auth_hdr.lower().startswith("bearer "):
        tok = auth_hdr[7:].strip()
        role = resolve_token_role(tok, config)
        if role:
            return role, "bearer"

    q_tok = request.query_params.get("k")
    if q_tok:
        role = resolve_token_role(q_tok, config)
        if role:
            return role, "query"

    c_tok = request.cookies.get(config.auth.cookie_name)
    if c_tok:
        role = resolve_token_role(c_tok, config)
        if role:
            return role, "cookie"

    return None, "none"


def check_csrf(request: Request, auth_source: str) -> None:
    """Enforce CSRF header and Origin host checks for cookie-authenticated mutations."""
    if auth_source != "cookie":
        return
    if request.method.upper() not in ("POST", "PUT", "PATCH", "DELETE"):
        return

    if request.headers.get("x-loomind-csrf") != "1":
        raise HTTPException(status_code=403, detail="CSRF check failed: missing X-Loomind-CSRF header")

    origin = request.headers.get("origin")
    host = request.headers.get("host")
    if origin and host:
        origin_host = urlparse(origin).netloc
        if origin_host and origin_host != host:
            raise HTTPException(status_code=403, detail="CSRF check failed: origin mismatch")


def _extract_asgi_auth(scope: dict, config: SiteConfig) -> Tuple[Optional[str], str]:
    headers = {k.decode("latin1").lower(): v.decode("latin1") for k, v in scope.get("headers") or []}
    actor = (headers.get("x-loomind-actor") or "").strip()

    if not config.auth.enabled:
        return "write", actor

    auth_hdr = headers.get("authorization") or ""
    if auth_hdr.lower().startswith("bearer "):
        role = resolve_token_role(auth_hdr[7:].strip(), config)
        if role:
            return role, actor

    qs = parse_qs((scope.get("query_string") or b"").decode("latin1"))
    k_vals = qs.get("k") or []
    if k_vals:
        role = resolve_token_role(k_vals[0], config)
        if role:
            return role, actor

    cookie_hdr = headers.get("cookie") or ""
    if cookie_hdr:
        jar = SimpleCookie()
        try:
            jar.load(cookie_hdr)
            morsel = jar.get(config.auth.cookie_name)
            if morsel:
                role = resolve_token_role(morsel.value, config)
                if role:
                    return role, actor
        except Exception:
            pass

    return None, actor


class MCPAuthASGIApp:
    """ASGI wrapper enforcing Bearer/token auth and propagating role/actor ContextVars into MCPServer."""

    def __init__(self, inner_app, config: SiteConfig) -> None:
        self.inner_app = inner_app
        self.config = config

    async def __call__(self, scope, receive, send) -> None:
        if scope.get("type") != "http":
            await self.inner_app(scope, receive, send)
            return

        if (scope.get("method") or "").upper() == "OPTIONS":
            await send(
                {
                    "type": "http.response.start",
                    "status": 204,
                    "headers": [
                        (b"allow", b"GET, POST, DELETE, OPTIONS"),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": b""})
            return

        role, actor = _extract_asgi_auth(scope, self.config)
        if self.config.auth.enabled and role is None:
            body = b'{"detail":"Unauthorized: valid Bearer token required"}'
            await send(
                {
                    "type": "http.response.start",
                    "status": 401,
                    "headers": [
                        (b"content-type", b"application/json; charset=utf-8"),
                        (b"content-length", str(len(body)).encode("ascii")),
                        (b"www-authenticate", b"Bearer"),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": body})
            return

        t_role = auth_role_var.set(role or "write")
        t_actor = auth_actor_var.set(actor or "mcp-http")
        try:
            await self.inner_app(scope, receive, send)
        finally:
            auth_actor_var.reset(t_actor)
            auth_role_var.reset(t_role)
