"""Authentication and CSRF helpers for Loomind web routes and Streamable HTTP MCP."""
from __future__ import annotations

import hmac
from typing import Optional, Tuple
from urllib.parse import parse_qs, urlparse

from fastapi import HTTPException, Request

from loomind_bench.config import SiteConfig
from loomind_bench.agent.mcp import auth_actor_var, auth_principal_var, auth_role_var
from loomind_bench.core.identity import Principal, principal_for_collector, principal_for_role, principal_for_token
from loomind_bench.web.user_session import resolve_user_token, session_expiry, session_user


def resolve_token_role(token: str, config: SiteConfig) -> Optional[str]:
    principal = principal_for_token(token, config)
    if principal and "write_only" in principal.permissions:
        return "write_only"
    return ("write" if "write" in principal.permissions else "read") if principal else None


def extract_role_from_request(request: Request, config: SiteConfig) -> Tuple[Optional[str], str]:
    if not config.auth.enabled:
        return "write", "open"

    auth_hdr = request.headers.get("authorization") or ""
    if auth_hdr.lower().startswith("bearer "):
        tok = auth_hdr[7:].strip()
        role = resolve_token_role(tok, config)
        if role == "write_only" and not (request.method == "POST" and
                request.url.path.startswith("/api/v1/data/dataset.") and request.url.path.endswith("/operations")):
            raise HTTPException(status_code=403, detail="Dataset writes only")
        return role, "bearer"

    q_tok = request.query_params.get("k")
    if q_tok:
        role = resolve_token_role(q_tok, config)
        if role == "write_only":
            raise HTTPException(status_code=403, detail="Use Bearer authentication")
        return role, "query"

    if session_expiry(request, config.auth) is not None:
        user_id = session_user(request, config.auth)
        if user_id and user_id != "workspace":
            credential = config.auth.users.get(user_id)
            if credential is None:
                return None, "none"
            return ("write" if credential.role == "write" else "read"), "cookie"
        if user_id == "workspace":
            return "write", "cookie"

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


def principal_from_request(request: Request, config: SiteConfig) -> Principal:
    role, source = extract_role_from_request(request, config)
    if role is None:
        raise HTTPException(status_code=401, detail="Unauthorized")
    actor = request.headers.get("x-loomind-actor", "")
    if source in {"bearer", "query"}:
        raw = request.headers.get("authorization", "")[7:] if source == "bearer" else request.query_params.get("k", "")
        principal = principal_for_token(raw, config, source, actor)
    elif source == "cookie":
        user_id = session_user(request, config.auth)
        if user_id and user_id != "workspace":
            credential = config.auth.users.get(user_id)
            if credential is None:
                raise HTTPException(status_code=401, detail="Unauthorized")
            permissions = frozenset({"read", "write"} if credential.role == "write" else {"read"})
            if credential.is_admin:
                permissions = permissions | {"admin"}
            principal = Principal(
                f"human:{user_id}", "human", permissions, frozenset({"*"}), "cookie",
                (actor.strip() or credential.name or user_id)[:120],
            )
        else:
            principal = principal_for_role(role, source, actor)
    else:
        principal = principal_for_role(role, source, actor)
    if principal is None:
        raise HTTPException(status_code=401, detail="Unauthorized")
    return principal


def collector_principal_from_request(request: Request, config: SiteConfig,
                                     plugin_id: str) -> Principal:
    """Resolve a plugin-scoped report token, falling back to legacy write auth."""
    auth_hdr = request.headers.get("authorization") or ""
    token = auth_hdr[7:].strip() if auth_hdr.lower().startswith("bearer ") else ""
    if token and config.auth.enabled:
        matched_plugin = next((pid for pid, secret in config.auth.collector_tokens.items()
                               if secret and hmac.compare_digest(token.encode(), secret.encode())), None)
        if matched_plugin is not None:
            if matched_plugin != plugin_id:
                raise HTTPException(status_code=403, detail="Collector token is scoped to another plugin")
            principal = principal_for_collector(matched_plugin)
            if not principal.allows("collector.report", "collector_snapshots:" + plugin_id):
                raise HTTPException(status_code=403, detail="Collector is not authorized for this plugin")
            return principal
    return principal_from_request(request, config)


