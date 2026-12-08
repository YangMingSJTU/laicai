"""Collection orchestration boundaries; no source connection or database writes.

Metadata below is an offline unit fixture. These tests never seed real identities
or publish fixture quotes into a PostgreSQL database.
"""

import json
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from sqlalchemy.dialects import postgresql
from test_market_calendars import rows as rows  # noqa: F401

from laicai.market import collection
from laicai.market.calendar_receipt_contract import MetadataCapture
from laicai.market.models import Instrument
from laicai.market.providers.baostock_provider import BaoStockProvider
from laicai.research.pipeline import CalendarInput, PipelineRejected, digest

NOW = datetime(2026, 10, 11, 6, 30, tzinfo=UTC)


class FakeTransaction:
    def __init__(self, session):
        self.session = session

    def __enter__(self):
        assert not self.session.in_transaction
        self.session.in_transaction = True
        self.session.begins += 1
        return self

    def __exit__(self, kind, value, traceback):
        self.session.in_transaction = False
        self.session.committed = kind is None
        self.session.rolled_back = kind is not None


class FakeSession:
    def __init__(self, *, identity=None, scalar_values=()):
        self.identity = identity
        self.scalar_values = iter(scalar_values)
        self.statements = []
        self.in_transaction = False
        self.begins = 0
        self.committed = False
        self.rolled_back = False

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def begin(self):
        return FakeTransaction(self)

    def get(self, model, key):
        assert model is Instrument
        assert key == "XSHG:510300"
        return self.identity

    def scalar(self, statement):
        self.statements.append(statement)
        return next(self.scalar_values)

    def execute(self, statement):
        self.statements.append(statement)
        return SimpleNamespace(all=lambda: [])


@pytest.fixture
def metadata(rows):
    return {
        "basic": [
            {
                "code": "sh.510300",
                "code_name": "单位测试ETF",
                "ipoDate": "2012-05-28",
                "outDate": "",
                "type": "5",
                "status": "1",
            }
        ],
        "calendar": rows,
    }


def captured_metadata(metadata, *, received_at=NOW):
    """Offline SDK-frame unit fixture; never sent to a source or database."""
    return MetadataCapture(
        request_start=date(2026, 1, 1),
        request_end=date(2026, 12, 31),
        request_started_at=received_at - timedelta(seconds=1),
        received_at=received_at,
        stdout=json.dumps(metadata, ensure_ascii=True, separators=(",", ":")).encode("ascii"),
    )


@pytest.fixture
def calendar(rows):
    return collection.calendar_from_rows(
        rows,
        now=NOW,
        year=2026,
        evidence_hash=collection.CALENDAR_EVIDENCE_HASH,
        evidence_refs=("unit-metadata-not-persisted",),
    )


@pytest.fixture
def identity():
    return SimpleNamespace(
        id="XSHG:510300",
        symbol="510300",
        venue="XSHG",
        name="Existing name",
        asset_type="etf",
        currency="CNY",
        timezone="Asia/Shanghai",
        verification_status="verified",
        capabilities={"daily_bars": {"status": "not_connected"}},
    )


def stored_calendar(calendar):
    return SimpleNamespace(
        id=digest({"mode": "real", **calendar.model_dump(mode="json")}),
        data_mode="real",
        venue=calendar.venue,
        timezone=calendar.timezone,
        covered_start=calendar.covered_start,
        covered_end=calendar.covered_end,
        as_of=calendar.as_of,
        verified=calendar.verified,
        evidence=calendar.model_dump(mode="json", exclude={"sessions"}),
        sessions=[session.model_dump(mode="json") for session in calendar.sessions],
    )


@pytest.fixture(autouse=True)
def isolated_registry_and_no_network(monkeypatch):
    monkeypatch.setattr(collection, "PROVIDERS", {})
    monkeypatch.setattr(
        collection,
        "fetch_metadata_capture",
        Mock(side_effect=AssertionError("unexpected source connection")),
    )


