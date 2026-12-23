"""File-first transactional Core dataset engine (zero SQLite dependency).

Supported local filesystems:
    POSIX local filesystems (Linux, macOS, WSL) that provide ``fcntl.flock``
    advisory locks, atomic ``os.replace`` within a directory, and ``os.fsync``
    for files and parent directories. Network filesystems without reliable
    ``flock`` or atomic rename semantics are not supported.

Storage layout per dataset (``<datasets_root>/<dataset_id>/``):
    schema.json      Dataset contract (fields, types, semantic roles, operations)
    records.json     Structured records, monotonic ``seq``, and ``dataset_revision``
    receipts.json    Per-principal idempotency ledger (30-day TTL, pruned on write)
    .lock            Directory-scoped ``fcntl.flock`` lock file
    .backup/         Pre-commit snapshot + ``OK`` marker for crash recovery
    .txn             Active commit marker containing target file SHA-256 digests
"""
from __future__ import annotations

import contextlib
from datetime import date, datetime, timezone
import fcntl
import hashlib
import json
import math
import os
import re
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Union

from loomind_bench.core.identity import Principal

RESOURCE_PREFIX = "dataset."
DATASET_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{0,39}$")
RECORD_ID_RE = re.compile(r"^(?:rec|ent)-[0-9]{4,}$")
FIELD_ID_RE = re.compile(r"^[a-z][a-z0-9_]{0,39}$")

READ_OPERATIONS = frozenset({"describe", "read", "aggregate", "relations"})
WRITE_OPERATIONS = frozenset({"create", "update", "delete", "sync"})
ALL_OPERATIONS = READ_OPERATIONS | WRITE_OPERATIONS

SUPPORTED_STORAGE_KINDS = frozenset({"records", "documents", "append_log"})
FIELD_TYPES = frozenset({"text", "boolean", "number", "markdown", "datetime", "date", "enum", "tags", "ref"})
FIELD_ROLES = frozenset({"title", "completed", "status", "body", "timestamp", "parent_ref"})
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

RECEIPT_TTL_SECONDS = 30 * 24 * 60 * 60
MANAGED_FILES = ("schema.json", "records.json", "entries.jsonl", "receipts.json")
LOCK_NAME = ".lock"
BACKUP_DIR = ".backup"
TXN_NAME = ".txn"


class DatasetError(Exception):
    """Domain error with machine-readable reason, HTTP status, and details."""

    def __init__(self, reason: str, status: int, **details: Any):
        self.reason = reason
        self.status = status
        self.details = details
        super().__init__(details.get("message") or reason)


def is_dataset_resource(resource_id: str) -> bool:
    return isinstance(resource_id, str) and resource_id.startswith(RESOURCE_PREFIX)


def parse_dataset_id(resource_id: str) -> str:
    if not is_dataset_resource(resource_id):
        raise DatasetError("invalid_dataset_id", 422, resource=resource_id)
    dataset_id = resource_id[len(RESOURCE_PREFIX):]
    validate_dataset_id(dataset_id)
    return dataset_id


def validate_dataset_id(dataset_id: str) -> str:
    if not isinstance(dataset_id, str) or not DATASET_ID_RE.fullmatch(dataset_id):
        raise DatasetError(
            "invalid_dataset_id",
            422,
            dataset_id=dataset_id,
            message="数据集 ID 必须以小写字母开头，只包含小写字母、数字、_ 或 -，长度不超过 40",
        )
    return dataset_id


def can_create_dataset(principal: Principal) -> bool:
    """Only write-capable workspace/admin/creator principals may create datasets."""
    return "write" in principal.permissions and (
        "*" in principal.resource_grants or "datasets:create" in principal.resource_grants
    )


