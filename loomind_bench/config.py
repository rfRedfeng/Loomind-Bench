"""Configuration models and loader for Loomind."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Dict, List, Optional

from pydantic import BaseModel, Field

DEFAULT_BANNED_PHRASES: List[str] = [
    "他让", "他说", "他问", "他定", "他要", "他确认", "他反馈",
    "他把", "他发", "他嫌", "他纠正", "他提出",
    "等他", "等你", "你定", "待你", "我负责", "我当", "我可以",
    "观察一天", "从回收站移回",
]

DEFAULT_MODULES: Dict[str, bool] = {
    "now": True,
    "overview": True,
    "projects": True,
    "ideas": True,
    "calendar": True,
    "activity": True,
    "usage": False,
    "connections": True,
    "settings": True,
}


class CustomPageConfig(BaseModel):
    """Extension hook for mounting instance-private Jinja2 pages without modifying core."""

    id: str
    label: str
    route: str
    template: str
    kv_key: str = ""
    page_class: str = "page--wide"
    icon: str = ""


class AuthConfig(BaseModel):
    enabled: bool = False
    read_token: str = ""
    write_token: str = ""
    cookie_name: str = "loomind_k"


class RedactRule(BaseModel):
    pattern: str
    replacement: str = "[redacted]"
    regex: bool = False


class SiteConfig(BaseModel):
    site_title: str = "Loomind"
    site_subtitle: str = "Personal Workspace"
    owner: str = "Owner"
    base_url: str = "http://127.0.0.1:8130"
    host: str = "127.0.0.1"
    port: int = 8130
    db_path: str = "instance/loomind.db"
    claim_ttl_minutes: int = 30
    modules: Dict[str, bool] = Field(default_factory=lambda: dict(DEFAULT_MODULES))
    auth: AuthConfig = Field(default_factory=AuthConfig)
    allowed_hosts: List[str] = Field(default_factory=list)
    banned_phrases: List[str] = Field(default_factory=lambda: list(DEFAULT_BANNED_PHRASES))
    redact_rules: List[RedactRule] = Field(default_factory=list)
    project_aliases: Dict[str, str] = Field(default_factory=dict)
    usage_plugin_id: str = "usage-tracker"
    activity_plugin_id: str = "desktop-git"
    evidence_plugin_id: str = "legacy-evidence"
    extra_templates_dir: str = ""
    extra_static_dir: str = ""
    custom_pages: List[CustomPageConfig] = Field(default_factory=list)
    config_file: Optional[str] = Field(default=None, exclude=True)

    def module_enabled(self, key: str) -> bool:
        return bool(self.modules.get(key, DEFAULT_MODULES.get(key, False)))

    def _resolve_rel_path(self, raw_path: str) -> Optional[Path]:
        txt = str(raw_path or "").strip()
        if not txt:
            return None
        p = Path(txt).expanduser()
        if p.is_absolute():
            return p
        base = Path(self.config_file).resolve().parent if self.config_file else Path.cwd()
        return (base / p).resolve()

    def resolved_extra_templates_dir(self) -> Optional[Path]:
        return self._resolve_rel_path(self.extra_templates_dir)

    def resolved_extra_static_dir(self) -> Optional[Path]:
        return self._resolve_rel_path(self.extra_static_dir)

    def resolved_db_path(self) -> Path:
        env_db = os.environ.get("LOOMIND_DB_PATH")
        if env_db:
            return Path(env_db).expanduser().resolve()
        p = Path(self.db_path).expanduser()
        if p.is_absolute():
            return p
        if self.config_file:
            cfg_dir = Path(self.config_file).resolve().parent
            if p.parts and p.parts[0] == cfg_dir.name and (cfg_dir.parent / p.parts[0]).exists():
                return (cfg_dir.parent / p).resolve()
            return (cfg_dir / p).resolve()
        return (Path.cwd() / p).resolve()


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def find_config_path(config_path: Optional[str] = None) -> Optional[Path]:
    if config_path:
        p = Path(config_path).expanduser()
        if not p.exists():
            raise FileNotFoundError("Config file not found: %s" % p)
        return p.resolve()

    env_cfg = os.environ.get("LOOMIND_CONFIG")
    if env_cfg:
        p = Path(env_cfg).expanduser()
        if not p.exists():
            raise FileNotFoundError("LOOMIND_CONFIG file not found: %s" % p)
        return p.resolve()

    candidates = [
        Path.cwd() / "instance" / "site.json",
        _repo_root() / "instance" / "site.json",
        Path.cwd() / "examples" / "demo" / "site.json",
        _repo_root() / "examples" / "demo" / "site.json",
    ]
    for cand in candidates:
        if cand.exists():
            return cand.resolve()
    return None


def load_config(config_path: Optional[str] = None) -> SiteConfig:
    path = find_config_path(config_path)
    raw: dict = {}
    if path is not None:
        raw = json.loads(path.read_text(encoding="utf-8"))

    # Merge default modules with configured overrides cleanly
    merged_modules = dict(DEFAULT_MODULES)
    if isinstance(raw.get("modules"), dict):
        merged_modules.update({str(k): bool(v) for k, v in raw["modules"].items()})
        raw["modules"] = merged_modules

    cfg = SiteConfig(**raw)
    if path is not None:
        cfg.config_file = str(path)

    # Environment overrides for secrets and transport binding
    if os.environ.get("LOOMIND_READ_TOKEN"):
        cfg.auth.read_token = os.environ["LOOMIND_READ_TOKEN"]
    if os.environ.get("LOOMIND_WRITE_TOKEN"):
        cfg.auth.write_token = os.environ["LOOMIND_WRITE_TOKEN"]
    env_auth = os.environ.get("LOOMIND_AUTH_ENABLED")
    if env_auth is not None:
        cfg.auth.enabled = env_auth.strip().lower() in ("1", "true", "yes", "on")
    if os.environ.get("LOOMIND_HOST"):
        cfg.host = os.environ["LOOMIND_HOST"]
    if os.environ.get("LOOMIND_PORT"):
        cfg.port = int(os.environ["LOOMIND_PORT"])

    return cfg
