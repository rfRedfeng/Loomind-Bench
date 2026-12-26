"""Explicit covers. Only projected descriptions leave this module, never storage paths."""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
from pathlib import Path
from struct import error as StructError
from urllib.parse import quote, urlencode

from .r5_store import EVIDENCE_KINDS, MEDIA_NAME, ROLE_RANK, R5Store

VERSION = "1"
TEMPLATES = {
    "circuit": "电路", "workflow": "工作流", "piano": "钢琴", "weather": "天气",
    "eink-display": "墨水屏", "book": "阅读", "landscape": "风景", "waveform": "波形",
}
COLORS = ("amber", "teal", "blue", "rose", "violet", "green", "slate", "orange")
_FORMATS = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp"}
_EXTENSIONS = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}
_MAX_BYTES = 10 * 1024 * 1024
_COLUMNS = {"projects": "project", "ideas": "idea"}
_VERSION_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")


def enabled():
    return os.environ.get("R8_DISABLE_COVERS") != "1"


def describe(spec, known_version=None):
    """The short catalog is sent only on discovery, never in records."""
    if not enabled() or spec["id"] not in _COLUMNS:
        return
    resource = spec["id"]
    for op in ("create", "update"):
        if op in spec["operationSchemas"]:
            spec["operationSchemas"][op]["fields"].append("cover")
    schema = spec.setdefault("recordSchema", {"type": "object", "properties": {}})
    schema["properties"]["cover"] = {
        "type": ["object", "null"], "required": ["type", "version"],
        "properties": {"type": {"enum": ["template", "evidence", "asset"]}, "version": {"type": "string"}},
    }
    info = spec["cover"] = {
        "catalog_version": VERSION,
        "write": {"template": ["template", "color?"], "evidence": ["evidence_id"], "asset": ["asset_id", "version"]},
        "usage": "data.cover.type 指定类型，省略保留，null 清除。媒体须同项目。新项目仅在 create_project 提案 fields 中登记模板。",
        "asset": "loomind_work register_artifact，artifact_kind=file，PNG/JPEG/WebP，asset_id 取 artifact_id。",
        "read": {"operation": "read", "slug" if resource == "projects" else "id": "<id>", "data": {"view": "cover"}},
        "describe": {"data": {"cover_catalog_version": VERSION}},
    }
    if known_version != VERSION:
        info["catalog"] = {"templates": dict(TEMPLATES), "colors": list(COLORS), "default_color": COLORS[0]}


def _validate(value):
    if not enabled():
        raise ValueError("封面登记已关闭")
    if value is None:
        return None
    if isinstance(value, dict):
        kind = value.get("type")
        if kind == "template" and set(value) <= {"type", "template", "color"}:
            name, color = value.get("template"), value.get("color", COLORS[0])
            if isinstance(name, str) and name in TEMPLATES and color in COLORS:
                return {"type": kind, "template": name, "color": color, "version": VERSION}
        if kind == "evidence" and set(value) == {"type", "evidence_id"}:
            if isinstance(value["evidence_id"], str) and MEDIA_NAME.fullmatch(value["evidence_id"]):
                return dict(value)
        if kind == "asset" and set(value) == {"type", "asset_id", "version"}:
            aid, version = value["asset_id"], value["version"]
            if (isinstance(aid, str) and MEDIA_NAME.fullmatch(aid)
                    and isinstance(version, str) and _VERSION_RE.fullmatch(version)):
                return dict(value)
    raise ValueError("请指定有效的模板、成果 ID 或素材 ID 与版本")


def validate_proposal_cover(kind, fields):
    if "cover" not in fields:
        return None
    cover = _validate(fields["cover"])
    if kind != "create_project" or (cover and cover["type"] != "template"):
        raise ValueError("新项目提案仅支持模板封面，已有项目请通过 projects.update 登记")
    return cover


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def save_template(conn, slug, cover):
    conn.execute("INSERT INTO r8_covers(project,descriptor) VALUES(?,?)", (slug, _canonical(cover)))


