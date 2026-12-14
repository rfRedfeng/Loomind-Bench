"""Replaceable embedding client using a configured OpenAI-compatible endpoint."""
from __future__ import annotations

import json
import math
import os
import struct
from http.client import HTTPException
from urllib.error import URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


class SemanticUnavailable(Exception):
    pass


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Embeddings:
    def __init__(self, config):
        self.config = config

    def embed(self, texts: list[str]) -> list[bytes]:
        cfg = self.config
        token = os.environ.get(cfg.token_env) if cfg.token_env else None
        if cfg.token_env and not token:
            raise SemanticUnavailable("embedding_credential_missing")
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        request = Request(cfg.endpoint, method="POST", headers=headers, data=json.dumps(
            {"input": texts, "model": cfg.model}, ensure_ascii=False).encode())
        try:
            # Keep the configured destination fixed. Do not inherit proxies, follow
            # redirects or try another service when a request fails.
            with build_opener(ProxyHandler({}), _NoRedirect()).open(request, timeout=cfg.timeout_seconds) as response:
                size = 8 * 1024 * 1024
                payload = response.read(size + 1)
            if len(payload) > size:
                raise ValueError("oversized embedding response")
            reply = json.loads(payload)
            data = reply["data"]
            if reply.get("model") is not None and reply["model"] != cfg.model:
                raise ValueError("embedding model mismatch")
            if not isinstance(data, list) or len(data) != len(texts):
                raise ValueError("invalid embedding response batch")
            vectors = {}
            for row in data:
                index = row["index"]
                if type(index) is not int or index in vectors or not 0 <= index < len(texts):
                    raise ValueError("invalid embedding index")
                values = row["embedding"]
                if not isinstance(values, list) or len(values) != cfg.dimensions:
                    raise ValueError("wrong embedding dimension")
                if any(type(value) not in (float, int) or not math.isfinite(value) for value in values):
                    raise ValueError("invalid embedding value")
                norm = math.hypot(*values)
                if not norm or not math.isfinite(norm):
                    raise ValueError("zero or invalid embedding")
                vectors[index] = struct.pack(f"<{cfg.dimensions}f", *(value / norm for value in values))
            return [vectors[index] for index in range(len(texts))]
        except (URLError, OSError, HTTPException) as exc:
            raise SemanticUnavailable("embedding_unreachable") from exc
        except (ValueError, TypeError, KeyError, OverflowError, struct.error) as exc:
            raise SemanticUnavailable("embedding_invalid_response") from exc
