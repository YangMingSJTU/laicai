"""Immutable prediction diagnostics: pure/fake SQL only, never source or database I/O."""

import json
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta, timezone
from unittest.mock import Mock

import pytest
from sqlalchemy.dialects import postgresql
from test_prediction_engine import original_review_binding, reviewed_prediction
from test_prediction_engine import prediction as template_prediction

from laicai.platform import alerts
from laicai.platform import prediction_alerts as notices
from laicai.research.predictions import engine
from laicai.research.predictions.schemas import FrozenPrediction, PriceEvidence

NOW = datetime(2026, 10, 28, 8, tzinfo=UTC)
RELEASE = "20000000-0000-4000-8000-000000000001"
PRIVATE = "postgresql://private-user:private-password@private-host/private-db"


def prediction(*, scope="fixture", kind="formal", token="one", recorded_at=None):
    original = template_prediction() if scope == "fixture" else reviewed_prediction()
    instrument = "TEST:PREDICTION_ALERT" if scope == "fixture" else "XSHG:510300"
    resolved = original.resolved_target.model_copy(
        update={"venue": "TEST" if scope == "fixture" else "XSHG"}
    )
    config = {
        "name": PRIVATE,
        "instrument_ids": [instrument],
        "prediction_target": original.target.model_dump(mode="json"),
    }
    input_hash = engine.digest({"TEST input": token})
    identifier = engine.digest({"release_id": RELEASE, "kind": kind, "input_hash": input_hash})
    generated = original.generated_at if recorded_at is None else recorded_at - timedelta(seconds=1)
    frozen = FrozenPrediction.model_validate(
        {
            **original.model_dump(),
            "prediction_id": identifier,
            "release_id": RELEASE,
            "snapshot_id": "b" * 64,
            "instrument_id": instrument,
            "data_mode": scope,
            "kind": kind,
            "config_hash": engine.digest(config),
            "input_hash": input_hash,
            "resolved_target": resolved,
            "generated_at": generated,
            "recorded_at": recorded_at or original.recorded_at,
            "action_not_before": generated,
            "explanation": PRIVATE,
        }
    )
    return {
        "id": frozen.prediction_id,
        "sequence": 1,
        "release_id": RELEASE,
        "snapshot_id": frozen.snapshot_id,
        "calendar_id": "c" * 64,
        "instrument_id": instrument,
        "data_mode": scope,
        "kind": kind,
        "decision_date": resolved.start_date,
        "matures_at": frozen.valid_until,
        "generated_at": frozen.generated_at,
        "recorded_at": frozen.recorded_at,
        "input_hash": frozen.input_hash,
        "payload": frozen.model_dump(mode="json"),
        "original_release_id": RELEASE,
        "release_config": config,
        "release_config_hash": frozen.config_hash,
        "release_code_hash": frozen.strategy_code_hash,
        "release_published_at": original.resolved_target.calendar_as_of,
        "snapshot_identity": frozen.snapshot_id,
        "snapshot_instrument": instrument,
        "snapshot_calendar": "c" * 64,
        "snapshot_mode": scope,
        "snapshot_date": resolved.start_date,
        "snapshot_cutoff": resolved.cutoff,
        "snapshot_status": "valid",
        "snapshot_basis": "unadjusted",
        "snapshot_count": 25,
        "calendar_identity": "c" * 64,
        "calendar_mode": scope,
        "calendar_venue": resolved.venue,
        "calendar_timezone": resolved.timezone,
        "calendar_start": resolved.start_date - timedelta(days=1),
        "calendar_end": resolved.end_date + timedelta(days=1),
        "calendar_as_of": resolved.calendar_as_of,
        "calendar_verified": True,
        "canonical_calendar_id": frozen.calendar_id,
        "calendar_evidence_hash": resolved.calendar_evidence_hash,
        "identity_id": instrument,
        "identity_venue": resolved.venue,
        "identity_timezone": resolved.timezone,
        "original_observation_present": True,
    }


