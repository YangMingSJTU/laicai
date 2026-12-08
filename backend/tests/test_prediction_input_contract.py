"""Strict sealed-input regression cases; quotes here are synthetic TEST data only."""

from copy import deepcopy
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import select
from test_market_calendars import rows as rows
from test_prediction_permissions import issuance
from test_prediction_postgres import end_price_batch, publish_snapshot, service_fixture
from test_prediction_postgres import workspace as workspace

from laicai.market.baostock_review import CALENDAR_EVIDENCE_HASH
from laicai.market.calendars import calendar_from_rows
from laicai.market.models import BarRevision, CalendarSnapshot, Instrument, Observation
from laicai.research.pipeline import digest
from laicai.research.predictions import input_contract as contract
from laicai.research.predictions import service
from laicai.research.predictions.models import PredictionRecord


@pytest.fixture
def sealed(monkeypatch):
    session, release, snapshot, calendar, _, clock = issuance(monkeypatch)
    identity = session.get(Instrument, snapshot.instrument_id)
    source = session.scalar(select(Observation))
    members = list(enumerate(session.scalars.return_value))
    return SimpleNamespace(
        session=session,
        release=release,
        snapshot=snapshot,
        stored=calendar,
        identity=identity,
        source=source,
        members=members,
        now=clock[0],
    )


def calendar_for(case):
    return contract.validate_calendar_seal(
        case.stored,
        identity=case.identity,
        mode=case.snapshot.data_mode,
        evidence_cutoff=case.snapshot.cutoff,
    )


def validate(case):
    return contract.validate_snapshot_seal(
        case.snapshot,
        case.source,
        case.members,
        identity=case.identity,
        calendar=calendar_for(case),
        known_at=case.now,
    )


def test_canonical_test_inputs_pass_without_changing_frozen_values(sealed):
    before = deepcopy((vars(sealed.snapshot), vars(sealed.stored), vars(sealed.source)))
    assert validate(sealed) == tuple(row[1] for row in sealed.members)
    assert (vars(sealed.snapshot), vars(sealed.stored), vars(sealed.source)) == before


@pytest.mark.parametrize(
    "field,value",
    [
        ("id", "a" * 64),
        ("venue", "XSHG"),
        ("timezone", "UTC"),
        ("data_mode", "real"),
        ("verified", False),
        ("verified", 1),
        ("covered_start", date(2026, 8, 2)),
        ("covered_end", date(2026, 8, 30)),
        ("as_of", datetime(2026, 7, 2, tzinfo=UTC)),
    ],
)
def test_calendar_columns_must_match_frozen_json(sealed, field, value):
    setattr(sealed.stored, field, value)
    with pytest.raises(contract.InputRejected):
        calendar_for(sealed)


@pytest.mark.parametrize("value", [False, 1, "true", None])
def test_calendar_verified_cannot_be_coerced(sealed, value):
    sealed.stored.evidence["verified"] = value
    with pytest.raises(contract.InputRejected):
        calendar_for(sealed)


@pytest.mark.parametrize(
    "change", ["future", "duplicate", "reordered", "local_date", "refs", "zone", "extra"]
)
def test_self_consistent_calendar_still_needs_valid_dates_and_evidence(sealed, change):
    value = sealed.stored
    if change == "future":
        value.as_of = sealed.now + timedelta(days=1)
        value.evidence["as_of"] = value.as_of.isoformat()
    elif change == "duplicate":
        value.sessions.append(value.sessions[-1])
    elif change == "reordered":
        value.sessions.reverse()
    elif change == "local_date":
        value.sessions[0]["close_at"] = "2026-08-02T07:00:00Z"
    elif change == "refs":
        value.evidence["evidence_refs"] = [" "]
    elif change == "zone":
        value.timezone = value.evidence["timezone"] = sealed.identity.timezone = "Invalid/Timezone"
    else:
        value.evidence["unexpected"] = "not allowed"
    # Rehash the edited object to prove that shape/chronology is checked as well.
    value.id = digest({"mode": "fixture", **value.evidence, "sessions": value.sessions})
    with pytest.raises(contract.InputRejected):
        calendar_for(sealed)


