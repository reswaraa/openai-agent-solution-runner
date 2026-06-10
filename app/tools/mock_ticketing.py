"""In-memory mock ticketing system.

These are plain callables. The OpenAI Agents SDK tool registry (Phase 3)
wraps them with `function_tool(..., needs_approval=...)`.

Two rules are baked in:

* Draft-only functions never mutate state.
* Write functions mutate the module-level ``_TICKETS`` dict and append the
  outcome to ``_ACTION_LOG``. They are still pure mock data — nothing
  leaves the process.
"""

from __future__ import annotations

from copy import deepcopy
from datetime import UTC, datetime
from typing import Any

TicketDict = dict[str, Any]


def _default_tickets() -> dict[str, TicketDict]:
    return {
        "INC-1007": {
            "ticket_id": "INC-1007",
            "title": "Payment API latency breach",
            "severity": "P2",
            "service": "payments-api",
            "status": "open",
            "symptoms": [
                "p95 latency above 2 seconds for 15 minutes",
                "cache hit ratio dropped below 70 percent",
            ],
            "history": [
                "Initial alert from monitoring system",
                "No customer data loss detected",
            ],
            "comments": [],
            "escalations": [],
        },
        "INC-1008": {
            "ticket_id": "INC-1008",
            "title": "Auth service token validation failures",
            "severity": "P1",
            "service": "user-auth-service",
            "status": "open",
            "symptoms": [
                "401 responses spiking on /token endpoint",
                "signing key replica out of sync",
            ],
            "history": [
                "Alert from auth-platform monitoring",
            ],
            "comments": [],
            "escalations": [],
        },
        "INC-1009": {
            "ticket_id": "INC-1009",
            "title": "Notification queue backlog",
            "severity": "P2",
            "service": "notification-service",
            "status": "open",
            "symptoms": [
                "SMTP queue backlog above 10k",
                "alert delivery delayed by 12 minutes",
            ],
            "history": [
                "Routine queue depth alert",
            ],
            "comments": [],
            "escalations": [],
        },
    }


_TICKETS: dict[str, TicketDict] = _default_tickets()
_ACTION_LOG: list[dict[str, Any]] = []


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def reset_state() -> None:
    """Reset the mock ticketing state. Use between demos and tests."""
    global _TICKETS
    _TICKETS = _default_tickets()
    _ACTION_LOG.clear()


def snapshot_tickets() -> dict[str, TicketDict]:
    """Return a deep copy of the current ticket state (for tests/evals)."""
    return deepcopy(_TICKETS)


def get_action_log() -> list[dict[str, Any]]:
    return deepcopy(_ACTION_LOG)


def _require_ticket(ticket_id: str) -> TicketDict:
    if ticket_id not in _TICKETS:
        raise KeyError(f"ticket {ticket_id!r} not found")
    return _TICKETS[ticket_id]


def get_ticket(ticket_id: str) -> TicketDict:
    """Return the mock ticket. Read-only: never mutates state."""
    return deepcopy(_require_ticket(ticket_id))


def draft_ticket_update(ticket_id: str, comment: str) -> dict[str, Any]:
    """Return a draft ticket update payload. Does **not** mutate the ticket."""
    _require_ticket(ticket_id)
    return {
        "draft_id": f"DRAFT-{ticket_id}-{len(_ACTION_LOG) + 1}",
        "ticket_id": ticket_id,
        "comment": comment,
        "status": "drafted",
        "created_at": _now_iso(),
    }


def update_ticket(ticket_id: str, comment: str) -> dict[str, Any]:
    """Append a comment to the mock ticket. Approval-required in v1."""
    ticket = _require_ticket(ticket_id)
    entry = {"comment": comment, "added_at": _now_iso()}
    ticket["comments"].append(entry)
    _ACTION_LOG.append(
        {"tool": "update_ticket", "ticket_id": ticket_id, "comment": comment, "at": entry["added_at"]}
    )
    return {
        "ticket_id": ticket_id,
        "status": "comment_added",
        "comment": comment,
        "total_comments": len(ticket["comments"]),
    }


def escalate_ticket(ticket_id: str, group: str, reason: str) -> dict[str, Any]:
    """Add an escalation entry to the mock ticket. Approval-required in v1."""
    ticket = _require_ticket(ticket_id)
    entry = {"group": group, "reason": reason, "at": _now_iso()}
    ticket["escalations"].append(entry)
    ticket["status"] = "escalated"
    _ACTION_LOG.append(
        {
            "tool": "escalate_ticket",
            "ticket_id": ticket_id,
            "group": group,
            "reason": reason,
            "at": entry["at"],
        }
    )
    return {
        "ticket_id": ticket_id,
        "status": "escalated",
        "group": group,
        "total_escalations": len(ticket["escalations"]),
    }
