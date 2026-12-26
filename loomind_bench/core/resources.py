"""Allowlisted business resources exposed through HTTP, MCP and the SDK."""
from __future__ import annotations

from copy import deepcopy
from typing import Any


READING_RECORD_SCHEMA = {
    "type": "object",
    "required": ["id", "title"],
    "properties": {
        "id": {"type": "string", "pattern": "^reading-[0-9]{4,}$"},
        "title": {"type": "string", "minLength": 1, "maxLength": 240},
        "note": {"type": "string", "maxLength": 20000},
    },
    "additionalProperties": False,
}

READING_RESOURCE_SCHEMA = {
    "type": "object",
    "required": ["records"],
    "properties": {
        "records": {"type": "array", "items": READING_RECORD_SCHEMA},
    },
    "additionalProperties": False,
}

_RESOURCES: dict[str, dict[str, Any]] = {
    "pages": {
        "id": "pages", "description": "页面清单、来源、定义版本、布局版本和数据版本。",
        "when": "需要了解工作区有哪些页面、页面配置来自何处及当前版本时。",
        "operations": ["describe", "read"], "context": {"include": False},
        "storage": "page definitions and layouts",
    },
    "connections": {
        "id": "connections", "description": "采集器与数据来源的实时健康状态。",
        "when": "核对数据新鲜度、采集失败和保留快照时。",
        "operations": ["describe", "read"], "context": {"include": True},
        "storage": "collector registry and runtime",
    },
    "usage": {
        "id": "usage", "description": "用量原始快照、采集状态和统计时间。",
        "when": "查看 token、花费、日趋势及数据来源状态时。",
        "operations": ["describe", "read"], "context": {"include": True},
        "storage": "plugin snapshot",
    },
    "custom.reading": {
        "id": "custom.reading",
        "description": "阅读记录和补充思考。",
        "when": "阅读完成或补充已有记录时。",
        "recordSchema": READING_RECORD_SCHEMA,
        "schema": READING_RESOURCE_SCHEMA,
        "collections": {"/records": {"idField": "id"}},
        "operations": ["describe", "read", "create", "update", "delete"],
        "context": {"include": True, "mode": "full"},
        "storage": "site_kv",
    },
    "projects": {
        "id": "projects",
        "description": "项目主记录、详情块、问题、资料、归档状态和进度。",
        "when": "读取或维护项目、更新项目详情及进展时。",
        "recordSchema": {
            "type": "object",
            "required": ["slug", "name", "doing", "next", "revision"],
            "properties": {
                "slug": {"type": "string"}, "name": {"type": "string"},
                "doing": {"type": "string"}, "next": {"type": "string"},
                "revision": {"type": "integer", "minimum": 1},
                **{key: {"type": "string"} for key in (
                    "kind", "path", "status", "domain", "visibility", "deadline", "what", "note",
                    "parent", "detail_type", "goal", "brief", "updated_at", "status_code")},
                **{key: {"type": "integer"} for key in ("is_main", "agent_claimable")},
                "days_left": {"type": ["integer", "null"]},
                **{key: {"type": "array"} for key in ("brief_refs", "issues", "resources", "progress")},
                **{key: {"type": "object"} for key in ("focus", "blocks", "extra")},
            },
            "additionalProperties": False,
        },
        "operations": ["describe", "read", "progress", "update", "organization_update", "detail_update", "detail_delete", "archive", "restore"],
        "operationSchemas": {
            "progress": {
                "required": ["slug", "text", "expected_revision", "request_id"],
                "fields": ["slug", "text", "next"],
            },
            "update": {"required": ["slug", "expected_revision", "request_id", "data"],
                       "fields": ["name", "status", "deadline", "what", "note", "brief", "goal", "focus", "extra"]},
            "organization_update": {
                "required": ["slug", "expected_revision", "request_id", "data"],
                "fields": ["version", "purpose", "areas", "sync_rules"],
            },
            "detail_update": {"required": ["slug", "expected_revision", "request_id", "data"],
                              "fields": ["blocks", "issues", "resources", "next"]},
            "detail_delete": {"required": ["slug", "expected_revision", "request_id", "data.collection", "data.id"],
                              "fields": ["collection: issues|resources", "id"]},
        },
        "context": {"include": True, "mode": "summary"},
        "storage": "projects",
    },
    "claims": {
        "id": "claims", "description": "项目认领的当前所有者、有效期和版本。",
        "when": "认领、续期或归还项目时。",
        "operations": ["describe", "read", "claim", "renew", "release", "override_release"],
        "operationSchemas": {
            "claim": {"required": ["slug", "expected_revision", "request_id"], "fields": ["note", "ttl_min"]},
            "renew": {"required": ["slug", "expected_revision", "request_id"], "fields": ["note", "ttl_min"]},
            "release": {"required": ["slug", "expected_revision", "request_id"], "fields": []},
            "override_release": {"required": ["slug", "expected_revision", "request_id"], "fields": [], "permission": "admin"},
        },
        "context": {"include": True, "mode": "summary"}, "storage": "claims",
    },
    "ideas": {
        "id": "ideas", "description": "想法正文、阶段、项目关联和按原始 ID 管理的笔记。",
        "when": "记录、更新、收起想法或维护单条笔记时。",
        "operations": ["describe", "read", "create", "update", "archive", "restore", "add_note", "update_note", "delete_note"],
        "operationSchemas": {
            "create": {"required": ["request_id", "data.title"], "fields": ["title", "type", "stage", "stage_code", "project_slug", "summary", "body"]},
            "update": {"required": ["id", "expected_revision", "request_id", "data"], "fields": ["title", "type", "stage", "project_slug", "summary", "body", "recompute_summary"]},
            "add_note": {"required": ["id", "expected_revision", "request_id", "data.text"], "fields": ["text", "date"]},
            "update_note": {"required": ["id", "expected_revision", "request_id", "data.note_id"], "fields": ["note_id", "text", "date"]},
            "delete_note": {"required": ["id", "expected_revision", "request_id", "data.note_id"], "fields": ["note_id"]},
        },
        "context": {"include": True, "mode": "summary"}, "storage": "ideas",
    },
    "decisions": {
        "id": "decisions", "description": "带阻塞状态与确认依据的决策生命周期。",
        "when": "登记待决项、更新选项、确认、重开或撤回时。",
        "operations": ["describe", "read", "create", "update", "resolve", "reopen", "withdraw"],
        "operationSchemas": {
            "create": {"required": ["request_id", "data.question", "data.options", "data.project_slug"], "fields": ["question", "options", "project_slug", "evidence", "impact", "blocking"]},
            "update": {"required": ["id", "expected_revision", "request_id", "data"], "fields": ["question", "options", "evidence", "impact", "blocking"]},
            "resolve": {"required": ["id", "expected_revision", "request_id", "data.resolution", "data.confirmation"], "fields": ["resolution", "confirmation"]},
            "reopen": {"required": ["id", "expected_revision", "request_id"], "fields": []},
            "withdraw": {"required": ["id", "expected_revision", "request_id", "data.reason"], "fields": ["reason"]},
        },
        "context": {"include": True, "mode": "summary"}, "storage": "decisions",
    },
    "schedules": {
        "id": "schedules", "description": "保留稳定 ID、时区、来源和取消状态的日程列表。",
        "when": "新增、改期、取消或显式删除日程时。",
        "operations": ["describe", "read", "create", "update", "cancel", "delete"],
        "operationSchemas": {
            "create": {"required": ["expected_revision", "request_id", "data.date", "data.title"], "fields": ["date", "time", "title", "note", "timezone"]},
            "update": {"required": ["id", "expected_revision", "request_id", "data"], "fields": ["date", "time", "title", "note", "timezone"]},
            "cancel": {"required": ["id", "expected_revision", "request_id"], "fields": []},
            "delete": {"required": ["id", "expected_revision", "request_id"], "fields": []},
        },
        "context": {"include": True, "mode": "summary"}, "storage": "site_kv:schedule",
    },
    "annotations": {
        "id": "annotations",
        "description": "结构化人工反馈（标记与备注），独立于来源记录和页面定义存储；读取只返回有界源摘要、版本差异和失效状态。",
        "when": "需要查询、标记、备注或更新人工反馈时；写入同时校验 annotations 写权限、项目可见性与来源读取权限。",
        "operations": ["describe", "read", "flag", "unflag", "note", "update"],
        "operationSchemas": {
            "read": {
                "fields": ["project_slug", "resource", "source_resource", "record_id",
                           "author_id", "include_inactive", "include_cleared", "sources"],
            },
            "flag": {
                "required": ["request_id", "expected_revision", "data.source_resource", "data.record_id"],
                "fields": ["project_slug", "note"],
            },
            "unflag": {
                "required": ["request_id", "expected_revision", "data.source_resource", "data.record_id"],
                "fields": ["project_slug"],
            },
            "note": {
                "required": ["request_id", "expected_revision", "data.source_resource",
                             "data.record_id", "data.note"],
                "fields": ["project_slug"],
            },
            "update": {
                "required": ["request_id", "expected_revision", "data.source_resource",
                             "data.record_id", "data"],
                "fields": ["project_slug", "flagged", "note"],
            },
        },
        "context": {"include": False}, "storage": "annotations",
    },
    "associations": {
        "id": "associations",
        "description": "带版本依赖、理由、限制和验证步骤的候选关联。只有可信确认主体可以审阅。",
        "operations": ["describe", "read", "create", "confirm", "reject"],
        "operationSchemas": {
            "create": {"required": ["request_id", "data.source", "data.target", "data.rationale",
                                    "data.limitations", "data.verification"],
                       "sourceAndTarget": {"required": ["resource", "id", "revision"],
                                           "resources": ["projects", "ideas", "actions"]}},
            "confirm": {"required": ["id", "expected_revision", "request_id", "data.note"]},
            "reject": {"required": ["id", "expected_revision", "request_id", "data.note"]},
        },
        "context": {"include": False}, "storage": "associations",
    },
    "actions": {
        "id": "actions", "description": "可跟踪状态、项目关联和来源的行动项。",
        "when": "新增、更新、完成、重开或归档行动项时。",
        "operations": ["describe", "read", "create", "update", "complete", "reopen", "archive"],
        "operationSchemas": {
            "create": {"required": ["request_id", "data.title"], "fields": ["title", "why", "project_slug"]},
            "update": {"required": ["id", "expected_revision", "request_id", "data"], "fields": ["title", "why", "project_slug"]},
            "complete": {"required": ["id", "expected_revision", "request_id"], "fields": []},
            "reopen": {"required": ["id", "expected_revision", "request_id"], "fields": []},
            "archive": {"required": ["id", "expected_revision", "request_id"], "fields": []},
        },
        "context": {"include": True, "mode": "summary"}, "storage": "actions",
    },
}


def get_resource(resource_id: str) -> dict[str, Any] | None:
    spec = _RESOURCES.get(resource_id)
    return deepcopy(spec) if spec else None


def list_resources() -> list[dict[str, Any]]:
    return [get_resource(resource_id) for resource_id in sorted(_RESOURCES)]


def public_definition(resource_id: str, *, known_catalog: str | None = None) -> dict[str, Any] | None:
    spec = get_resource(resource_id)
    if spec is None:
        return None
    spec.pop("storage", None)
    if resource_id in {"projects", "ideas"}:
        from .r8_covers import describe
        describe(spec, known_catalog)
    return spec