def evaluation(row, *, status="missing", previous=None, at=None, recorded_at=None, close="101"):
    frozen = FrozenPrediction.model_validate(row["payload"])
    version = previous["version"] + 1 if previous else 1
    at = at or frozen.valid_until + timedelta(hours=1)
    evidence = None
    if status in {"evaluated", "anomalous"}:
        evidence = PriceEvidence(
            evidence_id=engine.digest({"TEST price revision": version, "close": close}),
            instrument_id=frozen.instrument_id,
            trading_date=frozen.resolved_target.end_date,
            close_at=frozen.valid_until,
            completed_at=frozen.valid_until,
            available_at=frozen.valid_until + timedelta(minutes=15),
            recorded_at=frozen.valid_until + timedelta(minutes=30),
            close=close,
            source_hash="e" * 64,
            status="anomalous" if status == "anomalous" else "valid",
        )
    evidence_hash = engine.digest(
        {
            "prediction": frozen.prediction_id,
            "due": at >= frozen.valid_until,
            "evidence": evidence.model_dump(mode="json") if evidence else None,
            "evaluation_code": frozen.evaluation_code_hash,
            "schema_code": frozen.schema_code_hash,
        }
    )
    identifier = engine.digest({"prediction": frozen.prediction_id, "evidence": evidence_hash})
    reason = PRIVATE if previous else None
    payload = engine.evaluate_maturity(
        frozen,
        evidence,
        evaluated_at=at,
        evaluation_id=identifier,
        replaces_evaluation_id=previous["id"] if previous else None,
        revision_reason=reason,
    ).model_dump(mode="json")
    assert payload["status"] == status
    return {
        "id": identifier,
        "sequence": version * 10,
        "prediction_id": frozen.prediction_id,
        "version": version,
        "evaluated_at": at,
        "recorded_at": recorded_at or at,
        "status": payload["status"],
        "reason_code": payload["reason_code"],
        "evidence_hash": evidence_hash,
        "revises_id": previous["id"] if previous else None,
        "revision_reason": reason,
        "payload": payload,
    }


class Rows(list):
    def mappings(self):
        return self


class FakeSession:
    def __init__(self, predictions=(), revisions=(), *, database="laicai_test_prediction_alerts"):
        self.rows = (predictions, revisions)
        self.database = database
        self.connected = database
        self.statements, self.scalar_calls = [], []
        self.inside = False
        self.flush = Mock(side_effect=AssertionError("No flush"))
        self.commit = Mock(side_effect=AssertionError("No commit"))

    @property
    @contextmanager
    def no_autoflush(self):
        self.inside = True
        try:
            yield
        finally:
            self.inside = False

    def get_bind(self):
        from types import SimpleNamespace

        return SimpleNamespace(engine=SimpleNamespace(url=SimpleNamespace(database=self.database)))

    def scalar(self, statement):
        assert self.inside
        self.scalar_calls.append(str(statement))
        return self.connected

    def execute(self, statement):
        assert self.inside
        self.statements.append(statement)
        return Rows(self.rows[len(self.statements) - 1])


def project(row, revisions=(), *, checked_at=NOW, scope=None):
    return notices.load_prediction_alerts(
        FakeSession([row], revisions), scope=scope or row["data_mode"], checked_at=checked_at
    )


def rehash_payload(row):
    payload = row["payload"]
    payload["report_hash"] = engine.digest(
        {key: value for key, value in payload.items() if key != "report_hash"}
    )


