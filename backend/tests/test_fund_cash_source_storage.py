"""Read-only synthetic storage checks; no database, HTTP or child processes."""

import json
from contextlib import contextmanager
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from test_fund_cash_source_contract import changed_clock
from test_sse_fund_cash_collection import bundle as synthetic_bundle

from laicai.market import fund_cash_sources as storage
from laicai.market.catalog import candidate_instrument
from laicai.market.fund_cash_source_contract import assemble
from laicai.market.fund_cash_source_models import FundCashSourceReceipt as Receipt
from laicai.market.fund_cash_source_models import FundCashSourceSnapshot as Snapshot
from laicai.market.models import Instrument
from laicai.market.providers.sse_fund_cash_collection import CollectionBundle

REGISTERED = datetime(2026, 10, 23, 6, 0, 1, tzinfo=UTC)
LATER = datetime(2027, 1, 1, tzinfo=UTC)


class ReadSession:
    """Only the finite SELECT shapes in the source reader and exact retry path."""

    def __init__(self, snapshot=None, receipts=(), instrument=None):
        self.snapshot = snapshot
        self.receipts = {row.id: row for row in receipts}
        self.instrument = instrument or Instrument(**candidate_instrument().model_dump(mode="json"))
        self.depth = 0
        self.reads = []
        self.database = "laicai_test_source_storage"

    def __enter__(self):
        return self

    def __exit__(self, *_):
        assert self.depth == 0

    @property
    @contextmanager
    def no_autoflush(self):
        self.depth += 1
        try:
            yield
        finally:
            self.depth -= 1

    def _read(self, kind, value):
        assert self.depth > 0, "Every storage read must suppress autoflush"
        self.reads.append((kind, value))

    def get_bind(self):
        self._read("bind", None)
        return SimpleNamespace(engine=SimpleNamespace(url=SimpleNamespace(database=self.database)))

    def get(self, model, identifier):
        self._read("get", (model, identifier))
        if model is Instrument:
            return self.instrument if identifier == self.instrument.id else None
        if model is Receipt:
            return self.receipts.get(identifier)
        if model is Snapshot:
            return self.snapshot if self.snapshot and identifier == self.snapshot.id else None
        pytest.fail("Unexpected read model")

    def scalar(self, statement):
        sql = str(statement)
        self._read("scalar", sql)
        if sql == "SELECT current_database()":
            return self.database
        entity = statement.column_descriptions[0]["entity"]
        if entity is Instrument:
            return self.instrument
        if entity is Snapshot:
            return self.snapshot.id if self.snapshot is not None else None
        if entity is Receipt:
            params = statement.compile().params
            if "ordinal_1" in params:
                return next(
                    (row for row in self.receipts.values() if row.ordinal == params["ordinal_1"]),
                    None,
                )
            assert "ORDER BY fund_cash_source_receipts.ordinal DESC" in sql
            return max(self.receipts.values(), key=lambda row: row.ordinal, default=None)
        pytest.fail("Unexpected SELECT shape")

    def execute(self, *_args, **_kwargs):
        pytest.fail("Read/retry path must not execute writes")

    def flush(self):
        pytest.fail("Read/retry path must not flush")

    def commit(self):
        pytest.fail("Read/retry path must not commit")

    def begin(self):
        pytest.fail("Rejected collection preflight must not reach publication")


def rows(batch, *, ordinal=1, recorded=REGISTERED):
    common = dict(
        instrument_id=storage.INSTRUMENT_ID,
        started_at=batch.bundle.started_at,
        completed_at=batch.bundle.completed_at,
        recorded_at=recorded,
        payload=batch.model_dump(mode="json"),
    )
    return (
        Snapshot(
            id=batch.semantic_digest, first_receipt_id=batch.receipt_digest, **deepcopy(common)
        ),
        Receipt(
            id=batch.receipt_digest,
            snapshot_id=batch.semantic_digest,
            ordinal=ordinal,
            **deepcopy(common),
        ),
    )


