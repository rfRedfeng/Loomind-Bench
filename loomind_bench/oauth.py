"""OAuth 2.1 adapter for Loomind MCP (ChatGPT custom connector compatible).

This module is deliberately independent from MCP tool implementations and the
business database.  It reuses the existing static-token identity (via
resolve_token_role) as the consent-time login and stores all OAuth state in a
separate SQLite file.

Protocol primitives (authorize/token/register/revoke/metadata + PKCE S256,
RFC 8707 resource binding) come from the already-installed ``mcp.server.auth``
package (mcp 2.3.0).  Access/refresh tokens are opaque random strings; only
their SHA-256 hashes are persisted.
"""
from __future__ import annotations

import hashlib
import hmac
import html
import secrets
import sqlite3
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    AuthorizeError,
    OAuthAuthorizationServerProvider,
    RefreshToken,
    RegistrationError,
    TokenError,
)
from mcp.server.auth.routes import create_auth_routes, create_protected_resource_routes
from mcp.server.auth.settings import ClientRegistrationOptions, RevocationOptions
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from pydantic import AnyHttpUrl, AnyUrl
from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse, Response
from starlette.routing import Route

from loomind_bench.web.auth import resolve_token_role
from loomind_bench.config import SiteConfig

SCOPE_READ = "loomind.read"
SCOPE_WRITE = "loomind.write"


def _now() -> int:
    return int(time.time())


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _clean_url(value: str) -> str:
    """Canonical comparison for root URLs (trailing slash is insignificant)."""
    return (value or "").strip().rstrip("/")


def _scopes_from_text(value: str) -> List[str]:
    return [s for s in (value or "").split() if s]


def _scopes_text(scopes: Iterable[str]) -> str:
    return " ".join(scopes)


def _role_from_scopes(scopes: Iterable[str]) -> Optional[str]:
    values = set(scopes)
    if SCOPE_WRITE in values:
        return "write"
    if SCOPE_READ in values:
        return "read"
    return None


def _scopes_for_role(role: str) -> List[str]:
    return [SCOPE_READ, SCOPE_WRITE] if role == "write" else [SCOPE_READ]


def _append_query(uri: str, params: Dict[str, Optional[str]]) -> str:
    parts = urlsplit(uri)
    query = parse_qsl(parts.query, keep_blank_values=True)
    query.extend((k, v) for k, v in params.items() if v is not None)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


class _StoredAuthorizationCode(AuthorizationCode):
    code_hash: str
    subject: Optional[str] = None


class _StoredRefreshToken(RefreshToken):
    # mcp 1.26 omits these optional fields; keep the adapter compatible with
    # both supporting SDK lines (pyproject allows mcp>=1.26,<3).
    resource: Optional[str] = None
    subject: Optional[str] = None


class _OAuthStore:
    """Small isolated SQLite store for OAuth clients, codes and tokens."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS oauth_clients (
                    client_id TEXT PRIMARY KEY,
                    client_json TEXT NOT NULL,
                    created_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS oauth_requests (
                    request_id TEXT PRIMARY KEY,
                    client_id TEXT NOT NULL,
                    redirect_uri TEXT NOT NULL,
                    redirect_explicit INTEGER NOT NULL,
                    scopes TEXT NOT NULL,
                    state TEXT,
                    csrf TEXT NOT NULL,
                    code_challenge TEXT NOT NULL,
                    resource TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    expires_at INTEGER NOT NULL,
                    used_at INTEGER
                );
                CREATE TABLE IF NOT EXISTS oauth_codes (
                    code_hash TEXT PRIMARY KEY,
                    client_id TEXT NOT NULL,
                    redirect_uri TEXT NOT NULL,
                    redirect_explicit INTEGER NOT NULL,
                    scopes TEXT NOT NULL,
                    code_challenge TEXT NOT NULL,
                    resource TEXT NOT NULL,
                    subject TEXT,
                    created_at INTEGER NOT NULL,
                    expires_at INTEGER NOT NULL,
                    used_at INTEGER
                );
                CREATE TABLE IF NOT EXISTS oauth_tokens (
                    token_hash TEXT PRIMARY KEY,
                    kind TEXT NOT NULL CHECK (kind IN ('access', 'refresh')),
                    client_id TEXT NOT NULL,
                    scopes TEXT NOT NULL,
                    resource TEXT NOT NULL,
                    subject TEXT,
                    created_at INTEGER NOT NULL,
                    expires_at INTEGER NOT NULL,
                    revoked_at INTEGER,
                    parent_hash TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_oauth_tokens_client ON oauth_tokens(client_id);
                CREATE INDEX IF NOT EXISTS idx_oauth_tokens_parent ON oauth_tokens(parent_hash);
                """
            )

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.path), timeout=10)
        conn.row_factory = sqlite3.Row
        return conn


