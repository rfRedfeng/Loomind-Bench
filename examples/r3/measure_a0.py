"""R3 A0 baseline measurement: deterministic replay, independent MCP HTTP client, and R2 snapshot."""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import http.client
import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from unittest.mock import patch
from urllib.error import HTTPError

import httpx

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tests.r2_fixtures import FROZEN_NOW_TS, WorkspaceEnv
from tests.r3_fixtures import build_r3_workspace_alpha, build_r3_workspace_beta

SCENARIOS = ("query", "create", "patch")
RUNS = 3
TOOL_HOST_TOKENS = "未测"


def compact_json_bytes(value: Any) -> int:
    raw = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return len(raw.encode("utf-8"))


def _site_document(env: WorkspaceEnv, port: int) -> Dict[str, Any]:
    cfg = env.cfg
    agents = {}
    for name, cred in cfg.auth.agents.items():
        agents[name] = {"token": cred.token, "role": cred.role, "resources": list(cred.resources)}
    return {
        "site_title": cfg.site_title,
        "db_path": str(cfg.resolved_db_path()),
        "host": "127.0.0.1",
        "port": port,
        "display_time_zone": cfg.display_time_zone,
        "agent_locale": cfg.agent_locale,
        "modules": dict(cfg.modules),
        "semantic_search": {"enabled": False},
        "usage_plugin_id": cfg.usage_plugin_id,
        "base_url": "http://127.0.0.1:" + str(port),
        "auth": {
            "enabled": True,
            "user_token": cfg.auth.user_token,
            "read_token": cfg.auth.read_token,
            "write_token": cfg.auth.write_token,
            "collector_tokens": dict(cfg.auth.collector_tokens),
            "cookie_name": cfg.auth.cookie_name,
            "agents": agents,
        },
    }


