"""Isolated synthetic R6 workspace fixture: InkFrame + CanvasKit S07 + TempoNote P08."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict

from loomind_bench.config import AgentCredential, AuthConfig, SiteConfig, UserCredential
from loomind_bench.core.db import LoomindDB
from loomind_bench.core.identity import Principal
from loomind_bench.core.r5_store import R5Store
from loomind_bench.core.r6_collab import R6Service

TOKENS = {
    "workspace": "r6-workspace-token",
    "owner": "r6-owner-token",
    "agent_a": "r6-agent-a-token",
    "agent_b": "r6-agent-b-token",
    "agent_restricted": "r6-agent-restricted-token",
    "viewer": "r6-viewer-token",
}

DUAL_DISPLAY_MERMAID = """flowchart LR
  F01["重构蓝牙发送服务"]
  F02["接入新版发送接口"]
  F03["实现双屏裁切预览"]
  F04["修复重复发送"]
  V01["真机双屏验证"]
  D01["交付演示包"]
  F01 --> F02
  F02 --> V01
  F03 --> V01
  V01 --> D01
  F04 --> D01"""

# Synthetic design for the isolated browser and MCP demos only.
DUAL_DISPLAY_ARCHITECTURE = {
    "components": [
        {"id": "Editor", "title": "双屏预览", "layer": "交互层", "description": "确定横竖屏的裁切与留白区域，输出预览图。", "tasks": ["F03"]},
        {"id": "App", "title": "Android 投屏", "layer": "交互层", "description": "选择目标屏幕，提交图片并展示回执。", "tasks": ["F02"]},
        {"id": "BLE", "title": "蓝牙发送服务", "layer": "传输层", "description": "维护发送队列、断连重试与回执去重。", "tasks": ["F01", "F04"]},
        {"id": "Screen", "title": "双屏设备", "layer": "设备层", "description": "接收帧数据并刷新墨水屏，返回显示状态。", "tasks": ["V01", "D01"]},
    ],
    "links": [
        {"from": "Editor", "to": "App", "label": "提供裁切后的图像"},
        {"from": "App", "to": "BLE", "label": "提交发送请求"},
        {"from": "BLE", "to": "Screen", "label": "发送图像帧"},
        {"from": "Screen", "to": "BLE", "label": "返回刷新回执"},
    ],
    "features": [
        {"id": "display", "title": "双屏投送", "requirements": [
            {"id": "R1", "text": "两种屏幕均可预览原图的完整构图。", "tasks": ["F03", "V01"]},
            {"id": "R2", "text": "投送接口返回状态，断连重试不会重复发送。", "tasks": ["F01", "F02", "F04"]},
            {"id": "R3", "text": "保留同一构建的双屏实拍和演示包。", "tasks": ["V01", "D01"]},
        ]},
    ],
}


DUAL_DISPLAY_GRAPH: Dict[str, Any] = {
    "schema_version": 1,
    "title": "双屏适配与真机交付",
    "timezone": "Asia/Shanghai",
    "tasks": [
        {
            "id": "F01", "title": "重构蓝牙发送服务",
            "writes": ["repo:ink-frame/BLE/send.ts"],
            "due": "2026-12-23T15:00:00+08:00",
            "outputs": ["api", "retry_report"],
            "acceptance": "断连重试不重复发送，附接口说明与回归证据",
        },
        {
            "id": "F02", "title": "接入新版发送接口",
            "writes": ["repo:ink-frame/Android/sender/"],
            "due": "2026-12-23T16:30:00+08:00",
            "outputs": ["android_build"],
            "acceptance": "新版回执验证通过，提交构建和日志",
        },
        {
            "id": "F03", "title": "实现双屏裁切预览",
            "writes": ["repo:ink-frame/editor/preview/"],
            "inputs": [{"project": "canvas-kit", "artifact_id": "S07-crop", "version": "1.2", "relation_id": "reuse-03"}],
            "due": "2026-12-23T17:00:00+08:00",
            "outputs": ["preview"],
            "acceptance": "附八张样图的边界对照并由本人确认",
        },
        {
            "id": "F04", "title": "修复重复发送",
            "source_ref": {"instruction_id": "fix-04", "revision": 1},
            "writes": ["repo:ink-frame/BLE/send.ts"],
            "due": "2026-12-23T16:00:00+08:00",
            "outputs": ["repro_report"],
            "acceptance": "用原始样本复现并记录结果，未解决则阻塞交付",
        },
        {
            "id": "V01", "title": "真机双屏验证",
            "writes": ["device:lab/display-pair"],
            "due": "2026-12-24T15:00:00+08:00",
            "outputs": ["photos", "device_report"],
            "acceptance": "两块实屏照片对应同一构建，本人验收",
        },
        {
            "id": "D01", "title": "交付演示包",
            "writes": ["release:ink-frame/demo"],
            "due": "2026-12-24T18:00:00+08:00",
            "outputs": ["demo_bundle"],
            "acceptance": "交付包、版本和真机证据可打开，由本人签收",
        },
    ],
    "edges": [
        {"from": "F01", "to": "F02", "requires": "verified", "outputs": ["api", "retry_report"]},
        {"from": "F02", "to": "V01", "requires": "verified", "outputs": ["android_build"]},
        {"from": "F03", "to": "V01", "requires": "accepted", "outputs": ["preview"]},
        {"from": "V01", "to": "D01", "requires": "accepted", "outputs": ["photos", "device_report"]},
        {"from": "F04", "to": "D01", "requires": "verified", "outputs": ["repro_report"]},
    ],
}


def build_r6_workspace(root: Path, *, with_auth: bool = False):
    root.mkdir(parents=True, exist_ok=True)
    db_path = root / "r6.db"
    cfg_path = root / "site.json"
    auth = AuthConfig(enabled=False)
    if with_auth:
        auth = AuthConfig(
            enabled=True,
            user_token=TOKENS["workspace"],
            users={
                "owner": UserCredential(token=TOKENS["owner"], role="write", display_name="林溪"),
                "viewer": UserCredential(token=TOKENS["viewer"], role="read", display_name="访客"),
            },
            agents={
                "codex-a": AgentCredential(token=TOKENS["agent_a"], role="write", resources=("*",)),
                "codex-b": AgentCredential(token=TOKENS["agent_b"], role="write", resources=("*",)),
                "scoped-pt": AgentCredential(token=TOKENS["agent_restricted"], role="write", resources=("project:ink-frame",)),
            },
        )
    cfg = SiteConfig(
        site_title="Loomind R6 Test",
        db_path=str(db_path),
        config_file=str(cfg_path),
        auth=auth,
    )
    db = LoomindDB(db_path, cfg)
    r5 = R5Store(db, root)
    r6 = R6Service(db, root, r5_store=r5)

    for slug, name, visibility, what, domain in (
        ("ink-frame", "InkFrame", "public", "双屏彩色墨水屏投屏器", "嵌入式 / Android"),
        ("canvas-kit", "CanvasKit", "public", "图像创作、双屏裁切预览组件与色板转换工具", "图像处理 / 工具"),
        ("tempo-note", "TempoNote", "public", "Android 节拍练习应用", "效率工具 / Android"),
        ("secret-lab", "内部实验室", "private", "未公开的双屏裁切实验方案", "内部研发"),
    ):
        with db._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO projects(slug, name, visibility, what, domain, status, doing, next, brief, updated_at, revision) "
                "VALUES(?,?,?,?,?, '进行', '原始进度', '原始下一步', '原始简报', '2026-12-25T00:00:00+08:00', 1)",
                (slug, name, visibility, what, domain),
            )

    owner = Principal("human:owner", "human", frozenset({"read", "write", "admin"}), frozenset({"*"}), "cookie", "林溪")
    r6.register_artifact(
        "canvas-kit", owner, artifact_id="S07-crop", label="裁切组件 v1.2",
        kind="git", version="1.2", git_repo="canvas-kit", git_commit="abc1234",
        note="双屏裁切边界计算 SDK 与 8 张样图",
    )
    r6.register_capability(
        "canvas-kit", owner, capability_id="cap-crop", name="双屏裁切预览组件",
        summary="提供横屏与竖屏安全区域边界计算和预览组件，支持双屏裁切对照",
        tags=["双屏", "裁切", "预览", "pixel", "crop"],
        artifact_id="S07-crop", artifact_version="1.2",
        scope="SDK 边界计算", limitations="不包含真机墨水屏色差和留白实屏验证",
        verification="使用同一组 8 张样图在横屏和竖屏真机对照验证",
    )
    r6.register_artifact(
        "secret-lab", owner, artifact_id="SEC-crop", label="内部双屏裁切草稿",
        kind="git", version="0.1", git_repo="secret-lab", git_commit="def5678",
    )
    r6.register_capability(
        "secret-lab", owner, capability_id="cap-sec-crop", name="双屏裁切内部原型",
        summary="未公开的双屏裁切实验原型",
        tags=["双屏", "裁切", "预览"],
        artifact_id="SEC-crop", artifact_version="0.1",
        scope="内部实验", limitations="未授权", verification="待定",
    )
    return cfg, db, r5, r6, owner
