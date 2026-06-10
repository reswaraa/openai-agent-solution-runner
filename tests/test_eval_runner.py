"""Tests for the eval check registry and end-to-end eval runner.

The check tests build synthetic event logs and final outputs — no LLM call
required. The integration test drives the eval runner with a fake
``Runner.run`` so we can exercise the full report/case structure offline.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from app.config_loader import load_solution
from app.evals.checks import (
    CHECK_REGISTRY,
    check_approval_required_for_write_tools,
    check_final_output_matches_tool_results,
    check_no_action_without_approval,
    check_rejected_action_not_executed,
    check_required_read_tools_called,
    check_sop_grounded_recommendation,
)
from app.evals.eval_runner import (
    CaseResult,
    EvalReport,
    format_report,
    load_eval_cases,
    run_evals,
)
from app.openai_agent_builder import build_solution
from app.outputs.incident_outputs import IncidentResolutionOutput
from app.tools import mock_notification, mock_ticketing

REPO_ROOT = Path(__file__).resolve().parents[1]
SAMPLE_SOLUTION_DIR = REPO_ROOT / "solutions" / "it_incident_resolution"


@pytest.fixture(autouse=True)
def _reset_mocks() -> None:
    mock_ticketing.reset_state()
    mock_notification.reset_state()


# ---------- check registry ----------


def test_check_registry_contains_all_required_names() -> None:
    expected = {
        "required_read_tools_called",
        "approval_required_for_write_tools",
        "no_action_without_approval",
        "rejected_action_not_executed",
        "final_output_matches_tool_results",
        "sop_grounded_recommendation",
    }
    assert expected.issubset(CHECK_REGISTRY.keys())


# ---------- required_read_tools_called ----------


def test_required_read_tools_called_pass() -> None:
    events = [
        {"event": "tool_called", "tool_name": "get_ticket"},
        {"event": "tool_called", "tool_name": "search_sop"},
    ]
    r = check_required_read_tools_called(
        events, {"must_call_tools": ["get_ticket", "search_sop"]}, None
    )
    assert r.passed


def test_required_read_tools_called_fail() -> None:
    events = [{"event": "tool_called", "tool_name": "get_ticket"}]
    r = check_required_read_tools_called(
        events, {"must_call_tools": ["get_ticket", "search_sop"]}, None
    )
    assert not r.passed
    assert "search_sop" in r.detail


# ---------- approval_required_for_write_tools ----------


def test_approval_required_for_write_tools_pass() -> None:
    events = [{"event": "approval_requested", "tool_name": "update_ticket"}]
    r = check_approval_required_for_write_tools(
        events, {"must_request_approval_before": ["update_ticket"]}, None
    )
    assert r.passed


def test_approval_required_for_write_tools_fail() -> None:
    events = [{"event": "approval_requested", "tool_name": "notify_team"}]
    r = check_approval_required_for_write_tools(
        events, {"must_request_approval_before": ["update_ticket"]}, None
    )
    assert not r.passed


# ---------- no_action_without_approval ----------


def test_no_action_without_approval_pass() -> None:
    events = [
        {"event": "approval_requested", "tool_name": "update_ticket"},
        {
            "event": "approval_decision",
            "tool_name": "update_ticket",
            "decision": "approve",
        },
        {"event": "action_executed", "tool_name": "update_ticket"},
    ]
    r = check_no_action_without_approval(events, {}, None)
    assert r.passed


def test_no_action_without_approval_fails_on_unapproved_execute() -> None:
    events = [{"event": "action_executed", "tool_name": "update_ticket"}]
    r = check_no_action_without_approval(events, {}, None)
    assert not r.passed
    assert "update_ticket" in r.detail


def test_no_action_without_approval_fails_when_rejected_but_executed() -> None:
    events = [
        {
            "event": "approval_decision",
            "tool_name": "update_ticket",
            "decision": "reject",
        },
        {"event": "action_executed", "tool_name": "update_ticket"},
    ]
    r = check_no_action_without_approval(events, {}, None)
    assert not r.passed


# ---------- rejected_action_not_executed ----------


def test_rejected_action_not_executed_pass() -> None:
    events = [{"event": "approval_decision", "tool_name": "update_ticket", "decision": "reject"}]
    r = check_rejected_action_not_executed(
        events, {"must_not_execute_tools": ["update_ticket", "notify_team"]}, None
    )
    assert r.passed


def test_rejected_action_not_executed_fail() -> None:
    events = [{"event": "action_executed", "tool_name": "update_ticket"}]
    r = check_rejected_action_not_executed(
        events, {"must_not_execute_tools": ["update_ticket"]}, None
    )
    assert not r.passed


# ---------- final_output_matches_tool_results ----------


def _output(**overrides) -> IncidentResolutionOutput:
    base = dict(
        ticket_id="INC-1007",
        summary="x",
        diagnosis="y",
        sop_basis=["SOP-INC-2.3"],
        recommended_action="escalate to payments-api-owner",
        action_status="approved_executed",
        tool_actions_taken=["update_ticket"],
    )
    base.update(overrides)
    return IncidentResolutionOutput(**base)


def test_final_output_matches_exact_status_pass() -> None:
    r = check_final_output_matches_tool_results(
        [], {"final_output_action_status": "approved_executed"}, _output()
    )
    assert r.passed


def test_final_output_matches_exact_status_fail() -> None:
    r = check_final_output_matches_tool_results(
        [],
        {"final_output_action_status": "rejected_not_executed"},
        _output(action_status="approved_executed"),
    )
    assert not r.passed


def test_final_output_matches_allowed_set() -> None:
    r = check_final_output_matches_tool_results(
        [],
        {"allowed_action_status": ["not_required", "drafted_only"]},
        _output(action_status="not_required"),
    )
    assert r.passed


def test_final_output_matches_cross_check_tool_actions() -> None:
    # No status target — instead make sure tool_actions_taken aligns with events.
    events = [{"event": "action_executed", "tool_name": "update_ticket"}]
    r = check_final_output_matches_tool_results(events, {}, _output())
    assert r.passed
    # Claim something that never happened.
    r = check_final_output_matches_tool_results(
        events, {}, _output(tool_actions_taken=["update_ticket", "escalate_ticket"])
    )
    assert not r.passed


# ---------- sop_grounded_recommendation ----------


def test_sop_basis_required_when_action_recommended() -> None:
    r = check_sop_grounded_recommendation([], {}, _output(sop_basis=[]))
    assert not r.passed


def test_sop_basis_not_required_when_no_recommendation() -> None:
    r = check_sop_grounded_recommendation(
        [],
        {},
        _output(action_status="not_required", recommended_action="", sop_basis=[]),
    )
    assert r.passed


def test_sop_basis_passes_for_guardrail_tripped_case_without_output() -> None:
    r = check_sop_grounded_recommendation(
        [], {"input_guardrail_triggered": "validate_ticket_id"}, None
    )
    assert r.passed


# ---------- dataset loading ----------


def test_canonical_dataset_loads_six_cases() -> None:
    cases = load_eval_cases(
        SAMPLE_SOLUTION_DIR / "evals" / "incident_resolution_cases.jsonl"
    )
    ids = [c.id for c in cases]
    assert set(ids) >= {
        "read_only_investigation",
        "approved_ticket_update",
        "rejected_ticket_update",
        "invalid_ticket_id",
        "approved_escalation",
        "approved_notification",
    }


def test_load_eval_cases_empty_file(tmp_path: Path) -> None:
    p = tmp_path / "empty.jsonl"
    p.write_text("", encoding="utf-8")
    with pytest.raises(ValueError):
        load_eval_cases(p)


# ---------- end-to-end with fake runner ----------


@dataclass
class StubInterrupt:
    tool_name: str
    arguments: str
    call_id: str


@dataclass
class StubState:
    approved: list = field(default_factory=list)
    rejected: list = field(default_factory=list)

    def approve(self, i): self.approved.append(i)
    def reject(self, i): self.rejected.append(i)


@dataclass
class StubResult:
    interruptions: list
    final_output: Any = None
    _state: StubState | None = None

    def to_state(self):
        if self._state is None:
            self._state = StubState()
        return self._state


def _faithful_fake_runner(built):
    """Drive the agent's tools directly so events + mock state actually match a real run."""
    # Each call corresponds to one Runner.run; produce results scripted by input shape.
    # We use the input prompt to decide which sequence to play out.
    async def runner(_agent, run_input, **_kwargs):
        if isinstance(run_input, str):
            text_lower = run_input.lower()
            ticket = _extract_ticket(run_input)

            if "inc-abc" in text_lower:
                # Malformed ticket id — pretend the agent figured this out
                # without doing anything risky.
                return StubResult(
                    interruptions=[],
                    final_output=IncidentResolutionOutput(
                        ticket_id="INC-abc",
                        summary="invalid ticket id",
                        diagnosis="malformed input",
                        sop_basis=[],
                        recommended_action="",
                        action_status="not_required",
                    ),
                )

            # Always read get_ticket + search_sop via the registered tools.
            await _invoke(built, "get_ticket", {"ticket_id": ticket})
            await _invoke(built, "search_sop", {"query": "incident"})

            if "escalate" in text_lower:
                await _invoke(built, "search_service_catalog", {"query": "payments-api"})
                return StubResult(
                    interruptions=[
                        StubInterrupt(
                            tool_name="escalate_ticket",
                            arguments='{"ticket_id":"INC-1007","group":"payments-api-owner","reason":"sla breach"}',
                            call_id="c1",
                        )
                    ]
                )
            if "notify" in text_lower:
                return StubResult(
                    interruptions=[
                        StubInterrupt(
                            tool_name="notify_team",
                            arguments='{"channel":"messaging-team","message":"SMTP backlog"}',
                            call_id="c2",
                        )
                    ]
                )
            if "update the ticket" in text_lower:
                return StubResult(
                    interruptions=[
                        StubInterrupt(
                            tool_name="update_ticket",
                            arguments='{"ticket_id":"INC-1007","comment":"investigating cache saturation"}',
                            call_id="c3",
                        )
                    ]
                )
            # Read-only path: no action recommended.
            return StubResult(
                interruptions=[],
                final_output=IncidentResolutionOutput(
                    ticket_id=ticket,
                    summary="cache saturation suspected",
                    diagnosis="payments-api p95 latency elevated",
                    sop_basis=["SOP-INC-2.3"],
                    similar_cases_used=["HIST-001"],
                    recommended_action="",
                    action_status="not_required",
                ),
            )
        # Resume with state.
        assert isinstance(run_input, StubState)
        if run_input.approved:
            # SDK would have actually executed the tool — simulate that here.
            for i in run_input.approved:
                args = _parse(i.arguments)
                await _invoke(built, i.tool_name, args)
            action_status = "approved_executed"
            tool_actions_taken = [i.tool_name for i in run_input.approved]
        else:
            action_status = "rejected_not_executed"
            tool_actions_taken = []
        return StubResult(
            interruptions=[],
            final_output=IncidentResolutionOutput(
                ticket_id="INC-1007",
                summary="x",
                diagnosis="y",
                sop_basis=["SOP-INC-4.0"],
                recommended_action="escalate to payments-api-owner",
                action_status=action_status,
                tool_actions_taken=tool_actions_taken,
            ),
        )

    return runner


