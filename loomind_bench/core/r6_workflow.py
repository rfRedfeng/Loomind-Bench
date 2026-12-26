"""R6 workflow graph parsing (restricted Mermaid Flowchart + JSON), validation, diffing, and resource scope matching."""
from __future__ import annotations

import re
import hashlib
from copy import deepcopy
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple
from zoneinfo import ZoneInfo

SCHEMA_VERSION = 1
MAX_NODES = 100
MAX_EDGES = 300
MAX_INPUT_BYTES = 256 * 1024
MAX_LINE_CHARS = 512

REQUIRES_VALUES = frozenset({"submitted", "verified", "accepted"})
SCOPE_NAMESPACES = frozenset({"repo", "device", "release", "db", "api", "doc", "artifact", "scope"})

_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,31}$")
_WORKFLOW_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$")
_RESERVED_IDS = frozenset({"end", "subgraph", "flowchart", "graph", "style", "class", "classdef", "linkstyle", "click"})
_NODE_LINE_RE = re.compile(r'^([A-Za-z][A-Za-z0-9_-]{0,31})\s*\[\s*"([^"<>]*)"\s*\]\s*$')
_EDGE_LINE_RE = re.compile(r"^([A-Za-z][A-Za-z0-9_-]{0,31})\s*-->\s*([A-Za-z][A-Za-z0-9_-]{0,31})\s*$")
_HEADER_RE = re.compile(r"^flowchart\s+(LR|TD)\s*$")
_FORBIDDEN_SNIPPETS = (
    "%%{", "<script", "<img", "<a ", "<div", "<span", "javascript:", "http://", "https://",
    "click ", "style ", "classDef ", "class ", "linkStyle ", "subgraph ", "-->|", "-.->", "==>", "---",
)


class WorkflowError(Exception):
    """Structured workflow validation error with code, locations, and repair hints."""

    def __init__(self, code: str, message: str, status: int = 422,
                 errors: Optional[List[Dict[str, Any]]] = None,
                 **extra: Any) -> None:
        self.code = code
        self.message = message
        self.status = status
        self.errors = errors or []
        self.extra = extra
        super().__init__(message)

    def as_dict(self) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "ok": False,
            "reason": self.code,
            "code": self.code,
            "status": self.status,
            "message": self.message,
        }
        if self.errors:
            payload["errors"] = self.errors
        payload.update(self.extra)
        return payload


def validate_workflow_id(workflow_id: str) -> str:
    value = str(workflow_id or "").strip()
    if not value or not _WORKFLOW_ID_RE.match(value):
        raise WorkflowError(
            "invalid_workflow_id",
            "workflow_id 必须是 1-64 位字母、数字、点、短横线或下划线",
            errors=[{"path": "/workflow_id", "message": "invalid identifier"}],
        )
    return value


def validate_task_id(task_id: str) -> str:
    value = str(task_id or "").strip()
    if not value or not _ID_RE.match(value) or value.lower() in _RESERVED_IDS:
        raise WorkflowError(
            "invalid_task_id",
            f"无效的任务 ID: {task_id!r}",
            errors=[{"path": "/task_id", "message": "must start with a letter, 1-32 chars, not reserved"}],
        )
    return value


def _check_input_size(raw: str) -> int:
    size = len(raw.encode("utf-8"))
    if size > MAX_INPUT_BYTES:
        raise WorkflowError(
            "input_too_large",
            f"输入大小 {size} 字节，超出上限 {MAX_INPUT_BYTES} 字节",
            actual_bytes=size,
            max_bytes=MAX_INPUT_BYTES,
            limit=MAX_INPUT_BYTES,
        )
    return size


