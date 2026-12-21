"""Support helpers for R3 E1 real-host acceptance: isolated workspace, server, DSH session."""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from loomind_bench.config import AgentCredential
from tests.r2_fixtures import WorkspaceEnv
from tests.r3_fixtures import build_r3_workspace_alpha

TZ = ZoneInfo("Asia/Shanghai")


def now_local() -> datetime:
    return datetime.now(TZ)


def metric_entry(value: int, date_str: str, *, timezone: str = "Asia/Shanghai", branch: str = "main") -> Dict[str, Any]:
    return {
        "status": "ready", "reason": "ok", "value": value, "unit": "commits",
        "time_window": "today", "timezone": timezone, "date": date_str,
        "branch": branch, "commit_time": "committer", "reachable_scope": "branch",
    }


def build_e1_workspace(
    root: Path,
    *,
    agent_token: str,
    agent_grants: Optional[List[str]] = None,
    variant: str = "alpha",
    now: Optional[datetime] = None,
) -> Tuple[WorkspaceEnv, Dict[str, Any]]:
    """Build an isolated R3 alpha workspace with current-day usage + two Git repos.

    variant="beta" builds two similarly named task sources for disambiguation tests.
    """
    now = now or now_local()
    date_str = now.date().isoformat()
    prev_date = (now.date() - timedelta(days=1)).isoformat()
    now_iso = now.isoformat(timespec="seconds")
    now_ts = now.timestamp()
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    env = build_r3_workspace_alpha(root, publish_legacy_r2=True)
    env.cfg.display_time_zone = "Asia/Shanghai"
    env.cfg.semantic_search.enabled = False
    env.cfg.modules["usage"] = True

    # Refresh usage snapshot for the current day so today's metric is live.
    plugin_id = env.cfg.usage_plugin_id
    env.db.register_plugin(plugin_id, {
        "name": "Local Usage",
        "sources": [{"id": "usage-demo", "name": "本地合成用量", "scope": "仅用于验收"}],
    }, now_ts=now_ts)
    env.db.ingest_plugin(plugin_id, {
        "generated": now_iso,
        "timezone": "Asia/Shanghai",
        "pc_status": "ok",
        "brief": "验收合成用量快照",
        "totals": {"tokens": 2000, "input": 1600, "output": 400, "cost": 0.20},
        "sources": [{"key": "usage-demo", "name": "本地合成用量", "tokens": 2000, "input": 1600, "output": 400, "cost": 0.20}],
        "days": {
            prev_date: {"total": 800, "byd": {"usage-demo": 800}},
            date_str: {"total": 1200, "byd": {"usage-demo": 1200}},
        },
        "day_cost": {prev_date: 0.08, date_str: 0.12},
    }, status="ok", now_ts=now_ts, report_id="e1-usage-current",
       collected_at=now_iso, data_at=now_iso,
       source_results=[{"source_id": "usage-demo", "status": "ok", "count": 1}])

    # Two Git repositories: project-a (项目甲) has 7 today commits, project-b has 3.
    env.db.register_plugin("git-tracker", {
        "name": "Git Tracker",
        "heartbeat_timeout_seconds": 3600,
        "stale_after_seconds": 86400,
        "sources": [{"id": "git-tracker", "name": "git-tracker snapshot", "scope": "本地隔离仓库"}],
    }, now_ts=now_ts)
    env.db.ingest_plugin("git-tracker", {
        "generated_at": now_iso,
        "timezone": "Asia/Shanghai",
        "projects": {
            "project-a": {"is_repo": True, "branch": "main", "commits_today": metric_entry(7, date_str)},
            "project-b": {"is_repo": True, "branch": "main", "commits_today": metric_entry(3, date_str)},
        },
    }, status="ok", report_id="e1-git-current", collected_at=now_iso, data_at=now_iso, now_ts=now_ts,
       source_results=[{"source_id": "git-tracker", "status": "ok", "count": 2}])

    # A non-granted dataset used by authorization boundary checks.
    if variant == "alpha":
        ds_store = env.builder._dataset_store()
        if not (env.builder.datasets_dir / "private_notes" / "schema.json").is_file():
            ds_store.create_dataset({
                "id": "private_notes", "label": "管理员私有备注", "version": 1,
                "fields": [{"id": "title", "type": "text", "role": "title", "label": "标题", "required": True}],
            })
            ds_store.create("private_notes", {"title": "仅管理员可见的敏感内容"},
                            principal_id="seed", request_id="e1-private-1")

    grantees = agent_grants or [
        "dataset.daily_tasks", "dataset.projects_ref", "dataset.progress_log",
        "usage", "git.project-a", "git.project-b", "page:*",
    ]
    env.cfg.auth.agents.clear()
    env.cfg.auth.agents["e1_agent"] = AgentCredential(token=agent_token, role="write", resources=grantees)
    return env, {"date": date_str, "now_iso": now_iso, "agent_token": agent_token}


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def write_site(env: WorkspaceEnv, port: int) -> Path:
    cfg = env.cfg
    agents = {
        name: {"token": cred.token, "role": cred.role, "resources": list(cred.resources)}
        for name, cred in cfg.auth.agents.items()
    }
    doc = {
        "site_title": "Loomind R3 E1 Acceptance",
        "site_subtitle": "Synthetic isolated workspace",
        "owner": "Local Tester",
        "base_url": "http://127.0.0.1:" + str(port),
        "host": "127.0.0.1",
        "port": port,
        "db_path": str(cfg.resolved_db_path()),
        "display_time_zone": cfg.display_time_zone,
        "agent_locale": cfg.agent_locale,
        "modules": dict(cfg.modules),
        "semantic_search": {"enabled": False},
        "usage_plugin_id": cfg.usage_plugin_id,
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
    path = env.root / "site.json"
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.chmod(path, 0o600)
    return path


def start_server(site_path: Path, port: int, log_path: Path) -> subprocess.Popen:
    env = os.environ.copy()
    existing_path = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = str(ROOT) + (os.pathsep + existing_path if existing_path else "")
    log = open(log_path, "ab")
    proc = subprocess.Popen([
        sys.executable, "-m", "loomind_bench", "serve",
        "--config", str(site_path), "--host", "127.0.0.1", "--port", str(port),
    ], cwd=str(ROOT), stdout=log, stderr=subprocess.STDOUT, env=env)
    deadline = time.time() + 30
    while time.time() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"server exited early; see {log_path}")
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=1) as resp:
                if resp.status == 200:
                    return proc
        except Exception:
            time.sleep(0.1)
    proc.terminate()
    raise TimeoutError("server did not become healthy")


