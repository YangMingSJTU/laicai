"""Detached document-store checks: no database, source, process or PDF decoder."""

import re
from contextlib import nullcontext
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from test_moutai_share_evidence_collection import NOW, bundle

from laicai.market import stock_share_evidence_store as storage
from laicai.market.models import Instrument
from laicai.market.stock_share_evidence_contract import assemble
from laicai.market.stock_share_evidence_models import MAX_ORDINAL


def batch(*, seconds=0, tag="A", precise=False):
    value = bundle(start=NOW + timedelta(seconds=seconds), tag=tag)
    if precise:
        raw = value.model_dump(mode="json")
        raw["started_at"] = re.sub(r"([.][0-9]{6})([+]00:00)$", r"\g<1>1\2", raw["started_at"])
        raw["completed_at"] = re.sub(r"([.][0-9]{6})([+]00:00)$", r"\g<1>9\2", raw["completed_at"])
        for document in raw["documents"]:
            document["received_at"] = re.sub(
                r"([.][0-9]{6})([+]00:00)$", r"\g<1>5\2", document["received_at"]
            )
        value = raw
    return assemble(value)


def identity():
    return SimpleNamespace(
        id="XSHG:600519",
        symbol="600519",
        venue="XSHG",
        name="贵州茅台",
        asset_type="stock",
        currency="CNY",
        timezone="Asia/Shanghai",
        verification_status="unverified",
        capabilities={
            key: {"status": "not_connected", "reason_code": "TEST_PENDING", "reason": "Pending"}
            for key in ("profile", "daily_bars", "distributions", "research", "simulation")
        },
    )


class Session:
    def __init__(self):
        self.rows = {}
        self.instrument = identity()
        self.physical_instrument = None
        self.database = self.connected = "laicai_test_stock_share_evidence"
        self.no_autoflush = nullcontext()
        self.calls = []
        self.observed = NOW + timedelta(seconds=1)
        self.recorded = self.observed + timedelta(microseconds=1)

    def get_bind(self):
        return SimpleNamespace(engine=SimpleNamespace(url=SimpleNamespace(database=self.database)))

    def scalar(self, statement):
        sql = str(statement)
        self.calls.append(sql)
        if sql == "SELECT current_database()":
            return self.connected
        if sql == "SELECT clock_timestamp()":
            return self.recorded
        description = statement.column_descriptions[0]
        model = description["entity"]
        if model is Instrument:
            assert "FOR UPDATE" in sql
            return self.instrument
        values = [row for (kind, _), row in self.rows.items() if kind is model]
        parameters = statement.compile().params
        if model is storage.Receipt:
            if "ordinal_1" in parameters:
                return next((row for row in values if row.ordinal == parameters["ordinal_1"]), None)
            return max(values, key=lambda row: row.ordinal, default=None)
        assert model is storage.Snapshot and description["name"] == "id"
        return values[0].id if values else None

    def get(self, model, identifier):
        self.calls.append("GET " + model.__tablename__)
        return self.instrument if model is Instrument else self.rows.get((model, identifier))

    def execute(self, statement):
        self.calls.append(str(statement))
        if getattr(statement, "is_select", False):
            assert [table.name for table in statement.get_final_froms()] == ["instruments"]
            row = self.physical_instrument or self.instrument
            return SimpleNamespace(
                mappings=lambda: SimpleNamespace(
                    one_or_none=lambda: deepcopy(vars(row)) if row is not None else None
                )
            )
        assert str(statement).startswith("INSERT INTO stock_share_evidence_")
        model = {
            storage.Snapshot.__tablename__: storage.Snapshot,
            storage.Receipt.__tablename__: storage.Receipt,
        }[statement.table.name]
        values = deepcopy(statement.compile().params)
        assert (model, values["id"]) not in self.rows
        self.rows[model, values["id"]] = SimpleNamespace(**values)

    def flush(self, *_):
        pytest.fail("Explicit flush is not allowed")

    def commit(self):
        pytest.fail("Caller owns commit")

    def rollback(self):
        pytest.fail("Caller owns rollback")


@pytest.fixture
def saved(monkeypatch):
    session = Session()
    monkeypatch.setattr(storage, "utc_now", lambda: session.observed)
    return session


def publish(session, value):
    session.observed = datetime.fromisoformat(value.bundle.completed_at) + timedelta(seconds=1)
    session.recorded = session.observed + timedelta(microseconds=1)
    result = storage.publish(session, value)
    # A later read starts after the DB registration, not at the writer's
    # previously captured application clock.
    session.observed = session.recorded + timedelta(microseconds=1)
    return result


