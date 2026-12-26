"""Read-only workflow rehearsal. No run IDs, leases, approvals or database writes."""
from __future__ import annotations

from .r6_workflow import WorkflowError

STATES = {"running", "claimed", "unknown", "submitted", "verified", "accepted", "review", "conflict", "returned"}


def simulate(graph: dict, activity: list, updates: list) -> tuple[list, list]:
    ids = {t["id"] for t in graph["tasks"]}
    if not ids:
        raise WorkflowError("empty_graph", "至少需要一项任务")
    records = {}
    for batch in (activity, updates):
        if not isinstance(batch, list):
            raise WorkflowError("invalid_activity", "activity 必须是数组")
        seen = set()
        for item in batch:
            task = item.get("task") if isinstance(item, dict) else None
            if not isinstance(task, str) or task not in ids or task in seen:
                raise WorkflowError("invalid_activity", f"执行记录缺少有效任务或重复登记 · {task}")
            seen.add(task)
            record = {**(records.get(task, {}) if "state" not in item else {}), **item}
            state = record.get("state")
            if not isinstance(state, str) or state not in STATES:
                raise WorkflowError("invalid_activity", f"{task} 的模拟状态无效")
            for key in ("by", "action"):
                if not isinstance(record.get(key, ""), str):
                    raise WorkflowError("invalid_activity", f"{task} 的 {key} 必须是文本")
            if record.get("kind", "agent") not in ("agent", "human"):
                raise WorkflowError("invalid_activity", f"{task} 的执行者类型无效")
            minutes = record.get("minutes", 0)
            if type(minutes) is not int or not 0 <= minutes <= 10**7:
                raise WorkflowError("invalid_activity", f"{task} 的 minutes 必须是非负整数")
            if state == "running" and not all(record.get(k, "").strip() for k in ("by", "action")):
                raise WorkflowError("invalid_activity", f"{task} 执行中需要 by 和 action")
            outputs = record.get("outputs", [])
            if not isinstance(outputs, list) or not all(isinstance(o, str) for o in outputs):
                raise WorkflowError("invalid_activity", f"{task} 的 outputs 需要名称列表")
            records[task] = record

    gates = []
    for edge in graph["edges"]:
        source = records.get(edge["from"], {})
        state = source.get("state")
        required = edge["requires"]
        passed = state == required or required == "submitted" and state in ("verified", "accepted")
        # A human acceptance alone is not a verification result.
        if required == "verified" and state == "accepted":
            passed = source.get("verified") is True
        missing = [o for o in edge["outputs"] if o not in source.get("outputs", [])]
        met = passed and not missing
        if not met and records.get(edge["to"], {}).get("state") in ("running", "submitted", "verified", "accepted"):
            raise WorkflowError("unmet_dependency", f"{edge['to']} 尚未满足前置 {edge['from']}，不能模拟为已开工")
        gates.append({**edge, "met": met, "missing": missing})
    return list(records.values()), gates
