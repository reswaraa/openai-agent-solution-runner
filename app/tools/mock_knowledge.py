"""In-memory mock knowledge store with deterministic keyword search.

The store is built from a list of ``KnowledgeSourceConfig`` entries and a
solution directory. It exposes three read-only search methods that the tool
registry binds to the SDK tools ``search_sop``, ``search_service_catalog``,
and ``search_similar_incidents``.

The search is deliberately simple — token-overlap scoring on lower-cased
text — because we want the prototype to be deterministic and offline. The
agent gets enough signal to behave like a real RAG-backed copilot without
introducing an embedding model.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.schemas import KnowledgeSourceConfig

_TOKEN_RE = re.compile(r"\w+", re.UNICODE)
_STOPWORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "this",
        "that",
        "have",
        "from",
        "into",
        "what",
        "when",
        "where",
        "are",
        "was",
        "but",
        "you",
        "your",
        "our",
        "any",
        "all",
        "not",
    }
)


def _tokens(text: str) -> list[str]:
    return [t for t in _TOKEN_RE.findall(text.lower()) if len(t) > 2 and t not in _STOPWORDS]


def _score(query_tokens: set[str], text: str) -> int:
    text_lower = text.lower()
    return sum(text_lower.count(tok) for tok in query_tokens)


@dataclass
class KnowledgeHit:
    source_id: str
    ref: str
    text: str
    score: int

    def as_dict(self) -> dict[str, Any]:
        return {"source_id": self.source_id, "ref": self.ref, "text": self.text, "score": self.score}


@dataclass
class _MarkdownChunk:
    ref: str
    text: str


def _split_markdown_sections(content: str, source_id: str) -> list[_MarkdownChunk]:
    """Split a Markdown doc into `## ` sections; the H2 line becomes the ref."""
    chunks: list[_MarkdownChunk] = []
    current_heading = source_id
    current_body: list[str] = []
    for line in content.splitlines():
        if line.startswith("## "):
            if current_body:
                chunks.append(
                    _MarkdownChunk(ref=current_heading, text="\n".join(current_body).strip())
                )
            current_heading = line[3:].strip()
            current_body = []
        else:
            current_body.append(line)
    if current_body:
        chunks.append(_MarkdownChunk(ref=current_heading, text="\n".join(current_body).strip()))
    return [c for c in chunks if c.text]


class MockKnowledgeStore:
    """Build once per solution. Holds the parsed contents of every source."""

    def __init__(self, sources: list[KnowledgeSourceConfig], solution_dir: Path) -> None:
        self._solution_dir = solution_dir
        self._markdown_chunks: dict[str, list[_MarkdownChunk]] = {}
        self._records: dict[str, list[dict[str, Any]]] = {}
        for src in sources:
            path = (solution_dir / src.path).resolve()
            if path.suffix.lower() == ".json":
                with path.open("r", encoding="utf-8") as fh:
                    data = json.load(fh)
                if not isinstance(data, list):
                    raise ValueError(f"knowledge source {src.id} must be a JSON list, got {type(data)}")
                self._records[src.id] = data
            else:
                content = path.read_text(encoding="utf-8")
                self._markdown_chunks[src.id] = _split_markdown_sections(content, src.id)

    def _search_markdown(self, source_id: str, query: str, top_k: int = 3) -> list[KnowledgeHit]:
        chunks = self._markdown_chunks.get(source_id, [])
        if not chunks:
            return []
        tokens = set(_tokens(query))
        if not tokens:
            return []
        scored: list[KnowledgeHit] = []
        for chunk in chunks:
            score = _score(tokens, chunk.text) + _score(tokens, chunk.ref)
            if score > 0:
                scored.append(
                    KnowledgeHit(source_id=source_id, ref=chunk.ref, text=chunk.text, score=score)
                )
        scored.sort(key=lambda h: h.score, reverse=True)
        return scored[:top_k]

    def search_sop(self, query: str, top_k: int = 3) -> list[dict[str, Any]]:
        return [h.as_dict() for h in self._search_markdown("it_incident_sop", query, top_k)]

    def search_service_catalog(self, query: str, top_k: int = 3) -> list[dict[str, Any]]:
        return [h.as_dict() for h in self._search_markdown("service_catalog", query, top_k)]

    def search_similar_incidents(self, query: str, top_k: int = 3) -> list[dict[str, Any]]:
        records = self._records.get("historical_incidents", [])
        if not records:
            return []
        tokens = set(_tokens(query))
        if not tokens:
            return []
        scored: list[tuple[int, dict[str, Any]]] = []
        for rec in records:
            blob = " ".join(
                [
                    rec.get("service", ""),
                    " ".join(rec.get("symptoms", []) or []),
                    rec.get("root_cause", ""),
                    rec.get("resolution", ""),
                    " ".join(rec.get("sop_refs", []) or []),
                ]
            )
            score = _score(tokens, blob)
            if score > 0:
                scored.append((score, rec))
        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [{"score": s, **rec} for s, rec in scored[:top_k]]