def _extract_asgi_auth(scope: dict, config: SiteConfig) -> Tuple[Optional[str], str, str]:
    headers = {k.decode("latin1").lower(): v.decode("latin1") for k, v in scope.get("headers") or []}
    actor = (headers.get("x-loomind-actor") or "").strip()

    if not config.auth.enabled:
        return "write", actor, "open"

    auth_hdr = headers.get("authorization") or ""
    if auth_hdr.lower().startswith("bearer "):
        role = resolve_token_role(auth_hdr[7:].strip(), config)
        if role:
            return role, actor, "bearer"

    qs = parse_qs((scope.get("query_string") or b"").decode("latin1"))
    k_vals = qs.get("k") or []
    if k_vals:
        role = resolve_token_role(k_vals[0], config)
        if role and role != "write_only":
            return role, actor, "query"

    return None, actor, "none"


class MCPAuthASGIApp:
    """ASGI wrapper enforcing Bearer/token auth and propagating role/actor ContextVars into MCPServer."""

    def __init__(self, inner_app, config: SiteConfig, oauth_verifier=None) -> None:
        self.inner_app = inner_app
        self.config = config
        self.oauth_verifier = oauth_verifier

    @staticmethod
    def _oauth_role(access_token) -> Optional[str]:
        scopes = set(getattr(access_token, "scopes", None) or [])
        if "loomind.write" in scopes:
            return "write"
        if "loomind.read" in scopes:
            return "read"
        return None

    def _www_authenticate(self) -> bytes:
        if self.config.oauth.enabled:
            meta = self.config.oauth.resource_url.rstrip("/") + "/.well-known/oauth-protected-resource"
            return ('Bearer resource_metadata="%s"' % meta).encode("ascii")
        return b"Bearer"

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

        role, actor, source = _extract_asgi_auth(scope, self.config)
        oauth_principal = None
        if self.config.auth.enabled and role is None and self.oauth_verifier is not None:
            headers = {k.decode("latin1").lower(): v.decode("latin1") for k, v in scope.get("headers") or []}
            auth_hdr = headers.get("authorization") or ""
            if auth_hdr.lower().startswith("bearer "):
                access_token = await self.oauth_verifier.verify_token(auth_hdr[7:].strip())
                if access_token is not None:
                    oauth_role = self._oauth_role(access_token)
                    if oauth_role is not None:
                        role = oauth_role
                        client_id = str(getattr(access_token, "client_id", "") or "client")
                        actor = actor or ("oauth:" + client_id)
                        oauth_principal = Principal(
                            "oauth:" + client_id,
                            "agent",
                            frozenset({"read", "write"} if oauth_role == "write" else {"read"}),
                            frozenset({"*"}),
                            "oauth",
                            actor[:120],
                        )
        if self.config.auth.enabled and role is None:
            body = b'{"detail":"Unauthorized: valid Bearer token required"}'
            await send(
                {
                    "type": "http.response.start",
                    "status": 401,
                    "headers": [
                        (b"content-type", b"application/json; charset=utf-8"),
                        (b"content-length", str(len(body)).encode("ascii")),
                        (b"www-authenticate", self._www_authenticate()),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": body})
            return

        t_role = auth_role_var.set(role or "write")
        t_actor = auth_actor_var.set(actor or "mcp-http")
        if oauth_principal is not None:
            principal = oauth_principal
        elif source in {"bearer", "query"}:
            headers = {k.decode("latin1").lower(): v.decode("latin1") for k, v in scope.get("headers") or []}
            raw = (headers.get("authorization", "")[7:] if source == "bearer" else
                   parse_qs(scope.get("query_string", b"").decode("latin1")).get("k", [""])[0])
            principal = principal_for_token(raw, self.config, source, actor or "mcp-http")
        else:
            principal = principal_for_role(role or "write", source, actor or "mcp-http")
        t_principal = auth_principal_var.set(principal)
        try:
            await self.inner_app(scope, receive, send)
        finally:
            auth_principal_var.reset(t_principal)
            auth_actor_var.reset(t_actor)
            auth_role_var.reset(t_role)
