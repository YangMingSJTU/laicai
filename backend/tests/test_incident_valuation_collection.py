"""Mutable valuation sampling cannot overwrite the journal-owned incident history."""

from datetime import timedelta
from unittest.mock import Mock

import pytest
from test_incident_collection import NOW, SETTINGS, existing, publisher, scan_status
from test_incident_valuation_contract import legacy, valuation_finding

from laicai.platform import incident_collection as collection

__all__ = ["publisher"]


def _target(publisher):
    row = existing(legacy())
    publisher.previous.append(row)
    return row


def _valuation(**kwargs):
    return valuation_finding(checked=NOW - timedelta(minutes=1), detected=NOW, **kwargs)


def test_no_valuation_baseline_queries_without_a_previous_fault(publisher, monkeypatch):
    reader = Mock(side_effect=AssertionError("No healthy baseline query"))
    import laicai.platform.valuation_incident_sources as sources

    monkeypatch.setattr(sources, "collect_valuation_candidates", reader)
    collection.publish_once(publisher.engine, SETTINGS, clock=lambda: NOW)
    reader.assert_not_called()


@pytest.mark.parametrize("verified", [False, True])
def test_old_ready_sampler_is_not_called_or_used_to_overwrite_history(
    publisher, monkeypatch, verified
):
    old = _target(publisher)
    value = _valuation(basis=old.event_id, verified=verified)
    seen = []

    def collect(session, *, scope, checked_at, targets):
        seen.append((scope, checked_at, targets))
        return [value] if targets else []

    monkeypatch.setattr(collection, "collect_valuation_findings", collect)
    collection.publish_once(publisher.engine, SETTINGS, clock=lambda: NOW)
    assert seen == []
    found = [
        row
        for row in publisher.added
        if row.binding.source_type == "task" and row.binding.source_key == "account_valuation"
    ]
    assert found == []
    assert old.incident_id not in publisher.missing


def test_current_blocked_projection_is_not_an_alternative_journal_delivery(publisher, monkeypatch):
    old = _target(publisher)
    task = old.snapshot.task
    publisher.sources.side_effect = lambda session, *, scope, **_: (
        [task] if scope == "fixture" else [],
        scan_status(scope),
        {},
    )
    reader = Mock(return_value=[])
    monkeypatch.setattr(collection, "collect_valuation_findings", reader)
    collection.publish_once(publisher.engine, SETTINGS, clock=lambda: NOW)
    reader.assert_not_called()
    found = [
        row
        for row in publisher.added
        if row.binding.source_type == "task" and row.binding.source_key == "account_valuation"
    ]
    assert found == [] and old.incident_id not in publisher.missing


def test_retired_ready_reader_cannot_break_publication_or_erase_existing_fault(
    publisher, monkeypatch, caplog
):
    old = _target(publisher)

    def collect(session, *, scope, checked_at, targets):
        if targets:
            raise ValueError("PRIVATE_REPORT_JSON_PASSWORD")
        return []

    monkeypatch.setattr(collection, "collect_valuation_findings", collect)
    collection.publish_once(publisher.engine, SETTINGS, clock=lambda: NOW)
    assert old.incident_id not in publisher.missing
    # The v1 reader is no longer part of the normal publisher. Existing records
    # remain intact; the journal consumer, not its mutable replacement, advances it.
    assert not any(row.binding.source_type == "task" for row in publisher.added)
    assert "PRIVATE_REPORT_JSON_PASSWORD" not in caplog.text


def test_absent_mutable_row_does_not_append_any_valuation_transition(publisher, monkeypatch):
    _target(publisher)
    monkeypatch.setattr(collection, "collect_valuation_findings", lambda *args, **kwargs: [])
    collection.publish_once(publisher.engine, SETTINGS, clock=lambda: NOW)
    assert publisher.missing == []
    assert not any(row.binding.source_type == "task" for row in publisher.added)


def test_previously_recovered_ready_does_not_turn_suppressed_routine_into_absence(
    publisher, monkeypatch
):
    old = existing(_valuation(), detected=NOW)
    publisher.previous.append(old)
    monkeypatch.setattr(collection, "collect_valuation_findings", lambda *args, **kwargs: [])
    collection.publish_once(publisher.engine, SETTINGS, clock=lambda: NOW)
    assert publisher.missing == []