@pytest.mark.parametrize(
    "field,value",
    [
        ("code", "sh.510500"),
        ("type", "1"),
        ("status", "0"),
        ("outDate", "2025-01-01"),
        ("code_name", " "),
        ("ipoDate", "2099-01-01"),
        ("ipoDate", "2012-5-28"),
        ("status", 1),
        ("type", True),
        ("extra", "unexpected"),
    ],
)
def test_identity_rejection_happens_before_transaction(monkeypatch, metadata, field, value):
    metadata["basic"][0][field] = value
    session = Mock(side_effect=AssertionError("invalid metadata opened database transaction"))
    monkeypatch.setattr(collection, "Session", session)
    with pytest.raises(PipelineRejected, match="SOURCE_IDENTITY_MISMATCH"):
        collection.persist_metadata(object(), metadata, received_at=NOW)
    session.assert_not_called()
    assert collection.PROVIDERS == {}


def test_calendar_mismatch_cannot_partially_verify_instrument(monkeypatch, metadata):
    metadata["calendar"][0]["is_trading_day"] = "1"
    session = Mock(side_effect=AssertionError("invalid calendar opened database transaction"))
    monkeypatch.setattr(collection, "Session", session)
    with pytest.raises(PipelineRejected, match="CALENDAR_SSE_MISMATCH"):
        collection.persist_metadata(object(), metadata, received_at=NOW)
    session.assert_not_called()


@pytest.mark.parametrize("fresh_identity", [True, False])
def test_metadata_identity_and_calendar_use_one_transaction_without_membership_writes(
    monkeypatch, metadata, identity, fresh_identity
):
    session = FakeSession(scalar_values=(None, identity) if fresh_identity else (identity,))
    monkeypatch.setattr(collection, "Session", lambda _: session)
    calendar = collection.persist_metadata(object(), metadata, received_at=NOW)
    assert session.begins == 1
    assert session.committed
    assert not session.rolled_back
    writes = [
        statement for statement in session.statements if getattr(statement, "is_insert", False)
    ]
    assert [statement.table.name for statement in writes] == (
        ["instruments", "calendar_snapshots"] if fresh_identity else ["calendar_snapshots"]
    )
    assert not any("watchlist" in str(statement).lower() for statement in session.statements)
    assert identity.verification_status == "verified"
    assert identity.capabilities["daily_bars"]["status"] == "available"
    assert identity.capabilities["research"]["status"] == "available"
    assert calendar.verified
    assert collection.PROVIDERS == {}  # Persistence never enables a worker registry.


@pytest.mark.parametrize("fresh_identity", [True, False])
def test_metadata_refresh_preserves_explicit_disabled_research(
    monkeypatch, metadata, identity, fresh_identity
):
    restriction = {
        "status": "disabled",
        "reason_code": "RESEARCH_WITHDRAWN",
        "reason": "Research remains disabled independently of source verification.",
    }
    identity.capabilities["research"] = restriction
    session = FakeSession(scalar_values=(None, identity) if fresh_identity else (identity,))
    monkeypatch.setattr(collection, "Session", lambda _: session)

    calendar = collection.persist_metadata(object(), metadata, received_at=NOW)

    assert identity.capabilities["research"] == restriction
    assert identity.capabilities["daily_bars"]["status"] == "available"
    assert identity.verification_status == "verified"
    assert calendar.verified
    assert session.committed
    collection.fetch_metadata_capture.assert_not_called()


@pytest.mark.parametrize("capability", ["distributions", "profile", "simulation", "custom_feature"])
@pytest.mark.parametrize("status", ["available", "disabled", "not_connected"])
def test_metadata_refresh_preserves_every_nonowned_capability(
    monkeypatch, metadata, identity, capability, status
):
    independent = {
        "status": status,
        "reason_code": "INDEPENDENT_SOURCE_POLICY",
        "reason": "Quote metadata does not own this independent capability.",
    }
    identity.capabilities[capability] = independent
    session = FakeSession(scalar_values=(identity,))
    monkeypatch.setattr(collection, "Session", lambda _: session)

    collection.persist_metadata(object(), metadata, received_at=NOW)

    assert identity.capabilities[capability] == independent
    assert identity.capabilities["daily_bars"]["status"] == "available"
    assert identity.capabilities["research"]["status"] == "available"
    assert session.committed
    collection.fetch_metadata_capture.assert_not_called()


