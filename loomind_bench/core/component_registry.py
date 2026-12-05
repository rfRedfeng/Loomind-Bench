"""组件注册表。

后端要回答两个问题：

    这个页面的某个组件类型存在吗？
    它的输入叫什么、尺寸限制是多少？

答案来自数据文件，不来自执行 TSX。标准组件的能力从
`web/src/page-system/standard.manifest.json` 读，自定义组件从
`instance/components/<Name>/component.json` 读——两处同构。

清单由 `scripts/gen_manifest.py` 从 standard.tsx 生成，保证不会和真实组件
实现脱节。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

STANDARD_MANIFEST = "standard.manifest.json"


class RegistryError(Exception):
    def __init__(self, reason: str, message: str):
        super().__init__(message)
        self.reason = reason
        self.message = message

    def as_dict(self) -> Dict[str, Any]:
        return {"ok": False, "reason": self.reason, "message": self.message}


def _default_web_src() -> Path:
    """包目录往上两级就是仓库根，前端源码在 web/src/page-system。"""
    root = Path(__file__).resolve().parents[2]
    return root / "web" / "src" / "page-system"


def _read(path: Path) -> Optional[Dict[str, Any]]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None
    return raw if isinstance(raw, dict) else None


def _normalize(entry: Dict[str, Any], source: str) -> Optional[Dict[str, Any]]:
    cid = entry.get("id")
    if not isinstance(cid, str) or not cid:
        return None
    out: Dict[str, Any] = {"id": cid, "source": source}
    for key in ("name", "description", "version"):
        if entry.get(key):
            out[key] = entry[key]
    # 组件默认只吃 data 一个输入；多输入的在清单里显式声明。
    inputs = entry.get("inputs")
    if isinstance(inputs, dict) and inputs:
        out["inputs"] = inputs
    else:
        out["inputs"] = {"data": entry.get("dataSchema") or {}}
    for key in ("dataSchema", "minSize", "maxSize", "defaultSize"):
        if key in entry:
            out[key] = entry[key]
    return out


class ComponentRegistry:
    """标准组件 + 自定义组件的合并视图。"""

    def __init__(
        self,
        web_src: Optional[Path] = None,
        components_dir: Optional[Path] = None,
    ):
        self.web_src = web_src or _default_web_src()
        self.components_dir = components_dir
        self._cache: Optional[Dict[str, Dict[str, Any]]] = None

    def _load(self) -> Dict[str, Dict[str, Any]]:
        out: Dict[str, Dict[str, Any]] = {}

        manifest = _read(self.web_src / STANDARD_MANIFEST)
        if manifest:
            for entry in manifest.get("components") or []:
                norm = _normalize(entry, "standard")
                if norm:
                    out[norm["id"]] = norm

        if self.components_dir and self.components_dir.exists():
            for d in sorted(self.components_dir.iterdir()):
                if not d.is_dir():
                    continue
                entry = _read(d / "component.json")
                if not entry:
                    continue
                # component.json 里的 id 必须和目录名一致，否则按目录名登记。
                if entry.get("id") != d.name:
                    entry = dict(entry, id=d.name)
                norm = _normalize(entry, "custom")
                if norm:
                    out[norm["id"]] = norm
        return out

    def all(self) -> Dict[str, Dict[str, Any]]:
        if self._cache is None:
            self._cache = self._load()
        return self._cache

    def get(self, type_name: str) -> Optional[Dict[str, Any]]:
        return self.all().get(type_name)

    def require(self, type_name: str) -> Dict[str, Any]:
        found = self.get(type_name)
        if found is None:
            known = ", ".join(sorted(self.all())) or "none"
            raise RegistryError(
                "unknown_component",
                "组件类型 %r 没有注册。可用的是：%s" % (type_name, known),
            )
        return found

    def declared_inputs(self) -> Dict[str, Dict[str, Any]]:
        """给绑定校验用：{类型: {输入名: schema}}。"""
        return {cid: (e.get("inputs") or {}) for cid, e in self.all().items()}

    def listing(self) -> List[Dict[str, Any]]:
        return sorted(self.all().values(), key=lambda e: (e.get("source"), e["id"]))

    def reload(self) -> None:
        self._cache = None