def write_site(env: WorkspaceEnv, port: int) -> Path:
    path = env.root / "site.json"
    path.write_text(json.dumps(_site_document(env, port), ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _start_server(env: WorkspaceEnv, port: int) -> subprocess.Popen:
    write_site(env, port)
    proc = subprocess.Popen(
        [sys.executable, str(Path(__file__).resolve()), "--serve", str(env.root / "site.json"), str(port)],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=os.environ.copy(),
    )
    deadline = time.time() + 20
    while time.time() < deadline:
        if proc.poll() is not None:
            raise RuntimeError("server exited during startup")
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return proc
        except OSError:
            time.sleep(0.05)
    proc.kill()
    raise TimeoutError("server did not start")


def _stop_server(proc: Optional[subprocess.Popen]) -> None:
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)


class McpHttpClient:
    def __init__(self, host: str, port: int, token: str):
        self.host = host
        self.port = int(port)
        self.conn = http.client.HTTPConnection(host, self.port, timeout=20.0)
        self.headers = {
            "Authorization": "Bearer " + token,
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        }
        self._id = 0

    def close(self) -> None:
        self.conn.close()

    def rpc(self, method: str, params: Dict[str, Any]) -> Tuple[Dict[str, Any], int]:
        self._id += 1
        body = {"jsonrpc": "2.0", "id": self._id, "method": method, "params": params}
        raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers = dict(self.headers)
        headers["Content-Length"] = str(len(raw))
        try:
            self.conn.request("POST", "/mcp", body=raw, headers=headers)
            response = self.conn.getresponse()
            content = response.read()
        except (http.client.HTTPException, OSError):
            self.conn.close()
            self.conn = http.client.HTTPConnection(self.host, self.port, timeout=20.0)
            self.conn.request("POST", "/mcp", body=raw, headers=headers)
            response = self.conn.getresponse()
            content = response.read()
        text = content.decode("utf-8")
        if response.status >= 400:
            raise RuntimeError("MCP HTTP " + str(response.status) + ": " + text[:300])
        content_type = response.getheader("Content-Type", "")
        if "text/event-stream" in content_type:
            payload = None
            for line in text.splitlines():
                if line.startswith("data:"):
                    payload = json.loads(line[5:].strip())
                    break
            if payload is None:
                raise RuntimeError("MCP SSE response missing data")
        else:
            payload = json.loads(text)
        return payload, len(content)

    def initialize(self) -> int:
        body, size = self.rpc("initialize", {
            "protocolVersion": "2025-03-26", "capabilities": {},
            "clientInfo": {"name": "r3-a0-measure", "version": "1.0"},
        })
        if "error" in body:
            raise RuntimeError("MCP initialize failed: " + json.dumps(body))
        return size

    def call_tool(self, name: str, arguments: Dict[str, Any]) -> Tuple[Dict[str, Any], int]:
        body, size = self.rpc("tools/call", {"name": name, "arguments": arguments})
        if "error" in body:
            raise RuntimeError("MCP tool error: " + json.dumps(body))
        result = body.get("result") or {}
        content = result.get("content") or []
        text = content[0].get("text") if content else None
        if text is None:
            raise RuntimeError("MCP tool returned no text")
        return json.loads(text), size


def _scenario_args(scenario: str, run: int, session: str, config_revision: str) -> Tuple[str, Dict[str, Any]]:
    if scenario == "query":
        return "loomind_data", {"resource_id": "usage", "operation": "read"}
    if scenario == "create":
        return "loomind_data", {
            "resource_id": "dataset.daily_tasks",
            "operation": "create",
            "request_id": "a0-" + session + "-create-" + str(run),
            "data": {"title": "基线新增任务 " + session + "-" + str(run), "completed": False},
        }
    if scenario == "patch":
        return "loomind_app", {
            "action": "preview",
            "mode": "patch",
            "app_id": "daily-work",
            "expected_revision": config_revision,
            "operations": [{"action": "update", "target": "open-tasks", "heading": "待办事项（A0 " + session + "-" + str(run) + "）"}],
        }
    raise ValueError(scenario)


def _config_revision(env: WorkspaceEnv) -> str:
    writer = env.principals["write"]
    return str(env.builder.discover(writer, app_id="daily-work")["config_revision"])


async def _call_inprocess(env: WorkspaceEnv, tool: str, args: Dict[str, Any], principal: Optional[Any] = None) -> Dict[str, Any]:
    from loomind_bench.agent.mcp import auth_principal_var
    token = auth_principal_var.set(principal or env.principals["write"])
    try:
        result = await env.mcp.call_tool(tool, args)
    finally:
        auth_principal_var.reset(token)
    if isinstance(result, tuple):
        payload = result[1]["result"]
    else:
        content = getattr(result, "content", result)
        payload = json.loads(content[0].text)
    return payload


def _record(scenario: str, session: str, method: str, run: int, payload: Dict[str, Any], *, elapsed_ms: float,
            compact_bytes: int, transport_bytes: Any, tool_calls: int = 1, retries: int = 0,
            manual_corrections: int = 0) -> Dict[str, Any]:
    return {
        "method": method,
        "scenario": scenario,
        "session": session,
        "run": run + 1,
        "ok": bool(payload.get("ok")),
        "retries": retries,
        "manual_corrections": manual_corrections,
        "tool_calls": tool_calls,
        "compact_json_bytes": compact_bytes,
        "transport_bytes": transport_bytes,
        "elapsed_ms": round(elapsed_ms, 3),
        "host_input_tokens": TOOL_HOST_TOKENS,
        "host_output_tokens": TOOL_HOST_TOKENS,
    }


def measure_fixed_replay(base_tmp: Path) -> List[Dict[str, Any]]:
    records: List[Dict[str, Any]] = []
    for scenario in SCENARIOS:
        for session in ("cold", "warm"):
            shared: Optional[WorkspaceEnv] = None
            for run in range(RUNS):
                if session == "cold" or shared is None:
                    env = build_r3_workspace_alpha(base_tmp / ("fixed-" + scenario + "-" + session + "-" + str(run)), publish_legacy_r2=True)
                else:
                    env = shared
                rev = _config_revision(env) if scenario == "patch" else ""
                if session == "warm":
                    shared = env
                tool, args = _scenario_args(scenario, run, session + "-fixed", rev)
                t0 = time.perf_counter()
                payload = asyncio.run(_call_inprocess(env, tool, args))
                elapsed = (time.perf_counter() - t0) * 1000.0
                records.append(_record(scenario, session, "fixed_replay", run, payload,
                                       elapsed_ms=elapsed, compact_bytes=compact_json_bytes(payload),
                                       transport_bytes="未测"))
    return records


def _measure_http_call(client: McpHttpClient, scenario: str, session: str, run: int, rev: str) -> Dict[str, Any]:
    tool, args = _scenario_args(scenario, run, session + "-mcp", rev)
    t0 = time.perf_counter()
    payload, size = client.call_tool(tool, args)
    elapsed = (time.perf_counter() - t0) * 1000.0
    return _record(scenario, session, "independent_mcp", run, payload,
                   elapsed_ms=elapsed, compact_bytes=compact_json_bytes(payload), transport_bytes=size)


def measure_independent_mcp(base_tmp: Path) -> List[Dict[str, Any]]:
    records: List[Dict[str, Any]] = []
    for scenario in SCENARIOS:
        for session in ("cold", "warm"):
            warm_proc: Optional[subprocess.Popen] = None
            warm_client: Optional[McpHttpClient] = None
            warm_env: Optional[WorkspaceEnv] = None
            try:
                for run in range(RUNS):
                    if session == "cold":
                        env = build_r3_workspace_alpha(base_tmp / ("mcp-" + scenario + "-cold-" + str(run)), publish_legacy_r2=True)
                        port = _free_port()
                        proc = _start_server(env, port)
                        client = McpHttpClient("127.0.0.1", port, env.cfg.auth.write_token)
                        try:
                            rev = _config_revision(env) if scenario == "patch" else ""
                            client.initialize()
                            records.append(_measure_http_call(client, scenario, session, run, rev))
                        finally:
                            client.close()
                            _stop_server(proc)
                    else:
                        if warm_client is None:
                            env = build_r3_workspace_alpha(base_tmp / ("mcp-" + scenario + "-warm"), publish_legacy_r2=True)
                            port = _free_port()
                            warm_proc = _start_server(env, port)
                            warm_client = McpHttpClient("127.0.0.1", port, env.cfg.auth.write_token)
                            warm_env = env
                            warm_client.initialize()
                        assert warm_env is not None
                        rev = _config_revision(warm_env) if scenario == "patch" else ""
                        records.append(_measure_http_call(warm_client, scenario, session, run, rev))
            finally:
                if warm_client is not None:
                    warm_client.close()
                _stop_server(warm_proc)
    return records


def _sdk_urlopen(env: WorkspaceEnv):
    def _open(req, timeout=15.0):
        async def _send():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=env.app), base_url="http://localhost") as client:
                return await client.request(
                    req.get_method(), req.full_url.replace("http://localhost", ""),
                    headers=dict(req.header_items()), content=req.data,
                )
        resp = asyncio.run(_send())
        if resp.status_code >= 400:
            raise HTTPError(req.full_url, resp.status_code, resp.reason_phrase, resp.headers, io.BytesIO(resp.content))
        class _R:
            status = resp.status_code
            def read(self):
                return resp.content
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
        return _R()
    return _open


