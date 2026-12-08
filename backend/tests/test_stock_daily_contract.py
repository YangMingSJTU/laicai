"""Pure protocol tests; synthetic values do not establish source availability or permission."""

import hashlib
import json
from copy import deepcopy
from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError
from stock_daily_test_support import STARTED, collection

from laicai.market import stock_daily_contract as contract
from laicai.market.baostock_review import CALENDAR_EVIDENCE_HASH
from laicai.market.stock_daily_contract import (
    StockDailyCollection,
    StockDailyFact,
    StockDailyRejected,
    admit,
    evidence_digest,
    fact_digest,
    fact_payload,
    receipt_digest,
)
from laicai.market.stock_daily_review import (
    NORMALIZATION_VERSION,
    REVIEW_HASH,
    REVIEWED_AT,
    SOURCE_ID,
    SOURCE_REFS,
)

NOW = STARTED + timedelta(seconds=3)


def sha(value):
    return hashlib.sha256(
        json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
    ).hexdigest()


def accepted(value=None, **kwargs):
    return admit(collection() if value is None else value, now=kwargs.pop("now", NOW), **kwargs)


def rejected(value, *, now=NOW):
    with pytest.raises(StockDailyRejected) as caught:
        admit(value, now=now)
    assert caught.value.code in contract.ERROR_CODES
    assert str(caught.value) == caught.value.code


def test_complete_synthetic_collection_is_strict_deeply_frozen_and_detached():
    original = collection()
    batch = accepted(original)
    assert type(batch) is StockDailyCollection
    assert len(StockDailyCollection.model_fields) == 9
    assert batch.request.start_date == date(2026, 1, 5)
    assert batch.request.end_date == date(2026, 10, 21)
    assert batch.metadata.basic[0].code_name == "贵州茅台"
    assert len(batch.metadata.calendar) == 365
    assert batch.rows[0].date == "2026-01-05"
    assert batch.rows[-1].date == "2026-10-21"
    assert type(batch.rows) is type(batch.metadata.calendar) is type(batch.metadata.basic) is tuple
    for model, field in (
        (batch, "instrument_id"),
        (batch.rows[0], "close"),
        (batch.metadata.basic[0], "code_name"),
        (batch.request, "end_date"),
    ):
        with pytest.raises(ValidationError):
            setattr(model, field, "untrusted")
    original["rows"][0]["close"] = "777"
    assert batch.rows[0].close == "101.0000"
    with pytest.raises(TypeError):
        batch.rows[0] = batch.rows[1]


def test_fact_and_all_three_digests_are_independently_domain_checked():
    batch = accepted()
    raw = batch.model_dump(mode="json")
    fact = fact_payload(batch)
    assert set(fact) == {
        "contract",
        "instrument_id",
        "source_id",
        "source_review_hash",
        "normalization_version",
        "price_basis",
        "currency",
        "volume_unit",
        "identity",
        "range",
        "calendar",
        "rows",
        "source_refs",
    }
    assert set(fact["rows"][0]) == {
        "date",
        "open",
        "high",
        "low",
        "close",
        "preclose",
        "volume",
        "amount",
        "trade_status",
        "raw_hash",
    }
    assert fact["source_id"] == SOURCE_ID
    assert fact["source_review_hash"] == REVIEW_HASH
    assert fact["normalization_version"] == NORMALIZATION_VERSION
    assert (fact["price_basis"], fact["currency"], fact["volume_unit"]) == (
        "unadjusted",
        "CNY",
        "share",
    )
    assert fact["source_refs"] == list(SOURCE_REFS)
    assert fact["identity"] == raw["metadata"]["basic"][0]
    assert fact["rows"][0]["close"] == "101"
    assert fact["rows"][0]["volume"] == "1000"
    assert fact["rows"][0]["amount"] == "101000"
    assert fact["calendar"] == {
        "calendar_id": "baostock-xshg-2026",
        "evidence_hash": CALENDAR_EVIDENCE_HASH,
        "raw_hash": sha(raw["metadata"]["calendar"]),
        "covered_start": "2026-01-01",
        "covered_end": "2026-12-31",
    }
    assert fact["rows"][0]["raw_hash"] == sha(raw["rows"][0])
    assert fact_digest(fact) == sha({"contract": "stock-daily-fact-digest/v1", "fact": fact})
    assert receipt_digest(batch) == sha({"contract": "stock-daily-receipt/v1", "collection": raw})
    assert evidence_digest(batch) == sha(raw)
    assert len({fact_digest(fact), receipt_digest(batch), evidence_digest(batch)}) == 3
    assert "started_at" not in fact and "completed_at" not in fact
    assert "permission" not in fact and "ma5" not in fact and "prediction" not in fact


