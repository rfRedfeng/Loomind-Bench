"""三份配置的事务提交。

一个页面的结构散在三个文件里：page.json（有什么组件）、binding.json（数据
怎么接）、layout.json（放哪里）。加一个组件要同时改三份，中途失败就会留下
「组件存在但无位置」或「位置指向不存在的组件」这种半截状态。

单个文件的原子替换保证不了一个文件的原子性，所以这里用一个最小的补偿式事务：

    .lock        页面级排它锁，读到提交之间别人进不来
    .backup/     提交前把三份的当前内容存一份
    .txn         提交开始标记，内容是三份的目标 hash

提交流程：

    备份 → 写 .txn → 依次写三份 → 删 .txn

任一步失败就用 .backup/ 还原并删掉 .txn。进程被杀导致 .txn 残留时，下一次
操作这个页面（或服务启动时）会发现并从 .backup/ 还原。

不引入事务服务，也不引入新数据库：三份都是小文件，备份成本可以忽略。
"""
from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

FILES = ("page.json", "binding.json", "layout.json")
ALL_FILES = ("app.json", *FILES)
LOCK_NAME = ".lock"
BACKUP_DIR = ".backup"
TXN_NAME = ".txn"


class TxnError(Exception):
    def __init__(self, reason: str, message: str, detail: Any = None):
        super().__init__(message)
        self.reason = reason
        self.message = message
        self.detail = detail

    def as_dict(self) -> Dict[str, Any]:
        out = {"ok": False, "reason": self.reason, "message": self.message}
        if self.detail is not None:
            out["detail"] = self.detail
        return out


# ── 锁 ───────────────────────────────────────────────────────────────────────


@contextlib.contextmanager
def page_lock(pages_dir: Path, page_id: str) -> Iterator[None]:
    """同一次操作的排它锁。锁文件放在页面目录里，跟着页面走。"""
    if not isinstance(page_id, str) or not re.fullmatch(r'[a-z][a-z0-9_-]{0,39}', page_id):
        raise TxnError('not_found', '无效页面 ID')
    d = pages_dir / page_id
    d.mkdir(parents=True, exist_ok=True)
    with (d / LOCK_NAME).open("a") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


# ── 读 ───────────────────────────────────────────────────────────────────────


def read_state(pages_dir: Path, page_id: str) -> Dict[str, Optional[Dict[str, Any]]]:
    """读三份。不存在记 None，不编造空对象。"""
    d = pages_dir / page_id
    out: Dict[str, Optional[Dict[str, Any]]] = {}
    for name in FILES:
        p = d / name
        if not p.exists():
            out[name] = None
            continue
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise TxnError("bad_file", "%s 不是合法 JSON：%s" % (name, exc))
        except OSError as exc:
            raise TxnError("bad_file", "%s 读不了：%s" % (name, exc))
        if not isinstance(raw, dict):
            raise TxnError("bad_file", "%s 顶层必须是对象" % name)
        out[name] = raw
    return out


# ── 写 ───────────────────────────────────────────────────────────────────────


def _digest(payload: Optional[Dict[str, Any]]) -> str:
    if payload is None:
        return "-"
    blob = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def _atomic_write(path: Path, text: str) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def backup_state(pages_dir: Path, page_id: str) -> Path:
    """把三份当前内容存到 .backup/。不存在的写空标记。"""
    d = pages_dir / page_id
    bdir = d / BACKUP_DIR
    bdir.mkdir(parents=True, exist_ok=True)
    for name in ALL_FILES:
        src = d / name
        dst = bdir / name
        if src.exists():
            dst.write_bytes(src.read_bytes())
        elif dst.exists():
            dst.unlink()
    (bdir / "OK").write_text("1", encoding="utf-8")
    return bdir


def restore_backup(pages_dir: Path, page_id: str) -> List[str]:
    """从 .backup/ 还原。返回还原了哪些文件。"""
    d = pages_dir / page_id
    bdir = d / BACKUP_DIR
    if not (bdir / "OK").exists():
        return []
    restored: List[str] = []
    for name in ALL_FILES:
        b = bdir / name
        target = d / name
        if b.exists():
            target.write_bytes(b.read_bytes())
            restored.append(name)
        elif target.exists():
            target.unlink()
            restored.append(name + "（删除）")
    return restored