class LoomindOAuthProvider(OAuthAuthorizationServerProvider):
    def __init__(self, config: SiteConfig, store: _OAuthStore) -> None:
        self.config = config
        self.oauth = config.oauth
        self.store = store
        self.issuer = self.oauth.issuer_url.rstrip("/")
        self.resource = self.oauth.resource_url

    # ---- client registration ------------------------------------------------
    async def get_client(self, client_id: str) -> Optional[OAuthClientInformationFull]:
        with self.store._connect() as conn:
            row = conn.execute(
                "SELECT client_json FROM oauth_clients WHERE client_id = ?", (client_id,)
            ).fetchone()
        if row is None:
            return None
        try:
            return OAuthClientInformationFull.model_validate_json(row["client_json"])
        except Exception:
            return None

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        uris = [str(u) for u in (client_info.redirect_uris or [])]
        if not uris:
            raise RegistrationError(error="invalid_redirect_uri", error_description="redirect_uris is required")
        allowed = list(self.oauth.allowed_redirect_prefixes)
        for uri in uris:
            if not any(self._redirect_allowed(uri, p) for p in allowed):
                raise RegistrationError(
                    error="invalid_redirect_uri",
                    error_description="redirect_uri is not in the client allowlist",
                )
        with self.store._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO oauth_clients(client_id, client_json, created_at) VALUES (?, ?, ?)",
                (client_info.client_id, client_info.model_dump_json(), _now()),
            )

    @staticmethod
    def _redirect_allowed(uri: str, prefix: str) -> bool:
        prefix = (prefix or "").strip()
        if not prefix:
            return False
        if prefix.endswith("/"):
            return uri.startswith(prefix)
        return uri == prefix

    # ---- authorization request ---------------------------------------------
    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        resource = params.resource or self.resource
        if _clean_url(resource) != _clean_url(self.resource):
            raise AuthorizeError(error="invalid_target", error_description="resource does not match this MCP server")

        requested = list(params.scopes) if params.scopes is not None else _scopes_from_text(client.scope or SCOPE_WRITE)
        if not requested:
            requested = [SCOPE_WRITE]
        valid = set(self.oauth.scopes)
        if any(s not in valid for s in requested):
            raise AuthorizeError(error="invalid_scope", error_description="unsupported scope")

        request_id = secrets.token_urlsafe(24)
        csrf = secrets.token_urlsafe(24)
        now = _now()
        with self.store._connect() as conn:
            conn.execute(
                """INSERT INTO oauth_requests
                   (request_id, client_id, redirect_uri, redirect_explicit, scopes, state,
                    csrf, code_challenge, resource, created_at, expires_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    request_id,
                    client.client_id,
                    str(params.redirect_uri),
                    1 if params.redirect_uri_provided_explicitly else 0,
                    _scopes_text(requested),
                    params.state,
                    csrf,
                    params.code_challenge,
                    self.resource,
                    now,
                    now + int(self.oauth.request_ttl_seconds),
                ),
            )
        return f"{self.issuer}/oauth/login?request_id={request_id}"

    # ---- authorization code exchange ---------------------------------------
    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> Optional[AuthorizationCode]:
        code_hash = _hash_token(authorization_code)
        with self.store._connect() as conn:
            row = conn.execute(
                "SELECT * FROM oauth_codes WHERE code_hash = ? AND client_id = ? AND used_at IS NULL",
                (code_hash, client.client_id),
            ).fetchone()
        if row is None:
            return None
        return _StoredAuthorizationCode(
            code=authorization_code,
            scopes=_scopes_from_text(row["scopes"]),
            expires_at=float(row["expires_at"]),
            client_id=row["client_id"],
            code_challenge=row["code_challenge"],
            redirect_uri=AnyUrl(row["redirect_uri"]),
            redirect_uri_provided_explicitly=bool(row["redirect_explicit"]),
            resource=row["resource"],
            subject=row["subject"],
            code_hash=code_hash,
        )

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode
    ) -> OAuthToken:
        code = authorization_code
        code_hash = getattr(code, "code_hash", "")
        if not code_hash:
            raise TokenError(error="invalid_grant", error_description="authorization code is invalid")
        now = _now()
        with self.store._connect() as conn:
            changed = conn.execute(
                "UPDATE oauth_codes SET used_at = ? WHERE code_hash = ? AND used_at IS NULL",
                (now, code_hash),
            ).rowcount
            if changed != 1:
                raise TokenError(error="invalid_grant", error_description="authorization code already used")
            if code.expires_at < now:
                raise TokenError(error="invalid_grant", error_description="authorization code has expired")
            return self._issue_tokens(conn, client.client_id, code.scopes, code.resource or self.resource, code.subject)

    # ---- refresh tokens -----------------------------------------------------
    async def load_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: str
    ) -> Optional[RefreshToken]:
        token_hash = _hash_token(refresh_token)
        now = _now()
        with self.store._connect() as conn:
            row = conn.execute(
                """SELECT * FROM oauth_tokens
                   WHERE token_hash = ? AND kind = 'refresh' AND client_id = ?
                     AND revoked_at IS NULL""",
                (token_hash, client.client_id),
            ).fetchone()
        if row is None or int(row["expires_at"]) < now:
            return None
        return _StoredRefreshToken(
            token=refresh_token,
            client_id=row["client_id"],
            scopes=_scopes_from_text(row["scopes"]),
            expires_at=int(row["expires_at"]),
            resource=row["resource"],
            subject=row["subject"],
        )

    async def exchange_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: RefreshToken, scopes: List[str]
    ) -> OAuthToken:
        raw = refresh_token.token
        old_hash = _hash_token(raw)
        now = _now()
        requested = list(scopes or refresh_token.scopes)
        if any(s not in refresh_token.scopes for s in requested):
            raise TokenError(error="invalid_scope", error_description="requested scope exceeds refresh token")
        with self.store._connect() as conn:
            changed = conn.execute(
                "UPDATE oauth_tokens SET revoked_at = ? WHERE token_hash = ? AND kind = 'refresh' AND revoked_at IS NULL",
                (now, old_hash),
            ).rowcount
            if changed != 1:
                raise TokenError(error="invalid_grant", error_description="refresh token already used or revoked")
            # Rotate the whole family: old access tokens die with the old refresh token.
            conn.execute(
                "UPDATE oauth_tokens SET revoked_at = ? WHERE parent_hash = ? AND kind = 'access' AND revoked_at IS NULL",
                (now, old_hash),
            )
            return self._issue_tokens(
                conn, client.client_id, requested, refresh_token.resource or self.resource, refresh_token.subject
            )

    # ---- access tokens / revocation ---------------------------------------
    async def load_access_token(self, token: str) -> Optional[AccessToken]:
        token_hash = _hash_token(token)
        now = _now()
        with self.store._connect() as conn:
            row = conn.execute(
                "SELECT * FROM oauth_tokens WHERE token_hash = ? AND kind = 'access' AND revoked_at IS NULL",
                (token_hash,),
            ).fetchone()
        if row is None or int(row["expires_at"]) < now:
            return None
        if _clean_url(row["resource"]) != _clean_url(self.resource):
            return None
        return AccessToken(
            token=token,
            client_id=row["client_id"],
            scopes=_scopes_from_text(row["scopes"]),
            expires_at=int(row["expires_at"]),
            resource=row["resource"],
            subject=row["subject"],
            claims={"iss": self.issuer, "aud": row["resource"]},
        )

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        raw = getattr(token, "token", "")
        token_hash = _hash_token(raw)
        now = _now()
        with self.store._connect() as conn:
            row = conn.execute(
                "SELECT kind, client_id FROM oauth_tokens WHERE token_hash = ?", (token_hash,)
            ).fetchone()
            if row is None:
                return
            conn.execute(
                "UPDATE oauth_tokens SET revoked_at = ? WHERE token_hash = ? AND revoked_at IS NULL",
                (now, token_hash),
            )
            if row["kind"] == "refresh":
                conn.execute(
                    "UPDATE oauth_tokens SET revoked_at = ? WHERE parent_hash = ? AND kind = 'access' AND revoked_at IS NULL",
                    (now, token_hash),
                )

    # ---- internal issuance ------------------------------------------------
    def _issue_tokens(
        self, conn: sqlite3.Connection, client_id: str, scopes: List[str], resource: str, subject: Optional[str]
    ) -> OAuthToken:
        now = _now()
        access_raw = secrets.token_urlsafe(32)
        refresh_raw = secrets.token_urlsafe(48)
        access_hash = _hash_token(access_raw)
        refresh_hash = _hash_token(refresh_raw)
        access_exp = now + int(self.oauth.access_token_ttl_seconds)
        refresh_exp = now + int(self.oauth.refresh_token_ttl_seconds)
        scope_text = _scopes_text(scopes)
        conn.execute(
            """INSERT INTO oauth_tokens
               (token_hash, kind, client_id, scopes, resource, subject, created_at, expires_at, parent_hash)
               VALUES (?, 'refresh', ?, ?, ?, ?, ?, ?, NULL)""",
            (refresh_hash, client_id, scope_text, resource, subject, now, refresh_exp),
        )
        conn.execute(
            """INSERT INTO oauth_tokens
               (token_hash, kind, client_id, scopes, resource, subject, created_at, expires_at, parent_hash)
               VALUES (?, 'access', ?, ?, ?, ?, ?, ?, ?)""",
            (access_hash, client_id, scope_text, resource, subject, now, access_exp, refresh_hash),
        )
        return OAuthToken(
            access_token=access_raw,
            token_type="Bearer",
            expires_in=int(self.oauth.access_token_ttl_seconds),
            scope=scope_text,
            refresh_token=refresh_raw,
        )

    # ---- helpers used by login/consent pages -----------------------------
    def get_request(self, request_id: str) -> Optional[Dict[str, Any]]:
        with self.store._connect() as conn:
            row = conn.execute(
                "SELECT * FROM oauth_requests WHERE request_id = ?", (request_id,)
            ).fetchone()
        return dict(row) if row is not None else None

    def consume_request(self, request_id: str, csrf: str) -> Optional[Dict[str, Any]]:
        now = _now()
        with self.store._connect() as conn:
            row = conn.execute(
                "SELECT * FROM oauth_requests WHERE request_id = ?", (request_id,)
            ).fetchone()
            if row is None:
                return None
            record = dict(row)
            if record["used_at"] is not None or int(record["expires_at"]) < now:
                return None
            if not hmac.compare_digest(str(record["csrf"]), str(csrf)):
                return None
            changed = conn.execute(
                "UPDATE oauth_requests SET used_at = ? WHERE request_id = ? AND used_at IS NULL",
                (now, request_id),
            ).rowcount
            if changed != 1:
                return None
        return record

    def create_authorization_code(self, record: Dict[str, Any], subject: str) -> str:
        raw = secrets.token_urlsafe(32)
        code_hash = _hash_token(raw)
        now = _now()
        with self.store._connect() as conn:
            conn.execute(
                """INSERT INTO oauth_codes
                   (code_hash, client_id, redirect_uri, redirect_explicit, scopes,
                    code_challenge, resource, subject, created_at, expires_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    code_hash,
                    record["client_id"],
                    record["redirect_uri"],
                    record["redirect_explicit"],
                    record["scopes"],
                    record["code_challenge"],
                    record["resource"],
                    subject,
                    now,
                    now + int(self.oauth.code_ttl_seconds),
                ),
            )
        return raw


