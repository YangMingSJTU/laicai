"""Pure DTO/cursor/projection tests; never PG, external IO or a server."""

import base64
import json
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from stock_distribution_query_read_support import loaded_query
from stock_distribution_query_support import START

from laicai.market import stock_distribution_query_read as reader
from laicai.market.stock_distribution_query_contract import _digest
from laicai.market.stock_distribution_query_read_contract import (
    CURSOR_CONTRACT,
    QUERY_SCOPE_HASH,
    StockDistributionQueryRead,
    StockDistributionQueryReadRejected,
    admit_read,
    decode_cursor,
    empty_query,
    project_query,
)

CHECKED = START + timedelta(days=1)
ID = "XSHG:600519"


def value(*, limit=5, offset=0, later=False):
    return project_query(loaded_query(later=later), checked_at=CHECKED, limit=limit, offset=offset)


def cursor_change(cursor, **changes):
    body = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
    body.update(changes)
    body.pop("checksum")
    body["checksum"] = _digest(body)
    return (
        base64.urlsafe_b64encode(json.dumps(body, sort_keys=True, separators=(",", ":")).encode())
        .decode()
        .rstrip("=")
    )


def test_read_slices_only_requested_items_and_evidence_has_no_repeated_records():
    output = value()
    assert len(output["items"]) == 5 and output["snapshot"]["total_reported"] == 9
    assert output["contract"] == "stock-distribution-query-read/v1"
    assert output["snapshot"]["listing_complete_for_query"] is True
    assert output["snapshot"]["economic_history_complete"] == "unverified"
    assert output["snapshot"]["ttm_coverage"] == "unverified"
    assert output["snapshot"]["server_snapshot_atomicity"] == "unverified"
    assert output["snapshot"]["ttm_cash_per_share"] is output["snapshot"]["ttm_yield"] is None
    assert "records" not in output["snapshot"] and "records" not in output["receipt"]
    for turn in output["receipt"]["rounds"]:
        for page in turn["pages"]:
            assert set(page) == {
                "page_no",
                "total",
                "request_url",
                "raw_sha256",
                "raw_size",
                "received_at",
                "metadata_digest",
            }
    for row in output["items"]:
        assert row["status"] == "reported"
        assert row["implementation_status"] == row["payment_status"] == "unverified"
        assert row["gross_cash_per_share"] == "1.23450"
        assert dict(row["raw_fields"])["A_AFTR_TAX_DIV"] == "1.2345或0.9876"
    assert output["next_cursor"] is not None
    context = decode_cursor(output["next_cursor"], limit=5)
    final = project_query(loaded_query(), checked_at=CHECKED, limit=5, offset=context["offset"])
    assert [row["position"] for row in final["items"]] == [6, 7, 8, 9]
    assert final["context"]["receipt_id"] == output["context"]["receipt_id"]
    assert final["next_cursor"] is None


def test_checked_time_can_be_2027_while_original_source_evidence_remains_2026():
    checked = datetime(2027, 4, 1, tzinfo=UTC)
    output = project_query(loaded_query(later=True), checked_at=checked, limit=5, offset=0)
    assert admit_read(output, now=checked).checked_at == checked
    assert output["receipt"]["completed_at"].startswith("2026-")


def test_db_session_timezone_is_normalized_to_strict_utc_wire_without_relabeling():
    loaded = loaded_query(later=True)
    expected = project_query(loaded, checked_at=CHECKED, limit=5, offset=0)
    for metadata in (loaded["snapshot"], loaded["receipt"]):
        for key in ("started_at", "completed_at", "recorded_at"):
            metadata[key] = metadata[key].astimezone(ZoneInfo("Asia/Shanghai"))
    assert project_query(loaded, checked_at=CHECKED, limit=5, offset=0) == expected
    expected["snapshot"]["recorded_at"] = loaded["snapshot"]["recorded_at"].isoformat()
    with pytest.raises(StockDistributionQueryReadRejected):
        admit_read(expected, now=CHECKED)


