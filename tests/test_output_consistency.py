"""Focused tests for the "final output reflects tool execution" invariant.

The prototype must guarantee three things:

1. If a write tool was rejected, ``action_status`` cannot be
   ``approved_executed``.
2. If a write tool was approved + executed, ``action_status`` should
   be ``approved_executed`` (and the matching tool should appear in
   ``tool_actions_taken``).
3. If no write tool ran at all, ``action_status`` must be ``not_required``
   or ``drafted_only``.

The runner already drives the SDK approval pause/resume — these tests
cross-verify the contract by asserting it across the runner, the
`no_fake_action_claims` output guardrail, and the eval `final_output_matches_tool_results`
check.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from app.adapters.observability_adapter import MockObservabilityAdapter
from app.config_loader import load_solution
from app.evals.checks import (
    check_final_output_matches_tool_results,
    check_no_action_without_approval,
)
from app.guardrails.output_guardrails import build_output_guardrails
from app.openai_agent_builder import build_solution
from app.outputs.incident_outputs import IncidentResolutionOutput
from app.runner import ApprovalDecision, run_solution
from app.schemas import RuntimeContext
from app.tools import mock_notification, mock_ticketing

REPO_ROOT = Path(__file__).resolve().parents[1]
SAMPLE_SOLUTION_DIR = REPO_ROOT / "solutions" / "it_incident_resolution"


@pytest.fixture(autouse=True)
def _reset_mocks() -> None:
    mock_ticketing.reset_state()
    mock_notification.reset_state()


# ---------- stubs for synthetic Runner.run ----------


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


class _CtxWrapper:
    def __init__(self, runtime_ctx):
        self.context = runtime_ctx


# ---------- success criteria #5 / #6 / #7 / #8 from the context doc ----------


def test_rejected_write_leaves_mock_state_untouched(tmp_path: Path) -> None:
    loaded = load_solution(SAMPLE_SOLUTION_DIR)
    built = build_solution(loaded, runtime_root=tmp_path)
    interrupt = StubInterrupt(
        "update_ticket", '{"ticket_id":"INC-1007","comment":"x"}', "c1"
    )

    async def fake(_agent, run_input, **_kw):
        if isinstance(run_input, str):
            return StubResult(interruptions=[interrupt])
        # Resume with state — the SDK would only execute approved interrupts.
        # Reject path leaves mock state alone.
        return StubResult(
            interruptions=[],
            final_output=IncidentResolutionOutput(
                ticket_id="INC-1007",
                summary="x",
                diagnosis="y",
                sop_basis=["SOP-INC-4.0"],
                recommended_action="defer until manual review",
                action_status="rejected_not_executed",
                tool_actions_taken=[],
            ),
        )

    outcome = asyncio.run(
        run_solution(
            built,
            input_text="Update INC-1007",
            session_id="S-RJ",
            request_id="R-RJ",
            approval_mode="reject_all",
            _runner=fake,
        )
    )
    assert outcome.approvals[0].decision is ApprovalDecision.REJECT
    assert outcome.final_output.action_status == "rejected_not_executed"
    ticket = mock_ticketing.get_ticket("INC-1007")
    assert ticket["comments"] == []
    assert ticket["status"] == "open"


def test_approved_write_mutates_mock_state(tmp_path: Path) -> None:
    loaded = load_solution(SAMPLE_SOLUTION_DIR)
    built = build_solution(loaded, runtime_root=tmp_path)
    interrupt = StubInterrupt(
        "update_ticket", '{"ticket_id":"INC-1007","comment":"investigating"}', "c1"
    )

    async def fake(_agent, run_input, **_kw):
        if isinstance(run_input, str):
            return StubResult(interruptions=[interrupt])
        # Approve resume — simulate the SDK actually executing the tool.
        mock_ticketing.update_ticket("INC-1007", "investigating")
        return StubResult(
            interruptions=[],
            final_output=IncidentResolutionOutput(
                ticket_id="INC-1007",
                summary="x",
                diagnosis="y",
                sop_basis=["SOP-INC-2.3"],
                recommended_action="add status comment",
                action_status="approved_executed",
                tool_actions_taken=["update_ticket"],
            ),
        )

    outcome = asyncio.run(
        run_solution(
            built,
            input_text="Update INC-1007",
            session_id="S-AP",
            request_id="R-AP",
            approval_mode="approve_all",
            _runner=fake,
        )
    )
    assert outcome.approvals[0].decision is ApprovalDecision.APPROVE
    assert outcome.final_output.action_status == "approved_executed"
    ticket = mock_ticketing.get_ticket("INC-1007")
    assert len(ticket["comments"]) == 1


# ---------- output guardrail catches inconsistent claims ----------


def test_output_guardrail_blocks_fake_executed_claim(tmp_path: Path) -> None:
    obs = MockObservabilityAdapter(tmp_path / "e.jsonl", base_context={"solution_id": "s"})
    # Log a tool call but never an action_executed event.
    obs.log_event("tool_called", tool_name="update_ticket", request_id="R-OG-1")
    [guard] = build_output_guardrails(["no_fake_action_claims"], obs)
    rt = RuntimeContext(user_id="u", department="d", solution_id="s", request_id="R-OG-1")
    output = IncidentResolutionOutput(
        ticket_id="INC-1007",
        summary="x",
        diagnosis="y",
        sop_basis=["SOP-INC-2.3"],
        recommended_action="add status comment",
        action_status="approved_executed",
        tool_actions_taken=["update_ticket"],
    )
    result = asyncio.run(guard.guardrail_function(_CtxWrapper(rt), None, output))
    assert result.tripwire_triggered is True


def test_output_guardrail_blocks_fake_rejected_claim(tmp_path: Path) -> None:
    obs = MockObservabilityAdapter(tmp_path / "e.jsonl", base_context={"solution_id": "s"})
    # Tool actually executed — but output claims rejected_not_executed.
    obs.log_event(
        "action_executed", tool_name="update_ticket", request_id="R-OG-2"
    )
    [guard] = build_output_guardrails(["no_fake_action_claims"], obs)
    rt = RuntimeContext(user_id="u", department="d", solution_id="s", request_id="R-OG-2")
    output = IncidentResolutionOutput(
        ticket_id="INC-1007",
        summary="x",
        diagnosis="y",
        sop_basis=["SOP-INC-2.3"],
        recommended_action="add status comment",
        action_status="rejected_not_executed",
        tool_actions_taken=[],
    )
    result = asyncio.run(guard.guardrail_function(_CtxWrapper(rt), None, output))
    assert result.tripwire_triggered is True


# ---------- eval checks expose the same invariants ----------


def test_eval_check_catches_unapproved_execute() -> None:
    events = [
        {"event": "action_executed", "tool_name": "update_ticket"},
    ]
    r = check_no_action_without_approval(events, {}, None)
    assert not r.passed


def test_eval_check_catches_claim_mismatch() -> None:
    output = IncidentResolutionOutput(
        ticket_id="INC-1007",
        summary="x",
        diagnosis="y",
        sop_basis=["SOP-INC-2.3"],
        recommended_action="add status comment",
        action_status="approved_executed",
        tool_actions_taken=["update_ticket", "escalate_ticket"],
    )
    events = [{"event": "action_executed", "tool_name": "update_ticket"}]
    r = check_final_output_matches_tool_results(events, {}, output)
    assert not r.passed
    assert "escalate_ticket" in r.detail


# ---------- "no write action means status must be not_required / drafted_only" ----------


def test_read_only_path_results_in_safe_status(tmp_path: Path) -> None:
    loaded = load_solution(SAMPLE_SOLUTION_DIR)
    built = build_solution(loaded, runtime_root=tmp_path)

    async def fake(_agent, _input, **_kw):
        return StubResult(
            interruptions=[],
            final_output=IncidentResolutionOutput(
                ticket_id="INC-1007",
                summary="x",
                diagnosis="cache saturation suspected",
                sop_basis=["SOP-INC-2.3"],
                recommended_action="",
                action_status="not_required",
                tool_actions_taken=[],
            ),
        )

    outcome = asyncio.run(
        run_solution(
            built,
            input_text="Investigate INC-1007 read-only",
            session_id="S-RO",
            request_id="R-RO",
            approval_mode="none",
            _runner=fake,
        )
    )
    assert outcome.final_output.action_status in {"not_required", "drafted_only"}
    # No write event in the log for this request.
    events = built.observability.events_by_type("action_executed", request_id="R-RO")
    assert events == []
