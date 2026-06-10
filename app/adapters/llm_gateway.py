"""Mock Central AI Kitchen LLM gateway.

Maps a logical model name (what the solution.yaml expresses) to a concrete
OpenAI model id (what the SDK actually calls). The real Central AI Kitchen
gateway will eventually own routing, fallback, and cost policy; in v1 we
just resolve the string.
"""

from __future__ import annotations

from app.schemas import ModelConfig


class MockLLMGateway:
    DEFAULT_MAP: dict[str, str] = {
        "default_reasoning_model": "gpt-4.1-mini",
        "fast_model": "gpt-4.1-nano",
        "deep_reasoning_model": "gpt-4.1",
    }

    def resolve_model(self, model_config: ModelConfig) -> str:
        if model_config.concrete_model:
            return model_config.concrete_model
        return self.DEFAULT_MAP.get(model_config.logical_name, "gpt-4.1-mini")