class LoomindOAuthAdapter:
    """Glue object: provider + verifier + Starlette routes."""

    def __init__(self, config: SiteConfig) -> None:
        self.config = config
        self.oauth = config.oauth
        db_path = Path(self.oauth.db_path).expanduser()
        if not db_path.is_absolute():
            if config.config_file:
                db_path = Path(config.config_file).resolve().parent / db_path
            else:
                db_path = Path.cwd() / db_path
        self.store = _OAuthStore(db_path.resolve())
        self.provider = LoomindOAuthProvider(config, self.store)
        self.issuer = self.oauth.issuer_url.rstrip("/")
        self.resource = self.oauth.resource_url
        self.cookie_name = config.auth.cookie_name + "_oauth"
        self.cookie_path = self.oauth.cookie_path or "/oauth"

    async def verify_token(self, token: str) -> Optional[AccessToken]:
        at = await self.provider.load_access_token(token)
        if at is None:
            return None
        if _role_from_scopes(at.scopes) is None:
            return None
        return at

    def _cookie_role(self, request: Request) -> Optional[str]:
        raw = request.cookies.get(self.cookie_name)
        if not raw:
            return None
        return resolve_token_role(raw, self.config)

    def _login_url(self, request_id: str) -> str:
        return f"/oauth/login?request_id={request_id}"

    def _consent_url(self, request_id: str) -> str:
        return f"/oauth/consent?request_id={request_id}"

    def _page(self, title: str, body: str, status: int = 200) -> HTMLResponse:
        html_doc = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)}</title>