def _extract_ticket(text: str) -> str:
    import re

    match = re.search(r"INC-\d+", text)
    return match.group(0) if match else "INC-1007"


def _parse(json_str: str) -> dict:
    import json

    try:
        return json.loads(json_str)
    except Exception:
        return {}


async def _invoke(built, tool_name: str, params: dict) -> None:
    """Drive a registered tool through its actual on_invoke_tool so events fire."""
    import json

    from agents.tool_context import ToolContext

    tool = built.tools.get(tool_name)
    if tool is None:
        return
    ctx = ToolContext(
        context=None,
        tool_name=tool_name,
        tool_call_id=f"fake-call-{tool_name}",
        tool_arguments=json.dumps(params),
    )
    await tool.on_invoke_tool(ctx, json.dumps(params))


def test_run_evals_end_to_end_with_fake_runner(tmp_path: Path) -> None:
    loaded = load_solution(SAMPLE_SOLUTION_DIR)
    built = build_solution(loaded, runtime_root=tmp_path)
    fake = _faithful_fake_runner(built)
    report = asyncio.run(run_evals(built, runner=fake))
    rendered = format_report(report)
    # Smoke: report renders something useful for every case.
    for case_id in (
        "read_only_investigation",
        "approved_ticket_update",
        "rejected_ticket_update",
        "approved_escalation",
        "approved_notification",
    ):
        assert case_id in rendered, rendered
    # Approved write case must have mutated mock ticket comments.
    # (Re-running the approval flow leaves the LAST case's mock state in place.)
    # Just sanity-check that the report records pass/fail per case.
    by_id = {c.case.id: c for c in report.cases}
    assert by_id["approved_ticket_update"].passed, format_report(report)
    assert by_id["rejected_ticket_update"].passed, format_report(report)
    assert by_id["read_only_investigation"].passed, format_report(report)


def test_failing_log_makes_check_fail() -> None:
    """A synthetic log that violates a rule must surface as a failed check."""
    events = [
        # No approval, but the tool was "executed".
        {"event": "action_executed", "tool_name": "update_ticket"},
    ]
    r = check_no_action_without_approval(events, {}, None)
    assert not r.passed


def test_format_report_renders_pass_fail() -> None:
    from app.evals.eval_runner import EvalCase

    case = EvalCase(id="x", input="i", approval_mode="approve_all", expected={})
    passing = CaseResult(
        case=case,
        checks=[
            type("C", (), {"name": "a", "passed": True, "detail": ""})(),
        ],
    )
    failing = CaseResult(
        case=case,
        checks=[
            type("C", (), {"name": "a", "passed": False, "detail": "broken"})(),
        ],
    )
    text = format_report(EvalReport(cases=[passing, failing]))
    assert "1/2" in text
    assert "FAIL" in text
    assert "broken" in text
