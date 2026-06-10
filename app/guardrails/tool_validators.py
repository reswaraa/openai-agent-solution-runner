"""Tool-level validators wired into ``MockToolRegistry``.

Each validator is a callable ``(tool_name, params) -> None`` that raises a
``ToolValidationError`` to reject the call. The tool registry surfaces the
exception as a tool error to the SDK, which means the underlying mock
callable never runs — so mock state stays untouched on a rejected call.
"""

from __future__ import annotations

import re
from typing import Any, Callable

TICKET_ID_RE = re.compile(r"^INC-\d{4,}$")
ALLOWED_ESCALATION_GROUPS = frozenset(
    {"payments-api-owner", "platform-oncall", "incident-manager"}
)

TICKET_TOOLS = frozenset(
    {"get_ticket", "draft_ticket_update", "update_ticket", "escalate_ticket"}
)
COMMENT_TOOLS = frozenset({"draft_ticket_update", "update_ticket"})


class ToolValidationError(ValueError):
    """Raised when a tool validator rejects the proposed call."""


def validate_ticket_id(tool_name: str, params: dict[str, Any]) -> None:
    if tool_name not in TICKET_TOOLS:
        return
    raw = params.get("ticket_id")
    if not isinstance(raw, str) or not TICKET_ID_RE.match(raw):
        raise ToolValidationError(
            f"ticket_id must match INC-#### (got {raw!r}) for tool {tool_name!r}"
        )


def block_empty_ticket_update(tool_name: str, params: dict[str, Any]) -> None:
    if tool_name in COMMENT_TOOLS:
        text = (params.get("comment") or "").strip()
        if not text:
            raise ToolValidationError(
                f"{tool_name!r} requires a non-empty comment"
            )
    if tool_name == "notify_team":
        text = (params.get("message") or "").strip()
        if not text:
            raise ToolValidationError("notify_team requires a non-empty message")


def validate_escalation_group(tool_name: str, params: dict[str, Any]) -> None:
    if tool_name != "escalate_ticket":
        return
    group = params.get("group")
    if group not in ALLOWED_ESCALATION_GROUPS:
        raise ToolValidationError(
            f"escalation group {group!r} is not in {sorted(ALLOWED_ESCALATION_GROUPS)}"
        )


TOOL_VALIDATOR_REGISTRY: dict[str, Callable[[str, dict[str, Any]], None]] = {
    "validate_ticket_id": validate_ticket_id,
    "block_empty_ticket_update": block_empty_ticket_update,
    "validate_escalation_group": validate_escalation_group,
}


def build_tool_validators(names: list[str]) -> list[Callable[[str, dict[str, Any]], None]]:
    out: list[Callable[[str, dict[str, Any]], None]] = []
    for name in names:
        try:
            out.append(TOOL_VALIDATOR_REGISTRY[name])
        except KeyError as exc:
            raise KeyError(
                f"unknown tool validator {name!r}; known: "
                f"{sorted(TOOL_VALIDATOR_REGISTRY)}"
            ) from exc
    return out
