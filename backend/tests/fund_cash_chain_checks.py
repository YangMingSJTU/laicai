"""Finite cash Worker evidence checks; no resources are created on import."""

import hashlib
import json
import re
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from fractions import Fraction

import current_worker_restore_checks as structure
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from laicai.market import fund_cash_recovery_store as recovery_store
from laicai.market import fund_cash_sources as storage
from laicai.market.fund_cash_coverage import _CASH_DECLARATIONS, FULL_NAME, _non_event
from laicai.market.fund_cash_recovery_contract import pending_digest
from laicai.market.fund_cash_refresh import load_status
from laicai.market.fund_cash_refresh_contract import (
    KEYS,
    RefreshStatusV2,
    next_check_at,
    project_record,
    validate_record,
)
from laicai.market.fund_cash_refresh_contract import (
    decode_record as decode_refresh,
)
from laicai.market.fund_cash_source_contract import admit, received_ticks
from laicai.market.fund_cash_source_models import FundCashSourceReceipt as Receipt
from laicai.market.fund_cash_source_models import FundCashSourceSnapshot as Snapshot
from laicai.market.providers.sse_fund_cash_listing import parse_listing_page, validate_two_rounds
from laicai.platform.scan_records import (
    COVERAGE,
    PROFILE_KEY,
    decode_profile,
    decode_record,
    encode_profile,
    encode_record,
    metadata_key,
)
from laicai.platform.worker_scans import ORDER

UNKNOWN = "FUND_CASH_CHAIN_OUTCOME_UNCONFIRMED"
PRESERVE = frozenset(
    {
        UNKNOWN,
        "FUND_CASH_COLLECTION_CLEANUP_UNCONFIRMED",
        "FUND_CASH_REFRESH_CLEANUP_FAILED",
        "FUND_CASH_REFRESH_OWNERSHIP_LOST",
    }
)
CURSORS = {
    "prediction:issuance_cursor": "[]",
    "prediction:maturity_cursor": "[]",
    "registered_observation_cursor.real": "",
}
REGISTERED_SCAN = "registered_observation_scan.real"
DISABLED = frozenset(
    {"market_collection", "fund_distributions", "fund_profiles", "stock_profiles", "stock_daily"}
)
SKIPPED = frozenset(
    {
        "corporate_action",
        "account_valuation",
        "account_comparison",
        "decision_window",
        "order_confirmation",
    }
)


def utc_now():
    return datetime.now(UTC)


def _require(condition, suffix):
    assert condition, "FUND_CASH_CHAIN_" + suffix


def _utc(value):
    try:
        _require(
            type(value) is str
            and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|\+00:00)", value)
            is not None,
            "CLOCK_INVALID",
        )
        result = datetime.fromisoformat(value)
        _require(result >= datetime(1970, 1, 1, tzinfo=UTC), "CLOCK_INVALID")
        return result
    except (ValueError, TypeError, OverflowError):
        raise AssertionError("FUND_CASH_CHAIN_CLOCK_INVALID") from None


class OutcomeUnconfirmed(RuntimeError):
    def __init__(self):
        self.code = UNKNOWN
        super().__init__(UNKNOWN)


