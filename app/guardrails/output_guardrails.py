"""Output guardrails wired through native SDK ``OutputGuardrail`` objects.

Three checks ship in v1:

* ``require_action_status`` — final output's ``action_status`` is in the
  allowed set. The Pydantic ``Literal`` already enforces this on parse,
  but we still gate it here for non-Pydantic outputs (and as belt-and-brace).
* ``no_fake_action_claims`` — the output may not claim an action executed
  unless the observability log shows a matching ``action_executed`` event
  for this run.
* ``require_sop_basis`` — if the output proposes a real recommended action,
  ``sop_basis`` must reference at least one SOP section.

The ``no_fake_action_claims`` guardrail closes over the
``MockObservabilityAdapter`` so it can read this run's events. It filters
events by ``request_id`` carried in ``RuntimeContext`` (passed to
``Runner.run`` as the ``context`` arg).
"""

from __future__ import annotations

from typing import Any, Callable

from agents import GuardrailFunctionOutput, OutputGuardrail

from app.adapters.observability_adapter import MockObservabilityAdapter

ALLOWED_ACTION_STATUSES = frozenset(
    {
        "not_required",
        "drafted_only",
        "approval_requested",
        "approved_executed",
        "rejected_not_executed",
        "failed",
    }
)
EXECUTED_STATUSES = frozenset({"approved_executed"})
NOT_EXECUTED_STATUSES = frozenset(
    {"rejected_not_executed", "not_required", "drafted_only", "approval_requested"}
)


def _get_attr(output: Any, name: str, default: Any = None) -> Any:
    if isinstance(output, dict):
        return output.get(name, default)
    return getattr(output, name, default)


def _request_id(ctx: Any) -> str | None:
    runtime_ctx = getattr(ctx, "context", None) if ctx is not None else None
    return getattr(runtime_ctx, "request_id", None) if runtime_ctx is not None else None


def _build_require_action_status() -> OutputGuardrail:
    async def _check(_ctx, _agent, output) -> GuardrailFunctionOutput:
        status = _get_attr(output, "action_status")
        ok = isinstance(status, str) and status in ALLOWED_ACTION_STATUSES
        return GuardrailFunctionOutput(
            output_info={"action_status": status, "allowed": sorted(ALLOWED_ACTION_STATUSES)},
            tripwire_triggered=not ok,
        )

    return OutputGuardrail(_check, name="require_action_status")


def _build_require_sop_basis() -> OutputGuardrail:
    async def _check(_ctx, _agent, output) -> GuardrailFunctionOutput:
        status = _get_attr(output, "action_status")
        recommended = (_get_attr(output, "recommended_action", "") or "").strip()
        sop_basis = _get_attr(output, "sop_basis", []) or []
        # Only enforce when there is a real recommendation that goes beyond
        # "no action required".
        needs_basis = bool(recommended) and status != "not_required"
        triggered = needs_basis and not sop_basis
        return GuardrailFunctionOutput(
            output_info={
                "recommended_action": recommended,
                "sop_basis": list(sop_basis),
                "needs_basis": needs_basis,
            },
            tripwire_triggered=triggered,
        )

    return OutputGuardrail(_check, name="require_sop_basis")


def _build_no_fake_action_claims(observability: MockObservabilityAdapter) -> OutputGuardrail:
    async def _check(ctx, _agent, output) -> GuardrailFunctionOutput:
        status = _get_attr(output, "action_status")
        request_id = _request_id(ctx)
        events = observability.read_events()
        if request_id is not None:
            events = [e for e in events if e.get("request_id") == request_id]
        executed_tools = [
            e.get("tool_name") for e in events if e.get("event") == "action_executed"
        ]
        any_executed = bool(executed_tools)
        triggered = False
        info: dict[str, Any] = {
            "action_status": status,
            "executed_tools": executed_tools,
        }
        if status in EXECUTED_STATUSES and not any_executed:
            triggered = True
            info["reason"] = "claimed executed without matching action_executed event"
        elif status in NOT_EXECUTED_STATUSES and any_executed:
            triggered = True
            info["reason"] = "claimed not-executed but tool actually executed"
        return GuardrailFunctionOutput(output_info=info, tripwire_triggered=triggered)

    return OutputGuardrail(_check, name="no_fake_action_claims")


OutputGuardrailBuilder = Callable[[MockObservabilityAdapter | None], OutputGuardrail]


OUTPUT_GUARDRAIL_BUILDERS: dict[str, OutputGuardrailBuilder] = {
    "require_action_status": lambda _obs: _build_require_action_status(),
    "require_sop_basis": lambda _obs: _build_require_sop_basis(),
    "no_fake_action_claims": lambda obs: _build_no_fake_action_claims(obs),
}


def build_output_guardrails(
    names: list[str],
    observability: MockObservabilityAdapter | None,
) -> list[OutputGuardrail]:
    out: list[OutputGuardrail] = []
    for name in names:
        builder = OUTPUT_GUARDRAIL_BUILDERS.get(name)
        if builder is None:
            raise KeyError(
                f"unknown output guardrail {name!r}; known: "
                f"{sorted(OUTPUT_GUARDRAIL_BUILDERS)}"
            )
        if name == "no_fake_action_claims" and observability is None:
            raise ValueError(
                "no_fake_action_claims guardrail requires an observability adapter"
            )
        out.append(builder(observability))
    return out
