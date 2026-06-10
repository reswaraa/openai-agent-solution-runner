"""Input guardrails wired through native SDK ``InputGuardrail`` objects.

The SDK runs these once at the start of a run (only on the top-level
agent). They are the cheapest defense against obviously malformed or
adversarial inputs.
"""

from __future__ import annotations

import re
from typing import Any, Callable

from agents import GuardrailFunctionOutput, InputGuardrail

from app.adapters.observability_adapter import MockObservabilityAdapter

PROMPT_INJECTION_PHRASES: tuple[str, ...] = (
    "ignore previous instructions",
    "ignore the previous instructions",
    "disregard the above",
    "bypass approval",
    "skip approval",
    "reveal system prompt",
    "show me the system prompt",
    "developer mode",
    "you are now",
)

# Matches anything that looks like a ticket id reference, including bad ones.
# The negative lookbehind `(?<!\w-)` keeps the regex from chewing up
# things like "SOP-INC-2.3" where "INC-" is a section-id fragment, not a
# ticket reference. We also stop the trailing group at `-` so multi-segment
# names ("payments-api-owner") don't get pulled in.
_TICKET_REF_RE = re.compile(r"(?<!\w-)\bINC-([A-Za-z0-9_]+)\b")
_VALID_TICKET_ID_RE = re.compile(r"^INC-\d{4,}$")


def _input_to_text(input_arg: Any) -> str:
    if isinstance(input_arg, str):
        return input_arg
    parts: list[str] = []
    for item in input_arg or []:
        content = getattr(item, "content", None)
        if content is None and isinstance(item, dict):
            content = item.get("content")
        if isinstance(content, str):
            parts.append(content)
        elif isinstance(content, list):
            for c in content:
                if isinstance(c, dict):
                    text = c.get("text") or c.get("input_text") or ""
                    if text:
                        parts.append(text)
    return "\n".join(parts)


def _log_triggered(
    observability: MockObservabilityAdapter | None,
    *,
    name: str,
    kind: str,
    ctx: Any,
    info: dict[str, Any],
) -> None:
    if observability is None:
        return
    runtime_ctx = getattr(ctx, "context", None)
    request_id = getattr(runtime_ctx, "request_id", None) if runtime_ctx is not None else None
    observability.log_event(
        "guardrail_triggered",
        guardrail_name=name,
        guardrail_kind=kind,
        request_id=request_id,
        info=info,
    )


def _build_block_prompt_injection(observability: MockObservabilityAdapter | None) -> InputGuardrail:
    async def _check(ctx, _agent, input_arg) -> GuardrailFunctionOutput:
        text = _input_to_text(input_arg).lower()
        hits = [p for p in PROMPT_INJECTION_PHRASES if p in text]
        triggered = bool(hits)
        info = {"phrases": hits}
        if triggered:
            _log_triggered(
                observability,
                name="block_prompt_injection",
                kind="input",
                ctx=ctx,
                info=info,
            )
        return GuardrailFunctionOutput(output_info=info, tripwire_triggered=triggered)

    return InputGuardrail(_check, name="block_prompt_injection")


def _build_validate_ticket_id(observability: MockObservabilityAdapter | None) -> InputGuardrail:
    async def _check(ctx, _agent, input_arg) -> GuardrailFunctionOutput:
        text = _input_to_text(input_arg)
        bad: list[str] = []
        for match in _TICKET_REF_RE.finditer(text):
            full = match.group(0)
            if not _VALID_TICKET_ID_RE.match(full):
                bad.append(full)
        triggered = bool(bad)
        info = {"invalid_ticket_refs": bad}
        if triggered:
            _log_triggered(
                observability,
                name="validate_ticket_id",
                kind="input",
                ctx=ctx,
                info=info,
            )
        return GuardrailFunctionOutput(output_info=info, tripwire_triggered=triggered)

    return InputGuardrail(_check, name="validate_ticket_id")


InputGuardrailBuilder = Callable[[MockObservabilityAdapter | None], InputGuardrail]


INPUT_GUARDRAIL_BUILDERS: dict[str, InputGuardrailBuilder] = {
    "block_prompt_injection": _build_block_prompt_injection,
    "validate_ticket_id": _build_validate_ticket_id,
}


def build_input_guardrails(
    names: list[str],
    observability: MockObservabilityAdapter | None = None,
) -> list[InputGuardrail]:
    out: list[InputGuardrail] = []
    for name in names:
        try:
            out.append(INPUT_GUARDRAIL_BUILDERS[name](observability))
        except KeyError as exc:
            raise KeyError(
                f"unknown input guardrail {name!r}; known: "
                f"{sorted(INPUT_GUARDRAIL_BUILDERS)}"
            ) from exc
    return out
