"""Mock Central AI Kitchen observability adapter.

Writes append-only JSONL events to the configured log path. Every event
inherits ``solution_id``, ``request_id``, ``session_id`` (when set) and a
timestamp so eval / debugging code can join them later.
"""

from __future__ import annotations

import json
from copy import copy
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


class MockObservabilityAdapter:
    def __init__(self, log_path: str | Path, base_context: dict[str, Any] | None = None) -> None:
        self._log_path = Path(log_path)
        self._log_path.parent.mkdir(parents=True, exist_ok=True)
        self._base: dict[str, Any] = dict(base_context or {})

    @property
    def log_path(self) -> Path:
        return self._log_path

    def with_context(self, **fields: Any) -> "MockObservabilityAdapter":
        clone = MockObservabilityAdapter.__new__(MockObservabilityAdapter)
        clone._log_path = self._log_path
        clone._base = {**self._base, **fields}
        return clone

    def log_event(self, event: str, **fields: Any) -> dict[str, Any]:
        record = {
            "event": event,
            "timestamp": datetime.now(UTC).isoformat(),
            **self._base,
            **fields,
        }
        with self._log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, default=str) + "\n")
        return record

    def read_events(self) -> list[dict[str, Any]]:
        if not self._log_path.exists():
            return []
        events: list[dict[str, Any]] = []
        with self._log_path.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                events.append(json.loads(line))
        return events

    def read_events_for_request(self, request_id: str) -> list[dict[str, Any]]:
        return [e for e in self.read_events() if e.get("request_id") == request_id]

    def events_by_type(
        self,
        event_type: str,
        *,
        request_id: str | None = None,
    ) -> list[dict[str, Any]]:
        events = self.read_events_for_request(request_id) if request_id else self.read_events()
        return [e for e in events if e.get("event") == event_type]

    def tool_calls_for(self, request_id: str) -> list[dict[str, Any]]:
        return self.events_by_type("tool_called", request_id=request_id)

    def truncate(self) -> None:
        """Reset the log file. Useful between demos/tests."""
        self._log_path.write_text("", encoding="utf-8")
