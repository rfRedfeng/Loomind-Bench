"""Authenticated delivery for the small set of workspace assets the UI needs."""
from __future__ import annotations

import re
import mimetypes
from pathlib import Path
from typing import Callable, Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import Response

from loomind_bench.config import SiteConfig
from loomind_bench.core import page_files
from loomind_bench.core.page_runtime import definitions


SAFE_STATIC_SUFFIXES = {
    ".css", ".png", ".jpg", ".jpeg", ".webp", ".avif", ".gif", ".ico",
    ".woff", ".woff2", ".ttf", ".otf",
}
MAX_ASSET_BYTES = 16 * 1024 * 1024


def _resolve_asset(root: Path, relative: str, suffixes: set[str]) -> Optional[Path]:
    """Resolve a single allowlisted asset without exposing its containing directory."""
    if not relative or "\\" in relative:
        return None
    parts = relative.split("/")
    if any(not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", part) or part in (".", "..") for part in parts):
        return None
    if Path(parts[-1]).suffix.lower() not in suffixes:
        return None
    base = root.resolve()
    try:
        candidate = base.joinpath(*parts).resolve(strict=True)
        candidate.relative_to(base)
    except (OSError, RuntimeError, ValueError):
        return None
    return candidate if candidate.is_file() else None


async def _serve_asset(request: Request, path: Path, media_type: str, headers: dict[str, str]):
    size = path.stat().st_size
    if size > MAX_ASSET_BYTES:
        raise HTTPException(status_code=413, detail="asset exceeds the 16 MiB serving limit")
    response_headers = {**headers, "Content-Length": str(size)}
    if request.method.upper() == "HEAD":
        return Response(content=b"", media_type=media_type, headers=response_headers)
    body = path.read_bytes()
    return Response(content=body, media_type=media_type, headers=response_headers)


def register_private_asset_routes(
    app: FastAPI,
    config: SiteConfig,
    page_dir: Path,
    require_read: Callable[[Request], str],
) -> None:
    """Register only the scripts, manifests and visual assets used by the UI."""
    component_dir = page_dir.parent / "components"

    @app.api_route("/custom-pages/{asset_path:path}", methods=["GET", "HEAD"], include_in_schema=False)
    async def custom_page_asset(request: Request, asset_path: str):
        require_read(request)
        if "/" in asset_path or not asset_path.endswith(".js"):
            raise HTTPException(status_code=404, detail="asset not found")
        page_id = asset_path[:-3]
        if not page_files.ID_RE.fullmatch(page_id):
            raise HTTPException(status_code=404, detail="asset not found")
        if not any(rec["id"] == page_id for rec in definitions(page_dir)):
            raise HTTPException(status_code=404, detail="asset not found")
        path = _resolve_asset(page_dir, asset_path, {".js"})
        if path is None:
            raise HTTPException(status_code=404, detail="asset not found")
        return await _serve_asset(request, path, "text/javascript", {"Cache-Control": "private, no-store"})

    @app.api_route("/custom-components/{asset_path:path}", methods=["GET", "HEAD"], include_in_schema=False)
    async def custom_component_asset(request: Request, asset_path: str):
        require_read(request)
        parts = asset_path.split("/")
        if len(parts) != 2 or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", parts[0]):
            raise HTTPException(status_code=404, detail="asset not found")
        component_id, filename = parts
        if filename not in {"component.json", "index.js"}:
            raise HTTPException(status_code=404, detail="asset not found")
        from loomind_bench.core.component_registry import ComponentRegistry
        registration = ComponentRegistry(components_dir=component_dir).get(component_id)
        if not registration or registration.get("source") != "custom":
            raise HTTPException(status_code=404, detail="asset not found")
        path = _resolve_asset(component_dir, asset_path, {".json", ".js"})
        if path is None:
            raise HTTPException(status_code=404, detail="asset not found")
        media_type = "application/json" if filename == "component.json" else "text/javascript"
        return await _serve_asset(request, path, media_type, {"Cache-Control": "private, no-store"})

    @app.api_route("/custom-static/{asset_path:path}", methods=["GET", "HEAD"], include_in_schema=False)
    async def custom_static_asset(request: Request, asset_path: str):
        require_read(request)
        root = config.resolved_extra_static_dir()
        if root is None:
            raise HTTPException(status_code=404, detail="asset not found")
        path = _resolve_asset(root, asset_path, SAFE_STATIC_SUFFIXES)
        if path is None:
            raise HTTPException(status_code=404, detail="asset not found")
        media_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        return await _serve_asset(
            request,
            path,
            media_type,
            {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
        )