def parse_mermaid_flowchart(diagram: str) -> Dict[str, Any]:
    """Parse the restricted Loomind Mermaid Flowchart dialect.

    Supported syntax:
      - Header: `flowchart LR` or `flowchart TD`
      - Node: `ID["plain text title"]`
      - Edge: `FROM --> TO`
      - Blank lines

    Rejects shorthand chains, subgraphs, directives, HTML, styles, dotted/thick arrows,
    duplicate node definitions, undeclared endpoints, and reserved identifiers.
    """
    if not isinstance(diagram, str):
        raise WorkflowError("invalid_mermaid", "diagram 必须是 UTF-8 字符串")
    _check_input_size(diagram)

    lines = diagram.splitlines()
    direction: Optional[str] = None
    tasks: List[Dict[str, Any]] = []
    task_ids: Set[str] = set()
    edges: List[Dict[str, Any]] = []
    edge_keys: Set[Tuple[str, str]] = set()
    errors: List[Dict[str, Any]] = []

    for idx, raw_line in enumerate(lines, start=1):
        if len(raw_line) > MAX_LINE_CHARS:
            errors.append({
                "line": idx, "code": "line_too_long",
                "message": f"第 {idx} 行超过 {MAX_LINE_CHARS} 字符",
                "hint": "请拆分为多行短声明",
            })
            continue
        stripped = raw_line.strip()
        if not stripped:
            continue
        if stripped.startswith("---"):
            errors.append({
                "line": idx, "code": "unsupported_syntax",
                "message": "不支持 frontmatter 或虚线语法",
                "hint": "请移除前置配置，每行仅保留 `ID[\"标题\"]` 或 `A --> B`",
            })
            continue
        if direction is None:
            m_hdr = _HEADER_RE.match(stripped)
            if not m_hdr:
                errors.append({
                    "line": idx, "code": "missing_header",
                    "message": "首行必须是 `flowchart LR` 或 `flowchart TD`",
                    "hint": "请将图头改为 `flowchart LR` 或 `flowchart TD`",
                })
                direction = "INVALID"
                continue
            direction = m_hdr.group(1)
            continue

        lowered = stripped.lower()
        bad = next((tok for tok in _FORBIDDEN_SNIPPETS if tok.lower() in lowered), None)
        if bad is not None:
            errors.append({
                "line": idx, "code": "unsupported_syntax",
                "message": f"不支持的 Mermaid 语法片段: {bad.strip()}",
                "hint": "仅支持纯文本节点 `ID[\"标题\"]` 与单条有向边 `A --> B`",
            })
            continue

        # Reject chained arrows like A --> B --> C
        if stripped.count("-->") > 1:
            errors.append({
                "line": idx, "code": "chained_edge_unsupported",
                "message": "不支持串联简写 `A --> B --> C`",
                "hint": "请拆分为单独行：`A --> B` 与 `B --> C`",
            })
            continue

        m_node = _NODE_LINE_RE.match(stripped)
        if m_node:
            tid, title = m_node.group(1), m_node.group(2).strip()
            if tid.lower() in _RESERVED_IDS:
                errors.append({
                    "line": idx, "code": "reserved_id",
                    "message": f"任务 ID `{tid}` 为保留词",
                    "hint": "请改用字母开头的业务 ID，如 `F01`",
                })
                continue
            if tid in task_ids:
                errors.append({
                    "line": idx, "code": "duplicate_node",
                    "message": f"重复定义的节点 ID: `{tid}`",
                    "hint": "每个任务 ID 只能在图中定义一次",
                })
                continue
            if not title:
                errors.append({
                    "line": idx, "code": "empty_title",
                    "message": f"节点 `{tid}` 标题为空",
                    "hint": "请填写纯文本标题",
                })
                continue
            task_ids.add(tid)
            tasks.append({"id": tid, "title": title})
            continue

        m_edge = _EDGE_LINE_RE.match(stripped)
        if m_edge:
            src, dst = m_edge.group(1), m_edge.group(2)
            if src == dst:
                errors.append({
                    "line": idx, "code": "self_loop",
                    "message": f"检测到自环边 `{src} --> {dst}`",
                    "hint": "返工请通过新的执行尝试记录，不要画自环边",
                })
                continue
            if (src, dst) in edge_keys:
                errors.append({
                    "line": idx, "code": "duplicate_edge",
                    "message": f"重复的依赖边 `{src} --> {dst}`",
                    "hint": "请删除重复行",
                })
                continue
            edge_keys.add((src, dst))
            edges.append({"from": src, "to": dst, "_line": idx})
            continue

        errors.append({
            "line": idx, "code": "invalid_line",
            "message": f"无法解析第 {idx} 行: {stripped[:80]}",
            "hint": "请使用 `ID[\"纯文本标题\"]` 或 `FROM --> TO`",
        })

    if direction is None:
        errors.append({
            "line": 1, "code": "empty_diagram",
            "message": "Mermaid 图为空",
            "hint": "请以 `flowchart LR` 或 `flowchart TD` 开头",
        })

    if len(tasks) > MAX_NODES:
        errors.append({
            "line": 0, "code": "too_many_nodes",
            "message": f"节点数 {len(tasks)} 超出上限 {MAX_NODES}",
            "hint": "请拆分工作流",
        })
    if len(edges) > MAX_EDGES:
        errors.append({
            "line": 0, "code": "too_many_edges",
            "message": f"边数 {len(edges)} 超出上限 {MAX_EDGES}",
            "hint": "请拆分工作流",
        })

    # Ensure every edge endpoint was explicitly declared
    cleaned_edges: List[Dict[str, Any]] = []
    for edge in edges:
        line_no = edge.pop("_line", 0)
        for end_key in ("from", "to"):
            node_id = edge[end_key]
            if node_id not in task_ids:
                errors.append({
                    "line": line_no, "code": "dangling_edge",
                    "message": f"边 `{edge['from']} --> {edge['to']}` 引用了未声明节点 `{node_id}`",
                    "hint": f"请先声明 `{node_id}[\"标题\"]`",
                })
        cleaned_edges.append(edge)

    if errors:
        raise WorkflowError("invalid_mermaid", f"Mermaid 解析失败，共 {len(errors)} 处问题", errors=errors)

    return {
        "schema_version": SCHEMA_VERSION,
        "direction": direction or "LR",
        "tasks": tasks,
        "edges": cleaned_edges,
    }


def export_mermaid_flowchart(graph: Dict[str, Any], direction: str = "LR") -> str:
    """Export validated canonical graph back into restricted Mermaid Flowchart syntax."""
    dir_code = "TD" if str(direction).upper() == "TD" else "LR"
    lines = [f"flowchart {dir_code}"]
    for task in graph.get("tasks") or []:
        tid = str(task.get("id") or "")
        title = str(task.get("title") or "").replace('"', "'").replace("<", "").replace(">", "").strip()
        lines.append(f'  {tid}["{title}"]')
    for edge in graph.get("edges") or []:
        lines.append(f"  {edge['from']} --> {edge['to']}")
    return "\n".join(lines)


def normalize_scope(raw: str) -> str:
    """Normalize resource scope string like `repo:ink-frame/BLE/send.ts` for overlap checks."""
    value = str(raw or "").strip().replace("\\", "/")
    if not value:
        return ""
    if ":" in value:
        ns, rest = value.split(":", 1)
        ns = ns.strip().lower()
        rest = re.sub(r"/+", "/", rest.strip()).lstrip("/")
        if rest.endswith("/") and len(rest) > 1:
            rest = rest.rstrip("/")
        return f"{ns}:{rest}"
    rest = re.sub(r"/+", "/", value).lstrip("/")
    if rest.endswith("/") and len(rest) > 1:
        rest = rest.rstrip("/")
    return f"scope:{rest}"