@pytest.mark.parametrize("research_status", ["not_connected", "available"])
def test_metadata_refresh_verifies_research_without_explicit_restriction(
    monkeypatch, metadata, identity, research_status
):
    identity.capabilities["research"] = {"status": research_status}
    session = FakeSession(scalar_values=(identity,))
    monkeypatch.setattr(collection, "Session", lambda _: session)

    collection.persist_metadata(object(), metadata, received_at=NOW)

    assert identity.capabilities["research"]["status"] == "available"
    assert identity.capabilities["research"]["reason_code"] == "SOURCE_VERIFIED"
    assert identity.capabilities["daily_bars"]["status"] == "available"
    assert session.committed


def test_snapshot_write_failure_rolls_back_same_identity_transaction(
    monkeypatch, metadata, identity
):
    session = FakeSession(scalar_values=(identity,))

    def fail_snapshot(statement):
        assert session.in_transaction
        assert statement.table.name == "calendar_snapshots"
        raise RuntimeError("injected snapshot constraint failure")

    session.execute = fail_snapshot
    monkeypatch.setattr(collection, "Session", lambda _: session)
    with pytest.raises(RuntimeError, match="injected snapshot"):
        collection.persist_metadata(object(), metadata, received_at=NOW)
    assert session.begins == 1
    assert session.rolled_back
    assert not session.committed


def test_existing_conflicting_identity_is_not_overwritten(monkeypatch, metadata, identity):
    identity.currency = "USD"
    session = FakeSession(scalar_values=(identity,))
    monkeypatch.setattr(collection, "Session", lambda _: session)
    with pytest.raises(PipelineRejected, match="SOURCE_IDENTITY_MISMATCH"):
        collection.persist_metadata(object(), metadata, received_at=NOW)
    assert identity.name == "Existing name"
    assert session.rolled_back


@pytest.mark.parametrize("approval", ["source", "calendar"])
def test_missing_approval_prevents_cache_read(monkeypatch, approval):
    mapping = (
        collection.REAL_SOURCE_APPROVALS
        if approval == "source"
        else collection.REAL_CALENDAR_APPROVALS
    )
    key = collection.SOURCE_ID if approval == "source" else collection.CALENDAR_ID
    monkeypatch.delitem(mapping, key)
    session = Mock(side_effect=AssertionError("approval failure opened DB"))
    monkeypatch.setattr(collection, "Session", session)
    assert collection.load_provider(object(), now=NOW) is None
    session.assert_not_called()


@pytest.mark.parametrize(
    "approval,reason",
    [("source", "SOURCE_NOT_VERIFIED"), ("calendar", "CALENDAR_NOT_APPROVED")],
)
def test_revoked_approval_blocks_metadata_persistence_before_database(
    monkeypatch, metadata, approval, reason
):
    mapping = (
        collection.REAL_SOURCE_APPROVALS
        if approval == "source"
        else collection.REAL_CALENDAR_APPROVALS
    )
    key = collection.SOURCE_ID if approval == "source" else collection.CALENDAR_ID
    monkeypatch.delitem(mapping, key)
    session = Mock(side_effect=AssertionError("unapproved metadata opened DB"))
    monkeypatch.setattr(collection, "Session", session)
    with pytest.raises(PipelineRejected, match=reason):
        collection.persist_metadata(object(), metadata, received_at=NOW)
    session.assert_not_called()


