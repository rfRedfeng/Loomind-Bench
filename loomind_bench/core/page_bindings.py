"""binding.json —— 组件输入属性与业务数据路径之间的绑定。

这份文件只管一件事：某个组件的某个输入，从业务数据的哪条路径取值。

    {
      "projects-count": { "value": "/summary/projects" },
      "focus":          { "data": "/focus" },
      "progress":       { "completed": "/summary/completed",
                          "total": "/summary/projects" }
    }

刻意不支持的：字段名、展示参数、单位、表达式、条件、转换。需要这些就写
TSX 组件。写在这里的每个值都必须是一个以 / 开头的路径。

旧组件只读 `data`，所以它们的输入键名必须是 `data`。这个规则在写入时校验，
避免出现「绑定写了 value，组件还在读 data，拿到 undefined」。
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

BINDING_FILE = "binding.json"


class BindingError(Exception):
    """绑定不合法；消息面向用户。"""


# ── 读取 ─────────────────────────────────────────────────────────────────────


def binding_path(pages_dir: Path, page_id: str) -> Path:
    return pages_dir / page_id / BINDING_FILE


def load_binding(path: Path) -> Dict[str, Dict[str, str]]:
    """读 binding.json。文件不存在返回空绑定，不算错误。"""
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise BindingError("%s: invalid JSON (%s)" % (path.name, exc))
    except OSError as exc:
        raise BindingError("%s: cannot read (%s)" % (path.name, exc))

    if not isinstance(raw, dict):
        raise BindingError("%s: top level must be an object" % path.name)

    out: Dict[str, Dict[str, str]] = {}
    for comp_id, inputs in raw.items():
        if not isinstance(inputs, dict):
            raise BindingError(
                "%s: binding for %r must be an object of {input: path}" % (path.name, comp_id)
            )
        out[str(comp_id)] = {str(k): _check_path(v, path.name, comp_id, k) for k, v in inputs.items()}
    return out


def _check_path(value: Any, filename: str, comp_id: str, input_name: str) -> str:
    if not isinstance(value, str):
        raise BindingError(
            "%s: %s.%s must be a string path (got %s)"
            % (filename, comp_id, input_name, type(value).__name__)
        )
    if value and not value.startswith("/"):
        raise BindingError(
            "%s: %s.%s = %r — paths must start with '/'" % (filename, comp_id, input_name, value)
        )
    return value


# ── 写入 ─────────────────────────────────────────────────────────────────────


def validate_binding(
    bindings: Dict[str, Dict[str, str]],
    components: List[Dict[str, Any]],
    declared_inputs: Optional[Dict[str, Dict[str, Any]]] = None,
) -> List[str]:
    """检查绑定和页面定义是否对得上。

    `declared_inputs` 是 {component_type: {input_name: schema}}。给了就校验
    输入名是否在组件的声明里；没给就只校验结构。

    返回问题列表，空表示通过。
    """
    problems: List[str] = []
    ids = {c.get("id") for c in components}
    types = {c.get("id"): c.get("type") for c in components}

    for comp_id, inputs in bindings.items():
        if comp_id not in ids:
            problems.append("binding for %r has no matching component" % comp_id)
            continue

        if not inputs:
            continue  # 空绑定是合法状态：组件还没接数据

        declared = None
        if declared_inputs is not None:
            ctype = types.get(comp_id)
            declared = declared_inputs.get(str(ctype)) if ctype else None

        if declared is not None:
            for input_name in inputs:
                if input_name not in declared:
                    problems.append(
                        "%s (%s) declares no input %r — available: %s"
                        % (comp_id, types.get(comp_id), input_name, sorted(declared) or "none")
                    )
            # 单输入组件只声明 data 时，键名必须是 data
            if set(declared) == {"data"} and inputs and "data" not in inputs:
                problems.append(
                    "%s is a single-input component; bind it as {\"data\": \"...\"}, got %s"
                    % (comp_id, sorted(inputs))
                )
        else:
            # 没有声明信息时，至少检查旧组件约定的键名
            if len(inputs) > 1 and "data" in inputs:
                problems.append(
                    "%s mixes 'data' with other inputs — use one style per component" % comp_id
                )

    return problems


def write_binding(path: Path, bindings: Dict[str, Dict[str, str]]) -> None:
    """原子写入。目录不存在就建。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    payload = {k: dict(v) for k, v in sorted(bindings.items()) if v is not None}
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


# ── 运行时解析 ───────────────────────────────────────────────────────────────


def resolve_path(data: Any, path: str) -> Any:
    """按 JSON Pointer 取子路径。空路径返回整份数据。"""
    if path == "":
        return data
    if not isinstance(path, str) or not path.startswith('/') or re.search(r'~(?![01])', path):
        raise BindingError('invalid JSON Pointer')
    cur = data
    for raw in path[1:].split('/'):
        key = raw.replace('~1', '/').replace('~0', '~')
        if isinstance(cur, dict):
            if key not in cur:
                return None
            cur = cur[key]
        elif isinstance(cur, list) and re.fullmatch(r'0|[1-9][0-9]*', key):
            index = int(key)
            if index >= len(cur):
                return None
            cur = cur[index]
        else:
            return None
    return cur


def resolve_inputs(
    data: Any,
    binding: Dict[str, str],
) -> Dict[str, Any]:
    """把一个组件的绑定解析成 {input_name: value}。"""
    return {name: resolve_path(data, path) for name, path in binding.items()}


def compat_data(inputs: Dict[str, Any]) -> Any:
    """旧组件读 `data`。绑定里没有 data 时返回 None，而不是编一个值。"""
    return inputs.get("data")


def used_paths(bindings: Dict[str, Dict[str, str]]) -> List[str]:
    seen: List[str] = []
    for inputs in bindings.values():
        for p in inputs.values():
            if p not in seen:
                seen.append(p)
    return seen
