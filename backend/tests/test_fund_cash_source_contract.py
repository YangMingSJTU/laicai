"""Pure synthetic source-batch persistence boundaries; no artifacts or source IO."""

import hashlib
import json
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError
from test_sse_fund_cash_collection import bundle as synthetic_bundle

from laicai.market.fund_cash_source_contract import (
    MAX_PAYLOAD_BYTES,
    FundCashSourceBatch,
    FundCashSourceRejected,
    admit,
    assemble,
    receipt_digest,
    received_ticks,
    semantic_digest,
    validate_frozen,
)
from laicai.market.providers.sse_fund_cash_collection import CollectionBundle
from laicai.market.providers.sse_fund_cash_listing import parse_listing_page, validate_two_rounds


def changed_clock(value, seconds=1):
    payload = value.model_dump(mode="json")

    def shift(stamp):
        return (datetime.fromisoformat(stamp) + timedelta(seconds=seconds)).isoformat()

    payload["started_at"], payload["completed_at"] = map(
        shift, (payload["started_at"], payload["completed_at"])
    )
    for key in ("round_one", "round_two"):
        for frame in payload[key]:
            frame["received_at"] = shift(frame["received_at"])
            if frame["start"].startswith("2026"):
                frame["end"] = (
                    datetime.fromisoformat(payload["started_at"])
                    .astimezone(ZoneInfo("Asia/Shanghai"))
                    .date()
                    - timedelta(days=1)
                ).isoformat()
    for report in payload["reports"]:
        report["received_at"] = shift(report["received_at"])
    return CollectionBundle.model_validate_json(json.dumps(payload))


def changed_row(value):
    payload = value.model_dump(mode="json")
    for key in ("round_one", "round_two"):
        body = json.loads(payload[key][0]["raw_utf8"])
        body["result"][0]["TITLE"] = "未知新事项，保留来源不授予经济覆盖"
        body["pageHelp"]["data"] = body["result"]
        payload[key][0]["raw_utf8"] = json.dumps(body, ensure_ascii=False)
    return CollectionBundle.model_validate_json(json.dumps(payload))


@pytest.mark.parametrize("form", ["typed", "dict", "json", "bytes"])
def test_assemble_and_frozen_replay_support_each_closed_transport_shape(form):
    original = synthetic_bundle()
    inputs = {
        "typed": original,
        "dict": original.model_dump(mode="json"),
        "json": original.model_dump_json(),
        "bytes": original.model_dump_json().encode(),
    }
    batch = assemble(inputs[form])
    assert isinstance(batch, FundCashSourceBatch)
    assert batch.contract == "fund-cash-source/v1" and batch.instrument_id == "XSHG:510300"
    assert batch.bundle == original
    assert batch.semantic_digest == semantic_digest(batch) == semantic_digest(original)
    assert batch.receipt_digest == receipt_digest(batch) == receipt_digest(original)
    for value in (
        batch,
        batch.model_dump(mode="json"),
        batch.model_dump_json(),
        batch.model_dump_json().encode(),
    ):
        assert validate_frozen(value) == batch
    assert not hasattr(batch, "price") and not hasattr(batch, "complete")


def test_original_python_dict_with_tuples_dates_and_nested_typed_models_is_admitted():
    original = synthetic_bundle()
    batch = assemble(original.model_dump(mode="python"))
    assert validate_frozen(batch.model_dump(mode="python")) == batch
    assert validate_frozen(dict(batch.__dict__)) == batch


def test_same_facts_new_clocks_and_listing_whitespace_reuse_only_semantic_digest():
    original = synthetic_bundle()
    fresh = changed_clock(original)
    payload = fresh.model_dump(mode="json")
    for key in ("round_one", "round_two"):
        for frame in payload[key]:
            frame["raw_utf8"] = json.dumps(
                json.loads(frame["raw_utf8"]), ensure_ascii=False, indent=2
            )
    reformatted = CollectionBundle.model_validate_json(json.dumps(payload))
    batches = [assemble(value) for value in (original, fresh, reformatted)]
    assert len({batch.semantic_digest for batch in batches}) == 1
    assert len({batch.receipt_digest for batch in batches}) == 3


def test_a_b_a_preserves_fact_identity_without_reusing_the_original_receipt():
    original = synthetic_bundle()
    first, second, third = map(
        assemble, (original, changed_row(changed_clock(original)), changed_clock(original, 2))
    )
    assert first.semantic_digest == third.semantic_digest != second.semantic_digest
    assert len({value.receipt_digest for value in (first, second, third)}) == 3