<style>
body{{font-family:system-ui,-apple-system,"Segoe UI",sans-serif;background:#f6f7fb;color:#20242c;margin:0;padding:32px 16px}}
.card{{max-width:520px;margin:0 auto;background:#fff;border:1px solid #e4e7ee;border-radius:14px;padding:24px;box-shadow:0 8px 24px rgba(20,30,60,.06)}}
h1{{font-size:20px;margin:0 0 8px}} p{{line-height:1.6;color:#4e5665}} label{{display:block;margin:16px 0 6px;font-weight:600}}
input[type=password]{{width:100%;box-sizing:border-box;padding:10px 12px;border:1px solid #cbd3e1;border-radius:8px;font-size:15px}}
button{{appearance:none;border:0;border-radius:8px;padding:10px 16px;font-size:15px;cursor:pointer;margin-right:8px}}
.primary{{background:#3157d5;color:#fff}} .ghost{{background:#eef1f8;color:#20242c}}
.error{{background:#fff1f1;border:1px solid #f1c2c2;color:#8c1d1d;padding:10px;border-radius:8px}}
code{{background:#f2f4f8;padding:2px 5px;border-radius:4px;font-size:13px}}
</style></head><body><main class="card"><h1>{html.escape(title)}</h1>{body}</main></body></html>"""
        return HTMLResponse(html_doc, status_code=status, headers={"Cache-Control": "no-store"})

    async def _login_page(self, request: Request) -> Response:
        request_id = request.query_params.get("request_id", "")
        record = self.provider.get_request(request_id) if request_id else None
        if record is None or record["used_at"] is not None or int(record["expires_at"]) < _now():
            return self._page("授权请求已失效", "<p>请回到 ChatGPT / MCP 客户端重新发起连接。</p>", 400)
        if self._cookie_role(request):
            return RedirectResponse(url=self._consent_url(request_id), status_code=302)
        body = f"""<p>授权请求来自 MCP 客户端 <code>{html.escape(record['client_id'])}</code>。<br>
请输入你的 Loomind <strong>write_token</strong>（只读访问可用 read_token）。</p>
<form method="post" action="/oauth/login">
<input type="hidden" name="request_id" value="{html.escape(request_id)}">
<input type="hidden" name="csrf" value="{html.escape(record['csrf'])}">
<label for="token">Loomind Token</label>
<input id="token" name="token" type="password" autocomplete="off" required autofocus>
<p><button class="primary" type="submit">继续</button></p>
</form>"""
        return self._page("登录 Loomind 以完成 MCP 授权", body)

    async def _login_submit(self, request: Request) -> Response:
        form = await request.form()
        request_id = str(form.get("request_id") or "")
        csrf = str(form.get("csrf") or "")
        token = str(form.get("token") or "").strip()
        record = self.provider.get_request(request_id) if request_id else None
        if record is None or record["used_at"] is not None or int(record["expires_at"]) < _now():
            return self._page("授权请求已失效", "<p>请回到 MCP 客户端重新发起连接。</p>", 400)
        if not hmac.compare_digest(str(record["csrf"]), csrf):
            return self._page("请求无效", "<p>CSRF 校验失败，请重新发起连接。</p>", 400)
        if not token or resolve_token_role(token, self.config) is None:
            body = f"""<p class="error">Token 无效，请重试。请使用 Loomind 的 write_token（读写）或 read_token（只读）。</p>
<form method="post" action="/oauth/login">
<input type="hidden" name="request_id" value="{html.escape(request_id)}">
<input type="hidden" name="csrf" value="{html.escape(csrf)}">
<label for="token">Loomind Token</label>
<input id="token" name="token" type="password" autocomplete="off" required autofocus>
<p><button class="primary" type="submit">继续</button></p>
</form>"""
            return self._page("登录 Loomind 以完成 MCP 授权", body, 401)
        resp = RedirectResponse(url=self._consent_url(request_id), status_code=303)
        resp.set_cookie(
            self.cookie_name,
            token,
            max_age=int(self.oauth.login_cookie_ttl_seconds),
            path=self.cookie_path,
            secure=True,
            httponly=True,
            samesite="lax",
        )
        return resp

    async def _consent_page(self, request: Request) -> Response:
        request_id = request.query_params.get("request_id", "")
        record = self.provider.get_request(request_id) if request_id else None
        if record is None or record["used_at"] is not None or int(record["expires_at"]) < _now():
            return self._page("授权请求已失效", "<p>请回到 MCP 客户端重新发起连接。</p>", 400)
        role = self._cookie_role(request)
        if role is None:
            return RedirectResponse(url=self._login_url(request_id), status_code=302)
        requested = _scopes_from_text(record["scopes"])
        allowed = set(_scopes_for_role(role))
        if any(s not in allowed for s in requested):
            body = """<p class="error">当前登录 Token 权限不足：此客户端请求写入权限，请使用 write_token 登录。只读 Token 只能授权 loomind.read。</p>"""
            return self._page("Token 权限不足", body, 403)
        scope_items = "".join(f"<li><code>{html.escape(s)}</code></li>" for s in requested)
        body = f"""<p>MCP 客户端 <code>{html.escape(record['client_id'])}</code> 请求访问 Loomind MCP。</p>
<p>当前登录权限：<strong>{'读写' if role == 'write' else '只读'}</strong></p>
<p>将授予的权限：</p><ul>{scope_items}</ul>
<p>请求资源：<code>{html.escape(self.resource)}</code></p>
<form method="post" action="/oauth/consent">
<input type="hidden" name="request_id" value="{html.escape(request_id)}">
<input type="hidden" name="csrf" value="{html.escape(record['csrf'])}">
<button class="primary" name="decision" value="approve" type="submit">同意授权</button>
<button class="ghost" name="decision" value="deny" type="submit">拒绝</button>
</form>"""
        return self._page("授权 Loomind MCP", body)

    async def _consent_submit(self, request: Request) -> Response:
        form = await request.form()
        request_id = str(form.get("request_id") or "")
        csrf = str(form.get("csrf") or "")
        decision = str(form.get("decision") or "")
        record = self.provider.get_request(request_id) if request_id else None
        if record is None or record["used_at"] is not None or int(record["expires_at"]) < _now():
            return self._page("授权请求已失效", "<p>请回到 MCP 客户端重新发起连接。</p>", 400)
        role = self._cookie_role(request)
        if role is None:
            return RedirectResponse(url=self._login_url(request_id), status_code=302)
        requested = _scopes_from_text(record["scopes"])
        allowed = set(_scopes_for_role(role))
        if any(s not in allowed for s in requested):
            return self._page("Token 权限不足", "<p>请使用 write_token 登录后重新授权。</p>", 403)
        if not hmac.compare_digest(str(record["csrf"]), csrf):
            return self._page("请求无效", "<p>CSRF 校验失败，请重新发起连接。</p>", 400)
        consumed = self.provider.consume_request(request_id, csrf)
        if consumed is None:
            return self._page("授权请求已失效", "<p>授权请求已被处理或过期。</p>", 400)
        if decision != "approve":
            return RedirectResponse(
                url=_append_query(record["redirect_uri"], {"error": "access_denied", "state": record["state"] or None}),
                status_code=302,
            )
        code = self.provider.create_authorization_code(record, role)
        return RedirectResponse(
            url=_append_query(record["redirect_uri"], {"code": code, "state": record["state"] or None}),
            status_code=302,
        )

    def routes(self) -> List[Route]:
        issuer_url = AnyHttpUrl(self.oauth.issuer_url)
        resource_url = AnyHttpUrl(self.oauth.resource_url)
        routes = create_auth_routes(
            self.provider,
            issuer_url=issuer_url,
            client_registration_options=ClientRegistrationOptions(
                enabled=True,
                valid_scopes=list(self.oauth.scopes),
                default_scopes=list(self.oauth.scopes),
            ),
            revocation_options=RevocationOptions(enabled=True),
        )
        routes.extend(
            create_protected_resource_routes(
                resource_url=resource_url,
                authorization_servers=[issuer_url],
                scopes_supported=list(self.oauth.scopes),
                resource_name="Loomind MCP",
            )
        )
        routes.extend(
            [
                Route("/oauth/login", endpoint=self._login_page, methods=["GET"]),
                Route("/oauth/login", endpoint=self._login_submit, methods=["POST"]),
                Route("/oauth/consent", endpoint=self._consent_page, methods=["GET"]),
                Route("/oauth/consent", endpoint=self._consent_submit, methods=["POST"]),
            ]
        )
        return routes


def create_oauth_adapter(config: SiteConfig) -> LoomindOAuthAdapter:
    return LoomindOAuthAdapter(config)