def test_load_provider_only_reads_cache_and_does_not_register_worker(
    monkeypatch, identity, calendar
):
    session = FakeSession(identity=identity, scalar_values=(stored_calendar(calendar),))
    monkeypatch.setattr(collection, "Session", lambda _: session)
    provider = collection.load_provider(object(), now=NOW)
    assert isinstance(provider, BaoStockProvider)
    assert provider.calendar == calendar
    assert session.begins == 0
    assert collection.PROVIDERS == {}
    collection.fetch_metadata_capture.assert_not_called()


@pytest.mark.parametrize(
    "elapsed,expected",
    [
        (timedelta(hours=36), True),
        (timedelta(hours=36, seconds=1), False),
        (timedelta(seconds=-1), False),
    ],
)
def test_cache_rejects_future_asof_and_expiration(
    monkeypatch, identity, calendar, elapsed, expected
):
    session = FakeSession(identity=identity, scalar_values=(stored_calendar(calendar),))
    monkeypatch.setattr(collection, "Session", lambda _: session)
    if expected:
        assert collection.load_provider(object(), now=NOW + elapsed) is not None
    else:
        with pytest.raises(PipelineRejected, match="CALENDAR_COVERAGE_EXPIRED"):
            collection.load_provider(object(), now=NOW + elapsed)


def test_cache_does_not_extrapolate_next_year(monkeypatch, identity, calendar):
    as_of = datetime(2026, 12, 31, 15, 59, tzinfo=UTC)
    calendar = CalendarInput.model_validate({**calendar.model_dump(), "as_of": as_of})
    session = FakeSession(identity=identity, scalar_values=(stored_calendar(calendar),))
    monkeypatch.setattr(collection, "Session", lambda _: session)
    with pytest.raises(PipelineRejected, match="CALENDAR_COVERAGE_EXPIRED"):
        collection.load_provider(object(), now=as_of + timedelta(minutes=1))


def test_cache_content_hash_mismatch_is_explained(monkeypatch, identity, calendar):
    stored = stored_calendar(calendar)
    stored.id = "0" * 64
    session = FakeSession(identity=identity, scalar_values=(stored,))
    monkeypatch.setattr(collection, "Session", lambda _: session)
    with pytest.raises(PipelineRejected, match="INVALID_CALENDAR_EVIDENCE"):
        collection.load_provider(object(), now=NOW)


@pytest.mark.parametrize(
    "mutation",
    [
        {"verified": False},
        {"timezone": "UTC"},
        {"venue": "TEST"},
        {"as_of": NOW - timedelta(seconds=1)},
        {"covered_start": date(2026, 1, 2)},
    ],
)
def test_cache_columns_must_match_hashed_evidence(monkeypatch, identity, calendar, mutation):
    stored = stored_calendar(calendar)
    for key, value in mutation.items():
        setattr(stored, key, value)
    session = FakeSession(identity=identity, scalar_values=(stored,))
    monkeypatch.setattr(collection, "Session", lambda _: session)
    with pytest.raises(PipelineRejected, match="INVALID_CALENDAR_EVIDENCE"):
        collection.load_provider(object(), now=NOW)


@pytest.mark.parametrize("mutation", ["invalid-json", "unverified", "missing-day", "wrong-close"])
def test_cache_revalidates_structure_and_independent_schedule(
    monkeypatch, identity, calendar, mutation
):
    if mutation == "invalid-json":
        stored = stored_calendar(calendar)
        stored.evidence = {"unexpected": "sensitive malformed content"}
    else:
        values = calendar.model_dump()
        if mutation == "unverified":
            values["verified"] = False
        elif mutation == "missing-day":
            values["sessions"] = values["sessions"][1:]
        else:
            values["sessions"][0]["close_at"] += timedelta(hours=1)
        stored = stored_calendar(CalendarInput.model_validate(values))
    session = FakeSession(identity=identity, scalar_values=(stored,))
    monkeypatch.setattr(collection, "Session", lambda _: session)
    with pytest.raises(PipelineRejected) as caught:
        collection.load_provider(object(), now=NOW)
    assert caught.value.code in {"INVALID_CALENDAR_EVIDENCE", "CALENDAR_SSE_MISMATCH"}
    assert "sensitive" not in str(caught.value)