@pytest.mark.parametrize(
    "field,value",
    [
        ("instrument_id", "TEST:ANOTHER"),
        ("data_mode", "real"),
        ("currency", "USD"),
        ("volume_unit", "lot"),
        ("price_basis", "adjusted"),
        ("normalization_version", "another/v2"),
        ("source_id", "another-source"),
        ("raw_hash", None),
        ("raw_hash", "z" * 64),
        ("content_hash", "b" * 64),
        ("id", "c" * 64),
        ("open", Decimal("0")),
        ("close", Decimal("NaN")),
        ("volume", Decimal("-1")),
        ("turnover", Decimal("-1")),
        ("high", Decimal("1")),
        ("low", Decimal("1000")),
        ("close", 123.4),
        ("close", Decimal("101.00000000001")),
        ("completed_at", datetime(2026, 8, 1, 6, tzinfo=UTC)),
        ("received_at", datetime(2026, 9, 1, tzinfo=UTC)),
        ("completed_at", datetime(2026, 8, 1, 7)),
        ("source_published_at", datetime(2026, 8, 1, 6, tzinfo=UTC)),
    ],
)
def test_every_bar_field_is_revalidated(sealed, field, value):
    bar = sealed.members[0][1]
    setattr(bar, field, value)
    with pytest.raises(contract.InputRejected):
        contract.validate_bar_seal(
            bar,
            identity=sealed.identity,
            calendar=calendar_for(sealed),
            mode="fixture",
            receipt_cutoff=sealed.snapshot.cutoff,
        )


@pytest.mark.parametrize(
    "field,value",
    [
        ("source_id", "wrong-source"),
        ("normalization_version", "wrong/v1"),
        ("currency", "USD"),
        ("volume_unit", "lot"),
        ("price_basis", "adjusted"),
        ("evidence_hash", "bad"),
        ("reviewed_at", "2026-09-01T00:00:00Z"),
        ("covered_start", "2026-08-02"),
        ("covered_end", "2026-07-31"),
        ("identity_verified", "true"),
        ("usage_verified", 1),
        ("units_verified", None),
        ("evidence_refs", []),
        ("evidence_refs", [" "]),
        ("unexpected", True),
    ],
)
def test_source_json_is_bound_strictly_not_just_by_approved_hash(sealed, field, value):
    sealed.members[0][1].source_evidence[field] = value
    with pytest.raises(contract.InputRejected):
        validate(sealed)


@pytest.mark.parametrize("count", [True, "30", None, 29, 31])
def test_sample_count_is_an_exact_integer(sealed, count):
    sealed.snapshot.quality["sample_count"] = count
    with pytest.raises(contract.InputRejected, match="SNAPSHOT_MEMBERSHIP_MISMATCH"):
        validate(sealed)


@pytest.mark.parametrize("change", ["gap", "bool", "duplicate", "reverse", "missing_day", "empty"])
def test_exact_membership_requires_positions_uniqueness_and_all_sessions(sealed, change):
    if change == "gap":
        sealed.members[0] = (1, sealed.members[0][1])
    elif change == "bool":
        sealed.members[0] = (False, sealed.members[0][1])
    elif change == "duplicate":
        sealed.members[1] = (1, sealed.members[0][1])
    elif change == "reverse":
        sealed.members = list(enumerate(reversed([row[1] for row in sealed.members])))
    elif change == "missing_day":
        sealed.members = list(enumerate([row[1] for row in sealed.members if row[0] != 10]))
        sealed.snapshot.quality["sample_count"] -= 1
    else:
        sealed.members = []
        sealed.snapshot.quality["sample_count"] = 0
    with pytest.raises(contract.InputRejected):
        validate(sealed)


