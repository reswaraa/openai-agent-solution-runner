"""Smoke tests for the OpenAI Agent builder.

These tests assemble the agent from the sample solution.yaml but do **not**
call the model. They check that the builder is config-first (no domain
hardcoding leaks in) and that subagents, output schema, tools, and session
factory are wired up correctly.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from agents import Agent, FunctionTool

from app.config_loader import load_solution
from app.openai_agent_builder import (
    BuiltSolution,
    OpenAIAgentSolutionBuilder,
    build_solution,
)
from app.outputs.incident_outputs import (
    ActionRiskReviewOutput,
    HistoricalCaseResearchOutput,
    IncidentResolutionOutput,
    PolicyCheckOutput,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
SAMPLE_SOLUTION_DIR = REPO_ROOT / "solutions" / "it_incident_resolution"


@pytest.fixture
def built(tmp_path: Path) -> BuiltSolution:
    loaded = load_solution(SAMPLE_SOLUTION_DIR)
    return build_solution(loaded, runtime_root=tmp_path)


def test_build_returns_built_solution(built: BuiltSolution) -> None:
    assert isinstance(built, BuiltSolution)
    assert isinstance(built.agent, Agent)
    assert built.config.solution_id == "it_incident_resolution_copilot"


def test_agent_name_matches_config(built: BuiltSolution) -> None:
    assert built.agent.name == "IT Incident Resolution Copilot"


def test_main_agent_has_all_configured_tools(built: BuiltSolution) -> None:
    tool_names = {t.name for t in built.agent.tools}
    expected_main = {
        "get_ticket",
        "search_sop",
        "search_service_catalog",
        "search_similar_incidents",
        "draft_ticket_update",
        "update_ticket",
        "escalate_ticket",
        "notify_team",
    }
    expected_subagent_tools = {
        "sop_policy_checker",
        "historical_case_researcher",
        "action_risk_reviewer",
    }
    assert expected_main.issubset(tool_names)
    assert expected_subagent_tools.issubset(tool_names)


def test_subagents_exposed_as_tools(built: BuiltSolution) -> None:
    assert set(built.subagents.keys()) == {
        "sop-policy-checker",
        "historical-case-researcher",
        "action-risk-reviewer",
    }
    for sub_tool in built.subagent_tools.values():
        assert isinstance(sub_tool, FunctionTool)


def test_subagent_output_types_bound(built: BuiltSolution) -> None:
    assert built.subagents["sop-policy-checker"].output_type is PolicyCheckOutput
    assert (
        built.subagents["historical-case-researcher"].output_type
        is HistoricalCaseResearchOutput
    )
    assert built.subagents["action-risk-reviewer"].output_type is ActionRiskReviewOutput


def test_subagent_tools_only_use_read_only_or_draft_tools(built: BuiltSolution) -> None:
    risks_by_tool = {t.name: t.risk for t in built.config.tools}
    for sub_cfg in built.config.subagents.agents:
        for tname in sub_cfg.tools:
            assert risks_by_tool[tname].value in {"read_only", "draft_only"}, (
                f"subagent {sub_cfg.name} references write-risk tool {tname}"
            )


def test_main_agent_output_type_is_incident_resolution(built: BuiltSolution) -> None:
    assert built.agent.output_type is IncidentResolutionOutput


def test_resolved_model_string_present(built: BuiltSolution) -> None:
    assert isinstance(built.resolved_model, str) and built.resolved_model


def test_session_factory_creates_distinct_sessions(built: BuiltSolution) -> None:
    s1 = built.session_factory("session-A")
    s2 = built.session_factory("session-B")
    assert s1 is not s2


def test_observability_writes_build_events(built: BuiltSolution) -> None:
    events = built.observability.read_events()
    types = [e["event"] for e in events]
    for required in ("agent_build_started", "model_resolved", "agent_built"):
        assert required in types


def test_observability_log_path_under_runtime_root(built: BuiltSolution, tmp_path: Path) -> None:
    assert tmp_path in built.observability.log_path.parents


def test_governance_decision_matches_config(built: BuiltSolution) -> None:
    # Sanity that the builder kept governance and config consistent.
    for tool_cfg in built.config.tools:
        expected = (
            tool_cfg.approval_required
            or tool_cfg.risk.value
            in {
                "internal_write",
                "internal_side_effect",
                "external_side_effect",
                "sensitive_action",
            }
        )
        assert built.governance.requires_approval(tool_cfg.name) is expected


def test_builder_is_config_first_no_domain_strings_in_module() -> None:
    """The builder must not hardcode the IT incident domain."""
    src = (REPO_ROOT / "app" / "openai_agent_builder.py").read_text(encoding="utf-8")
    forbidden = [
        "INC-1007",
        "payments-api",
        "IT Incident",
        "update_ticket",
        "escalate_ticket",
        "notify_team",
    ]
    for needle in forbidden:
        assert needle not in src, f"{needle!r} leaks domain into builder"