def test_same_fact_new_receipt_keeps_snapshot_metadata_and_pins_a_distinct_cursor():
    original, later = value(), value(later=True)
    assert original["snapshot"] == later["snapshot"]
    assert original["context"]["snapshot_id"] == later["context"]["snapshot_id"]
    assert original["receipt"]["id"] != later["receipt"]["id"]
    assert original["next_cursor"] != later["next_cursor"]
    assert (
        decode_cursor(original["next_cursor"], limit=5)["receipt_id"] == original["receipt"]["id"]
    )


def test_empty_has_no_success_context_or_complete_empty_history():
    output = empty_query(checked_at=CHECKED)
    assert output["data_mode"] == "unavailable"
    assert output["quality"]["status"] == "not_collected"
    assert (
        output["context"]
        is output["snapshot"]
        is output["receipt"]
        is output["next_cursor"]
        is None
    )
    assert output["items"] == []
    assert "完整历史" in output["quality"]["reason"]


def test_cursor_exact_domain_scope_and_checksum_are_independently_reconstructable():
    output = value()
    raw = json.loads(
        base64.urlsafe_b64decode(output["next_cursor"] + "=" * (-len(output["next_cursor"]) % 4))
    )
    checksum = raw.pop("checksum")
    assert checksum == _digest(raw)
    assert raw == {
        "contract": CURSOR_CONTRACT,
        "instrument_id": ID,
        "snapshot_id": output["snapshot"]["id"],
        "receipt_id": output["receipt"]["id"],
        "query_scope_hash": QUERY_SCOPE_HASH,
        "limit": 5,
        "offset": 5,
    }
    assert QUERY_SCOPE_HASH == "d3d46a4433f68fee55b8b6c5cea21608e0dfd6dfbf3d25f8ccd06f92795ca1f9"


@pytest.mark.parametrize(
    "field,bad",
    [
        ("limit", True),
        ("limit", 0),
        ("limit", 21),
        ("offset", True),
        ("offset", 0),
        ("offset", 40),
        ("snapshot_id", "bad"),
        ("receipt_id", "A" * 64),
        ("contract", "other"),
        ("checksum", "a" * 64),
    ],
)
def test_damaged_or_non_exact_cursor_fails_closed(field, bad):
    good = value()["next_cursor"]
    cursor = cursor_change(good, **{field: bad})
    if field == "checksum":
        cursor = good[:-1] + ("A" if good[-1] != "A" else "B")
    with pytest.raises(StockDistributionQueryReadRejected) as caught:
        decode_cursor(cursor, limit=5)
    assert caught.value.code == "STOCK_DISTRIBUTION_QUERY_CURSOR_INVALID"


@pytest.mark.parametrize(
    "field,bad", [("limit", 6), ("instrument_id", "XSHG:510300"), ("query_scope_hash", "b" * 64)]
)
def test_validly_encoded_but_wrong_context_is_409_not_a_new_selection(field, bad):
    cursor = cursor_change(value()["next_cursor"], **{field: bad})
    with pytest.raises(StockDistributionQueryReadRejected) as caught:
        decode_cursor(cursor, limit=5)
    assert caught.value.status == 409 and caught.value.code.endswith("CONTEXT_MISMATCH")


@pytest.mark.parametrize("cursor", ["", "=", "bad+token", "A" * 2049, "e30", "PRIVATE_SECRET"])
def test_cursor_bad_encoding_and_shape_are_static(cursor):
    with pytest.raises(StockDistributionQueryReadRejected) as caught:
        decode_cursor(cursor, limit=5)
    assert str(caught.value) == "STOCK_DISTRIBUTION_QUERY_CURSOR_INVALID"