def _canonical_hash(value: Any) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _usage_summary(res: Dict[str, Any]) -> Dict[str, Any]:
    data = res.get("data") or {}
    projections = data.get("projections") or {}
    today = projections.get("today_tokens") or {}
    total = projections.get("total_tokens") or {}
    return {
        "health": data.get("health"),
        "today_status": today.get("status"),
        "today_reason": today.get("reason"),
        "today_value": today.get("value"),
        "today_data_available": today.get("data_available"),
        "total_tokens": total.get("value"),
        "compact_json_bytes": compact_json_bytes(res),
    }


def _catalog_view(res: Dict[str, Any]) -> Dict[str, Any]:
    caps = res.get("capabilities") or []
    availability = {}
    for c in caps:
        availability[c.get("capability_id")] = (c.get("availability") or {}).get("status")
    return {
        "count": res.get("returned_count", len(caps)),
        "ids": [c.get("capability_id") for c in caps],
        "availability": availability,
    }


def _legacy_discover_view(res: Dict[str, Any]) -> Dict[str, Any]:
    datasets = res.get("datasets") if isinstance(res.get("datasets"), list) else []
    dataset_ids = [d.get("id") if isinstance(d, dict) else str(d) for d in datasets]
    components = res.get("components") if isinstance(res.get("components"), list) else []
    return {
        "keys": sorted(res.keys()),
        "dataset_ids": dataset_ids,
        "component_count": len(components),
        "compact_json_bytes": compact_json_bytes(res),
    }


