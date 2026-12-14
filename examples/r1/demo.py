"""Publish three R1 scenarios via MCP in a new local demo, then serve the React app."""
import argparse
import asyncio
import json
import tempfile
import secrets
import os
from pathlib import Path

import uvicorn

from loomind_bench.agent.mcp import auth_principal_var, create_mcp_server
from loomind_bench.config import load_config
from loomind_bench.core.db import LoomindDB
from loomind_bench.core.identity import principal_for_token
from loomind_bench.web.server import create_app


async def build(cfg):
    db = LoomindDB(cfg.resolved_db_path(), cfg)
    server = create_mcp_server(db, cfg)

    async def call(**args):
        result = await server.call_tool("loomind_app", args)
        if isinstance(result, tuple):
            payload = result[1]["result"]
        else:
            content = getattr(result, "content", result)
            payload = json.loads(content[0].text)
        if not payload.get("ok"):
            raise RuntimeError(payload)
        return payload

    async def publish(key, **args):
        plan = await call(action="preview", **args)
        reply = await call(action="publish", plan_id=plan["plan_id"], request_id=key)
        print(key, reply["route"], reply["config_revision"], flush=True)
        return reply

    token = auth_principal_var.set(principal_for_token(cfg.auth.agents["builder"].token, cfg, "mcp"))
    try:
        await call(action="discover")
        await publish("01-tasks", spec={
            "id": "todos", "label": "待办管理",
            "collection": {"id": "todos", "fields": {"title": "text", "completed": "boolean"}},
            "views": [{"id": "tasks", "type": "TaskList", "source": "dataset.todos",
                       "actions": ["create", "update", "delete"]}],
        })
        project = await publish("02-projects", spec={
            "id": "project-journal", "label": "项目手记",
            "datasets": {
                "journals": {"storage_kind": "documents", "fields": [
                    {"id": "title", "type": "text", "role": "title"},
                    {"id": "body", "type": "markdown", "role": "body"},
                ]},
                "updates": {"storage_kind": "append_log", "fields": [
                    {"id": "project_id", "type": "ref", "role": "parent_ref",
                     "ref_target": "dataset.journals", "required": True},
                    {"id": "note", "type": "text", "role": "body", "required": True},
                ]},
            },
            "views": [{"id": "details", "type": "MasterDetail", "source": "dataset.journals",
                       "actions": ["create", "update"], "child_view": {
                           "source": "dataset.updates", "ref_field": "project_id",
                           "text_field": "note", "actions": ["create"]}}],
        })
        await publish("03-overview", mode="patch", app_id=project["app_id"],
                      expected_revision=project["config_revision"], operations=[
                          {"action": "add", "position": "first", "view": {
                              "id": "progress-count", "type": "Metric", "source": "dataset.updates",
                              "metric": {"op": "count", "label": "进度记录数"}}},
                          {"action": "pin_to_overview", "target": "progress-count"},
                      ])
    finally:
        auth_principal_var.reset(token)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, help="New directory only. Defaults to a temporary directory.")
    parser.add_argument("--port", type=int, default=8149)
    parser.add_argument("--prepare-only", action="store_true")
    args = parser.parse_args()
    root = args.out or Path(tempfile.mkdtemp(prefix="bench-r1-"))
    if args.out:
        if root.exists():
            parser.error("Directory exists. Choose a new directory or use loomind serve to reopen.")
        root.mkdir(parents=True)
    config = root.resolve() / "site.json"
    # Keep the demo independent of any real workspace credentials.
    for key in ("USER_TOKEN", "READ_TOKEN", "WRITE_TOKEN", "AUTH_ENABLED", "HOST", "PORT"):
        os.environ.pop("LOOMIND_" + key, None)
    auth = {
        "enabled": True, "user_token": secrets.token_urlsafe(), "read_token": secrets.token_urlsafe(),
        "agents": {
            "builder": {"token": secrets.token_urlsafe(), "role": "write", "resources": ["*"]},
            "inbox": {"token": secrets.token_urlsafe(), "role": "write_only", "resources": ["dataset.todos"]},
        },
    }
    with config.open("x", encoding="utf-8") as file:
        os.fchmod(file.fileno(), 0o600)
        json.dump({"db_path": "loomind.db", "host": "127.0.0.1", "port": args.port,
                   "auth": auth, "base_url": f"http://127.0.0.1:{args.port}"}, file, indent=2)
    print("演示配置（请勿分享）", config, flush=True)
    print("Web 用户令牌", auth["user_token"], flush=True)
    site = load_config(str(config))
    asyncio.run(build(site))
    if not args.prepare_only:
        print(f"http://127.0.0.1:{args.port}/todos", flush=True)
        uvicorn.run(create_app(config=site), host="127.0.0.1", port=args.port)
