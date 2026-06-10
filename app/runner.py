"""Runtime that executes a ``BuiltSolution`` with HITL approval handling.

The flow:

1. Call ``Runner.run(agent, input, session=..., context=...)``.
2. Inspect ``result.interruptions``. Each interruption is a
   ``ToolApprovalItem`` describing a tool call the SDK paused on.
3. Decide approve/reject for every interruption using the configured
   :class:`ApprovalDecider` (manual prompt, auto-approve, auto-reject, or
   strict-fail).
4. Apply decisions to ``RunState`` and resume via ``Runner.run(agent, state,
   session=...)`` until the result has no more interruptions.
5. Log every approval request and decision through the observability adapter.

The approval-decision logic is split out so it can be unit-tested without an
LLM call.
"""

from __future__ import annotations

import inspect
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Awaitable, Callable, Protocol

from agents import Runner, RunResult

from app.adapters.observability_adapter import MockObservabilityAdapter
from app.openai_agent_builder import BuiltSolution
from app.schemas import RuntimeContext


class ApprovalMode(str, Enum):
    MANUAL = "manual"
    APPROVE_ALL = "approve_all"
    REJECT_ALL = "reject_all"
    NONE = "none"


class ApprovalDecision(str, Enum):
    APPROVE = "approve"
    REJECT = "reject"


class UnattendedApprovalError(RuntimeError):
    """Raised when ``approval_mode=none`` sees a pending approval request."""


class _ApprovalInterrupt(Protocol):
    """Minimal interface used by the runner — matches ``ToolApprovalItem``."""

    tool_name: str
    arguments: str
    call_id: str


# ---------- decider strategies ----------


class ApprovalDecider:
    """Decide whether each pending approval should be granted."""

    def decide(self, interrupt: _ApprovalInterrupt) -> ApprovalDecision:  # pragma: no cover
        raise NotImplementedError


class _AutoApprover(ApprovalDecider):
    def __init__(self, decision: ApprovalDecision) -> None:
        self._decision = decision

    def decide(self, interrupt: _ApprovalInterrupt) -> ApprovalDecision:
        return self._decision


class _StrictDecider(ApprovalDecider):
    """approval_mode=none: any pending approval aborts the run."""

    def decide(self, interrupt: _ApprovalInterrupt) -> ApprovalDecision:
        raise UnattendedApprovalError(
            f"tool {interrupt.tool_name!r} requires approval but approval_mode=none"
        )


PromptFn = Callable[[_ApprovalInterrupt], str]
"""Returns 'y'/'n' (or 'approve'/'reject'). Anything else is treated as reject."""


class _ManualApprover(ApprovalDecider):
    def __init__(self, prompt_fn: PromptFn | None = None) -> None:
        self._prompt_fn = prompt_fn or _default_console_prompt

    def decide(self, interrupt: _ApprovalInterrupt) -> ApprovalDecision:
        answer = (self._prompt_fn(interrupt) or "").strip().lower()
        if answer in {"y", "yes", "approve", "a"}:
            return ApprovalDecision.APPROVE
        return ApprovalDecision.REJECT


def _default_console_prompt(interrupt: _ApprovalInterrupt) -> str:
    msg = (
        f"\n[approval] tool={interrupt.tool_name} args={interrupt.arguments} "
        f"call_id={interrupt.call_id}\n[approval] approve? (y/N): "
    )
    try:
        return input(msg)
    except EOFError:
        return "n"


def make_decider(
    mode: ApprovalMode | str,
    *,
    prompt_fn: PromptFn | None = None,
) -> ApprovalDecider:
    mode = ApprovalMode(mode)
    if mode is ApprovalMode.APPROVE_ALL:
        return _AutoApprover(ApprovalDecision.APPROVE)
    if mode is ApprovalMode.REJECT_ALL:
        return _AutoApprover(ApprovalDecision.REJECT)
    if mode is ApprovalMode.NONE:
        return _StrictDecider()
    return _ManualApprover(prompt_fn=prompt_fn)


# ---------- approval loop primitive ----------


@dataclass
class ApprovalRecord:
    tool_name: str
    arguments: str
    call_id: str
    decision: ApprovalDecision