@pytest.mark.parametrize("scope", ["fixture", "real"])
@pytest.mark.parametrize("kind", ["formal", "backfill"])
def test_persisted_missing_is_waiting_not_failed_scoring_or_financial_output(scope, kind):
    row = prediction(scope=scope, kind=kind)
    assessed = evaluation(row)
    item = project(row, [assessed])[0]
    assert item["kind"] == "prediction_maturity" and item["object_id"] == RELEASE
    assert item["state"] == "waiting" and item["severity"] == "info"
    assert item["reason_code"] == "PREDICTION_EVIDENCE_MISSING"
    assert item["source_status"] == "missing" and item["occurred_at"] == assessed["recorded_at"]
    assert all(
        item[field] is None
        for field in ("attempt", "recovery", "confirmation", "account_job", "comparison_job")
    )
    assert item["prediction"] == {
        "prediction_id": row["id"],
        "release_id": RELEASE,
        "prediction_kind": kind,
        "matures_at": row["matures_at"],
        "evaluation": {
            "evaluation_id": assessed["id"],
            "version": 1,
            "status": "missing",
            "evaluated_at": assessed["evaluated_at"],
            "recorded_at": assessed["recorded_at"],
        },
        "issue": {
            "evaluation_id": assessed["id"],
            "version": 1,
            "status": "missing",
            "recorded_at": assessed["recorded_at"],
        },
        "revision_recovery": None,
    }
    assert PRIVATE not in json.dumps(item, default=str)


@pytest.mark.parametrize("reason", sorted(notices.ANOMALOUS_REASONS))
def test_exact_persisted_anomaly_causes_are_static_active_errors(reason):
    row = prediction()
    assessed = evaluation(row, status="anomalous")
    assessed["reason_code"] = assessed["payload"]["reason_code"] = reason
    rehash_payload(assessed)
    item = project(row, [assessed])[0]
    assert item["state"] == "active" and item["severity"] == "error"
    assert item["reason_code"] == "PREDICTION_EVALUATION_ANOMALOUS"
    assert reason not in json.dumps(item, default=str)
    assert item["prediction"]["revision_recovery"] is None


def test_future_prediction_and_pending_are_not_faults():
    row = prediction()
    before_due = row["matures_at"] - timedelta(seconds=1)
    pending = evaluation(row, status="pending", at=before_due)
    assert project(row, checked_at=before_due) == []
    assert project(row, [pending], checked_at=before_due) == []


def test_due_without_evaluation_is_a_derived_wait_not_a_persisted_issue():
    row = prediction()
    item = project(row, checked_at=row["matures_at"])[0]
    assert item["reason_code"] == "PREDICTION_EVALUATION_PENDING"
    assert item["source_status"] == "awaiting_evaluation" and item["state"] == "waiting"
    assert item["occurred_at"] == row["matures_at"]
    assert all(
        item["prediction"][field] is None for field in ("evaluation", "issue", "revision_recovery")
    )
    assert "不是已持久化故障" in item["suggested_action"]


def test_old_pending_published_across_due_uses_actual_receipt_not_a_backdated_failure():
    row = prediction()
    pending = evaluation(
        row,
        status="pending",
        at=row["matures_at"] - timedelta(microseconds=1),
        recorded_at=row["matures_at"] + timedelta(minutes=1),
    )
    item = project(row, [pending])[0]
    assert item["occurred_at"] == pending["recorded_at"]
    assert item["prediction"]["evaluation"]["status"] == "pending"
    assert item["prediction"]["issue"] is item["prediction"]["revision_recovery"] is None


def test_late_backfill_awaits_from_its_actual_prediction_receipt():
    template = prediction()
    row = prediction(kind="backfill", recorded_at=template["matures_at"] + timedelta(hours=2))
    item = project(row)[0]
    assert item["occurred_at"] == row["recorded_at"] > row["matures_at"]
    assert item["prediction"]["prediction_kind"] == "backfill"


@pytest.mark.parametrize("issue_status", ["missing", "anomalous"])
def test_complete_equal_clock_chain_proves_revision_recovery_not_hit_or_task_attempt(issue_status):
    row = prediction()
    issue = evaluation(row, status=issue_status)
    later = evaluation(row, status="evaluated", previous=issue, close="99")
    assert later["payload"]["matched"] is False
    assert later["recorded_at"] == issue["recorded_at"]
    item = project(row, [later, issue])[0]
    assert item["state"] == "recovered" and item["source_status"] == "evaluated"
    assert item["occurred_at"] == issue["recorded_at"]
    assert item["prediction"]["revision_recovery"] == {
        "evaluation_id": later["id"],
        "version": 2,
        "recorded_at": later["recorded_at"],
    }
    assert item["prediction"]["issue"]["evaluation_id"] == issue["id"]
    assert item["recovery"] is item["attempt"] is None
    assert (
        "评估已补齐" in item["message"]
        if issue_status == "missing"
        else "异常已修订" in item["message"]
    )
    assert PRIVATE not in json.dumps(item, default=str)


