"""Stable request principals and the current legacy credential mapping."""
from __future__ import annotations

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
        return permission in self.permissions and (
            "*" in self.resource_grants or resource in self.resource_grants
        )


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


def principal_for_collector(plugin_id: str) -> Principal:
    """Create an identity limited to one registered collector snapshot."""
    return Principal(
        "collector:" + plugin_id, "collector", frozenset({"collector.report"}),
        frozenset({"collector_snapshots:" + plugin_id}), "collector", plugin_id,
    )
