"""Mock Central AI Kitchen memory adapter.

V1 just hands out :class:`SQLiteSession` instances rooted at the solution's
configured db path. The real Central AI Kitchen will eventually own session
durability, retention, and long-term memory; we are not building that here.
"""

from __future__ import annotations

from pathlib import Path

from agents import SQLiteSession

from app.schemas import MemoryConfig


class MockMemoryAdapter:
    def __init__(self, memory_config: MemoryConfig, base_dir: Path | None = None) -> None:
        path = Path(memory_config.session.path)
        if not path.is_absolute() and base_dir is not None:
            path = (base_dir / path).resolve()
        self._db_path = path
        self._db_path.parent.mkdir(parents=True, exist_ok=True)

    @property
    def db_path(self) -> Path:
        return self._db_path

    def create_session(self, session_id: str) -> SQLiteSession:
        return SQLiteSession(session_id, db_path=self._db_path)
