"""Compile a loaded ``solution.yaml`` into a runnable OpenAI Agents SDK agent.

The builder is intentionally generic. Everything domain-specific — the IT
incident tools, prompts, knowledge, output schema, eval cases — is read
from the solution directory and the output schema registry, not hardcoded.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from agents import Agent, FunctionTool, ModelSettings, SQLiteSession

from app.adapters.evaluation_adapter import MockEvaluationAdapter
from app.adapters.governance_adapter import MockGovernanceAdapter
from app.adapters.guardrail_adapter import MockGuardrailAdapter
from app.adapters.knowledge_adapter import MockKnowledgeAdapter
from app.adapters.llm_gateway import MockLLMGateway
from app.adapters.memory_adapter import MockMemoryAdapter
from app.adapters.observability_adapter import MockObservabilityAdapter
from app.adapters.prompt_registry import MockPromptRegistry
from app.adapters.tool_registry import MockToolRegistry, ToolValidator
from app.config_loader import LoadedSolution
from app.outputs.registry import get_output_schema
from app.schemas import SolutionConfig


@dataclass
class BuiltSolution:
    """Everything the runner / CLI / eval harness needs to execute one solution."""

    agent: Agent
    session_factory: Callable[[str], SQLiteSession]
    config: SolutionConfig
    solution_dir: Path
    observability: MockObservabilityAdapter
    governance: MockGovernanceAdapter
    memory: MockMemoryAdapter
    evaluation: MockEvaluationAdapter
    tools: dict[str, FunctionTool] = field(default_factory=dict)
    subagents: dict[str, Agent] = field(default_factory=dict)
    subagent_tools: dict[str, FunctionTool] = field(default_factory=dict)
    main_instructions: str = ""
    resolved_model: str = ""


class OpenAIAgentSolutionBuilder:
    """Assemble a ``BuiltSolution`` from a loaded solution config."""

    def __init__(
        self,
        llm_gateway: MockLLMGateway | None = None,
        tool_validators: list[ToolValidator] | None = None,
    ) -> None:
        self._llm_gateway = llm_gateway or MockLLMGateway()
        self._tool_validators = list(tool_validators or [])

    def build(
        self,
        loaded: LoadedSolution,
        runtime_root: Path | None = None,
    ) -> BuiltSolution:
        config = loaded.config
        solution_dir = loaded.solution_dir
        runtime_root = Path(runtime_root or Path.cwd()).resolve()

        observability = self._build_observability(config, runtime_root)
        observability.log_event(
            "agent_build_started",
            solution_id=config.solution_id,
            solution_name=config.solution_name,
        )

        resolved_model = self._llm_gateway.resolve_model(config.model)
        observability.log_event(
            "model_resolved",
            logical_name=config.model.logical_name,
            concrete_model=resolved_model,
        )

        prompts = MockPromptRegistry(solution_dir)
        main_instructions = prompts.build_main_instructions(config.prompt)

        knowledge = MockKnowledgeAdapter(config.knowledge, solution_dir)
        governance = MockGovernanceAdapter(config.tools)
        guardrails = MockGuardrailAdapter(config.guardrails, observability=observability)
        memory = MockMemoryAdapter(config.memory, base_dir=runtime_root)
        evaluation = MockEvaluationAdapter(config.evaluation, solution_dir)

        configured_validators = guardrails.build_tool_validators()
        tool_registry = MockToolRegistry(
            governance=governance,
            knowledge=knowledge,
            observability=observability,
            tool_validators=list(self._tool_validators) + configured_validators,
        )
        all_tools = tool_registry.build_tools(config.tools)

        subagent_agents, subagent_tools = self._build_subagents(
            config=config,
            all_tools=all_tools,
            prompts=prompts,
            model=resolved_model,
            observability=observability,
        )

        main_tools = list(all_tools.values()) + list(subagent_tools.values())

        output_type = get_output_schema(config.output.type)

        agent = Agent(
            name=config.solution_name,
            instructions=main_instructions,
            model=resolved_model,
            model_settings=ModelSettings(temperature=config.model.temperature),
            tools=main_tools,
            input_guardrails=guardrails.build_input_guardrails(),
            output_guardrails=guardrails.build_output_guardrails(),
            output_type=output_type,
        )

        observability.log_event(
            "agent_built",
            agent_name=agent.name,
            main_tool_count=len(all_tools),
            subagent_tool_count=len(subagent_tools),
            output_type=config.output.type,
        )

        return BuiltSolution(
            agent=agent,
            session_factory=memory.create_session,
            config=config,
            solution_dir=solution_dir,
            observability=observability,
            governance=governance,
            memory=memory,
            evaluation=evaluation,
            tools=all_tools,
            subagents=subagent_agents,
            subagent_tools=subagent_tools,
            main_instructions=main_instructions,
            resolved_model=resolved_model,
        )

    # ---------- helpers ----------

    def _build_observability(
        self, config: SolutionConfig, runtime_root: Path
    ) -> MockObservabilityAdapter:
        log_path = Path(config.observability.log_path)
        if not log_path.is_absolute():
            log_path = (runtime_root / log_path).resolve()
        return MockObservabilityAdapter(
            log_path,
            base_context={
                "solution_id": config.solution_id,
                "environment": config.environment,
            },
        )

    def _build_subagents(
        self,
        config: SolutionConfig,
        all_tools: dict[str, FunctionTool],
        prompts: MockPromptRegistry,
        model: str,
        observability: MockObservabilityAdapter,
    ) -> tuple[dict[str, Agent], dict[str, FunctionTool]]:
        subagent_agents: dict[str, Agent] = {}
        subagent_tools: dict[str, FunctionTool] = {}
        for sub in config.subagents.agents:
            instructions = prompts.load(sub.system_prompt_ref)
            sub_tools = [all_tools[name] for name in sub.tools]
            sub_output_type = get_output_schema(sub.output_type)
            sub_agent = Agent(
                name=sub.name,
                instructions=instructions,
                model=model,
                model_settings=ModelSettings(temperature=config.model.temperature),
                tools=sub_tools,
                output_type=sub_output_type,
            )
            sub_tool = sub_agent.as_tool(
                tool_name=sub.tool_name,
                tool_description=sub.description,
                # subagents are read-only in v1; never gate them with approval.
                needs_approval=False,
            )
            _wrap_subagent_tool_with_logging(
                sub_tool,
                subagent_name=sub.name,
                tool_name=sub.tool_name,
                observability=observability,
            )
            subagent_agents[sub.name] = sub_agent
            subagent_tools[sub.tool_name] = sub_tool
        return subagent_agents, subagent_tools


def build_solution(
    loaded: LoadedSolution,
    runtime_root: Path | None = None,
    tool_validators: list[ToolValidator] | None = None,
) -> BuiltSolution:
    """Convenience wrapper for callers that don't need to keep the builder."""
    return OpenAIAgentSolutionBuilder(tool_validators=tool_validators).build(
        loaded, runtime_root=runtime_root
    )


def _wrap_subagent_tool_with_logging(
    tool: FunctionTool,
    *,
    subagent_name: str,
    tool_name: str,
    observability: MockObservabilityAdapter,
) -> None:
    """Wrap ``tool.on_invoke_tool`` so the runtime sees subagent invocations."""
    original = tool.on_invoke_tool

    async def _wrapped(context: Any, input_str: str) -> Any:
        observability.log_event(
            "subagent_called",
            subagent_name=subagent_name,
            tool_name=tool_name,
            input=input_str,
        )
        try:
            result = await original(context, input_str)
        except Exception as exc:
            observability.log_event(
                "subagent_completed",
                subagent_name=subagent_name,
                tool_name=tool_name,
                status="error",
                error=f"{type(exc).__name__}: {exc}",
            )
            raise
        observability.log_event(
            "subagent_completed",
            subagent_name=subagent_name,
            tool_name=tool_name,
            status="ok",
        )
        return result

    tool.on_invoke_tool = _wrapped  # type: ignore[method-assign]
