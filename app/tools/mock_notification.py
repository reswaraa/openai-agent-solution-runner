"""In-memory mock notification system.

Approval-required in v1. The notification "log" is a process-local list; no
real Slack/email/Teams calls are ever made.
"""

from __future__ import annotations

from copy import deepcopy
from datetime import UTC, datetime
from typing import Any

_NOTIFICATIONS: list[dict[str, Any]] = []


def reset_state() -> None:
    _NOTIFICATIONS.clear()


def snapshot_notifications() -> list[dict[str, Any]]:
    return deepcopy(_NOTIFICATIONS)


def notify_team(channel: str, message: str) -> dict[str, Any]:
    """Append to the mock notification log. Approval-required."""
    entry = {
        "channel": channel,
        "message": message,
        "at": datetime.now(UTC).isoformat(),
    }
    _NOTIFICATIONS.append(entry)
    return {
        "status": "sent",
        "channel": channel,
        "total_notifications": len(_NOTIFICATIONS),
    }
