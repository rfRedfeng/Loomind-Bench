"""Extractable messages keyed by stable domain/diagnostic codes."""
from __future__ import annotations


def N_(message):
    return message


PROJECT_LABELS = {"active": N_("Active"), "wrapping_up": N_("Wrapping up"),
                  "deadline_driven": N_("Deadline driven"), "maintained": N_("Maintained"), "paused": N_("Paused")}
STAGE_LABELS = {"idea": N_("Idea"), "developing": N_("Developing"), "proposal": N_("Proposal"),
                "drafted": N_("Drafted"), "untriaged": N_("Untriaged")}
ERROR_MESSAGES = {
    "validation.required": N_("%(field)s is required."),
    "validation.max_length": N_("%(field)s must be at most %(max)d characters (received %(actual)d)."),
    "validation.banned_phrase": N_("%(field)s contains a disallowed phrase: %(phrase)s."),
    "validation.timestamp": N_("%(field)s must not contain HH:MM timestamps."),
    "validation.enum": N_("%(field)s has an unknown value."),
    "validation.stage_conflict": N_("stage and stage_code must identify the same stage."),
    "validation.invalid": N_("Invalid value for %(field)s."),
}
OPERATION_MESSAGES = {
    "not_found": N_("Project %(slug)s was not found."),
    "subproject": N_("Claim the parent project %(parent)s instead."),
    "paused": N_("Project %(slug)s is paused."),
    "unknown_status": N_("Project %(slug)s has an unknown status and cannot be claimed."),
    "not_claimable": N_("Project %(slug)s is not available to agents."),
    "blocked": N_("Project %(slug)s is blocked by an open decision."),
    "already_claimed": N_("Project %(slug)s is already claimed by %(claimed_by)s."),
    "held_by_other": N_("Only the claim owner can release this project."),
    "not_owner": N_("Only the claim owner can release this project."),
    "not_claimed": N_("Project %(slug)s has no active claim."),
}
HEALTH_MESSAGES = {
    "collector.imported": N_("Imported snapshot only; no protocol report has been received."),
    "collector.empty": N_("No collection report has been received."),
    "collector.report_timeout": N_("No new report within the configured timeout."),
    "collector.failed": N_("Collection failed."),
    "collector.partial": N_("Some collection inputs failed."),
    "collector.heartbeat_only": N_("Heartbeat received; no usable snapshot yet."),
    "collector.no_data_time": N_("No data timestamp; freshness cannot be verified."),
    "collector.stale": N_("The data timestamp exceeds the freshness threshold."),
    "collector.ok": N_("Collection succeeded and the data is fresh."),
    "source.manual": N_("Manually maintained; no automatic collection."),
    "source.planned": N_("Registered but not connected yet."),
    "source.unbound": N_("No collector is bound to this source."),
    "source.empty": N_("No independent result has been reported for this source."),
}


def validation_response(details, ctx):
    messages = [ctx.t(ERROR_MESSAGES.get(item["code"], ERROR_MESSAGES["validation.invalid"]),
                      **{**item.get("params", {}), "field": item.get("field", "input")}) for item in details]
    return {"ok": False, "reason": "validation_failed", "errors": messages, "error_details": details}


def operation_response(result, ctx):
    if not result.get("ok") and result.get("reason") in OPERATION_MESSAGES:
        result = dict(result)
        result["message_code"] = "operation." + result["reason"]
        result["message"] = ctx.t(OPERATION_MESSAGES[result["reason"]], **{key: value for key, value in result.items() if key != "message"})
    return result

EVENT_MESSAGES = {
    "event.internal_commit": N_("Internal project commit (details withheld)"),
    "event.claim": N_("Claimed: %(action)s"),
    "event.release": N_("Claim returned"),
    "event.force_release": N_("Claim released by an administrator"),
    "event.completed": N_("Completed and returned"),
    "event.idea": N_("Idea recorded: %(title)s"),
    "event.decision": N_("Decision opened: %(question)s"),
}


def present_result(value, ctx):
    """Render app-owned structured messages; never translate arbitrary content strings."""
    if isinstance(value, list):
        return [present_result(item, ctx) for item in value]
    if not isinstance(value, dict):
        return value
    result = {key: present_result(item, ctx) for key, item in value.items()}
    code = result.get("message_code")
    if code in EVENT_MESSAGES and ("actor" in result or result.get("source") == "event") and ("what" in result or "summary" in result):
        message = ctx.t(EVENT_MESSAGES[code], **result.get("message_params", {}))
        if "what" in result:
            result["what"] = message
        if "summary" in result:
            result["summary"] = message
    if result.get("why") == "待拍板":
        result["why_code"] = "decision.open"
        result["why"] = ctx.t("Awaiting decision")
    return result