def test_success_is_not_terminal_and_latest_bad_revision_controls_current_incident():
    row = prediction()
    first = evaluation(row, status="evaluated")
    bad = evaluation(row, status="anomalous", previous=first)
    final = evaluation(row, status="evaluated", previous=bad)
    assert project(row, [first]) == []
    active = project(row, [first, bad])[0]
    assert active["state"] == "active" and active["prediction"]["issue"]["version"] == 2
    fixed = project(row, [first, bad, final])[0]
    assert fixed["state"] == "recovered"
    assert fixed["prediction"]["revision_recovery"]["version"] == 3


@pytest.mark.parametrize(
    "change",
    [
        {"original_release_id": None},
        {"release_id": "bad"},
        {"id": "a"},
        {"sequence": True},
        {"release_config_hash": "a" * 64},
        {"release_code_hash": "a" * 64},
        {"release_published_at": NOW},
        {"snapshot_identity": None},
        {"snapshot_instrument": "TEST:OTHER"},
        {"snapshot_calendar": "a" * 64},
        {"snapshot_mode": "real"},
        {"snapshot_status": "invalid"},
        {"snapshot_basis": "adjusted"},
        {"snapshot_count": True},
        {"snapshot_count": 0},
        {"snapshot_date": NOW.date()},
        {"snapshot_cutoff": NOW},
        {"calendar_identity": None},
        {"calendar_mode": "real"},
        {"calendar_verified": False},
        {"calendar_venue": "XSHG"},
        {"calendar_timezone": "UTC"},
        {"canonical_calendar_id": "other"},
        {"calendar_evidence_hash": "f" * 64},
        {"calendar_start": NOW.date()},
        {"calendar_end": NOW.date() - timedelta(days=20)},
        {"calendar_as_of": NOW},
        {"identity_id": None},
        {"identity_venue": "OTHER"},
        {"identity_timezone": "UTC"},
        {"original_observation_present": False},
        {"generated_at": NOW},
        {"recorded_at": NOW},
        {"matures_at": NOW.replace(tzinfo=None)},
        {"data_mode": "real"},
        {"input_hash": "f" * 64},
    ],
)
def test_missing_or_wrong_original_metadata_never_becomes_a_trusted_partial_view(change):
    row = prediction()
    row.update(change)
    with pytest.raises(alerts.AlertsInvalid):
        project(row, scope="fixture")


@pytest.mark.parametrize("fault", ["missing", "real_null", "fixture_review"])
def test_prediction_alerts_reject_missing_or_wrong_use_review_without_legacy_fill(fault):
    row = prediction(scope="real" if fault == "real_null" else "fixture")
    if fault == "missing":
        row["payload"].pop("use_review")
    elif fault == "real_null":
        row["payload"]["use_review"] = None
    else:
        row["payload"]["use_review"] = original_review_binding()
    with pytest.raises(alerts.AlertsInvalid):
        project(row)
    if fault == "missing":
        assert "use_review" not in row["payload"]


def test_prediction_alert_scope_does_not_hide_one_old_contract_beside_current_fact():
    current, old = prediction(token="current"), prediction(token="old")
    old["sequence"] = 2
    old["payload"].pop("use_review")
    with pytest.raises(alerts.AlertsInvalid):
        notices.load_prediction_alerts(FakeSession([current, old]), scope="fixture", checked_at=NOW)
    assert "use_review" not in old["payload"]


