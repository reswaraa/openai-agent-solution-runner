"""Tests for the mock ticketing, notification, and knowledge tools."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.config_loader import load_solution
from app.tools import mock_notification, mock_ticketing
from app.tools.mock_knowledge import MockKnowledgeStore

REPO_ROOT = Path(__file__).resolve().parents[1]
SAMPLE_SOLUTION_DIR = REPO_ROOT / "solutions" / "it_incident_resolution"


@pytest.fixture(autouse=True)
def _reset_mock_state() -> None:
    mock_ticketing.reset_state()
    mock_notification.reset_state()


# ---------- ticketing ----------


def test_get_ticket_returns_known_ticket() -> None:
    ticket = mock_ticketing.get_ticket("INC-1007")
    assert ticket["ticket_id"] == "INC-1007"
    assert ticket["service"] == "payments-api"
    assert ticket["comments"] == []


def test_get_ticket_unknown_raises() -> None:
    with pytest.raises(KeyError):
        mock_ticketing.get_ticket("INC-9999")


def test_get_ticket_returns_copy_not_reference() -> None:
    ticket = mock_ticketing.get_ticket("INC-1007")
    ticket["comments"].append("rogue mutation")
    fresh = mock_ticketing.get_ticket("INC-1007")
    assert fresh["comments"] == []


def test_draft_ticket_update_does_not_mutate() -> None:
    draft = mock_ticketing.draft_ticket_update("INC-1007", "checking cache pressure")
    assert draft["status"] == "drafted"
    assert draft["ticket_id"] == "INC-1007"
    # Ticket state should be unchanged.
    ticket = mock_ticketing.get_ticket("INC-1007")
    assert ticket["comments"] == []
    assert mock_ticketing.get_action_log() == []


def test_update_ticket_mutates_comments() -> None:
    result = mock_ticketing.update_ticket("INC-1007", "Escalating per SOP-INC-4.0")
    assert result["status"] == "comment_added"
    ticket = mock_ticketing.get_ticket("INC-1007")
    assert len(ticket["comments"]) == 1
    assert ticket["comments"][0]["comment"] == "Escalating per SOP-INC-4.0"
    log = mock_ticketing.get_action_log()
    assert log and log[0]["tool"] == "update_ticket"


def test_escalate_ticket_mutates_status_and_escalations() -> None:
    result = mock_ticketing.escalate_ticket(
        "INC-1007", "payments-api-owner", "p95 latency > 2s for 15m"
    )
    assert result["group"] == "payments-api-owner"
    ticket = mock_ticketing.get_ticket("INC-1007")
    assert ticket["status"] == "escalated"
    assert len(ticket["escalations"]) == 1
    assert ticket["escalations"][0]["group"] == "payments-api-owner"


def test_reset_state_clears_mutations() -> None:
    mock_ticketing.update_ticket("INC-1007", "test")
    mock_ticketing.reset_state()
    ticket = mock_ticketing.get_ticket("INC-1007")
    assert ticket["comments"] == []
    assert ticket["status"] == "open"
    assert mock_ticketing.get_action_log() == []


# ---------- notifications ----------


def test_notify_team_appends_to_log() -> None:
    result = mock_notification.notify_team("payments-oncall", "Investigating INC-1007")
    assert result["status"] == "sent"
    snap = mock_notification.snapshot_notifications()
    assert len(snap) == 1
    assert snap[0]["channel"] == "payments-oncall"


def test_reset_state_clears_notifications() -> None:
    mock_notification.notify_team("x", "y")
    mock_notification.reset_state()
    assert mock_notification.snapshot_notifications() == []


# ---------- knowledge ----------


@pytest.fixture
def knowledge_store() -> MockKnowledgeStore:
    loaded = load_solution(SAMPLE_SOLUTION_DIR)
    return MockKnowledgeStore(loaded.config.knowledge.sources, loaded.solution_dir)


def test_search_sop_finds_cache_section(knowledge_store: MockKnowledgeStore) -> None:
    hits = knowledge_store.search_sop("cache saturation latency")
    assert hits
    refs = " ".join(h["ref"] for h in hits)
    assert "SOP-INC-2.3" in refs or "cache" in refs.lower()


def test_search_sop_returns_empty_for_irrelevant_query(
    knowledge_store: MockKnowledgeStore,
) -> None:
    hits = knowledge_store.search_sop("aaa bbb")
    assert hits == []


def test_search_service_catalog_finds_payments_api(
    knowledge_store: MockKnowledgeStore,
) -> None:
    hits = knowledge_store.search_service_catalog("payments-api owner")
    assert hits
    assert any("payments-api" in h["ref"].lower() for h in hits)


def test_search_similar_incidents_matches_payments_api(
    knowledge_store: MockKnowledgeStore,
) -> None:
    hits = knowledge_store.search_similar_incidents("payments cache latency")
    assert hits
    services = {h["service"] for h in hits}
    assert "payments-api" in services


def test_search_similar_incidents_returns_dicts_with_case_id(
    knowledge_store: MockKnowledgeStore,
) -> None:
    hits = knowledge_store.search_similar_incidents("auth token")
    assert hits
    assert all("case_id" in h for h in hits)


def test_search_results_are_deterministic(knowledge_store: MockKnowledgeStore) -> None:
    a = knowledge_store.search_similar_incidents("payments cache latency")
    b = knowledge_store.search_similar_incidents("payments cache latency")
    assert a == b