def commit_state(
    pages_dir: Path,
    page_id: str,
    new_state: Dict[str, Optional[Dict[str, Any]]],
) -> None:
    """备份 → 打标记 → 依次写 → 删标记。失败还原后抛出。"""
    d = pages_dir / page_id
    backup_state(pages_dir, page_id)

    txn = d / TXN_NAME
    marker = {
        "page": page_id,
        "target": {name: _digest(new_state.get(name)) for name in ALL_FILES if name in new_state or name in FILES},
        "files": [name for name in ALL_FILES if new_state.get(name) is not None],
    }
    _atomic_write(txn, json.dumps(marker, ensure_ascii=False, indent=2))

    try:
        for name in ALL_FILES:
            if name not in FILES and name not in new_state:
                continue
            payload = new_state.get(name)
            if payload is None:
                (d / name).unlink(missing_ok=True)
                continue
            _atomic_write(
                d / name,
                json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            )
    except Exception as exc:
        restored = restore_backup(pages_dir, page_id)
        txn.unlink(missing_ok=True)
        raise TxnError(
            "commit_failed",
            "写入失败，已回滚：%s" % exc,
            {"restored": restored},
        ) from exc

    txn.unlink(missing_ok=True)


# ── 中断恢复 ─────────────────────────────────────────────────────────────────


def recover(pages_dir: Path, page_id: str) -> Optional[Dict[str, Any]]:
    """发现残留的 .txn 就回滚。返回恢复信息，没做事返回 None。"""
    d = pages_dir / page_id
    txn = d / TXN_NAME
    if not txn.exists():
        return None
    restored = restore_backup(pages_dir, page_id)
    txn.unlink(missing_ok=True)
    return {
        "recovered": True,
        "page": page_id,
        "restored": restored,
        "message": "发现未完成的提交，已恢复到上一次有效配置。",
    }


def recover_all(pages_dir: Path) -> List[Dict[str, Any]]:
    """服务启动时扫一遍所有页面目录。"""
    out: List[Dict[str, Any]] = []
    if not pages_dir.exists():
        return out
    for entry in sorted(pages_dir.iterdir()):
        if not entry.is_dir():
            continue
        try:
            with page_lock(pages_dir, entry.name):
                info = recover(pages_dir, entry.name)
            if info:
                out.append(info)
        except OSError:
            continue
    return out


# ── 一次完整的改动 ───────────────────────────────────────────────────────────


def mutate(
    pages_dir: Path,
    page_id: str,
    mutate_fn: Callable[[Dict[str, Optional[Dict[str, Any]]]], Dict[str, Optional[Dict[str, Any]]]],
    validate_fn: Optional[Callable[[Dict[str, Optional[Dict[str, Any]]]], None]] = None,
    expected_revision: Optional[str] = None,
) -> Dict[str, Any]:
    """在锁内读三份 → 生成新的三份 → 校验 → 提交。

    mutate_fn 拿到当前状态，返回新的状态；不需要改的文件可以原样放回。
    validate_fn 抛异常就中止，不写盘。
    """
    with page_lock(pages_dir, page_id):
        info = recover(pages_dir, page_id)
        current = read_state(pages_dir, page_id)
        if expected_revision is not None:
            from .page_editor import revision
            if revision(pages_dir, page_id, current) != expected_revision:
                raise TxnError('conflict', '配置版本冲突，请重新读取后再修改')
        new_state = mutate_fn(current)

        if validate_fn is not None:
            try:
                validate_fn(new_state)
            except TxnError:
                raise
            except Exception as exc:
                raise TxnError(
                    "invalid_config",
                    getattr(exc, "message", None) or str(exc),
                    getattr(exc, "detail", None),
                ) from exc

        commit_state(pages_dir, page_id, new_state)
        result: Dict[str, Any] = {"ok": True, "page": page_id}
        if info:
            result["recovered"] = info
        return result