def worker_metadata(before, after, worker, previous=None):
    # A normal finite Worker can exit zero after recording a producer exception.
    # Inspect its original persisted phase before any ordinary oracle may fail.
    try:
        target = decode_record(after[metadata_key("fund_cash_sources")])
        if target.phase != "returned":
            raise OutcomeUnconfirmed()
        refresh = decode_refresh({key: after[key] for key in KEYS})
        if refresh is None or refresh.outcome == "in_progress":
            raise OutcomeUnconfirmed()
    except (KeyError, ValueError, TypeError, AttributeError):
        raise OutcomeUnconfirmed() from None
    lower, upper = _utc(worker["started_at"]), _utc(worker["finished_at"])
    _require(lower < upper, "WORKER_WINDOW_INVALID")
    scan_keys = {PROFILE_KEY, *(metadata_key(key) for key in COVERAGE)}
    mutable = scan_keys | set(KEYS) | set(CURSORS) | {REGISTERED_SCAN}
    _require(
        len(COVERAGE) == 15 and len(mutable) == 23 and PROFILE_KEY == "worker_scan.v5.profile",
        "VERSION_INVALID",
    )
    if previous is None:
        _require(not set(before) & mutable, "NOT_FRESH")
    else:
        _require(before == previous, "RESTART_BASELINE_INVALID")
    _require(set(after) == set(before) | mutable, "METADATA_KEYS_INVALID")
    _require(
        all(after[key] == value for key, value in before.items() if key not in mutable),
        "UNRELATED_METADATA_CHANGED",
    )
    _require(all(after[key] == value for key, value in CURSORS.items()), "CURSOR_CHANGED")
    try:
        profile = decode_profile(after[PROFILE_KEY])
    except (ValueError, TypeError, KeyError):
        raise AssertionError("FUND_CASH_CHAIN_PROFILE_INVALID") from None
    _require(encode_profile(profile) == after[PROFILE_KEY], "PROFILE_INVALID")
    _require(
        (
            profile.cycle,
            profile.mode,
            profile.market_enabled,
            profile.disclosures_enabled,
            profile.profiles_enabled,
            profile.fund_cash_sources_enabled,
            profile.stock_profiles_enabled,
            profile.stock_daily_enabled,
            profile.fixture_database,
        )
        == (1, "research_only", False, False, False, True, False, False, True),
        "PROFILE_GATES_INVALID",
    )
    _require(lower <= profile.started_at <= upper, "PROFILE_CLOCK_INVALID")
    records = {}
    for key in COVERAGE:
        try:
            item = decode_record(after[metadata_key(key)])
        except (ValueError, TypeError, KeyError):
            raise AssertionError("FUND_CASH_CHAIN_SCAN_INVALID") from None
        _require(encode_record(item) == after[metadata_key(key)], "SCAN_INVALID")
        _require((item.run_id, item.cycle) == (profile.run_id, 1), "SCAN_GENERATION_INVALID")
        expected = "disabled" if key in DISABLED else "skipped" if key in SKIPPED else "returned"
        _require(item.phase == expected, "SCAN_PHASE_INVALID")
        if expected == "returned":
            _require(
                profile.started_at <= item.started_at <= item.finished_at <= upper,
                "SCAN_CLOCK_INVALID",
            )
        else:
            _require(item.started_at is item.finished_at is None, "DISABLED_CLOCK_INVALID")
        records[key] = item
    last = profile.started_at
    for key in ORDER:
        item = records[key]
        if item.phase == "returned":
            _require(last <= item.started_at, "SCAN_ORDER_INVALID")
            last = item.finished_at
    stamp = _utc(after[REGISTERED_SCAN])
    _require(after[REGISTERED_SCAN] == stamp.isoformat(), "REGISTERED_STAMP_INVALID")
    item = records["registered_observation"]
    _require(item.started_at <= stamp <= item.finished_at, "REGISTERED_CLOCK_INVALID")
    _require(
        refresh.outcome == "published"
        and refresh.failures == 0
        and refresh.snapshot_id is not None
        and refresh.receipt_id is not None
        and refresh.next_attempt == next_check_at(refresh.finished),
        "SOURCE_NOT_PUBLISHED",
    )
    if previous is None:
        _require(
            target.started_at <= refresh.attempt <= refresh.finished <= target.finished_at,
            "SOURCE_SCAN_CLOCK_INVALID",
        )
    else:
        old = decode_profile(previous[PROFILE_KEY])
        _require(
            profile.run_id != old.run_id and profile.started_at > old.started_at,
            "RESTART_IDENTITY_INVALID",
        )
        _require(stamp > _utc(previous[REGISTERED_SCAN]), "RESTART_STAMP_INVALID")
        _require(
            all(after[key] == previous[key] for key in (*KEYS, *CURSORS)), "RESTART_RECEIPT_CHANGED"
        )
        _require(target.finished_at < refresh.next_attempt, "RESTART_ALREADY_DUE")
    return {
        "run_id": profile.run_id,
        "cycle": 1,
        "coverage": list(COVERAGE),
        "registered_scan_at": after[REGISTERED_SCAN],
    }