def receipts(session):
    return sorted(
        (row for (kind, _), row in session.rows.items() if kind is storage.Receipt),
        key=lambda row: row.ordinal,
    )


def test_publish_uses_db_clock_after_only_writer_lock_and_preserves_all_original_bytes(saved):
    value = batch()
    capabilities = deepcopy(saved.instrument.capabilities)
    result = publish(saved, value)
    assert result == dict(
        snapshot_id=value.semantic_digest,
        receipt_id=value.receipt_digest,
        snapshot_created=True,
        receipt_created=True,
    )
    snapshot = saved.rows[storage.Snapshot, value.semantic_digest]
    receipt = saved.rows[storage.Receipt, value.receipt_digest]
    assert snapshot.payload == receipt.payload == value.model_dump(mode="json")
    assert snapshot.recorded_at == receipt.recorded_at == saved.recorded
    assert snapshot.recorded_at != saved.observed
    assert snapshot.first_receipt_id == receipt.id and receipt.ordinal == 1
    assert saved.calls.index("SELECT clock_timestamp()") > next(
        index for index, sql in enumerate(saved.calls) if "FOR UPDATE" in sql
    )
    assert saved.instrument.capabilities == capabilities


def test_same_semantics_new_receipt_and_a_b_a_keep_first_snapshot_payload_and_registration(saved):
    original = batch()
    second = batch(seconds=10)
    changed = batch(seconds=20, tag="B")
    returned = batch(seconds=30)
    assert original.semantic_digest == second.semantic_digest == returned.semantic_digest
    assert original.semantic_digest != changed.semantic_digest
    publish(saved, original)
    initial = deepcopy(vars(saved.rows[storage.Snapshot, original.semantic_digest]))
    for value in (second, changed, returned):
        publish(saved, value)
    assert len(saved.rows) == 6  # Two fact payloads, four independent receipts.
    assert [row.ordinal for row in receipts(saved)] == [1, 2, 3, 4]
    assert vars(saved.rows[storage.Snapshot, original.semantic_digest]) == initial
    loaded = storage.load_evidence(saved, storage.INSTRUMENT_ID)
    assert loaded.batch == returned and loaded.snapshot.payload == original.model_dump(mode="json")
    assert loaded.receipt.ordinal == 4 and loaded.receipt.snapshot_id == original.semantic_digest


def test_old_exact_idempotent_retry_keeps_original_ordinal_and_times_without_new_ttl(saved):
    first = batch()
    publish(saved, first)
    publish(saved, batch(seconds=10, tag="B"))
    before = deepcopy(saved.rows)
    saved.observed += timedelta(days=100)
    saved.recorded = saved.observed
    saved.calls.clear()
    result = storage.publish(saved, first)
    assert result["receipt_created"] is result["snapshot_created"] is False
    assert saved.rows == before
    assert "SELECT clock_timestamp()" in saved.calls
    assert not any(sql.startswith("INSERT") for sql in saved.calls)


def test_same_id_committed_while_waiting_for_writer_lock_uses_post_lock_db_check_clock(saved):
    value = batch()
    publish(saved, value)
    before = deepcopy(saved.rows)
    registered = receipts(saved)[0].recorded_at
    saved.observed = registered - timedelta(microseconds=1)
    saved.recorded = registered + timedelta(microseconds=1)
    result = storage.publish(saved, value)
    assert result["receipt_created"] is result["snapshot_created"] is False
    assert saved.rows == before


@pytest.mark.parametrize("last_digit,accepted", [(8, True), (7, False), (6, False)])
def test_source_order_compares_original_100ns_not_truncated_datetimes(saved, last_digit, accepted):
    old = batch(precise=True).bundle.model_dump(mode="json")
    old["completed_at"] = "2026-10-26T14:00:00.0000067Z"
    publish(saved, assemble(old))
    new = batch(tag="B").bundle.model_dump(mode="json")
    new["started_at"] = f"2026-10-26T14:00:00.000006{last_digit}Z"
    for index, document in enumerate(new["documents"], 7):
        document["received_at"] = f"2026-10-26T14:00:00.{index:06d}0Z"
    new["completed_at"] = "2026-10-26T14:00:00.0000110Z"
    value = assemble(new)
    assert datetime.fromisoformat(old["completed_at"]) == datetime.fromisoformat(new["started_at"])
    if accepted:
        assert publish(saved, value)["receipt_created"] is True
    else:
        with pytest.raises(
            storage.StockShareEvidenceStorageRejected, match="RECEIPT_ORDER_INVALID"
        ):
            publish(saved, value)


