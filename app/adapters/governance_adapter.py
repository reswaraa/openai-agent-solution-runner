"""Mock Central AI Kitchen governance adapter.

Owns the approval decision for every configured tool. The schema layer
(Phase 1) already refuses to load a config where a write-risk tool is
flagged ``approval_required: false``; this adapter exposes the decision at
runtime so the SDK can wire it into ``function_tool(..., needs_approval=...)``.
"""

from __future__ import annotations

from typing import Any, Awaitable, Callable

from app.schemas import RiskLevel, ToolConfig, WRITE_RISKS


class UnknownToolError(KeyError):
    """Raised when governance is asked about a tool that isn't configured."""


class MockGovernanceAdapter:
    def __init__(self, tools_config: list[ToolConfig]) -> None:
        self._policy: dict[str, tuple[RiskLevel, bool]] = {
            t.name: (t.risk, t.approval_required) for t in tools_config
        }

    def policy_for(self, tool_name: str) -> tuple[RiskLevel, bool]:
        try:
            return self._policy[tool_name]
        except KeyError as exc:
            raise UnknownToolError(tool_name) from exc

    def risk(self, tool_name: str) -> RiskLevel:
        return self.policy_for(tool_name)[0]

    def requires_approval(
        self,
        tool_name: str,
        params: dict[str, Any] | None = None,
        context: Any | None = None,
    ) -> bool:
        risk, approval_required = self.policy_for(tool_name)
        # Be defensive: any write-risk tool requires approval even if the
        # config tries to skip it. (Phase 1 enforces this at load time, but
        # we belt-and-brace here in case governance is constructed manually.)
        return approval_required or risk in WRITE_RISKS

    def make_approval_callable(
        self, tool_name: str
    ) -> Callable[[Any, dict[str, Any], str], Awaitable[bool]]:
        """Return an async callable matching the SDK's ``needs_approval`` shape."""
        requires_approval = self.requires_approval(tool_name)

        async def _needs_approval(_ctx: Any, params: dict[str, Any], _call_id: str) -> bool:
            return requires_approval

        return _needs_approval