def apply_decisions(
    state: Any,
    interrupts: list[Any],
    decider: ApprovalDecider,
    observability: MockObservabilityAdapter | None = None,
) -> list[ApprovalRecord]:
    """Apply ``decider`` to every interruption, mutating ``state`` in place.

    ``state`` only needs to expose ``approve(interrupt)`` and ``reject(interrupt)``
    — the real ``RunState`` does, and the test stub does too. The function is
    intentionally narrow so it stays testable without an LLM call.
    """
    records: list[ApprovalRecord] = []
    for interrupt in interrupts:
        tool_name = getattr(interrupt, "tool_name", "<unknown>")
        arguments = getattr(interrupt, "arguments", "")
        call_id = getattr(interrupt, "call_id", "")
        if observability is not None:
            observability.log_event(
                "approval_requested",
                tool_name=tool_name,
                tool_args=arguments,
                call_id=call_id,
            )
        decision = decider.decide(interrupt)
        if decision is ApprovalDecision.APPROVE:
            state.approve(interrupt)
        else:
            state.reject(interrupt)
        if observability is not None:
            observability.log_event(
                "approval_decision",
                tool_name=tool_name,
                call_id=call_id,
                decision=decision.value,
            )
        records.append(
            ApprovalRecord(
                tool_name=tool_name,
                arguments=arguments,
                call_id=call_id,
                decision=decision,
            )
        )
    return records


# ---------- top-level entry point ----------


@dataclass
class RunOutcome:
    final_output: Any
    approvals: list[ApprovalRecord] = field(default_factory=list)
    request_id: str = ""
    session_id: str = ""
    result: RunResult | None = None


RunnerCallable = Callable[..., Awaitable[RunResult]]
"""Indirection so tests can stub ``Runner.run``."""


async def run_solution(
    built: BuiltSolution,
    *,
    input_text: str,
    session_id: str,
    request_id: str,
    approval_mode: ApprovalMode | str = ApprovalMode.MANUAL,
    context: RuntimeContext | None = None,
    max_turns: int = 10,
    decider: ApprovalDecider | None = None,
    prompt_fn: PromptFn | None = None,
    _runner: RunnerCallable | None = None,
) -> RunOutcome:
    """Run the built solution and drive the approval loop until completion."""
    runner: RunnerCallable = _runner or Runner.run  # type: ignore[assignment]
    decider = decider or make_decider(approval_mode, prompt_fn=prompt_fn)
    session = built.session_factory(session_id)

    mode_value = (
        approval_mode.value if isinstance(approval_mode, ApprovalMode) else approval_mode
    )

    approvals: list[ApprovalRecord] = []
    next_input: Any = input_text

    # Push request_id/session_id onto the SHARED observability adapter so
    # tool wrappers and subagent wrappers — which were built with that
    # adapter — emit events tagged with this run's identifiers.
    with built.observability.push_context(
        request_id=request_id,
        session_id=session_id,
    ) as obs:
        obs.log_event("run_started", approval_mode=mode_value)
        obs.log_event("input_received", input=input_text)

        try:
            first_call = True
            while True:
                # On the FIRST call we pass session + context so the SDK can
                # initialize conversation history and the runtime context. On
                # RESUME we pass only the RunState — it already carries both,
                # and re-passing `session=` would make the SDK re-emit the
                # function call and lose the approval we just recorded on
                # the state (infinite-approval loop). See the SDK's own
                # `RunResult.to_state()` docstring for the canonical pattern.
                if first_call:
                    result = await runner(
                        built.agent,
                        next_input,
                        session=session,
                        context=context,
                        max_turns=max_turns,
                    )
                    first_call = False
                else:
                    result = await runner(
                        built.agent,
                        next_input,
                        max_turns=max_turns,
                    )
                interrupts = list(getattr(result, "interruptions", []) or [])
                if not interrupts:
                    final = result.final_output
                    obs.log_event(
                        "final_output",
                        output_type=type(final).__name__ if final is not None else None,
                    )
                    obs.log_event("run_completed")
                    return RunOutcome(
                        final_output=final,
                        approvals=approvals,
                        request_id=request_id,
                        session_id=session_id,
                        result=result,
                    )

                state = result.to_state()
                records = apply_decisions(state, interrupts, decider, observability=obs)
                approvals.extend(records)
                next_input = state
        except Exception as exc:
            obs.log_event(
                "run_failed",
                error=f"{type(exc).__name__}: {exc}",
            )
            raise
        finally:
            close = getattr(session, "close", None)
            if callable(close):
                maybe_coro = close()
                if inspect.isawaitable(maybe_coro):
                    try:
                        await maybe_coro
                    except Exception:
                        pass
