"""Current wire semantics in newly owned 0040 databases, never live collection.

Legacy rows below are explicit valid historical fixture INSERTs, not current
writer publication. No trigger is disabled and no existing database is adopted.
Every HTTP read uses production routers, actual UTC, RR/RO and full fingerprints.
"""

import json
import os
from copy import deepcopy
from datetime import UTC, datetime

import pytest
from accept_account_matrix import fingerprint
from sqlalchemy import select
from sqlalchemy.orm import Session
from stock_profile_semantics_support import versioned_batch
from test_stock_profile_contract import parse
from test_stock_profile_http_pg import PATH, _get
from test_stock_profile_http_pg import stock_client as stock_client
from test_stock_profile_read_contract import later_batch
from test_stock_profiles_pg import FLAGS, INSTRUMENT_ID, _rows, _write
from test_stock_profiles_pg import stock_env as stock_env
from test_task_source_capture_pg import _safe_pg

from laicai.market import catalog, stock_profiles, watchlist
from laicai.market.models import Instrument
from laicai.market.stock_profile_facts import receipt_id, semantic_digest
from laicai.market.stock_profile_models import StockProfileReceipt, StockProfileSnapshot

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in FLAGS),
        reason="Explicit stock profile acceptance and isolated owned TEST flags required",
    ),
]


@pytest.fixture(autouse=True)
def actual_http_clock(stock_env, monkeypatch):
    # The shared fixture prepares old bounded facts; HTTP admission is real UTC.
    monkeypatch.setattr(stock_profiles, "utc_now", lambda: datetime.now(UTC))


@pytest.fixture
def capture(record_testsuite_property):
    def record(payload, *, database):
        encoded = json.dumps({"path": PATH, "query": {}, "payload": payload}, sort_keys=True)
        assert database not in encoded and "postgresql" not in encoded.lower()
        assert '"password"' not in encoded.lower()
        record_testsuite_property("stock_profile_public_dto", encoded)

    return record


def append_legacy_fixture(env, batch, *, ordinal):
    """Append known-format historical test rows; never call the current writer."""
    assert batch.contract in {"stock-profile/v1", "stock-profile/v2"}
    with Session(env.engine) as session, session.begin():
        identifier = semantic_digest(batch)
        if session.get(StockProfileSnapshot, identifier) is None:
            session.add(
                StockProfileSnapshot(
                    id=identifier,
                    instrument_id=INSTRUMENT_ID,
                    received_at=batch.received_at,
                    payload=batch.model_dump(mode="json"),
                )
            )
            session.flush()
        session.add(
            StockProfileReceipt(
                id=receipt_id(batch),
                instrument_id=INSTRUMENT_ID,
                snapshot_id=identifier,
                ordinal=ordinal,
                received_at=batch.received_at,
                payload=batch.model_dump(mode="json"),
            )
        )
        identity = session.get(Instrument, INSTRUMENT_ID)
        capabilities = deepcopy(identity.capabilities)
        capabilities["profile"] = {
            "status": "available",
            "reason_code": "STOCK_DISPLAY_PROFILE",
            "reason": catalog._STOCK_LEGACY_REASONS[("profile", "STOCK_DISPLAY_PROFILE")][0],
        }
        identity.capabilities = capabilities


@_safe_pg()
def test_v2_history_stays_private_then_v3_publication_preserves_global_ordinals(
    stock_env, stock_client, capture
):
    empty = _get(stock_client, stock_env, PATH, capture=capture)
    assert empty["contract"] == "stock-profile-read/v3" and empty["profile"] is None
    original = versioned_batch(2)
    later = versioned_batch(2, minutes=1)
    append_legacy_fixture(stock_env, original, ordinal=1)
    first = _get(stock_client, stock_env, PATH, capture=capture)
    append_legacy_fixture(stock_env, later, ordinal=2)
    legacy = _get(stock_client, stock_env, PATH, capture=capture)
    assert first == legacy == empty
    legacy_snapshots, legacy_receipts = (
        _rows(stock_env, StockProfileSnapshot),
        _rows(stock_env, StockProfileReceipt),
    )
    current = later_batch(parse(), minutes=2)
    publication = _write(stock_env, current)
    assert publication["snapshot_created"] is publication["receipt_created"] is True
    second = _get(stock_client, stock_env, PATH, capture=capture)
    latest = later_batch(parse(), minutes=3)
    result = _write(stock_env, latest)
    assert result["snapshot_created"] is False and result["receipt_created"] is True
    final = _get(stock_client, stock_env, PATH, capture=capture)
    assert second["profile"] == final["profile"]
    assert final["profile"]["snapshot_id"] == semantic_digest(current)
    assert final["profile"]["snapshot_id"] != semantic_digest(original)
    assert final["latest_receipt"]["receipt_id"] == receipt_id(latest)
    for response in (second, final):
        assert "implemented" not in json.dumps(response)
        assert response["profile"]["contract"] == "stock-profile-projection/v2"
        assert response["profile"]["source_contract"] == "stock-profile/v3"
    with Session(stock_env.engine) as session:
        assert list(
            session.scalars(
                select(StockProfileReceipt.ordinal).order_by(StockProfileReceipt.ordinal)
            )
        ) == [1, 2, 3, 4]
    assert [
        row
        for row in _rows(stock_env, StockProfileSnapshot)
        if row["id"] in {item["id"] for item in legacy_snapshots}
    ] == legacy_snapshots
    assert [
        row
        for row in _rows(stock_env, StockProfileReceipt)
        if row["id"] in {item["id"] for item in legacy_receipts}
    ] == legacy_receipts