def sweep_mocks(monkeypatch, *, provider=None):
    values = {}
    records = []
    monkeypatch.setattr(collection, "Session", lambda _: FakeSession())
    monkeypatch.setattr(collection, "load_provider", Mock(return_value=provider))
    monkeypatch.setattr(collection, "_metadata_values", lambda _: dict(values))

    def record(engine, now, reason, retry_at):
        records.append((now, reason, retry_at))
        values.update(
            {
                collection.SCAN_KEY: now.isoformat(),
                collection.REASON_KEY: reason,
                collection.RETRY_KEY: retry_at.isoformat() if retry_at else "",
            }
        )

    monkeypatch.setattr(collection, "_record_scan", record)
    monkeypatch.setattr(collection, "_initialize", Mock())
    return values, records


def test_successful_metadata_refresh_registers_worker_and_receipt_clock(
    monkeypatch, metadata, calendar
):
    _, records = sweep_mocks(monkeypatch)
    receipt = NOW + timedelta(seconds=2)
    capture = captured_metadata(metadata, received_at=receipt)
    fetch = Mock(return_value=capture)
    persist = Mock(return_value="a" * 64)
    monkeypatch.setattr(collection, "fetch_metadata_capture", fetch)
    monkeypatch.setattr(collection, "persist_captured_metadata", persist)
    task = object()
    engine = object()
    collection.sweep(engine, task, now=NOW, clock=lambda: receipt)
    fetch.assert_called_once_with(date(2026, 1, 1), date(2026, 12, 31))
    persist.assert_called_once_with(engine, capture)
    assert collection.PROVIDERS[collection.SOURCE_ID].calendar.as_of == receipt
    collection._initialize.assert_called_once_with(
        engine, task, collection.PROVIDERS[collection.SOURCE_ID], now=receipt
    )
    assert records == [(receipt, "OK", None)]


def test_metadata_failure_retry_survives_new_sweep_and_hides_exception(monkeypatch):
    values, records = sweep_mocks(monkeypatch)
    fetch = Mock(side_effect=TimeoutError("secret source/proxy detail"))
    monkeypatch.setattr(collection, "fetch_metadata_capture", fetch)
    engine, task = object(), object()
    collection.sweep(engine, task, now=NOW)
    assert fetch.call_count == 1
    assert records[-1] == (NOW, "METADATA_REFRESH_FAILED", NOW + timedelta(minutes=15))
    collection.sweep(engine, task, now=NOW + timedelta(minutes=14, seconds=59))
    assert fetch.call_count == 1
    collection.sweep(engine, task, now=NOW + timedelta(minutes=15))
    assert fetch.call_count == 2
    assert "secret" not in str(values)
    assert collection.PROVIDERS == {}
    collection._initialize.assert_not_called()


@pytest.mark.parametrize(
    "approval,reason",
    [("source", "SOURCE_NOT_VERIFIED"), ("calendar", "CALENDAR_NOT_APPROVED")],
)
def test_sweep_removes_revoked_provider_without_source_io(monkeypatch, calendar, approval, reason):
    provider = BaoStockProvider(collection.source_evidence(), calendar)
    _, records = sweep_mocks(monkeypatch, provider=provider)
    mapping = (
        collection.REAL_SOURCE_APPROVALS
        if approval == "source"
        else collection.REAL_CALENDAR_APPROVALS
    )
    key = collection.SOURCE_ID if approval == "source" else collection.CALENDAR_ID
    monkeypatch.delitem(mapping, key)
    collection.PROVIDERS[collection.SOURCE_ID] = provider
    collection.sweep(object(), object(), now=NOW)
    assert collection.PROVIDERS == {}
    collection.fetch_metadata_capture.assert_not_called()
    collection.load_provider.assert_not_called()
    collection._initialize.assert_not_called()
    assert records == [(NOW, reason, None)]


