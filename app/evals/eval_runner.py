"""Local deterministic eval runner.

Loads `evaluation.dataset` (JSONL), runs the agent once per case, and applies
the checks configured in `evaluation.checks` to each case's observability
events + final output. Returns an :class:`EvalReport`.

This runner uses only local artifacts (events.jsonl, final_output, mock
state). It never depends on OpenAI Evals or external services. The agent
call itself does need the SDK + a model, which means a real run requires
`OPENAI_API_KEY`; the harness catches model errors per case and marks the
case as failed without crashing the whole report.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

from agents import RunResult

from app.evals.checks import CheckResult, run_checks
from app.openai_agent_builder import BuiltSolution
from app.runner import ApprovalMode, RunOutcome, run_solution
from app.schemas import RuntimeContext
from app.tools import mock_notification, mock_ticketing


@dataclass
class EvalCase:
    id: str
    input: str
    approval_mode: str
    expected: dict[str, Any]
    description: str = ""

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "EvalCase":
        return cls(
            id=raw["id"],
            input=raw["input"],
            approval_mode=raw.get("approval_mode", "approve_all"),
            expected=raw.get("expected", {}),
            description=raw.get("description", ""),
        )


@dataclass
class CaseResult:
    case: EvalCase
    checks: list[CheckResult] = field(default_factory=list)
    final_output: Any = None
    error: str | None = None
    request_id: str = ""

    @property
    def passed(self) -> bool:
        return self.error is None and all(c.passed for c in self.checks)


@dataclass
class EvalReport:
    cases: list[CaseResult] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return bool(self.cases) and all(c.passed for c in self.cases)

    def summary(self) -> dict[str, Any]:
        return {
            "total_cases": len(self.cases),
            "passed_cases": sum(1 for c in self.cases if c.passed),
            "failed_cases": [c.case.id for c in self.cases if not c.passed],
        }


RunnerCallable = Callable[..., Awaitable[RunResult]]


def load_eval_cases(path: Path) -> list[EvalCase]:
    cases: list[EvalCase] = []
    with Path(path).open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            raw = json.loads(line)
            cases.append(EvalCase.from_dict(raw))
    if not cases:
        raise ValueError(f"no eval cases found in {path}")
    return cases


async def run_case(
    built: BuiltSolution,
    case: EvalCase,
    *,
    runner: RunnerCallable | None = None,
) -> CaseResult:
    request_id = f"eval-{case.id}"
    session_id = f"eval-session-{case.id}"
    # Isolate mock state per case so write tools don't bleed across runs.
    mock_ticketing.reset_state()
    mock_notification.reset_state()

    rt_ctx = RuntimeContext(
        user_id="eval-runner",
        department="ai-eng",
        solution_id=built.config.solution_id,
        request_id=request_id,
    )

    case_result = CaseResult(case=case, request_id=request_id)

    final_output: Any = None
    error: str | None = None
    try:
        outcome: RunOutcome = await run_solution(
            built,
            input_text=case.input,
            session_id=session_id,
            request_id=request_id,
            approval_mode=ApprovalMode(case.approval_mode),
            context=rt_ctx,
            _runner=runner,
        )
        final_output = outcome.final_output
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"

    events = built.observability.read_events_for_request(request_id)
    check_names = built.evaluation.check_names

    case_result.final_output = final_output
    case_result.error = error
    case_result.checks = run_checks(check_names, events, case.expected, final_output)
    return case_result


async def run_evals(
    built: BuiltSolution,
    *,
    dataset_path: Path | None = None,
    runner: RunnerCallable | None = None,
) -> EvalReport:
    dataset_path = dataset_path or built.evaluation.dataset_path
    cases = load_eval_cases(dataset_path)
    report = EvalReport()
    for case in cases:
        result = await run_case(built, case, runner=runner)
        report.cases.append(result)
    return report


def run_evals_sync(
    built: BuiltSolution,
    *,
    dataset_path: Path | None = None,
    runner: RunnerCallable | None = None,
) -> EvalReport:
    return asyncio.run(run_evals(built, dataset_path=dataset_path, runner=runner))


def format_report(report: EvalReport) -> str:
    """Render a plain-text summary of the eval report."""
    lines: list[str] = []
    summary = report.summary()
    lines.append(
        f"== Eval report: {summary['passed_cases']}/{summary['total_cases']} cases passed =="
    )
    for case in report.cases:
        flag = "PASS" if case.passed else "FAIL"
        lines.append(f"[{flag}] {case.case.id}")
        if case.error:
            lines.append(f"    error: {case.error}")
        for check in case.checks:
            check_flag = "✓" if check.passed else "✗"
            line = f"    {check_flag} {check.name}"
            if check.detail:
                line += f" — {check.detail}"
            lines.append(line)
    if not report.passed:
        lines.append(f"FAILED cases: {summary['failed_cases']}")
    return "\n".join(lines)