@pytest.mark.parametrize(
    "field,value",
    [
        ("strategy_version_id", "another-algorithm/v1"),
        ("instrument_id", "TEST:OTHER"),
        ("snapshot_id", "a" * 64),
        ("input_hash", "b" * 64),
        ("id", "c" * 64),
        ("decision_date", date(2026, 8, 29)),
        ("status", "unavailable"),
        ("observed_at", datetime(2026, 9, 1, tzinfo=UTC)),
        ("observed_at", datetime(2026, 8, 30, 7, tzinfo=UTC)),
    ],
)
def test_market_seal_is_the_fixed_ma_anchor_known_at_generation(sealed, field, value):
    setattr(sealed.source, field, value)
    with pytest.raises(contract.InputRejected):
        validate(sealed)


@pytest.mark.parametrize("field", ["input_hash", "id", "calendar_id"])
def test_snapshot_hashes_cannot_be_self_reported(sealed, field):
    setattr(sealed.snapshot, field, "f" * 64)
    with pytest.raises(contract.InputRejected):
        validate(sealed)


def test_late_historical_price_validation_does_not_require_current_calendar_year(sealed):
    calendar = calendar_for(sealed)
    evidence = contract.validate_bar_seal(
        sealed.members[-1][1],
        identity=sealed.identity,
        calendar=calendar,
        mode="fixture",
        receipt_cutoff=datetime(2027, 1, 1, tzinfo=UTC),
    )
    assert evidence.source_id == sealed.members[-1][1].source_id


def test_real_calendar_is_checked_against_reviewed_sessions_without_fake_real_quotes(rows):
    checked = calendar_from_rows(
        rows,
        now=datetime(2026, 10, 8, tzinfo=UTC),
        year=2026,
        evidence_hash=CALENDAR_EVIDENCE_HASH,
        evidence_refs=("reviewed public calendar",),
    )
    stored = SimpleNamespace(
        **checked.model_dump(exclude={"calendar_id", "evidence_hash", "sessions", "evidence_refs"}),
        id=digest({"mode": "real", **checked.model_dump(mode="json")}),
        data_mode="real",
        evidence=checked.model_dump(mode="json", exclude={"sessions"}),
        sessions=[item.model_dump(mode="json") for item in checked.sessions],
    )
    identity = SimpleNamespace(
        id="XSHG:510300", venue="XSHG", timezone="Asia/Shanghai", verification_status="verified"
    )
    assert (
        contract.validate_calendar_seal(
            stored,
            identity=identity,
            mode="real",
            evidence_cutoff=datetime(2026, 10, 9, tzinfo=UTC),
        )
        == checked
    )
    stored.sessions.pop(0)
    modified = {**stored.evidence, "sessions": stored.sessions}
    stored.id = digest({"mode": "real", **modified})
    with pytest.raises(contract.InputRejected):
        contract.validate_calendar_seal(
            stored,
            identity=identity,
            mode="real",
            evidence_cutoff=datetime(2026, 10, 9, tzinfo=UTC),
        )


def test_real_calendar_rejects_huge_unreviewed_span_before_building_rows(monkeypatch, rows):
    checked = calendar_from_rows(
        rows,
        now=datetime(2026, 10, 8, tzinfo=UTC),
        year=2026,
        evidence_hash=CALENDAR_EVIDENCE_HASH,
        evidence_refs=("reviewed public calendar",),
    ).model_copy(update={"covered_start": date(1, 1, 1), "covered_end": date(9999, 12, 31)})
    stored = SimpleNamespace(
        **checked.model_dump(exclude={"calendar_id", "evidence_hash", "sessions", "evidence_refs"}),
        id=digest({"mode": "real", **checked.model_dump(mode="json")}),
        data_mode="real",
        evidence=checked.model_dump(mode="json", exclude={"sessions"}),
        sessions=[item.model_dump(mode="json") for item in checked.sessions],
    )
    identity = SimpleNamespace(
        id="XSHG:510300", venue="XSHG", timezone="Asia/Shanghai", verification_status="verified"
    )
    monkeypatch.setattr(
        contract,
        "calendar_from_rows",
        lambda *_args, **_kwargs: pytest.fail("must reject before row allocation"),
    )
    with pytest.raises(contract.InputRejected, match="CALENDAR_COVERAGE_INCOMPLETE"):
        contract.validate_calendar_seal(
            stored,
            identity=identity,
            mode="real",
            evidence_cutoff=datetime(2026, 10, 9, tzinfo=UTC),
        )