def collect_snapshot() -> Dict[str, Any]:
    from loomind_bench.agent.mcp import auth_principal_var
    from loomind_bench.core.datasets import DatasetStore
    from loomind_bench.sdk import Client
    with tempfile.TemporaryDirectory(prefix="loomind-a0-snapshot-") as tmp:
        tmp_path = Path(tmp)
        alpha = build_r3_workspace_alpha(tmp_path / "alpha-snapshot", publish_legacy_r2=True)
        beta = build_r3_workspace_beta(tmp_path / "beta-snapshot")
        reader = alpha.principals["agent_ro"]
        store = DatasetStore(alpha.root / "datasets")
        tasks = store.read("daily_tasks")["data"]["records"]
        projects = store.read("projects_ref")["data"]["records"]
        progress = store.read("progress_log")["data"]["records"]
        raw_snapshot = {
            "daily_tasks": [{"title": r["fields"]["title"], "completed": r["fields"]["completed"]} for r in tasks],
            "projects_ref": [{"title": r["fields"]["title"], "owner_ctx": r["fields"]["owner_ctx"]} for r in projects],
            "progress_log": [{"title": r["fields"]["title"], "project": r["fields"]["project"]} for r in progress],
            "usage": {"today_tokens": 1200, "total_tokens": 2000, "timezone": "Asia/Shanghai", "date": "2026-12-15"},
        }
        legacy_ref = alpha.builder.resolve_view_ref("daily-work", "today-tokens", reader, now_ts=FROZEN_NOW_TS)

        def sdk_discover() -> Dict[str, Any]:
            with patch("loomind_bench.sdk.urlopen", side_effect=_sdk_urlopen(alpha)):
                return Client("http://localhost", alpha.tokens["agent_ro"]).builder.discover()

        def mcp_discover() -> Dict[str, Any]:
            token = auth_principal_var.set(reader)
            try:
                result = asyncio.run(alpha.mcp.call_tool("loomind_app", {"action": "discover"}))
            finally:
                auth_principal_var.reset(token)
            if isinstance(result, tuple):
                return result[1]["result"]
            content = getattr(result, "content", result)
            return json.loads(content[0].text)

        with patch("loomind_bench.core.business_ops.observability.time.time", return_value=FROZEN_NOW_TS), \
             patch("loomind_bench.core.connections.time.time", return_value=FROZEN_NOW_TS):
            before_catalog = alpha.builder.discover(reader, view="catalog", now_ts=FROZEN_NOW_TS)
            before_usage = asyncio.run(_call_inprocess(alpha, "loomind_data", {"resource_id": "usage", "operation": "read"}, reader))
            before_sdk = sdk_discover()
            before_mcp = mcp_discover()

            alpha.cfg.modules["usage"] = False
            after_catalog = alpha.builder.discover(reader, view="catalog", now_ts=FROZEN_NOW_TS)
            after_usage = asyncio.run(_call_inprocess(alpha, "loomind_data", {"resource_id": "usage", "operation": "read"}, reader))
            after_sdk = sdk_discover()
            after_mcp = mcp_discover()
            alpha.cfg.modules["usage"] = True

        app_json = json.loads((alpha.pages.pages_dir / "daily-work" / "app.json").read_text(encoding="utf-8"))
        metric = legacy_ref.get("metric") or {}
        return {
            "fixture": {
                "alpha": {
                    "tasks_total": len(tasks),
                    "tasks_open": sum(1 for r in tasks if not r["fields"]["completed"]),
                    "tasks_completed": sum(1 for r in tasks if r["fields"]["completed"]),
                    "today_tokens": 1200,
                    "total_tokens": 2000,
                    "same_name_projects": len(projects),
                    "progress_records": len(progress),
                },
                "beta": {"task_collections": 2, "hidden_canary_project": True, "usage_disabled": not beta.cfg.modules.get("usage", True)},
                "synthetic_only": True,
            },
            "raw_snapshot_sha256": _canonical_hash(raw_snapshot),
            "legacy_r2_app": {
                "app_id": "daily-work",
                "label": app_json.get("label"),
                "views": [v.get("id") for v in app_json.get("views") or []],
                "config_revision": _config_revision(alpha),
                "app_json_sha256": _canonical_hash({"views": app_json.get("views"), "bindings": app_json.get("bindings"), "layout": app_json.get("layout")}),
            },
            "overview_ref": {
                "app_id": "daily-work", "view_id": "today-tokens",
                "status": metric.get("status"), "value": metric.get("value"),
                "unit": metric.get("unit"), "time_window": metric.get("time_window"),
            },
            "authorization": {
                "reader": {"principal_id": reader.principal_id, "kind": reader.kind, "permissions": sorted(reader.permissions), "resource_grants": sorted(reader.resource_grants)},
            },
            "catalog_before_disable": _catalog_view(before_catalog),
            "catalog_after_disable": _catalog_view(after_catalog),
            "usage_read_before_disable": _usage_summary(before_usage),
            "usage_read_after_disable": _usage_summary(after_usage),
            "legacy_sdk_before_disable": _legacy_discover_view(before_sdk),
            "legacy_sdk_after_disable": _legacy_discover_view(after_sdk),
            "mcp_legacy_before_disable": _legacy_discover_view(before_mcp),
            "mcp_legacy_after_disable": _legacy_discover_view(after_mcp),
        }


