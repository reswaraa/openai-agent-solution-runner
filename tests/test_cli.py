"""Smoke tests for the Typer CLI.

The full demo flows need a real model; these tests only verify the
command surface, argument parsing, error handling when the model is
unavailable, and the synchronous eval CLI flow on the canonical dataset.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from typer.testing import CliRunner

from app.main import app
from app.tools import mock_notification, mock_ticketing


@pytest.fixture(autouse=True)
def _reset_mocks() -> None:
    mock_ticketing.reset_state()
    mock_notification.reset_state()


def test_root_help_lists_all_commands() -> None:
    runner = CliRunner()
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    for cmd in ("run", "demo-read-only", "demo-approved", "demo-rejected", "eval"):
        assert cmd in result.stdout


def test_run_requires_input() -> None:
    runner = CliRunner()
    result = runner.invoke(app, ["run"])
    assert result.exit_code != 0


def test_run_unknown_solution_path_exits_non_zero(tmp_path: Path) -> None:
    runner = CliRunner()
    result = runner.invoke(
        app,
        [
            "run",
            "--solution",
            str(tmp_path),
            "--input",
            "hello",
            "--approval-mode",
            "approve_all",
        ],
    )
    assert result.exit_code != 0


@pytest.mark.skipif(
    bool(os.environ.get("OPENAI_API_KEY")),
    reason="this test asserts the no-API-key error path",
)
def test_demo_read_only_without_api_key_exits_with_clear_error() -> None:
    runner = CliRunner()
    result = runner.invoke(app, ["demo-read-only"])
    # Without an API key the run fails at the model call but the CLI
    # exits non-zero and prints a clear message rather than a stack trace.
    assert result.exit_code != 0
    combined = result.stdout + (result.stderr or "")
    assert "Run failed" in combined or "Missing credentials" in combined


def test_eval_renders_report_without_api_key() -> None:
    """`python -m app.main eval ...` should produce a full report and exit non-zero."""
    runner = CliRunner()
    result = runner.invoke(
        app, ["eval", "--solution", "solutions/it_incident_resolution"]
    )
    # Without an API key, the report fails the checks but the harness completes.
    assert result.exit_code in (0, 1)
    for case_id in (
        "read_only_investigation",
        "approved_ticket_update",
        "rejected_ticket_update",
        "approved_escalation",
        "approved_notification",
        "invalid_ticket_id",
    ):
        assert case_id in result.stdout


def test_demo_approved_smoke_runs(monkeypatch) -> None:
    """Replace Runner.run with a synthetic implementation so the demo completes offline."""
    from dataclasses import dataclass, field
    from typing import Any

    from app.outputs.incident_outputs import IncidentResolutionOutput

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

    scripted = [
        StubResult(interruptions=[
            StubInterrupt("update_ticket", '{"ticket_id":"INC-1007","comment":"ok"}', "c1")
        ]),
        StubResult(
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
        ),
    ]

    async def fake_run(*_a, **_k):
        return scripted.pop(0)

    monkeypatch.setattr("agents.Runner.run", fake_run)

    runner = CliRunner()
    result = runner.invoke(app, ["demo-approved"])
    assert result.exit_code == 0, result.stdout
    assert "approved_executed" in result.stdout
    assert "update_ticket" in result.stdout


def test_demo_rejected_smoke_runs(monkeypatch) -> None:
    from dataclasses import dataclass, field
    from typing import Any

    from app.outputs.incident_outputs import IncidentResolutionOutput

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

    scripted = [
        StubResult(interruptions=[
            StubInterrupt("update_ticket", '{"ticket_id":"INC-1007","comment":"ok"}', "c1")
        ]),
        StubResult(
            interruptions=[],
            final_output=IncidentResolutionOutput(
                ticket_id="INC-1007",
                summary="x",
                diagnosis="y",
                sop_basis=["SOP-INC-2.3"],
                recommended_action="add status comment",
                action_status="rejected_not_executed",
                tool_actions_taken=[],
            ),
        ),
    ]

    async def fake_run(*_a, **_k):
        return scripted.pop(0)

    monkeypatch.setattr("agents.Runner.run", fake_run)

    runner = CliRunner()
    result = runner.invoke(app, ["demo-rejected"])
    assert result.exit_code == 0, result.stdout
    assert "rejected_not_executed" in result.stdout
    # The mock ticket must NOT have a comment — rejected flows never mutate.
    ticket = mock_ticketing.get_ticket("INC-1007")
    assert ticket["comments"] == []


def test_observability_subscriber_receives_events(tmp_path: Path) -> None:
    """Sanity check the subscriber hook used by the CLI event printer."""
    from app.adapters.observability_adapter import MockObservabilityAdapter

    obs = MockObservabilityAdapter(tmp_path / "e.jsonl", base_context={"solution_id": "s"})
    received: list[dict] = []
    obs.add_subscriber(received.append)
    obs.log_event("run_started", request_id="R1")
    obs.log_event("final_output", request_id="R1", output_type="dict")
    assert [e["event"] for e in received] == ["run_started", "final_output"]


def test_observability_subscriber_errors_are_swallowed(tmp_path: Path) -> None:
    from app.adapters.observability_adapter import MockObservabilityAdapter

    obs = MockObservabilityAdapter(tmp_path / "e.jsonl", base_context={"solution_id": "s"})

    def bad(_record: dict) -> None:
        raise RuntimeError("subscriber bug")

    obs.add_subscriber(bad)
    # Must not raise.
    obs.log_event("x", request_id="R1")
    assert obs.read_events()  # event still landed in the log file
