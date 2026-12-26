"""Authenticated, read-only HTTP projections for the ideas library."""
from fastapi import APIRouter, HTTPException, Query, Request, Response

from loomind_bench.config import SiteConfig
from loomind_bench.core.db import LoomindDB
from loomind_bench.core.r8_ideas import Shelved, idea_detail, ideas_page
from loomind_bench.web.auth import principal_from_request


def create_r8_ideas_router(db: LoomindDB, config: SiteConfig) -> APIRouter:
    router = APIRouter(prefix="/api/v1/r8/ideas", tags=["ideas"])

    def reader(request: Request, response: Response):
        principal = principal_from_request(request, config)
        if not principal.allows("read", "ideas"):
            raise HTTPException(status_code=403, detail="没有查看想法的权限")
        response.headers["Cache-Control"] = "private, no-store"
        return principal

    @router.get("")
    def library(request: Request, response: Response, q: str = Query("", max_length=500),
                category: str = Query("", alias="type", max_length=200),
                stage: str = Query("", max_length=200), shelved: Shelved = "active",
                page: int = Query(1, ge=1), limit: int = Query(6, ge=1, le=30)):
        return ideas_page(db, reader(request, response), q=q, category=category, stage=stage,
                          shelved=shelved, page=page, limit=limit)

    @router.get("/{slug}")
    def read_idea(slug: str, request: Request, response: Response):
        data = idea_detail(db, reader(request, response), slug)
        if data is None:
            raise HTTPException(status_code=404, detail="找不到这条想法")
        return data

    return router