@pytest.mark.parametrize(
    "field,value",
    [
        ("prediction_id", "f" * 64),
        ("release_id", "30000000-0000-4000-8000-000000000001"),
        ("snapshot_id", "f" * 64),
        ("instrument_id", "TEST:OTHER"),
        ("data_mode", "real"),
        ("kind", "backfill"),
        ("input_hash", "f" * 64),
        ("config_hash", "f" * 64),
        ("strategy_code_hash", "f" * 64),
        ("calendar_id", "wrong"),
    ],
)
def test_frozen_prediction_payload_must_match_original_columns_and_release(field, value):
    row = prediction()
    row["payload"][field] = value
    with pytest.raises(alerts.AlertsInvalid):
        project(row)


@pytest.mark.parametrize(
    "field,value",
    [
        ("id", "a" * 64),
        ("prediction_id", "a" * 64),
        ("version", 0),
        ("version", True),
        ("sequence", 0),
        ("status", "missing-but-good"),
        ("reason_code", PRIVATE),
        ("evidence_hash", "f" * 64),
        ("revises_id", "f" * 64),
        ("revision_reason", PRIVATE),
        ("evaluated_at", NOW),
        ("recorded_at", NOW + timedelta(microseconds=1)),
        ("recorded_at", NOW.replace(tzinfo=None)),
    ],
)
def test_evaluation_index_binding_and_clock_are_fail_closed(field, value):
    row = prediction()
    assessed = evaluation(row)
    assessed[field] = value
    with pytest.raises(alerts.AlertsInvalid):
        project(row, [assessed])


@pytest.mark.parametrize(
    "field,value",
    [
        ("prediction_hash", "f" * 64),
        ("evaluation_code_hash", "f" * 64),
        ("schema_code_hash", "f" * 64),
        ("report_hash", "f" * 64),
        ("start_close", "99"),
        ("start_close", 100.0),
        ("predicted_direction", "bearish"),
        ("end_close", "0"),
        ("end_close", "102"),
        ("price_return", "0.02"),
        ("price_return", "NaN"),
        ("actual_direction", "bearish"),
        ("matched", False),
        ("matched", 1),
        ("end_price_evidence_id", None),
        ("end_price_evidence_hash", None),
    ],
)
def test_scored_math_and_hashes_are_checked_even_without_an_incident(field, value):
    row = prediction()
    assessed = evaluation(row, status="evaluated")
    assessed["payload"][field] = value
    if field != "report_hash":
        rehash_payload(assessed)
    with pytest.raises(alerts.AlertsInvalid):
        project(row, [assessed])


@pytest.mark.parametrize(
    "status,reason",
    [
        ("missing", None),
        ("missing", "TARGET_NOT_MATURED"),
        ("missing", PRIVATE),
        ("anomalous", "END_PRICE_MISSING"),
        ("anomalous", PRIVATE),
        ("evaluated", "END_PRICE_MISSING"),
        ("pending", None),
    ],
)
def test_status_reason_cannot_be_coerced_into_a_valid_diagnostic(status, reason):
    row = prediction()
    at = row["matures_at"] - timedelta(seconds=1) if status == "pending" else None
    assessed = evaluation(row, status=status, at=at)
    assessed["reason_code"] = assessed["payload"]["reason_code"] = reason
    rehash_payload(assessed)
    with pytest.raises(alerts.AlertsInvalid):
        project(row, [assessed])


@pytest.mark.parametrize(
    "field,value",
    [
        ("end_close", "100"),
        ("price_return", "0"),
        ("matched", False),
        ("actual_direction", "neutral"),
    ],
)
@pytest.mark.parametrize("status", ["missing", "anomalous", "pending"])
def test_unscored_states_cannot_retain_prices_returns_or_hit_values(field, value, status):
    row = prediction()
    at = row["matures_at"] - timedelta(seconds=1) if status == "pending" else None
    assessed = evaluation(row, status=status, at=at)
    assessed["payload"][field] = value
    rehash_payload(assessed)
    with pytest.raises(alerts.AlertsInvalid):
        project(row, [assessed])


