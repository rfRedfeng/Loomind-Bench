"""The R8 list never ships a whole notebook; only the requested entry has notes."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from loomind_bench.config import SiteConfig
from loomind_bench.core.db import LoomindDB
from loomind_bench.core.identity import principal_for_token
from loomind_bench.core.operations import OperationService
from loomind_bench.core.r8_ideas import idea_detail, ideas_page
from loomind_bench.web.r8_ideas import create_r8_ideas_router


@pytest.fixture
def db(tmp_path):
    cfg = SiteConfig(auth={
        "enabled": True,
        "write_token": "owner",
        "agents": {
            "library": {"token": "book", "resources": ["ideas"]},
            "other": {"token": "other", "resources": ["projects"]},
        },
    })
    return LoomindDB(tmp_path / "library.db", cfg)


def populate(db):
    with db._connect() as conn:
        conn.executemany(
            """INSERT INTO ideas(slug,title,type,stage,summary,body,shelved,created_at,updated_at)
               VALUES (?,?,?,?,?,?,?,'2026-12-25','2026-12-26')""",
            [(f"i{i:02}", f"标题 {i}", f"分类 {i % 9}", "方案" if i % 2 else "成稿",
              "摘要", "文" * 5810 + "AbC%_xyz" if i == 0 else "示例", int(i == 61))
             for i in range(62)])
        conn.executemany(
            "INSERT INTO idea_notes(idea_slug,date,text,source) VALUES (?,'2026-12-26',?,'mcp')",
            [("i00", f"补记 {i}") for i in range(46)] + [("i01", "其他内容")])


def test_ideas_pagination_and_detail(db):
    principal = principal_for_token("book", db.config)
    empty = ideas_page(db, principal)
    assert empty["featured"] is None and empty["total"] == 0 and empty["records"] == []
    populate(db)
    seen = []
    for page in range(1, 11):
        data = ideas_page(db, principal, page=page)
        assert (data["total"], data["remaining"], data["pages"]) == (61, 60, 10)
        assert len(data["categories"]) == 9 and len(data["records"]) == 6
        if page == 1:
            lead = data["featured"]
            assert lead["chars"] == 5818 and lead["note_count"] == 46
            seen.append(lead)
        else:
            assert data["featured"] is None
        seen.extend(data["records"])
    assert [r["slug"] for r in seen] == [f"i{i:02}" for i in range(61)]
    assert all("body" not in r and "notes" not in r and r["cover"] is None for r in seen)
    assert ideas_page(db, principal, page=999)["page"] == 10
    idea = idea_detail(db, principal, "i00")["idea"]
    assert len(idea["body"]) == 5818
    assert [n["text"] for n in idea["notes"]] == [f"补记 {i}" for i in range(46)]
    assert idea["notes"][0]["source"] == "mcp"


def test_ideas_filters_and_literal_search(db):
    principal = principal_for_token("book", db.config)
    populate(db)
    result = ideas_page(db, principal, q="abc%_XYZ", stage="成稿", category="分类 0")
    assert result["featured"] is None and result["total"] == result["remaining"] == 1
    assert result["records"][0]["slug"] == "i00"
    assert ideas_page(db, principal, q="abcXYxyz")["total"] == 0
    assert ideas_page(db, principal, q="abc", stage="方案")["total"] == 0
    assert ideas_page(db, principal, q="分类 0")["total"] == 7
    assert ideas_page(db, principal, shelved="only")["records"][0]["slug"] == "i61"
    assert ideas_page(db, principal, shelved="all")["total"] == 62
    with pytest.raises(PermissionError):
        idea_detail(db, principal_for_token("other", db.config), "i00")


def test_ideas_keep_identity_and_cover_on_reorder(db, monkeypatch):
    monkeypatch.delenv("R8_DISABLE_COVERS", raising=False)
    writer = principal_for_token("owner", db.config)
    reader = principal_for_token("book", db.config)
    service = OperationService(db)
    populate(db)
    with db._connect() as conn:
        conn.execute("UPDATE ideas SET updated_at='2020-01-01'")
    result = service.execute("ideas", {
        "operation": "update", "id": "i14", "request_id": "ideas-add-cover", "expected_revision": 1,
        "data": {"cover": {"type": "template", "template": "circuit"}},
    }, writer)
    assert result["ok"]
    page = ideas_page(db, reader)
    assert page["featured"]["slug"] == "i14"
    assert page["featured"]["cover"]["template"] == "circuit"
    assert not any(record["cover"] for record in page["records"])
    for revision, expected in [(1, False), (2, True)]:
        result = service.execute("ideas", {
            "operation": "update", "id": "i14", "request_id": f"edit-{revision}",
            "expected_revision": revision, "data": {"body": "修改后的正文"},
        }, writer)
        assert result["ok"] is expected
    changed = idea_detail(db, reader, "i14")["idea"]
    assert changed["body"] == "修改后的正文" and changed["cover"] == page["featured"]["cover"]
    assert idea_detail(db, reader, "i00")["idea"]["chars"] == 5818


def test_ideas_http_permissions_and_bounds(db):
    populate(db)
    app = FastAPI()
    app.include_router(create_r8_ideas_router(db, db.config))
    with TestClient(app) as client:
        path = "/api/v1/r8/ideas"
        for url in (path, path + "/i00"):
            assert client.get(url).status_code == 401
            assert client.get(url, headers={"Authorization": "Bearer other"}).status_code == 403
            response = client.get(url, headers={"Authorization": "Bearer book"})
            assert response.status_code == 200 and not response.json()["can_write"]
            assert "no-store" in response.headers["cache-control"]
        client.headers["Authorization"] = "Bearer owner"
        assert client.get(path + "/missing").status_code == 404
        assert client.get(path + "?limit=31").status_code == 422
        assert client.get(path + "?page=0").status_code == 422
        assert client.get(path + "?shelved=bad").status_code == 422
        data = client.get(path, params={"type": "分类 0", "limit": 2}).json()
        assert data["can_write"] and len(data["records"]) == 2 and data["total"] == 7
