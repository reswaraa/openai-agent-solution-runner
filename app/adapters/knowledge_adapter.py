"""Mock Central AI Kitchen knowledge adapter.

Wraps :class:`MockKnowledgeStore` so the rest of the runtime never has to
import knowledge internals directly.
"""

from __future__ import annotations

from pathlib import Path

from app.schemas import KnowledgeConfig
from app.tools.mock_knowledge import MockKnowledgeStore


class MockKnowledgeAdapter:
    def __init__(self, knowledge_config: KnowledgeConfig, solution_dir: Path) -> None:
        self._store = MockKnowledgeStore(knowledge_config.sources, solution_dir)

    @property
    def store(self) -> MockKnowledgeStore:
        return self._store
