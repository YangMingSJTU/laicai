"""Pure synthetic sealed-input boundaries; no real collection, DB or approval."""

import copy
import importlib.util
import json
import sys
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal, localcontext
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from laicai.market import baostock_review
from laicai.market.calendars import calendar_from_rows
from laicai.market.exchange_schedule_contract import scheduled_dates
from laicai.research import pipeline

SOURCE = Path(__file__).resolve().parents[1] / (
    "src/laicai/execution/real_session_close_projection.py"
)
SPEC = importlib.util.spec_from_file_location("staged_real_session_close_projection", SOURCE)
projection = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = projection
SPEC.loader.exec_module(projection)
ZONE = ZoneInfo("Asia/Shanghai")
RECEIVED = datetime(2026, 10, 25, 1, 0, tzinfo=UTC)


@pytest.fixture(scope="module")
def original_input():
    # These 365 rows and all prices are synthetic parser inputs, not source HTTP
    # originals. Existing production preparation establishes the original seals.
    dates = scheduled_dates()
    calendar = calendar_from_rows(
        [
            {
                "calendar_date": (date(2026, 1, 1) + timedelta(days=offset)).isoformat(),
                "is_trading_day": "1"
                if date(2026, 1, 1) + timedelta(days=offset) in dates
                else "0",
            }
            for offset in range(365)
        ],
        now=RECEIVED - timedelta(minutes=1),
        year=2026,
        evidence_hash=baostock_review.CALENDAR_EVIDENCE_HASH,
        evidence_refs=("synthetic unit metadata only; not original response",),
    )
    source = pipeline.SourceEvidence(
        source_id=baostock_review.SOURCE_ID,
        evidence_hash=baostock_review.SOURCE_EVIDENCE_HASH,
        identity_verified=True,
        usage_verified=True,
        units_verified=True,
        completion_verified=True,
        reviewed_at=datetime.fromisoformat(baostock_review.REVIEWED_AT),
        covered_start=date(2026, 1, 5),
        covered_end=date(2026, 12, 31),
        normalization_version=baostock_review.NORMALIZATION_VERSION,
        currency="CNY",
        evidence_refs=("synthetic unit source only; not financial approval",),
    )
    bars = tuple(
        pipeline.BarInput(
            trading_date=day,
            open=Decimal(100 + index),
            high=Decimal(102 + index),
            low=Decimal(99 + index),
            close=Decimal(101 + index),
            volume=Decimal("100000"),
            turnover=Decimal(101 + index) * Decimal("100000"),
            completed_at=datetime.combine(day, time(17, 30), ZONE),
            received_at=RECEIVED,
            raw_hash=pipeline.digest({"synthetic row, not upstream bytes": index}),
        )
        for index, day in enumerate(dates[:21])
    )
    batch = pipeline.ObservationBatch(
        instrument_id="XSHG:510300",
        data_mode="real",
        decision_date=bars[-1].trading_date,
        cutoff=RECEIVED,
        kind="backfill",
        source=source,
        calendar=calendar,
        bars=bars,
    )
    prepared = pipeline.prepare_batch(batch)
    members = []
    for index, (bar, content_hash) in enumerate(zip(bars, prepared.bar_hashes, strict=True)):
        members.append(
            (
                index,
                {
                    **bar.model_dump(mode="json", exclude={"is_complete"}),
                    "id": pipeline.digest({"instrument": batch.instrument_id, "bar": content_hash}),
                    "instrument_id": batch.instrument_id,
                    "data_mode": batch.data_mode,
                    "source_id": source.source_id,
                    "source_evidence": source.model_dump(mode="json"),
                    "normalization_version": source.normalization_version,
                    "price_basis": source.price_basis,
                    "currency": source.currency,
                    "volume_unit": source.volume_unit,
                    "content_hash": content_hash,
                    "revises_id": None,
                },
            )
        )
    strategy = {"id": pipeline.STRATEGY_ID, "code_hash": pipeline.STRATEGY_CODE_HASH}
    input_hash = pipeline.digest(
        {
            "bars": [bar["id"] for _, bar in members],
            "calendar": prepared.calendar_hash,
            "strategy": strategy["id"],
            "strategy_code": strategy["code_hash"],
            "decision_date": batch.decision_date.isoformat(),
        }
    )
    snapshot = {
        "id": pipeline.digest(
            {"input_hash": input_hash, "cutoff": pipeline.utc_string(batch.cutoff)}
        ),
        "instrument_id": batch.instrument_id,
        "calendar_id": prepared.calendar_hash,
        "data_mode": batch.data_mode,
        "decision_date": batch.decision_date.isoformat(),
        "cutoff": pipeline.utc_string(batch.cutoff),
        "input_hash": input_hash,
        "quality": {"status": "valid", "sample_count": len(members), "price_basis": "unadjusted"},
    }
    sealed_calendar = {
        "id": prepared.calendar_hash,
        "venue": calendar.venue,
        "timezone": calendar.timezone,
        "data_mode": "real",
        "covered_start": calendar.covered_start.isoformat(),
        "covered_end": calendar.covered_end.isoformat(),
        "as_of": calendar.as_of.isoformat(),
        "verified": True,
        "sessions": [item.model_dump(mode="json") for item in calendar.sessions],
        "evidence": calendar.model_dump(mode="json", exclude={"sessions"}),
    }
    subject = {
        "id": batch.instrument_id,
        "venue": "XSHG",
        "currency": "CNY",
        "timezone": "Asia/Shanghai",
        "data_mode": "real",
    }
    return {
        "snapshot": snapshot,
        "ordered_bars": members,
        "sealed_calendar": sealed_calendar,
        "subject": subject,
        "source_strategy": strategy,
    }