def test_writer_refuses_to_allocate_beyond_public_safe_ordinal(saved, monkeypatch):
    previous = batch()
    value = batch(seconds=10, tag="B")
    latest = SimpleNamespace(ordinal=MAX_ORDINAL, recorded_at=NOW)
    monkeypatch.setattr(storage, "_latest", lambda _session: latest)
    monkeypatch.setattr(storage, "_validated", lambda *a, **k: (None, previous))
    with pytest.raises(storage.StockShareEvidenceStorageRejected, match="RECEIPT_ORDER_INVALID"):
        publish(saved, value)
    assert saved.rows == {}


def test_aged_read_uses_original_registration_not_current_source_ttl_and_never_writes(saved):
    value = batch()
    publish(saved, value)
    before = deepcopy(saved.rows)
    saved.calls.clear()
    loaded = storage.load_evidence(saved, storage.INSTRUMENT_ID, now=NOW + timedelta(days=100))
    assert loaded.batch == value and saved.rows == before
    assert all(sql.startswith(("SELECT", "GET ")) for sql in saved.calls)
    assert not any("FOR UPDATE" in sql or "clock_timestamp" in sql for sql in saved.calls)


def test_all_seven_source_digits_survive_exact_metadata_checks_and_roundtrip(saved):
    value = batch(precise=True)
    assert re.search(r"[.][0-9]{7}[+]00:00$", value.bundle.started_at)
    publish(saved, value)
    loaded = storage.load_evidence(saved, storage.INSTRUMENT_ID)
    assert loaded.receipt.started_at == value.bundle.started_at
    assert loaded.receipt.completed_at == value.bundle.completed_at
    assert loaded.batch.bundle.documents[0].received_at.endswith("5+00:00")
    saved.rows[storage.Receipt, value.receipt_digest].completed_at = value.bundle.completed_at[:-7]
    with pytest.raises(storage.StockShareEvidenceStorageRejected, match="RECEIPT_MISMATCH"):
        storage.load_evidence(saved, storage.INSTRUMENT_ID)


def test_frozen_batch_with_only_one_changed_100ns_metadata_digit_is_not_original_receipt(saved):
    value = batch(precise=True)
    publish(saved, value)
    row = saved.rows[storage.Receipt, value.receipt_digest]
    row.started_at = row.started_at.replace("1+00:00", "2+00:00")
    with pytest.raises(storage.StockShareEvidenceStorageRejected, match="RECEIPT_MISMATCH"):
        storage.load_evidence(saved, storage.INSTRUMENT_ID)


@pytest.mark.parametrize("where", ["snapshot", "receipt"])
@pytest.mark.parametrize(
    "field", ["id", "instrument_id", "started_at", "completed_at", "payload", "recorded_at"]
)
def test_full_original_payload_hash_identity_and_registration_are_revalidated(saved, where, field):
    value = batch()
    publish(saved, value)
    model, key = (
        (storage.Snapshot, value.semantic_digest)
        if where == "snapshot"
        else (storage.Receipt, value.receipt_digest)
    )
    row = saved.rows[model, key]
    changes = dict(
        id="a" * 64,
        instrument_id="XSHG:510300",
        started_at="invalid",
        completed_at="invalid",
        payload={"PRIVATE_CANARY": "untrusted"},
        recorded_at=NOW + timedelta(minutes=6),
    )
    setattr(row, field, changes[field])
    with pytest.raises(storage.StockShareEvidenceStorageRejected) as error:
        storage.load_evidence(saved, storage.INSTRUMENT_ID, now=NOW + timedelta(days=1))
    assert "PRIVATE_CANARY" not in str(error.value)


@pytest.mark.parametrize("ordinal", [True, 0, -1, MAX_ORDINAL + 1, "1"])
def test_bad_physical_latest_ordinal_is_not_accepted(saved, ordinal):
    value = batch()
    publish(saved, value)
    saved.rows[storage.Receipt, value.receipt_digest].ordinal = ordinal
    with pytest.raises(storage.StockShareEvidenceStorageRejected, match="RECEIPT_MISMATCH"):
        storage.load_evidence(saved, storage.INSTRUMENT_ID)