def scopes_overlap(scope_a: str, scope_b: str) -> bool:
    """Return True if two normalized scopes refer to the same resource or ancestor/descendant path."""
    a = normalize_scope(scope_a)
    b = normalize_scope(scope_b)
    if not a or not b:
        return False
    if a == b:
        return True
    ns_a, path_a = a.split(":", 1) if ":" in a else ("scope", a)
    ns_b, path_b = b.split(":", 1) if ":" in b else ("scope", b)
    if ns_a != ns_b:
        return False
    if not path_a or not path_b:
        return False
    return path_a.startswith(path_b + "/") or path_b.startswith(path_a + "/")


def _split_repo_branch(scope: str) -> Optional[Tuple[str, str, str]]:
    """Parse `repo:proj@branch/path/to/file` into (repo, branch, rel_path)."""
    norm = normalize_scope(scope)
    if not norm.startswith("repo:"):
        return None
    rest = norm[len("repo:"):]
    if "/" in rest:
        head, rel = rest.split("/", 1)
    else:
        head, rel = rest, ""
    if "@" not in head:
        return None
    repo, branch = head.split("@", 1)
    if not repo or not branch:
        return None
    return repo, branch, rel


def detect_merge_risk(scope_a: str, scope_b: str) -> Optional[Dict[str, str]]:
    """Return non-blocking merge risk metadata if two repo scopes hit the same path on different branches."""
    pa = _split_repo_branch(scope_a)
    pb = _split_repo_branch(scope_b)
    if pa is None or pb is None:
        return None
    repo_a, branch_a, path_a = pa
    repo_b, branch_b, path_b = pb
    if repo_a != repo_b or branch_a == branch_b:
        return None
    if not path_a or not path_b or path_a == path_b or path_a.startswith(path_b + "/") or path_b.startswith(path_a + "/"):
        return {
            "kind": "merge_risk",
            "repo": repo_a,
            "branches": f"{branch_a} vs {branch_b}",
            "scope": path_a or path_b or repo_a,
            "message": f"不同工作副本（{branch_a} / {branch_b}）涉及同一路径，合并时需留意冲突",
        }
    return None


def scope_conflict_reason(
    req_writes: Sequence[str],
    req_reads: Sequence[str],
    held_writes: Sequence[str],
    held_reads: Sequence[str],
    *,
    req_read_only: bool = False,
    held_read_only: bool = False,
) -> Optional[Dict[str, str]]:
    """Check whether requested read/write scopes conflict with an active holder's scopes.

    Readers coexist peacefully. Write-write or write-read overlaps conflict.
    """
    for w_req in req_writes:
        for w_held in held_writes:
            if scopes_overlap(w_req, w_held):
                return {"kind": "write_write", "scope": normalize_scope(w_req), "held_scope": normalize_scope(w_held)}
        for r_held in held_reads:
            if scopes_overlap(w_req, r_held):
                return {"kind": "write_read", "scope": normalize_scope(w_req), "held_scope": normalize_scope(r_held)}
    if not req_read_only:
        for r_req in req_reads:
            for w_held in held_writes:
                if scopes_overlap(r_req, w_held):
                    return {"kind": "read_write", "scope": normalize_scope(r_req), "held_scope": normalize_scope(w_held)}
    else:
        # Even read-only复核 reads are blocked if another writer is mutating the exact same scope
        # (stable snapshot rule from R6.2 2D).
        for r_req in req_reads:
            for w_held in held_writes:
                if scopes_overlap(r_req, w_held):
                    return {"kind": "read_while_writing", "scope": normalize_scope(r_req), "held_scope": normalize_scope(w_held)}
    return None


def parallel_batch(ready: Sequence[Dict[str, Any]]) -> Tuple[List[str], List[dict]]:
    """Greedy independent set in declared task order, with a reason for each excluded choice."""
    batch: List[dict] = []
    alternatives = []
    for task in ready:
        for other in batch:
            reason = scope_conflict_reason(task["writes"], task["reads"], other["writes"], other["reads"],
                                           req_read_only=task["read_only"], held_read_only=other["read_only"])
            if not reason and any(detect_merge_risk(a, b) for a in task["writes"] for b in other["writes"]):
                reason = {"kind": "merge_risk"}
            if reason:
                alternatives.append({"id": task["id"], "with": other["id"], **reason})
                break
        else:
            batch.append(task)
    return [t["id"] for t in batch], alternatives


def detect_cycles(task_ids: Iterable[str], edges: Sequence[Dict[str, Any]]) -> List[List[str]]:
    """Detect directed cycles using DFS; returns list of cycle node lists."""
    nodes = list(dict.fromkeys(task_ids))
    adj: Dict[str, List[str]] = {n: [] for n in nodes}
    for edge in edges:
        src, dst = edge.get("from"), edge.get("to")
        if src in adj and dst in adj:
            adj[src].append(dst)

    state: Dict[str, int] = {n: 0 for n in nodes}  # 0=unvisited, 1=visiting, 2=done
    stack: List[str] = []
    cycles: List[List[str]] = []

    def dfs(node: str) -> None:
        state[node] = 1
        stack.append(node)
        for nxt in adj[node]:
            if state[nxt] == 1:
                idx = stack.index(nxt)
                cycles.append(stack[idx:] + [nxt])
            elif state[nxt] == 0:
                dfs(nxt)
        stack.pop()
        state[node] = 2

    for n in nodes:
        if state[n] == 0:
            dfs(n)
    return cycles


def downstream_tasks(edges: Sequence[Dict[str, Any]], seeds: Iterable[str]) -> Set[str]:
    """Return all transitive downstream task IDs reachable from seeds (excluding seeds unless cycle)."""
    adj: Dict[str, List[str]] = {}
    for e in edges:
        adj.setdefault(str(e["from"]), []).append(str(e["to"]))
    visited: Set[str] = set()
    frontier = list(seeds)
    while frontier:
        cur = frontier.pop()
        for nxt in adj.get(cur, ()):
            if nxt not in visited:
                visited.add(nxt)
                frontier.append(nxt)
    return visited


