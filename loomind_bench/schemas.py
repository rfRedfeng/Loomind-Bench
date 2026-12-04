"""Single-source Pydantic schemas for REST API, MCP responses, and plugin ingest."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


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


class IdeaRequest(BaseModel):
    title: str = Field(..., min_length=1)
    type: str = "待整理"
    stage: str = "想法"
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


class IngestRequest(BaseModel):
    status: str = "ok"
    error: str = ""
    payload: Dict[str, Any] = Field(default_factory=dict)
