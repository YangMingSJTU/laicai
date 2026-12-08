"""Read-only projections; real-mode cases contain metadata, never fabricated prices."""

from copy import deepcopy
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sqlalchemy.orm import Session

from laicai.market import source_policy
from laicai.research.predictions import read_projection as projection

AS_OF = datetime(2026, 9, 1, 9, tzinfo=UTC)


def source_metadata(source_id="test-source", evidence_hash="a" * 64):
    return {
        "source_id": source_id,
        "evidence_hash": evidence_hash,
        "identity_verified": True,
        "usage_verified": True,
        "units_verified": True,
        "completion_verified": True,
        "reviewed_at": "2026-07-01T00:00:00+00:00",
        "covered_start": "2026-08-01",
        "covered_end": "2026-09-01",
        "normalization_version": "test/v1",
        "price_basis": "unadjusted",
        "currency": "CNY",
        "volume_unit": "share",
        "evidence_refs": ["TEST source metadata; no market data or permission claim"],
    }


def projection_case(*, mode="fixture", with_maturity=True):
    # There are deliberately no OHLC, volume or other synthetic real financial values.
    record = SimpleNamespace(
        id="d" * 64,
        snapshot_id="e" * 64,
        instrument_id="TEST:READ_PROJECTION" if mode == "fixture" else "XSHG:510300",
        data_mode=mode,
    )
    snapshot = SimpleNamespace(
        id=record.snapshot_id,
        instrument_id=record.instrument_id,
        data_mode=mode,
        cutoff=datetime(2026, 8, 30, 8, tzinfo=UTC),
        quality={"status": "valid", "sample_count": 2},
    )

    def bar(identifier, day, evidence):
        return SimpleNamespace(
            id=identifier,
            instrument_id=record.instrument_id,
            data_mode=mode,
            trading_date=day,
            source_id=evidence["source_id"],
            source_evidence=evidence,
            normalization_version=evidence["normalization_version"],
            currency=evidence["currency"],
            price_basis=evidence["price_basis"],
            volume_unit=evidence["volume_unit"],
            received_at=snapshot.cutoff,
        )

    bars = [
        bar("1" * 64, date(2026, 8, 29), source_metadata()),
        bar("2" * 64, date(2026, 8, 30), source_metadata()),
    ]
    end = bar("3" * 64, date(2026, 8, 31), source_metadata("test-end", "b" * 64))
    end.received_at = datetime(2026, 8, 31, 8, tzinfo=UTC)
    latest = (
        SimpleNamespace(
            prediction_id=record.id,
            status="evaluated",
            evaluated_at=end.received_at + timedelta(minutes=1),
            recorded_at=end.received_at + timedelta(minutes=2),
            payload={"prediction_id": record.id, "end_price_evidence_id": end.id},
        )
        if with_maturity
        else None
    )
    session = MagicMock(spec=Session)
    session.execute.return_value = [(snapshot, index, value) for index, value in enumerate(bars)]
    session.scalars.return_value = [end]
    session.scalar.return_value = "laicai_test_projection"
    return session, record, latest, snapshot, bars, end


def project(case, *, approvals=(), as_of=AS_OF):
    session, record, latest, *_ = case
    return projection.row_projections(
        session,
        [record],
        {record.id: latest} if latest else {},
        as_of=as_of,
        derived_approvals=set(approvals),
    )[record.id]


def assert_denied(value):
    assert value["export_permission"] == {
        "allowed": False,
        "reason_code": "DERIVED_EXPORT_NOT_ALLOWED",
    }


def test_valid_fixture_has_sanitized_input_and_maturity_refs_and_export_permission():
    value = project(projection_case())
    assert value["export_permission"] == {"allowed": True, "reason_code": None}
    assert [ref["role"] for ref in value["source_refs"]] == ["input", "maturity"]
    assert all(
        set(ref)
        == {
            "source_id",
            "evidence_hash",
            "reviewed_at",
            "covered_start",
            "covered_end",
            "evidence_refs",
            "role",
        }
        for ref in value["source_refs"]
    )


def test_real_export_stays_denied_without_explicit_derived_permission():
    value = project(projection_case(mode="real"))
    assert_denied(value)
    assert len(value["source_refs"]) == 2  # Denial must not erase readable provenance.


@pytest.mark.parametrize(
    "approvals,allowed", [([], False), (["a" * 64], False), (["a" * 64, "b" * 64], True)]
)
def test_real_permission_requires_every_input_and_selected_maturity_source(approvals, allowed):
    assert (
        project(projection_case(mode="real"), approvals=approvals)["export_permission"]["allowed"]
        is allowed
    )


def test_an_additional_unapproved_input_source_denies_export():
    case = projection_case(mode="real", with_maturity=False)
    case[4][1].source_evidence = source_metadata("other", "c" * 64)
    case[4][1].source_id = "other"
    assert_denied(project(case, approvals=["a" * 64]))