@pytest.mark.parametrize(
    "elapsed,refresh", [(timedelta(hours=12, seconds=-1), False), (timedelta(hours=12), True)]
)
def test_metadata_refresh_interval_and_usable_cache_retention(
    monkeypatch, calendar, elapsed, refresh
):
    provider = BaoStockProvider(collection.source_evidence(), calendar)
    _, records = sweep_mocks(monkeypatch, provider=provider)
    fetch = Mock(side_effect=TimeoutError("source unavailable"))
    monkeypatch.setattr(collection, "fetch_metadata_capture", fetch)
    now = NOW + elapsed
    collection.sweep(object(), object(), now=now)
    assert fetch.call_count == int(refresh)
    assert collection.PROVIDERS[collection.SOURCE_ID] is provider
    assert records[-1][1] == ("METADATA_REFRESH_FAILED" if refresh else "OK")


def test_unavailable_cache_with_pending_retry_removes_previous_registry(monkeypatch, calendar):
    provider = BaoStockProvider(collection.source_evidence(), calendar)
    values, _ = sweep_mocks(monkeypatch)
    values[collection.RETRY_KEY] = (NOW + timedelta(minutes=1)).isoformat()
    collection.PROVIDERS[collection.SOURCE_ID] = provider
    collection.sweep(object(), object(), now=NOW)
    assert collection.PROVIDERS == {}
    collection.fetch_metadata_capture.assert_not_called()


def test_metadata_receipt_cannot_move_backwards(monkeypatch, metadata):
    _, records = sweep_mocks(monkeypatch)
    monkeypatch.setattr(
        collection, "fetch_metadata_capture", Mock(return_value=captured_metadata(metadata))
    )
    persist = Mock()
    monkeypatch.setattr(collection, "persist_captured_metadata", persist)
    collection.sweep(object(), object(), now=NOW, clock=lambda: NOW - timedelta(seconds=1))
    persist.assert_not_called()
    assert records[-1] == (NOW, "METADATA_REFRESH_FAILED", NOW + timedelta(minutes=15))


def test_captured_metadata_adds_receipt_inside_original_calendar_transaction(
    monkeypatch, metadata, identity
):
    from laicai.market import calendar_receipt_store
    from laicai.market.calendar_receipt_contract import capture_id

    capture = captured_metadata(metadata)
    session = FakeSession(scalar_values=(identity,))
    monkeypatch.setattr(collection, "Session", lambda _: session)
    writes = []

    def store(passed_session, passed_capture, calendar):
        assert passed_session is session and session.in_transaction
        assert not session.committed
        assert passed_capture == capture
        assert calendar == collection.calendar_for_capture(capture)
        assert "INSERT INTO calendar_snapshots" in str(session.statements[-1])
        writes.append(capture_id(passed_capture))
        return writes[-1]

    monkeypatch.setattr(calendar_receipt_store, "store_calendar_receipt", store)
    assert collection.persist_captured_metadata(object(), capture) == capture_id(capture)
    assert writes == [capture_id(capture)]
    assert session.begins == 1 and session.committed


def test_plain_metadata_never_claims_a_capture_receipt(monkeypatch, metadata, identity):
    from laicai.market import calendar_receipt_store

    session = FakeSession(scalar_values=(identity,))
    monkeypatch.setattr(collection, "Session", lambda _: session)
    store = Mock(side_effect=AssertionError("plain metadata fabricated source evidence"))
    monkeypatch.setattr(calendar_receipt_store, "store_calendar_receipt", store)
    collection.persist_metadata(object(), metadata, received_at=NOW)
    assert session.committed
    store.assert_not_called()


def test_receipt_failure_propagates_outside_original_metadata_transaction(
    monkeypatch, metadata, identity
):
    from laicai.market import calendar_receipt_store

    session = FakeSession(scalar_values=(identity,))
    monkeypatch.setattr(collection, "Session", lambda _: session)
    monkeypatch.setattr(
        calendar_receipt_store,
        "store_calendar_receipt",
        Mock(side_effect=ValueError("receipt rejected")),
    )
    with pytest.raises(ValueError, match="receipt rejected"):
        collection.persist_captured_metadata(object(), captured_metadata(metadata))
    assert session.rolled_back and not session.committed