def source_rows(engine, record, worker):
    validate_record(record)
    _require(record.outcome == "published" and record.failures == 0, "SOURCE_NOT_PUBLISHED")
    lower, upper = _utc(worker["started_at"]), _utc(worker["finished_at"])
    with engine.connect() as connection, connection.begin():
        connection.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        checked = utc_now()
        with Session(connection, autoflush=False) as session:
            _require(
                session.scalar(select(func.count()).select_from(Snapshot)) == 1
                and session.scalar(select(func.count()).select_from(Receipt)) == 1,
                "SOURCE_ROW_COUNT_INVALID",
            )
            loaded = storage.load_source(session, storage.INSTRUMENT_ID, now=checked)
            _require(loaded is not None, "SOURCE_MISSING")
            snapshot, receipt, batch = loaded.snapshot, loaded.receipt, loaded.batch
            raw = batch.model_dump(mode="json")
            _require(
                receipt.ordinal == 1
                and type(receipt.ordinal) is int
                and snapshot.id
                == receipt.snapshot_id
                == record.snapshot_id
                == batch.semantic_digest
                and receipt.id
                == snapshot.first_receipt_id
                == record.receipt_id
                == batch.receipt_digest
                and snapshot.instrument_id == receipt.instrument_id == storage.INSTRUMENT_ID
                and snapshot.payload == receipt.payload == raw,
                "SOURCE_ANCHOR_INVALID",
            )
            _require(
                snapshot.started_at == receipt.started_at == batch.bundle.started_at
                and snapshot.completed_at == receipt.completed_at == batch.bundle.completed_at
                and snapshot.recorded_at == receipt.recorded_at,
                "SOURCE_ORIGINAL_RECEIPT_CHANGED",
            )
            _require(
                type(receipt.recorded_at) is datetime
                and receipt.recorded_at.utcoffset() is not None,
                "SOURCE_CLOCK_INVALID",
            )
            registered = receipt.recorded_at.astimezone(UTC)
            _require(
                received_ticks(lower)
                <= received_ticks(record.attempt)
                <= received_ticks(batch.bundle.started_at)
                <= received_ticks(batch.bundle.completed_at)
                <= received_ticks(registered)
                <= received_ticks(record.success)
                <= received_ticks(upper),
                "SOURCE_CLOCK_INVALID",
            )
            attempts = recovery_store.load_state(session, now=checked)
            pending = replace(
                record,
                finished=None,
                success=None,
                next_attempt=None,
                failures=0,
                outcome="in_progress",
                reason="FUND_CASH_REFRESH_IN_PROGRESS",
                snapshot_id=None,
                receipt_id=None,
            )
            _require(
                attempts.ordinal == 1
                and attempts.started is not None
                and attempts.rearm is None
                and attempts.consumed is None
                and attempts.started.attempt_at == record.attempt.isoformat()
                and attempts.started.source_head is None
                and attempts.started.original_pending_digest == pending_digest(pending),
                "SOURCE_ATTEMPT_INVALID",
            )
            status = RefreshStatusV2.model_validate(
                load_status(session, checked_at=checked, enabled=True)
            )
            _require(
                status.model_dump(mode="python")
                == {
                    **project_record(record, checked_at=checked, enabled=True),
                    "contract": "fund-cash-refresh/v2",
                    "current_attempt_id": attempts.started.attempt_id,
                    "recovery": None,
                },
                "SOURCE_STATE_CHANGED",
            )
            return {
                "batch": raw,
                "refresh": status.model_dump(mode="json"),
                "snapshot_id": snapshot.id,
                "receipt_id": receipt.id,
                "recorded_at": registered.isoformat(),
                "attempt": attempts.started.model_dump(mode="json"),
            }


def source_delta(before, after):
    _require(
        set(before) == set(after) == {"logical", "protection_and_sequences"}, "CATALOG_INVALID"
    )
    guards = before["protection_and_sequences"]
    _require(
        guards == after["protection_and_sequences"]
        and guards["schema_revision"] == "0046_forward_simulation"
        and guards["table_count"] == 69
        and guards["triggers"]["count"] == 106
        and guards["sequences"]["count"] == 13,
        "PROTECTIONS_CHANGED",
    )
    old, new = before["logical"], after["logical"]
    _require(set(old) == set(new) and len(old) == 70, "TABLE_SET_CHANGED")
    for table in (
        "platform_security_audit_events",
        "stock_cash_evidence_snapshots",
        "stock_cash_evidence_receipts",
    ):
        _require(
            old.get(table) == {"count": 0, "sha256": hashlib.sha256(b"").hexdigest()},
            "UNRELATED_TABLE_CHANGED",
        )
    for table, fingerprint in old.items():
        if table not in {
            "schema",
            "platform_metadata",
            "fund_cash_source_snapshots",
            "fund_cash_source_receipts",
            "fund_cash_recovery_events",
        }:
            _require(new[table] == fingerprint, "UNRELATED_TABLE_CHANGED")
    for table in (
        "fund_cash_source_snapshots",
        "fund_cash_source_receipts",
        "fund_cash_recovery_events",
    ):
        _require(old[table]["count"] == 0 and new[table]["count"] == 1, "SOURCE_ROW_COUNT_INVALID")
    old_schema, new_schema = old["schema"], new["schema"]
    _require(
        set(old_schema) == set(new_schema) == {"sha256", "trigger_count", "components"}
        and old_schema["trigger_count"] == new_schema["trigger_count"] == 106,
        "SCHEMA_CHANGED",
    )
    components = {"columns", "triggers", "sequences", "constraints", "indexes", "functions"}
    _require(
        set(old_schema["components"]) == set(new_schema["components"]) == components,
        "SCHEMA_CHANGED",
    )
    _require(
        all(
            old_schema["components"][key] == new_schema["components"][key]
            for key in components - {"sequences"}
        ),
        "SCHEMA_CHANGED",
    )
    # The caller separately checks the original worker-ID sequence allocation.


