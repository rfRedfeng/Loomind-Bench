"""Configuration models and loader for Loomind."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Dict, List, Literal, Optional, Union

from pydantic import BaseModel, Field, field_validator, model_validator
from zoneinfo import ZoneInfo

from loomind_bench.semantic.contracts import SemanticConfig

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
    """Extension hook for mounting instance-private Jinja2 pages without modifying core.

    Validation runs at startup so a typo in site.json fails loudly with a readable
    message instead of producing a blank page that looks like a broken install.
    """

    id: str = Field(pattern=r"^[a-z][a-z0-9_-]{1,29}$")
    label: Union[str, Dict[str, str]] = ""
    route: str = Field(pattern=r"^/[a-z][a-z0-9_-]*$")
    template: str
    kv_key: str = ""
    page_class: str = "page--wide"
    icon: str = ""
    description: str = ""

    @field_validator("template")
    @classmethod
    def _bare_template_name(cls, value: str) -> str:
        txt = (value or "").strip()
        if not txt:
            raise ValueError('template is required (e.g. "fitness.html")')
        if "/" in txt or "\\" in txt:
            raise ValueError("template must be a bare filename, not a path: %r" % txt)
        if not txt.endswith(".html"):
            raise ValueError("template must end with .html: %r" % txt)
        return txt

    @field_validator("kv_key")
    @classmethod
    def _kv_key_shape(cls, value: str) -> str:
        txt = (value or "").strip()
        if txt and not txt.replace("-", "").replace("_", "").isalnum():
            raise ValueError("kv_key may only contain letters, digits, '-' and '_': %r" % txt)
        return txt

    def label_for(self, locale: str = "") -> str:
        """Resolve the navigation label for a locale.

        Accepts a plain string (rendered as-is, never translated) or a
        {"zh-CN": "...", "en-US": "..."} mapping.
        """
        if isinstance(self.label, dict):
            if locale and locale in self.label:
                return str(self.label[locale])
            for key in ("zh-CN", "en-US"):
                if key in self.label:
                    return str(self.label[key])
            for candidate in self.label.values():
                if candidate:
                    return str(candidate)
            return self.id
        return str(self.label or self.id)


class AgentCredential(BaseModel):
    token: str = Field(min_length=1)
    role: Literal["read", "write", "write_only"] = "read"
    resources: List[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_write_only_scope(self):
        if self.role == "write_only":
            import re
            if not self.resources or any(not re.fullmatch(r"dataset\.[a-z][a-z0-9_-]{0,39}", r)
                                         for r in self.resources):
                raise ValueError("write_only requires explicit dataset resources")
        return self


class UserCredential(BaseModel):
    """A distinct browser login identity (R5.5).

    The legacy ``auth.user_token`` remains the workspace owner. Additional
    users identify themselves by their own token and receive membership-based
    R5 project permissions. ``is_admin`` grants the legacy workspace-owner
    behaviour for migration/testing.
    """

    token: str = Field(min_length=1)
    name: str = ""
    role: Literal["read", "write"] = "write"
    is_admin: bool = False


class AuthConfig(BaseModel):
    enabled: bool = False
    user_token: str = ""
    read_token: str = ""
    write_token: str = ""
    collector_tokens: Dict[str, str] = Field(default_factory=dict)
    agents: Dict[str, AgentCredential] = Field(default_factory=dict)
    users: Dict[str, UserCredential] = Field(default_factory=dict)
    cookie_name: str = "loomind_k"

    @model_validator(mode="after")
    def distinct_credentials(self):
        import re
        tokens = [t for t in (self.user_token, self.read_token, self.write_token) if t]
        tokens.extend(t for t in self.collector_tokens.values() if t)
        for agent_id, credential in self.agents.items():
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", agent_id):
                raise ValueError("invalid Agent credential ID")
            tokens.append(credential.token)
        for user_id, credential in self.users.items():
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", user_id):
                raise ValueError("invalid user credential ID")
            tokens.append(credential.token)
        if len(tokens) != len(set(tokens)):
            raise ValueError("workspace, user, Agent and collector credentials must be distinct")
        return self


class OAuthConfig(BaseModel):
    enabled: bool = False
    issuer_url: str = "https://mcp.loomind.054167.xyz/"
    resource_url: str = "https://mcp.loomind.054167.xyz/"
    scopes: List[str] = Field(default_factory=lambda: ["loomind.read", "loomind.write"])
    access_token_ttl_seconds: int = 3600
    refresh_token_ttl_seconds: int = 30 * 24 * 3600
    code_ttl_seconds: int = 300
    request_ttl_seconds: int = 600
    login_cookie_ttl_seconds: int = 3600
    cookie_path: str = "/oauth"
    db_path: str = "oauth.db"
    allowed_redirect_prefixes: List[str] = Field(default_factory=list)


class RedactRule(BaseModel):
    pattern: str
    replacement: str = "[redacted]"
    regex: bool = False


class SiteConfig(BaseModel):
    semantic_search: SemanticConfig = Field(default_factory=SemanticConfig)
    site_title: str = "Loomind"
    site_subtitle: str = "Personal Workspace"
    owner: str = "Owner"
    default_locale: Literal["zh-CN", "en-US"] = "zh-CN"
    agent_locale: Literal["zh-CN", "en-US"] = "en-US"
    display_time_zone: str = ""
    base_url: str = "http://127.0.0.1:8130"
    host: str = "127.0.0.1"
    port: int = 8130
    db_path: str = "instance/loomind.db"
    claim_ttl_minutes: int = 30
    modules: Dict[str, bool] = Field(default_factory=lambda: dict(DEFAULT_MODULES))
    auth: AuthConfig = Field(default_factory=AuthConfig)
    oauth: OAuthConfig = Field(default_factory=OAuthConfig)
    allowed_hosts: List[str] = Field(default_factory=list)
    banned_phrases: List[str] = Field(default_factory=lambda: list(DEFAULT_BANNED_PHRASES))
    redact_rules: List[RedactRule] = Field(default_factory=list)
    project_aliases: Dict[str, str] = Field(default_factory=dict)
    usage_plugin_id: str = "usage-tracker"
    activity_plugin_id: str = "desktop-git"
    evidence_plugin_id: str = "legacy-evidence"
    extra_templates_dir: str = ""
    extra_locales_dir: str = ""
    extra_static_dir: str = ""
    custom_pages: List[CustomPageConfig] = Field(default_factory=list)
    config_file: Optional[str] = Field(default=None, exclude=True)

    @field_validator("display_time_zone")
    @classmethod
    def valid_time_zone(cls, value: str) -> str:
        if value:
            ZoneInfo(value)
        return value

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

    def resolved_extra_locales_dir(self) -> Optional[Path]:
        return self._resolve_rel_path(self.extra_locales_dir)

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
    if os.environ.get("LOOMIND_USER_TOKEN"):
        cfg.auth.user_token = os.environ["LOOMIND_USER_TOKEN"]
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

    cfg.auth.distinct_credentials()
    return cfg