def stop_server(proc: Optional[subprocess.Popen]) -> None:
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)


def http_json(base: str, method: str, path: str, *, token: Optional[str] = None, body: Any = None) -> Tuple[int, Any]:
    headers = {"Accept": "application/json", "Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    if method != "GET":
        headers["X-Loomind-CSRF"] = "1"
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(base + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8")
        try:
            payload = json.loads(raw)
        except Exception:
            payload = {"raw": raw}
        return exc.code, payload


def copy_agent_workspace(run_dir: Path) -> Path:
    ws = run_dir / "agent-workspace"
    if ws.exists():
        shutil.rmtree(ws)
    ws.mkdir(parents=True)
    shutil.copytree(ROOT / "skills", ws / "skills")
    doc_target = ws / "docs" / "architecture-2026-12-09"
    doc_target.mkdir(parents=True, exist_ok=True)
    shutil.copy2(ROOT / "docs" / "architecture-2026-12-09" / "README.md", doc_target / "README.md")
    shutil.copy2(ROOT / "docs" / "page-system.md", ws / "docs" / "page-system.md")
    return ws


def dsh_env(dsh_home: Path, *, cwd: Path, extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    fake_home = dsh_home.parent / "home"
    fake_home.mkdir(parents=True, exist_ok=True)
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "LANG": os.environ.get("LANG", "C.UTF-8"),
        "LC_ALL": os.environ.get("LC_ALL", "C.UTF-8"),
        "TERM": "dumb",
        "HOME": str(fake_home),
        "DSH_HOME": str(dsh_home),
    }
    env["DSH_HOME"] = str(dsh_home)
    cred_path = Path.home() / ".dsh" / ".credentials.yaml"
    if cred_path.is_file():
        try:
            import yaml
            refs = (yaml.safe_load(cred_path.read_text(encoding="utf-8")) or {}).get("refs") or {}
            for key in ("DEEPSEEK_API_KEY", "OPENCODE_GO_API_KEY"):
                if refs.get(key):
                    env.setdefault(key, str(refs[key]))
        except Exception:
            pass
    if extra:
        env.update(extra)
    return env


def prepare_dsh_home(dsh_home: Path, *, agent_workspace: Path, port: int, agent_token: str) -> Path:
    dsh_home.mkdir(parents=True, exist_ok=True)
    env = dsh_env(dsh_home, cwd=agent_workspace)
    subprocess.run(["dsh", "headless", "--help"], env=env, cwd=str(agent_workspace),
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60, check=False)
    patch = [
        {"id": "skill-filesystem", "config": {
            "includeDefaultRoots": False,
            "customSkillDirs": [str(agent_workspace / "skills")],
        }},
        *[{"id": tool_id, "disabled": True} for tool_id in (
            "tool-bash", "tool-pwsh", "tool-fs-search", "tool-web", "tool-jobs",
            "tool-subagent", "tool-subagent-fork", "tool-subagent-control",
            "tool-agent-team", "tool-workflow", "tool-plugin-manager",
        )],
        {"insert": [{
            "id": "mcp-loomindbench",
            "name": "@deepseek-ai/dsh-mcp-client",
            "config": {
                "serverName": "loomindbench",
                "transport": "streamable-http",
                "url": f"http://127.0.0.1:{port}/mcp",
                "headers": {"Authorization": "Bearer " + agent_token},
                "startupTimeoutMs": 20000,
            },
        }]},
    ]
    try:
        import yaml
        text = yaml.safe_dump(patch, allow_unicode=True, sort_keys=False)
    except Exception as exc:
        raise RuntimeError("PyYAML is required for DSH profile configuration") from exc
    patch_path = dsh_home / "profiles" / "headless" / "cordis.patch.yml"
    patch_path.parent.mkdir(parents=True, exist_ok=True)
    patch_path.write_text(text, encoding="utf-8")
    os.chmod(patch_path, 0o600)
    return patch_path


def run_dsh_turn(
    *,
    dsh_home: Path,
    agent_workspace: Path,
    prompt: str,
    session_id: Optional[str] = None,
    timeout: int = 300,
    events_path: Optional[Path] = None,
    stderr_path: Optional[Path] = None,
) -> Dict[str, Any]:
    cmd = ["dsh", "headless", "--json"]
    if session_id:
        cmd += ["--session-id", session_id]
    cmd.append(prompt)
    env = dsh_env(dsh_home, cwd=agent_workspace)
    t0 = time.time()
    if events_path is None:
        events_path = dsh_home / "headless-events.jsonl"
    if stderr_path is None:
        stderr_path = dsh_home / "headless-stderr.log"
    events_path.parent.mkdir(parents=True, exist_ok=True)
    timed_out = False
    with open(events_path, "w", encoding="utf-8") as out_f, open(stderr_path, "w", encoding="utf-8") as err_f:
        proc = subprocess.Popen(cmd, cwd=str(agent_workspace), env=env, stdout=out_f, stderr=err_f, text=True)
        try:
            returncode = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            proc.kill()
            returncode = proc.wait()
    elapsed_ms = round((time.time() - t0) * 1000, 2)
    stdout_text = events_path.read_text(encoding="utf-8", errors="replace")
    stderr_text = stderr_path.read_text(encoding="utf-8", errors="replace")
    events: List[Dict[str, Any]] = []
    parse_errors = 0
    for line in stdout_text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            parse_errors += 1
    session = next((e.get("sessionId") for e in events if e.get("type") == "session"), None)
    finals = [e for e in events if e.get("type") == "final"]
    final = finals[-1] if finals else {}
    usage = {"inputTokens": 0, "outputTokens": 0, "cacheReadTokens": 0, "cacheWriteTokens": 0, "totalTokens": 0}
    steps = 0
    for e in events:
        if e.get("type") == "status" and e.get("phase") == "step_start":
            steps += 1
        u = e.get("usage") if isinstance(e.get("usage"), dict) else None
        if u:
            for key in usage:
                usage[key] += int(u.get(key) or 0)
    return {
        "returncode": returncode,
        "timed_out": timed_out,
        "elapsed_ms": elapsed_ms,
        "session_id": session or session_id,
        "final_text": final.get("text") or "",
        "final_reason": final.get("reason"),
        "steps": steps,
        "usage": usage,
        "events": events,
        "stdout_bytes": len(stdout_text.encode("utf-8")),
        "stderr": stderr_text[-4000:],
        "parse_errors": parse_errors,
    }
