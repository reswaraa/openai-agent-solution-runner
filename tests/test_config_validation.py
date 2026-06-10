"""Tests for solution.yaml schema and loader validation."""

from __future__ import annotations

import copy
from pathlib import Path

import pytest
import yaml

from app.config_loader import ConfigLoadError, load_solution
from app.schemas import RiskLevel, SolutionConfig

REPO_ROOT = Path(__file__).resolve().parents[1]
SAMPLE_SOLUTION_DIR = REPO_ROOT / "solutions" / "it_incident_resolution"


@pytest.fixture
def sample_config_dict() -> dict:
    with (SAMPLE_SOLUTION_DIR / "solution.yaml").open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def _write_solution(tmp_path: Path, config: dict) -> Path:
    """Materialize a solution directory under tmp_path mirroring all referenced files."""
    sol_dir = tmp_path / "sol"
    sol_dir.mkdir()
    (sol_dir / "solution.yaml").write_text(yaml.safe_dump(config), encoding="utf-8")

    # Mirror every referenced path from the real sample solution so the
    # loader's path existence checks succeed.
    refs: list[str] = []
    refs.append(config["prompt"]["system_prompt_ref"])
    refs.append(config["prompt"]["response_contract_ref"])
    for src in config.get("knowledge", {}).get("sources", []):
        refs.append(src["path"])
    for sub in config.get("subagents", {}).get("agents", []):
        refs.append(sub["system_prompt_ref"])
    refs.append(config["evaluation"]["dataset"])

    for ref in refs:
        target = sol_dir / ref
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("stub\n", encoding="utf-8")
    return sol_dir


def test_sample_solution_loads() -> None:
    loaded = load_solution(SAMPLE_SOLUTION_DIR)
    assert isinstance(loaded.config, SolutionConfig)
    assert loaded.config.solution_id == "it_incident_resolution_copilot"
    assert loaded.config.runtime == "openai_agents_sdk"
    assert loaded.solution_dir == SAMPLE_SOLUTION_DIR.resolve()


def test_tool_risk_to_approval_required_enforced(sample_config_dict: dict) -> None:
    cfg = copy.deepcopy(sample_config_dict)
    # Flip update_ticket's approval_required to false to violate the rule.
    for tool in cfg["tools"]:
        if tool["name"] == "update_ticket":
            tool["approval_required"] = False
    with pytest.raises(Exception) as exc_info:
        SolutionConfig.model_validate(cfg)
    assert "approval_required" in str(exc_info.value)


def test_invalid_runtime_rejected(sample_config_dict: dict, tmp_path: Path) -> None:
    cfg = copy.deepcopy(sample_config_dict)
    cfg["runtime"] = "langgraph"
    sol_dir = _write_solution(tmp_path, cfg)
    with pytest.raises(ConfigLoadError) as exc_info:
        load_solution(sol_dir)
    assert "openai_agents_sdk" in str(exc_info.value)


def test_duplicate_tool_name_rejected(sample_config_dict: dict, tmp_path: Path) -> None:
    cfg = copy.deepcopy(sample_config_dict)
    cfg["tools"].append(
        {
            "name": "get_ticket",
            "adapter": "mock_ticketing",
            "risk": "read_only",
            "approval_required": False,
        }
    )
    sol_dir = _write_solution(tmp_path, cfg)
    with pytest.raises(ConfigLoadError) as exc_info:
        load_solution(sol_dir)
    assert "duplicate tool names" in str(exc_info.value)


def test_unknown_subagent_tool_rejected(sample_config_dict: dict, tmp_path: Path) -> None:
    cfg = copy.deepcopy(sample_config_dict)
    cfg["subagents"]["agents"][0]["tools"].append("does_not_exist")
    sol_dir = _write_solution(tmp_path, cfg)
    with pytest.raises(ConfigLoadError) as exc_info:
        load_solution(sol_dir)
    assert "unknown tools" in str(exc_info.value)


def test_missing_prompt_path_rejected(sample_config_dict: dict, tmp_path: Path) -> None:
    cfg = copy.deepcopy(sample_config_dict)
    cfg["prompt"]["system_prompt_ref"] = "prompts/does_not_exist.md"
    sol_dir = _write_solution(tmp_path, cfg)
    # Remove the missing target if _write_solution stubbed it.
    missing = sol_dir / cfg["prompt"]["system_prompt_ref"]
    if missing.exists():
        missing.unlink()
    with pytest.raises(ConfigLoadError) as exc_info:
        load_solution(sol_dir)
    assert "system_prompt_ref" in str(exc_info.value)


def test_unknown_output_type_rejected(sample_config_dict: dict, tmp_path: Path) -> None:
    cfg = copy.deepcopy(sample_config_dict)
    cfg["output"]["type"] = "NotARealSchema"
    sol_dir = _write_solution(tmp_path, cfg)
    with pytest.raises(ConfigLoadError) as exc_info:
        load_solution(sol_dir)
    assert "NotARealSchema" in str(exc_info.value)


def test_non_snake_case_solution_id_rejected(sample_config_dict: dict) -> None:
    cfg = copy.deepcopy(sample_config_dict)
    cfg["solution_id"] = "IT-Incident-Copilot"
    with pytest.raises(Exception) as exc_info:
        SolutionConfig.model_validate(cfg)
    assert "snake_case" in str(exc_info.value)


def test_subagent_cannot_use_write_tool(sample_config_dict: dict) -> None:
    cfg = copy.deepcopy(sample_config_dict)
    cfg["subagents"]["agents"][0]["tools"].append("update_ticket")
    with pytest.raises(Exception) as exc_info:
        SolutionConfig.model_validate(cfg)
    assert "write-risk" in str(exc_info.value)


def test_risk_enum_round_trip() -> None:
    assert RiskLevel("read_only") is RiskLevel.READ_ONLY
    assert RiskLevel("internal_write") is RiskLevel.INTERNAL_WRITE
    with pytest.raises(ValueError):
        RiskLevel("not_a_risk")


def test_missing_solution_yaml_rejected(tmp_path: Path) -> None:
    with pytest.raises(ConfigLoadError) as exc_info:
        load_solution(tmp_path)
    assert "solution.yaml not found" in str(exc_info.value)
