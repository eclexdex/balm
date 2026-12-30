"""Server-owned alpha rollout status; not hardware/model telemetry.

Only explicit dev/test settings permit legacy deterministic tools. Unknown or
unbound settings fail closed. Catalog presence never means a DNA model serves.
"""
from balm.core.web import ApiError


def require_available(settings) -> None:
    """Pure producer guard, shared by the pre-body adapter and direct entries."""
    if getattr(settings, "env", None) not in ("dev", "test"):
        raise ApiError("feature_unavailable", 503, "feature_unavailable: Genomics AI workflows are coming soon; new genomic processing is unavailable for alpha.")


def capability(settings) -> dict:
    return {
        "status": "coming_soon",
        "available": False,
        "legacy_tools_enabled": getattr(settings, "env", None) in ("dev", "test"),
        "badge": "Coming soon",
        "title": "Genomics AI workflows",
        "description": "Genomics AI workflows are coming soon. New genomic processing is unavailable for alpha.",
        "rows": [
            {"label": "MinION integration", "value": "Not commissioned"},
            {"label": "DNA models", "value": "Cataloged, not serving"},
            {"label": "Dedicated GPU serving", "value": "Pending"},
        ],
        "source": "User-authored rollout status; not live telemetry or an ETA.",
        "report_custody": {
            "href": "/app/records",
            "label": "Open Records",
            "description": "Existing reports can be stored in Records. Report custody is separate from future sequencing or DNA-model analysis.",
        },
    }