def test_capture_and_metadata_receipt_clock_must_match_before_database(monkeypatch, metadata):
    session = Mock(side_effect=AssertionError("mismatched capture opened transaction"))
    monkeypatch.setattr(collection, "Session", session)
    with pytest.raises(PipelineRejected, match="INVALID_CALENDAR_EVIDENCE"):
        collection.persist_metadata(
            object(),
            metadata,
            received_at=NOW + timedelta(seconds=1),
            capture=captured_metadata(metadata),
        )
    session.assert_not_called()


@pytest.mark.parametrize("wrong", ["oid", "schema"])
def test_captured_write_rechecks_target_before_any_instrument_lock_or_mutation(
    monkeypatch, metadata, wrong
):
    from laicai.market import calendar_receipt_target

    expected = {
        "database": "laicai_test_calendar_unit",
        "oid": 16384,
        "owner": "laicai",
        "owner_oid": 10,
        "marker": "TEST:calendar-unit",
        "system_identifier": "7700496648866530768",
    }
    actual = {**expected, "oid": 16385} if wrong == "oid" else expected
    session = FakeSession()
    statements = []

    def identify(passed, configured):
        assert passed is session and session.in_transaction
        assert not session.statements
        assert configured == (expected["database"], expected["owner"])
        return actual

    def execute(statement):
        statements.append(str(statement))
        assert str(statement) == "SELECT version_num FROM public.alembic_version"
        return SimpleNamespace(
            scalars=lambda: SimpleNamespace(
                all=lambda: [
                    "0046_forward_simulation" if wrong == "schema" else "0051_intraday_monitor"
                ]
            )
        )

    monkeypatch.setattr(calendar_receipt_target, "connection_identity", identify)
    monkeypatch.setattr(collection, "Session", lambda _: session)
    session.execute = execute
    with pytest.raises(PipelineRejected, match="CALENDAR_RECEIPT_TARGET_CHANGED"):
        collection.persist_captured_metadata(
            object(), captured_metadata(metadata), expected_database_identity=expected
        )
    assert session.rolled_back and not session.committed
    assert len(statements) == 1 and session.statements == []


def test_expected_capture_target_rejects_boolean_oid_before_database(monkeypatch, metadata):
    from laicai.market.calendar_receipt_target import TargetRejected

    session = Mock(side_effect=AssertionError("invalid target opened database"))
    monkeypatch.setattr(collection, "Session", session)
    with pytest.raises(TargetRejected):
        collection.persist_captured_metadata(
            object(),
            captured_metadata(metadata),
            expected_database_identity={
                "database": "laicai_test_calendar_unit",
                "oid": True,
                "owner": "laicai",
                "owner_oid": 10,
                "marker": None,
                "system_identifier": "7700496648866530768",
            },
        )
    session.assert_not_called()


def test_initialization_request_stays_stable_across_scans(monkeypatch, calendar):
    provider = BaoStockProvider(collection.source_evidence(), calendar)
    session = FakeSession(scalar_values=(None, None))
    monkeypatch.setattr(collection, "Session", lambda _: session)
    create = Mock()
    monkeypatch.setattr(collection, "create_run", create)
    engine, task = object(), object()
    collection._initialize(engine, task, provider, now=NOW)
    collection._initialize(engine, task, provider, now=NOW + timedelta(hours=1))
    assert create.call_count == 2
    first, second = (call.args[1] for call in create.call_args_list)
    assert first == second
    assert first.identity() == second.identity()
    assert first.decision_date == date(2026, 10, 9)
    assert first.kind == "initialization"
    assert first.request_key == "initial-local-observation"
    assert first.window_start == datetime(2026, 10, 9, 9, 30, tzinfo=UTC)
    assert first.window_end == datetime(2026, 10, 12, 6, 59, 59, tzinfo=UTC)