@pytest.mark.parametrize(
    "change",
    [
        "missing_first",
        "duplicate",
        "skip",
        "branch",
        "sequence",
        "reverse_clock",
        "blank_reason",
        "wrong_payload_parent",
        "old_corrupt",
    ],
)
def test_whole_chain_not_only_latest_is_required_for_revision_recovery(change):
    row = prediction()
    first = evaluation(row)
    later = evaluation(row, status="evaluated", previous=first)
    revisions = [first, later]
    if change == "missing_first":
        revisions = [later]
    elif change == "duplicate":
        revisions = [first, first, later]
    elif change == "skip":
        later["version"] = 3
    elif change == "branch":
        later["revises_id"] = "f" * 64
    elif change == "sequence":
        later["sequence"] = first["sequence"]
    elif change == "reverse_clock":
        later["recorded_at"] -= timedelta(microseconds=1)
    elif change == "blank_reason":
        later["revision_reason"] = later["payload"]["revision_reason"] = " "
        rehash_payload(later)
    elif change == "wrong_payload_parent":
        later["payload"]["replaces_evaluation_id"] = "f" * 64
        rehash_payload(later)
    else:
        first["payload"]["report_hash"] = "f" * 64
    with pytest.raises(alerts.AlertsInvalid):
        project(row, revisions)


def test_two_scoped_batches_are_readonly_without_raw_bar_prices_instance_or_provider_state():
    for scope in ("fixture", "real"):
        row = prediction(scope=scope)
        session = FakeSession([row], [evaluation(row)])
        result = notices.load_prediction_alerts(session, scope=scope, checked_at=NOW)
        assert len(result) == 1 and len(session.statements) == 2
        assert len(session.scalar_calls) == (1 if scope == "fixture" else 0)
        for statement in session.statements:
            compiled = statement.compile(dialect=postgresql.dialect())
            sql = str(compiled).lower()
            assert sql.startswith("select ") and "predictions.data_mode =" in sql
            assert compiled.params["data_mode_1"] == scope
            assert all(
                term not in sql
                for term in (
                    "for update",
                    "for share",
                    "bar_revisions",
                    "strategy_instances",
                    "lease_until",
                    "token",
                )
            )
        sql = str(session.statements[0].compile(dialect=postgresql.dialect())).lower()
        assert (
            "left outer join strategy_releases" in sql and "exists (select observations.id" in sql
        )
        session.flush.assert_not_called()
        session.commit.assert_not_called()


@pytest.mark.parametrize(
    "configured,connected",
    [
        ("laicai_preview", "laicai_preview"),
        ("laicai_testing", "laicai_testing"),
        ("laicai_test_predictions", "laicai_preview"),
        (None, None),
    ],
)
def test_fixture_actual_database_guard_runs_before_prediction_reads(
    configured, connected, monkeypatch
):
    monkeypatch.setenv("LAICAI_E2E_DATABASE_ISOLATED", "1")
    session = FakeSession(database=configured)
    session.connected = connected
    with pytest.raises(notices.PredictionScopeRejected) as caught:
        notices.load_prediction_alerts(session, scope="fixture", checked_at=NOW)
    assert str(caught.value) == "ALERTS_FIXTURE_ISOLATION_REQUIRED"
    assert not session.statements


@pytest.mark.parametrize(
    "scope,clock",
    [
        ("REAL", NOW),
        ("fixture", NOW.replace(tzinfo=None)),
        ("real", NOW.astimezone(timezone(timedelta(hours=8)))),
    ],
)
def test_bad_request_clock_or_scope_is_rejected_before_reads(scope, clock):
    session = FakeSession()
    with pytest.raises(alerts.AlertsInvalid):
        notices.load_prediction_alerts(session, scope=scope, checked_at=clock)
    assert not session.statements and not session.scalar_calls


def test_duplicate_predictions_or_orphan_evaluations_do_not_hide_or_inflate_notices():
    row = prediction()
    for predictions, revisions in (([row, row], []), ([], [evaluation(row)])):
        with pytest.raises(alerts.AlertsInvalid):
            notices.load_prediction_alerts(
                FakeSession(predictions, revisions), scope="fixture", checked_at=NOW
            )