@pytest.fixture
def graph():
    payload = synthetic_bundle().model_dump(mode="json")
    payload["started_at"] = "2026-10-23T06:00:00.0000011+00:00"
    payload["completed_at"] = "2026-10-23T06:00:00.0000123Z"
    batch = assemble(CollectionBundle.model_validate_json(json.dumps(payload)))
    snapshot, first = rows(batch)
    return ReadSession(snapshot, (first,)), batch, first


def expect_rejected(reason):
    return pytest.raises(
        storage.FundCashSourceStorageRejected, match="^FUND_CASH_SOURCE_" + reason + "$"
    )


def test_historical_read_keeps_seventh_digits_and_original_registration_clock(graph, monkeypatch):
    session, batch, first = graph
    monkeypatch.setattr(
        "laicai.market.providers.sse_fund_cash_collection.collect_bounded",
        Mock(side_effect=AssertionError("A read cannot collect")),
    )
    loaded = storage.load_source(session, storage.INSTRUMENT_ID, now=LATER)
    assert loaded.batch == batch
    assert loaded.receipt is first and loaded.snapshot is session.snapshot
    assert loaded.snapshot.started_at == "2026-10-23T06:00:00.0000011+00:00"
    assert loaded.receipt.completed_at == "2026-10-23T06:00:00.0000123Z"
    assert loaded.snapshot.recorded_at == loaded.receipt.recorded_at == REGISTERED
    assert session.depth == 0
    assert all("FOR UPDATE" not in value for kind, value in session.reads if kind == "scalar")


def test_exact_old_retry_uses_original_admission_without_new_writes(graph, monkeypatch):
    session, batch, first = graph
    monkeypatch.setattr(storage, "utc_now", lambda: LATER)
    before = deepcopy(first.payload)
    result = storage.publish(session, batch)
    assert result == dict(
        snapshot_id=batch.semantic_digest,
        receipt_id=batch.receipt_digest,
        snapshot_created=False,
        receipt_created=False,
    )
    assert first.payload == session.snapshot.payload == before
    assert first.recorded_at == session.snapshot.recorded_at == REGISTERED


def test_expired_original_registration_never_resurrects_on_historical_replay(graph):
    session, _, first = graph
    late = datetime(2026, 10, 23, 6, 5, 0, 13, tzinfo=UTC)
    first.recorded_at = session.snapshot.recorded_at = late
    with expect_rejected("RECEIPT_MISMATCH"):
        storage.load_source(session, storage.INSTRUMENT_ID, now=LATER)


def test_registration_before_seventh_digit_completion_is_rejected(graph):
    _, _, first = graph
    first.recorded_at = datetime(2026, 10, 23, 6, 0, 0, 12, tzinfo=UTC)
    with expect_rejected("RECEIPT_MISMATCH"):
        storage._fields(first, receipt=True, now=LATER)


def test_snapshot_source_facts_cannot_change_under_the_original_semantic_hash(graph):
    session, _, first = graph
    session.snapshot.payload["bundle"]["reports"][0]["events"][0]["cash_per_ten_units"] = "9.9999"
    with session.no_autoflush, expect_rejected("SNAPSHOT_MISMATCH"):
        storage._triplet(session, first, now=LATER)


def test_read_cannot_admit_a_registration_from_its_future(graph):
    session, _, _ = graph
    with expect_rejected("RECEIPT_MISMATCH"):
        storage.load_source(
            session, storage.INSTRUMENT_ID, now=REGISTERED - timedelta(microseconds=1)
        )


def test_same_facts_new_receipt_retains_first_payload_and_first_registration(graph):
    session, original, first = graph
    fresh = assemble(changed_clock(original.bundle, 2))
    _, second = rows(fresh, ordinal=2, recorded=REGISTERED + timedelta(seconds=2))
    assert fresh.semantic_digest == original.semantic_digest
    assert fresh.receipt_digest != original.receipt_digest
    session.receipts[second.id] = second
    first_payload = deepcopy(session.snapshot.payload)
    loaded = storage.load_source(session, storage.INSTRUMENT_ID, now=LATER)
    assert loaded.batch == fresh and loaded.receipt is second
    assert loaded.snapshot.payload == first_payload == first.payload
    assert loaded.snapshot.completed_at == original.bundle.completed_at
    assert loaded.snapshot.recorded_at == first.recorded_at == REGISTERED


