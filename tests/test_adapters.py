"""Tests for the mock Central AI Kitchen adapter layer."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from agents import FunctionTool
from agents.tool_context import ToolContext

from app.adapters.evaluation_adapter import MockEvaluationAdapter
from app.adapters.governance_adapter import (
    MockGovernanceAdapter,
    UnknownToolError,
)
from app.adapters.guardrail_adapter import MockGuardrailAdapter
from app.adapters.knowledge_adapter import MockKnowledgeAdapter
from app.adapters.llm_gateway import MockLLMGateway
from app.adapters.memory_adapter import MockMemoryAdapter
from app.adapters.observability_adapter import MockObservabilityAdapter
from app.adapters.prompt_registry import MockPromptRegistry
from app.adapters.tool_registry import MockToolRegistry
from app.config_loader import load_solution
from app.schemas import ModelConfig, RiskLevel
from app.tools import mock_notification, mock_ticketing

REPO_ROOT = Path(__file__).resolve().parents[1]
SAMPLE_SOLUTION_DIR = REPO_ROOT / "solutions" / "it_incident_resolution"


@pytest.fixture(autouse=True)
def _reset_mock_state() -> None:
    mock_ticketing.reset_state()
    mock_notification.reset_state()


@pytest.fixture
def loaded_solution():
    return load_solution(SAMPLE_SOLUTION_DIR)


# ---------- LLM gateway ----------


def test_llm_gateway_prefers_concrete_model() -> None:
    gw = MockLLMGateway()
    cfg = ModelConfig(
        logical_name="default_reasoning_model",
        concrete_model="gpt-4.1-mini",
        temperature=0.1,
    )
    assert gw.resolve_model(cfg) == "gpt-4.1-mini"


def test_llm_gateway_falls_back_to_logical_map() -> None:
    gw = MockLLMGateway()
    cfg = ModelConfig(
        logical_name="default_reasoning_model",
        concrete_model="",
        temperature=0.1,
    )
    assert gw.resolve_model(cfg) == "gpt-4.1-mini"


# ---------- prompt registry ----------


def test_prompt_registry_loads_main_instructions(loaded_solution) -> None:
    reg = MockPromptRegistry(loaded_solution.solution_dir)
    text = reg.build_main_instructions(loaded_solution.config.prompt)
    assert text
    assert "Response contract" in text


# ---------- knowledge adapter ----------


def test_knowledge_adapter_exposes_store(loaded_solution) -> None:
    adapter = MockKnowledgeAdapter(loaded_solution.config.knowledge, loaded_solution.solution_dir)
    hits = adapter.store.search_sop("cache saturation")
    assert hits


# ---------- governance ----------


def test_governance_requires_approval_for_write_tools(loaded_solution) -> None:
    gov = MockGovernanceAdapter(loaded_solution.config.tools)
    assert gov.requires_approval("update_ticket") is True
    assert gov.requires_approval("escalate_ticket") is True
    assert gov.requires_approval("notify_team") is True


def test_governance_does_not_require_approval_for_reads(loaded_solution) -> None:
    gov = MockGovernanceAdapter(loaded_solution.config.tools)
    for name in (
        "get_ticket",
        "search_sop",
        "search_service_catalog",
        "search_similar_incidents",
        "draft_ticket_update",
    ):
        assert gov.requires_approval(name) is False, name


def test_governance_unknown_tool_raises(loaded_solution) -> None:
    gov = MockGovernanceAdapter(loaded_solution.config.tools)
    with pytest.raises(UnknownToolError):
        gov.requires_approval("not_a_tool")


def test_governance_approval_callable_returns_bool(loaded_solution) -> None:
    gov = MockGovernanceAdapter(loaded_solution.config.tools)
    cb = gov.make_approval_callable("update_ticket")
    assert asyncio.run(cb(None, {"ticket_id": "INC-1007", "comment": "x"}, "call_1")) is True
    cb_r = gov.make_approval_callable("get_ticket")
    assert asyncio.run(cb_r(None, {"ticket_id": "INC-1007"}, "call_2")) is False


def test_governance_risk_lookup(loaded_solution) -> None:
    gov = MockGovernanceAdapter(loaded_solution.config.tools)
    assert gov.risk("update_ticket") is RiskLevel.INTERNAL_WRITE
    assert gov.risk("get_ticket") is RiskLevel.READ_ONLY


# ---------- memory ----------


def test_memory_adapter_creates_session(tmp_path: Path, loaded_solution) -> None:
    # Override session path into tmp so we don't pollute the repo .runtime.
    cfg = loaded_solution.config.memory.model_copy(deep=True)
    cfg.session.path = str(tmp_path / "sessions.db")
    mem = MockMemoryAdapter(cfg)
    session = mem.create_session("session-001")
    assert session is not None
    assert mem.db_path.parent.exists()


# ---------- observability ----------


def test_observability_writes_jsonl(tmp_path: Path) -> None:
    log_path = tmp_path / "logs" / "events.jsonl"
    obs = MockObservabilityAdapter(log_path, base_context={"solution_id": "x", "request_id": "REQ-1"})
    obs.log_event("run_started", input="hello")
    obs.log_event("tool_called", tool_name="get_ticket", args={"ticket_id": "INC-1007"})
    events = obs.read_events()
    assert len(events) == 2
    assert events[0]["event"] == "run_started"
    assert events[0]["solution_id"] == "x"
    assert events[1]["tool_name"] == "get_ticket"
    # Every event has a timestamp.
    assert all("timestamp" in e for e in events)
    # File is valid JSONL.
    raw = log_path.read_text(encoding="utf-8").strip().splitlines()
    for line in raw:
        json.loads(line)


def test_observability_with_context_overlays_fields(tmp_path: Path) -> None:
    obs = MockObservabilityAdapter(tmp_path / "events.jsonl", base_context={"a": 1})
    child = obs.with_context(b=2)
    child.log_event("x")
    obs.log_event("y")
    events = child.read_events()
    assert events[0]["a"] == 1 and events[0]["b"] == 2
    assert events[1]["a"] == 1 and "b" not in events[1]


# ---------- evaluation ----------


def test_evaluation_adapter_resolves_dataset_path(loaded_solution) -> None:
    ev = MockEvaluationAdapter(loaded_solution.config.evaluation, loaded_solution.solution_dir)
    assert ev.dataset_path.exists()
    assert "required_read_tools_called" in ev.check_names


# ---------- guardrail skeleton ----------


def test_guardrail_adapter_builds_configured_guardrails(loaded_solution, tmp_path: Path) -> None:
    obs = MockObservabilityAdapter(tmp_path / "events.jsonl")
    g = MockGuardrailAdapter(loaded_solution.config.guardrails, observability=obs)
    input_guards = g.build_input_guardrails()
    output_guards = g.build_output_guardrails()
    tool_validators = g.build_tool_validators()
    assert {ig.name for ig in input_guards} >= {"block_prompt_injection", "validate_ticket_id"}
    assert {og.name for og in output_guards} >= {
        "require_action_status",
        "no_fake_action_claims",
        "require_sop_basis",
    }
    assert len(tool_validators) >= 3
    assert "validate_ticket_id" in g.tool_validator_names()


# ---------- tool registry ----------


@pytest.fixture
def tool_registry(loaded_solution, tmp_path: Path) -> MockToolRegistry:
    gov = MockGovernanceAdapter(loaded_solution.config.tools)
    knowledge = MockKnowledgeAdapter(
        loaded_solution.config.knowledge, loaded_solution.solution_dir
    )
    obs = MockObservabilityAdapter(
        tmp_path / "events.jsonl",
        base_context={"solution_id": loaded_solution.config.solution_id, "request_id": "REQ-T"},
    )
    return MockToolRegistry(governance=gov, knowledge=knowledge, observability=obs)


def test_tool_registry_builds_all_configured_tools(
    loaded_solution, tool_registry: MockToolRegistry
) -> None:
    tools = tool_registry.build_tools(loaded_solution.config.tools)
    assert set(tools.keys()) == {t.name for t in loaded_solution.config.tools}
    for tool in tools.values():
        assert isinstance(tool, FunctionTool)


def _tool_context(tool_name: str, payload: dict) -> ToolContext:
    return ToolContext(
        context=None,
        tool_name=tool_name,
        tool_call_id=f"call-{tool_name}",
        tool_arguments=json.dumps(payload),
    )


def test_tool_registry_get_ticket_runs_and_logs(
    loaded_solution, tool_registry: MockToolRegistry, tmp_path: Path
) -> None:
    tools = tool_registry.build_tools(loaded_solution.config.tools)
    get_ticket_tool = tools["get_ticket"]

    payload = {"ticket_id": "INC-1007"}
    ctx = _tool_context("get_ticket", payload)
    result = asyncio.run(get_ticket_tool.on_invoke_tool(ctx, json.dumps(payload)))
    assert "INC-1007" in str(result)

    log_path = tmp_path / "events.jsonl"
    events = [json.loads(line) for line in log_path.read_text().splitlines() if line.strip()]
    event_types = [e["event"] for e in events]
    assert "tool_called" in event_types
    assert "tool_result" in event_types
    # read_only must NOT emit an action_executed event.
    assert "action_executed" not in event_types


def test_tool_registry_update_ticket_logs_action_executed(
    loaded_solution, tool_registry: MockToolRegistry, tmp_path: Path
) -> None:
    tools = tool_registry.build_tools(loaded_solution.config.tools)
    update_tool = tools["update_ticket"]

    payload = {"ticket_id": "INC-1007", "comment": "ok"}
    ctx = _tool_context("update_ticket", payload)
    asyncio.run(update_tool.on_invoke_tool(ctx, json.dumps(payload)))

    events = [
        json.loads(line)
        for line in (tmp_path / "events.jsonl").read_text().splitlines()
        if line.strip()
    ]
    event_types = [e["event"] for e in events]
    assert "action_executed" in event_types


def test_tool_registry_validator_blocks_call(
    loaded_solution, tool_registry: MockToolRegistry
) -> None:
    def reject_all(name: str, params: dict) -> None:
        if name == "update_ticket":
            raise ValueError("validator rejection")

    tool_registry.add_validator(reject_all)
    tools = tool_registry.build_tools(loaded_solution.config.tools)
    update_tool = tools["update_ticket"]

    payload = {"ticket_id": "INC-1007", "comment": "x"}
    ctx = _tool_context("update_ticket", payload)
    # The SDK's on_invoke_tool returns the validation error string rather than
    # raising; that's fine — the action should not have mutated state.
    asyncio.run(update_tool.on_invoke_tool(ctx, json.dumps(payload)))
    ticket = mock_ticketing.get_ticket("INC-1007")
    assert ticket["comments"] == []
