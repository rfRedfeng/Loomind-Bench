"""Small domain handlers used by the shared OperationService dispatcher."""
from __future__ import annotations

from typing import Any

from loomind_bench.core.operations import OperationFailure, _error
from loomind_bench.core.validator import StyleValidationError


def execute(service, resource_id: str, operation: str, request: dict[str, Any], principal,
            source: str, actor_label: str) -> dict[str, Any]:
    try:
        if resource_id == "projects":
            from loomind_bench.core.business_ops import projects
            handler = projects
        elif resource_id == "claims":
            from loomind_bench.core.business_ops import claims
            handler = claims
        elif resource_id == "ideas":
            from loomind_bench.core.business_ops import ideas
            handler = ideas
        elif resource_id == "decisions":
            from loomind_bench.core.business_ops import decisions
            handler = decisions
        elif resource_id == "schedules":
            from loomind_bench.core.business_ops import schedules
            handler = schedules
        elif resource_id == "actions":
            from loomind_bench.core.business_ops import actions
            handler = actions
        elif resource_id == "associations":
            from loomind_bench.core.business_ops import associations
            handler = associations
        elif resource_id == "annotations":
            # ``from __future__ import annotations`` binds the module global
            # ``annotations`` to a _Feature; import the submodule explicitly.
            import importlib
            handler = importlib.import_module("loomind_bench.core.business_ops.annotations")
        else:
            return _error("resource_not_found", 404, resource=resource_id)
        return handler.execute(service, operation, request, principal, source, actor_label)
    except OperationFailure as exc:
        return _error(exc.reason, exc.status, **exc.details)
    except StyleValidationError as exc:
        return _error("validation_failed", 422, errors=exc.error_details)