def test_same_content_new_receipt_and_a_b_a_keep_original_facts_without_time_relabelling():
    first = accepted()
    later = accepted(
        collection(started_at=STARTED + timedelta(seconds=10)), now=NOW + timedelta(seconds=10)
    )
    changed = collection(started_at=STARTED + timedelta(seconds=20))
    changed["rows"][-1]["close"] = "101.5"
    middle = accepted(changed, now=NOW + timedelta(seconds=20))
    final = accepted(
        collection(started_at=STARTED + timedelta(seconds=30)), now=NOW + timedelta(seconds=30)
    )
    assert fact_payload(first) == fact_payload(later) == fact_payload(final)
    assert fact_digest(fact_payload(middle)) != fact_digest(fact_payload(first))
    assert len({receipt_digest(item) for item in (first, later, middle, final)}) == 4
    assert first.started_at == STARTED and later.started_at == STARTED + timedelta(seconds=10)


def test_raw_format_revision_remains_visible_even_when_normalized_price_matches():
    raw = collection()
    raw["rows"][0]["close"] = "101.0"
    before, after = fact_payload(accepted()), fact_payload(accepted(raw))
    assert before["rows"][0]["close"] == after["rows"][0]["close"] == "101"
    assert before["rows"][0]["raw_hash"] != after["rows"][0]["raw_hash"]
    assert fact_digest(before) != fact_digest(after)


@pytest.mark.parametrize(
    ("started", "expected"),
    [
        ("2026-10-21T09:29:59.999999Z", "2026-10-20"),
        ("2026-10-21T09:30:00Z", "2026-10-21"),
        ("2026-10-25T10:00:00Z", "2026-10-25"),
        ("2026-01-05T09:30:00Z", "2026-01-05"),
        ("2026-12-31T10:00:00Z", "2026-12-31"),
    ],
)
def test_completion_rule_uses_actual_start_and_civil_date_not_last_returned_bar(started, expected):
    assert contract.request_end(started).isoformat() == expected
    if datetime.fromisoformat(started) < datetime.fromisoformat(REVIEWED_AT):
        return  # Request-date math alone is not authority to predate this review.
    raw = collection(started_at=datetime.fromisoformat(started))
    batch = accepted(raw, now=datetime.fromisoformat(raw["completed_at"]))
    assert batch.request.end_date.isoformat() == expected
    if expected == "2026-10-25":
        assert batch.rows[-1].date == "2026-10-23"


@pytest.mark.parametrize(
    "started",
    [
        "2026-01-01T10:00:00Z",
        "2026-01-05T09:29:59Z",
        "2027-01-04T10:00:00Z",
        "2025-12-31T10:00:00Z",
        "2026-10-20T18:00:00+08:00",
        "2026-10-20T10:00:00",
        0,
        True,
        None,
    ],
)
def test_completion_rule_never_extrapolates_reviewed_year_or_accepts_non_utc(started):
    with pytest.raises(StockDailyRejected):
        contract.request_end(started)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("started_at", "2026-10-21T10:00:03Z"),
        ("started_at", "2026-10-21T09:58:00Z"),
        ("completed_at", "2026-10-21T10:00:03.000001Z"),
        ("started_at", "2026-10-21T10:00:00"),
        ("started_at", "2026-10-21T18:00:00+08:00"),
        ("completed_at", 0),
        ("completed_at", True),
    ],
)
def test_collection_clock_failures_are_closed(field, value):
    raw = collection()
    raw[field] = value
    rejected(raw)


