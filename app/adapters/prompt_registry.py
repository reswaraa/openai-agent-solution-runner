"""Mock Central AI Kitchen prompt registry.

Loads Markdown prompts from the solution directory. The system prompt and
response contract get joined into the main agent's instructions; subagent
prompts are loaded individually by name.
"""

from __future__ import annotations

from pathlib import Path

from app.schemas import PromptConfig


class MockPromptRegistry:
    def __init__(self, solution_dir: Path) -> None:
        self._solution_dir = Path(solution_dir)

    def _read(self, ref: str) -> str:
        path = (self._solution_dir / ref).resolve()
        return path.read_text(encoding="utf-8").strip()

    def load(self, ref: str) -> str:
        return self._read(ref)

    def build_main_instructions(self, prompt_config: PromptConfig) -> str:
        system = self._read(prompt_config.system_prompt_ref)
        contract = self._read(prompt_config.response_contract_ref)
        return f"{system}\n\n# Response contract\n\n{contract}".strip()
