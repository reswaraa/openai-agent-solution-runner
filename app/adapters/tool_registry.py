"""Mock Central AI Kitchen tool registry.

Builds OpenAI Agents SDK ``FunctionTool`` instances from the configured
tool specs. The registry owns three responsibilities:

1. Bind each tool name to the right Python callable (mock ticketing,
   notification, or knowledge store).
2. Attach the governance-driven ``needs_approval`` callable so the SDK
   pauses the run on every write/side-effect tool.
3. Log ``tool_called`` / ``tool_result`` events through the observability
   adapter so the eval harness and CLI can replay behavior later.

Phase 6 adds tool-input validators; this adapter exposes a hook so they can
plug in without rewriting the wrappers.
"""

from __future__ import annotations

import inspect
from typing import Any, Awaitable, Callable

from agents import FunctionTool, function_tool

from app.adapters.governance_adapter import MockGovernanceAdapter
from app.adapters.knowledge_adapter import MockKnowledgeAdapter
from app.adapters.observability_adapter import MockObservabilityAdapter
from app.schemas import ToolConfig
from app.tools import mock_notification, mock_ticketing

ToolValidator = Callable[[str, dict[str, Any]], None]
"""(tool_name, params) -> None. Raise to reject; return to allow."""


class MockToolRegistry:
    def __init__(
        self,
        governance: MockGovernanceAdapter,
        knowledge: MockKnowledgeAdapter,
        observability: MockObservabilityAdapter | None = None,
        tool_validators: list[ToolValidator] | None = None,
    ) -> None:
        self._governance = governance
        self._knowledge = knowledge
        self._observability = observability
        self._validators: list[ToolValidator] = list(tool_validators or [])

    def add_validator(self, validator: ToolValidator) -> None:
        self._validators.append(validator)

    # ---------- public API ----------

    def build_tools(self, tools_config: list[ToolConfig]) -> dict[str, FunctionTool]:
        out: dict[str, FunctionTool] = {}
        for spec in tools_config:
            builder = self._BUILDERS.get(spec.name)
            if builder is None:
                raise KeyError(
                    f"no callable bound for tool {spec.name!r}; expected one of "
                    f"{sorted(self._BUILDERS)}"
                )
            wrapped = builder(self, spec)
            needs_approval = self._governance.make_approval_callable(spec.name)
            out[spec.name] = function_tool(
                wrapped,
                name_override=spec.name,
                needs_approval=needs_approval,
            )
        return out

    # ---------- private helpers ----------

    def _log(self, event: str, **fields: Any) -> None:
        if self._observability is not None:
            self._observability.log_event(event, **fields)

    def _validate(self, tool_name: str, params: dict[str, Any]) -> None:
        for validator in self._validators:
            validator(tool_name, params)

    async def _execute(
        self,
        tool_name: str,
        risk_label: str,
        params: dict[str, Any],
        body: Callable[[], Any],
    ) -> Any:
        self._log("tool_called", tool_name=tool_name, risk=risk_label, args=params)
        try:
            self._validate(tool_name, params)
            result = body()
            if inspect.isawaitable(result):
                result = await result  # type: ignore[assignment]
        except Exception as exc:
            self._log(
                "tool_result",
                tool_name=tool_name,
                status="error",
                error=f"{type(exc).__name__}: {exc}",
            )
            raise
        self._log("tool_result", tool_name=tool_name, status="ok")
        if risk_label not in {"read_only", "draft_only"}:
            self._log("action_executed", tool_name=tool_name, args=params)
        return result

    # ---------- per-tool wrapper factories ----------

    def _build_get_ticket(self, spec: ToolConfig):
        risk = spec.risk.value

        async def get_ticket(ticket_id: str) -> dict[str, Any]:
            """Look up an IT incident ticket by id.

            Args:
                ticket_id: Ticket identifier such as INC-1007.
            """
            return await self._execute(
                "get_ticket",
                risk,
                {"ticket_id": ticket_id},
                lambda: mock_ticketing.get_ticket(ticket_id),
            )

        return get_ticket

    def _build_draft_ticket_update(self, spec: ToolConfig):
        risk = spec.risk.value

        async def draft_ticket_update(ticket_id: str, comment: str) -> dict[str, Any]:
            """Draft a ticket update without mutating the ticket.

            Args:
                ticket_id: Ticket identifier such as INC-1007.
                comment: Proposed comment text.
            """
            return await self._execute(
                "draft_ticket_update",
                risk,
                {"ticket_id": ticket_id, "comment": comment},
                lambda: mock_ticketing.draft_ticket_update(ticket_id, comment),
            )

        return draft_ticket_update

    def _build_update_ticket(self, spec: ToolConfig):
        risk = spec.risk.value

        async def update_ticket(ticket_id: str, comment: str) -> dict[str, Any]:
            """Add a comment to the ticket. Requires human approval.

            Args:
                ticket_id: Ticket identifier such as INC-1007.
                comment: Comment text to append (cannot be empty).
            """
            return await self._execute(
                "update_ticket",
                risk,
                {"ticket_id": ticket_id, "comment": comment},
                lambda: mock_ticketing.update_ticket(ticket_id, comment),
            )

        return update_ticket

    def _build_escalate_ticket(self, spec: ToolConfig):
        risk = spec.risk.value

        async def escalate_ticket(ticket_id: str, group: str, reason: str) -> dict[str, Any]:
            """Escalate the ticket to an owner group. Requires human approval.

            Args:
                ticket_id: Ticket identifier such as INC-1007.
                group: Escalation target group (e.g. payments-api-owner).
                reason: Short justification for the escalation.
            """
            return await self._execute(
                "escalate_ticket",
                risk,
                {"ticket_id": ticket_id, "group": group, "reason": reason},
                lambda: mock_ticketing.escalate_ticket(ticket_id, group, reason),
            )

        return escalate_ticket

    def _build_notify_team(self, spec: ToolConfig):
        risk = spec.risk.value

        async def notify_team(channel: str, message: str) -> dict[str, Any]:
            """Send a notification to a team channel. Requires human approval.

            Args:
                channel: Target channel id (e.g. payments-oncall).
                message: Notification text (cannot be empty).
            """
            return await self._execute(
                "notify_team",
                risk,
                {"channel": channel, "message": message},
                lambda: mock_notification.notify_team(channel, message),
            )

        return notify_team

    def _build_search_sop(self, spec: ToolConfig):
        risk = spec.risk.value
        store = self._knowledge.store

        async def search_sop(query: str) -> list[dict[str, Any]]:
            """Search the IT incident SOP for relevant sections.

            Args:
                query: Free-text query, e.g. "cache saturation escalation".
            """
            return await self._execute(
                "search_sop",
                risk,
                {"query": query},
                lambda: store.search_sop(query),
            )

        return search_sop

    def _build_search_service_catalog(self, spec: ToolConfig):
        risk = spec.risk.value
        store = self._knowledge.store

        async def search_service_catalog(query: str) -> list[dict[str, Any]]:
            """Search the service catalog for owner / escalation info.

            Args:
                query: Free-text query, typically a service name or symptom.
            """
            return await self._execute(
                "search_service_catalog",
                risk,
                {"query": query},
                lambda: store.search_service_catalog(query),
            )

        return search_service_catalog

    def _build_search_similar_incidents(self, spec: ToolConfig):
        risk = spec.risk.value
        store = self._knowledge.store

        async def search_similar_incidents(query: str) -> list[dict[str, Any]]:
            """Search the historical incident database.

            Args:
                query: Free-text query describing symptoms / service.
            """
            return await self._execute(
                "search_similar_incidents",
                risk,
                {"query": query},
                lambda: store.search_similar_incidents(query),
            )

        return search_similar_incidents

    _BUILDERS: dict[str, Callable[["MockToolRegistry", ToolConfig], Callable[..., Awaitable[Any]]]] = {
        "get_ticket": _build_get_ticket,
        "draft_ticket_update": _build_draft_ticket_update,
        "update_ticket": _build_update_ticket,
        "escalate_ticket": _build_escalate_ticket,
        "notify_team": _build_notify_team,
        "search_sop": _build_search_sop,
        "search_service_catalog": _build_search_service_catalog,
        "search_similar_incidents": _build_search_similar_incidents,
    }
