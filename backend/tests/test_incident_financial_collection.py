"""Financial history belongs to its journal, not a mutable ready sampler."""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from test_incident_collection import SETTINGS, existing, publisher, scan_status
from test_incident_financial_checks import KINDS, NOW, check_finding, legacy

from laicai.platform import incident_collection as collection

__all__ = ["publisher"]

READERS = {
    "corporate_action": "collect_corporate_findings",
    "account_comparison": "collect_comparison_findings",
}


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("verified", [False, True])
def test_existing_scope_only_joins_same_ready_batch_and_does_not_infer_absence(
    publisher, monkeypatch, kind, verified
):
    publisher.now[0] = NOW
    old = existing(legacy(kind), detected=NOW - timedelta(seconds=5))
    publisher.previous.append(old)
    value = check_finding(
        kind,
        verified=verified,
        previous=SimpleNamespace(id=old.event_id, snapshot=old.snapshot),
    )
    seen = []

    def collect(session, *, scope, checked_at, targets):
        seen.append((scope, targets))
        return [value] if targets else []

    monkeypatch.setattr(collection, READERS[kind], collect)
    collection.publish_once(publisher.engine, SETTINGS, clock=lambda: NOW)
    assert seen == [] and value not in publisher.added
    assert old.incident_id not in publisher.missing


@pytest.mark.parametrize("kind", KINDS)
def test_current_blocked_projection_has_priority_over_ready_candidate(publisher, monkeypatch, kind):
    publisher.now[0] = NOW
    old = existing(legacy(kind), detected=NOW - timedelta(seconds=5))
    publisher.previous.append(old)
    task = old.snapshot.task
    publisher.sources.side_effect = lambda session, *, scope, **_: (
        [task] if scope == "fixture" else [],
        scan_status(scope),
        {},
    )
    reader = Mock(return_value=[])
    monkeypatch.setattr(collection, READERS[kind], reader)
    collection.publish_once(publisher.engine, SETTINGS, clock=lambda: NOW)
    assert all(call.kwargs["targets"] == [] for call in reader.call_args_list)
    found = [row for row in publisher.added if row.binding.source_type == "task"]
    reader.assert_not_called()
    assert found == [] and old.incident_id not in publisher.missing


@pytest.mark.parametrize("kind", KINDS)
def test_failed_ready_source_preserves_old_fault_and_never_logs_private_payload(
    publisher, monkeypatch, caplog, kind
):
    publisher.now[0] = NOW
    old = existing(legacy(kind), detected=NOW - timedelta(seconds=5))
    publisher.previous.append(old)

    def fail(session, *, scope, checked_at, targets):
        if targets:
            raise ValueError("PRIVATE_FINANCIAL_CHECK_PAYLOAD")
        return []

    monkeypatch.setattr(collection, READERS[kind], fail)
    collection.publish_once(publisher.engine, SETTINGS, clock=lambda: NOW)
    assert old.incident_id not in publisher.missing
    assert not any(row.binding.source_type == "task" for row in publisher.added)
    assert "PRIVATE_FINANCIAL_CHECK_PAYLOAD" not in caplog.text