@_safe_pg()
def test_current_writer_refuses_legacy_replay_and_cross_version_relabelling(stock_env):
    legacy = versioned_batch(1)
    append_legacy_fixture(stock_env, legacy, ordinal=1)
    before = fingerprint(stock_env.engine)
    candidates = [legacy, legacy.model_dump(mode="json")]
    forged = later_batch(parse()).model_dump(mode="json")
    forged["parser_version"] = "600519-display-profile/v1"
    candidates.append(forged)
    for batch in candidates:
        with pytest.raises(stock_profiles.StockProfileStorageRejected):
            _write(stock_env, batch)
        assert fingerprint(stock_env.engine) == before


@_safe_pg()
def test_new_v3_exact_retry_and_a_b_a_preserve_first_fact_and_monotonic_receipts(
    stock_env, stock_client
):
    a = parse()
    first = _write(stock_env, a)
    before = fingerprint(stock_env.engine)
    assert _write(stock_env, a) == {**first, "snapshot_created": False, "receipt_created": False}
    assert fingerprint(stock_env.engine) == before
    b = later_batch(a, changed=True)
    _write(stock_env, b)
    again = later_batch(a, minutes=2)
    result = _write(stock_env, again)
    assert result["snapshot_id"] == first["snapshot_id"] and result["snapshot_created"] is False
    assert result["receipt_created"] is True
    body = _get(stock_client, stock_env, PATH)
    assert body["profile"]["received_at"] == a.model_dump(mode="json")["received_at"]
    assert body["latest_receipt"]["receipt_id"] == receipt_id(again)
    with Session(stock_env.engine) as session:
        rows = list(
            session.scalars(select(StockProfileReceipt).order_by(StockProfileReceipt.ordinal))
        )
        assert [row.ordinal for row in rows] == [1, 2, 3]


@_safe_pg()
def test_corrupt_newest_receipt_blocks_http_and_publication_without_old_good_fallback(
    stock_env, stock_client
):
    initial = parse()
    result = _write(stock_env, initial)
    bad = later_batch(initial)
    with Session(stock_env.engine) as session, session.begin():
        session.add(
            StockProfileReceipt(
                id="f" * 64,
                instrument_id=INSTRUMENT_ID,
                snapshot_id=result["snapshot_id"],
                ordinal=2,
                received_at=bad.received_at,
                payload=bad.model_dump(mode="json"),
            )
        )
    _get(stock_client, stock_env, PATH, status=503, code="STOCK_PROFILE_RECEIPT_MISMATCH")
    before = fingerprint(stock_env.engine)
    with pytest.raises(stock_profiles.StockProfileStorageRejected):
        _write(stock_env, later_batch(initial, minutes=2))
    assert fingerprint(stock_env.engine) == before


@_safe_pg()
def test_catalog_overview_and_watchlist_project_old_capability_copy_without_database_writes(
    stock_env, stock_client
):
    append_legacy_fixture(stock_env, versioned_batch(1), ordinal=1)
    watchlist.add_watchlist(stock_env.engine, catalog.stock_candidate_instrument())
    with Session(stock_env.engine) as session:
        stored = deepcopy(session.get(Instrument, INSTRUMENT_ID).capabilities)
    listing = _get(stock_client, stock_env, "/api/v1/instruments", params={"q": "600519"})
    overview = _get(stock_client, stock_env, f"/api/v1/instruments/{INSTRUMENT_ID}/overview")
    selected = _get(stock_client, stock_env, "/api/v1/watchlist")
    for value in (listing["items"][0], overview["instrument"], selected["items"][0]["instrument"]):
        assert value["capabilities"]["profile"]["reason"] == catalog.STOCK_PROFILE_PUBLIC_REASON
        assert value["capabilities"]["distributions"]["reason"] == (
            catalog.STOCK_DISTRIBUTION_PUBLIC_REASON
        )
        for key, capability in value["capabilities"].items():
            assert capability["status"] == stored[key]["status"]
            assert capability["reason_code"] == stored[key]["reason_code"]
    with Session(stock_env.engine) as session:
        assert session.get(Instrument, INSTRUMENT_ID).capabilities == stored