def _parse_iso_dt(value: Any, path: str, errors: List[Dict[str, Any]]) -> Optional[datetime]:
    if value in (None, ""):
        return None
    if not isinstance(value, str):
        errors.append({"path": path, "code": "invalid_date", "message": "日期必须是 ISO 8601 字符串"})
        return None
    raw = value.strip()
    try:
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=ZoneInfo("Asia/Shanghai"))
        return dt
    except Exception:
        errors.append({"path": path, "code": "invalid_date", "message": f"无效的日期格式: {value!r}"})
        return None


def _normalize_scope_list(raw: Any, path: str, errors: List[Dict[str, Any]]) -> List[str]:
    if raw is None:
        return []
    if not isinstance(raw, list) or any(not isinstance(item, str) for item in raw):
        errors.append({"path": path, "code": "invalid_scope_list", "message": "范围必须是字符串数组"})
        return []
    out: List[str] = []
    for idx, item in enumerate(raw):
        norm = normalize_scope(item)
        if not norm:
            errors.append({"path": f"{path}[{idx}]", "code": "empty_scope", "message": "范围不能为空"})
            continue
        if len(norm) > 240 or ".." in norm.split("/"):
            errors.append({"path": f"{path}[{idx}]", "code": "invalid_scope", "message": f"非法范围: {item!r}"})
            continue
        if norm not in out:
            out.append(norm)
    return out


def validate_architecture(raw: Any, task_ids: Set[str]) -> Dict[str, Any]:
    """Validate design relationships independently of the acyclic execution graph."""
    def invalid(path: str, message: str) -> None:
        raise WorkflowError("invalid_architecture", f"{path}: {message}",
                            errors=[{"path": "/graph/architecture/" + path, "message": message}])

    def items(value: Any, path: str, limit: int = MAX_NODES) -> List[Dict[str, Any]]:
        if not isinstance(value, list) or len(value) > limit or not all(isinstance(x, dict) for x in value):
            invalid(path, f"必须是最多 {limit} 项的对象数组")
        return value

    def text(item: dict, key: str, path: str, limit: int = 200) -> str:
        value = item.get(key)
        if not isinstance(value, str) or not 0 < len(value.strip()) <= limit:
            invalid(f"{path}/{key}", f"需要 1–{limit} 字的文本")
        return value.strip()

    def identifier(item: dict, seen: Set[str], path: str) -> str:
        value = text(item, "id", path)
        if not _ID_RE.fullmatch(value) or value in seen:
            invalid(path, "标识符不合法或重复")
        seen.add(value)
        return value

    def refs(item: dict, path: str) -> List[str]:
        ids = item.get("tasks", [])
        if not isinstance(ids, list) or not all(isinstance(t, str) and t in task_ids for t in ids):
            invalid(path + "/tasks", "只能引用当前工作流内存在的任务 ID")
        return list(dict.fromkeys(ids))

    if not isinstance(raw, dict) or set(raw) - {"components", "links", "features"}:
        invalid("", "支持 components、links 和 features")
    components, links, features = [], [], []
    component_ids: Set[str] = set()
    feature_ids: Set[str] = set()
    for i, c in enumerate(items(raw.get("components", []), "components")):
        path = f"components/{i}"
        components.append({"id": identifier(c, component_ids, path), "title": text(c, "title", path),
                           "layer": text(c, "layer", path, 60), "description": text(c, "description", path, 2000),
                           "tasks": refs(c, path)})
    link_ids: Set[str] = set()
    for i, link in enumerate(items(raw.get("links", []), "links", MAX_EDGES)):
        path = f"links/{i}"
        src, dst = text(link, "from", path), text(link, "to", path)
        if src not in component_ids or dst not in component_ids or src == dst:
            invalid(path, "关系两端必须引用不同的已登记组件")
        entry = {"from": src, "to": dst, "label": text(link, "label", path)}
        if "id" in link:
            entry["id"] = identifier(link, link_ids, path)
        links.append(entry)
    for i, f in enumerate(items(raw.get("features", []), "features")):
        path = f"features/{i}"
        req_ids: Set[str] = set()
        requirements = []
        for j, req in enumerate(items(f.get("requirements"), path + "/requirements")):
            key = f"{path}/requirements/{j}"
            requirements.append({"id": identifier(req, req_ids, key), "text": text(req, "text", key, 4000),
                                 "tasks": refs(req, key)})
        if not requirements:
            invalid(path, "至少需要一条功能要求，可暂不分配任务")
        features.append({"id": identifier(f, feature_ids, path), "title": text(f, "title", path),
                         "requirements": requirements})
    return {"components": components, "links": links, "features": features}


def task_design(architecture: Dict[str, Any], task_id: str) -> Dict[str, Any]:
    """Project just the part of an approved design that is binding on this task."""
    components = [c for c in architecture.get("components", []) if task_id in c["tasks"]]
    ids = {c["id"] for c in components}
    return {
        "components": components,
        "links": [link for link in architecture.get("links", []) if ids.intersection((link["from"], link["to"]))],
        "requirements": [{"feature_id": f["id"], "title": f["title"], **r}
                         for f in architecture.get("features", []) for r in f["requirements"] if task_id in r["tasks"]],
    }