def test_sixty_seconds_and_five_minute_admission_boundaries_are_exact():
    raw = collection(duration=timedelta(seconds=60))
    end = STARTED + timedelta(seconds=60)
    assert accepted(raw, now=end + timedelta(minutes=5)).completed_at == end
    rejected(raw, now=end + timedelta(minutes=5, microseconds=1))
    raw["completed_at"] = (end + timedelta(microseconds=1)).isoformat()
    rejected(raw, now=end + timedelta(microseconds=1))
    rejected(collection(), now=NOW.replace(tzinfo=None))
    rejected(collection(), now=NOW.astimezone(ZoneInfo("Asia/Shanghai")))


def test_collection_cannot_backdate_the_new_review_to_an_old_receipt():
    reviewed = datetime.fromisoformat(REVIEWED_AT)
    raw = collection(started_at=reviewed)
    assert accepted(raw, now=reviewed + timedelta(seconds=3)).started_at == reviewed
    raw = collection(started_at=reviewed - timedelta(microseconds=1))
    rejected(raw, now=reviewed + timedelta(seconds=3))


def test_utc_spellings_have_one_normalized_receipt():
    raw = collection()
    other = deepcopy(raw)
    for key in ("started_at", "completed_at"):
        other[key] = other[key].replace("+00:00", "Z")
    assert receipt_digest(accepted(raw)) == receipt_digest(accepted(other))
    assert evidence_digest(accepted(raw)) == evidence_digest(accepted(other))


@pytest.mark.parametrize(
    "path",
    [
        (),
        ("request",),
        ("metadata",),
        ("metadata", "basic", 0),
        ("metadata", "calendar", 0),
        ("rows", 0),
    ],
)
def test_unknown_fields_are_not_ignored_at_any_depth(path):
    raw = collection()
    target = raw
    for key in path:
        target = target[key]
    target["secret_unapproved_field"] = "do-not-print-me"
    rejected(raw)


@pytest.mark.parametrize("key", list(collection()))
def test_all_nine_top_level_fields_are_mandatory(key):
    raw = collection()
    raw.pop(key)
    rejected(raw)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("code", "sh.510300"),
        ("code", "sz.600519"),
        ("code_name", "冒名"),
        ("type", "5"),
        ("status", "0"),
        ("outDate", "2026-01-01"),
        ("ipoDate", "2026-01-06"),
        ("ipoDate", "2001-8-27"),
        ("ipoDate", "2001-02-30"),
        ("ipoDate", True),
    ],
)
def test_basic_identity_is_exact_and_listing_precedes_start(key, value):
    raw = collection()
    raw["metadata"]["basic"][0][key] = value
    rejected(raw)


@pytest.mark.parametrize("basic", [[], [{}, {}], {}, None])
def test_basic_metadata_requires_exactly_one_raw_row(basic):
    raw = collection()
    raw["metadata"]["basic"] = basic
    rejected(raw)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("contract", "stock-profile/v2"),
        ("instrument_id", "XSHG:510300"),
        ("source_id", "baostock-etf-daily-v1"),
        ("review_hash", "f" * 64),
    ],
)
def test_other_sources_and_etf_approval_cannot_be_borrowed(key, value):
    raw = collection()
    raw[key] = value
    rejected(raw)


@pytest.mark.parametrize(
    "change", ["missing", "duplicate", "reverse", "false_open", "bool_flag", "bad_date"]
)
def test_calendar_requires_all_365_ordered_days_and_independent_sse_flags(change):
    raw = collection()
    rows = raw["metadata"]["calendar"]
    if change == "missing":
        rows.pop()
    elif change == "duplicate":
        rows[1] = deepcopy(rows[0])
    elif change == "reverse":
        rows.reverse()
    elif change == "false_open":
        rows[0]["is_trading_day"] = "1"
    elif change == "bool_flag":
        rows[4]["is_trading_day"] = True
    else:
        rows[0]["calendar_date"] = "2026-1-1"
    rejected(raw)


