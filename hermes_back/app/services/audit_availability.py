"""Single rule deciding whether the audit of an execution can be consulted."""
from typing import Any
def audit_available(execution: dict[str, Any]) -> bool:
    """True when a complete audit publication is referenced and the audit was not suppressed."""
    metrics = execution.get("transform_metrics")
    if not isinstance(metrics, dict) or metrics.get("audit_suppressed"):
        return False
    publication = metrics.get("audit_publication")
    return isinstance(publication, dict) and publication.get("audit_statut") == "complet"