@pytest.mark.parametrize(
    "change",
    [
        lambda p: p.update(contract="stock-profile-read/v2"),
        lambda p: p.update(extra="PRIVATE"),
        lambda p: p["context"].update(limit=True),
        lambda p: p["context"].update(offset=1),
        lambda p: p["context"].update(snapshot_id="e" * 64),
        lambda p: p["context"].update(receipt_id="f" * 64),
        lambda p: p["context"].update(query_scope_hash="f" * 64),
        lambda p: p["snapshot"].update(listing_complete_for_query=1),
        lambda p: p["snapshot"].update(economic_history_complete="verified"),
        lambda p: p["snapshot"].update(ttm_coverage="verified"),
        lambda p: p["snapshot"].update(ttm_yield="0.02"),
        lambda p: p["snapshot"].update(ttm_cash_per_share="5"),
        lambda p: p["snapshot"].update(server_snapshot_atomicity="verified"),
        lambda p: p["snapshot"].update(query_scope=[["COMPANY_CODE", "other"]]),
        lambda p: p["receipt"].update(ordinal=True),
        lambda p: p["receipt"]["rounds"].reverse(),
        lambda p: p["receipt"]["rounds"][0]["pages"].pop(),
        lambda p: p["receipt"]["rounds"][0]["pages"][0].update(records=[]),
        lambda p: p["receipt"]["rounds"][0]["pages"][0].update(metadata_digest="b" * 64),
        lambda p: p["receipt"]["rounds"][0]["pages"][0].update(total=10),
        lambda p: p["receipt"]["rounds"][0]["pages"][0].update(raw_size=65537),
        lambda p: p["items"][0].update(status="implemented"),
        lambda p: p["items"][0].pop("payment_status"),
        lambda p: p["items"][0].update(implementation_status="verified"),
        lambda p: p["items"][0].update(gross_cash_per_share="1.2345" + "9"),
        lambda p: p["items"].reverse(),
        lambda p: p["items"].pop(),
        lambda p: p.update(next_cursor=None),
    ],
)
def test_closed_page_rejects_invalid_membership_evidence_and_promoted_status(change):
    output = value()
    change(output)
    with pytest.raises(StockDistributionQueryReadRejected):
        admit_read(output, now=CHECKED)


def test_projection_rechecks_full_source_even_if_bad_record_is_outside_the_page():
    loaded = loaded_query(total=40)
    row = loaded["batch"].records[-1].model_copy(update={"gross_cash_per_share": "999"})
    loaded["batch"] = loaded["batch"].model_copy(
        update={"records": (*loaded["batch"].records[:-1], row)}
    )
    with pytest.raises(StockDistributionQueryReadRejected):
        project_query(loaded, checked_at=CHECKED, limit=5, offset=0)


@pytest.mark.parametrize("anchor", ["snapshot", "receipt"])
def test_projection_rejects_metadata_detached_from_validated_batch(anchor):
    loaded = loaded_query()
    loaded[anchor]["id"] = "e" * 64
    with pytest.raises(StockDistributionQueryReadRejected):
        project_query(loaded, checked_at=CHECKED, limit=5, offset=0)


def test_constructed_dto_cannot_bypass_revalidation_or_change_read_time():
    output = admit_read(value(), now=CHECKED)
    forged = output.model_copy(update={"items": output.items[::-1]})
    forged = StockDistributionQueryRead.model_construct(**forged.__dict__)
    with pytest.raises(StockDistributionQueryReadRejected):
        admit_read(forged, now=CHECKED)
    with pytest.raises(StockDistributionQueryReadRejected):
        admit_read(output, now=CHECKED + timedelta(microseconds=1))


def test_reader_loads_fixed_receipt_after_new_same_fact_head_arrives(monkeypatch):
    first, latest = loaded_query(), loaded_query(later=True)
    calls = []

    def load(_session, identity, **options):
        calls.append((identity, options))
        return latest if options["receipt_id"] is None else first

    monkeypatch.setattr(reader.storage, "load_query", load)
    session = SimpleNamespace(no_autoflush=nullcontext())
    initial = project_query(first, checked_at=CHECKED, limit=5, offset=0)
    page = reader.load_page(session, ID, cursor=initial["next_cursor"], now=CHECKED)
    assert page["receipt"]["id"] == first["receipt"]["id"]
    assert page["receipt"]["id"] != latest["receipt"]["id"]
    assert calls[0][1]["snapshot_id"] == first["snapshot"]["id"]
    assert calls[0][1]["receipt_id"] == first["receipt"]["id"]


def test_reader_does_not_turn_missing_fixed_anchors_into_current_or_empty(monkeypatch):
    monkeypatch.setattr(reader.storage, "load_query", lambda *_a, **_k: None)
    session = SimpleNamespace(no_autoflush=nullcontext())
    assert reader.load_page(session, ID, now=CHECKED)["data_mode"] == "unavailable"
    with pytest.raises(StockDistributionQueryReadRejected):
        reader.load_page(session, ID, now=CHECKED, cursor=value()["next_cursor"])
