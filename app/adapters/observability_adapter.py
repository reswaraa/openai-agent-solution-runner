"""Mock Central AI Kitchen observability adapter.

Writes append-only JSONL events to the configured log path. Every event
inherits ``solution_id``, ``request_id``, ``session_id`` (when set) and a
timestamp so eval / debugging code can join them later.
"""

from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Iterator


class MockObservabilityAdapter:
    def __init__(self, log_path: str | Path, base_context: dict[str, Any] | None = None) -> None:
        self._log_path = Path(log_path)
        self._log_path.parent.mkdir(parents=True, exist_ok=True)
        self._base: dict[str, Any] = dict(base_context or {})
        self._subscribers: list[Any] = []

    def add_subscriber(self, callback: Any) -> None:
        """Register a callable invoked synchronously for every event logged.

        The callback receives the full event dict. Exceptions raised by the
        subscriber are swallowed so a bad subscriber cannot break the log.
        """
        self._subscribers.append(callback)

    def clear_subscribers(self) -> None:
        self._subscribers.clear()

    @property
    def log_path(self) -> Path:
        return self._log_path

    def with_context(self, **fields: Any) -> "MockObservabilityAdapter":
        clone = MockObservabilityAdapter.__new__(MockObservabilityAdapter)
        clone._log_path = self._log_path
        clone._base = {**self._base, **fields}
        # Share the subscriber list so the original adapter's subscribers also
        # see events emitted via the clone.
        clone._subscribers = self._subscribers
        return clone

    @contextmanager
    def push_context(self, **fields: Any) -> Iterator["MockObservabilityAdapter"]:
        """Temporarily overlay ``fields`` on this adapter's base context.

        This mutates the *shared* adapter, so tool wrappers and other code
        holding a reference to it inherit the overlay for the duration of
        the ``with`` block. Single-threaded prototype — do not use across
        concurrent runs.
        """
        previous = dict(self._base)
        self._base.update(fields)
        try:
            yield self
        finally:
            self._base = previous

    def log_event(self, event: str, **fields: Any) -> dict[str, Any]:
        record = {
            "event": event,
            "timestamp": datetime.now(UTC).isoformat(),
            **self._base,
            **fields,
        }
        with self._log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, default=str) + "\n")
        for subscriber in self._subscribers:
            try:
                subscriber(record)
            except Exception:  # noqa: BLE001 — subscriber bugs must not break logging
                pass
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
