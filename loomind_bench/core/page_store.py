"""The one place page data and layouts are read or written.

Every entry point — MCP tools, HTTP API, CLI, external SDK — goes through this
module. Nothing else may touch ``site_kv['page:<id>']`` or a page's
``layout.json``. That is what makes validation and version checks enforceable
instead of decorative.

Two kinds of objects, stored differently on purpose:

    data     business content      SQLite  site_kv, key = page:<id>
    layout   where things sit      file    instance/pages/<id>/layout.json

Data changes constantly and needs transactional version checks; layout changes
rarely and benefits from being diffable in git. Keeping them apart is what stops
an agent's data write from clobbering a user's arrangement.
"""

from __future__ import annotations

import json
from contextlib import contextmanager
import fcntl
import os
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

try:
    import jsonschema
except ImportError:  # pragma: no cover - surfaced as a clear error below
    jsonschema = None

from loomind_bench.core import page_files
from loomind_bench.core.db import iso_from_ts
from loomind_bench.core.data_shape import shape_of as _shape
from . import regions as region_layout
from loomind_bench.core.layout import LayoutError, check_layout


class PageError(Exception):
    """Rejection with a machine-readable reason plus a human-readable message."""

    def __init__(self, reason: str, message: str, errors: Optional[List[Dict[str, Any]]] = None):
        self.reason = reason
        self.message = message
        self.errors = errors or []
        super().__init__(message)

    def as_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {"ok": False, "reason": self.reason, "message": self.message}
        if self.errors:
            out["errors"] = self.errors
        return out