@pytest.mark.parametrize("field", ["document_sha256", "document_size", "cash_per_ten_units"])
def test_all_report_facts_and_document_identity_remain_semantic(field):
    original = synthetic_bundle()
    payload = original.model_dump(mode="json")
    if field == "cash_per_ten_units":
        payload["reports"][0]["events"][0][field] = "2.0000"
    else:
        payload["reports"][0][field] = "c" * 64 if field == "document_sha256" else 999
    modified = CollectionBundle.model_validate_json(json.dumps(payload))
    assert semantic_digest(original) != semantic_digest(modified)


def test_query_end_change_is_a_new_semantic_identity_even_with_identical_row_facts():
    original = synthetic_bundle()
    payload = changed_clock(original, -86400).model_dump(mode="json")
    for key in ("round_one", "round_two"):
        for frame in payload[key]:
            if frame["start"].startswith("2026"):
                frame["end"] = "2026-10-21"
    earlier = CollectionBundle.model_validate_json(json.dumps(payload))
    assert semantic_digest(earlier) != semantic_digest(original)


def test_source_seventh_digit_receipts_are_preserved_and_change_only_receipt_hash():
    original = synthetic_bundle()
    payload = original.model_dump(mode="json")
    payload["round_one"][0]["received_at"] = "2026-10-23T06:00:00.0000027Z"
    modified = CollectionBundle.model_validate_json(json.dumps(payload))
    batch = assemble(modified)
    assert batch.bundle.round_one[0].received_at == payload["round_one"][0]["received_at"]
    assert batch.semantic_digest == semantic_digest(original)
    assert batch.receipt_digest != receipt_digest(original)


@pytest.mark.parametrize(
    "offset,valid", [(0, True), (3000000000, True), (-1, False), (3000000001, False)]
)
def test_fresh_publication_boundary_is_exact_to_the_seventh_digit(offset, valid):
    original = synthetic_bundle()
    payload = original.model_dump(mode="json")
    payload["completed_at"] = "2026-10-23T06:00:00.0000123Z"
    batch = assemble(CollectionBundle.model_validate_json(json.dumps(payload)))
    stamps = {
        0: "2026-10-23T06:00:00.0000123Z",
        3000000000: "2026-10-23T06:05:00.0000123Z",
        -1: "2026-10-23T06:00:00.0000122Z",
        3000000001: "2026-10-23T06:05:00.0000124Z",
    }
    if valid:
        assert admit(batch, now=stamps[offset]) == batch
    else:
        with pytest.raises(FundCashSourceRejected):
            admit(batch, now=stamps[offset])
    assert validate_frozen(batch) == batch  # Historical replay has no present-time expiry.


@pytest.mark.parametrize("extra_tick", [0, 1])
def test_collection_duration_has_its_own_exact_55_second_upper_bound(extra_tick):
    original = synthetic_bundle()
    payload = original.model_dump(mode="json")
    payload["started_at"] = "2026-10-23T06:00:00.0000010Z"
    payload["completed_at"] = "2026-10-23T06:00:55.000001" + str(extra_tick) + "Z"
    extended = CollectionBundle.model_validate_json(json.dumps(payload))
    if extra_tick:
        with pytest.raises(FundCashSourceRejected):
            assemble(extended)
    else:
        assert assemble(extended).bundle.completed_at == payload["completed_at"]


@pytest.mark.parametrize("target", ["batch", "bundle", "frame", "report", "event", "unit"])
def test_forged_model_instances_are_revalidated_before_any_dump_can_drop_extra_keys(target):
    original = synthetic_bundle()
    if target == "batch":
        bad = assemble(original).model_copy(update={"unexpected": "private"})
        validator = validate_frozen
    else:
        updates = {"unexpected": "private"}
        if target == "bundle":
            bad = original.model_copy(update=updates)
        elif target == "frame":
            bad = original.model_copy(
                update={
                    "round_one": (original.round_one[0].model_copy(update=updates),)
                    + original.round_one[1:]
                }
            )
        else:
            report = original.reports[0]
            if target == "report":
                report = report.model_copy(update=updates)
            elif target == "event":
                report = report.model_copy(
                    update={"events": (report.events[0].model_copy(update=updates),)}
                )
            else:
                report = report.model_copy(
                    update={"unit_movement": report.unit_movement.model_copy(update=updates)}
                )
            bad = original.model_copy(update={"reports": (report, original.reports[1])})
        validator = assemble
    with pytest.raises(FundCashSourceRejected):
        validator(bad)