def _current_shape(value):
    guards = value["protection_and_sequences"]
    _require(
        guards["schema_revision"] == "0046_forward_simulation"
        and guards["table_count"] == 69
        and guards["triggers"]["count"] == 106
        and guards["sequences"]["count"] == 13
        and len(value["logical"]) == 70
        and value["logical"]["schema"]["trigger_count"] == 106,
        "CURRENT_SCHEMA_INVALID",
    )
    for table in (
        "platform_security_audit_events",
        "stock_cash_evidence_snapshots",
        "stock_cash_evidence_receipts",
    ):
        _require(
            value["logical"].get(table) == {"count": 0, "sha256": hashlib.sha256(b"").hexdigest()},
            "CURRENT_SCHEMA_INVALID",
        )


def current_catalog(engine):
    """Read the existing full fingerprint, accepting only the current structure."""
    result = structure.snapshot(engine)
    _current_shape(result)
    return result


def _sequence_hash(states):
    # Reproduce the fingerprint protocol, not a hash supplied by the caller.
    rows = [
        (name, (value["last_value"], value["is_called"])) for name, value in sorted(states.items())
    ]
    return hashlib.sha256(json.dumps(rows, default=str).encode()).hexdigest()


def worker_sequence_delta(before, after, old_seq, new_seq, ordinal):
    """Exactly one allocation per normal finite consumer, with no retained Worker."""
    _require(type(ordinal) is int and ordinal in (1, 2), "WORKER_ORDINAL_INVALID")
    _current_shape(before)
    _current_shape(after)
    _require(
        before["protection_and_sequences"] == after["protection_and_sequences"],
        "PROTECTIONS_CHANGED",
    )
    configs = before["protection_and_sequences"]["sequences"]["items"]
    names = {item["name"] for item in configs}
    _require(
        len(configs) == len(names) == 13 and set(old_seq) == set(new_seq) == names,
        "SEQUENCE_SET_INVALID",
    )
    for states in (old_seq, new_seq):
        _require(
            all(
                type(state) is dict
                and set(state) == {"last_value", "is_called"}
                and type(state["last_value"]) is int
                and type(state["is_called"]) is bool
                for state in states.values()
            ),
            "SEQUENCE_STATE_INVALID",
        )
    name = "procrastinate_workers_id_seq"
    config = next(item for item in configs if item["name"] == name)
    keys = ("start", "minimum", "maximum", "increment", "cache")
    _require(
        config["schema"] == "public"
        and config["data_type"] == "bigint"
        and all(type(config[key]) is int for key in keys)
        and tuple(config[key] for key in keys) == (1, 1, 9223372036854775807, 1, 1)
        and config["cycle"] is False
        and config["persistence"] == "p"
        and config["owner"] == "laicai"
        and config["owned_by"]
        == [
            {
                "schema": "public",
                "table": "procrastinate_workers",
                "column": "id",
                "dependency": "i",
            }
        ],
        "WORKER_SEQUENCE_CONFIG_INVALID",
    )
    _require(
        old_seq[name] == {"last_value": 1, "is_called": ordinal == 2}
        and new_seq[name] == {"last_value": ordinal, "is_called": True}
        and all(new_seq[key] == value for key, value in old_seq.items() if key != name),
        "SEQUENCE_ALLOCATION_INVALID",
    )
    old, new = before["logical"]["schema"], after["logical"]["schema"]
    components = {"columns", "triggers", "sequences", "constraints", "indexes", "functions"}
    _require(
        set(old) == set(new) == {"sha256", "trigger_count", "components"}
        and set(old["components"]) == set(new["components"]) == components
        and all(
            old["components"][key] == new["components"][key] for key in components - {"sequences"}
        )
        and old["components"]["sequences"] == _sequence_hash(old_seq)
        and new["components"]["sequences"] == _sequence_hash(new_seq)
        and old["sha256"] != new["sha256"]
        and all(
            type(s["sha256"]) is str and re.fullmatch(r"[a-f0-9]{64}", s["sha256"])
            for s in (old, new)
        ),
        "SEQUENCE_SCHEMA_INVALID",
    )
    _require(
        all(
            type(s["logical"]["procrastinate_workers"]["count"]) is int
            and s["logical"]["procrastinate_workers"]["count"] == 0
            for s in (before, after)
        ),
        "WORKER_ROW_RETAINED",
    )


