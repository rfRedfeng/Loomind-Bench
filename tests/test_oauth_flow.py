"""End-to-end OAuth adapter regression, isolated from real workspace data."""
import base64
import hashlib
import json
import os
from urllib.parse import parse_qs, urlsplit

from starlette.testclient import TestClient

from loomind_bench.config import load_config
from loomind_bench.web.server import create_app

BASE = "https://example.test"
REDIRECT = "https://client.example/cb"
WRITE = "test-write-token"
READ = "test-read-token"
USER = "test-user-token"


def _config(tmp_path):
    raw = {
        "site_title": "OAuth Test",
        "base_url": BASE,
        "host": "127.0.0.1",
        "db_path": str(tmp_path / "loomind.db"),
        "auth": {"enabled": True, "write_token": WRITE, "read_token": READ, "user_token": USER},
        "oauth": {
            "enabled": True,
            "issuer_url": BASE + "/",
            "resource_url": BASE + "/",
            "scopes": ["loomind.read", "loomind.write"],
            "db_path": str(tmp_path / "oauth.db"),
            "allowed_redirect_prefixes": ["https://client.example/"],
        },
    }
    path = tmp_path / "site.json"
    path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    return load_config(str(path))


def test_oauth_adapter_end_to_end(tmp_path):
    app = create_app(_config(tmp_path))
    proto = (app.state.mcp_info or {}).get("latest_protocol_version", "2025-06-18")

    with TestClient(app, base_url=BASE, follow_redirects=False) as c:
        prm = c.get("/.well-known/oauth-protected-resource")
        assert prm.status_code == 200
        assert prm.json()["resource"] == BASE + "/"
        meta = c.get("/.well-known/oauth-authorization-server")
        assert meta.status_code == 200
        assert "S256" in meta.json()["code_challenge_methods_supported"]

        r = c.post("/mcp", headers={"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        assert r.status_code == 401
        assert "resource_metadata=" in r.headers.get("www-authenticate", "")

        bad = c.post("/register", json={"client_name": "bad", "redirect_uris": ["https://evil.example/cb"], "grant_types": ["authorization_code"], "response_types": ["code"], "token_endpoint_auth_method": "client_secret_post"})
        assert bad.status_code == 400
        reg = c.post("/register", json={"client_name": "test", "redirect_uris": [REDIRECT], "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"], "token_endpoint_auth_method": "client_secret_post"})
        assert reg.status_code == 201
        client = reg.json()
        cid, secret = client["client_id"], client["client_secret"]

        verifier = base64.urlsafe_b64encode(os.urandom(40)).rstrip(b"=").decode()
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        params = {"response_type": "code", "client_id": cid, "redirect_uri": REDIRECT,
                  "code_challenge": challenge, "code_challenge_method": "S256",
                  "scope": "loomind.write", "state": "state-1", "resource": BASE + "/"}
        r = c.get("/authorize", params=params)
        assert r.status_code == 302
        rid = parse_qs(urlsplit(r.headers["location"]).query)["request_id"][0]
        assert c.get("/oauth/login", params={"request_id": rid}).status_code == 200
        csrf = app.state.oauth.provider.get_request(rid)["csrf"]
        r = c.post("/oauth/login", data={"request_id": rid, "csrf": csrf, "token": WRITE})
        assert r.status_code == 303 and r.headers["location"].startswith("/oauth/consent")
        assert "同意授权" in c.get("/oauth/consent", params={"request_id": rid}).text
        r = c.post("/oauth/consent", data={"request_id": rid, "csrf": csrf, "decision": "approve"})
        assert r.status_code == 302
        q = parse_qs(urlsplit(r.headers["location"]).query)
        assert q.get("state") == ["state-1"] and q.get("code")
        code = q["code"][0]

        def token(data):
            return c.post("/token", data=data)

        assert token({"grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECT,
                      "client_id": cid, "client_secret": secret, "code_verifier": "wrong"}).status_code == 400
        r = token({"grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECT,
                   "client_id": cid, "client_secret": secret, "code_verifier": verifier})
        assert r.status_code == 200
        toks = r.json()
        access, refresh = toks["access_token"], toks["refresh_token"]

        mcp_h = {"Authorization": "Bearer " + access, "Accept": "application/json, text/event-stream",
                 "Content-Type": "application/json", "MCP-Protocol-Version": proto,
                 "Mcp-Method": "tools/list", "Mcp-Name": "tools/list"}
        tl = {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {"_meta": {"io.modelcontextprotocol/protocolVersion": proto, "io.modelcontextprotocol/clientCapabilities": {}}}}
        r = c.post("/mcp", headers=mcp_h, json=tl)
        assert r.status_code == 200
        assert len(r.json().get("result", {}).get("tools", [])) == 22
        r = c.post("/mcp", headers={**mcp_h, "Authorization": "Bearer " + WRITE}, json=tl)
        assert r.status_code == 200

        r = token({"grant_type": "refresh_token", "refresh_token": refresh, "client_id": cid, "client_secret": secret})
        assert r.status_code == 200 and r.json().get("refresh_token") != refresh
        new_tokens = r.json()
        assert token({"grant_type": "refresh_token", "refresh_token": refresh, "client_id": cid, "client_secret": secret}).status_code == 400
        assert c.post("/mcp", headers=mcp_h, json=tl).status_code == 401
        assert c.post("/revoke", data={"token": new_tokens["access_token"], "client_id": cid, "client_secret": secret}).status_code == 200
