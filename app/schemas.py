"""Pydantic schemas for the solution.yaml contract.

The runtime is config-first. Every domain-specific concern (model, prompts,
knowledge, tools, subagents, guardrails, memory, observability, evals, output
schema) is expressed here so the OpenAI Agents SDK builder can be reused
across solutions without code changes.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SNAKE_CASE_RE = re.compile(r"^[a-z][a-z0-9_]*$")


class RiskLevel(str, Enum):
    READ_ONLY = "read_only"
    DRAFT_ONLY = "draft_only"
    INTERNAL_WRITE = "internal_write"
    INTERNAL_SIDE_EFFECT = "internal_side_effect"
    EXTERNAL_SIDE_EFFECT = "external_side_effect"
    SENSITIVE_ACTION = "sensitive_action"


WRITE_RISKS: frozenset[RiskLevel] = frozenset(
    {
        RiskLevel.INTERNAL_WRITE,
        RiskLevel.INTERNAL_SIDE_EFFECT,
        RiskLevel.EXTERNAL_SIDE_EFFECT,
        RiskLevel.SENSITIVE_ACTION,
    }
)
"""Risk levels that must require approval by default."""


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ModelConfig(_StrictModel):
    logical_name: str
    concrete_model: str
    temperature: float = 0.1

    @field_validator("temperature")
    @classmethod
    def _check_temperature(cls, value: float) -> float:
        if not 0.0 <= value <= 2.0:
            raise ValueError("temperature must be between 0.0 and 2.0")
        return value


class PromptConfig(_StrictModel):
    mode: Literal["local_file"] = "local_file"
    system_prompt_ref: str
    response_contract_ref: str


class KnowledgeSourceConfig(_StrictModel):
    id: str
    type: Literal["mock_rag"] = "mock_rag"
    path: str


class KnowledgeConfig(_StrictModel):
    sources: list[KnowledgeSourceConfig] = Field(default_factory=list)

    @model_validator(mode="after")
    def _unique_source_ids(self) -> KnowledgeConfig:
        ids = [s.id for s in self.sources]
        if len(ids) != len(set(ids)):
            raise ValueError("knowledge.sources ids must be unique")
        return self


class ToolConfig(_StrictModel):
    name: str
    adapter: str
    risk: RiskLevel
    approval_required: bool

    @field_validator("name")
    @classmethod
    def _check_name(cls, value: str) -> str:
        if not SNAKE_CASE_RE.match(value):
            raise ValueError(f"tool name {value!r} must be snake_case")
        return value

    @model_validator(mode="after")
    def _enforce_write_approval(self) -> ToolConfig:
        if self.risk in WRITE_RISKS and not self.approval_required:
            raise ValueError(
                f"tool {self.name!r} has risk={self.risk.value} and must set "
                "approval_required=true"
            )
        return self


class SubagentConfig(_StrictModel):
    name: str
    tool_name: str
    description: str
    system_prompt_ref: str
    tools: list[str] = Field(default_factory=list)
    output_type: str

    @field_validator("tool_name")
    @classmethod
    def _check_tool_name(cls, value: str) -> str:
        if not SNAKE_CASE_RE.match(value):
            raise ValueError(f"subagent tool_name {value!r} must be snake_case")
        return value


class SubagentsConfig(_StrictModel):
    mode: Literal["agents_as_tools"] = "agents_as_tools"
    agents: list[SubagentConfig] = Field(default_factory=list)


class GuardrailsConfig(_StrictModel):
    input: list[str] = Field(default_factory=list)
    output: list[str] = Field(default_factory=list)
    tool: list[str] = Field(default_factory=list)


class SessionMemoryConfig(_StrictModel):
    type: Literal["sqlite"] = "sqlite"
    path: str


class LongTermMemoryConfig(_StrictModel):
    enabled: bool = False


class MemoryConfig(_StrictModel):
    session: SessionMemoryConfig
    long_term: LongTermMemoryConfig = Field(default_factory=LongTermMemoryConfig)


class ObservabilityConfig(_StrictModel):
    openai_tracing: bool = True
    local_jsonl_log: bool = True
    log_path: str


class EvaluationConfig(_StrictModel):
    dataset: str
    checks: list[str] = Field(default_factory=list)


class OutputConfig(_StrictModel):
    type: str


class SolutionConfig(_StrictModel):
    solution_id: str
    solution_name: str
    runtime: str
    environment: str = "prototype"

    model: ModelConfig
    prompt: PromptConfig
    knowledge: KnowledgeConfig = Field(default_factory=KnowledgeConfig)
    tools: list[ToolConfig]
    subagents: SubagentsConfig = Field(default_factory=SubagentsConfig)
    guardrails: GuardrailsConfig = Field(default_factory=GuardrailsConfig)
    memory: MemoryConfig
    observability: ObservabilityConfig
    evaluation: EvaluationConfig
    output: OutputConfig

    @field_validator("solution_id")
    @classmethod
    def _check_solution_id(cls, value: str) -> str:
        if not SNAKE_CASE_RE.match(value):
            raise ValueError(f"solution_id {value!r} must be snake_case")
        return value

    @field_validator("runtime")
    @classmethod
    def _check_runtime(cls, value: str) -> str:
        if value != "openai_agents_sdk":
            raise ValueError(
                f"runtime must be 'openai_agents_sdk' for this prototype, got {value!r}"
            )
        return value

    @model_validator(mode="after")
    def _validate_structure(self) -> SolutionConfig:
        # Unique tool names.
        tool_names = [t.name for t in self.tools]
        duplicates = {n for n in tool_names if tool_names.count(n) > 1}
        if duplicates:
            raise ValueError(f"duplicate tool names: {sorted(duplicates)}")

        # Subagent tool references must exist in the main tool registry.
        tool_name_set = set(tool_names)
        for sub in self.subagents.agents:
            unknown = [t for t in sub.tools if t not in tool_name_set]
            if unknown:
                raise ValueError(
                    f"subagent {sub.name!r} references unknown tools: {unknown}"
                )

        # Unique subagent names + tool_names.
        sub_names = [s.name for s in self.subagents.agents]
        if len(sub_names) != len(set(sub_names)):
            raise ValueError("subagent names must be unique")
        sub_tool_names = [s.tool_name for s in self.subagents.agents]
        if len(sub_tool_names) != len(set(sub_tool_names)):
            raise ValueError("subagent tool_names must be unique")

        # Subagents must be read-only in v1: every referenced tool must have
        # risk read_only or draft_only.
        write_risks = WRITE_RISKS
        tool_by_name = {t.name: t for t in self.tools}
        for sub in self.subagents.agents:
            for tname in sub.tools:
                if tool_by_name[tname].risk in write_risks:
                    raise ValueError(
                        f"subagent {sub.name!r} cannot use write-risk tool "
                        f"{tname!r} in v1"
                    )

        return self


@dataclass
class RuntimeContext:
    """Per-run context passed through Runner.run as the `context` arg."""

    user_id: str
    department: str
    solution_id: str
    request_id: str
    environment: str = "prototype"