def test_bad_latest_fails_instead_of_returning_an_older_good_receipt(graph):
    session, batch, first = graph
    fresh = assemble(changed_clock(batch.bundle, 2))
    _, bad = rows(fresh, ordinal=2, recorded=REGISTERED + timedelta(seconds=2))
    bad.payload["receipt_digest"] = "0" * 64
    session.receipts[bad.id] = bad
    with expect_rejected("RECEIPT_MISMATCH"):
        storage.load_source(session, storage.INSTRUMENT_ID, now=LATER)
    assert session.receipts[first.id] is first


@pytest.mark.parametrize(
    "field,value",
    [
        ("ordinal", True),
        ("ordinal", 0),
        ("ordinal", storage.MAX_ORDINAL + 1),
        ("started_at", "2026-10-23T06:00:00.0000010Z"),
        ("completed_at", "2026-10-23T06:00:00.0000120Z"),
        ("instrument_id", "XSHG:600519"),
        ("snapshot_id", "0" * 64),
    ],
)
def test_receipt_metadata_must_match_its_full_source_payload(graph, field, value):
    _, _, first = graph
    setattr(first, field, value)
    with expect_rejected("RECEIPT_MISMATCH"):
        storage._fields(first, receipt=True, now=LATER)


def test_snapshot_first_link_must_match_original_payload(graph):
    session, _, _ = graph
    session.snapshot.first_receipt_id = "0" * 64
    with session.no_autoflush, expect_rejected("SNAPSHOT_MISMATCH"):
        storage._triplet(session, next(iter(session.receipts.values())), now=LATER)


def test_first_receipt_is_required_and_must_share_original_registration(graph):
    session, batch, first = graph
    fresh = assemble(changed_clock(batch.bundle, 2))
    _, second = rows(fresh, ordinal=2, recorded=REGISTERED + timedelta(seconds=2))
    session.receipts[second.id] = second
    del session.receipts[first.id]
    with session.no_autoflush, expect_rejected("RECEIPT_MISMATCH"):
        storage._triplet(session, second, now=LATER)
    session.receipts[first.id] = first
    first.recorded_at += timedelta(microseconds=1)
    with session.no_autoflush, expect_rejected("RECEIPT_MISMATCH"):
        storage._triplet(session, second, now=LATER)


def test_selected_receipt_requires_its_immediate_predecessor(graph):
    session, batch, _ = graph
    fresh = assemble(changed_clock(batch.bundle, 2))
    _, third = rows(fresh, ordinal=3, recorded=REGISTERED + timedelta(seconds=2))
    session.receipts[third.id] = third
    with expect_rejected("RECEIPT_MISMATCH"):
        storage.load_source(session, storage.INSTRUMENT_ID, now=LATER)


def test_recording_clock_must_strictly_advance_from_predecessor(graph):
    session, batch, _ = graph
    fresh = assemble(changed_clock(batch.bundle, 2))
    # Both receipts were individually registered in-window, but not in append order.
    session.snapshot.recorded_at = next(iter(session.receipts.values())).recorded_at = (
        REGISTERED + timedelta(seconds=3)
    )
    _, second = rows(fresh, ordinal=2, recorded=REGISTERED + timedelta(seconds=3))
    session.receipts[second.id] = second
    with expect_rejected("RECEIPT_ORDER_INVALID"):
        storage.load_source(session, storage.INSTRUMENT_ID, now=LATER)


def test_advances_compares_exact_100ns_instants_across_utc_spellings():
    previous = SimpleNamespace(bundle=SimpleNamespace(completed_at="2026-10-23T06:00:00.1234567Z"))
    equal = SimpleNamespace(bundle=SimpleNamespace(started_at="2026-10-23T06:00:00.1234567+00:00"))
    newer = SimpleNamespace(bundle=SimpleNamespace(started_at="2026-10-23T06:00:00.1234568+00:00"))
    assert not storage._advances(equal, previous)
    assert storage._advances(newer, previous)


