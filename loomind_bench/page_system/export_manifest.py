"""Build safe, auditable metadata for static workspace exports."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any


_FORBIDDEN_KEYS = {
    "auth", "authorization", "cookie", "password", "passwordhash", "secret",
    "usertoken", "readtoken", "writetoken", "collectortokens", "token",
    "apikey", "accesstoken", "refreshtoken", "clientsecret", "privatekey",
    "credential", "credentials",
}


def digest(value: Any) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def reject_credentials(value: Any, path: str = "$") -> None:
    """Reject credential-shaped fields before any selected page is published."""
    if isinstance(value, dict):
        for key, child in value.items():
            normalized = "".join(character for character in str(key).casefold() if character.isalnum())
            if normalized in _FORBIDDEN_KEYS:
                raise ValueError("credential-shaped field is not allowed in export: %s.%s" % (path, key))
            reject_credentials(child, "%s.%s" % (path, key))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            reject_credentials(child, "%s[%d]" % (path, index))


def inventory(root: Path) -> list[dict[str, Any]]:
    """Return hashes and sizes for every export file without exposing source paths."""
    entries = []
    for path in sorted(item for item in root.rglob("*") if item.is_file() and item.name != "export-manifest.json"):
        if path.is_symlink():
            raise ValueError("static export contains a symbolic link")
        relative = path.relative_to(root).as_posix()
        content = path.read_bytes()
        entries.append({"path": relative, "bytes": len(content), "sha256": hashlib.sha256(content).hexdigest()})
    return entries


def page_versions(
    *,
    definition: dict[str, Any],
    bindings: dict[str, Any],
    layout: dict[str, Any],
    data: Any,
    data_revision: int,
    data_source: str,
    data_as_of: str,
    source_kind: str,
    resources: list[str],
) -> dict[str, Any]:
    return {
        "source": source_kind,
        "definition_revision": str(definition.get("revision") or "1"),
        "definition_version": digest(definition)[:16],
        "binding_version": digest(bindings)[:16],
        "layout_revision": str(layout.get("revision") or "0"),
        "layout_version": digest(layout)[:16],
        "data_source": data_source,
        "data_revision": int(data_revision),
        "data_version": digest(data)[:16],
        "data_as_of": data_as_of,
        "resources": sorted(resources),
    }