def test_initialization_never_replaces_already_published_observation(monkeypatch, calendar):
    provider = BaoStockProvider(collection.source_evidence(), calendar)
    session = FakeSession(scalar_values=("existing-business-observation",))
    monkeypatch.setattr(collection, "Session", lambda _: session)
    create = Mock()
    monkeypatch.setattr(collection, "create_run", create)
    collection._initialize(object(), object(), provider, now=NOW)
    create.assert_not_called()
    query = str(session.statements[0].compile(dialect=postgresql.dialect()))
    assert "observations.instrument_id" in query
    assert "observations.kind IN" in query


@pytest.mark.parametrize(
    "now",
    [
        datetime(2026, 10, 9, 7, 20, tzinfo=UTC),  # Before publication rule.
        datetime(2026, 10, 9, 9, 29, 59, tzinfo=UTC),
        datetime(2026, 10, 9, 9, 30, tzinfo=UTC),
        datetime(2026, 10, 9, 13, tzinfo=UTC),  # Formal window inclusive end.
        datetime(2026, 10, 12, 7, tzinfo=UTC),  # Next close, before new bar completion.
    ],
)
def test_initialization_gives_formal_window_and_completion_priority(monkeypatch, calendar, now):
    provider = BaoStockProvider(collection.source_evidence(), calendar)
    session = Mock(side_effect=AssertionError("initialization should not open transaction"))
    monkeypatch.setattr(collection, "Session", session)
    collection._initialize(object(), object(), provider, now=now)
    session.assert_not_called()


def test_status_does_not_fetch_or_register_worker(monkeypatch, calendar):
    session = FakeSession()
    monkeypatch.setattr(collection, "Session", lambda _: session)
    monkeypatch.setattr(collection, "_metadata_values", lambda _: {})
    provider = BaoStockProvider(collection.source_evidence(), calendar)
    monkeypatch.setattr(collection, "load_provider", Mock(return_value=provider))
    status = collection.collection_state(object(), enabled=True, now=NOW)
    assert status["status"] == "configured"
    assert status["metadata_as_of"] == NOW
    assert status["worker_last_scan"] is None
    assert collection.PROVIDERS == {}
    collection.fetch_metadata_capture.assert_not_called()


def test_status_sanitizes_unknown_worker_reason_and_invalid_timestamp(monkeypatch):
    monkeypatch.setattr(collection, "Session", lambda _: FakeSession())
    monkeypatch.setattr(
        collection,
        "_metadata_values",
        lambda _: {
            collection.SCAN_KEY: "not a time",
            collection.REASON_KEY: "sensitive raw upstream response",
        },
    )
    monkeypatch.setattr(collection, "load_provider", Mock(return_value=None))
    status = collection.collection_state(object(), enabled=True, now=NOW)
    assert status["reason_code"] == "CALENDAR_NOT_READY"
    assert status["worker_last_scan"] is None
    assert status["worker_reason"] is None
    assert "sensitive" not in str(status)


def test_retry_scan_receipt_is_one_transaction_with_three_durable_upserts(monkeypatch):
    session = FakeSession()
    monkeypatch.setattr(collection, "Session", lambda _: session)
    retry = NOW + timedelta(minutes=15)
    collection._record_scan(object(), NOW, "METADATA_REFRESH_FAILED", retry)
    assert session.begins == 1
    assert session.committed
    assert len(session.statements) == 3
    writes = [statement.compile(dialect=postgresql.dialect()) for statement in session.statements]
    assert all("ON CONFLICT (key) DO UPDATE" in str(statement) for statement in writes)
    assert {statement.params["key"]: statement.params["value"] for statement in writes} == {
        collection.SCAN_KEY: NOW.isoformat(),
        collection.REASON_KEY: "METADATA_REFRESH_FAILED",
        collection.RETRY_KEY: retry.isoformat(),
    }