def test_bad_latest_is_never_replaced_by_valid_older_receipt_or_write(saved):
    publish(saved, batch())
    latest = batch(seconds=10, tag="B")
    publish(saved, latest)
    saved.rows[storage.Receipt, latest.receipt_digest].payload = {}
    with pytest.raises(storage.StockShareEvidenceStorageRejected):
        storage.load_evidence(saved, storage.INSTRUMENT_ID)
    with pytest.raises(storage.StockShareEvidenceStorageRejected):
        publish(saved, batch(seconds=20))
    assert len(receipts(saved)) == 2


@pytest.mark.parametrize("missing", ["snapshot", "first", "predecessor"])
def test_missing_original_snapshot_first_receipt_or_direct_predecessor_fails_closed(saved, missing):
    first, second = batch(), batch(seconds=10, tag="B")
    publish(saved, first)
    publish(saved, second)
    if missing == "snapshot":
        del saved.rows[storage.Snapshot, second.semantic_digest]
    elif missing == "first":
        saved.rows[storage.Snapshot, second.semantic_digest].first_receipt_id = "a" * 64
    else:
        del saved.rows[storage.Receipt, first.receipt_digest]
    with pytest.raises(storage.StockShareEvidenceStorageRejected):
        storage.load_evidence(saved, storage.INSTRUMENT_ID)


def test_empty_is_none_but_detached_snapshot_is_not_an_empty_success(saved):
    assert storage.load_evidence(saved, storage.INSTRUMENT_ID) is None
    value = batch()
    publish(saved, value)
    del saved.rows[storage.Receipt, value.receipt_digest]
    with pytest.raises(storage.StockShareEvidenceStorageRejected, match="RECEIPT_MISMATCH"):
        storage.load_evidence(saved, storage.INSTRUMENT_ID)


@pytest.mark.parametrize(
    "reason", ["db_before_observed", "future_source", "expired", "overlap", "clock_order"]
)
def test_new_registration_and_source_window_order_are_fail_closed(saved, reason):
    value = batch()
    if reason in {"overlap", "clock_order"}:
        publish(saved, value)
        value = batch(seconds=0 if reason == "overlap" else 10, tag="B")
    saved.observed = datetime.fromisoformat(value.bundle.completed_at) + timedelta(seconds=1)
    saved.recorded = saved.observed + timedelta(microseconds=1)
    if reason == "db_before_observed":
        saved.recorded = saved.observed - timedelta(microseconds=1)
    elif reason == "future_source":
        saved.observed = NOW
    elif reason == "expired":
        saved.recorded += timedelta(seconds=301)
    elif reason == "clock_order":
        saved.recorded = receipts(saved)[0].recorded_at
    before = len(saved.rows)
    with pytest.raises(storage.StockShareEvidenceStorageRejected):
        storage.publish(saved, value)
    assert len(saved.rows) == before


def test_incorrect_database_or_identity_and_disabled_profile_never_publish(saved):
    value = batch()
    saved.connected = "different"
    with pytest.raises(
        storage.StockShareEvidenceStorageRejected, match="DATABASE_IDENTITY_MISMATCH"
    ):
        storage.publish(saved, value)
    saved.connected = saved.database
    saved.instrument.asset_type = "etf"
    with pytest.raises(storage.StockShareEvidenceStorageRejected, match="IDENTITY_MISMATCH"):
        storage.publish(saved, value)
    saved.instrument = identity()
    saved.instrument.capabilities["profile"]["status"] = "disabled"
    with pytest.raises(storage.StockShareEvidenceStorageRejected, match="DISABLED"):
        storage.publish(saved, value)
    assert saved.rows == {}


def test_db_timezone_metadata_normalizes_only_detached_clocks_not_original_source_strings(saved):
    value = batch(precise=True)
    publish(saved, value)
    for row in saved.rows.values():
        row.recorded_at = row.recorded_at.astimezone(timezone(timedelta(hours=8)))
    before = deepcopy(saved.rows)
    assert storage.load_evidence(saved, storage.INSTRUMENT_ID).batch == value
    assert saved.rows == before


@pytest.mark.parametrize("suffix", ["PRIVATE_CANARY", None, [], True])
def test_storage_errors_never_render_unrecognized_source_text(suffix):
    error = storage.StockShareEvidenceStorageRejected(suffix)
    assert error.code == str(error) == "STOCK_SHARE_EVIDENCE_PAYLOAD_INVALID"


