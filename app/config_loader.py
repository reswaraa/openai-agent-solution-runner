"""Load and validate a solution.yaml file against the schemas.

Responsibilities beyond Pydantic validation:

* Resolve referenced prompt, knowledge, and eval paths relative to the
  solution directory and verify they exist.
* Verify that every output_type referenced by the main agent and subagents
  exists in the local output schema registry.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml
from pydantic import ValidationError

from app.outputs.registry import OUTPUT_SCHEMA_REGISTRY
from app.schemas import SolutionConfig


class ConfigLoadError(ValueError):
    """Raised when solution.yaml fails to load or validate."""


@dataclass
class LoadedSolution:
    config: SolutionConfig
    solution_dir: Path
    config_path: Path


def load_solution(solution_dir: str | Path) -> LoadedSolution:
    """Load and fully validate a solution directory.

    Args:
        solution_dir: Path to a directory that contains `solution.yaml`.

    Raises:
        ConfigLoadError: For any validation failure.
    """
    solution_dir = Path(solution_dir).resolve()
    config_path = solution_dir / "solution.yaml"
    if not config_path.is_file():
        raise ConfigLoadError(f"solution.yaml not found at {config_path}")

    with config_path.open("r", encoding="utf-8") as fh:
        raw = yaml.safe_load(fh)
    if not isinstance(raw, dict):
        raise ConfigLoadError(f"{config_path} did not parse to a mapping")

    try:
        config = SolutionConfig.model_validate(raw)
    except ValidationError as exc:
        raise ConfigLoadError(f"schema validation failed for {config_path}:\n{exc}") from exc

    _validate_paths(config, solution_dir)
    _validate_output_types(config)

    return LoadedSolution(config=config, solution_dir=solution_dir, config_path=config_path)


def _require_relative_path(ref: str, solution_dir: Path, label: str) -> Path:
    candidate = (solution_dir / ref).resolve()
    try:
        candidate.relative_to(solution_dir)
    except ValueError as exc:
        raise ConfigLoadError(
            f"{label} {ref!r} escapes the solution directory ({solution_dir})"
        ) from exc
    if not candidate.exists():
        raise ConfigLoadError(f"{label} not found: {candidate}")
    return candidate


def _validate_paths(config: SolutionConfig, solution_dir: Path) -> None:
    _require_relative_path(config.prompt.system_prompt_ref, solution_dir, "prompt.system_prompt_ref")
    _require_relative_path(
        config.prompt.response_contract_ref, solution_dir, "prompt.response_contract_ref"
    )
    for src in config.knowledge.sources:
        _require_relative_path(src.path, solution_dir, f"knowledge.sources[{src.id}].path")
    for sub in config.subagents.agents:
        _require_relative_path(
            sub.system_prompt_ref, solution_dir, f"subagents[{sub.name}].system_prompt_ref"
        )
    _require_relative_path(config.evaluation.dataset, solution_dir, "evaluation.dataset")


def _validate_output_types(config: SolutionConfig) -> None:
    if config.output.type not in OUTPUT_SCHEMA_REGISTRY:
        known = ", ".join(sorted(OUTPUT_SCHEMA_REGISTRY))
        raise ConfigLoadError(
            f"output.type {config.output.type!r} is not registered; known: {known}"
        )
    for sub in config.subagents.agents:
        if sub.output_type not in OUTPUT_SCHEMA_REGISTRY:
            known = ", ".join(sorted(OUTPUT_SCHEMA_REGISTRY))
            raise ConfigLoadError(
                f"subagent {sub.name!r} output_type {sub.output_type!r} is not "
                f"registered; known: {known}"
            )