def _atomic_write(path: Path, text: str) -> None:
    """Write via a temp file in the same directory, then replace.

    A crash mid-write leaves the previous file intact instead of a truncated one.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


class PageStore:
    def __init__(self, db: Any, pages_dir: Path):
        self.db = db
        self.pages_dir = Path(pages_dir)

    # ── discovery ────────────────────────────────────────────────────────────

    def page_dirs(self) -> List[Path]:
        """Every ``instance/pages/<id>/`` that has a page.json."""
        if not self.pages_dir.exists():
            return []
        return sorted(
            p for p in self.pages_dir.iterdir()
            if not p.name.startswith(".") and p.is_dir() and (p / "page.json").exists()
        )

    def defs(self) -> List[Dict[str, Any]]:
        from loomind_bench.core.page_runtime import definitions
        return definitions(self.pages_dir)

    def get_def(self, page_id: str) -> Dict[str, Any]:
        for rec in self.defs():
            if rec["id"] == page_id:
                return rec
        raise PageError("not_found", "页面 %r 不存在" % page_id)

    # ── data ─────────────────────────────────────────────────────────────────

    def _data_key(self, page_id: str) -> str:
        return "page:%s" % page_id

    def read_data(self, page_id: str, locale: Any = None) -> Dict[str, Any]:
        rec = self.get_def(page_id)
        from loomind_bench.core.page_runtime import business_data, has_business_view
        if has_business_view(page_id):
            data = business_data(page_id, self.db, self.db.config, locale)
            return {'data': data, 'revision': 0, 'shape': _shape(data), 'schema': rec['schema']}
        key = self._data_key(page_id)
        row = self._kv_row(key)
        if row is None:
            path = Path(rec['path']).parent / 'data.json'
            data = json.loads(path.read_text(encoding='utf-8')) if Path(rec['path']).name == 'page.json' and path.exists() else rec.get('data', {})
            return {"data": data, "revision": 0, "shape": _shape(data), "schema": rec['schema']}
        return {
            "data": row["value"],
            "revision": row["revision"],
            "shape": _shape(row["value"]),
            "updated": row["updated_at"],
            "schema": rec["schema"],
        }

    def _kv_row(self, key: str) -> Optional[Dict[str, Any]]:
        with self.db._connect() as conn:
            row = conn.execute(
                "SELECT value_json, updated_at, revision FROM site_kv WHERE key = ?",
                (key,),
            ).fetchone()
        if row is None:
            return None
        try:
            value = json.loads(row["value_json"])
        except (TypeError, json.JSONDecodeError):
            value = {}
        return {"value": value, "updated_at": row["updated_at"], "revision": row["revision"]}

    def write_data(
        self,
        page_id: str,
        data: Any,
        revision: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Validate against the page schema, then write with a version check.

        A revision is mandatory, including 0 for first creation. The version
        check and replacement run in one SQLite write transaction.
        """
        rec = self.get_def(page_id)
        from loomind_bench.core.page_runtime import has_business_view
        if has_business_view(page_id):
            raise PageError('read_only', '内置页面通过原有业务操作维护数据')
        if (self.pages_dir / page_id / 'app.json').exists():
            raise PageError('read_only', '该应用的数据由独立数据集管理，请使用对应资源操作接口')
        if type(revision) is not int or revision < 0:
            raise PageError('revision_required', '写入必须提供读取的 revision，首次创建使用 0')
        schema = rec.get("schema") or {}

        if schema:
            if jsonschema is None:
                raise PageError(
                    "missing_dependency",
                    "写入需要 jsonschema，请先安装（pip install jsonschema）",
                )
            try:
                jsonschema.validate(instance=data, schema=schema)
            except jsonschema.SchemaError as exc:
                raise PageError('bad_schema', str(exc.message))
            except jsonschema.ValidationError as exc:
                path = "/".join(str(p) for p in exc.absolute_path) or "(root)"
                raise PageError(
                    "schema_violation",
                    "数据不符合 page.json 的 schema：%s — %s" % (path, exc.message),
                    errors=[{
                        "path": path,
                        "expected": str(exc.validator),
                        "actual": repr(exc.instance)[:120],
                    }],
                )

        key = self._data_key(page_id)
        now = iso_from_ts(None)

        with self.db._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            with conn:
                current = conn.execute(
                    "SELECT revision FROM site_kv WHERE key = ?", (key,)
                ).fetchone()

                if current is None:
                    if revision not in (None, 0):
                        raise PageError(
                            "conflict",
                            "页面 %r 还没有数据，无法基于 revision %s 写入" % (page_id, revision),
                        )
                    conn.execute(
                        "INSERT INTO site_kv (key, value_json, updated_at, revision) "
                        "VALUES (?, ?, ?, 1)",
                        (key, json.dumps(data, ensure_ascii=False), now),
                    )
                    new_rev = 1
                else:
                    stored = current["revision"]
                    if revision is not None and revision != stored:
                        raise PageError(
                            "conflict",
                            "版本不一致：你基于 revision %s，当前是 %s。请重新读取后再写。"
                            % (revision, stored),
                        )
                    new_rev = stored + 1
                    conn.execute(
                        "UPDATE site_kv SET value_json = ?, updated_at = ?, revision = ? "
                        "WHERE key = ?",
                        (json.dumps(data, ensure_ascii=False), now, new_rev, key),
                    )

        self.db._publish("page_data", {"page_id": page_id, "revision": new_rev})
        return {
            "ok": True,
            "page": page_id,
            "revision": new_rev,
            "shape": _shape(data),
            "updated": now,
        }

    # ── layout ───────────────────────────────────────────────────────────────

    def _layout_path(self, page_id: str) -> Path:
        return self.pages_dir / page_id / "layout.json"

    def read_layout(self, page_id: str) -> Dict[str, Any]:
        from loomind_bench.core.page_runtime import BUILTIN_DIR
        rec = self.get_def(page_id)
        path = self._layout_path(page_id)
        if not path.exists():
            default = Path(rec['path']).parent / 'layout.json'
            if not default.exists() or default == path:
                default = BUILTIN_DIR / page_id / 'layout.json'
            if default.exists() and default != path:
                raw = json.loads(default.read_text(encoding='utf-8'))
                raw['revision'] = '0'
                normalized = region_layout.normalize(raw)
                if normalized['desktop'] and not normalized['mobile']:
                    normalized['mobile'] = region_layout.derive_mobile_regions(normalized['desktop'])
                return {
                    "layout": normalized,
                    "revision": 0,
                    "source": "builtin",
                    "builtinRevision": raw.get("revision", 0),
                }
            from loomind_bench.core.layout import auto_place, stack_layout
            flat = dict(revision='0',
                        desktop=auto_place(rec['components']),
                        mobile=stack_layout(rec['components']))
            return {"layout": region_layout.normalize(flat), "revision": 0}
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise PageError("bad_layout", "layout.json 不是合法 JSON：%s" % exc)
        # 磁盘上可能是旧的平结构；统一成区域结构再往上给。
        normalized = region_layout.normalize(raw)
        if normalized['desktop'] and not normalized['mobile']:
            normalized['mobile'] = region_layout.derive_mobile_regions(normalized['desktop'])
        return {
            "layout": normalized,
            "revision": int(raw.get("revision") or 0),
            "source": "instance",
            "basedOn": raw.get("basedOn"),
        }

    def write_layout(self, page_id, layout, revision=None):
        self.get_def(page_id)
        if type(revision) is not int or revision < 0:
            raise PageError('revision_required', '保存布局必须提供读取的 revision')
        path = self._layout_path(page_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        with (path.parent / '.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                return self._write_layout_locked(page_id, layout, revision)
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)

    def _write_layout_locked(
        self,
        page_id: str,
        layout: Dict[str, Any],
        revision: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Validate every breakpoint, then replace the file atomically.

        A layout the grid engine would refuse to render is refused here — the
        user should never see two cards stacked on top of each other because an
        agent miscounted columns.
        """
        rec = self.get_def(page_id)
        from .page_editor import effective_components
        from .component_registry import ComponentRegistry
        components = effective_components(rec.get("components") or [], ComponentRegistry(components_dir=self.pages_dir.parent / "components"))

        if not isinstance(layout, dict):
            raise PageError("bad_layout", "layout 必须是一个对象")

        # basedOn records which packaged revision this layout started from, so a
        # later upgrade can tell the user their arrangement is behind.
        if set(layout) - {'revision', 'desktop', 'mobile', 'basedOn'} or not all(k in layout for k in ('desktop', 'mobile')):
            raise PageError('bad_layout', '布局必须包含 desktop 和 mobile，且只允许这两个断点')
        problems: List[Dict[str, Any]] = []
        checked = False
        for bp, boxes in layout.items():
            if bp in ("revision", "version", "basedOn"):
                continue
            if not isinstance(boxes, list):
                problems.append({
                    "rule": "bad-breakpoint",
                    "message": "%r 必须是数组" % bp,
                    "fix": "使用 {\"desktop\": [...], \"mobile\": [...]}",
                })
                continue
            checked = True
            # 区域结构：grid 区域内部仍走原来的二维校验，columns 区域只查
            # 列宽、重复、尺寸上下限。平数组在 normalize 后也会变成单个区域。
            normalized = region_layout.normalize({bp: boxes})[bp]
            problems.extend(region_layout.check_regions(components, normalized, bp))
            missing = {c['id'] for c in components} - set(region_layout.box_ids(normalized))
            if missing:
                problems.append({'rule':'missing-component', 'message':'%s 缺少组件：%s；请显式隐藏或删除展示实例' % (bp, ', '.join(sorted(missing)))})

        if not checked:
            problems.append({
                "rule": "empty-layout",
                "message": "layout 里没有任何断点",
                "fix": "至少要有 \"desktop\"",
            })

        if problems:
            raise LayoutError(problems)

        path = self._layout_path(page_id)
        current_rev = 0
        if path.exists():
            try:
                current_rev = int(json.loads(path.read_text(encoding="utf-8")).get("revision") or 0)
            except (json.JSONDecodeError, OSError):
                current_rev = 0

        if revision is not None and revision != current_rev:
            raise PageError(
                "conflict",
                "布局版本不一致：你基于 %s，当前是 %s。请重新读取后再写。"
                % (revision, current_rev),
            )

        new_rev = current_rev + 1
        payload = dict(layout)
        payload["revision"] = str(new_rev)

        # 第一次落到 instance 时记住内置那份的 revision。用户只是拖了布局，
        # page.json 和 binding.json 仍然跟着框架走，改动内置布局时前端能据此
        # 提示「你的布局基于旧版本」。
        if not path.exists() and 'basedOn' not in payload:
            builtin_layout = Path(rec['path']).parent / 'layout.json'
            if builtin_layout.exists():
                try:
                    payload['basedOn'] = str(
                        json.loads(builtin_layout.read_text(encoding='utf-8')).get('revision', 0)
                    )
                except (json.JSONDecodeError, OSError):
                    pass

        # 只用了一个 grid 区域的页面，磁盘上保持旧的平结构，不因为一次保存
        # 就把文件形状换掉。
        on_disk = region_layout.flatten(region_layout.normalize(payload))
        _atomic_write(path, json.dumps(on_disk, ensure_ascii=False, indent=2) + "\n")

        return {"ok": True, "page": page_id, "revision": new_rev, "path": str(path)}

    # ── convenience ──────────────────────────────────────────────────────────

    def summary(self) -> List[Dict[str, Any]]:
        """What ``loomind_pages()`` shows: purpose, shape, freshness."""
        out = []
        for rec in self.defs():
            try:
                data = self.read_data(rec["id"])
                shape = data["shape"]
                updated = data.get("updated") or ""
            except PageError:
                shape = "error"
                updated = ""
            out.append({
                "id": rec["id"],
                "label": rec["label"].get("zh-CN") or next(iter(rec["label"].values()), rec["id"]),
                "route": rec["route"],
                "purpose": rec.get("purpose", ""),
                "when": rec.get("when", ""),
                "components": len(rec.get("components") or []),
                "shape": shape,
                "updated": updated,
            })
        return out
