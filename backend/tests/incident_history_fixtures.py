"""Pre-journal immutable history fixtures in fake sessions only, never SQL."""

from copy import deepcopy

import pytest
from test_incident_store import Session

from laicai.platform import incident_contract as contract
from laicai.platform import incident_store as store


def legacy_not_reported(session, incident_id, *, detected_at, recorded_at):
    """Current writers reject absence guesses; original read/hash vectors stay valid."""
    assert isinstance(session, Session)
    with pytest.raises(store.IncidentError):
        store.append_not_reported(
            session, incident_id, detected_at=detected_at, recorded_at=recorded_at
        )
    binding = session.bindings[incident_id]
    previous = session.events[-1]
    return store._append(
        session,
        binding,
        previous,
        event_type="not_reported",
        state="unverified",
        snapshot=deepcopy(previous.snapshot),
        source_occurred_at=previous.source_occurred_at,
        detected_at=detected_at,
        recorded_at=recorded_at,
        signature=contract.not_reported_signature(
            store._binding(binding),
            store.parse_snapshot(previous.snapshot),
            previous.source_occurred_at,
        ),
    )