def test_profile_withdrawal_closes_source_display(graph):
    session, _, _ = graph
    session.instrument.capabilities["profile"]["status"] = "disabled"
    with expect_rejected("DISABLED"):
        storage.load_source(session, storage.INSTRUMENT_ID, now=LATER)
    assert not any(kind == "get" and value[0] is Receipt for kind, value in session.reads)


def test_financial_distribution_gate_is_neither_required_nor_enabled_by_source_read(graph):
    session, _, _ = graph
    session.instrument.capabilities["distributions"]["status"] = "disabled"
    before = deepcopy(session.instrument.capabilities)
    assert storage.load_source(session, storage.INSTRUMENT_ID, now=LATER) is not None
    assert session.instrument.capabilities == before
    assert session.instrument.capabilities["distributions"]["status"] == "disabled"


@pytest.mark.parametrize(
    "instrument_id,anchors,reason",
    [
        ("XSHG:600519", {}, "IDENTITY_MISMATCH"),
        (storage.INSTRUMENT_ID, {"snapshot_id": "a" * 64}, "ANCHOR_INVALID"),
        (storage.INSTRUMENT_ID, {"receipt_id": "b" * 64}, "ANCHOR_INVALID"),
        (
            storage.INSTRUMENT_ID,
            {"snapshot_id": "A" * 64, "receipt_id": "b" * 64},
            "ANCHOR_INVALID",
        ),
    ],
)
def test_bad_identity_or_partial_anchors_are_rejected_before_any_sql(
    graph, instrument_id, anchors, reason
):
    session, _, _ = graph
    with expect_rejected(reason):
        storage.load_source(session, instrument_id, now=LATER, **anchors)
    assert session.reads == []


def test_explicit_wrong_anchor_never_selects_latest_as_a_replacement(graph):
    session, batch, _ = graph
    with expect_rejected("ANCHOR_NOT_FOUND"):
        storage.load_source(
            session,
            storage.INSTRUMENT_ID,
            snapshot_id="0" * 64,
            receipt_id=batch.receipt_digest,
            now=LATER,
        )
    assert not any("ORDER BY" in value for kind, value in session.reads if kind == "scalar")


def test_empty_storage_returns_none_but_orphan_snapshot_is_rejected(graph):
    session, _, _ = graph
    session.receipts.clear()
    with expect_rejected("RECEIPT_MISMATCH"):
        storage.load_source(session, storage.INSTRUMENT_ID, now=LATER)
    session.snapshot = None
    assert storage.load_source(session, storage.INSTRUMENT_ID, now=LATER) is None


def test_schema_pending_collection_preflight_never_opens_session_or_fetches(monkeypatch):
    collector, session_factory = (
        Mock(),
        Mock(side_effect=AssertionError("No session before readiness")),
    )
    monkeypatch.setattr(
        "laicai.platform.health.database_health", lambda _: SimpleNamespace(status="pending")
    )
    monkeypatch.setattr("sqlalchemy.orm.Session", session_factory)
    with expect_rejected("DATABASE_NOT_READY"):
        storage.collect_and_publish(object(), collect=collector)
    collector.assert_not_called()
    session_factory.assert_not_called()


def test_withdrawn_collection_preflight_never_fetches_or_starts_publication(graph, monkeypatch):
    session, _, _ = graph
    session.instrument.capabilities["profile"]["status"] = "disabled"
    collector = Mock(side_effect=AssertionError("Withdrawn display cannot collect"))
    monkeypatch.setattr(
        "laicai.platform.health.database_health", lambda _: SimpleNamespace(status="ready")
    )
    monkeypatch.setattr("sqlalchemy.orm.Session", lambda _: session)
    with expect_rejected("DISABLED"):
        storage.collect_and_publish(object(), collect=collector)
    collector.assert_not_called()