@pytest.mark.parametrize(
    "edit",
    [
        "semantic",
        "receipt",
        "extra",
        "instrument",
        "contract",
        "nonfinite",
        "duplicate",
        "oversize",
    ],
)
def test_closed_batch_protocol_never_trusts_supplied_hashes_or_unknown_fields(edit):
    batch = assemble(synthetic_bundle())
    value = batch.model_dump(mode="json")
    if edit in ("semantic", "receipt"):
        value[edit + "_digest"] = "0" * 64
    elif edit == "extra":
        value["economic_complete"] = True
    elif edit == "instrument":
        value["instrument_id"] = "XSHG:600519"
    elif edit == "contract":
        value["contract"] = "fund-cash-source/v2"
    elif edit == "nonfinite":
        value["bundle"]["reports"][0]["document_size"] = float("nan")
    elif edit == "duplicate":
        value = batch.model_dump_json()[:-1] + ',"semantic_digest":"' + "0" * 64 + '"}'
    else:
        value = b"x" * (MAX_PAYLOAD_BYTES + 1)
    with pytest.raises(FundCashSourceRejected) as rejected:
        validate_frozen(value)
    assert str(rejected.value) == rejected.value.code
    assert "private" not in str(rejected.value)


@pytest.mark.parametrize(
    "value",
    [
        None,
        True,
        0,
        datetime(2026, 10, 23),
        "2026-10-23T06:00:00+08:00",
        "2026-10-23T06:00:00.12345678Z",
    ],
)
def test_now_and_received_ticks_reject_wrong_type_precision_or_non_utc(value):
    with pytest.raises(FundCashSourceRejected):
        received_ticks(value)


def test_datetime_now_and_raw_utc_strings_agree_without_rewriting_stored_clock():
    batch = assemble(synthetic_bundle())
    now = datetime.fromisoformat(batch.bundle.completed_at)
    assert admit(batch, now=now) == batch
    assert received_ticks(now) == received_ticks(now.isoformat())
    assert (
        received_ticks("2026-10-23T06:00:00.0000001Z")
        == received_ticks(datetime(2026, 10, 23, 6, tzinfo=UTC)) + 1
    )
    with pytest.raises(ValidationError):
        batch.semantic_digest = "0" * 64


def test_independent_digest_oracle_includes_every_first_round_query_and_original_row_field():
    original = synthetic_bundle()
    first, second = (
        tuple(
            parse_listing_page(
                frame.raw_utf8.encode(),
                start=frame.start,
                end=frame.end,
                page=frame.page,
                received_at=frame.received_at,
            )
            for frame in frames
        )
        for frames in (original.round_one, original.round_two)
    )
    validate_two_rounds(first, second)
    expected_semantic = {
        "contract": "fund-cash-source-semantic/v1",
        "instrument_id": "XSHG:510300",
        "pages": [
            {
                "start": page.start.isoformat(),
                "end": page.end.isoformat(),
                "source_url": page.source_url,
                "page": page.page,
                "total_records": page.total_records,
                "total_pages": page.total_pages,
                "page_size": page.page_size,
                "metadata": json.loads(page.raw_metadata),
                "rows": [dict(row.raw_fields) for row in page.rows],
            }
            for page in first
        ],
        "reports": [
            report.model_dump(mode="json", exclude={"received_at"}) for report in original.reports
        ],
    }

    def sha(value):
        return hashlib.sha256(
            json.dumps(
                value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
            ).encode()
        ).hexdigest()

    batch = assemble(original)
    assert batch.semantic_digest == sha(expected_semantic)
    assert batch.receipt_digest == sha(
        {
            "contract": "fund-cash-source-receipt/v1",
            "instrument_id": "XSHG:510300",
            "semantic_digest": batch.semantic_digest,
            "bundle": original.model_dump(mode="json"),
        }
    )


def test_exact_outer_payload_size_is_inclusive_without_changing_original_inner_evidence():
    batch = assemble(synthetic_bundle())
    raw = batch.model_dump_json().encode()
    padded = raw + b" " * (MAX_PAYLOAD_BYTES - len(raw))
    assert validate_frozen(padded) == batch
    with pytest.raises(FundCashSourceRejected):
        validate_frozen(padded + b" ")
