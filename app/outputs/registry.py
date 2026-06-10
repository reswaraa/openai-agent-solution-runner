"""Registry mapping output_type strings in solution.yaml to Pydantic models.

The builder uses this to resolve `output.type: IncidentResolutionOutput` (and
subagent `output_type` fields) without importing domain modules directly.
"""

from __future__ import annotations

from pydantic import BaseModel

from app.outputs.incident_outputs import (
    ActionRiskReviewOutput,
    HistoricalCaseResearchOutput,
    IncidentResolutionOutput,
    PolicyCheckOutput,
)

OUTPUT_SCHEMA_REGISTRY: dict[str, type[BaseModel]] = {
    "IncidentResolutionOutput": IncidentResolutionOutput,
    "PolicyCheckOutput": PolicyCheckOutput,
    "HistoricalCaseResearchOutput": HistoricalCaseResearchOutput,
    "ActionRiskReviewOutput": ActionRiskReviewOutput,
}


def get_output_schema(name: str) -> type[BaseModel]:
    try:
        return OUTPUT_SCHEMA_REGISTRY[name]
    except KeyError as exc:
        known = ", ".join(sorted(OUTPUT_SCHEMA_REGISTRY))
        raise KeyError(f"unknown output schema {name!r}; known: {known}") from exc


def is_known_output_schema(name: str) -> bool:
    return name in OUTPUT_SCHEMA_REGISTRY
