"""Pure storage reconstruction guards, without a database or source access."""

from contextlib import nullcontext
from datetime import timedelta
from types import SimpleNamespace

import pytest
from test_stock_profile_contract import NOW, parse
from test_stock_profile_read_contract import later_batch

from laicai.market import stock_profiles as storage
from laicai.market.stock_profile_facts import admit, receipt_id, semantic_digest
from laicai.market.stock_profile_read_contract import EVIDENCE_PATHS


def snapshot(batch=None):
    batch = batch or parse()
    return SimpleNamespace(
        id=semantic_digest(batch),
        instrument_id=batch.instrument_id,
        received_at=batch.received_at,
        payload=batch.model_dump(mode="json"),
    )


def receipt(batch=None):
    batch = batch or parse()
    return SimpleNamespace(
        id=receipt_id(batch),
        snapshot_id=semantic_digest(batch),
        instrument_id=batch.instrument_id,
        ordinal=1,
        received_at=batch.received_at,
        payload=batch.model_dump(mode="json"),
    )


def test_exact_snapshot_and_receipt_reconstruction():
    assert storage._snapshot_batch(snapshot(), now=NOW) == parse()
    assert storage._receipt_fields(receipt(), now=NOW) == parse()


def test_actual_database_must_equal_explicit_engine_configuration():
    operations = []
    session = SimpleNamespace(
        get_bind=lambda: SimpleNamespace(
            engine=SimpleNamespace(url=SimpleNamespace(database="laicai_test_stock"))
        ),
        scalar=lambda statement: operations.append(str(statement)) or "laicai_test_stock",
    )
    storage._database(session)
    assert operations == ["SELECT current_database()"]
    session.scalar = lambda _statement: "laicai_local_20261019"
    with pytest.raises(storage.StockProfileStorageRejected, match="DATABASE_IDENTITY_MISMATCH"):
        storage._database(session)