@pytest.mark.parametrize(
    "field,value",
    [
        ("evidence_hash", None),
        ("evidence_hash", "not-a-hash"),
        ("usage_verified", 1),
        ("identity_verified", "true"),
        ("reviewed_at", "2026-07-01T00:00:00"),
        ("reviewed_at", "2026-09-02T00:00:00+00:00"),
        ("covered_start", "2026-09-01"),
        ("covered_end", "2026-08-01"),
        ("evidence_refs", []),
        ("evidence_refs", [""]),
        ("evidence_refs", [3]),
        ("evidence_refs", "https://example.test/not-a-list"),
        ("source_id", "different"),
        ("normalization_version", "other/v1"),
        ("currency", "USD"),
        ("volume_unit", "lot"),
        ("price_basis", "adjusted"),
    ],
)
def test_malformed_source_evidence_fails_closed_even_for_fixture(field, value):
    case = projection_case()
    case[4][0].source_evidence[field] = value
    assert_denied(project(case))


@pytest.mark.parametrize("raw", [None, [], {}, {"evidence_hash": "a" * 64}])
def test_missing_or_nonobject_source_proof_is_not_an_export_permission(raw):
    case = projection_case()
    case[4][0].source_evidence = raw
    assert_denied(project(case))


@pytest.mark.parametrize(
    "field,value",
    [
        ("instrument_id", "TEST:OTHER"),
        ("data_mode", "real"),
        ("received_at", datetime(2026, 9, 2, tzinfo=UTC)),
        ("received_at", datetime(2026, 8, 30)),
    ],
)
def test_source_row_identity_mode_and_receipt_must_match_its_projection(field, value):
    case = projection_case()
    setattr(case[4][0], field, value)
    assert_denied(project(case))


@pytest.mark.parametrize("database", ["laicai", "laicai_testing", "personal_testdata", None])
def test_fixture_export_requires_a_separate_test_database_segment(database):
    case = projection_case()
    case[0].scalar.return_value = database
    assert_denied(project(case))


@pytest.mark.parametrize("count", [True, "2", 1, 3, None])
def test_missing_wrong_or_coerced_snapshot_count_cannot_bless_partial_provenance(count):
    case = projection_case()
    case[3].quality["sample_count"] = count
    assert_denied(project(case))


@pytest.mark.parametrize("positions", [[1, 2], [0, 0], [0, 2], [0, True], ["0", 1]])
def test_membership_must_have_strict_contiguous_positions(positions):
    case = projection_case()
    case[0].execute.return_value = [
        (case[3], position, bar) for position, bar in zip(positions, case[4], strict=True)
    ]
    assert_denied(project(case))


def test_empty_or_duplicate_membership_denies_export_without_invented_sources():
    case = projection_case()
    case[0].execute.return_value = []
    value = project(case)
    assert_denied(value)
    assert all(ref["role"] != "input" for ref in value["source_refs"])
    case = projection_case()
    case[4][1].id = case[4][0].id
    assert_denied(project(case))


@pytest.mark.parametrize("change", ["missing", "bad-proof", "wrong-identity", "future-receipt"])
def test_selected_maturity_proof_is_required_and_fail_closed(change):
    case = projection_case()
    if change == "missing":
        case[0].scalars.return_value = []
    elif change == "bad-proof":
        case[5].source_evidence = None
    elif change == "wrong-identity":
        case[5].instrument_id = "TEST:OTHER"
    else:
        case[5].received_at = AS_OF + timedelta(days=1)
    assert_denied(project(case))


@pytest.mark.parametrize(
    "change",
    [
        "prediction",
        "payload-prediction",
        "payload",
        "missing-id",
        "bad-id",
        "future-record",
        "naive-record",
    ],
)
def test_malformed_or_out_of_context_evaluation_cannot_authorize_export(change):
    case = projection_case()
    latest = case[2]
    if change == "prediction":
        latest.prediction_id = "f" * 64
    elif change == "payload-prediction":
        latest.payload["prediction_id"] = "f" * 64
    elif change == "payload":
        latest.payload = []
    elif change == "missing-id":
        latest.payload["end_price_evidence_id"] = None
    elif change == "bad-id":
        latest.payload["end_price_evidence_id"] = True
    elif change == "future-record":
        latest.recorded_at = AS_OF + timedelta(seconds=1)
    else:
        latest.recorded_at = AS_OF.replace(tzinfo=None)
    assert_denied(project(case))