def test_hot_edited_input_contract_is_rejected_before_any_database_access(monkeypatch, sealed):
    original = service.Path.read_text

    def edited(path, *args, **kwargs):
        value = original(path, *args, **kwargs)
        return (
            value + "\n# simulated hot edit" if str(path).endswith("input_contract.py") else value
        )

    monkeypatch.setattr(service.Path, "read_text", edited)
    sealed.session.reset_mock()
    with pytest.raises(service.PredictionConflict, match="LOADED_ARTIFACT_MISMATCH"):
        service.issue_prediction(sealed.session, sealed.release.id, sealed.snapshot.id)
    sealed.session.scalar.assert_not_called()
    sealed.session.add.assert_not_called()


def test_new_issuance_input_hash_binds_the_validator_artifact(monkeypatch):
    session, release, snapshot, calendar, _, _ = issuance(monkeypatch)
    record = service.issue_prediction(session, release.id, snapshot.id)
    assert record.input_hash == digest(
        {
            "release": release.config_hash,
            "snapshot": snapshot.input_hash,
            "bar_ids": [bar.id for bar in session.scalars.return_value],
            "calendar": calendar.id,
            "evaluation_code": service.kernel.CODE_HASH,
            "schema_code": service.kernel.SCHEMA_CODE_HASH,
            "input_contract": contract.CODE_HASH,
            "use_review_code": service.use_review.CODE_HASH,
            "use_review": None,
        }
    )


@pytest.mark.parametrize("invalid", ["calendar", "quality"])
def test_issuance_malformed_metadata_is_a_stable_conflict_before_calculation(monkeypatch, invalid):
    session, release, snapshot, calendar, _, _ = issuance(monkeypatch)
    if invalid == "calendar":
        calendar.evidence = []
    else:
        snapshot.quality = []
    with pytest.raises(service.PredictionConflict):
        service.issue_prediction(session, release.id, snapshot.id)
    session.add.assert_not_called()


def maturity_case(monkeypatch):
    session, release, snapshot, stored, _, clock = issuance(monkeypatch)
    record = service.issue_prediction(session, release.id, snapshot.id)
    identity = session.get(Instrument, snapshot.instrument_id)
    values = {PredictionRecord: record, CalendarSnapshot: stored, Instrument: identity}
    session.get.side_effect = lambda model, _identifier, **_options: values[model]

    # Use the class directly, without creating any persisted strategy or price.
    def scalar(query):
        if str(query) == "SELECT current_database()":
            return "laicai_test_unit"
        return (
            release if query.column_descriptions[0]["entity"] is service.StrategyRelease else None
        )

    session.scalar.side_effect = scalar
    return session, record, clock


@pytest.mark.parametrize(
    "change", ["record_due", "payload_due", "record_identity", "calendar_missing"]
)
def test_maturity_derives_target_from_original_calendar_not_self_reported_due(monkeypatch, change):
    session, record, clock = maturity_case(monkeypatch)
    clock[0] = record.matures_at + timedelta(hours=2)
    if change == "record_due":
        record.matures_at += timedelta(hours=1)
    elif change == "payload_due":
        shifted = (record.matures_at + timedelta(hours=1)).isoformat()
        record.payload["resolved_target"]["end_close_at"] = shifted
        record.payload["valid_until"] = shifted
    elif change == "record_identity":
        record.instrument_id = "TEST:ANOTHER"
    else:
        get = session.get.side_effect
        session.get.side_effect = lambda model, identifier, **options: (
            None if model is CalendarSnapshot else get(model, identifier, **options)
        )
    with pytest.raises(service.PredictionConflict, match="FROZEN_TARGET_"):
        service.evaluate_record(session, record.id)
    # Issuance already added one record; assessment must not append another.
    assert session.add.call_count == 1


