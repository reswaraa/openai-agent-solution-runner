"""Mock Central AI Kitchen guardrail adapter.

Phase 3 ships a skeleton. The Phase 6 work fills in real input/output
guardrails (or the wrapper-validator fallback if the SDK guardrail API is
too tight) and the tool validators referenced in solution.yaml.
"""

from __future__ import annotations

from app.schemas import GuardrailsConfig


class MockGuardrailAdapter:
    def __init__(self, guardrails_config: GuardrailsConfig) -> None:
        self._config = guardrails_config

    @property
    def config(self) -> GuardrailsConfig:
        return self._config

    def build_input_guardrails(self) -> list:
        # Filled in Phase 6.
        return []

    def build_output_guardrails(self) -> list:
        # Filled in Phase 6.
        return []

    def tool_validator_names(self) -> list[str]:
        return list(self._config.tool)
