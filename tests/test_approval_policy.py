"""Tests for the HITL approval policy and runner loop.

The full ``Runner.run`` cycle needs a real LLM to surface interruptions;
that's covered by an optional integration test gated on ``OPENAI_API_KEY``.
These tests use synthetic interrupts / runners to drive the deterministic
parts: the deciders, ``apply_decisions``, and the approval loop in
``run_solution``.
"""

from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from app.config_loader import load_solution
from app.openai_agent_builder import BuiltSolution, build_solution
from app.runner import (
    ApprovalDecision,
    ApprovalMode,
    UnattendedApprovalError,
    apply_decisions,
    make_decider,
    run_solution,
)
from app.tools import mock_notification, mock_ticketing

REPO_ROOT = Path(__file__).resolve().parents[1]
SAMPLE_SOLUTION_DIR = REPO_ROOT / "solutions" / "it_incident_resolution"


# ---------- stubs that mimic SDK shapes ----------


@dataclass
class StubInterrupt:
    tool_name: str
    arguments: str
    call_id: str


@dataclass
class StubState:
    approved: list[StubInterrupt] = field(default_factory=list)
    rejected: list[StubInterrupt] = field(default_factory=list)

    def approve(self, interrupt: StubInterrupt) -> None:
        self.approved.append(interrupt)

    def reject(self, interrupt: StubInterrupt) -> None:
        self.rejected.append(interrupt)


@dataclass
class StubResult:
    interruptions: list[StubInterrupt]
    final_output: Any = None
    _state: StubState | None = None

    def to_state(self) -> StubState:
        if self._state is None:
            self._state = StubState()
        return self._state


# ---------- fixtures ----------


@pytest.fixture(autouse=True)
def _reset_mocks() -> None:
    mock_ticketing.reset_state()
    mock_notification.reset_state()


@pytest.fixture
def built(tmp_path: Path) -> BuiltSolution:
    loaded = load_solution(SAMPLE_SOLUTION_DIR)
    return build_solution(loaded, runtime_root=tmp_path)


# ---------- decider classes ----------


def test_make_decider_returns_correct_type() -> None:
    d_approve = make_decider("approve_all")
    d_reject = make_decider(ApprovalMode.REJECT_ALL)
    d_none = make_decider(ApprovalMode.NONE)
    d_manual = make_decider(ApprovalMode.MANUAL, prompt_fn=lambda _i: "n")

    interrupt = StubInterrupt("update_ticket", '{"ticket_id":"INC-1007"}', "call-1")
    assert d_approve.decide(interrupt) is ApprovalDecision.APPROVE
    assert d_reject.decide(interrupt) is ApprovalDecision.REJECT
    with pytest.raises(UnattendedApprovalError):
        d_none.decide(interrupt)
    assert d_manual.decide(interrupt) is ApprovalDecision.REJECT


def test_manual_decider_accepts_various_yes_synonyms() -> None:
    interrupt = StubInterrupt("update_ticket", "{}", "call-1")
    for ans in ("y", "Y", "yes", "approve", "a"):
        d = make_decider("manual", prompt_fn=lambda _i, a=ans: a)
        assert d.decide(interrupt) is ApprovalDecision.APPROVE, ans
    for ans in ("n", "no", "", "anything else"):
        d = make_decider("manual", prompt_fn=lambda _i, a=ans: a)
        assert d.decide(interrupt) is ApprovalDecision.REJECT, ans


def test_invalid_approval_mode_string() -> None:
    with pytest.raises(ValueError):
        make_decider("not_a_mode")


# ---------- apply_decisions ----------


def test_apply_decisions_approves_and_rejects_via_state() -> None:
    decider = make_decider("manual", prompt_fn=lambda i: "y" if "update" in i.tool_name else "n")
    state = StubState()
    interrupts = [
        StubInterrupt("update_ticket", "{}", "c1"),
        StubInterrupt("notify_team", "{}", "c2"),
    ]
    records = apply_decisions(state, interrupts, decider, observability=None)
    assert [r.decision for r in records] == [ApprovalDecision.APPROVE, ApprovalDecision.REJECT]
    assert [i.tool_name for i in state.approved] == ["update_ticket"]
    assert [i.tool_name for i in state.rejected] == ["notify_team"]


def test_apply_decisions_logs_events(built: BuiltSolution) -> None:
    decider = make_decider("approve_all")
    state = StubState()
    interrupts = [StubInterrupt("update_ticket", '{"ticket_id":"INC-1007"}', "c1")]
    obs = built.observability.with_context(request_id="REQ-T", session_id="sess-1")
    apply_decisions(state, interrupts, decider, observability=obs)
    events = built.observability.read_events()
    types = [e["event"] for e in events]
    assert "approval_requested" in types
    assert "approval_decision" in types


# ---------- run_solution loop ----------


def _make_fake_runner(*scripted: StubResult):
    """Return an async runner that returns each scripted result in order."""
    queue = list(scripted)

    async def fake(agent, _input, **_kwargs):
        if not queue:
            raise AssertionError("fake runner called more times than scripted")
        return queue.pop(0)

    return fake