def test_late_maturity_without_price_preserves_missing_not_zero(monkeypatch):
    session, record, clock = maturity_case(monkeypatch)
    clock[0] = datetime(2027, 1, 1, tzinfo=UTC)
    result = service.evaluate_record(session, record.id)
    assert result.status == "missing"
    assert result.payload["matched"] is None
    assert result.payload["price_return"] is None


@pytest.mark.parametrize("failure", ["hash", "currency", "publication", "price", "raw_hash"])
def test_maturity_bad_revision_appends_unscored_anomaly_not_fake_price(monkeypatch, failure):
    session, record, clock = maturity_case(monkeypatch)
    clock[0] = record.matures_at + timedelta(hours=2)
    latest = deepcopy(session.scalars.return_value[-1])
    latest.trading_date = record.matures_at.date()
    latest.completed_at = record.matures_at
    latest.received_at = record.matures_at + timedelta(minutes=1)
    if failure == "currency":
        latest.currency = "USD"
    elif failure == "publication":
        latest.source_published_at = record.matures_at + timedelta(hours=1)
    elif failure == "price":
        latest.close = Decimal("NaN")
    elif failure == "raw_hash":
        latest.raw_hash = None
    # Reusing a start-day bar ID/content hash cannot certify a target-day price.
    original = session.scalar.side_effect
    session.scalar.side_effect = lambda query: (
        latest
        if getattr(query, "column_descriptions", [{}])[0].get("entity") is BarRevision
        else original(query)
    )
    result = service.evaluate_record(session, record.id)
    assert result.status == "anomalous"
    assert result.reason_code == "EVIDENCE_REPORTED_ANOMALOUS"
    assert result.payload["matched"] is None
    assert result.payload["price_return"] is None
    assert result.payload["end_close"] is None


@pytest.mark.parametrize("field", ["completed_at", "received_at"])
def test_maturity_unsafe_clock_defers_instead_of_inventing_available_evidence(monkeypatch, field):
    session, record, clock = maturity_case(monkeypatch)
    clock[0] = record.matures_at + timedelta(hours=2)
    latest = deepcopy(session.scalars.return_value[-1])
    latest.trading_date = record.matures_at.date()
    latest.completed_at = record.matures_at
    latest.received_at = record.matures_at + timedelta(minutes=1)
    setattr(latest, field, getattr(latest, field).replace(tzinfo=None))
    original = session.scalar.side_effect
    session.scalar.side_effect = lambda query: (
        latest
        if getattr(query, "column_descriptions", [{}])[0].get("entity") is BarRevision
        else original(query)
    )
    with pytest.raises(service.PredictionConflict, match="INVALID_PRICE_EVIDENCE"):
        service.evaluate_record(session, record.id)
    assert session.add.call_count == 1


