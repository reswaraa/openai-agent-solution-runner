"""Mock Central AI Kitchen guardrail adapter.

Translates the names referenced in ``solution.yaml`` into:

* native SDK ``InputGuardrail`` / ``OutputGuardrail`` instances (run by
  ``Runner.run`` automatically), and
* tool validator callables (consumed by ``MockToolRegistry``).

The output guardrails close over the observability adapter so the
``no_fake_action_claims`` check can read this run's events.
"""

from __future__ import annotations

from typing import Any, Callable

from agents import InputGuardrail, OutputGuardrail

from app.adapters.observability_adapter import MockObservabilityAdapter
from app.guardrails.input_guardrails import build_input_guardrails
from app.guardrails.output_guardrails import build_output_guardrails
from app.guardrails.tool_validators import build_tool_validators
from app.schemas import GuardrailsConfig

ToolValidator = Callable[[str, dict[str, Any]], None]


class MockGuardrailAdapter:
    def __init__(
        self,
        guardrails_config: GuardrailsConfig,
        observability: MockObservabilityAdapter | None = None,
    ) -> None:
        self._config = guardrails_config
        self._observability = observability

    @property
    def config(self) -> GuardrailsConfig:
        return self._config

    def build_input_guardrails(self) -> list[InputGuardrail]:
        return build_input_guardrails(list(self._config.input), self._observability)

    def build_output_guardrails(self) -> list[OutputGuardrail]:
        return build_output_guardrails(list(self._config.output), self._observability)

    def build_tool_validators(self) -> list[ToolValidator]:
        return build_tool_validators(list(self._config.tool))

    def tool_validator_names(self) -> list[str]:
        return list(self._config.tool)
