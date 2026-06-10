"""Mock Central AI Kitchen evaluation adapter.

Phase 3 ships a thin wrapper that resolves the dataset path and exposes the
configured check names. Phase 8 implements the real eval runner that reads
the JSONL dataset + the observability log and produces pass/fail results.
"""

from __future__ import annotations

from pathlib import Path

from app.schemas import EvaluationConfig


class MockEvaluationAdapter:
    def __init__(self, evaluation_config: EvaluationConfig, solution_dir: Path) -> None:
        self._config = evaluation_config
        self._solution_dir = Path(solution_dir)

    @property
    def dataset_path(self) -> Path:
        return (self._solution_dir / self._config.dataset).resolve()

    @property
    def check_names(self) -> list[str]:
        return list(self._config.checks)
