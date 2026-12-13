"""Configuration and bounds shared by the semantic adapters."""
from __future__ import annotations

from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field


Resource = Literal["projects", "ideas", "actions"]
RESOURCES = ("projects", "ideas", "actions")
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


class SemanticConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = False
    endpoint: str = ""
    model: str = Field(default="", max_length=200)
    document_prefix: str = Field(default="", max_length=64)
    query_prefix: str = Field(default="", max_length=64)
    dimensions: int = Field(default=384, ge=1, le=4096)
    resources: list[Resource] = Field(default_factory=list, max_length=3)
    allow_external: bool = False
    token_env: str = Field(default="", pattern=r"^(?:[A-Z][A-Z0-9_]*|)$")
    timeout_seconds: float = Field(default=8, ge=0.5, le=30)

    def validate_destination(self):
        if not self.endpoint:
            return
        try:
            url = urlsplit(self.endpoint)
            port = url.port
        except ValueError as exc:
            raise ValueError("Invalid embedding endpoint") from exc
        if (url.scheme not in {"http", "https"} or not url.hostname or url.username is not None
                or url.password is not None or url.query or url.fragment or port == 0
                or not url.path.endswith("/embeddings")):
            raise ValueError("Use an exact HTTP(S) /embeddings endpoint without credentials in the URL")
        if url.hostname not in LOCAL_HOSTS and (url.scheme != "https" or not self.allow_external):
            raise ValueError("External embedding requires HTTPS and explicit allow_external")
        if len(self.resources) != len(set(self.resources)):
            raise ValueError("Semantic resource scope must not contain duplicates")


class RecordRef(BaseModel):
    model_config = ConfigDict(extra="forbid")
    resource: Resource
    id: Annotated[str, Field(min_length=1, max_length=128)]


class VersionedRef(RecordRef):
    revision: Annotated[int, Field(strict=True, ge=1)]


class SearchScope(BaseModel):
    model_config = ConfigDict(extra="forbid")
    resources: list[Resource] | None = Field(default=None, min_length=1, max_length=3)
    limit: int = Field(default=6, ge=1, le=20)


class SearchInput(SearchScope):
    query: Annotated[str, Field(min_length=1, max_length=2000)]


class SimilarInput(SearchScope):
    source: RecordRef