def aggregate_rows(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    grouped: Dict[Tuple[str, str, str], List[Dict[str, Any]]] = {}
    for rec in records:
        grouped.setdefault((rec["method"], rec["scenario"], rec["session"]), []).append(rec)
    rows = []
    for (method, scenario, session), items in grouped.items():
        compact = [x["compact_json_bytes"] for x in items]
        transport = [x["transport_bytes"] for x in items if isinstance(x["transport_bytes"], int)]
        elapsed = sorted(x["elapsed_ms"] for x in items)
        rows.append({
            "method": method, "scenario": scenario, "session": session,
            "runs": len(items), "ok": sum(1 for x in items if x["ok"]),
            "retries": sum(x["retries"] for x in items),
            "manual_corrections": sum(x["manual_corrections"] for x in items),
            "tool_calls": sum(x["tool_calls"] for x in items),
            "compact_bytes": compact,
            "transport_bytes": transport or "未测",
            "elapsed_ms_median": elapsed[len(elapsed) // 2],
            "host_input_tokens": TOOL_HOST_TOKENS,
            "host_output_tokens": TOOL_HOST_TOKENS,
        })
    return rows


def render_markdown(records: List[Dict[str, Any]], snapshot: Dict[str, Any]) -> str:
    rows = aggregate_rows(records)
    method_names = {"fixed_replay": "固定声明回放（进程内）", "independent_mcp": "独立 MCP 客户端（Streamable HTTP /mcp）"}
    out: List[str] = []
    out.append("# R3 A0 基线与成本度量记录")
    out.append("")
    out.append("重建夹具与复跑：`PYTHONPATH=. python examples/r3/measure_a0.py`。全部为隔离临时工作空间中的合成数据，未复制真实实例、凭据或私人仓库信息。夹具时钟冻结在 2026-12-15 10:30（Asia/Shanghai）。")
    out.append("")
    out.append("## 基线夹具")
    out.append("")
    fx = snapshot["fixture"]["alpha"]
    out.append("- 工作空间甲：" + str(fx["tasks_total"]) + " 条任务（" + str(fx["tasks_open"]) + " 未完成、" + str(fx["tasks_completed"]) + " 已完成）；今日 " + str(fx["today_tokens"]) + " tokens，累计 " + str(fx["total_tokens"]) + "；" + str(fx["same_name_projects"]) + " 个同名项目「核心引擎」；" + str(fx["progress_records"]) + " 条进展。")
    out.append("- 工作空间乙：两个同类任务集合，隐藏项目不可被读者发现，停用 Usage 模块。")
    out.append("- 原始合成数据快照 SHA-256：`" + snapshot["raw_snapshot_sha256"] + "`")
    out.append("")
    out.append("## 三轮重放结果")
    out.append("")
    out.append("口径：紧凑业务 JSON 字节为工具返回业务对象的 UTF-8 紧凑序列化字节；传输字节为独立 MCP 客户端单次工具调用 HTTP 响应体字节（固定声明进程内回放无 HTTP 传输，记未测）；耗时只计单次场景工具调用，不含独立客户端初始化/预热发现；宿主输入、输出 Token 因无真实宿主模型记未测，留待 E1 真实宿主盲测。")
    out.append("")
    out.append("| 方式 | 场景 | 会话 | 成功/轮次 | 重试 | 人工修正 | 工具调用 | 紧凑业务 JSON 字节（每次） | 传输字节（每次） | 耗时中位数 ms | 宿主输入 / 输出 Token |")
    out.append("|---|---|---|---:|---:|---:|---:|---|---|---:|---|")
    for row in rows:
        label = method_names.get(row["method"], row["method"])
        compact = "/".join(str(x) for x in row["compact_bytes"])
        transport = "/".join(str(x) for x in row["transport_bytes"]) if isinstance(row["transport_bytes"], list) else row["transport_bytes"]
        out.append("| " + label + " | " + row["scenario"] + " | " + row["session"] + " | " + str(row["ok"]) + "/" + str(row["runs"]) + " | " + str(row["retries"]) + " | " + str(row["manual_corrections"]) + " | " + str(row["tool_calls"]) + " | " + compact + " | " + str(transport) + " | " + str(row["elapsed_ms_median"]) + " | " + row["host_input_tokens"] + " / " + row["host_output_tokens"] + " |")
    out.append("")
    out.append("说明：cold 为每次使用全新隔离工作空间与会话进程（独立客户端每轮重新启动服务、初始化和调用一次）；warm 为同一工作空间与同一会话连续执行三轮。`create` 在 warm 会话中会累计新增任务，但不改变返回结构。")
    out.append("")
    out.append("## R2 旧应用、总览引用与授权快照")
    out.append("")
    la = snapshot["legacy_r2_app"]
    ov = snapshot["overview_ref"]
    out.append("- 旧版应用：`" + str(la["app_id"]) + "`（" + str(la["label"]) + "），视图 " + str(la["views"]) + "，config_revision `" + str(la["config_revision"]) + "`，固定声明规范哈希 `" + str(la["app_json_sha256"]) + "`。")
    out.append("- 旧版总览引用：`" + str(ov["app_id"]) + "." + str(ov["view_id"]) + "` → status=" + str(ov["status"]) + "，value=" + str(ov["value"]) + "，unit=" + str(ov["unit"]) + "，time_window=" + str(ov["time_window"]) + "。")
    reader = snapshot["authorization"]["reader"]
    out.append("- 授权快照：reader 主体 `" + str(reader["principal_id"]) + "`，权限 " + str(reader["permissions"]) + "，资源 grants " + str(reader["resource_grants"]) + "。")
    out.append("")
    out.append("### 停用 Usage 前后的可见来源与返回")
    out.append("")
    out.append("| 通道 | 停用前 | 停用后 |")
    out.append("|---|---|---|")
    cb = snapshot["catalog_before_disable"]
    ca = snapshot["catalog_after_disable"]
    out.append("| Builder 目录（授权 reader） | 数量 " + str(cb["count"]) + "；" + str(cb["availability"]) + " | 数量 " + str(ca["count"]) + "；" + str(ca["availability"]) + " |")
    ub = snapshot["usage_read_before_disable"]
    ua = snapshot["usage_read_after_disable"]
    out.append("| MCP loomind_data(usage) | health=" + str(ub["health"]) + "，today=" + str(ub["today_status"]) + "/" + str(ub["today_reason"]) + "，value=" + str(ub["today_value"]) + "，" + str(ub["compact_json_bytes"]) + " B | health=" + str(ua["health"]) + "，today=" + str(ua["today_status"]) + "/" + str(ua["today_reason"]) + "，value=" + str(ua["today_value"]) + "，" + str(ua["compact_json_bytes"]) + " B |")
    sb = snapshot["legacy_sdk_before_disable"]
    sa = snapshot["legacy_sdk_after_disable"]
    out.append("| 旧版 Python SDK builder.discover() | 数据源 " + str(sb["dataset_ids"]) + "；组件 " + str(sb["component_count"]) + "；" + str(sb["compact_json_bytes"]) + " B | 数据源 " + str(sa["dataset_ids"]) + "；组件 " + str(sa["component_count"]) + "；" + str(sa["compact_json_bytes"]) + " B |")
    mb = snapshot["mcp_legacy_before_disable"]
    ma = snapshot["mcp_legacy_after_disable"]
    out.append("| MCP loomind_app(action=discover 旧无参) | 数据源 " + str(mb["dataset_ids"]) + "；组件 " + str(mb["component_count"]) + "；" + str(mb["compact_json_bytes"]) + " B | 数据源 " + str(ma["dataset_ids"]) + "；组件 " + str(ma["component_count"]) + "；" + str(ma["compact_json_bytes"]) + " B |")
    out.append("")
    out.append("## 未测范围")
    out.append("")
    out.append("- 宿主模型报告的输入/输出 Token 与真实外部宿主盲测未测（真实宿主盲测归 E1）；本次未启动任何模型。")
    out.append("- 固定声明回放与独立 MCP 客户端均为确定性程序回放，不等同真实宿主首轮成功率。")
    return "\n".join(out) + "\n"


def main() -> int:
    if "--serve" in sys.argv:
        idx = sys.argv.index("--serve")
        cfg_path = sys.argv[idx + 1]
        port = int(sys.argv[idx + 2])
        import uvicorn
        from loomind_bench.config import load_config
        from loomind_bench.web.server import create_app
        cfg = load_config(cfg_path)
        uvicorn.run(create_app(config=cfg), host="127.0.0.1", port=port, log_level="error")
        return 0
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--report", default="")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="loomind-a0-measure-") as tmp:
        base = Path(tmp)
        records = measure_fixed_replay(base / "fixed")
        records.extend(measure_independent_mcp(base / "mcp"))
        snapshot = collect_snapshot()
    output = json.dumps({"records": records, "snapshot": snapshot}, ensure_ascii=False, indent=2) if args.json else render_markdown(records, snapshot)
    if args.report:
        Path(args.report).write_text(output, encoding="utf-8")
    else:
        print(output, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