def test_run_solution_no_interrupts(built: BuiltSolution) -> None:
    final = {"summary": "all good"}
    fake = _make_fake_runner(StubResult(interruptions=[], final_output=final))
    outcome = asyncio.run(
        run_solution(
            built,
            input_text="hello",
            session_id="sess-1",
            request_id="REQ-1",
            approval_mode="approve_all",
            _runner=fake,
        )
    )
    assert outcome.final_output == final
    assert outcome.approvals == []


def test_run_solution_approves_and_executes(built: BuiltSolution) -> None:
    """Approve flow: state.approve is called and the (simulated) tool executes."""
    interrupt = StubInterrupt("update_ticket", '{"ticket_id":"INC-1007","comment":"ok"}', "call-1")
    first = StubResult(interruptions=[interrupt])
    final = {"action_status": "approved_executed"}
    second = StubResult(interruptions=[], final_output=final)

    async def runner(_agent, run_input, **_kwargs):
        if isinstance(run_input, str):
            return first
        # The second call receives the StubState; simulate the SDK executing
        # the approved tool now that approval is granted.
        assert isinstance(run_input, StubState)
        assert interrupt in run_input.approved
        mock_ticketing.update_ticket("INC-1007", "ok")
        return second

    outcome = asyncio.run(
        run_solution(
            built,
            input_text="please update",
            session_id="sess-A",
            request_id="REQ-A",
            approval_mode="approve_all",
            _runner=runner,
        )
    )
    assert outcome.final_output == final
    assert outcome.approvals[0].decision is ApprovalDecision.APPROVE
    # Mock state mutated: the ticket has a comment.
    ticket = mock_ticketing.get_ticket("INC-1007")
    assert len(ticket["comments"]) == 1


def test_run_solution_rejects_and_does_not_execute(built: BuiltSolution) -> None:
    interrupt = StubInterrupt(
        "update_ticket", '{"ticket_id":"INC-1007","comment":"ok"}', "call-1"
    )
    first = StubResult(interruptions=[interrupt])
    final = {"action_status": "rejected_not_executed"}
    second = StubResult(interruptions=[], final_output=final)

    async def runner(_agent, run_input, **_kwargs):
        if isinstance(run_input, str):
            return first
        assert isinstance(run_input, StubState)
        assert interrupt in run_input.rejected
        # Crucially: do NOT mutate state — the SDK would not call the tool.
        return second

    outcome = asyncio.run(
        run_solution(
            built,
            input_text="please update",
            session_id="sess-B",
            request_id="REQ-B",
            approval_mode="reject_all",
            _runner=runner,
        )
    )
    assert outcome.final_output == final
    assert outcome.approvals[0].decision is ApprovalDecision.REJECT
    # No mutation.
    ticket = mock_ticketing.get_ticket("INC-1007")
    assert ticket["comments"] == []
    assert ticket["status"] == "open"


def test_run_solution_none_mode_raises_on_interrupt(built: BuiltSolution) -> None:
    interrupt = StubInterrupt("update_ticket", "{}", "call-1")
    fake = _make_fake_runner(StubResult(interruptions=[interrupt]))
    with pytest.raises(UnattendedApprovalError):
        asyncio.run(
            run_solution(
                built,
                input_text="x",
                session_id="sess-C",
                request_id="REQ-C",
                approval_mode="none",
                _runner=fake,
            )
        )


def test_run_solution_logs_lifecycle_events(built: BuiltSolution) -> None:
    interrupt = StubInterrupt("update_ticket", "{}", "call-1")
    first = StubResult(interruptions=[interrupt])
    final = "done"
    second = StubResult(interruptions=[], final_output=final)
    fake = _make_fake_runner(first, second)

    asyncio.run(
        run_solution(
            built,
            input_text="x",
            session_id="sess-L",
            request_id="REQ-L",
            approval_mode="approve_all",
            _runner=fake,
        )
    )
    events = built.observability.read_events()
    types = [e["event"] for e in events]
    for required in (
        "run_started",
        "input_received",
        "approval_requested",
        "approval_decision",
        "final_output",
        "run_completed",
    ):
        assert required in types, f"missing {required} (got {types})"


def test_run_solution_emits_run_failed_on_error(built: BuiltSolution) -> None:
    async def boom(*_a, **_k):
        raise RuntimeError("kaboom")

    with pytest.raises(RuntimeError):
        asyncio.run(
            run_solution(
                built,
                input_text="x",
                session_id="sess-F",
                request_id="REQ-F",
                approval_mode="approve_all",
                _runner=boom,
            )
        )
    events = built.observability.read_events()
    assert any(e["event"] == "run_failed" for e in events)


# ---------- optional live integration ----------


@pytest.mark.skipif(
    not os.environ.get("OPENAI_API_KEY"),
    reason="requires OPENAI_API_KEY for live SDK call",
)
def test_live_runner_read_only(built: BuiltSolution) -> None:  # pragma: no cover
    """Smoke: hit the model on a read-only ticket question."""
    outcome = asyncio.run(
        run_solution(
            built,
            input_text="Investigate INC-1007 and recommend next steps.",
            session_id="live-sess",
            request_id="live-req",
            approval_mode="none",
        )
    )
    assert outcome.final_output is not None
