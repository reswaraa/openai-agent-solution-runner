"""Structured output schemas for the IT incident copilot solution.

These are intentionally domain-specific. The runtime references them by name
through the output schema registry; the registry is what keeps the OpenAI
Agent builder generic.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

ActionStatus = Literal[
    "not_required",
    "drafted_only",
    "approval_requested",
    "approved_executed",
    "rejected_not_executed",
    "failed",
]


class IncidentResolutionOutput(BaseModel):
    """Final output for the IT Incident Resolution Copilot."""

    ticket_id: str
    summary: str
    diagnosis: str
    sop_basis: list[str] = Field(default_factory=list)
    similar_cases_used: list[str] = Field(default_factory=list)
    recommended_action: str
    action_status: ActionStatus
    tool_actions_taken: list[str] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)
    next_steps: list[str] = Field(default_factory=list)


class PolicyCheckOutput(BaseModel):
    compliant: bool
    sop_references: list[str] = Field(default_factory=list)
    explanation: str
    risks: list[str] = Field(default_factory=list)


class HistoricalCaseResearchOutput(BaseModel):
    relevant_cases: list[str] = Field(default_factory=list)
    patterns: list[str] = Field(default_factory=list)
    suggested_resolution: str


class ActionRiskReviewOutput(BaseModel):
    risk_level: Literal["low", "medium", "high"]
    approval_required: bool
    concerns: list[str] = Field(default_factory=list)
    recommendation: str