def _iso_now(ts: Optional[float] = None) -> str:
    dt = datetime.fromtimestamp(time.time() if ts is None else ts, tz=timezone.utc)
    return dt.isoformat().replace("+00:00", "Z")


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _utf8_bytes(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def _extract_markdown_headings(text: str) -> List[Dict[str, Any]]:
    headings: List[Dict[str, Any]] = []
    if not text:
        return headings
    offset = 0
    in_fence = False
    for line in text.splitlines(keepends=True):
        stripped = line.lstrip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_fence = not in_fence
        elif not in_fence:
            m = re.match(r"^(#{1,6})\s+(.+?)\s*#*\s*$", line.rstrip("\r\n"))
            if m:
                headings.append({
                    "index": len(headings),
                    "level": len(m.group(1)),
                    "title": m.group(2).strip(),
                    "start_offset": offset,
                    "end_offset": offset + len(line),
                })
        offset += len(line)
    return headings


def _extract_markdown_section(text: str, section: Union[str, int]) -> Optional[Dict[str, Any]]:
    headings = _extract_markdown_headings(text)
    if not headings:
        return None
    target: Optional[Dict[str, Any]] = None
    if isinstance(section, int) or (isinstance(section, str) and section.strip().isdigit()):
        idx = int(section)
        if 0 <= idx < len(headings):
            target = headings[idx]
    else:
        needle = str(section).strip().casefold()
        if needle:
            target = next((h for h in headings if h["title"].casefold() == needle), None)
            if target is None:
                target = next((h for h in headings if needle in h["title"].casefold()), None)
    if target is None:
        return None
    start = target["start_offset"]
    end = len(text)
    for h in headings[target["index"] + 1:]:
        if h["level"] <= target["level"]:
            end = h["start_offset"]
            break
    return {
        "index": target["index"],
        "level": target["level"],
        "heading": target["title"],
        "content": text[start:end].rstrip(),
        "start_offset": start,
        "end_offset": end,
    }


def _build_bounded_snippet(
    text: str,
    query: Optional[str],
    max_chars: int,
    headings: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    if not text:
        return {"text": "", "matched": False, "offset": 0, "length": 0, "heading": None, "truncated": False}
    hlist = headings if headings is not None else []
    q = (query or "").strip()
    if q:
        pos = text.casefold().find(q.casefold())
        if pos >= 0:
            half = max(0, (max_chars - len(q)) // 2)
            start = max(0, pos - half)
            end = min(len(text), start + max_chars)
            if end - start < max_chars and start > 0:
                start = max(0, end - max_chars)
            chunk = text[start:end]
            active_heading = None
            for h in hlist:
                if h["start_offset"] <= pos:
                    active_heading = h["title"]
                else:
                    break
            return {
                "text": chunk,
                "matched": True,
                "offset": start,
                "length": len(chunk),
                "heading": active_heading,
                "truncated": len(text) > len(chunk),
            }
    chunk = text[:max_chars]
    return {
        "text": chunk,
        "matched": False,
        "offset": 0,
        "length": len(chunk),
        "heading": hlist[0]["title"] if hlist else None,
        "truncated": len(text) > len(chunk),
    }


def _title_field_id(schema: Dict[str, Any]) -> Optional[str]:
    fields = [f for f in schema.get("fields", []) if not f.get("archived")]
    by_role = [f["id"] for f in fields if f.get("role") == "title"]
    if len(by_role) == 1:
        return by_role[0]
    by_type = [f["id"] for f in fields if f.get("type") == "text"]
    if len(by_type) == 1:
        return by_type[0]
    return None


def _compact_dataset_record(
    resource: str,
    schema: Dict[str, Any],
    record: Dict[str, Any],
    *,
    body_text: Optional[str] = None,
    query: Optional[str] = None,
    snippet_chars: int = 180,
    selected_fields: Optional[List[str]] = None,
) -> Dict[str, Any]:
    raw_fields = dict(record.get("fields") or {})
    title_fid = _title_field_id(schema)
    title = raw_fields.get(title_fid) if title_fid else None

    body_fid: Optional[str] = None
    if schema.get("storage_kind") == "documents":
        body_fid = _body_field_id(schema)
    else:
        md = [f["id"] for f in schema.get("fields", []) if f.get("type") == "markdown" or f.get("role") == "body"]
        if len(md) == 1:
            body_fid = md[0]

    if body_text is None and body_fid and isinstance(raw_fields.get(body_fid), str):
        body_text = raw_fields[body_fid]

    allow_set = set(selected_fields) if selected_fields is not None else None
    compact_fields: Dict[str, Any] = {}
    for k, v in raw_fields.items():
        if k == body_fid:
            continue
        if allow_set is not None and k not in allow_set:
            continue
        if isinstance(v, str) and len(v) > snippet_chars:
            compact_fields[k] = v[:snippet_chars]
        else:
            compact_fields[k] = v

    headings: List[Dict[str, Any]] = []
    body_length = 0
    if body_text is not None:
        headings = _extract_markdown_headings(body_text)
        snip = _build_bounded_snippet(body_text, query, snippet_chars, headings)
        body_length = len(body_text)
    else:
        fallback_parts = [str(v) for k, v in raw_fields.items() if isinstance(v, str) and v.strip()]
        joined = " | ".join(fallback_parts)
        snip = _build_bounded_snippet(joined, query, snippet_chars, [])
        body_length = len(joined)

    source: Dict[str, Any] = {
        "resource": resource,
        "id": record["id"],
        "revision": int(record.get("revision") or 1),
    }
    if record.get("body_file"):
        source["body_file"] = record["body_file"]

    return {
        "id": record["id"],
        "title": title,
        "revision": int(record.get("revision") or 1),
        "created_at": record.get("created_at"),
        "updated_at": record.get("updated_at"),
        "source": source,
        "fields": compact_fields,
        "snippet": snip["text"],
        "snippet_match": snip["matched"],
        "snippet_offset": snip["offset"],
        "snippet_heading": snip["heading"],
        "headings": [{"index": h["index"], "level": h["level"], "title": h["title"]} for h in headings[:20]],
        "body_length": body_length,
        "truncated": bool(snip["truncated"] or body_length > snippet_chars),
    }


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _fsync_dir(directory: Path) -> None:
    fd = os.open(str(directory), os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
        _fsync_dir(path.parent)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _reject_symlinks(path: Path, root: Path) -> None:
    if root.is_symlink():
        raise DatasetError("path_escape", 403, path=str(root), message="禁止使用符号链接作为数据集根目录")
    cur = path
    root_abs = os.path.abspath(str(root))
    while True:
        if cur.is_symlink():
            raise DatasetError("path_escape", 403, path=str(cur), message="禁止数据集目录或文件使用符号链接")
        if os.path.abspath(str(cur)) == root_abs or cur == cur.parent:
            break
        cur = cur.parent


def _safe_dataset_dir(root: Path, dataset_id: str) -> Path:
    validate_dataset_id(dataset_id)
    ds_dir = root / dataset_id
    _reject_symlinks(ds_dir, root)
    root_resolved = root.resolve()
    ds_resolved = ds_dir.resolve()
    if not ds_resolved.is_relative_to(root_resolved):
        raise DatasetError("path_escape", 403, dataset_id=dataset_id)
    for name in (*MANAGED_FILES, LOCK_NAME, TXN_NAME, BACKUP_DIR):
        candidate = ds_dir / name
        if candidate.is_symlink():
            raise DatasetError("path_escape", 403, path=str(candidate))
    return ds_dir


def _read_json_file(path: Path, resource: str) -> Dict[str, Any]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise DatasetError("resource_corrupt", 500, resource=resource, message=str(exc)) from exc
    if not isinstance(raw, dict):
        raise DatasetError("resource_corrupt", 500, resource=resource, message="顶层必须是 JSON 对象")
    return raw


def _validate_schema_definition(raw: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        raise DatasetError("validation_failed", 422, message="schema 必须是对象")
    dataset_id = validate_dataset_id(str(raw.get("id") or ""))
    label = raw.get("label")
    if not isinstance(label, str) or not label.strip():
        raise DatasetError("validation_failed", 422, message="label 必须是非空字符串")
    storage_kind = raw.get("storage_kind", "records")
    if storage_kind not in SUPPORTED_STORAGE_KINDS:
        raise DatasetError(
            "validation_failed",
            422,
            storage_kind=storage_kind,
            message=f"暂不支持的 storage_kind: {storage_kind}",
        )
    raw_fields = raw.get("fields")
    if not isinstance(raw_fields, list) or not raw_fields:
        raise DatasetError("validation_failed", 422, message="fields 必须是非空数组")

    seen_ids: set[str] = set()
    fields: List[Dict[str, Any]] = []
    for item in raw_fields:
        if not isinstance(item, dict):
            raise DatasetError("validation_failed", 422, message="field 定义必须是对象")
        fid = item.get("id")
        if not isinstance(fid, str) or not FIELD_ID_RE.fullmatch(fid):
            raise DatasetError("validation_failed", 422, field=fid, message=f"无效字段 ID: {fid!r}")
        if fid in seen_ids:
            raise DatasetError("validation_failed", 422, field=fid, message=f"字段 ID 重复: {fid}")
        seen_ids.add(fid)

        ftype = item.get("type")
        if ftype not in FIELD_TYPES:
            raise DatasetError("validation_failed", 422, field=fid, message=f"无效字段类型: {ftype!r}")

        normalized: Dict[str, Any] = {"id": fid, "type": ftype}
        if "label" in item and item["label"] is not None:
            if not isinstance(item["label"], str) or not item["label"].strip():
                raise DatasetError("validation_failed", 422, field=fid, message="field.label 必须是非空字符串")
            normalized["label"] = item["label"].strip()
        if "archived" in item and item["archived"] is not None:
            if type(item["archived"]) is not bool:
                raise DatasetError("validation_failed", 422, field=fid, message="archived 必须是布尔值")
            if item["archived"]:
                normalized["archived"] = True
        if "role" in item and item["role"] is not None:
            if item["role"] not in FIELD_ROLES:
                raise DatasetError("validation_failed", 422, field=fid, message=f"无效字段角色: {item['role']!r}")
            normalized["role"] = item["role"]
        if "required" in item:
            if type(item["required"]) is not bool:
                raise DatasetError("validation_failed", 422, field=fid, message="required 必须是布尔值")
            normalized["required"] = item["required"]
        if "unit" in item and item["unit"] is not None:
            if not isinstance(item["unit"], str) or not item["unit"].strip() or len(item["unit"].strip()) > 24:
                raise DatasetError("validation_failed", 422, field=fid, message="unit 必须是 1–24 字符的非空字符串")
            normalized["unit"] = item["unit"].strip()
        if "maxLength" in item and item["maxLength"] is not None:
            if type(item["maxLength"]) is not int or item["maxLength"] < 1:
                raise DatasetError("validation_failed", 422, field=fid, message="maxLength 必须是正整数")
            normalized["maxLength"] = item["maxLength"]
        if "options" in item and item["options"] is not None:
            raw_opts = item["options"]
            if not isinstance(raw_opts, list) or any(not isinstance(o, str) or not o.strip() for o in raw_opts):
                raise DatasetError("validation_failed", 422, field=fid, message="options 必须是非空字符串数组")
            dedup_opts = list(dict.fromkeys(o.strip() for o in raw_opts))
            if len(dedup_opts) != len(raw_opts):
                raise DatasetError("validation_failed", 422, field=fid, message="options 不允许重复")
            normalized["options"] = dedup_opts
        if ftype == "enum" and not normalized.get("options"):
            raise DatasetError("validation_failed", 422, field=fid, message="enum 字段必须声明非空 options")
        if "ref_target" in item and item["ref_target"] is not None:
            normalized["ref_target"] = str(item["ref_target"])
        if "default" in item:
            normalized["default"] = _validate_field_value(normalized, item["default"])
        fields.append(normalized)

    protected = {f["id"] for f in fields if f.get("role") == "parent_ref"}
    if storage_kind == "documents":
        protected.update(f["id"] for f in fields if f.get("role") == "body" or f["type"] == "markdown")
    for field in fields:
        if field["id"] in protected and field.get("archived"):
            raise DatasetError("protected_field", 422, field=field["id"], message="正文及父引用字段不可归档")

    default_ops = ["describe", "read", "aggregate", "create", "update", "delete"]
    if storage_kind == "records":
        default_ops.append("sync")
    allowed_ops = raw.get("allowed_operations", default_ops)
    if not isinstance(allowed_ops, list) or any(op not in ALL_OPERATIONS for op in allowed_ops):
        raise DatasetError("validation_failed", 422, message="allowed_operations 包含未知操作")
    if "sync" in allowed_ops and storage_kind != "records":
        raise DatasetError("validation_failed", 422, field="allowed_operations", message="sync 仅支持 records 形态数据集")
    if "sync" in allowed_ops and "create" not in allowed_ops and "update" not in allowed_ops:
        raise DatasetError("validation_failed", 422, field="allowed_operations", message="sync 需要同时允许 create 或 update")

    if storage_kind == "documents":
        body_fields = [f for f in fields if f.get("role") == "body"] or [f for f in fields if f["type"] == "markdown"]
        if len(body_fields) != 1:
            raise DatasetError(
                "validation_failed",
                422,
                storage_kind=storage_kind,
                message="documents 形态必须明确声明唯一一个正文 markdown 字段",
            )

    normalized = {
        "id": dataset_id,
        "label": label.strip(),
        "version": int(raw.get("version") or 1),
        "storage_kind": storage_kind,
        "fields": fields,
        "allowed_operations": list(dict.fromkeys(allowed_ops)),
    }
    if raw.get("project_slug") is not None:
        project_slug = raw["project_slug"]
        if not isinstance(project_slug, str) or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", project_slug):
            raise DatasetError("validation_failed", 422, field="project_slug", message="无效的项目归属 slug")
        normalized["project_slug"] = project_slug
    return normalized


def _body_field_id(schema: Dict[str, Any]) -> str:
    by_role = [f["id"] for f in schema["fields"] if f.get("role") == "body"]
    if len(by_role) == 1:
        return by_role[0]
    by_type = [f["id"] for f in schema["fields"] if f["type"] == "markdown"]
    if len(by_type) == 1:
        return by_type[0]
    raise DatasetError("resource_corrupt", 500, message="documents 缺少唯一正文字段")


def _validate_field_value(field_def: Dict[str, Any], value: Any) -> Any:
    fid = field_def["id"]
    ftype = field_def["type"]
    if value is None:
        if field_def.get("required"):
            raise DatasetError("validation_failed", 422, field=fid, message=f"字段 {fid} 不能为空")
        return None
    if ftype == "date":
        if not isinstance(value, str) or not DATE_RE.fullmatch(value):
            raise DatasetError("validation_failed", 422, field=fid, message=f"字段 {fid} 必须是 YYYY-MM-DD 日期")
        try:
            date.fromisoformat(value)
        except ValueError as exc:
            raise DatasetError("validation_failed", 422, field=fid, message=f"字段 {fid} 不是有效日期: {value!r}") from exc
        return value
    if ftype == "enum":
        if not isinstance(value, str) or value not in (field_def.get("options") or []):
            raise DatasetError(
                "validation_failed",
                422,
                field=fid,
                options=field_def.get("options") or [],
                message=f"字段 {fid} 必须是预设选项之一: {field_def.get('options') or []}",
            )
        return value
    if ftype == "tags":
        if not isinstance(value, list) or any(not isinstance(t, str) for t in value):
            raise DatasetError("validation_failed", 422, field=fid, message=f"字段 {fid} 必须是字符串数组")
        cleaned = list(dict.fromkeys(t.strip() for t in value if t.strip()))
        if field_def.get("required") and not cleaned:
            raise DatasetError("validation_failed", 422, field=fid, message=f"字段 {fid} 不能为空")
        return cleaned
    if ftype in ("text", "markdown", "datetime", "ref"):
        if not isinstance(value, str):
            raise DatasetError("validation_failed", 422, field=fid, message=f"字段 {fid} 必须是字符串")
        if field_def.get("required") and not value.strip():
            raise DatasetError("validation_failed", 422, field=fid, message=f"字段 {fid} 不能为空")
        max_len = field_def.get("maxLength")
        if max_len is not None and len(value) > max_len:
            raise DatasetError("validation_failed", 422, field=fid, message=f"字段 {fid} 长度超过 {max_len}")
        return value
    if ftype == "boolean":
        if type(value) is not bool:
            raise DatasetError("validation_failed", 422, field=fid, message=f"字段 {fid} 必须是布尔值")
        return value
    if ftype == "number":
        if type(value) is bool or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise DatasetError("validation_failed", 422, field=fid, message=f"字段 {fid} 必须是有限数字")
        return value
    raise DatasetError("validation_failed", 422, field=fid, message=f"不支持的字段类型: {ftype}")


def _validate_record_fields(schema: Dict[str, Any], payload: Any, *, partial: bool) -> Dict[str, Any]:
    if not isinstance(payload, dict):
        raise DatasetError("validation_failed", 422, message="data 必须是对象")
    by_id = {f["id"]: f for f in schema["fields"]}
    unknown = sorted(k for k in payload if k not in by_id)
    if unknown:
        raise DatasetError("validation_failed", 422, errors=[{"path": f"/data/{k}", "message": "unknown field"} for k in unknown])
    if partial and not payload:
        raise DatasetError("validation_failed", 422, message="update 的 data 不能为空对象")

    out: Dict[str, Any] = {}
    for fid, fdef in by_id.items():
        if fid in payload:
            out[fid] = _validate_field_value(fdef, payload[fid])
        elif not partial and not fdef.get("archived"):
            if "default" in fdef:
                out[fid] = fdef["default"]
            elif fdef.get("required"):
                raise DatasetError("validation_failed", 422, field=fid, message=f"缺少必填字段 {fid}")
    return out


class DatasetStore:
    """File-first dataset storage engine with flock + backup/.txn crash recovery."""

    def __init__(self, datasets_dir: Path):
        self.datasets_dir = Path(datasets_dir)

    def _ensure_root(self) -> None:
        if self.datasets_dir.is_symlink():
            raise DatasetError("path_escape", 403, path=str(self.datasets_dir))
        self.datasets_dir.mkdir(parents=True, exist_ok=True)

    @contextlib.contextmanager
    def _locked(self, ds_dir: Path, *, exclusive: bool) -> Iterator[None]:
        ds_dir.mkdir(parents=True, exist_ok=True)
        lock_path = ds_dir / LOCK_NAME
        if lock_path.is_symlink():
            raise DatasetError("path_escape", 403, path=str(lock_path))
        mode = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
        with lock_path.open("a+", encoding="utf-8") as fh:
            fcntl.flock(fh, mode)
            try:
                if exclusive:
                    self._recover_locked(ds_dir)
                elif (ds_dir / TXN_NAME).exists():
                    # Upgrade to exclusive lock so readers never observe a half-commit.
                    fcntl.flock(fh, fcntl.LOCK_UN)
                    fcntl.flock(fh, fcntl.LOCK_EX)
                    try:
                        self._recover_locked(ds_dir)
                    finally:
                        fcntl.flock(fh, fcntl.LOCK_UN)
                    fcntl.flock(fh, fcntl.LOCK_SH)
                yield
            finally:
                fcntl.flock(fh, fcntl.LOCK_UN)

    def _backup_locked(self, ds_dir: Path, doc_files: Optional[List[str]] = None) -> None:
        bdir = ds_dir / BACKUP_DIR
        bdir.mkdir(parents=True, exist_ok=True)
        ok_marker = bdir / "OK"
        ok_marker.unlink(missing_ok=True)
        for name in MANAGED_FILES:
            src = ds_dir / name
            dst = bdir / name
            if src.exists():
                _atomic_write(dst, src.read_text(encoding="utf-8"))
            else:
                dst.unlink(missing_ok=True)
        docs_bak_dir = bdir / "docs"
        if docs_bak_dir.exists():
            for old in list(docs_bak_dir.iterdir()):
                old.unlink(missing_ok=True)
        doc_meta: Dict[str, bool] = {}
        for rel in doc_files or []:
            src = ds_dir / rel
            if src.is_symlink():
                raise DatasetError("path_escape", 403, path=str(src))
            doc_meta[rel] = src.exists()
            if src.exists():
                dst = docs_bak_dir / src.name
                _atomic_write(dst, src.read_text(encoding="utf-8"))
        _atomic_write(bdir / "docs.meta.json", json.dumps(doc_meta, ensure_ascii=False) + "\n")
        _atomic_write(ok_marker, "1\n")

    def _recover_locked(self, ds_dir: Path) -> Optional[Dict[str, Any]]:
        txn_path = ds_dir / TXN_NAME
        if not txn_path.exists():
            return None
        bdir = ds_dir / BACKUP_DIR
        if not (bdir / "OK").is_file():
            raise DatasetError(
                "recovery_failed",
                500,
                dataset=ds_dir.name,
                message="检测到未完成事务 .txn，但备份标记 .backup/OK 缺失，拒绝返回不一致状态",
            )
        restored: List[str] = []
        for name in MANAGED_FILES:
            bak = bdir / name
            dst = ds_dir / name
            if bak.exists():
                _atomic_write(dst, bak.read_text(encoding="utf-8"))
                restored.append(name)
            elif dst.exists():
                dst.unlink()
                restored.append(f"{name}(deleted)")
        meta_path = bdir / "docs.meta.json"
        if meta_path.is_file():
            try:
                doc_meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                doc_meta = {}
            for rel, existed in doc_meta.items():
                dst = ds_dir / rel
                bak = bdir / "docs" / Path(rel).name
                if existed and bak.is_file():
                    _atomic_write(dst, bak.read_text(encoding="utf-8"))
                    restored.append(rel)
                elif not existed and dst.exists():
                    dst.unlink()
                    restored.append(f"{rel}(deleted)")
        _fsync_dir(ds_dir)
        txn_path.unlink(missing_ok=True)
        _fsync_dir(ds_dir)
        return {"recovered": True, "restored": restored}

    def _commit_files_locked(
        self,
        ds_dir: Path,
        updates: Dict[str, Optional[str]],
        *,
        doc_updates: Optional[Dict[str, Optional[str]]] = None,
        fault_hook: Optional[Callable[[str], None]] = None,
    ) -> None:
        doc_keys = list((doc_updates or {}).keys())
        self._backup_locked(ds_dir, doc_files=doc_keys)
        if fault_hook:
            fault_hook("after_backup")

        txn_path = ds_dir / TXN_NAME
        all_targets = {**updates, **(doc_updates or {})}
        marker = {
            "dataset": ds_dir.name,
            "targets": {name: _sha256_text(text) if text is not None else None for name, text in all_targets.items()},
        }
        _atomic_write(txn_path, json.dumps(marker, ensure_ascii=False, indent=2) + "\n")
        if fault_hook:
            fault_hook("after_txn_marker")

        ordered_names = [n for n in ("schema.json", "records.json", "entries.jsonl", "receipts.json") if n in updates]
        try:
            for rel, text in (doc_updates or {}).items():
                target = ds_dir / rel
                if target.is_symlink() or (ds_dir / "docs").is_symlink():
                    raise DatasetError("path_escape", 403, path=str(target))
                if text is None:
                    target.unlink(missing_ok=True)
                else:
                    _atomic_write(target, text)
            for idx, name in enumerate(ordered_names):
                text = updates[name]
                target = ds_dir / name
                if text is None:
                    target.unlink(missing_ok=True)
                else:
                    _atomic_write(target, text)
                if fault_hook:
                    if idx == 0:
                        fault_hook("after_first_file")
                    if name == "receipts.json":
                        fault_hook("after_receipt")
            if fault_hook:
                fault_hook("before_txn_unlink")
        except Exception as exc:
            self._recover_locked(ds_dir)
            raise DatasetError("io_failed", 500, dataset=ds_dir.name, message=f"写入失败并已回滚：{exc}") from exc

        txn_path.unlink(missing_ok=True)
        _fsync_dir(ds_dir)

    def _existing_dir(self, dataset_id: str) -> Path:
        self._ensure_root()
        ds_dir = _safe_dataset_dir(self.datasets_dir, dataset_id)
        if not (ds_dir / "schema.json").exists():
            raise DatasetError("dataset_not_found", 404, resource=RESOURCE_PREFIX + dataset_id)
        return ds_dir

    def create_dataset(
        self,
        raw_schema: Dict[str, Any],
        *,
        fault_hook: Optional[Callable[[str], None]] = None,
    ) -> Dict[str, Any]:
        schema = _validate_schema_definition(raw_schema)
        dataset_id = schema["id"]
        self._ensure_root()
        ds_dir = _safe_dataset_dir(self.datasets_dir, dataset_id)
        with self._locked(ds_dir, exclusive=True):
            if (ds_dir / "schema.json").exists():
                raise DatasetError("dataset_exists", 409, dataset_id=dataset_id)
            initial_records = {"schema_version": 1, "seq": 0, "dataset_revision": 0, "records": []}
            initial_receipts = {"schema_version": 1, "receipts": {}}
            updates: Dict[str, Optional[str]] = {
                "schema.json": json.dumps(schema, ensure_ascii=False, indent=2) + "\n",
                "records.json": json.dumps(initial_records, ensure_ascii=False, indent=2) + "\n",
                "receipts.json": json.dumps(initial_receipts, ensure_ascii=False, indent=2) + "\n",
            }
            if schema["storage_kind"] == "append_log":
                updates["entries.jsonl"] = ""
            self._commit_files_locked(ds_dir, updates, fault_hook=fault_hook)
        return self.describe(dataset_id)

    def list_datasets(self) -> List[Dict[str, Any]]:
        if not self.datasets_dir.exists() or self.datasets_dir.is_symlink():
            return []
        out: List[Dict[str, Any]] = []
        for entry in sorted(self.datasets_dir.iterdir()):
            if entry.name.startswith(".") or not entry.is_dir() or entry.is_symlink():
                continue
            if not (entry / "schema.json").is_file() or not DATASET_ID_RE.fullmatch(entry.name):
                continue
            out.append(self.describe(entry.name))
        return out

    def describe(self, dataset_id: str) -> Dict[str, Any]:
        ds_dir = self._existing_dir(dataset_id)
        resource = RESOURCE_PREFIX + dataset_id
        with self._locked(ds_dir, exclusive=False):
            schema = _validate_schema_definition(_read_json_file(ds_dir / "schema.json", resource))
        description = {
            "id": resource,
            "dataset_id": dataset_id,
            "label": schema["label"],
            "description": schema["label"],
            "storage": f"file:{schema['storage_kind']}",
            "storage_kind": schema["storage_kind"],
            "version": schema["version"],
            "fields": schema["fields"],
            "operations": [op for op in schema["allowed_operations"]
                           if schema["storage_kind"] != "append_log" or op not in ("update", "delete")],
        }
        if schema.get("project_slug"):
            description["project_slug"] = schema["project_slug"]
        return description

    @staticmethod
    def _match_filter_value(actual: Any, expected: Any) -> bool:
        if isinstance(expected, dict):
            for op, target in expected.items():
                if op == "eq":
                    if isinstance(actual, list):
                        if target not in actual:
                            return False
                    elif actual != target:
                        return False
                elif op == "ne":
                    if isinstance(actual, list):
                        if target in actual:
                            return False
                    elif actual == target:
                        return False
                elif op == "in":
                    if not isinstance(target, list):
                        return False
                    if isinstance(actual, list):
                        if not any(v in target for v in actual):
                            return False
                    elif actual not in target:
                        return False
                elif op == "contains":
                    needle = str(target).casefold()
                    if isinstance(actual, list):
                        if not any(needle in str(item).casefold() for item in actual):
                            return False
                    elif isinstance(actual, str):
                        if needle not in actual.casefold():
                            return False
                    else:
                        return False
                elif op == "gte":
                    if actual is None or type(actual) is bool:
                        return False
                    try:
                        if actual < target:
                            return False
                    except TypeError:
                        return False
                elif op == "lte":
                    if actual is None or type(actual) is bool:
                        return False
                    try:
                        if actual > target:
                            return False
                    except TypeError:
                        return False
                else:
                    raise DatasetError("validation_failed", 422, filter_op=op, message=f"不支持的过滤操作符: {op!r}")
            return True
        if isinstance(actual, list) and not isinstance(expected, list):
            return expected in actual
        return actual == expected

    def _filter_records(
        self,
        records: List[Dict[str, Any]],
        filter_map: Optional[Dict[str, Any]],
        q: Optional[str],
    ) -> List[Dict[str, Any]]:
        out = records
        if filter_map:
            out = [
                rec for rec in out
                if all(self._match_filter_value(rec.get("fields", {}).get(k), v) for k, v in filter_map.items())
            ]
        if q and q.strip():
            needle = q.strip().casefold()
            out = [
                rec for rec in out
                if any(
                    (isinstance(val, str) and needle in val.casefold())
                    or (isinstance(val, list) and any(isinstance(t, str) and needle in t.casefold() for t in val))
                    for val in rec.get("fields", {}).values()
                )
            ]
        return out

    @staticmethod
    def _sort_records(
        records: List[Dict[str, Any]],
        sort: Optional[List[Dict[str, str]]],
    ) -> List[Dict[str, Any]]:
        if not sort:
            return records
        out = list(records)
        for spec in reversed(sort):
            if not isinstance(spec, dict) or not isinstance(spec.get("field"), str) or not spec["field"]:
                raise DatasetError("validation_failed", 422, field="sort", message="sort 项必须包含非空 field")
            field = spec["field"]
            direction = str(spec.get("dir") or "asc").lower()
            if direction not in ("asc", "desc"):
                raise DatasetError("validation_failed", 422, field="sort", message="sort.dir 必须为 asc 或 desc")
            reverse = direction == "desc"

            def _val(rec: Dict[str, Any]) -> Any:
                if field in ("created_at", "updated_at", "id"):
                    return rec.get(field)
                return (rec.get("fields") or {}).get(field)

            non_null = [r for r in out if _val(r) is not None]
            nulls = [r for r in out if _val(r) is None]
            non_null.sort(key=lambda r: (str(_val(r)) if not isinstance(_val(r), (int, float)) else _val(r)), reverse=reverse)
            out = non_null + nulls
        return out

    def _load_entries(self, ds_dir: Path, resource: str) -> List[Dict[str, Any]]:
        path = ds_dir / "entries.jsonl"
        if path.is_symlink():
            raise DatasetError("path_escape", 403, path=str(path))
        if not path.exists():
            return []
        entries: List[Dict[str, Any]] = []
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError as exc:
            raise DatasetError("resource_corrupt", 500, resource=resource, message=str(exc)) from exc
        for line in lines:
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError as exc:
                raise DatasetError("resource_corrupt", 500, resource=resource, message=str(exc)) from exc
            if not isinstance(item, dict):
                raise DatasetError("resource_corrupt", 500, resource=resource, message="entries.jsonl 行必须是对象")
            entries.append(item)
        return entries

    def _hydrate_doc_record(
        self,
        ds_dir: Path,
        record: Dict[str, Any],
        body_field: str,
        *,
        include_body: bool,
    ) -> Dict[str, Any]:
        out = json.loads(json.dumps(record))
        rel = out.get("body_file") or f"docs/{out['id']}.md"
        doc_path = ds_dir / rel
        if doc_path.is_symlink() or (ds_dir / "docs").is_symlink():
            raise DatasetError("path_escape", 403, path=str(doc_path))
        if include_body:
            body_text = doc_path.read_text(encoding="utf-8") if doc_path.is_file() else ""
            live_sha = _sha256_text(body_text)
            out["fields"][body_field] = body_text
            out["body_sha256"] = live_sha
            out["external_modified"] = live_sha != record.get("body_sha256")
        return out

    def _validate_refs(
        self,
        schema: Dict[str, Any],
        fields: Dict[str, Any],
        principal: Optional[Principal],
    ) -> None:
        for fdef in schema["fields"]:
            if fdef["type"] != "ref" or not fdef.get("ref_target"):
                continue
            ref_val = fields.get(fdef["id"])
            if not ref_val:
                continue
            target = str(fdef["ref_target"])
            if principal is not None and not principal.allows("read", target):
                raise DatasetError("forbidden", 403, resource=target, message="无权引用未授权的数据集")
            target_id = parse_dataset_id(target)
            # Verify target record exists
            self.read(target_id, record_id=str(ref_val))

    def _ensure_not_referenced(self, target_resource: str, record_id: str) -> None:
        if not self.datasets_dir.exists() or self.datasets_dir.is_symlink():
            return
        referenced_by: List[str] = []
        for entry in sorted(self.datasets_dir.iterdir()):
            if entry.name.startswith(".") or not entry.is_dir() or entry.is_symlink():
                continue
            if not (entry / "schema.json").is_file() or not DATASET_ID_RE.fullmatch(entry.name):
                continue
            child_res = RESOURCE_PREFIX + entry.name
            if child_res == target_resource:
                continue
            schema = _validate_schema_definition(_read_json_file(entry / "schema.json", child_res))
            ref_fields = [f["id"] for f in schema["fields"] if f["type"] == "ref" and f.get("ref_target") == target_resource]
            if not ref_fields:
                continue
            if schema["storage_kind"] == "append_log":
                rows = self._load_entries(entry, child_res)
            else:
                rows = _read_json_file(entry / "records.json", child_res).get("records") or []
            for row in rows:
                rfields = row.get("fields", {})
                if any(rfields.get(rf) == record_id for rf in ref_fields):
                    referenced_by.append(child_res)
                    break
        if referenced_by:
            raise DatasetError(
                "ref_in_use",
                409,
                resource=target_resource,
                id=record_id,
                referenced_by=referenced_by,
                message="存在引用该记录的子条目，禁止直接删除",
            )

    def evolve_schema(
        self,
        dataset_id: str,
        changes: List[Dict[str, Any]],
        *,
        expected_schema_version: Optional[int] = None,
        dry_run: bool = False,
    ) -> Dict[str, Any]:
        if not isinstance(changes, list) or not changes:
            raise DatasetError("validation_failed", 422, field="changes", message="changes 必须是非空数组")
        ds_dir = self._existing_dir(dataset_id)
        resource = RESOURCE_PREFIX + dataset_id
        with self._locked(ds_dir, exclusive=not dry_run):
            schema = _validate_schema_definition(_read_json_file(ds_dir / "schema.json", resource))
            cur_ver = int(schema["version"])
            if expected_schema_version is not None and int(expected_schema_version) != cur_ver:
                raise DatasetError("revision_conflict", 409, resource=resource, current_schema_version=cur_ver)
            if schema["storage_kind"] == "append_log":
                records = self._load_entries(ds_dir, resource)
            else:
                rec_doc = _read_json_file(ds_dir / "records.json", resource)
                records = rec_doc.get("records") if isinstance(rec_doc.get("records"), list) else []

            fields = [dict(f) for f in schema["fields"]]
            for ch in changes:
                if not isinstance(ch, dict):
                    raise DatasetError("validation_failed", 422, message="schema 变更项必须是对象")
                op = ch.get("op")
                if op == "add_field":
                    new_field = dict(ch.get("field") or {k: v for k, v in ch.items() if k != "op"})
                    fid = new_field.get("id")
                    if any(f["id"] == fid for f in fields):
                        raise DatasetError("field_exists", 409, field=fid, message=f"字段 {fid!r} 已存在")
                    if new_field.get("required") and records and "default" not in new_field:
                        raise DatasetError("validation_failed", 422, field=fid, message="已有记录时新增必填字段必须提供 default")
                    fields.append(new_field)
                elif op == "update_field":
                    fid = ch.get("id")
                    idx = next((i for i, f in enumerate(fields) if f["id"] == fid), None)
                    if idx is None:
                        raise DatasetError("field_not_found", 404, field=fid, message=f"字段 {fid!r} 不存在")
                    cur = dict(fields[idx])
                    patch = dict(ch.get("patch") or {k: v for k, v in ch.items() if k not in ("op", "id")})
                    if "type" in patch and patch["type"] != cur["type"]:
                        raise DatasetError("immutable_field_type", 422, field=fid, message=f"字段 {fid!r} 不允许修改类型")
                    allowed_patch = {"label", "unit", "options", "default", "required", "maxLength", "archived"}
                    unknown = sorted(k for k in patch if k not in allowed_patch)
                    if unknown:
                        raise DatasetError("validation_failed", 422, fields=unknown, message=f"不支持更新字段属性 {unknown}")
                    if cur["type"] == "enum" and "options" in patch and isinstance(patch["options"], list):
                        new_opts = set(patch["options"])
                        for rec in records:
                            val = (rec.get("fields") or {}).get(fid)
                            if val is not None and val not in new_opts:
                                raise DatasetError("option_in_use", 409, field=fid, value=val, message=f"选项 {val!r} 仍被既有记录使用，不可移除")
                    if patch.get("required") is True and "default" not in patch and "default" not in cur:
                        if any((rec.get("fields") or {}).get(fid) is None for rec in records):
                            raise DatasetError("validation_failed", 422, field=fid, message="存在空值记录时设为必填必须提供 default")
                    cur.update(patch)
                    fields[idx] = cur
                elif op == "archive_field":
                    fid = ch.get("id")
                    idx = next((i for i, f in enumerate(fields) if f["id"] == fid), None)
                    if idx is None:
                        raise DatasetError("field_not_found", 404, field=fid, message=f"字段 {fid!r} 不存在")
                    cur = dict(fields[idx])
                    if schema["storage_kind"] == "documents" and fid == _body_field_id(schema):
                        raise DatasetError("protected_field", 422, field=fid, message="documents 正文字段不可归档")
                    if cur.get("type") == "ref" and cur.get("role") == "parent_ref":
                        raise DatasetError("protected_field", 422, field=fid, message="父引用字段不可归档")
                    cur["archived"] = ch.get("archived", True)
                    fields[idx] = cur
                else:
                    raise DatasetError("unsupported_schema_op", 422, op=op, message=f"不支持的 schema 演进操作: {op!r}")

            next_schema = _validate_schema_definition({
                **schema,
                "version": cur_ver + 1,
                "fields": fields,
            })
            if dry_run:
                return {"ok": True, "dry_run": True, "resource": resource, "schema_version": next_schema["version"], "schema": next_schema}

            schema_text = json.dumps(next_schema, ensure_ascii=False, indent=2) + "\n"
            self._commit_files_locked(ds_dir, {"schema.json": schema_text})
            return {"ok": True, "resource": resource, "schema_version": next_schema["version"], "schema": next_schema}

    def _read_doc_body_text(self, ds_dir: Path, record: Dict[str, Any]) -> str:
        rel = record.get("body_file") or f"docs/{record['id']}.md"
        doc_path = ds_dir / rel
        if doc_path.is_symlink() or (ds_dir / "docs").is_symlink():
            raise DatasetError("path_escape", 403, path=str(doc_path))
        return doc_path.read_text(encoding="utf-8") if doc_path.is_file() else ""

    # ── Reference title resolution (authorization-scoped, batched) ──────────
    @staticmethod
    def _active_ref_fields(schema: Dict[str, Any]) -> List[Dict[str, Any]]:
        return [
            f for f in schema.get("fields", [])
            if not f.get("archived") and f.get("type") == "ref" and f.get("ref_target")
        ]

    @staticmethod
    def _ref_context_text(target_schema: Dict[str, Any], record: Dict[str, Any]) -> str:
        title_fid = _title_field_id(target_schema)
        parts: List[str] = []
        for fdef in target_schema.get("fields", []):
            if fdef.get("archived") or fdef["id"] == title_fid:
                continue
            if fdef.get("type") in ("markdown", "ref") or fdef.get("role") in ("body", "title", "completed"):
                continue
            val = (record.get("fields") or {}).get(fdef["id"])
            if val is None or val == "":
                continue
            if isinstance(val, list):
                text = ", ".join(str(v) for v in val)
            elif isinstance(val, bool):
                text = "是" if val else "否"
            else:
                text = str(val)
            if not text.strip():
                continue
            label = fdef.get("label")
            parts.append(f"{label}：{text}" if label else text)
            if len(parts) >= 2:
                break
        return " · ".join(parts)[:80]

    def _resolve_ref_fields(
        self,
        schema: Dict[str, Any],
        records: List[Dict[str, Any]],
        principal: Optional[Principal],
    ) -> Dict[str, Dict[str, Any]]:
        ref_fields = self._active_ref_fields(schema)
        resolved: Dict[str, Dict[str, Any]] = {}
        if not ref_fields:
            return resolved
        for fdef in ref_fields:
            fid = fdef["id"]
            target = str(fdef["ref_target"])
            info: Dict[str, Any] = {"authorized": False, "items": {}}
            resolved[fid] = info
            if principal is None or not principal.allows("read", target):
                continue
            info["authorized"] = True
            if not is_dataset_resource(target):
                continue
            needed = {
                str((rec.get("fields") or {}).get(fid))
                for rec in records
                if (rec.get("fields") or {}).get(fid) not in (None, "")
            }
            if not needed:
                continue
            try:
                target_id = parse_dataset_id(target)
                target_dir = self._existing_dir(target_id)
                with self._locked(target_dir, exclusive=False):
                    t_schema = _validate_schema_definition(_read_json_file(target_dir / "schema.json", target))
                    if t_schema["storage_kind"] == "append_log":
                        t_rows = self._load_entries(target_dir, target)
                    else:
                        t_doc = _read_json_file(target_dir / "records.json", target)
                        t_rows = t_doc.get("records") or []
            except DatasetError:
                continue
            by_id = {r.get("id"): r for r in t_rows if isinstance(r, dict)}
            title_fid = _title_field_id(t_schema)
            for rid in needed:
                t_rec = by_id.get(rid)
                if t_rec is None:
                    continue
                title = (t_rec.get("fields") or {}).get(title_fid) if title_fid else None
                if title in (None, ""):
                    title = rid
                item: Dict[str, Any] = {"title": str(title)}
                ctx = self._ref_context_text(t_schema, t_rec)
                if ctx:
                    item["context"] = ctx
                info["items"][rid] = item
        return resolved

    @staticmethod
    def _sanitize_ref_record(record: Dict[str, Any], resolved: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
        fields = dict(record.get("fields") or {})
        changed = False
        for fid, info in resolved.items():
            if not info.get("authorized") and fields.get(fid) not in (None, ""):
                fields[fid] = None
                changed = True
        if not changed:
            return record
        out = dict(record)
        out["fields"] = fields
        return out

    @staticmethod
    def _ref_metadata_for_record(
        record: Dict[str, Any],
        resolved: Dict[str, Dict[str, Any]],
        selected_fields: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        refs: Dict[str, Any] = {}
        fields = record.get("fields") or {}
        allow = set(selected_fields) if selected_fields is not None else None
        for fid, info in resolved.items():
            if allow is not None and fid not in allow:
                continue
            val = fields.get(fid)
            if val in (None, ""):
                continue
            if not info.get("authorized"):
                refs[fid] = {"status": "unauthorized"}
                continue
            item = (info.get("items") or {}).get(str(val))
            if item is None:
                refs[fid] = {"status": "missing"}
            else:
                entry: Dict[str, Any] = {"status": "ok", "title": item.get("title", "")}
                if item.get("context"):
                    entry["context"] = item["context"]
                refs[fid] = entry
        return refs

    def _decorate_ref_records(
        self,
        schema: Dict[str, Any],
        records: List[Dict[str, Any]],
        principal: Optional[Principal],
        selected_fields: Optional[List[str]] = None,
    ) -> tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        """Clear unauthorized ref values and build per-record safe display metadata."""
        if principal is None:
            return records, [{} for _ in records]
        resolved = self._resolve_ref_fields(schema, records, principal)
        if not resolved:
            return records, [{} for _ in records]
        sanitized: List[Dict[str, Any]] = []
        refs_list: List[Dict[str, Any]] = []
        for rec in records:
            refs_list.append(self._ref_metadata_for_record(rec, resolved, selected_fields))
            sanitized.append(self._sanitize_ref_record(rec, resolved))
        return sanitized, refs_list

    def read(
        self,
        dataset_id: str,
        *,
        record_id: Optional[str] = None,
        filter_map: Optional[Dict[str, Any]] = None,
        sort: Optional[List[Dict[str, str]]] = None,
        q: Optional[str] = None,
        offset: int = 0,
        limit: Optional[int] = None,
        view: str = "full",
        snippet_chars: int = 180,
        max_bytes: Optional[int] = None,
        section: Optional[Union[str, int]] = None,
        fields: Optional[List[str]] = None,
        after_id: Optional[str] = None,
        expected_dataset_revision: Optional[int] = None,
        principal: Optional[Principal] = None,
    ) -> Dict[str, Any]:
        if view not in ("full", "compact"):
            raise DatasetError("validation_failed", 422, field="view", message="view 必须为 full 或 compact")
        if type(snippet_chars) is not int or not (40 <= snippet_chars <= 1000):
            raise DatasetError("validation_failed", 422, field="snippet_chars", message="snippet_chars 必须在 40..1000 之间")
        if max_bytes is not None and (type(max_bytes) is not int or not (512 <= max_bytes <= 65536)):
            raise DatasetError("validation_failed", 422, field="max_bytes", message="max_bytes 必须在 512..65536 之间")
        if section is not None and record_id is None:
            raise DatasetError("validation_failed", 422, field="section", message="section 仅支持按 id 单条读回")

        ds_dir = self._existing_dir(dataset_id)
        resource = RESOURCE_PREFIX + dataset_id
        with self._locked(ds_dir, exclusive=False):
            schema = _validate_schema_definition(_read_json_file(ds_dir / "schema.json", resource))
            known_fids = {f["id"] for f in schema["fields"]}
            if fields is not None:
                if not isinstance(fields, list) or any(not isinstance(f, str) or f not in known_fids for f in fields):
                    raise DatasetError("validation_failed", 422, field="fields", message="fields 包含未定义字段")

            rec_doc = _read_json_file(ds_dir / "records.json", resource)
            if schema["storage_kind"] == "append_log":
                records = self._load_entries(ds_dir, resource)
            else:
                records = rec_doc.get("records")
                if not isinstance(records, list):
                    raise DatasetError("resource_corrupt", 500, resource=resource, message="records 必须是数组")
            dataset_revision = int(rec_doc.get("dataset_revision") or 0)
            rev_meta: Dict[str, Any] = {}
            if expected_dataset_revision is not None:
                rev_meta["revision_changed"] = int(expected_dataset_revision) != dataset_revision

            if record_id is not None:
                record = next((r for r in records if r.get("id") == record_id), None)
                if record is None:
                    raise DatasetError("record_not_found", 404, resource=resource, id=record_id)
                if section is not None:
                    if schema["storage_kind"] == "documents":
                        body_text = self._read_doc_body_text(ds_dir, record)
                    else:
                        md = [f["id"] for f in schema["fields"] if f.get("type") == "markdown" or f.get("role") == "body"]
                        body_text = str((record.get("fields") or {}).get(md[0]) or "") if md else ""
                    sec = _extract_markdown_section(body_text, section)
                    if sec is None:
                        raise DatasetError("section_not_found", 404, resource=resource, id=record_id, section=section)
                    return {
                        "ok": True,
                        "resource": resource,
                        "id": record_id,
                        "revision": int(record["revision"]),
                        "dataset_revision": dataset_revision,
                        **rev_meta,
                        "data": {
                            "id": record_id,
                            "revision": int(record["revision"]),
                            "source": {
                                "resource": resource,
                                "id": record_id,
                                "revision": int(record["revision"]),
                                **({"body_file": record["body_file"]} if record.get("body_file") else {}),
                            },
                            "section_index": sec["index"],
                            "section_level": sec["level"],
                            "section_heading": sec["heading"],
                            "section_content": sec["content"],
                        },
                    }
                if view == "compact":
                    body_text = self._read_doc_body_text(ds_dir, record) if schema["storage_kind"] == "documents" else None
                    sanitized, refs_list = self._decorate_ref_records(schema, [record], principal, fields)
                    compact = _compact_dataset_record(
                        resource,
                        schema,
                        sanitized[0],
                        body_text=body_text,
                        query=q,
                        snippet_chars=snippet_chars,
                        selected_fields=fields,
                    )
                    if refs_list and refs_list[0]:
                        compact["refs"] = refs_list[0]
                    return {
                        "ok": True,
                        "resource": resource,
                        "id": record_id,
                        "revision": int(record["revision"]),
                        "dataset_revision": dataset_revision,
                        "view": "compact",
                        **rev_meta,
                        "data": compact,
                    }
                if schema["storage_kind"] == "documents":
                    record = self._hydrate_doc_record(ds_dir, record, _body_field_id(schema), include_body=True)
                if fields is not None:
                    record = json.loads(json.dumps(record))
                    record["fields"] = {k: v for k, v in (record.get("fields") or {}).items() if k in fields}
                if principal is not None:
                    sanitized, refs_list = self._decorate_ref_records(schema, [record], principal, fields)
                    record = dict(sanitized[0])
                    if refs_list and refs_list[0]:
                        record["refs"] = refs_list[0]
                return {
                    "ok": True,
                    "resource": resource,
                    "id": record_id,
                    "revision": int(record["revision"]),
                    "dataset_revision": dataset_revision,
                    **rev_meta,
                    "data": record,
                }

            doc_bodies: Dict[str, str] = {}
            if schema["storage_kind"] == "documents" and (q and q.strip() or view == "compact"):
                body_field = _body_field_id(schema)
                if view == "compact":
                    # Read markdown bodies strictly for matching & bounded snippet generation; never return full bodies.
                    candidates: List[Dict[str, Any]] = []
                    for r in records:
                        btxt = self._read_doc_body_text(ds_dir, r)
                        doc_bodies[r["id"]] = btxt
                        if q and q.strip():
                            needle = q.strip().casefold()
                            in_meta = any(
                                (isinstance(val, str) and needle in val.casefold())
                                or (isinstance(val, list) and any(isinstance(t, str) and needle in t.casefold() for t in val))
                                for val in (r.get("fields") or {}).values()
                            )
                            if not in_meta and needle not in btxt.casefold():
                                continue
                        candidates.append(r)
                    filtered = self._filter_records(candidates, filter_map, None)
                else:
                    hydrated = [self._hydrate_doc_record(ds_dir, r, body_field, include_body=True) for r in records]
                    filtered = self._filter_records(hydrated, filter_map, q)
            else:
                filtered = self._filter_records(records, filter_map, q)
            filtered = self._sort_records(filtered, sort)

        total = len(filtered)
        if after_id is not None:
            idx = next((i for i, r in enumerate(filtered) if r.get("id") == after_id), None)
            if idx is not None:
                start_idx = idx + 1
            elif not sort or (len(sort) == 1 and sort[0].get("field") == "id" and str(sort[0].get("dir", "asc")).lower() == "asc"):
                start_idx = next((i for i, r in enumerate(filtered) if str(r.get("id") or "") > after_id), total)
            else:
                start_idx = max(0, int(offset or 0))
        else:
            start_idx = max(0, int(offset or 0))

        eff_limit = max(1, min(500, int(limit))) if limit is not None else total or 50
        window = filtered[start_idx: start_idx + eff_limit]
        sanitized_window, refs_list = self._decorate_ref_records(schema, window, principal, fields)

        if view == "compact":
            projected = [
                _compact_dataset_record(
                    resource,
                    schema,
                    r,
                    body_text=doc_bodies.get(r["id"]),
                    query=q,
                    snippet_chars=snippet_chars,
                    selected_fields=fields,
                )
                for r in sanitized_window
            ]
        elif fields is not None:
            projected = []
            for r in sanitized_window:
                rc = json.loads(json.dumps(r))
                rc["fields"] = {k: v for k, v in (rc.get("fields") or {}).items() if k in fields}
                projected.append(rc)
        else:
            projected = list(sanitized_window)
        for idx, rc in enumerate(projected):
            if refs_list[idx]:
                projected[idx] = {**rc, "refs": refs_list[idx]}

        eff_max_bytes = max_bytes if max_bytes is not None else (8192 if view == "compact" else None)
        def response(page: List[Dict[str, Any]]) -> Dict[str, Any]:
            has_more = start_idx + len(page) < total
            data_out: Dict[str, Any] = {
                "records": page, "total": total, "offset": start_idx, "limit": eff_limit,
                "has_more": has_more, "truncated": has_more,
            }
            if view == "compact" or has_more:
                data_out["continuation"] = {
                    "offset": start_idx + len(page), "after_id": page[-1]["id"],
                    "limit": eff_limit, "dataset_revision": dataset_revision,
                } if has_more else None
            return {
                "ok": True, "resource": resource, "dataset_revision": dataset_revision,
                **({"view": view} if view != "full" else {}), **rev_meta, "data": data_out,
            }

        if eff_max_bytes is None:
            return response(projected)

        # Account for the entire page including its cursor, without serializing
        # all preceding records again for every candidate.
        used = 0
        count = 0
        for item in projected:
            used += _utf8_bytes(item) + int(count > 0)
            if used > eff_max_bytes:
                break
            count += 1
        while count:
            result = response(projected[:count])
            if _utf8_bytes(result) <= eff_max_bytes:
                return result
            count -= 1

        if projected and view == "compact":
            # Recenter on the match and omit the heading index before giving up.
            first = window[0]
            compact = _compact_dataset_record(
                resource, schema, first, body_text=doc_bodies.get(first["id"]),
                query=q, snippet_chars=min(snippet_chars, max(40, len(q or ""))), selected_fields=fields,
            )
            if compact["headings"]:
                compact["headings"] = []
                compact["truncated"] = True
            result = response([compact])
        else:
            result = response(projected[:1])
        minimum = _utf8_bytes(result)
        if minimum > eff_max_bytes:
            raise DatasetError("budget_too_small", 422, field="max_bytes", min_bytes=minimum,
                               message="记录超过预算，请增加预算或减少字段和片段长度")
        return result

    def relations(
        self,
        dataset_id: str,
        record_id: str,
        principal: Principal,
        *,
        direction: str = "both",
        depth: int = 1,
        target_resources: Optional[List[str]] = None,
        limit_per_relation: int = 5,
        offset: int = 0,
        after_id: Optional[str] = None,
        sort: Optional[List[Dict[str, str]]] = None,
        max_bytes: int = 8192,
        snippet_chars: int = 180,
        include_aggregates: bool = True,
        expected_dataset_revision: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Read-only one-hop forward and reverse relations with per-endpoint auth."""
        source_resource = RESOURCE_PREFIX + dataset_id
        if "write_only" in principal.permissions or not principal.allows("read", source_resource):
            raise DatasetError("forbidden", 403, resource=source_resource)
        if direction not in ("forward", "reverse", "both"):
            raise DatasetError("validation_failed", 422, field="direction", message="direction 必须为 forward, reverse 或 both")
        if type(depth) is not int or depth != 1:
            raise DatasetError("validation_failed", 422, field="depth", message="首轮关系查询仅支持 depth=1")
        if type(limit_per_relation) is not int or not (1 <= limit_per_relation <= 50):
            raise DatasetError("validation_failed", 422, field="limit_per_relation", message="limit_per_relation 必须在 1..50 之间")
        if type(offset) is not int or offset < 0:
            raise DatasetError("validation_failed", 422, field="offset", message="offset 不能为负数")
        if type(max_bytes) is not int or not (512 <= max_bytes <= 32768):
            raise DatasetError("validation_failed", 422, field="max_bytes", message="max_bytes 必须在 512..32768 之间")
        if type(snippet_chars) is not int or not (40 <= snippet_chars <= 1000):
            raise DatasetError("validation_failed", 422, field="snippet_chars", message="snippet_chars 必须在 40..1000 之间")

        ds_dir = self._existing_dir(dataset_id)
        with self._locked(ds_dir, exclusive=False):
            source_schema = _validate_schema_definition(_read_json_file(ds_dir / "schema.json", source_resource))
            rec_doc = _read_json_file(ds_dir / "records.json", source_resource)
            if source_schema["storage_kind"] == "append_log":
                source_records = self._load_entries(ds_dir, source_resource)
            else:
                source_records = rec_doc.get("records")
                if not isinstance(source_records, list):
                    raise DatasetError("resource_corrupt", 500, resource=source_resource, message="records 必须是数组")
            source_ds_rev = int(rec_doc.get("dataset_revision") or 0)
            source_record = next((r for r in source_records if r.get("id") == record_id), None)
            if source_record is None:
                raise DatasetError("record_not_found", 404, resource=source_resource, id=record_id)
            source_body = self._read_doc_body_text(ds_dir, source_record) if source_schema["storage_kind"] == "documents" else None

        source_compact = _compact_dataset_record(
            source_resource,
            source_schema,
            source_record,
            body_text=source_body,
            snippet_chars=snippet_chars,
        )

        target_filter = set(target_resources) if target_resources else None
        remaining_bytes = max_bytes
        forward_items: List[Dict[str, Any]] = []
        reverse_items: List[Dict[str, Any]] = []
        global_truncated = False

        if direction in ("forward", "both"):
            for fdef in source_schema["fields"]:
                if fdef.get("archived") or fdef.get("type") != "ref" or not fdef.get("ref_target"):
                    continue
                target_res = str(fdef["ref_target"])
                if target_filter is not None and target_res not in target_filter:
                    continue
                if not principal.allows("read", target_res):
                    continue
                ref_val = (source_record.get("fields") or {}).get(fdef["id"])
                if not ref_val:
                    continue
                try:
                    target_id = parse_dataset_id(target_res)
                    target_dir = self._existing_dir(target_id)
                except DatasetError:
                    continue
                with self._locked(target_dir, exclusive=False):
                    t_schema = _validate_schema_definition(_read_json_file(target_dir / "schema.json", target_res))
                    t_doc = _read_json_file(target_dir / "records.json", target_res)
                    t_rows = self._load_entries(target_dir, target_res) if t_schema["storage_kind"] == "append_log" else (t_doc.get("records") or [])
                    t_ds_rev = int(t_doc.get("dataset_revision") or 0)
                    t_rec = next((r for r in t_rows if r.get("id") == str(ref_val)), None)
                    t_body = self._read_doc_body_text(target_dir, t_rec) if (t_rec and t_schema["storage_kind"] == "documents") else None

                if t_rec is None:
                    entry = {
                        "field": fdef["id"],
                        "role": fdef.get("role"),
                        "target_resource": target_res,
                        "target_id": str(ref_val),
                        "target_dataset_revision": t_ds_rev,
                        "status": "missing",
                    }
                else:
                    entry = {
                        "field": fdef["id"],
                        "role": fdef.get("role"),
                        "target_resource": target_res,
                        "target_id": str(ref_val),
                        "target_dataset_revision": t_ds_rev,
                        "status": "ok",
                        "record": _compact_dataset_record(
                            target_res,
                            t_schema,
                            t_rec,
                            body_text=t_body,
                            snippet_chars=snippet_chars,
                        ),
                    }
                eb = _utf8_bytes(entry)
                if eb > remaining_bytes:
                    raise DatasetError("budget_too_small", 422, field="max_bytes",
                                       message="正向引用超过预算，请增加预算或指定 target_resources")
                remaining_bytes = max(0, remaining_bytes - eb)
                forward_items.append(entry)

        if direction in ("reverse", "both") and self.datasets_dir.exists() and not self.datasets_dir.is_symlink():
            rev_sort = sort or [{"field": "created_at", "dir": "desc"}, {"field": "id", "dir": "desc"}]
            for entry_dir in sorted(self.datasets_dir.iterdir()):
                if entry_dir.name.startswith(".") or not entry_dir.is_dir() or entry_dir.is_symlink():
                    continue
                if not (entry_dir / "schema.json").is_file() or not DATASET_ID_RE.fullmatch(entry_dir.name):
                    continue
                child_res = RESOURCE_PREFIX + entry_dir.name
                if target_filter is not None and child_res not in target_filter:
                    continue
                # Enforce endpoint read authorization before reading any child data.
                if not principal.allows("read", child_res):
                    continue
                try:
                    with self._locked(entry_dir, exclusive=False):
                        c_schema = _validate_schema_definition(_read_json_file(entry_dir / "schema.json", child_res))
                        ref_fields = [
                            f for f in c_schema["fields"]
                            if not f.get("archived") and f.get("type") == "ref" and f.get("ref_target") == source_resource
                        ]
                        if not ref_fields:
                            continue
                        c_doc = _read_json_file(entry_dir / "records.json", child_res)
                        c_rows = self._load_entries(entry_dir, child_res) if c_schema["storage_kind"] == "append_log" else (c_doc.get("records") or [])
                        c_ds_rev = int(c_doc.get("dataset_revision") or 0)
                        c_bodies: Dict[str, str] = {}
                        matched_rows = [
                            r for r in c_rows
                            if any((r.get("fields") or {}).get(rf["id"]) == record_id for rf in ref_fields)
                        ]
                        sorted_rows = self._sort_records(matched_rows, rev_sort)
                        total_count = len(sorted_rows)

                        if after_id is not None:
                            idx = next((i for i, r in enumerate(sorted_rows) if r.get("id") == after_id), None)
                            start_idx = (idx + 1) if idx is not None else offset
                        else:
                            start_idx = offset
                        window = sorted_rows[start_idx: start_idx + limit_per_relation]
                        if c_schema["storage_kind"] == "documents":
                            for r in window:
                                c_bodies[r["id"]] = self._read_doc_body_text(entry_dir, r)
                except DatasetError:
                    continue

                agg_summary: Optional[Dict[str, Any]] = None
                if include_aggregates:
                    agg_summary = {"total": total_count}
                    completed_fields = [
                        f["id"] for f in c_schema["fields"]
                        if not f.get("archived") and f.get("role") == "completed" and f.get("type") == "boolean"
                    ]
                    if len(completed_fields) == 1:
                        cf = completed_fields[0]
                        done_cnt = sum(1 for r in matched_rows if (r.get("fields") or {}).get(cf) is True)
                        agg_summary["completed_count"] = done_cnt
                        agg_summary["incomplete_count"] = total_count - done_cnt

                items_out: List[Dict[str, Any]] = []
                rel_byte_truncated = False
                for r in window:
                    comp = _compact_dataset_record(
                        child_res,
                        c_schema,
                        r,
                        body_text=c_bodies.get(r["id"]),
                        snippet_chars=snippet_chars,
                    )
                    cb = _utf8_bytes(comp)
                    if not items_out and cb > remaining_bytes:
                        raise DatasetError("budget_too_small", 422, field="max_bytes",
                                           message="关联记录超过预算，请限制目标集合、条数或片段长度")
                    if cb > remaining_bytes:
                        rel_byte_truncated = True
                        global_truncated = True
                        break
                    remaining_bytes = max(0, remaining_bytes - cb)
                    items_out.append(comp)

                has_more = (start_idx + len(items_out)) < total_count
                rel_truncated = rel_byte_truncated or has_more
                rel_entry: Dict[str, Any] = {
                    "resource": child_res,
                    "label": c_schema["label"],
                    "dataset_revision": c_ds_rev,
                    "via_fields": [rf["id"] for rf in ref_fields],
                    "total_count": total_count,
                    "returned_count": len(items_out),
                    "has_more": has_more,
                    "truncated": rel_truncated,
                    "continuation": (
                        {
                            "offset": start_idx + len(items_out),
                            "after_id": items_out[-1]["id"] if items_out else after_id,
                            "limit": limit_per_relation,
                            "dataset_revision": c_ds_rev,
                        }
                        if rel_truncated
                        else None
                    ),
                    "records": items_out,
                }
                if agg_summary is not None:
                    rel_entry["aggregates"] = agg_summary
                reverse_items.append(rel_entry)

        out: Dict[str, Any] = {
            "ok": True,
            "resource": source_resource,
            "id": record_id,
            "dataset_revision": source_ds_rev,
            "depth": depth,
            "direction": direction,
            "truncated": global_truncated,
            "source": source_compact,
            "forward": forward_items,
            "reverse": reverse_items,
        }
        if expected_dataset_revision is not None:
            out["revision_changed"] = int(expected_dataset_revision) != source_ds_rev
        # Include source metadata, aggregates and cursors in the response budget.
        while _utf8_bytes(out) > max_bytes:
            group = max(reverse_items, key=lambda g: g["returned_count"], default=None)
            if group is None or group["returned_count"] < 2:
                raise DatasetError("budget_too_small", 422, field="max_bytes", min_bytes=_utf8_bytes(out),
                                   message="关联摘要超过预算，请增加预算或缩小关联范围")
            group["records"].pop()
            group["returned_count"] -= 1
            group["has_more"] = group["truncated"] = out["truncated"] = True
            group["continuation"] = {
                "offset": (group["continuation"] or {}).get("offset", group["total_count"]) - 1,
                "after_id": group["records"][-1]["id"], "limit": limit_per_relation,
                "dataset_revision": group["dataset_revision"],
            }
        return out

    def aggregate(
        self,
        dataset_id: str,
        *,
        op: str,
        field: Optional[str] = None,
        filter_map: Optional[Dict[str, Any]] = None,
        label: Optional[str] = None,
        group_by: Optional[str] = None,
        metric_op: str = "count",
        metric_field: Optional[str] = None,
    ) -> Dict[str, Any]:
        ds_dir = self._existing_dir(dataset_id)
        resource = RESOURCE_PREFIX + dataset_id
        with self._locked(ds_dir, exclusive=False):
            schema = _validate_schema_definition(_read_json_file(ds_dir / "schema.json", resource))
            rec_doc = _read_json_file(ds_dir / "records.json", resource)
            if schema["storage_kind"] == "append_log":
                records = self._load_entries(ds_dir, resource)
            else:
                records = rec_doc.get("records")
                if not isinstance(records, list):
                    raise DatasetError("resource_corrupt", 500, resource=resource, message="records 必须是数组")
        dataset_revision = int(rec_doc.get("dataset_revision") or 0)
        filtered = self._filter_records(records, filter_map, None)
        total = len(filtered)

        if op == "count":
            return {
                "ok": True,
                "resource": resource,
                "dataset_revision": dataset_revision,
                "data": {
                    "op": "count",
                    "count": total,
                    "total": total,
                    "defined": True,
                    "label": label or "记录数",
                },
            }
        if op == "ratio":
            fdef = next((f for f in schema["fields"] if f["id"] == field), None)
            if fdef is None or fdef["type"] != "boolean":
                raise DatasetError("validation_failed", 422, field=field, message="ratio 聚合需要已声明的布尔字段")
            matched = sum(1 for r in filtered if r.get("fields", {}).get(field) is True)
            if total == 0:
                payload = {
                    "op": "ratio", "field": field, "matched": 0, "total": 0,
                    "ratio": None, "percent": None, "defined": False, "label": label or "完成率",
                }
            else:
                payload = {
                    "op": "ratio", "field": field, "matched": matched, "total": total,
                    "ratio": matched / total, "percent": round(matched * 100.0 / total, 1),
                    "defined": True, "label": label or "完成率",
                }
            return {
                "ok": True,
                "resource": resource,
                "dataset_revision": dataset_revision,
                "data": payload,
            }
        if op in ("sum", "avg"):
            fdef = next((f for f in schema["fields"] if f["id"] == field), None)
            if fdef is None or fdef["type"] != "number":
                raise DatasetError("validation_failed", 422, field=field, message=f"{op} 聚合需要已声明的数值字段")
            vals = [
                float(v) for r in filtered
                if (v := (r.get("fields") or {}).get(field)) is not None and type(v) is not bool and isinstance(v, (int, float))
            ]
            if op == "sum":
                val = round(sum(vals), 6) if vals else 0
                payload = {
                    "op": "sum", "field": field, "value": val, "count": len(vals),
                    "total": total, "defined": True, "label": label or f"{fdef.get('label') or field}合计",
                }
            else:
                if not vals:
                    payload = {
                        "op": "avg", "field": field, "value": None, "count": 0,
                        "total": total, "defined": False, "label": label or f"{fdef.get('label') or field}均值",
                    }
                else:
                    payload = {
                        "op": "avg", "field": field, "value": round(sum(vals) / len(vals), 4), "count": len(vals),
                        "total": total, "defined": True, "label": label or f"{fdef.get('label') or field}均值",
                    }
            return {"ok": True, "resource": resource, "dataset_revision": dataset_revision, "data": payload}
        if op == "group_by":
            gfield = group_by or field
            gdef = next((f for f in schema["fields"] if f["id"] == gfield), None)
            if gdef is None or gdef["type"] not in ("enum", "boolean", "tags", "text", "date"):
                raise DatasetError("validation_failed", 422, group_by=gfield, message="group_by 需要 enum/boolean/tags/text/date 字段")
            if metric_op not in ("count", "sum", "avg"):
                raise DatasetError("validation_failed", 422, metric_op=metric_op, message="metric_op 必须为 count、sum 或 avg")
            if metric_op in ("sum", "avg"):
                mdef = next((f for f in schema["fields"] if f["id"] == metric_field), None)
                if mdef is None or mdef["type"] != "number":
                    raise DatasetError("validation_failed", 422, metric_field=metric_field, message=f"{metric_op} 需要已声明的数值字段")

            buckets_map: Dict[str, Dict[str, Any]] = {}
            if gdef["type"] == "enum":
                for opt in gdef.get("options") or []:
                    buckets_map[opt] = {"key": opt, "label": opt, "vals": [], "count": 0}
            elif gdef["type"] == "boolean":
                buckets_map["true"] = {"key": "true", "label": "是", "vals": [], "count": 0}
                buckets_map["false"] = {"key": "false", "label": "否", "vals": [], "count": 0}

            def _add_bucket(key: str, b_label: str, num_val: Optional[float]) -> None:
                entry = buckets_map.setdefault(key, {"key": key, "label": b_label, "vals": [], "count": 0})
                entry["count"] += 1
                if num_val is not None:
                    entry["vals"].append(num_val)

            for rec in filtered:
                fmap = rec.get("fields") or {}
                raw_g = fmap.get(gfield)
                num_val: Optional[float] = None
                if metric_op in ("sum", "avg") and metric_field:
                    mv = fmap.get(metric_field)
                    if mv is not None and type(mv) is not bool and isinstance(mv, (int, float)):
                        num_val = float(mv)
                if gdef["type"] == "tags":
                    tags = raw_g if isinstance(raw_g, list) and raw_g else []
                    if not tags:
                        _add_bucket("__empty__", "未设置", num_val)
                    else:
                        for t in tags:
                            _add_bucket(str(t), str(t), num_val)
                elif gdef["type"] == "boolean":
                    if raw_g is True:
                        _add_bucket("true", "是", num_val)
                    elif raw_g is False:
                        _add_bucket("false", "否", num_val)
                    else:
                        _add_bucket("__empty__", "未设置", num_val)
                else:
                    if raw_g is None or raw_g == "":
                        _add_bucket("__empty__", "未设置", num_val)
                    else:
                        _add_bucket(str(raw_g), str(raw_g), num_val)

            out_buckets = []
            for entry in buckets_map.values():
                if metric_op == "count":
                    val: Any = entry["count"]
                elif metric_op == "sum":
                    val = round(sum(entry["vals"]), 6) if entry["vals"] else 0
                else:
                    val = round(sum(entry["vals"]) / len(entry["vals"]), 4) if entry["vals"] else 0
                out_buckets.append({
                    "key": entry["key"],
                    "label": entry["label"],
                    "value": val,
                    "count": entry["count"],
                })
            return {
                "ok": True,
                "resource": resource,
                "dataset_revision": dataset_revision,
                "data": {
                    "op": "group_by",
                    "group_by": gfield,
                    "metric_op": metric_op,
                    **({"metric_field": metric_field} if metric_field else {}),
                    "buckets": out_buckets,
                    "total": total,
                    "defined": True,
                    "label": label or f"按 {gdef.get('label') or gfield} 统计",
                },
            }
        raise DatasetError("validation_failed", 422, op=op, message=f"不支持的聚合操作: {op!r}")

    def _check_and_prune_receipts(
        self,
        receipts_doc: Dict[str, Any],
        principal_id: str,
        request_id: str,
        request_hash: str,
        now_ts: float,
    ) -> Optional[Dict[str, Any]]:
        raw = receipts_doc.get("receipts")
        if not isinstance(raw, dict):
            raise DatasetError("resource_corrupt", 500, message="receipts 必须是对象")
        # Lazy TTL prune
        expired = [k for k, v in raw.items() if float(v.get("expires_at", 0)) <= now_ts]
        for k in expired:
            del raw[k]
        key = f"{principal_id}:{request_id}"
        existing = raw.get(key)
        if existing is None:
            return None
        if existing.get("request_hash") != request_hash:
            raise DatasetError("idempotency_conflict", 409, request_id=request_id)
        out = dict(existing["response"])
        out["_replayed"] = True
        return out

    def _require_request_id(self, request_id: Optional[str]) -> str:
        if not isinstance(request_id, str) or not request_id.strip() or len(request_id) > 128:
            raise DatasetError("validation_failed", 422, field="request_id", message="写操作必须提供 request_id")
        return request_id.strip()

    def create(
        self,
        dataset_id: str,
        data: Any,
        *,
        principal_id: str,
        request_id: Optional[str],
        principal: Optional[Principal] = None,
        fault_hook: Optional[Callable[[str], None]] = None,
    ) -> Dict[str, Any]:
        req_id = self._require_request_id(request_id)
        ds_dir = self._existing_dir(dataset_id)
        resource = RESOURCE_PREFIX + dataset_id
        req_hash = _sha256_text(_canonical_json({"op": "create", "data": data}))

        with self._locked(ds_dir, exclusive=True):
            schema = _validate_schema_definition(_read_json_file(ds_dir / "schema.json", resource))
            if "create" not in schema["allowed_operations"]:
                raise DatasetError("invalid_operation", 422, resource=resource, operation="create")
            rec_doc = _read_json_file(ds_dir / "records.json", resource)
            receipts_doc = _read_json_file(ds_dir / "receipts.json", resource)
            now_ts = time.time()
            prior = self._check_and_prune_receipts(receipts_doc, principal_id, req_id, req_hash, now_ts)
            if prior is not None:
                return prior

            fields = _validate_record_fields(schema, data, partial=False)
            self._validate_refs(schema, fields, principal)

            seq = int(rec_doc.get("seq") or 0) + 1
            dataset_rev = int(rec_doc.get("dataset_revision") or 0) + 1
            now_iso = _iso_now(now_ts)
            kind = schema["storage_kind"]
            doc_updates: Optional[Dict[str, Optional[str]]] = None

            if kind == "append_log":
                rec_id = f"ent-{seq:04d}"
                record = {
                    "id": rec_id,
                    "revision": 1,
                    "created_at": now_iso,
                    "fields": fields,
                }
                entries_path = ds_dir / "entries.jsonl"
                existing_text = entries_path.read_text(encoding="utf-8") if entries_path.exists() else ""
                if existing_text and not existing_text.endswith("\n"):
                    existing_text += "\n"
                new_entries_text = existing_text + _canonical_json(record) + "\n"
                new_rec_doc = {"schema_version": 1, "seq": seq, "dataset_revision": dataset_rev}
                file_updates: Dict[str, Optional[str]] = {
                    "records.json": json.dumps(new_rec_doc, ensure_ascii=False, indent=2) + "\n",
                    "entries.jsonl": new_entries_text,
                    "receipts.json": "",
                }
                response_record = record
            elif kind == "documents":
                rec_id = f"rec-{seq:04d}"
                body_field = _body_field_id(schema)
                body_text = str(fields.pop(body_field, "") or "")
                body_rel = f"docs/{rec_id}.md"
                body_sha = _sha256_text(body_text)
                disk_record = {
                    "id": rec_id,
                    "revision": 1,
                    "created_at": now_iso,
                    "updated_at": now_iso,
                    "body_file": body_rel,
                    "body_sha256": body_sha,
                    "fields": fields,
                }
                records = list(rec_doc.get("records") or [])
                records.append(disk_record)
                new_rec_doc = {
                    "schema_version": 1,
                    "seq": seq,
                    "dataset_revision": dataset_rev,
                    "records": records,
                }
                doc_updates = {body_rel: body_text}
                file_updates = {
                    "records.json": json.dumps(new_rec_doc, ensure_ascii=False, indent=2) + "\n",
                    "receipts.json": "",
                }
                response_record = json.loads(json.dumps(disk_record))
                response_record["fields"][body_field] = body_text
            else:
                rec_id = f"rec-{seq:04d}"
                record = {
                    "id": rec_id,
                    "revision": 1,
                    "created_at": now_iso,
                    "updated_at": now_iso,
                    "fields": fields,
                }
                records = list(rec_doc.get("records") or [])
                records.append(record)
                new_rec_doc = {
                    "schema_version": 1,
                    "seq": seq,
                    "dataset_revision": dataset_rev,
                    "records": records,
                }
                file_updates = {
                    "records.json": json.dumps(new_rec_doc, ensure_ascii=False, indent=2) + "\n",
                    "receipts.json": "",
                }
                response_record = record

            response = {
                "ok": True,
                "resource": resource,
                "operation": "create",
                "id": rec_id,
                "revision": 1,
                "dataset_revision": dataset_rev,
                "request_id": req_id,
                "data": response_record,
            }
            receipts_doc["receipts"][f"{principal_id}:{req_id}"] = {
                "request_hash": req_hash,
                "expires_at": now_ts + RECEIPT_TTL_SECONDS,
                "response": response,
            }
            file_updates["receipts.json"] = json.dumps(receipts_doc, ensure_ascii=False, indent=2) + "\n"
            self._commit_files_locked(
                ds_dir,
                file_updates,
                doc_updates=doc_updates,
                fault_hook=fault_hook,
            )
            return response

    def update(
        self,
        dataset_id: str,
        record_id: Optional[str],
        expected_revision: Optional[int],
        data: Any,
        *,
        principal_id: str,
        request_id: Optional[str],
        fault_hook: Optional[Callable[[str], None]] = None,
    ) -> Dict[str, Any]:
        req_id = self._require_request_id(request_id)
        if not isinstance(record_id, str) or not record_id:
            raise DatasetError("validation_failed", 422, field="id", message="update 必须提供记录 id")
        if type(expected_revision) is not int or expected_revision < 1:
            raise DatasetError("revision_required", 422, field="expected_revision")

        ds_dir = self._existing_dir(dataset_id)
        resource = RESOURCE_PREFIX + dataset_id
        req_hash = _sha256_text(_canonical_json({
            "op": "update", "id": record_id, "expected_revision": expected_revision, "data": data,
        }))

        with self._locked(ds_dir, exclusive=True):
            schema = _validate_schema_definition(_read_json_file(ds_dir / "schema.json", resource))
            if schema["storage_kind"] == "append_log":
                raise DatasetError("append_only", 422, resource=resource, message="append_log 仅支持追加，禁止覆盖历史记录")
            if "update" not in schema["allowed_operations"]:
                raise DatasetError("invalid_operation", 422, resource=resource, operation="update")
            rec_doc = _read_json_file(ds_dir / "records.json", resource)
            receipts_doc = _read_json_file(ds_dir / "receipts.json", resource)
            now_ts = time.time()
            prior = self._check_and_prune_receipts(receipts_doc, principal_id, req_id, req_hash, now_ts)
            if prior is not None:
                return prior

            records = list(rec_doc.get("records") or [])
            idx = next((i for i, r in enumerate(records) if r.get("id") == record_id), None)
            if idx is None:
                raise DatasetError("record_not_found", 404, resource=resource, id=record_id)
            current = records[idx]
            cur_rev = int(current["revision"])
            if cur_rev != expected_revision:
                current_view = (
                    self._hydrate_doc_record(ds_dir, current, _body_field_id(schema), include_body=True)
                    if schema["storage_kind"] == "documents"
                    else current
                )
                raise DatasetError(
                    "revision_conflict",
                    409,
                    resource=resource,
                    id=record_id,
                    current_revision=cur_rev,
                    current_record=current_view,
                )

            patch = _validate_record_fields(schema, data, partial=True)
            doc_updates: Optional[Dict[str, Optional[str]]] = None

            if schema["storage_kind"] == "documents":
                body_field = _body_field_id(schema)
                rel = current.get("body_file") or f"docs/{record_id}.md"
                doc_path = ds_dir / rel
                if doc_path.is_symlink() or (ds_dir / "docs").is_symlink():
                    raise DatasetError("path_escape", 403, path=str(doc_path))
                live_body = doc_path.read_text(encoding="utf-8") if doc_path.is_file() else ""
                live_sha = _sha256_text(live_body)
                if body_field in patch:
                    if live_sha != current.get("body_sha256"):
                        raise DatasetError(
                            "external_file_conflict",
                            409,
                            resource=resource,
                            id=record_id,
                            current_revision=cur_rev,
                            current_body=live_body,
                            current_body_sha256=live_sha,
                            message="正文文件已被外部修改，已保留原件与草稿",
                        )
                    new_body = str(patch.pop(body_field) or "")
                    new_sha = _sha256_text(new_body)
                    doc_updates = {rel: new_body}
                else:
                    new_body = live_body
                    new_sha = current.get("body_sha256", live_sha)

                merged_meta = dict(current["fields"])
                merged_meta.update(patch)
                _validate_record_fields(schema, {**merged_meta, body_field: new_body}, partial=False)

                new_rev = cur_rev + 1
                dataset_rev = int(rec_doc.get("dataset_revision") or 0) + 1
                updated_record = {
                    **current,
                    "revision": new_rev,
                    "updated_at": _iso_now(now_ts),
                    "body_file": rel,
                    "body_sha256": new_sha,
                    "fields": merged_meta,
                }
                response_record = json.loads(json.dumps(updated_record))
                response_record["fields"][body_field] = new_body
            else:
                merged_fields = dict(current["fields"])
                merged_fields.update(patch)
                _validate_record_fields(schema, merged_fields, partial=False)

                new_rev = cur_rev + 1
                dataset_rev = int(rec_doc.get("dataset_revision") or 0) + 1
                updated_record = {
                    **current,
                    "revision": new_rev,
                    "updated_at": _iso_now(now_ts),
                    "fields": merged_fields,
                }
                response_record = updated_record

            records[idx] = updated_record
            new_rec_doc = {
                "schema_version": 1,
                "seq": int(rec_doc.get("seq") or 0),
                "dataset_revision": dataset_rev,
                "records": records,
            }
            response = {
                "ok": True,
                "resource": resource,
                "operation": "update",
                "id": record_id,
                "revision": new_rev,
                "dataset_revision": dataset_rev,
                "request_id": req_id,
                "data": response_record,
            }
            receipts_doc["receipts"][f"{principal_id}:{req_id}"] = {
                "request_hash": req_hash,
                "expires_at": now_ts + RECEIPT_TTL_SECONDS,
                "response": response,
            }
            self._commit_files_locked(
                ds_dir,
                {
                    "records.json": json.dumps(new_rec_doc, ensure_ascii=False, indent=2) + "\n",
                    "receipts.json": json.dumps(receipts_doc, ensure_ascii=False, indent=2) + "\n",
                },
                doc_updates=doc_updates,
                fault_hook=fault_hook,
            )
            return response

    def sync(
        self,
        dataset_id: str,
        data: Any,
        *,
        match_by: Any,
        principal_id: str,
        request_id: Optional[str],
        expected_revision: Optional[int] = None,
        principal: Optional[Principal] = None,
        fault_hook: Optional[Callable[[str], None]] = None,
    ) -> Dict[str, Any]:
        """Exact-match upsert by business keys: 0 matches creates, 1 updates in place, >1 stops.

        Matching is deliberately exact and does not claim a database uniqueness
        constraint; concurrent writers are serialized by the dataset lock.
        """
        req_id = self._require_request_id(request_id)
        if isinstance(match_by, str):
            raw_match = [match_by]
        elif isinstance(match_by, list):
            raw_match = match_by
        else:
            raise DatasetError("validation_failed", 422, field="match_by", message="sync 必须提供 match_by 字段列表")
        if not raw_match or any(not isinstance(k, str) or not k.strip() for k in raw_match):
            raise DatasetError("validation_failed", 422, field="match_by", message="match_by 必须是非空字段名数组")
        match_fields = [k.strip() for k in raw_match]
        if len(set(match_fields)) != len(match_fields):
            raise DatasetError("validation_failed", 422, field="match_by", message="match_by 字段不能重复")
        if expected_revision is not None and (type(expected_revision) is not int or expected_revision < 1):
            raise DatasetError("revision_required", 422, field="expected_revision")

        ds_dir = self._existing_dir(dataset_id)
        resource = RESOURCE_PREFIX + dataset_id
        req_hash = _sha256_text(_canonical_json({
            "op": "sync", "match_by": match_fields, "data": data,
            "expected_revision": expected_revision,
        }))

        with self._locked(ds_dir, exclusive=True):
            schema = _validate_schema_definition(_read_json_file(ds_dir / "schema.json", resource))
            if schema["storage_kind"] != "records":
                raise DatasetError("invalid_operation", 422, resource=resource, operation="sync",
                                   message="sync 仅支持 records 形态数据集")
            if "sync" not in schema["allowed_operations"]:
                raise DatasetError("invalid_operation", 422, resource=resource, operation="sync")
            by_id = {f["id"]: f for f in schema["fields"]}
            unknown_match = [k for k in match_fields if k not in by_id or by_id[k].get("archived")]
            if unknown_match:
                raise DatasetError("validation_failed", 422, field="match_by",
                                   errors=[{"path": f"/match_by/{k}", "message": "字段不存在或已归档"} for k in unknown_match])
            rec_doc = _read_json_file(ds_dir / "records.json", resource)
            receipts_doc = _read_json_file(ds_dir / "receipts.json", resource)
            now_ts = time.time()
            prior = self._check_and_prune_receipts(receipts_doc, principal_id, req_id, req_hash, now_ts)
            if prior is not None:
                return prior

            fields = _validate_record_fields(schema, data, partial=True)
            missing_match = [k for k in match_fields if k not in fields]
            if missing_match:
                raise DatasetError(
                    "validation_failed", 422, field="match_by",
                    errors=[{"path": f"/data/{k}", "message": "sync 必须提供匹配键字段"} for k in missing_match],
                )

            records = list(rec_doc.get("records") or [])
            matched: List[tuple[int, Dict[str, Any]]] = []
            for idx, rec in enumerate(records):
                rec_fields = rec.get("fields") or {}
                if all(
                    k in rec_fields
                    and _canonical_json(rec_fields.get(k)) == _canonical_json(fields[k])
                    for k in match_fields
                ):
                    matched.append((idx, rec))

            if len(matched) > 1:
                candidates = [rec for _, rec in matched]
                raise DatasetError(
                    "ambiguous_match", 409, resource=resource,
                    match_by=match_fields, match_count=len(candidates), matches=candidates,
                    message="匹配到多条记录，请补充匹配键后重试；未写入任何更改",
                )

            now_iso = _iso_now(now_ts)
            doc_updates: Optional[Dict[str, Optional[str]]] = None
            if not matched:
                full_fields = _validate_record_fields(schema, data, partial=False)
                self._validate_refs(schema, full_fields, principal)
                seq = int(rec_doc.get("seq") or 0) + 1
                dataset_rev = int(rec_doc.get("dataset_revision") or 0) + 1
                rec_id = f"rec-{seq:04d}"
                record = {
                    "id": rec_id,
                    "revision": 1,
                    "created_at": now_iso,
                    "updated_at": now_iso,
                    "fields": full_fields,
                }
                records.append(record)
                new_rec_doc = {
                    "schema_version": 1,
                    "seq": seq,
                    "dataset_revision": dataset_rev,
                    "records": records,
                }
                response = {
                    "ok": True,
                    "resource": resource,
                    "operation": "sync",
                    "action": "created",
                    "created": True,
                    "updated": False,
                    "id": rec_id,
                    "revision": 1,
                    "dataset_revision": dataset_rev,
                    "request_id": req_id,
                    "match_by": match_fields,
                    "matches": 0,
                    "changed_fields": [fid for fid in fields if fid in full_fields],
                    "data": record,
                }
                file_updates: Dict[str, Optional[str]] = {
                    "records.json": json.dumps(new_rec_doc, ensure_ascii=False, indent=2) + "\n",
                }
            else:
                idx, current = matched[0]
                cur_rev = int(current["revision"])
                if expected_revision is not None and cur_rev != expected_revision:
                    raise DatasetError(
                        "revision_conflict",
                        409,
                        resource=resource,
                        id=current.get("id"),
                        current_revision=cur_rev,
                        current_record=current,
                    )
                changed_fields = [
                    fid for fid in fields
                    if _canonical_json(fields[fid]) != _canonical_json((current.get("fields") or {}).get(fid))
                ]
                if not changed_fields:
                    response = {
                        "ok": True,
                        "resource": resource,
                        "operation": "sync",
                        "action": "unchanged",
                        "created": False,
                        "updated": False,
                        "id": current.get("id"),
                        "revision": cur_rev,
                        "dataset_revision": int(rec_doc.get("dataset_revision") or 0),
                        "request_id": req_id,
                        "match_by": match_fields,
                        "matches": 1,
                        "changed_fields": [],
                        "data": current,
                    }
                    receipts_doc["receipts"][f"{principal_id}:{req_id}"] = {
                        "request_hash": req_hash,
                        "expires_at": now_ts + RECEIPT_TTL_SECONDS,
                        "response": response,
                    }
                    self._commit_files_locked(
                        ds_dir,
                        {"receipts.json": json.dumps(receipts_doc, ensure_ascii=False, indent=2) + "\n"},
                        fault_hook=fault_hook,
                    )
                    return response

                merged_fields = dict(current.get("fields") or {})
                for fid in changed_fields:
                    merged_fields[fid] = fields[fid]
                merged_fields = _validate_record_fields(schema, merged_fields, partial=False)
                new_rev = cur_rev + 1
                dataset_rev = int(rec_doc.get("dataset_revision") or 0) + 1
                updated_record = {
                    **current,
                    "revision": new_rev,
                    "updated_at": now_iso,
                    "fields": merged_fields,
                }
                records[idx] = updated_record
                new_rec_doc = {
                    "schema_version": 1,
                    "seq": int(rec_doc.get("seq") or 0),
                    "dataset_revision": dataset_rev,
                    "records": records,
                }
                response = {
                    "ok": True,
                    "resource": resource,
                    "operation": "sync",
                    "action": "updated",
                    "created": False,
                    "updated": True,
                    "id": updated_record.get("id"),
                    "revision": new_rev,
                    "dataset_revision": dataset_rev,
                    "request_id": req_id,
                    "match_by": match_fields,
                    "matches": 1,
                    "changed_fields": changed_fields,
                    "data": updated_record,
                }
                file_updates = {
                    "records.json": json.dumps(new_rec_doc, ensure_ascii=False, indent=2) + "\n",
                }

            receipts_doc["receipts"][f"{principal_id}:{req_id}"] = {
                "request_hash": req_hash,
                "expires_at": now_ts + RECEIPT_TTL_SECONDS,
                "response": response,
            }
            file_updates["receipts.json"] = json.dumps(receipts_doc, ensure_ascii=False, indent=2) + "\n"
            self._commit_files_locked(ds_dir, file_updates, doc_updates=doc_updates, fault_hook=fault_hook)
            return response

    def delete(
        self,
        dataset_id: str,
        record_id: Optional[str],
        expected_revision: Optional[int],
        *,
        principal_id: str,
        request_id: Optional[str],
        fault_hook: Optional[Callable[[str], None]] = None,
    ) -> Dict[str, Any]:
        req_id = self._require_request_id(request_id)
        if not isinstance(record_id, str) or not record_id:
            raise DatasetError("validation_failed", 422, field="id", message="delete 必须提供记录 id")
        if type(expected_revision) is not int or expected_revision < 1:
            raise DatasetError("revision_required", 422, field="expected_revision")

        ds_dir = self._existing_dir(dataset_id)
        resource = RESOURCE_PREFIX + dataset_id
        req_hash = _sha256_text(_canonical_json({
            "op": "delete", "id": record_id, "expected_revision": expected_revision,
        }))

        with self._locked(ds_dir, exclusive=True):
            schema = _validate_schema_definition(_read_json_file(ds_dir / "schema.json", resource))
            if schema["storage_kind"] == "append_log":
                raise DatasetError("append_only", 422, resource=resource, message="append_log 仅支持追加，禁止删除历史记录")
            if "delete" not in schema["allowed_operations"]:
                raise DatasetError("invalid_operation", 422, resource=resource, operation="delete")
            rec_doc = _read_json_file(ds_dir / "records.json", resource)
            receipts_doc = _read_json_file(ds_dir / "receipts.json", resource)
            now_ts = time.time()
            prior = self._check_and_prune_receipts(receipts_doc, principal_id, req_id, req_hash, now_ts)
            if prior is not None:
                return prior

            records = list(rec_doc.get("records") or [])
            idx = next((i for i, r in enumerate(records) if r.get("id") == record_id), None)
            if idx is None:
                raise DatasetError("record_not_found", 404, resource=resource, id=record_id)
            current = records[idx]
            cur_rev = int(current["revision"])
            if cur_rev != expected_revision:
                raise DatasetError(
                    "revision_conflict",
                    409,
                    resource=resource,
                    id=record_id,
                    current_revision=cur_rev,
                    current_record=current,
                )

            self._ensure_not_referenced(resource, record_id)

            deleted = records.pop(idx)
            doc_updates: Optional[Dict[str, Optional[str]]] = None
            if schema["storage_kind"] == "documents":
                rel = deleted.get("body_file") or f"docs/{record_id}.md"
                doc_updates = {rel: None}

            dataset_rev = int(rec_doc.get("dataset_revision") or 0) + 1
            new_rec_doc = {
                "schema_version": 1,
                "seq": int(rec_doc.get("seq") or 0),
                "dataset_revision": dataset_rev,
                "records": records,
            }
            response = {
                "ok": True,
                "resource": resource,
                "operation": "delete",
                "id": record_id,
                "revision": cur_rev,
                "dataset_revision": dataset_rev,
                "request_id": req_id,
                "data": deleted,
            }
            receipts_doc["receipts"][f"{principal_id}:{req_id}"] = {
                "request_hash": req_hash,
                "expires_at": now_ts + RECEIPT_TTL_SECONDS,
                "response": response,
            }
            self._commit_files_locked(
                ds_dir,
                {
                    "records.json": json.dumps(new_rec_doc, ensure_ascii=False, indent=2) + "\n",
                    "receipts.json": json.dumps(receipts_doc, ensure_ascii=False, indent=2) + "\n",
                },
                doc_updates=doc_updates,
                fault_hook=fault_hook,
            )
            return response