@pytest.mark.parametrize("action", ["publish", "read"])
def test_cached_identity_cannot_hide_current_database_profile_withdrawal(saved, action):
    publish(saved, batch())
    cached = deepcopy(vars(saved.instrument))
    physical = deepcopy(saved.instrument)
    physical.capabilities["profile"]["status"] = "disabled"
    saved.physical_instrument = physical
    with pytest.raises(storage.StockShareEvidenceStorageRejected, match="DISABLED"):
        if action == "publish":
            publish(saved, batch(seconds=10))
        else:
            storage.load_evidence(saved, storage.INSTRUMENT_ID)
    assert vars(saved.instrument) == cached  # do not refresh/expire a dirty ORM identity


@pytest.mark.parametrize("failed", [False, True])
def test_pg_test_body_outcome_reaches_lease_without_yield_fixture_or_drop_on_unknown(failed):
    from contextlib import contextmanager

    from test_stock_share_evidence_pg import UNKNOWN, retained_lease

    observed = []
    primary = AssertionError("controlled original body assertion")

    @contextmanager
    def lease():
        try:
            yield object()
        except BaseException as error:
            observed.append(("retained", vars(error).get("code"), error))
            raise
        else:
            observed.append(("dropped", None, None))

    if failed:
        with pytest.raises(AssertionError) as caught, retained_lease(lease()):
            raise primary
        assert caught.value is primary and observed == [("retained", UNKNOWN, primary)]
    else:
        with retained_lease(lease()):
            pass
        assert observed == [("dropped", None, None)]


@pytest.mark.parametrize("lookup", ["snapshot", "first", "existing", "write_snapshot", "saved"])
def test_every_cached_get_result_is_bound_to_the_original_lookup_key(saved, lookup):
    old, latest = batch(tag="B"), batch(seconds=10, tag="A")
    publish(saved, old)
    publish(saved, latest)
    original_get = saved.get

    def altered_get(model, identifier):
        if lookup in {"snapshot", "write_snapshot"}:
            if model is storage.Snapshot and identifier == latest.semantic_digest:
                return original_get(model, old.semantic_digest)
        elif lookup == "first":
            if model is storage.Receipt and identifier == latest.receipt_digest:
                return original_get(model, old.receipt_digest)
        elif lookup == "existing":
            if model is storage.Receipt and identifier == old.receipt_digest:
                return original_get(model, latest.receipt_digest)
        elif lookup == "saved":
            if model is storage.Receipt and identifier == new.receipt_digest:
                return (
                    original_get(model, old.receipt_digest)
                    if (model, identifier) in saved.rows
                    else None
                )
        return original_get(model, identifier)

    new = batch(seconds=20, tag="A")
    saved.get = altered_get
    before = deepcopy(saved.rows)
    with pytest.raises(storage.StockShareEvidenceStorageRejected):
        if lookup == "existing":
            publish(saved, old)
        elif lookup in {"write_snapshot", "saved"}:
            publish(saved, new)
        else:
            storage.load_evidence(saved, storage.INSTRUMENT_ID)
    # No refresh/expire/autoflush of a corrupted cached model is used to fix it.
    assert all(vars(saved.rows[key]) == vars(row) for key, row in before.items())


@pytest.mark.parametrize("body_fails", [False, True])
def test_pg_capability_restoration_unknown_cannot_replace_original_body(monkeypatch, body_fails):
    from contextlib import contextmanager

    import test_stock_share_evidence_pg as definition

    primary = AssertionError("controlled original body")
    secondary = RuntimeError("controlled restoration failure")
    cached = SimpleNamespace(capabilities=identity().capabilities, name="original")
    calls = []

    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def execute(self, _statement):
            calls.append("update")
            if len(calls) == 2:
                raise secondary

    engine = SimpleNamespace(begin=lambda: Connection())

    class ContextSession:
        def __init__(self, _engine):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def get(self, *_):
            return cached

    @contextmanager
    def owned(_):
        yield SimpleNamespace(engine=engine)

    def rejected(*_):
        if body_fails:
            raise primary
        raise storage.StockShareEvidenceStorageRejected("DISABLED")

    monkeypatch.setattr(definition, "owned_db", owned)
    monkeypatch.setattr(definition, "Session", ContextSession)
    monkeypatch.setattr(definition, "sample", lambda: object())
    monkeypatch.setattr(definition.storage, "publish", rejected)
    expected = primary if body_fails else secondary
    with pytest.raises(type(expected)) as caught:
        definition.test_cached_writer_identity_cannot_hide_committed_profile_withdrawal(
            lambda *_: None
        )
    assert caught.value is expected and calls == ["update", "update"]
