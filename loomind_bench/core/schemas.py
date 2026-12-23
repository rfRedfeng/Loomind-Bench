"""Single-source Pydantic schemas for REST API, MCP responses, and plugin ingest."""
from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional

from loomind_bench.core.domain_codes import IdeaStageCode

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator


class LocalePreferenceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    locale: Literal["zh-CN", "en-US"]


class LoginRequest(BaseModel):
    """Token exchange used by the SPA login form."""
    token: str = ""
    next: str = "/"


class ClaimRequest(BaseModel):
    slug: str = Field(..., min_length=1)
    note: str = ""
    by: str = "web"
    ttl_min: Optional[int] = Field(default=None, ge=1, le=240)


class ReleaseRequest(BaseModel):
    slug: str = Field(..., min_length=1)
    by: str = ""
    force: bool = False


class ProgressRequest(BaseModel):
    slug: str = Field(..., min_length=1)
    text: str = Field(..., min_length=1)
    next: Optional[str] = None
    by: str = "web"
    release: bool = False
    expected_revision: Optional[int] = Field(default=None, ge=0)
    request_id: Optional[str] = Field(default=None, min_length=1, max_length=128)


class DataOperationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    operation: str = Field(min_length=1, max_length=64)
    collection: Optional[str] = None
    id: Optional[str] = Field(default=None, min_length=1, max_length=128)
    expected_revision: Optional[int] = Field(default=None, ge=0)
    request_id: Optional[str] = Field(default=None, min_length=1, max_length=128)
    match_by: Optional[Any] = None
    data: Optional[Dict[str, Any]] = None
    slug: Optional[str] = Field(default=None, min_length=1, max_length=128)
    status: Optional[str] = Field(default=None, max_length=64)
    project_slug: Optional[str] = Field(default=None, min_length=1, max_length=128)
    source_resource: Optional[str] = Field(default=None, min_length=1, max_length=128)
    record_id: Optional[str] = Field(default=None, min_length=1, max_length=128)
    author_id: Optional[str] = Field(default=None, min_length=1, max_length=128)
    include_cleared: Optional[bool] = None
    flagged: Optional[bool] = None
    note: Optional[str] = None
    text: Optional[str] = None
    next_step: Optional[str] = Field(default=None, alias="next")


class IdeaRequest(BaseModel):
    title: str = Field(..., min_length=1)
    type: str = ""
    stage: Optional[str] = None
    stage_code: Optional[IdeaStageCode] = None
    body: str = ""
    project: str = ""
    summary: str = ""
    by: str = "web"


class DecisionRequest(BaseModel):
    question: str = Field(..., min_length=1)
    options: List[str] = Field(..., min_length=1)
    project: str = Field(..., min_length=1)
    evidence: str = ""
    impact: str = ""
    blocking: bool = False
    by: str = "web"


class SourceResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_id: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}$")
    status: Literal["ok", "partial", "failed"]
    data_at: Optional[AwareDatetime] = None
    count: Optional[int] = Field(default=None, ge=0)
    error: str = ""


class IngestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: Literal["1.0"] = "1.0"
    report_id: Optional[str] = Field(default=None, min_length=1, max_length=128)
    collected_at: Optional[AwareDatetime] = None
    data_at: Optional[AwareDatetime] = None
    status: Literal["ok", "partial", "failed", "heartbeat"] = "ok"
    error: str = ""
    payload: Dict[str, Any] = Field(default_factory=dict)
    source_results: List[SourceResult] = Field(default_factory=list, max_length=1000)

    @model_validator(mode="after")
    def validate_report(self):
        if self.status == "heartbeat" and (self.payload or self.source_results or self.data_at or self.error):
            raise ValueError("heartbeat must not contain a snapshot or source results")
        ids = [s.source_id for s in self.source_results]
        if len(ids) != len(set(ids)):
            raise ValueError("source_results contains duplicate source_id")
        if self.status == "failed" and any(s.status != "failed" for s in self.source_results):
            raise ValueError("failed report cannot contain usable source results; use partial")
        if self.status == "ok" and any(s.status != "ok" for s in self.source_results):
            raise ValueError("ok report cannot contain unsuccessful source results")
        return self


class SourceDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}$")
    name: str = Field(min_length=1, max_length=200)
    scope: str = ""
    note: str = ""


class PluginRegistration(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: Literal["1.0"] = "1.0"
    name: str = Field(min_length=1, max_length=200)
    heartbeat_timeout_seconds: int = Field(default=3600, ge=30, le=2592000)
    stale_after_seconds: int = Field(default=86400, ge=30, le=31536000)
    sources: List[SourceDefinition] = Field(default_factory=list, max_length=1000)

    @model_validator(mode="after")
    def unique_sources(self):
        ids = [s.id for s in self.sources]
        if len(ids) != len(set(ids)):
            raise ValueError("sources contains duplicate id")
        return self