def test_only_the_supplied_context_selected_revision_controls_maturity_provenance():
    case = projection_case(mode="real")
    old = project(case, approvals=["a" * 64, "b" * 64])
    assert old["export_permission"]["allowed"] is True
    revised = deepcopy(case[5])
    revised.id = "4" * 64
    revised.source_id = "revised-end"
    revised.source_evidence = source_metadata("revised-end", "c" * 64)
    case[0].scalars.return_value = [case[5], revised]
    case[2].payload["end_price_evidence_id"] = revised.id
    new = project(case, approvals=["a" * 64, "b" * 64])
    assert_denied(new)
    assert [ref["evidence_hash"] for ref in new["source_refs"]] == ["a" * 64, "c" * 64]
    assert [ref["evidence_hash"] for ref in old["source_refs"]] == ["a" * 64, "b" * 64]


def test_same_source_with_two_roles_and_distinct_review_metadata_remains_visible():
    case = projection_case()
    case[4][1].source_evidence["evidence_refs"] = ["a distinct TEST review"]
    case[5].source_id = case[4][0].source_id
    case[5].source_evidence = source_metadata()
    value = project(case)
    assert [ref["role"] for ref in value["source_refs"]] == ["input", "input", "maturity"]


def test_twenty_rows_share_bounded_batch_reads_and_do_not_write_or_load_each_bar():
    case = projection_case()
    records, evaluations = [], {}
    for index in range(20):
        record, latest = deepcopy(case[1]), deepcopy(case[2])
        record.id = f"{index:064x}"
        latest.prediction_id = record.id
        latest.payload["prediction_id"] = record.id
        records.append(record)
        evaluations[record.id] = latest
    values = projection.row_projections(
        case[0],
        records,
        evaluations,
        as_of=AS_OF,
        derived_approvals=set(),
    )
    assert len(values) == 20
    assert all(value["export_permission"]["allowed"] for value in values.values())
    case[0].execute.assert_called_once()
    case[0].scalars.assert_called_once()
    case[0].scalar.assert_called_once()
    assert case[0].execute.call_args.args[0].is_select
    assert case[0].scalars.call_args.args[0].is_select
    case[0].get.assert_not_called()
    case[0].add.assert_not_called()
    case[0].flush.assert_not_called()
    case[0].commit.assert_not_called()


@pytest.mark.parametrize(
    "target,disabled,mode,scope,state,reason",
    [
        (None, False, "fixture", "formal", "running", "PREDICTION_TARGET_REQUIRED"),
        ({"kind": "direction"}, True, "fixture", "formal", "running", "RESEARCH_DISABLED"),
        ({"kind": "direction"}, False, "real", "formal", "running", "REAL_PREDICTION_NOT_APPROVED"),
        ({"kind": "direction"}, False, "fixture", "formal", "paused", "STRATEGY_NOT_RUNNING"),
        ({"kind": "direction"}, False, "fixture", "formal", "stopped", "STRATEGY_NOT_RUNNING"),
        ({"kind": "direction"}, False, "fixture", "formal", "running", "SEALED_INPUT_NOT_CHECKED"),
        (
            {"kind": "direction"},
            False,
            "real",
            "backfill",
            "paused",
            "REAL_PREDICTION_NOT_APPROVED",
        ),
    ],
)
def test_issuance_reports_known_blockers_but_never_ready(
    monkeypatch,
    target,
    disabled,
    mode,
    scope,
    state,
    reason,
):
    monkeypatch.setattr(source_policy, "REAL_PREDICTION_APPROVALS", {})
    value = projection.issuance_dict(
        SimpleNamespace(config={"prediction_target": target}),
        SimpleNamespace(
            capabilities={"research": {"status": "disabled" if disabled else "active"}}
        ),
        SimpleNamespace(desired_state=state),
        mode=mode,
        scope=scope,
        checked_at=AS_OF,
    )
    assert value["reason_code"] == reason
    assert value["status"] == ("not_checked" if reason == "SEALED_INPUT_NOT_CHECKED" else "blocked")
    assert datetime.fromisoformat(value["checked_at"]) == AS_OF


def test_issuance_refreshes_mutable_metadata_and_uses_a_separate_current_clock(monkeypatch):
    session = MagicMock(spec=Session)
    session.get.side_effect = [
        SimpleNamespace(capabilities={}),
        SimpleNamespace(desired_state="running"),
    ]
    release = SimpleNamespace(
        id="release",
        config={
            "instrument_ids": ["TEST:READ"],
            "prediction_target": {"kind": "direction"},
        },
    )
    checked_at = AS_OF + timedelta(days=3)
    monkeypatch.setattr(projection, "utc_now", lambda: checked_at)
    result = projection.issuance_projection(session, release, mode="fixture", scope="formal")
    assert datetime.fromisoformat(result["checked_at"]) == checked_at
    assert result["status"] == "not_checked"
    assert all(call.kwargs == {"populate_existing": True} for call in session.get.call_args_list)
    session.add.assert_not_called()
    session.flush.assert_not_called()