def test_registered_formal_fact_cannot_change_input_refs_or_contract(sealed):
    calendar = calendar_for(sealed)
    bars = validate(sealed)
    source = bars[0].source_evidence
    refs = {
        "snapshot_id": sealed.snapshot.id,
        "source_observation_id": sealed.source.id,
        "calendar_snapshot_id": sealed.snapshot.calendar_id,
        "calendar_id": calendar.calendar_id,
        "calendar_evidence_hash": calendar.evidence_hash,
        "cutoff": sealed.snapshot.cutoff.isoformat().replace("+00:00", "Z"),
        "sample_count": len(bars),
        "bar_ids": [bar.id for bar in bars],
        "sources": [
            {
                "source_id": source["source_id"],
                "evidence_hash": source["evidence_hash"],
                "evidence_refs": source["evidence_refs"],
            }
        ],
    }
    # utc_string, rather than a test's chosen ISO spelling, is canonical.
    refs["cutoff"] = service.utc_string(sealed.snapshot.cutoff)
    fact = SimpleNamespace(
        input_refs=refs,
        contract_hash=service.observation_contract.CONTRACT_HASH,
        input_hash=digest(
            {
                "contract": service.observation_contract.CONTRACT,
                "release": sealed.release.id,
                "config": sealed.release.config_hash,
                "code": sealed.release.code_hash,
                "inputs": refs,
            }
        ),
    )
    service.formal_fact_inputs(fact, sealed.release, sealed.snapshot, sealed.source, calendar, bars)
    for field, value in (("contract_hash", "f" * 64), ("input_hash", "f" * 64), ("input_refs", {})):
        altered = SimpleNamespace(**{**vars(fact), field: value})
        with pytest.raises(service.PredictionConflict, match="REGISTERED_FORMAL_INPUT_MISMATCH"):
            service.formal_fact_inputs(
                altered, sealed.release, sealed.snapshot, sealed.source, calendar, bars
            )


@pytest.mark.integration
def test_known_bad_price_revision_leaves_denominator_and_later_recovers(workspace, monkeypatch):
    release, batch, clock = service_fixture(workspace, monkeypatch)
    snapshot = publish_snapshot(workspace, batch)
    prediction = service.issue_prediction(workspace, release["id"], snapshot.id)
    clock[0] = prediction.matures_at + timedelta(hours=3)
    publish_snapshot(workspace, end_price_batch(batch, close="133"))
    first = service.evaluate_record(workspace, prediction.id)
    pinned = service.page(workspace, release["id"])
    assert first.status == "evaluated" and pinned["summary"]["valid"] == 1
    original = workspace.scalar(
        select(BarRevision)
        .where(
            BarRevision.instrument_id == snapshot.instrument_id,
            BarRevision.trading_date == prediction.matures_at.date(),
        )
        .order_by(BarRevision.received_at.desc())
        .limit(1)
    )
    assert original.instrument_id.startswith("TEST:")
    # This deliberately invalid, clearly TEST revision is appended through normal
    # SQL constraints. No frozen row is changed and no trigger is bypassed.
    values = {
        column.name: getattr(original, column.name) for column in BarRevision.__table__.columns
    }
    bad_id = digest({"malformed_test_revision": uuid4().hex})
    bad = BarRevision(
        **{
            **values,
            "id": bad_id,
            "content_hash": digest({"invalid_test_content": bad_id}),
            "received_at": original.received_at + timedelta(minutes=10),
            "revises_id": original.id,
        }
    )
    workspace.add(bad)
    workspace.flush()
    second = service.evaluate_record(workspace, prediction.id)
    assert second.status == "anomalous" and second.version == 2
    assert second.revises_id == first.id
    assert second.payload["matched"] is second.payload["price_return"] is None
    assert service.evaluate_record(workspace, prediction.id).id == second.id
    current = service.page(workspace, release["id"])
    assert current["summary"]["valid"] == 0 and current["summary"]["anomalous"] == 1
    historical = service.page(workspace, release["id"], context=pinned["context"])
    assert historical["summary"]["valid"] == 1
    assert historical["items"][0]["evaluation"]["id"] == first.id
    publish_snapshot(
        workspace, end_price_batch(batch, close="125", received_delay=timedelta(hours=2))
    )
    third = service.evaluate_record(workspace, prediction.id)
    assert third.status == "evaluated" and third.version == 3
    assert third.revises_id == second.id
    assert service.page(workspace, release["id"])["summary"]["valid"] == 1
    assert (
        service.page(workspace, release["id"], context=pinned["context"])["summary"]["valid"] == 1
    )