def test_exact_stock_identity_never_borrows_etf_or_fixture_permission():
    identity = SimpleNamespace(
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
    assert storage._identity(identity).asset_type == "stock"
    for field, value in (
        ("asset_type", "etf"),
        ("verification_status", "fixture"),
        ("currency", "USD"),
        ("symbol", "510300"),
        ("name", " "),
        ("capabilities", {"profile": {"status": "available", "reason_code": "x", "reason": "x"}}),
    ):
        bad = SimpleNamespace(**{**vars(identity), field: value})
        with pytest.raises(storage.StockProfileStorageRejected, match="IDENTITY_MISMATCH"):
            storage._identity(bad)


@pytest.mark.parametrize(
    "change",
    [
        {"id": "a" * 64},
        {"instrument_id": "XSHG:510300"},
        {"received_at": NOW - timedelta(seconds=1)},
        {"payload": {}},
    ],
)
def test_snapshot_metadata_and_full_original_payload_must_agree(change):
    row = snapshot()
    vars(row).update(change)
    with pytest.raises(
        storage.StockProfileStorageRejected, match="STOCK_PROFILE_SNAPSHOT_MISMATCH"
    ):
        storage._snapshot_batch(row, now=NOW)


@pytest.mark.parametrize(
    "change",
    [
        {"id": "a" * 64},
        {"snapshot_id": "a" * 64},
        {"instrument_id": "XSHG:510300"},
        {"received_at": NOW - timedelta(seconds=1)},
        {"payload": {}},
        {"ordinal": True},
        {"ordinal": 0},
        {"ordinal": -1},
        {"ordinal": 2**63},
    ],
)
def test_receipt_metadata_hash_semantic_link_and_ordinal_are_checked(change):
    row = receipt()
    vars(row).update(change)
    with pytest.raises(storage.StockProfileStorageRejected, match="STOCK_PROFILE_RECEIPT_MISMATCH"):
        storage._receipt_fields(row, now=NOW)


def test_reconstruction_requires_original_snapshot_and_exact_first_receipt():
    saved, check = snapshot(), receipt()

    class Session:
        def get(self, model, identifier):
            if model is storage.StockProfileSnapshot and identifier == saved.id:
                return saved
            if model is storage.StockProfileReceipt and identifier == check.id:
                return check

    assert storage._validated_receipt(Session(), check, now=NOW)[1:] == (parse(), parse())
    saved.received_at = NOW - timedelta(seconds=1)
    with pytest.raises(storage.StockProfileStorageRejected):
        storage._validated_receipt(Session(), check, now=NOW)


def test_no_snapshot_or_detached_origin_never_becomes_valid_history():
    check, saved = receipt(), snapshot()
    with pytest.raises(
        storage.StockProfileStorageRejected, match="STOCK_PROFILE_SNAPSHOT_MISMATCH"
    ):
        storage._validated_receipt(SimpleNamespace(get=lambda *_: None), check, now=NOW)
    with pytest.raises(storage.StockProfileStorageRejected, match="STOCK_PROFILE_RECEIPT_MISMATCH"):
        storage._validated_receipt(
            SimpleNamespace(
                get=lambda model, _id: saved if model is storage.StockProfileSnapshot else None
            ),
            check,
            now=NOW,
        )


@pytest.mark.parametrize("stale_source", ["all", *range(7)])
def test_new_outer_receipt_cannot_reuse_or_backdate_any_previous_source_receipt(
    monkeypatch, stale_source
):
    original = parse()
    value = later_batch(original, changed_hash=stale_source != "all").model_dump(mode="json")
    paths = EVIDENCE_PATHS if stale_source == "all" else [EVIDENCE_PATHS[stale_source]]
    for section, name in paths:
        value[section][name]["received_at"] = getattr(
            getattr(original, section), name
        ).received_at.isoformat()
    identity = SimpleNamespace(capabilities={"profile": SimpleNamespace(status="available")})
    monkeypatch.setattr(storage, "utc_now", lambda: NOW + timedelta(hours=1))
    monkeypatch.setattr(storage, "_database", lambda _session: None)
    monkeypatch.setattr(storage, "_identity", lambda _identity: identity)
    monkeypatch.setattr(storage, "_latest", lambda _session: receipt(original))
    monkeypatch.setattr(
        storage, "_validated_receipt", lambda *_args, **_kwargs: (snapshot(), original, original)
    )

    def no_insert(*_args, **_kwargs):
        raise AssertionError("STALE_SOURCE_REACHED_PUBLICATION")

    session = SimpleNamespace(
        no_autoflush=nullcontext(),
        scalar=lambda _statement: identity,
        get=lambda *_args: None,
        execute=no_insert,
    )
    with pytest.raises(storage.StockProfileStorageRejected, match="RECEIPT_ORDER_INVALID"):
        storage.publish(session, value)


@pytest.mark.parametrize("index", range(7))
def test_correctly_hashed_latest_with_backdated_source_rejects_validation_replay_and_publish(
    monkeypatch, index
):
    original = parse()
    payload = later_batch(original).model_dump(mode="json")
    section, name = EVIDENCE_PATHS[index]
    payload[section][name]["received_at"] = getattr(
        getattr(original, section), name
    ).received_at - timedelta(microseconds=1)
    bad = admit(payload, now=NOW + timedelta(hours=1))
    saved, first, current = snapshot(original), receipt(original), receipt(bad)
    current.ordinal = 2
    # This row has the correct full-payload digest and semantic snapshot link;
    # the rejection must therefore prove temporal consistency, not a fake hash.
    assert current.id == receipt_id(bad)
    assert current.snapshot_id == saved.id
    identity = SimpleNamespace(capabilities={"profile": SimpleNamespace(status="available")})

    def get(model, identifier):
        if model is storage.StockProfileSnapshot and identifier == saved.id:
            return saved
        if model is storage.StockProfileReceipt:
            return {first.id: first, current.id: current}.get(identifier)

    def no_insert(*_args, **_kwargs):
        raise AssertionError("BAD_LATEST_REACHED_PUBLICATION")

    session = SimpleNamespace(
        no_autoflush=nullcontext(), scalar=lambda _statement: identity, get=get, execute=no_insert
    )
    monkeypatch.setattr(storage, "utc_now", lambda: NOW + timedelta(hours=1))
    monkeypatch.setattr(storage, "_database", lambda _session: None)
    monkeypatch.setattr(storage, "_identity", lambda _identity: identity)
    monkeypatch.setattr(storage, "_latest", lambda _session: current)
    with pytest.raises(storage.StockProfileStorageRejected, match="STOCK_PROFILE_RECEIPT_MISMATCH"):
        storage._validated_receipt(session, current, now=NOW + timedelta(hours=1))
    for attempted in (original, later_batch(original, minutes=2)):
        with pytest.raises(
            storage.StockProfileStorageRejected, match="STOCK_PROFILE_RECEIPT_MISMATCH"
        ):
            storage.publish(session, attempted)