@pytest.fixture
def originals(original_input):
    return copy.deepcopy(original_input)


def build(inputs):
    return projection.build_projection(**inputs)


def test_existing_preparation_seals_survive_with_four_separate_original_clocks(originals):
    before = copy.deepcopy(originals)
    candidate = build(originals)
    assert originals == before
    assert candidate.contract == "real-session-close-projection/v1"
    assert candidate.purpose == "candidate_only" and candidate.raw_response_state == "not_included"
    for (_, original), row in zip(originals["ordered_bars"], candidate.rows, strict=True):
        assert row.session_close_at.astimezone(ZONE).time() == time(15)
        assert row.source_completed_at.astimezone(ZONE).time() == time(17, 30)
        assert row.available_at == row.recorded_at == row.bar.received_at == RECEIVED
        assert row.bar.source_published_at is None
        assert row.bar.raw_hash == original["raw_hash"]
        assert row.bar.content_hash == original["content_hash"]
        assert row.bar.volume_unit == "share" and row.bar.volume == Decimal("100000")
        assert row.bar.id == original["id"]
    assert not {"opens_at", "tradable", "payment", "approved_at", "response_bytes"}.intersection(
        type(candidate).model_fields
    )


def test_digest_roundtrip_and_separately_supplied_originals_are_exact(originals):
    candidate = build(originals)
    raw = projection.canonical_bytes(candidate)
    reopened = projection.decode_projection(raw)
    assert projection.projection_id(candidate) == projection.projection_id(reopened)
    assert projection.validate_projection(reopened, **originals) == candidate
    assert json.loads(raw)["rows"][0]["bar"]["source_published_at"] is None


@pytest.mark.parametrize(
    "where,key,value",
    [
        ("subject", "id", "XSHG:600519"),
        ("subject", "data_mode", "fixture"),
        ("subject", "currency", "USD"),
        ("subject", "venue", "TEST"),
        ("subject", "timezone", "UTC"),
        ("snapshot", "calendar_id", "a" * 64),
        ("snapshot", "input_hash", "a" * 64),
        ("snapshot", "id", "a" * 64),
        ("source_strategy", "id", "wrong-source-strategy"),
        ("source_strategy", "code_hash", "a" * 64),
        ("sealed_calendar", "verified", 1),
        ("sealed_calendar", "data_mode", "fixture"),
    ],
)
def test_identity_and_all_original_seals_reject(originals, where, key, value):
    originals[where][key] = value
    with pytest.raises(projection.ProjectionRejected):
        build(originals)


@pytest.mark.parametrize(
    "key,value",
    [
        ("volume_unit", "fund_unit"),
        ("price_basis", "adjusted"),
        ("currency", "USD"),
        ("data_mode", "fixture"),
        ("source_id", "another-source"),
        ("raw_hash", "A" * 64),
        ("content_hash", "a" * 64),
        ("id", "a" * 64),
        ("revises_id", "not-a-hash"),
        ("source_published_at", "2026-01-05T07:00:00+00:00"),
        ("completed_at", "2026-01-05T07:00:00+00:00"),
        ("received_at", "2026-01-05T09:29:00+00:00"),
        ("received_at", "2026-10-25T01:00:00.0000001+00:00"),
        ("close", 101.0),
        ("volume", True),
        ("open", 100),
        ("volume", "NaN"),
        ("volume", "-1"),
        ("close", "101.00000000001"),
        ("close", "9999999999999999999"),
        ("high", "2"),
        ("low", "0"),
    ],
)
def test_original_bar_semantics_and_exact_numeric_types_reject(originals, key, value):
    originals["ordered_bars"][0][1][key] = value
    with pytest.raises(projection.ProjectionRejected):
        build(originals)