def _batch(conn, sql, values):
    keys = list(set(values))
    for start in range(0, len(keys), 400):
        chunk = keys[start:start + 400]
        yield from conn.execute(sql + " IN (" + ",".join("?" for _ in chunk) + ")", chunk)


def _tables(conn):
    return {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE name IN ('r5_members','r5_evidence','r6_artifacts')")}


def _roles(conn, tables, principal, slugs):
    slugs = {slug for slug in slugs if slug}
    members = {}
    if slugs and "r5_members" in tables and principal.kind == "human":
        members = dict(conn.execute("SELECT project_slug, role FROM r5_members WHERE principal_id=?",
                                    (principal.principal_id,)))
    return {row["slug"]: R5Store.project_role(principal, row["slug"], dict(row), members.get(row["slug"]))
            for row in _batch(conn, "SELECT slug,visibility FROM projects WHERE slug", slugs)}


def _sources(conn, tables, covers):
    """Resolve the controlled R5/R6 stores in batches, including R6 pointers to R5 media."""
    assets = {}
    evidence = {}
    aliases = {}
    if "r6_artifacts" in tables:
        keys = [c["asset_id"] for c in covers if c["type"] == "asset"]
        for row in _batch(conn, "SELECT * FROM r6_artifacts WHERE revoked=0 AND status='verified' AND artifact_id", keys):
            asset = dict(row)
            if row["kind"] == "file" and row["sha256"]:
                assets[row["artifact_id"]] = asset
            elif row["kind"] == "r5_media" and row["ref_uri"].startswith("/api/v1/r5/media/"):
                aliases.setdefault(row["ref_uri"].removeprefix("/api/v1/r5/media/"), []).append(asset)
    if "r5_evidence" in tables:
        keys = [c["evidence_id"] for c in covers if c["type"] == "evidence"]
        for row in _batch(conn, "SELECT * FROM r5_evidence WHERE id", keys):
            evidence[row["id"]] = dict(row)
        names = {*aliases, *(e["image_path"] for e in evidence.values())}
        by_name = {}
        for row in _batch(conn, "SELECT * FROM r5_evidence WHERE image_path", names):
            # A filename with ambiguous ownership is never a safe controlled source.
            name = row["image_path"]
            by_name[name] = dict(row) if name not in by_name else None
        evidence = {key: ev for key, ev in evidence.items() if by_name.get(ev["image_path"])}
        for name, refs in aliases.items():
            ev = by_name.get(name)
            for art in refs:
                if ev and ev["project_slug"] == art["project_slug"]:
                    assets[art["artifact_id"]] = {**art, "media": ev}
    return {"asset": assets, "evidence": evidence}


def _resolve(db, sources, cover, project):
    """Read the verified bytes once. Never reopen a checked path to serve the response."""
    category = cover["type"]
    key = cover[category + "_id"]
    row = sources[category].get(key)
    if not row or row["project_slug"] != project:
        raise ValueError
    media = row.get("media") or row
    is_evidence = category == "evidence" or "media" in row
    if is_evidence:
        name = media["image_path"]
        directory = "r5/media"
        digest = media["file_hash"]
        if media["kind"] not in EVIDENCE_KINDS:
            raise ValueError
    else:
        name, directory, digest = row["storage_name"], "r6/artifacts", row["sha256"]
    if not MEDIA_NAME.fullmatch(name):
        raise ValueError
    mime = _EXTENSIONS.get(Path(name).suffix.lower())
    if not mime or (media["mime"] and media["mime"] != mime):
        raise ValueError
    if category == "asset" and row["version"] != cover["version"]:
        raise ValueError
    folder = Path(db.instance_dir) / directory
    path = folder / name
    if path.is_symlink() or not path.is_file() or path.stat().st_size > _MAX_BYTES:
        raise ValueError
    with path.open("rb") as stream:
        raw = stream.read(_MAX_BYTES + 1)
    if not 0 < len(raw) <= _MAX_BYTES or (media["size_bytes"] and media["size_bytes"] != len(raw)):
        raise ValueError
    sha = hashlib.sha256(raw).hexdigest()
    if digest and sha != digest:
        raise ValueError
    pin = {"type": category, category + "_id": key, "version": row["version"] or key,
           "project": project, "sha256": sha, "kind": media["kind"], "file": name}
    if "media" in row:
        pin["media_id"] = media["id"]
        pin["media_version"] = media["version"]
    return pin, row, raw, mime


def _thumbnail(raw, mime):
    from PIL import Image, ImageOps
    # Never ask a decoder for SVG, animation or unbounded pixels.
    try:
        with Image.open(io.BytesIO(raw), formats=list(_FORMATS)) as image:
            if (_FORMATS.get(image.format) != mime or min(image.size) < 32 or max(image.size) > 8192
                    or image.width * image.height > 16_777_216 or getattr(image, "n_frames", 1) != 1):
                raise ValueError
            image.verify()
        with Image.open(io.BytesIO(raw), formats=list(_FORMATS)) as image:
            image.load()
            image.thumbnail((640, 640), Image.Resampling.LANCZOS)
            thumb = ImageOps.exif_transpose(image).convert("RGBA")
            thumb.info.clear()
            out = io.BytesIO()
            thumb.save(out, format="PNG")
            return out.getvalue()
    except (Image.DecompressionBombError, OSError, SyntaxError, TypeError, OverflowError, StructError) as exc:
        raise ValueError from exc


def write_cover(db, conn, principal, resource, slug, project, value):
    """Part of the caller's BEGIN IMMEDIATE, including the parent revision and receipt."""
    from .operations import OperationFailure
    column = _COLUMNS[resource]
    try:
        cover = _validate(value)
    except ValueError as exc:
        raise OperationFailure("validation_failed", 422, errors=[{"path": "/data/cover", "message": str(exc)}]) from exc
    tables = _tables(conn)
    role = _roles(conn, tables, principal, [project]).get(project)
    if resource == "projects" and ROLE_RANK.get(role, 0) < ROLE_RANK["editor"]:
        raise OperationFailure("forbidden", 403)
    if cover is None:
        return bool(conn.execute(f"DELETE FROM r8_covers WHERE {column}=?", (slug,)).rowcount)
    thumbnail = None
    if cover["type"] != "template":
        if not role:
            raise OperationFailure("cover_unavailable", 422)
        try:
            cover, _, raw, mime = _resolve(db, _sources(conn, tables, [cover]), cover, project)
            thumbnail = _thumbnail(raw, mime)
        except (ValueError, OSError) as exc:
            raise OperationFailure("cover_unavailable", 422) from exc
    return bool(conn.execute(
        f"INSERT INTO r8_covers({column},descriptor,thumbnail) VALUES(?,?,?) "
        f"ON CONFLICT({column}) DO UPDATE SET descriptor=excluded.descriptor,thumbnail=excluded.thumbnail "
        "WHERE descriptor<>excluded.descriptor", (slug, _canonical(cover), thumbnail)).rowcount)


def _project(db, principal, resource, records, *, media_key=None, variant=""):
    if (not records or not enabled() or principal is None or resource not in _COLUMNS
            or not principal.allows("read", resource)):
        return
    column = _COLUMNS[resource]
    owner = "t.slug" if resource == "projects" else "t.project_slug"
    thumbnail = ",c.thumbnail" if variant == "thumbnail" else ""
    with db._connect() as conn:
        conn.execute("BEGIN")
        sql = (f"SELECT t.slug,t.revision,{owner} AS project,c.descriptor{thumbnail} "
               f"FROM r8_covers c JOIN {resource} t ON t.slug=c.{column} WHERE c.{column}")
        rows = {row["slug"]: row for row in _batch(conn, sql, (r["slug"] for r in records))}
        if not rows:
            return
        tables = _tables(conn)
        roles = _roles(conn, tables, principal, [row["project"] for row in rows.values()])
        selected = {}
        for slug, row in rows.items():
            cover = json.loads(row["descriptor"])
            if (resource == "projects" or cover["type"] != "template") and not roles.get(row["project"]):
                continue
            selected[slug] = cover
        sources = _sources(conn, tables, selected.values())
    verified = {}
    for record in records:
        slug = record["slug"]
        cover = selected.get(slug)
        # Replays may describe an older revision. Never attach the current cover to it.
        if not cover or record.get("revision", rows[slug]["revision"]) != rows[slug]["revision"]:
            continue
        category = cover["type"]
        if category == "template":
            record["cover"] = cover
            continue
        key = hashlib.sha256(rows[slug]["descriptor"].encode()).hexdigest()[:32]
        if cover["project"] != rows[slug]["project"] or (media_key is not None and media_key != key):
            continue
        # Repeated references share verification within a request, never across principals or requests.
        if key not in verified:
            try:
                pin, source, raw, mime = _resolve(db, sources, cover, rows[slug]["project"])
                verified[key] = source if pin == cover else None
                if variant and pin == cover:
                    return (rows[slug]["thumbnail"], "image/png") if variant == "thumbnail" else (raw, mime)
            except (OSError, ValueError):
                verified[key] = None
        source = verified[key]
        if source is None:
            continue

        def url(part):
            return f"/api/v1/r8/covers/{resource}/{key}/{part}?" + urlencode({"id": slug})

        media = source.get("media") or source
        ev = category == "evidence" or "media" in source
        acceptance = media["acceptance"] if ev else ""
        status = {"accepted": "已验收", "revise": "继续调整"}.get(acceptance, {
            "actual": "待复核", "design": "设计稿", "target": "目标稿", "file": "已登记",
        }[cover["kind"]])
        record["cover"] = {
            "type": category, category + "_id": cover[category + "_id"], "version": cover["version"],
            "kind": cover["kind"], "label": media["label"], "status": status, "acceptance": acceptance,
            "thumbnail_url": url("thumbnail"), "url": url("image"),
            "source_url": ("/projects/" + quote(cover["project"], safe="") + "?" +
                           urlencode({"evidence": media["id"]}) + "#evidence") if ev else url("source"),
        }


def attach_covers(db, principal, resource: str, records: list[dict]) -> None:
    """Attach an authorized projection to a list in place. No source details on denial."""
    for record in records:
        record["cover"] = None
    _project(db, principal, resource, records)


def cover_media(db, principal, resource, slug, key, variant):
    if variant in {"thumbnail", "image", "source"}:
        return _project(db, principal, resource, [{"slug": slug}], media_key=key, variant=variant)


def project_result(db, principal, resource, result):
    data = result.get("data")
    if not enabled() or not isinstance(data, dict):
        return result
    if "records" in data:
        attach_covers(db, principal, resource, data["records"])
    elif "slug" in data:
        record = dict(data)
        attach_covers(db, principal, resource, [record])
        return {**result, "data": record}
    return result


def compact_read(db, principal, resource, request):
    from .operations import OperationFailure
    slug = request.get("slug") or request.get("id")
    if not enabled() or not isinstance(slug, str) or not slug or resource not in _COLUMNS:
        raise OperationFailure("validation_failed", 422)
    with db._connect() as conn:
        row = conn.execute(f"SELECT slug,revision FROM {resource} WHERE slug=?", (slug,)).fetchone()
        if resource == "projects" and not _roles(conn, _tables(conn), principal, [slug]).get(slug):
            raise OperationFailure("record_not_found", 404)
        if not row:
            raise OperationFailure("record_not_found", 404)
    return project_result(db, principal, resource, {
        "ok": True, "resource": resource, "id": slug, "revision": row["revision"], "data": dict(row),
    })
