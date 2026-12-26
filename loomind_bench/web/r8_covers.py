"""Always re-authorize both the record and its source before serving any bytes."""
from fastapi import APIRouter, HTTPException, Request, Response

from loomind_bench.core.r8_covers import cover_media
from loomind_bench.web.auth import principal_from_request


def create_r8_covers_router(cfg, db):
    router = APIRouter(prefix="/api/v1/r8/covers")

    @router.get("/{resource}/{key}/{variant}")
    def image(request: Request, resource: str, key: str, variant: str, id: str):
        principal = principal_from_request(request, cfg)
        result = cover_media(db, principal, resource, id, key, variant)
        headers = {"Cache-Control": "private, no-store", "Vary": "Authorization, Cookie",
                   "X-Content-Type-Options": "nosniff", "Content-Security-Policy": "default-src 'none'; sandbox"}
        if not result:
            raise HTTPException(status_code=404, detail="封面不可用", headers=headers)
        raw, mime = result
        if variant == "source":
            headers["Content-Disposition"] = 'attachment; filename="cover.' + mime.split("/")[-1] + '"'
        return Response(raw, media_type=mime, headers=headers)

    return router