def _number(value, *, allow_zero=False):
    _require(
        type(value) is str
        and re.fullmatch(r"(?:0|[1-9]\d{0,63})(?:\.\d{1,18})?", value) is not None,
        "READY_DECIMAL_INVALID",
    )
    result = Fraction(value)
    _require(result >= 0 if allow_zero else result > 0, "READY_DECIMAL_INVALID")
    return result


def _decimal(value):
    whole, remainder = divmod(value.numerator, value.denominator)
    digits = ""
    while remainder:
        remainder *= 10
        digit, remainder = divmod(remainder, value.denominator)
        digits += str(digit)
        _require(len(digits) <= 18, "READY_DECIMAL_INVALID")
    return str(whole) + ("." + digits if digits else "")


def _fraction(value):
    return {"numerator": str(value.numerator), "denominator": str(value.denominator)}


def _percent(value, places):
    """Independent integer HALF_UP; no production formatter or Decimal context."""
    scale = 10**places
    units, remainder = divmod(value.numerator * 100 * scale, value.denominator)
    units += int(2 * remainder >= value.denominator)
    return f"{units // scale}.{units % scale:0{places}d}"


def _same_json(value, expected):
    if type(value) is not type(expected):
        return False
    if type(expected) is dict:
        return set(value) == set(expected) and all(
            _same_json(value[key], item) for key, item in expected.items()
        )
    if type(expected) is list:
        return len(value) == len(expected) and all(
            _same_json(item, reference) for item, reference in zip(value, expected, strict=True)
        )
    return value == expected


def _ready_source_policy(index, reports):
    """Reuse reviewed catalog classification, never production yield arithmetic.

    Every enumerated row, including pre-window and post-report unit tails, must
    be classified. Report dashes alone are not a no-conversion proof.
    """
    by_url = {entry.document_url: entry for entry in index.rows}
    report_urls = {r.document_url for r in reports}
    expected_days = {event.declared_on for report in reports for event in report.events}
    matched = set()
    previous_units = None
    for report in reports:
        entry = by_url.get(report.document_url)
        _require(entry is not None, "READY_REPORT_ANCHOR_MISSING")
        fields = dict(entry.raw_fields)
        kind = "年度报告" if report.report_kind == "annual" else "中期报告"
        _require(
            entry.published_on == report.published_on
            and fields["TITLE"] == FULL_NAME + f"{report.report_year}年" + kind
            and fields["ORG_BULLETIN_TYPE_DESC"] == kind
            and fields["BULLETIN_TYPE_DESC"] == "定期报告(基金)",
            "READY_REPORT_ANCHOR_CONFLICT",
        )
        movement = report.unit_movement
        opening, subscriptions, redemptions, closing = (
            _number(value.replace(",", ""), allow_zero=True)
            for value in (
                movement.opening_units,
                movement.subscriptions,
                movement.redemptions,
                movement.closing_units,
            )
        )
        _require(
            movement.reported_split_marker == "-"
            and opening > 0
            and closing > 0
            and opening + subscriptions - redemptions == closing
            and (previous_units is None or previous_units == opening),
            "READY_UNIT_COVERAGE_INVALID",
        )
        previous_units = closing
    for entry in index.rows:
        fields = dict(entry.raw_fields)
        if entry.document_url in report_urls:
            continue
        if (
            entry.title == FULL_NAME + "分红公告"
            and fields["ORG_BULLETIN_TYPE_DESC"] == "收益分配"
            and fields["BULLETIN_TYPE_DESC"] == "基金运作(基金)"
        ):
            _require(
                entry.published_on in expected_days
                and entry.published_on not in matched
                and entry.document_url == _CASH_DECLARATIONS.get(entry.published_on),
                "READY_CASH_NOTICE_UNREVIEWED",
            )
            matched.add(entry.published_on)
        else:
            _require(_non_event(fields), "READY_ANNOUNCEMENT_UNREVIEWED")
    _require(matched == expected_days, "READY_CASH_NOTICE_MISSING")


