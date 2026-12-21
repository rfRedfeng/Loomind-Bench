"""Stable request principals and the current legacy credential mapping."""
from __future__ import annotations

import hmac
from dataclasses import dataclass
from typing import FrozenSet


@dataclass(frozen=True)
class Principal:
    principal_id: str
    kind: str
    permissions: FrozenSet[str]
    resource_grants: FrozenSet[str]
    source: str
    actor_label: str = ""

    def allows(self, permission: str, resource: str) -> bool:
        if permission not in self.permissions:
            return False
        if "*" in self.resource_grants or resource in self.resource_grants:
            return True
        # Scoped namespace grant, e.g. "page:*" for delegated page builders.
        for grant in self.resource_grants:
            if grant.endswith(":*") and resource.startswith(grant[:-1]):
                return True
        return False


def principal_for_role(role: str | None, source: str, actor_label: str = "") -> Principal | None:
    """Map current browser and AI credentials to explicit stable principals.

    The shared legacy AI tokens deliberately map to shared principals. A caller
    supplied actor label is display metadata and never affects permissions.
    """
    if not role:
        return None
    label = (actor_label or "").strip()[:120]
    if source == "open":
        return Principal(
            "service:open", "service", frozenset({"read", "write", "admin"}),
            frozenset({"*"}), source, label or "local-service",
        )
    if source == "cookie":
        return Principal(
            "human:workspace", "human", frozenset({"read", "write", "admin"}),
            frozenset({"*"}), source, label or "workspace-user",
        )
    if role == "read":
        return Principal(
            "legacy:reader", "agent", frozenset({"read"}), frozenset({"*"}),
            source, label or "legacy-reader",
        )
    return Principal(
        "legacy:writer", "agent", frozenset({"read", "write"}), frozenset({"*"}),
        source, label or "legacy-writer",
    )


def principal_for_collector(plugin_id: str) -> Principal:
    """Create an identity limited to one registered collector snapshot."""
    return Principal(
        "collector:" + plugin_id, "collector", frozenset({"collector.report"}),
        frozenset({"collector_snapshots:" + plugin_id}), "collector", plugin_id,
    )


def principal_for_token(token: str, config, source: str = "bearer", actor_label: str = "") -> Principal | None:
    """Resolve credentials on every request; caller labels never change identity/grants."""
    if not config.auth.enabled:
        return principal_for_role("write", "open", actor_label)
    candidate = (token or "").strip().encode()
    if not candidate:
        return None
    for agent_id, credential in config.auth.agents.items():
        if hmac.compare_digest(candidate, credential.token.encode()):
            return Principal("agent:" + agent_id, "agent",
                             frozenset({"read", "write"} if credential.role == "write" else {credential.role}),
                             frozenset(credential.resources), source, (actor_label or agent_id)[:120])
    for role, secret in (("write", config.auth.write_token), ("read", config.auth.read_token)):
        if secret and hmac.compare_digest(candidate, secret.encode()):
            return principal_for_role(role, source, actor_label)
    return None


def can_confirm(principal: Principal) -> bool:
    return (principal.kind in {"human", "service"} and "admin" in principal.permissions
            or principal.allows("confirm", "decisions"))