@pytest.mark.parametrize(
    "change", ["gap", "duplicate", "reverse", "closed", "future", "bad_date", "empty", "too_many"]
)
def test_every_expected_completed_trading_day_has_exactly_one_raw_member(change):
    raw = collection()
    rows = raw["rows"]
    if change == "gap":
        rows.pop(15)
    elif change == "duplicate":
        rows[5] = deepcopy(rows[4])
    elif change == "reverse":
        rows.reverse()
    elif change == "closed":
        rows[0]["date"] = "2026-01-04"
    elif change == "future":
        rows[-1]["date"] = "2026-10-22"
    elif change == "bad_date":
        rows[0]["date"] = "2026-1-5"
    elif change == "empty":
        rows.clear()
    else:
        rows[:] = [deepcopy(rows[0]) for _ in range(501)]
    rejected(raw)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("start_date", "2026-01-06"),
        ("end_date", "2026-10-19"),
        ("end_date", "2026-10-22"),
        ("end_date", "2027-01-01"),
    ],
)
def test_request_dates_must_come_from_review_and_actual_start(key, value):
    raw = collection()
    raw["request"][key] = value
    rejected(raw)


@pytest.mark.parametrize("field", ["open", "high", "low", "close", "preclose", "volume", "amount"])
@pytest.mark.parametrize(
    "value",
    [
        "-1",
        "+1",
        "01",
        "1e2",
        "NaN",
        "Infinity",
        " 1",
        "1 ",
        "1.",
        ".5",
        "1000000000000000000",
        "1.12345678901",
        "1١",
        "1.١",
        1,
        1.0,
        True,
        None,
    ],
    ids=[
        "negative",
        "plus",
        "leading-zero",
        "exponent",
        "nan",
        "infinity",
        "left-space",
        "right-space",
        "dot",
        "fraction",
        "19-digits",
        "11-dp",
        "unicode-integer",
        "unicode-fraction",
        "int",
        "float",
        "bool",
        "null",
    ],
)
def test_raw_numbers_are_plain_bounded_source_strings(field, value):
    raw = collection()
    raw["rows"][0][field] = value
    rejected(raw)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("open", "0"),
        ("high", "0"),
        ("low", "0"),
        ("close", "0"),
        ("preclose", "0"),
        ("high", "100"),
        ("low", "102"),
        ("volume", "1.0"),
        ("adjustflag", "1"),
        ("adjustflag", "2"),
        ("tradestatus", "2"),
        ("code", "sh.510300"),
    ],
)
def test_prices_ohlc_units_and_unadjusted_flag_are_not_coerced(field, value):
    raw = collection()
    raw["rows"][0][field] = value
    rejected(raw)


def suspended():
    raw = collection()
    raw["rows"][0].update(
        {
            "open": "100.00",
            "high": "100.000",
            "low": "100",
            "close": "100.0",
            "preclose": "100",
            "volume": "0",
            "amount": "0.0000",
            "tradestatus": "0",
        }
    )
    return raw


def test_suspension_preserves_positive_preclose_price_with_zero_volume_and_amount():
    fact = fact_payload(accepted(suspended()))
    row = fact["rows"][0]
    assert row["trade_status"] == "suspended"
    assert {row[key] for key in ("open", "high", "low", "close", "preclose")} == {"100"}
    assert row["volume"] == row["amount"] == "0"


@pytest.mark.parametrize("field", ["open", "high", "low", "close", "preclose", "volume", "amount"])
def test_suspended_inconsistent_values_fail_instead_of_manufacturing_zero_prices(field):
    raw = suspended()
    raw["rows"][0][field] = "1"
    rejected(raw)


def test_decimal_upper_bounds_preserve_all_digits_and_never_emit_float_or_exponent():
    raw = collection()
    for key in ("open", "high", "low", "close", "preclose", "amount"):
        raw["rows"][0][key] = "999999999999999999.1234567891"
    raw["rows"][0]["volume"] = "999999999999999999"
    row = fact_payload(accepted(raw))["rows"][0]
    assert row["close"] == "999999999999999999.1234567891"
    assert row["volume"] == "999999999999999999"
    assert type(row["close"]) is str


