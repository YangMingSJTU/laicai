"""Current51 catalog boundaries with fake SQL; no PostgreSQL or services."""

from contextlib import contextmanager
from copy import deepcopy
from types import SimpleNamespace

import current_schema_restore_checks as checks
import current_worker_restore_checks as worker_checks
import pytest
from restore_test_support import fingerprint
from test_current_worker_restore_checks import _logical, _sequence, _trigger

from laicai.platform import health, local_backup_database


@pytest.fixture
def harness(monkeypatch):
    state = SimpleNamespace(
        events=[],
        logical=_logical(),
        transaction=("on", "repeatable read"),
        revisions=[(checks.SCHEMA_REVISION,)],
        triggers=[_trigger(f"table_{i}") for i in range(129)],
        sequences=[_sequence(f"sequence_{i}") for i in range(15)],
    )
    state.logical["market_calendar_collection_receipts"] = {"count": 1, "sha256": "d" * 64}
    state.logical["platform_operation_audit_events"] = {"count": 0, "sha256": "e" * 64}
    state.logical["platform_sensitive_access_events"] = {"count": 0, "sha256": "f" * 64}
    for table in (
        "intraday_quotes",
        "intraday_rules",
        "intraday_events",
        "intraday_commands",
        "intraday_runtime",
    ):
        state.logical[table] = {"count": 0, "sha256": "a" * 64}

    class Rows:
        def __init__(self, values):
            self.values = values

        def fetchall(self):
            return deepcopy(self.values)

        def fetchone(self):
            return deepcopy(self.values[0])

    def execute(query):
        assert state.events[:3] == ["connect", "begin", "fingerprint RR/RO"]
        state.events.append(query)
        return Rows(
            {
                checks.TRANSACTION_SQL: [state.transaction],
                checks.REVISION_SQL: state.revisions,
                checks.TRIGGERS_SQL: state.triggers,
                checks.SEQUENCES_SQL: state.sequences,
            }[query]
        )

    raw = SimpleNamespace(execute=execute)

    @contextmanager
    def begin():
        state.events.append("begin")
        try:
            yield
        finally:
            state.events.append("end")

    @contextmanager
    def connect():
        state.events.append("connect")
        try:
            yield SimpleNamespace(connection=SimpleNamespace(driver_connection=raw), begin=begin)
        finally:
            state.events.append("disconnect")

    def complete_fingerprint(connection):
        assert connection is raw
        state.events.append("fingerprint RR/RO")
        return deepcopy(state.logical)

    state.engine = SimpleNamespace(connect=connect)
    monkeypatch.setattr(checks, "fingerprint", complete_fingerprint)
    return state


def test_current_head_count_binding_preserves_the_historical_worker_catalog():
    assert checks.SCHEMA_REVISION == health.SCHEMA_REVISION == "0051_intraday_monitor"
    assert checks.TABLE_COUNT == local_backup_database.TABLE_COUNT == 79
    assert checks.PROTECTION_COUNT == local_backup_database.PROTECTION_COUNT == 129
    assert checks.SEQUENCE_COUNT == local_backup_database.SEQUENCE_COUNT == 15
    assert worker_checks.SCHEMA_REVISION == "0048_stock_share_evidence"
    assert worker_checks.TABLE_COUNT == 72
    assert checks.fingerprint is fingerprint
    assert (
        "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"
        in fingerprint.__code__.co_consts
    )
    assert "SELECT last_value,is_called FROM public.{}" in fingerprint.__code__.co_consts


def test_complete_logical_protections_and_sequences_in_one_readonly_snapshot(harness):
    result = checks.snapshot(harness.engine)
    assert result["logical"] == harness.logical
    proof = result["protection_and_sequences"]
    assert (proof["table_count"], proof["triggers"]["count"], proof["sequences"]["count"]) == (
        79,
        129,
        15,
    )
    assert len(proof["triggers"]["items"]) == 129 and len(proof["sequences"]["items"]) == 15
    assert harness.events == [
        "connect",
        "begin",
        "fingerprint RR/RO",
        checks.TRANSACTION_SQL,
        checks.REVISION_SQL,
        checks.TRIGGERS_SQL,
        checks.SEQUENCES_SQL,
        "end",
        "disconnect",
    ]


@pytest.mark.parametrize(
    "revision", ["0046_forward_simulation", "0047_calendar_receipts", "latest"]
)
def test_old_or_unknown_head_is_rejected_not_adopted(harness, revision):
    harness.revisions = [(revision,)]
    with pytest.raises(checks.RestoreChecksRejected, match="SCHEMA_REVISION_MISMATCH"):
        checks.snapshot(harness.engine)
    assert checks.TRIGGERS_SQL not in harness.events


@pytest.mark.parametrize("delta", [-1, 1])
def test_exact_current_table_count(harness, delta):
    if delta < 0:
        harness.logical.pop("market_calendar_collection_receipts")
    else:
        harness.logical["unexpected"] = {"count": 0, "sha256": "f" * 64}
    with pytest.raises(checks.RestoreChecksRejected, match="TABLE_COUNT_MISMATCH"):
        checks.snapshot(harness.engine)


@pytest.mark.parametrize("family", ["triggers", "sequences"])
@pytest.mark.parametrize("delta", [-1, 1])
def test_exact_current_protection_and_sequence_counts(harness, family, delta):
    rows = getattr(harness, family)
    if delta < 0:
        rows.pop()
    else:
        rows.append(_trigger("extra") if family == "triggers" else _sequence("extra"))
    with pytest.raises(checks.RestoreChecksRejected, match="COUNT_MISMATCH"):
        checks.snapshot(harness.engine)


@pytest.mark.parametrize("family", ["logical", "triggers", "sequences"])
def test_every_original_fingerprint_family_retains_changes(harness, family):
    before = checks.snapshot(harness.engine)
    if family == "logical":
        harness.logical["market_calendar_collection_receipts"]["sha256"] = "e" * 64
    elif family == "triggers":
        changed = list(harness.triggers[-1])
        changed[-1] += " FOR EACH ROW"
        harness.triggers[-1] = tuple(changed)
    else:
        changed = list(harness.sequences[-1])
        changed[7] += 1
        harness.sequences[-1] = tuple(changed)
    assert checks.snapshot(harness.engine) != before


@pytest.mark.parametrize("family", ["triggers", "sequences"])
def test_current_catalog_keeps_original_strict_validation(harness, family):
    if family == "triggers":
        harness.triggers[-1] = _trigger("last", enabled="D")
    else:
        changed = list(harness.sequences[-1])
        changed[3] = True
        harness.sequences[-1] = tuple(changed)
    with pytest.raises(checks.RestoreChecksRejected):
        checks.snapshot(harness.engine)


def test_wrong_transaction_does_not_continue_catalog_reads(harness):
    harness.transaction = ("off", "repeatable read")
    with pytest.raises(checks.RestoreChecksRejected, match="READ_ONLY_SNAPSHOT_REQUIRED"):
        checks.snapshot(harness.engine)
    assert checks.REVISION_SQL not in harness.events
    assert harness.events[-2:] == ["end", "disconnect"]