def validate_workflow_graph(
    graph: Dict[str, Any],
    *,
    default_source_ref: Optional[Dict[str, Any]] = None,
    allow_incomplete: bool = False,
) -> Dict[str, Any]:
    """Validate and canonicalize a structured workflow graph dict.

    Returns dict with keys: `graph`, `incomplete_fields`, `potential_conflicts`, `warnings`.
    Raises WorkflowError for structural/hard validation failures.
    """
    if not isinstance(graph, dict):
        raise WorkflowError("invalid_graph", "graph 必须是对象")
    sv = graph.get("schema_version", SCHEMA_VERSION)
    if sv != SCHEMA_VERSION:
        raise WorkflowError("unsupported_schema_version", f"不支持的 schema_version: {sv!r}")

    tz_name = str(graph.get("timezone") or "Asia/Shanghai").strip()
    try:
        ZoneInfo(tz_name)
    except Exception:
        raise WorkflowError("invalid_timezone", f"无效的时区: {tz_name!r}")

    raw_tasks = graph.get("tasks")
    raw_edges = graph.get("edges") or []
    if not isinstance(raw_tasks, list):
        raise WorkflowError("invalid_graph", "tasks 必须是数组")
    if not isinstance(raw_edges, list):
        raise WorkflowError("invalid_graph", "edges 必须是数组")
    if len(raw_tasks) > MAX_NODES:
        raise WorkflowError(
            "too_many_nodes", f"节点数 {len(raw_tasks)} 超出上限 {MAX_NODES}",
            actual_count=len(raw_tasks), limit=MAX_NODES,
        )
    if len(raw_edges) > MAX_EDGES:
        raise WorkflowError(
            "too_many_edges", f"边数 {len(raw_edges)} 超出上限 {MAX_EDGES}",
            actual_count=len(raw_edges), limit=MAX_EDGES,
        )

    errors: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []
    incomplete_fields: Dict[str, List[str]] = {}
    canonical_tasks: List[Dict[str, Any]] = []
    task_map: Dict[str, Dict[str, Any]] = {}
    task_due_dt: Dict[str, datetime] = {}

    for i, raw in enumerate(raw_tasks):
        tpath = f"/graph/tasks[{i}]"
        if not isinstance(raw, dict):
            errors.append({"path": tpath, "code": "invalid_task", "message": "任务项必须是对象"})
            continue
        raw_id = str(raw.get("id") or "").strip()
        if not raw_id or not _ID_RE.match(raw_id) or raw_id.lower() in _RESERVED_IDS:
            errors.append({"path": f"{tpath}/id", "code": "invalid_task_id", "message": f"无效任务 ID: {raw_id!r}"})
            continue
        if raw_id in task_map:
            errors.append({"path": f"{tpath}/id", "code": "duplicate_task_id", "message": f"重复任务 ID: {raw_id}"})
            continue
        title = str(raw.get("title") or "").strip()
        if not title or len(title) > 200:
            errors.append({"path": f"{tpath}/title", "code": "invalid_title", "message": "标题必填且不超过 200 字"})
            continue

        has_writes_key = "writes" in raw
        has_reads_key = "reads" in raw
        writes = _normalize_scope_list(raw.get("writes"), f"{tpath}/writes", errors) if has_writes_key else []
        reads = _normalize_scope_list(raw.get("reads"), f"{tpath}/reads", errors) if has_reads_key else []
        read_only = bool(raw.get("read_only")) if "read_only" in raw else (has_writes_key and len(writes) == 0 and len(reads) > 0)

        due_raw = raw.get("due")
        due_dt = _parse_iso_dt(due_raw, f"{tpath}/due", errors)
        if due_dt is not None:
            task_due_dt[raw_id] = due_dt
        due_str = due_raw.strip() if isinstance(due_raw, str) and due_raw.strip() else ""

        outputs = raw.get("outputs") or []
        if not isinstance(outputs, list) or any(not isinstance(o, str) or not o.strip() for o in outputs):
            errors.append({"path": f"{tpath}/outputs", "code": "invalid_outputs", "message": "outputs 必须是非空字符串数组"})
            outputs = []
        outputs = list(dict.fromkeys(str(o).strip() for o in outputs))

        acceptance = str(raw.get("acceptance") or "").strip()
        description = str(raw.get("description") or "").strip()
        recommended_by = str(raw.get("recommended_by") or "").strip()[:80]
        src_ref = raw.get("source_ref") if isinstance(raw.get("source_ref"), dict) else (dict(default_source_ref) if default_source_ref else {})

        inputs_raw = raw.get("inputs") or []
        inputs: List[Dict[str, Any]] = []
        if not isinstance(inputs_raw, list):
            errors.append({"path": f"{tpath}/inputs", "code": "invalid_inputs", "message": "inputs 必须是数组"})
        else:
            for j, inp in enumerate(inputs_raw):
                if not isinstance(inp, dict) or not inp.get("artifact_id"):
                    errors.append({"path": f"{tpath}/inputs[{j}]", "code": "invalid_input", "message": "input 必须包含 artifact_id"})
                    continue
                inputs.append({
                    "project": str(inp.get("project") or "").strip(),
                    "artifact_id": str(inp.get("artifact_id") or "").strip(),
                    "version": str(inp.get("version") or "").strip(),
                    "relation_id": str(inp.get("relation_id") or "").strip(),
                })

        missing: List[str] = []
        if not has_writes_key and not read_only and not reads:
            missing.append("scope")
        if has_writes_key and len(writes) == 0 and not read_only:
            missing.append("reads")
        if not acceptance:
            missing.append("acceptance")
        if missing:
            incomplete_fields[raw_id] = missing

        # Optional: allow inheriting task-level scope_unknown flag
        scope_status = "declared" if (writes or (read_only and reads) or (has_writes_key and read_only)) else "unknown"

        task_obj = {
            "id": raw_id,
            "title": title,
            "description": description,
            "writes": writes,
            "reads": reads,
            "read_only": bool(read_only),
            "scope_status": scope_status,
            "due": due_str,
            "outputs": outputs,
            "acceptance": acceptance,
            "source_ref": src_ref,
            "inputs": inputs,
            "recommended_by": recommended_by,
        }
        canonical_tasks.append(task_obj)
        task_map[raw_id] = task_obj

    canonical_edges: List[Dict[str, Any]] = []
    edge_keys: Set[Tuple[str, str]] = set()
    for i, raw_edge in enumerate(raw_edges):
        epath = f"/graph/edges[{i}]"
        if not isinstance(raw_edge, dict):
            errors.append({"path": epath, "code": "invalid_edge", "message": "边必须是对象"})
            continue
        src = str(raw_edge.get("from") or "").strip()
        dst = str(raw_edge.get("to") or "").strip()
        if src not in task_map:
            errors.append({"path": f"{epath}/from", "code": "dangling_edge", "message": f"起点任务不存在: {src!r}"})
        if dst not in task_map:
            errors.append({"path": f"{epath}/to", "code": "dangling_edge", "message": f"终点任务不存在: {dst!r}"})
        if src and dst and src == dst:
            errors.append({"path": epath, "code": "self_loop", "message": f"检测到自环边: {src} -> {dst}"})
        if (src, dst) in edge_keys:
            errors.append({"path": epath, "code": "duplicate_edge", "message": f"重复边: {src} -> {dst}"})
        edge_keys.add((src, dst))

        requires = str(raw_edge.get("requires") or "verified").strip()
        if requires not in REQUIRES_VALUES:
            errors.append({
                "path": f"{epath}/requires", "code": "invalid_requires",
                "message": f"requires 必须是 {sorted(REQUIRES_VALUES)} 之一，收到 {requires!r}",
            })
            requires = "verified"

        edge_outputs = raw_edge.get("outputs") or []
        if not isinstance(edge_outputs, list) or any(not isinstance(o, str) for o in edge_outputs):
            errors.append({"path": f"{epath}/outputs", "code": "invalid_outputs", "message": "edge.outputs 必须是字符串数组"})
            edge_outputs = []
        edge_outputs = list(dict.fromkeys(str(o).strip() for o in edge_outputs if str(o).strip()))

        canonical_edges.append({
            "from": src,
            "to": dst,
            "requires": requires,
            "outputs": edge_outputs,
        })

    if not errors:
        cycles = detect_cycles(task_map.keys(), canonical_edges)
        if cycles:
            for cyc in cycles:
                errors.append({
                    "path": "/graph/edges",
                    "code": "cycle_detected",
                    "message": "检测到依赖环路: " + " -> ".join(cyc),
                    "hint": "返工请用新的执行尝试记录，不要在任务图里画环",
                })

    if errors:
        raise WorkflowError("validation_failed", f"工作流校验失败，共 {len(errors)} 处问题", errors=errors)

    # Reverse deadline warnings (never auto-reschedule!)
    for edge in canonical_edges:
        d_from = task_due_dt.get(edge["from"])
        d_to = task_due_dt.get(edge["to"])
        if d_from and d_to and d_from > d_to:
            warnings.append({
                "code": "reverse_deadline",
                "from": edge["from"],
                "to": edge["to"],
                "message": f"前置任务 {edge['from']} 截止时间晚于下游任务 {edge['to']}",
            })

    # Detect potential write-write conflicts among tasks not strictly ordered by DAG
    potential_conflicts: List[Dict[str, Any]] = []
    task_ids = [t["id"] for t in canonical_tasks]
    for i in range(len(task_ids)):
        for j in range(i + 1, len(task_ids)):
            ta, tb = task_map[task_ids[i]], task_map[task_ids[j]]
            # If one transitively depends on the other, they are already sequenced
            if tb["id"] in downstream_tasks(canonical_edges, [ta["id"]]):
                continue
            if ta["id"] in downstream_tasks(canonical_edges, [tb["id"]]):
                continue
            overlap = scope_conflict_reason(
                ta["writes"], ta["reads"], tb["writes"], tb["reads"],
                req_read_only=ta["read_only"], held_read_only=tb["read_only"],
            )
            if overlap:
                potential_conflicts.append({
                    "tasks": [ta["id"], tb["id"]],
                    "kind": overlap["kind"],
                    "scope": overlap["scope"],
                })
            else:
                for wa in ta["writes"]:
                    for wb in tb["writes"]:
                        mr = detect_merge_risk(wa, wb)
                        if mr:
                            warnings.append({
                                "code": "merge_risk",
                                "tasks": [ta["id"], tb["id"]],
                                "repo": mr["repo"],
                                "branches": mr["branches"],
                                "scope": mr["scope"],
                                "message": mr["message"],
                            })

    canonical_graph = {
        "schema_version": SCHEMA_VERSION,
        "title": str(graph.get("title") or "").strip()[:200],
        "timezone": tz_name,
        "direction": "TD" if str(graph.get("direction") or "LR").upper() == "TD" else "LR",
        "tasks": canonical_tasks,
        "edges": canonical_edges,
    }

    if "architecture" in graph:
        canonical_graph["architecture"] = validate_architecture(graph["architecture"], set(task_map))

    if incomplete_fields and not allow_incomplete:
        raise WorkflowError(
            "draft_incomplete",
            "图结构已解析，但部分任务缺少执行条件（范围或验收标准）",
            incomplete_fields=incomplete_fields,
            graph=canonical_graph,
        )

    return {
        "graph": canonical_graph,
        "incomplete_fields": incomplete_fields,
        "potential_conflicts": potential_conflicts,
        "warnings": warnings,
        "summary": {
            "task_count": len(canonical_tasks),
            "edge_count": len(canonical_edges),
            "external_input_count": sum(len(t["inputs"]) for t in canonical_tasks),
            "potential_conflict_count": len(potential_conflicts),
        },
    }