@pytest.mark.parametrize("mutate", ["top", "nested", "construct", "extra", "nested_extra"])
def test_model_copy_and_construct_do_not_bypass_any_public_batch_function(mutate):
    batch = accepted()
    if mutate == "top":
        bad = batch.model_copy(update={"review_hash": "f" * 64})
    elif mutate == "nested":
        row = batch.rows[0].model_copy(update={"close": Decimal("101")})
        bad = batch.model_copy(update={"rows": (row, *batch.rows[1:])})
    elif mutate == "construct":
        bad = StockDailyCollection.model_construct(
            **{**batch.__dict__, "request": {"start_date": "2027-01-01"}}
        )
    elif mutate == "extra":
        bad = batch.model_copy(update={"unexpected": "private"})
    else:
        row = batch.rows[0].model_copy(update={"unexpected": "private"})
        bad = batch.model_copy(update={"rows": (row, *batch.rows[1:])})
    for function in (
        lambda value: admit(value, now=NOW),
        fact_payload,
        receipt_digest,
        evidence_digest,
    ):
        with pytest.raises(StockDailyRejected):
            function(bad)


@pytest.mark.parametrize("path", [(), ("range",), ("calendar",), ("identity",), ("rows", 0)])
def test_fact_digest_validates_exact_structure_before_hashing(path):
    fact = fact_payload(accepted())
    target = fact
    for key in path:
        target = target[key]
    target["unapproved"] = "secret-source-text"
    with pytest.raises(StockDailyRejected) as caught:
        fact_digest(fact)
    assert "secret-source-text" not in str(caught.value)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("count", True),
        ("count", 1),
        ("first_date", "2026-01-06"),
        ("last_date", "2026-10-19"),
        ("requested_end", "2027-01-01"),
    ],
)
def test_fact_range_count_and_membership_cannot_disagree(field, value):
    fact = fact_payload(accepted())
    fact["range"][field] = value
    with pytest.raises(StockDailyRejected):
        fact_digest(fact)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("source_id", "baostock-etf-daily-v1"),
        ("source_review_hash", "0" * 64),
        ("normalization_version", "future/v1"),
        ("currency", "USD"),
        ("volume_unit", "lot"),
        ("price_basis", "forward_adjusted"),
    ],
)
def test_fact_identity_units_and_review_are_exact(field, value):
    fact = fact_payload(accepted())
    fact[field] = value
    with pytest.raises(StockDailyRejected):
        fact_digest(fact)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("close", 101),
        ("close", "101.0"),
        ("close", "1e2"),
        ("raw_hash", "bad"),
        ("trade_status", "implemented"),
        ("volume", "1.5"),
        ("amount", "-1"),
    ],
)
def test_fact_rows_are_canonical_decimal_strings_and_explicit_trading_status(field, value):
    fact = fact_payload(accepted())
    fact["rows"][0][field] = value
    with pytest.raises(StockDailyRejected):
        fact_digest(fact)


def test_fact_model_copy_is_revalidated_and_returned_dict_does_not_mutate_collection():
    batch = accepted()
    fact = fact_payload(batch)
    model = StockDailyFact.model_validate(fact)
    assert fact_digest(model) == fact_digest(fact)
    bad = model.model_copy(update={"currency": "USD"})
    with pytest.raises(StockDailyRejected):
        fact_digest(bad)
    fact["rows"][0]["close"] = "102"
    assert fact_payload(batch)["rows"][0]["close"] == "101"


def test_closed_exception_never_repeats_arbitrary_error_or_source_payload():
    assert str(StockDailyRejected("upstream password=private")) == "STOCK_DAILY_PAYLOAD_INVALID"
    assert str(StockDailyRejected([])) == "STOCK_DAILY_PAYLOAD_INVALID"
    raw = collection()
    raw["rows"][0]["close"] = "secret-response-with-private-url"
    with pytest.raises(StockDailyRejected) as caught:
        admit(raw, now=NOW)
    assert "secret" not in str(caught.value) and "private" not in repr(caught.value)