def test_offset_row_clocks_are_normalized_and_no_private_revision_reason_escapes():
    row = prediction()
    first = evaluation(row)
    latest = evaluation(row, status="evaluated", previous=first)
    zone = timezone(timedelta(hours=8))
    for entry in (first, latest):
        for field in ("evaluated_at", "recorded_at"):
            entry[field] = entry[field].astimezone(zone)
    item = project(row, [first, latest])[0]
    assert item["occurred_at"].tzinfo is UTC
    assert item["prediction"]["evaluation"]["recorded_at"].tzinfo is UTC
    assert PRIVATE not in json.dumps(item, default=str)


def test_original_config_target_cannot_be_switched_under_its_matching_hash():
    row = prediction()
    row["release_config"]["prediction_target"]["horizon_sessions"] = 3
    row["release_config_hash"] = engine.digest(row["release_config"])
    row["payload"]["config_hash"] = row["release_config_hash"]
    with pytest.raises(alerts.AlertsInvalid):
        project(row)


def test_full_result_is_small_public_metadata_not_forecast_values_or_source_requests():
    row = prediction()
    item = project(row, [evaluation(row)])[0]
    encoded = json.dumps(item, default=str)
    assert all(
        key not in encoded
        for key in (
            "start_close",
            "end_close",
            "target_weight",
            "matched",
            "price_return",
            "source_evidence",
            "revision_reason",
            "explanation",
        )
    )
    assert set(item["prediction"]) == {
        "prediction_id",
        "release_id",
        "prediction_kind",
        "matures_at",
        "evaluation",
        "issue",
        "revision_recovery",
    }


@pytest.mark.parametrize(
    "close,actual",
    [
        ("101", "bullish"),
        ("100.99999999", "neutral"),
        ("99", "bearish"),
        ("99.00000001", "neutral"),
    ],
)
def test_score_thresholds_and_low_ambient_precision_match_the_original_decimal_contract(
    close, actual
):
    from decimal import localcontext

    row = prediction()
    issue = evaluation(row)
    fixed = evaluation(row, status="evaluated", previous=issue, close=close)
    assert fixed["payload"]["actual_direction"] == actual
    with localcontext() as ambient:
        ambient.prec = 3
        item = project(row, [issue, fixed])[0]
    assert item["state"] == "recovered"
    assert item["prediction"]["revision_recovery"]["version"] == 2


@pytest.mark.parametrize("status", ["missing", "anomalous", "evaluated"])
def test_mature_status_cannot_be_self_rehashed_before_the_original_due(status):
    row = prediction()
    assessed = evaluation(row, status=status)
    early = row["matures_at"] - timedelta(microseconds=1)
    assessed["evaluated_at"] = early
    assessed["payload"]["evaluated_at"] = early.isoformat()
    rehash_payload(assessed)
    with pytest.raises(alerts.AlertsInvalid):
        project(row, [assessed])


def test_later_revision_clock_cannot_precede_previous_actual_publication():
    row = prediction()
    first = evaluation(row, recorded_at=row["matures_at"] + timedelta(hours=1, minutes=1))
    later = evaluation(row, status="evaluated", previous=first)
    # Each individual row remains coherent, but the later evaluation was begun
    # before its claimed parent's publication and cannot prove ordered recovery.
    with pytest.raises(alerts.AlertsInvalid):
        project(row, [first, later])


def test_all_predictions_are_sorted_by_actual_issue_receipt_and_stable_notice_id():
    first, second = prediction(token="first"), prediction(token="second")
    revisions = [evaluation(first), evaluation(second)]
    session = FakeSession([first, second], list(reversed(revisions)))
    result = notices.load_prediction_alerts(session, scope="fixture", checked_at=NOW)
    assert [item["id"] for item in result] == sorted((item["id"] for item in result), reverse=True)
    assert len({item["prediction"]["prediction_id"] for item in result}) == 2


def test_absent_evaluations_and_all_future_predictions_do_not_invent_failure_history():
    row = prediction()
    assert notices.load_prediction_alerts(FakeSession(), scope="real", checked_at=NOW) == []
    assert project(row, checked_at=row["matures_at"] - timedelta(microseconds=1)) == []
