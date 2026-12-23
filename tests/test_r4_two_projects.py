"""R4.2 acceptance over public HTTP using two synthetic project schemas."""
from __future__ import annotations

import asyncio
from pathlib import Path

import httpx

from examples.r4.r4_workspace import TOKENS, build_workspace
from examples.r4.research_workspace import AGENT_TOKEN, PROJECT, RESOURCE, add_research_workspace
from loomind_bench.config import load_config
from loomind_bench.web.server import create_app

PRODUCT = "product-workspace"
PRODUCT_DATA = "dataset.product_items"
SHARED_KEY = "每日构建自动回归"


def _product_files(workspace: Path) -> dict[Path, bytes]:
    return {
        file.relative_to(workspace): file.read_bytes()
        for base in (workspace / "pages" / PRODUCT, workspace / "datasets" / "product_items")
        for file in base.glob("*.json")
    }


def test_research_reuses_builder_and_feedback_without_cross_project_writes(tmp_path: Path):
    build_workspace(tmp_path)
    original_files = _product_files(tmp_path)
    add_research_workspace(tmp_path)
    assert _product_files(tmp_path) == original_files
    config = load_config(str(tmp_path / "site.json"))
    app = create_app(config=config)

    async def run():
        calls = 0
        response_bytes = 0
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
                async def request(method, path, *, token=None, status=200, **kwargs):
                    nonlocal calls, response_bytes
                    headers = {"Authorization": f"Bearer {token}"} if token else {}
                    response = await client.request(method, path, headers=headers, **kwargs)
                    calls += 1
                    response_bytes += len(response.content)
                    assert response.status_code == status, (method, path, response.status_code, response.text)
                    return response.json()

                async def operation(resource, name, *, token=None, status=200, **options):
                    return await request(
                        "POST", f"/api/v1/data/{resource}/operations", token=token, status=status,
                        json={"operation": name, **options},
                    )

                async def discover(project, token, status=200):
                    return await request(
                        "GET", "/api/v1/builder/discover", token=token, status=status,
                        params={"view": "project", "project_slug": project},
                    )

                async def feedback(project, token, status=200):
                    return await request(
                        "GET", "/api/v1/data/annotations", token=token, status=status,
                        params={"project_slug": project},
                    )

                research = await discover(PROJECT, AGENT_TOKEN)
                assert research["rules_version"] == 1
                assert research["areas"][0]["resource"] == RESOURCE
                assert research["areas"][0]["match_by"] == ["question"]
                product_token = TOKENS["session_agent"]
                product = await discover(PRODUCT, product_token)
                assert product["areas"][0]["match_by"] == ["title"]

                await request("POST", "/api/v1/login", json={"token": TOKENS["owner"]})
                client.headers["X-Loomind-CSRF"] = "1"
                for project, source, note in (
                    (PRODUCT, PRODUCT_DATA, "保留产品回归反馈"),
                    (PROJECT, RESOURCE, "补足研究样本"),
                ):
                    await operation(
                        "annotations", "note", request_id=f"feedback-{project}", expected_revision=0,
                        data={
                            "project_slug": project, "source_resource": source,
                            "record_id": "rec-0001", "note": note,
                        },
                    )

                # Clear the browser cookie before testing stateless Agent access.
                client.cookies.clear()
                original_feedback = (await feedback(PRODUCT, product_token))["data"]["records"]
                for own_project, foreign_project, own_source, foreign_source, token, own_key, foreign_key in (
                    (PRODUCT, PROJECT, PRODUCT_DATA, RESOURCE, product_token, "title", "question"),
                    (PROJECT, PRODUCT, RESOURCE, PRODUCT_DATA, AGENT_TOKEN, "question", "title"),
                ):
                    record = (await request(
                        "GET", f"/api/v1/data/{own_source}/records/rec-0001", token=token,
                    ))["data"]
                    assert record["fields"][own_key] == SHARED_KEY
                    notes = (await feedback(own_project, token))["data"]["records"]
                    assert [(row["source_resource"], row["record_id"]) for row in notes] == [(own_source, "rec-0001")]
                    await discover(foreign_project, token, status=403)
                    await request("GET", f"/api/v1/data/{foreign_source}/records/rec-0001", token=token, status=403)
                    await operation(
                        foreign_source, "sync", token=token, status=403, match_by=[foreign_key],
                        data={foreign_key: SHARED_KEY}, request_id=f"cross-sync-{own_project}",
                    )
                    await feedback(foreign_project, token, status=403)

                synchronized = await operation(
                    RESOURCE, "sync", token=AGENT_TOKEN, match_by=["question"], expected_revision=1,
                    data={"question": SHARED_KEY, "runs": 3, "finding": "证据支持"},
                    request_id="research-confirm",
                )
                assert synchronized["action"] == "updated"
                assert synchronized["id"] == "rec-0001" and synchronized["revision"] == 2
                notes = (await feedback(PROJECT, AGENT_TOKEN))["data"]["records"]
                assert len(notes) == 1 and notes[0]["note"] == "补足研究样本"
                assert notes[0]["version_changed"]
                assert (await feedback(PRODUCT, product_token))["data"]["records"] == original_feedback
                assert await discover(PRODUCT, product_token) == product

                # Even with workspace write access, a regular app cannot bind a foreign owned Dataset.
                forbidden_binding = await request(
                    "POST", "/api/v1/builder/preview", token=TOKENS["write"], status=409,
                    json={
                        "id": "wrong-project-binding", "label": "错误绑定", "project_slug": PRODUCT,
                        "views": [{"id": "foreign", "type": "RecordTable", "source": RESOURCE}],
                    },
                )
                assert forbidden_binding["reason"] == "cross_project_binding"

                # The existing overview uses only the research metric, not the business table.
                overview = await request("GET", "/api/v1/builder/overview", token=TOKENS["write"])
                preview = await request(
                    "POST", "/api/v1/builder/preview", token=TOKENS["write"],
                    json={
                        "mode": "overview", "expected_revision": overview["revision"],
                        "operations": [{"action": "add", "target_app": PROJECT, "target_view": "experiment-count"}],
                    },
                )
                await request("POST", "/api/v1/builder/publish", token=TOKENS["write"], json={
                    "plan_id": preview["plan_id"], "request_id": "research-metric-overview",
                })
                pinned = await request("GET", "/api/v1/builder/overview", token=TOKENS["write"])
                assert any(
                    card["target_app"] == PROJECT and card["target_view"] == "experiment-count"
                    for card in pinned["instances"]
                )
                ref_query = {"app_id": PROJECT, "view_id": "experiment-count"}
                ref = await request("GET", "/api/v1/builder/view-ref", token=AGENT_TOKEN, params=ref_query)
                assert ref["metric"]["count"] == 2
                await request("GET", "/api/v1/builder/view-ref", token=product_token, params=ref_query, status=403)

                # Revoke only the source grant. Previously fetched values must not be returned.
                config.auth.agents["research-agent"].resources.remove(RESOURCE)
                await request("GET", "/api/v1/builder/view-ref", token=AGENT_TOKEN, params=ref_query, status=403)
                assert (await feedback(PROJECT, AGENT_TOKEN))["data"]["records"] == []
                assert (await feedback(PRODUCT, product_token))["data"]["records"] == original_feedback

                # Existing research apps can toggle presentation without touching saved notes.
                app_definition = await request(
                    "GET", "/api/v1/builder/discover", token=TOKENS["write"], params={"app_id": PROJECT},
                )
                patch_request = {
                    "mode": "patch", "app_id": PROJECT,
                    "expected_revision": app_definition["config_revision"],
                    "operations": [{"action": "update", "target": "experiments", "annotations": False}],
                }
                patch_preview = await request(
                    "POST", "/api/v1/builder/preview", token=TOKENS["write"], json=patch_request,
                )
                await request("POST", "/api/v1/builder/publish", token=TOKENS["write"], json={
                    "plan_id": patch_preview["plan_id"], "request_id": "hide-research-feedback",
                })
                page = await request("GET", f"/api/v1/pages/{PROJECT}", token=TOKENS["write"])
                table = next(component for component in page["definition"]["components"] if component["id"] == "experiments")
                assert table["props"]["annotations"] is False
                assert (await feedback(PROJECT, TOKENS["write"]))["data"]["records"][0]["note"] == "补足研究样本"
        print(f"R4.2 deterministic HTTP acceptance: {calls} calls, {response_bytes} response bytes")

    asyncio.run(run())
    assert _product_files(tmp_path) == original_files
    assert not (tmp_path / "pages" / "wrong-project-binding").exists()