def merge_mermaid_with_fields(
    parsed_mermaid: Dict[str, Any],
    task_fields: Optional[Dict[str, Dict[str, Any]]] = None,
    edge_fields: Optional[Dict[str, Dict[str, Any]]] = None,
    *,
    title: str = "",
    timezone: str = "Asia/Shanghai",
    source_ref: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Attach optional task_fields / edge_fields to a parsed Mermaid graph."""
    tfields = task_fields or {}
    efields = edge_fields or {}
    task_ids = {t["id"] for t in parsed_mermaid["tasks"]}
    edge_keys = {f"{e['from']}>{e['to']}" for e in parsed_mermaid["edges"]}

    errors: List[Dict[str, Any]] = []
    for tid in tfields:
        if tid not in task_ids:
            errors.append({"path": f"/task_fields/{tid}", "code": "unknown_task_id", "message": f"task_fields 引用了不存在的节点 `{tid}`"})
    for ekey in efields:
        if ekey not in edge_keys:
            errors.append({"path": f"/edge_fields/{ekey}", "code": "unknown_edge", "message": f"edge_fields 引用了不存在的边 `{ekey}`"})
    if errors:
        raise WorkflowError("validation_failed", "附加字段与图节点/边不匹配", errors=errors)

    tasks: List[Dict[str, Any]] = []
    for node in parsed_mermaid["tasks"]:
        extra = dict(tfields.get(node["id"]) or {})
        extra.pop("id", None)
        merged = {**node, **extra}
        if source_ref and "source_ref" not in merged:
            merged["source_ref"] = dict(source_ref)
        tasks.append(merged)

    edges: List[Dict[str, Any]] = []
    for edge in parsed_mermaid["edges"]:
        ekey = f"{edge['from']}>{edge['to']}"
        extra = dict(efields.get(ekey) or {})
        extra.pop("from", None)
        extra.pop("to", None)
        edges.append({**edge, **extra})

    return {
        "schema_version": SCHEMA_VERSION,
        "title": title,
        "timezone": timezone,
        "direction": parsed_mermaid.get("direction", "LR"),
        "tasks": tasks,
        "edges": edges,
    }


def identified_links(links):
    """Stable handles for legacy links, without changing published documents."""
    used = {link["id"] for link in links if "id" in link}
    for link in links:
        if "id" in link:
            yield dict(link)
            continue
        key = "|".join(link[k] for k in ("from", "to", "label"))
        name = "L" + hashlib.sha256(key.encode()).hexdigest()[:14]
        while name in used:
            name += "x"
        used.add(name)
        yield dict(link, id=name)


def patch_design(design, action, kind, change):
    group = design
    if kind == "requirement":
        group = next((f for f in design.get("features", []) if f["id"] == change.get("feature_id")), None)
        if group is None:
            raise WorkflowError("feature_not_found", "请指定已有 feature_id")
    key = kind + "s"
    if kind == "link":
        group[key] = list(identified_links(group.get(key, [])))
    rows = group.setdefault(key, [])
    value = change.get(kind) if action == "add" else change.get("set", {})
    if not isinstance(value, dict):
        raise WorkflowError("invalid_architecture", f"{kind} 缺少对象")
    target = value.get("id") if action == "add" else change.get("id")
    row = next((r for r in rows if r.get("id") == target), None)
    if action == "add":
        if row is not None or not target:
            raise WorkflowError("invalid_architecture", f"{kind} 需要唯一 id")
        rows.append(deepcopy(value))
    elif row is None:
        raise WorkflowError("invalid_architecture", f"{kind} 不存在")
    elif action == "remove":
        rows.remove(row)
    elif "id" in value or not value or set(value) - set(row):
        raise WorkflowError("invalid_architecture", "只能更新已有字段，不能修改 id")
    else:
        row.update(deepcopy(value))


def apply_patch_changes(base_graph: Dict[str, Any], changes: Sequence[Dict[str, Any]]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Apply patch operations to a copy of base_graph, returning (patched_graph, change_summary)."""
    if not isinstance(changes, list) or not changes:
        raise WorkflowError("validation_failed", "changes 必须是非空数组")

    tasks = {t["id"]: {**t, "writes": list(t.get("writes") or []), "reads": list(t.get("reads") or []),
                       "outputs": list(t.get("outputs") or []), "inputs": [dict(x) for x in (t.get("inputs") or [])]}
             for t in (base_graph.get("tasks") or [])}
    edges = {(e["from"], e["to"]): dict(e) for e in (base_graph.get("edges") or [])}

    added_tasks: List[str] = []
    changed_tasks: List[str] = []
    removed_tasks: List[str] = []
    added_edges: List[str] = []
    removed_edges: List[str] = []
    changed_edges: List[str] = []

    architecture = deepcopy(base_graph.get("architecture"))
    for idx, ch in enumerate(changes):
        if not isinstance(ch, dict):
            raise WorkflowError("validation_failed", f"changes[{idx}] 必须是对象")
        op = str(ch.get("op") or "").strip()
        action, _, kind = op.partition("_")
        if action in {"add", "update", "remove"} and kind in {"component", "feature", "requirement", "link"}:
            if architecture is None:
                architecture = {}
            patch_design(architecture, action, kind, ch)
        elif op == "set_architecture":
            if "architecture" not in ch:
                raise WorkflowError("invalid_architecture", "set_architecture 缺少 architecture")
            architecture = deepcopy(ch["architecture"])
        elif op == "add_task":
            task_data = ch.get("task") if isinstance(ch.get("task"), dict) else ch
            tid = validate_task_id(str(task_data.get("id") or ""))
            if tid in tasks:
                raise WorkflowError("duplicate_task_id", f"任务 {tid} 已存在")
            tasks[tid] = {k: v for k, v in task_data.items() if k != "op"}
            tasks[tid]["id"] = tid
            added_tasks.append(tid)
        elif op == "update_task":
            tid = str(ch.get("id") or "").strip()
            if tid not in tasks:
                raise WorkflowError("task_not_found", f"任务 {tid} 不存在", status=404)
            patch_set = ch.get("set")
            if not isinstance(patch_set, dict):
                raise WorkflowError("validation_failed", f"changes[{idx}].set 必须是对象")
            if "id" in patch_set and patch_set["id"] != tid:
                raise WorkflowError("immutable_id", "任务创建后不允许修改 ID")
            tasks[tid].update(patch_set)
            if tid not in changed_tasks:
                changed_tasks.append(tid)
        elif op == "remove_task":
            tid = str(ch.get("id") or "").strip()
            if tid not in tasks:
                raise WorkflowError("task_not_found", f"任务 {tid} 不存在", status=404)
            del tasks[tid]
            removed_tasks.append(tid)
            for ek in [k for k in edges if k[0] == tid or k[1] == tid]:
                del edges[ek]
                removed_edges.append(f"{ek[0]}>{ek[1]}")
        elif op == "add_edge":
            src = str(ch.get("from") or "").strip()
            dst = str(ch.get("to") or "").strip()
            if (src, dst) in edges:
                raise WorkflowError("duplicate_edge", f"边 {src}>{dst} 已存在")
            edges[(src, dst)] = {
                "from": src, "to": dst,
                "requires": str(ch.get("requires") or "verified"),
                "outputs": list(ch.get("outputs") or []),
            }
            added_edges.append(f"{src}>{dst}")
        elif op == "update_edge":
            src = str(ch.get("from") or "").strip()
            dst = str(ch.get("to") or "").strip()
            if (src, dst) not in edges:
                raise WorkflowError("edge_not_found", f"边 {src}>{dst} 不存在", status=404)
            patch_set = ch.get("set") if isinstance(ch.get("set"), dict) else {}
            edges[(src, dst)].update({k: v for k, v in patch_set.items() if k in {"requires", "outputs"}})
            changed_edges.append(f"{src}>{dst}")
        elif op == "remove_edge":
            src = str(ch.get("from") or "").strip()
            dst = str(ch.get("to") or "").strip()
            if (src, dst) not in edges:
                raise WorkflowError("edge_not_found", f"边 {src}>{dst} 不存在", status=404)
            del edges[(src, dst)]
            removed_edges.append(f"{src}>{dst}")
        else:
            raise WorkflowError("invalid_patch_op", f"不支持的补丁操作: {op!r}")

    patched = {
        "schema_version": base_graph.get("schema_version", SCHEMA_VERSION),
        "title": base_graph.get("title", ""),
        "timezone": base_graph.get("timezone", "Asia/Shanghai"),
        "direction": base_graph.get("direction", "LR"),
        **({"architecture": architecture} if architecture is not None else {}),
        "tasks": list(tasks.values()),
        "edges": list(edges.values()),
    }
    summary = {
        "added_tasks": added_tasks,
        "changed_tasks": changed_tasks,
        "removed_tasks": removed_tasks,
        "added_edges": added_edges,
        "changed_edges": changed_edges,
        "removed_edges": removed_edges,
    }
    return patched, summary


def diff_graphs(old_graph: Optional[Dict[str, Any]], new_graph: Dict[str, Any],
                active_task_ids: Iterable[str] = ()) -> Dict[str, Any]:
    """Compute a human-readable structural diff between two validated graphs."""
    old_tasks = {t["id"]: t for t in ((old_graph or {}).get("tasks") or [])}
    new_tasks = {t["id"]: t for t in (new_graph.get("tasks") or [])}
    old_edges = {f"{e['from']}>{e['to']}": e for e in ((old_graph or {}).get("edges") or [])}
    new_edges = {f"{e['from']}>{e['to']}": e for e in (new_graph.get("edges") or [])}

    added_tasks = sorted(set(new_tasks) - set(old_tasks))
    removed_tasks = sorted(set(old_tasks) - set(new_tasks))
    changed_tasks = sorted(
        tid for tid in set(old_tasks) & set(new_tasks)
        if old_tasks[tid] != new_tasks[tid]
    )
    added_edges = sorted(set(new_edges) - set(old_edges))
    removed_edges = sorted(set(old_edges) - set(new_edges))
    changed_edges = sorted(
        ek for ek in set(old_edges) & set(new_edges)
        if old_edges[ek] != new_edges[ek]
    )

    old_design, new_design = (old_graph or {}).get("architecture", {}), new_graph.get("architecture", {})
    if old_design != new_design:
        changed_tasks = sorted(set(changed_tasks) | {
            tid for tid in set(old_tasks) & set(new_tasks)
            if task_design(old_design, tid) != task_design(new_design, tid)
        })
    touched = set(added_tasks) | set(changed_tasks) | set(removed_tasks)
    for ek in added_edges + removed_edges + changed_edges:
        _, dst = ek.split(">", 1)
        touched.add(dst)
    affected_downstream = sorted(downstream_tasks(new_graph.get("edges") or [], touched) - touched)

    active_set = set(active_task_ids)
    impacted_runs = sorted(t for t in active_set if t in touched or t in removed_tasks)
    preserved_runs = sorted(t for t in active_set if t not in impacted_runs)

    return {
        "added_tasks": added_tasks,
        "changed_tasks": changed_tasks,
        "removed_tasks": removed_tasks,
        "added_edges": added_edges,
        "changed_edges": changed_edges,
        "removed_edges": removed_edges,
        "affected_downstream": affected_downstream,
        "architecture_changed": old_design != new_design,
        "impacted_runs": impacted_runs,
        "preserved_runs": preserved_runs,
    }