@pytest.mark.parametrize(
    "mutation",
    [
        "missing_first",
        "missing_hidden",
        "duplicate",
        "reverse",
        "position_bool",
        "bad_tail",
        "count_bool",
        "calendar_gap",
    ],
)
def test_full_membership_including_hidden_and_calendar_members_is_required(originals, mutation):
    members = originals["ordered_bars"]
    if mutation == "missing_first":
        members.pop(0)
    elif mutation == "missing_hidden":
        members.pop(10)
    elif mutation == "duplicate":
        members[10] = copy.deepcopy(members[9])
    elif mutation == "reverse":
        members.reverse()
    elif mutation == "position_bool":
        members[0] = (False, members[0][1])
    elif mutation == "bad_tail":
        members[-1][1]["source_evidence"]["units_verified"] = False
    elif mutation == "count_bool":
        originals["snapshot"]["quality"]["sample_count"] = True
    else:
        originals["sealed_calendar"]["sessions"].pop(-1)
    with pytest.raises(projection.ProjectionRejected):
        build(originals)


@pytest.mark.parametrize(
    "key,value",
    [
        ("source_completed_at", "2026-01-05T07:00:00Z"),
        ("session_close_at", "2026-01-05T09:30:00Z"),
        ("available_at", "2026-01-05T09:30:00Z"),
        ("recorded_at", "2026-10-25T01:00:01Z"),
        ("receipt_binding_hash", "a" * 64),
        ("position", True),
    ],
)
def test_projected_clock_or_receipt_cannot_relabel_original(originals, key, value):
    value_wire = build(originals).model_dump(mode="json")
    value_wire["rows"][0][key] = value
    with pytest.raises(projection.ProjectionRejected):
        projection.admit_projection(value_wire)


def test_model_copy_extra_at_every_boundary_is_not_silently_dropped(originals):
    candidate = build(originals)
    bad_bar = candidate.rows[0].bar.model_copy(update={"response_bytes": "pretend-original"})
    bad_row = candidate.rows[0].model_copy(update={"bar": bad_bar})
    for bad in (
        candidate.model_copy(update={"approved_at": RECEIVED}),
        candidate.model_copy(update={"rows": (bad_row, *candidate.rows[1:])}),
        candidate.model_copy(
            update={"calendar": candidate.calendar.model_copy(update={"opens_at": "invented"})}
        ),
    ):
        with pytest.raises(projection.ProjectionRejected):
            projection.admit_projection(bad)


def test_received_and_raw_hash_are_bound_even_though_pipeline_content_hash_excludes_them(originals):
    candidate = build(originals)
    originals["ordered_bars"][0][1]["raw_hash"] = "b" * 64
    changed = build(originals)
    assert changed.rows[0].bar.id == candidate.rows[0].bar.id
    assert changed.rows[0].receipt_binding_hash != candidate.rows[0].receipt_binding_hash
    assert projection.projection_id(changed) != projection.projection_id(candidate)
    with pytest.raises(projection.ProjectionRejected):
        projection.validate_projection(candidate, **originals)


@pytest.mark.parametrize(
    "raw",
    [
        b'{"contract":"a","contract":"b"}',
        b'{"x": NaN}',
        b"\xff",
        b"",
    ],
)
def test_strict_original_json_decoder(raw):
    with pytest.raises(projection.ProjectionRejected):
        projection.decode_projection(raw)


def test_separate_source_strategy_is_required_and_not_replaced_with_current_constant(originals):
    candidate = build(originals)
    with pytest.raises(TypeError):
        projection.build_projection(
            originals["snapshot"],
            originals["ordered_bars"],
            originals["sealed_calendar"],
            subject=originals["subject"],
        )
    with localcontext() as context:
        context.prec = 8
        assert projection.projection_id(build(originals)) == projection.projection_id(candidate)


def test_exact_historical_source_strategy_can_differ_from_current_constant(originals):
    originals["source_strategy"] = {"id": "original-source-strategy/v9", "code_hash": "c" * 64}
    snapshot = originals["snapshot"]
    input_hash = pipeline.digest(
        {
            "bars": [bar["id"] for _, bar in originals["ordered_bars"]],
            "calendar": originals["sealed_calendar"]["id"],
            "strategy": "original-source-strategy/v9",
            "strategy_code": "c" * 64,
            "decision_date": snapshot["decision_date"],
        }
    )
    snapshot["input_hash"] = input_hash
    snapshot["id"] = pipeline.digest({"input_hash": input_hash, "cutoff": snapshot["cutoff"]})
    assert build(originals).source_strategy.id == "original-source-strategy/v9"


@pytest.mark.parametrize(
    "value",
    ["2026-10-25T01:00:00", "2026-10-25 01:00:00Z", 1792890000, True, "2027-01-01T00:00:00Z"],
)
def test_clock_grammar_and_reviewed_calendar_coverage_are_not_widened(originals, value):
    originals["snapshot"]["cutoff"] = value
    with pytest.raises(projection.ProjectionRejected):
        build(originals)


def test_unapproved_candidate_never_calls_provider_or_financial_gate(originals, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("unexpected financial or collection authority")

    monkeypatch.setattr(pipeline, "source_gate", forbidden)
    monkeypatch.setattr(pipeline, "commit_observation", forbidden)
    assert build(originals).purpose == "candidate_only"