def ready_yield(cash, overview, source, *, expected_price_date):
    """Bind a ready DTO to normal-quote and originally registered source evidence.

    The caller separately proves actual source/quote IO and owns the database.
    This oracle independently derives all arithmetic and display expectations;
    an unknown response cannot count as completing the ready product slice.
    """
    try:
        return _ready_yield(cash, overview, source, expected_price_date=expected_price_date)
    except (KeyError, TypeError, ValueError, AttributeError, ArithmeticError):
        raise AssertionError("FUND_CASH_CHAIN_READY_INVALID") from None


def _ready_yield(cash, overview, source, *, expected_price_date):
    _require(
        type(cash) is dict
        and set(cash)
        == {
            "contract",
            "instrument_id",
            "data_mode",
            "status",
            "reason_code",
            "checked_at",
            "expires_at",
            "view_context",
            "price",
            "source",
            "result",
            "payment_status",
        }
        and cash["contract"] == "fund-cash-yield/v1"
        and cash["instrument_id"] == "XSHG:510300"
        and cash["data_mode"] == overview["data_mode"] == "real"
        and cash["status"] == "ready"
        and cash["reason_code"] is None
        and cash["payment_status"] == "unverified",
        "READY_REQUIRED",
    )
    _require(
        type(expected_price_date) is date
        and date(2026, 10, 1) <= expected_price_date <= date(2026, 12, 31),
        "READY_PRICE_DATE_INVALID",
    )
    context, quote = overview["view_context"], overview["quote"]
    _require(
        overview["instrument"]["id"] == context["instrument_id"] == "XSHG:510300"
        and _same_json(cash["view_context"], context)
        and set(context)
        == {"id", "instrument_id", "quote_cutoff", "strategy_result_id", "snapshot_id"}
        and re.fullmatch(r"[a-f0-9]{64}", context["snapshot_id"]) is not None
        and context["snapshot_id"] == overview["provenance"]["snapshot_id"]
        and context["quote_cutoff"] == overview["provenance"]["cutoff"]
        and re.fullmatch(r"[a-f0-9]{64}", quote["id"]) is not None
        and quote["trading_date"] == expected_price_date.isoformat()
        and quote["currency"] == "CNY"
        and quote["price_basis"] == "unadjusted",
        "READY_QUOTE_ANCHOR_INVALID",
    )
    strategy = context["strategy_result_id"]
    _require(
        strategy is None
        or (type(strategy) is str and re.fullmatch(r"[a-f0-9]{64}", strategy) is not None),
        "READY_CONTEXT_INVALID",
    )
    _require(
        re.fullmatch(
            "v1:"
            + context["snapshot_id"]
            + ":"
            + ("none" if strategy is None else strategy)
            + r":[1-9][0-9]{0,18}",
            context["id"],
        )
        is not None
        and int(context["id"].rsplit(":", 1)[1]) <= 9223372036854775807,
        "READY_CONTEXT_INVALID",
    )
    raw_price = _number(quote["close"])
    _require(_decimal(raw_price) == quote["close"], "READY_PRICE_NOT_CANONICAL")
    cutoff, checked, expires = (
        _utc(value) for value in (context["quote_cutoff"], cash["checked_at"], cash["expires_at"])
    )
    _require(cutoff <= checked < expires <= checked + timedelta(seconds=60), "READY_CLOCK_INVALID")
    batch = admit(source["batch"], now=source["recorded_at"])
    _require(
        batch.semantic_digest == source["snapshot_id"]
        and batch.receipt_digest == source["receipt_id"]
        and _utc(source["recorded_at"]) <= checked,
        "READY_SOURCE_ANCHOR_INVALID",
    )
    rounds = [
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
        for frames in (batch.bundle.round_one, batch.bundle.round_two)
    ]
    index = validate_two_rounds(*rounds)
    _ready_source_policy(index, batch.bundle.reports)
    end = index.round_one[-1].end
    _require(expected_price_date <= end, "READY_SOURCE_BEHIND_PRICE")
    price = {
        "bar_id": quote["id"],
        "date": expected_price_date.isoformat(),
        "close": quote["close"],
        "cutoff": cutoff.isoformat().replace("+00:00", "Z"),
        "currency": "CNY",
        "basis": "unadjusted",
        "unit": "fund_unit",
    }
    origin = {
        "snapshot_id": source["snapshot_id"],
        "receipt_id": source["receipt_id"],
        "ordinal": "1",
        "started_at": batch.bundle.started_at,
        "completed_at": batch.bundle.completed_at,
        "recorded_at": _utc(source["recorded_at"]).isoformat().replace("+00:00", "Z"),
        "ranges": [
            {"start": "2025-01-01", "end": "2025-12-31"},
            {"start": "2026-01-01", "end": end.isoformat()},
        ],
        "row_count": len(index.rows),
        "pages_per_round": len(index.round_one),
        "reports": [
            {
                "kind": r.report_kind,
                "year": r.report_year,
                "published_on": r.published_on.isoformat(),
                "document_url": r.document_url,
                "document_sha256": r.document_sha256,
                "document_size": r.document_size,
                "page_count": r.page_count,
                "received_at": r.received_at,
            }
            for r in batch.bundle.reports
        ],
    }
    start = expected_price_date.replace(year=expected_price_date.year - 1)
    knowledge = min(cutoff, datetime.combine(expected_price_date, time(15, 59, 59, 999999), UTC))
    _require(
        (knowledge + timedelta(hours=8)).date() == expected_price_date,
        "READY_KNOWLEDGE_DAY_INVALID",
    )
    events, total = [], Fraction(0)
    for report in batch.bundle.reports:
        public_bound = datetime.combine(report.published_on, time(16), UTC)
        _require(public_bound <= knowledge and len(report.events) == 1, "READY_REPORT_NOT_KNOWN")
        event = report.events[0]
        amount = _number(event.cash_per_ten_units.replace(",", "")) / 10
        included = start < event.ex_date <= expected_price_date
        _require(not included or event.ex_date < expected_price_date, "READY_EVENT_UNRESOLVED")
        if included:
            total += amount
        events.append(
            {
                "id": event.event_id,
                "ex_date": event.ex_date.isoformat(),
                "declared_on": event.declared_on.isoformat(),
                "cash_per_unit": _decimal(amount),
                "kind": "ordinary",
                "included": included,
                "exclusion_reason": None if included else "outside_window",
                "report_url": report.document_url,
            }
        )
    _require(
        [(r.report_kind, r.report_year) for r in batch.bundle.reports]
        == [("annual", 2025), ("interim", 2026)]
        and [e["id"] for e in events]
        == [f"XSHG:510300:{year}:distribution:1" for year in (2025, 2026)]
        and [e["cash_per_unit"] for e in events] == ["0.088", "0.123"]
        and [e["ex_date"] for e in events] == ["2025-06-18", "2026-01-19"]
        and total == Fraction(123, 1000),
        "READY_REVIEWED_EVENTS_INVALID",
    )
    rate = total / raw_price
    result = {
        "policy_id": "sse-510300-cash-coverage-policy/2026-10-23",
        "coverage_start": "2025-10-01",
        "coverage_end": end.isoformat(),
        "window_start_exclusive": start.isoformat(),
        "window_end_inclusive": expected_price_date.isoformat(),
        "knowledge_cutoff": knowledge.isoformat().replace("+00:00", "Z"),
        "knowledge_rule": "earlier_quote_cutoff_or_price_day_end",
        "cash_per_unit": _fraction(total),
        "yield_ratio": _fraction(rate),
        "yield_percent": _percent(rate, 6),
        "events": events,
    }
    _require(
        _same_json(cash["price"], price)
        and _same_json(cash["source"], origin)
        and _same_json(cash["result"], result),
        "READY_PROJECTION_MISMATCH",
    )
    return deepcopy(
        {
            "contract": "fund-cash-ready-expected/v1",
            "view_context": context,
            "price": price,
            "source": origin,
            "result": result,
            "summary_percent": "<0.01%" if rate < Fraction(1, 10000) else _percent(rate, 2) + "%",
        }
    )
