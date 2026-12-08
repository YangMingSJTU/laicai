"""Detached metadata admission, never live sources, database or task execution."""

from copy import deepcopy

import pytest

from laicai.platform import alerts
from laicai.platform import financial_alert_subjects as gate


class Rows(list):
    def mappings(self):
        return self


class Session:
    def __init__(self, rows):
        self.rows, self.queries = rows, []

    def execute(self, statement):
        self.queries.append(statement)
        return Rows(deepcopy(self.rows))


def catalog(mode="real"):
    return {
        "id": "XTEST:ALERTS" if mode == "real" else "TEST:ALERTS",
        "venue": "XTEST" if mode == "real" else "TEST",
        "currency": "CNY",
        "verification_status": "verified" if mode == "real" else "fixture",
    }


@pytest.mark.parametrize("scope", ["fixture", "real"])
def test_many_candidate_notices_share_one_readonly_identity_batch(scope):
    row = catalog(scope)
    session = Session([row])
    gate.require_catalog(session, scope, [(row["id"], "CNY")] * 200)
    assert len(session.queries) == 1
    statement = session.queries[0]
    assert set(statement.selected_columns.keys()) == {
        "id",
        "venue",
        "currency",
        "verification_status",
    }
    assert statement.compile().params["id_1"] == [row["id"]]
    assert statement._limit_clause.value == gate.MAX_SUBJECTS + 1
    sql = str(statement).lower()
    assert "from instruments" in sql
    assert not any(
        value in sql
        for value in (
            "for update",
            "for share",
            "capabilities",
            "binding",
            "evidence",
            "readiness",
            "update ",
            "insert ",
        )
    )
    assert session.rows == [row]


@pytest.mark.parametrize(
    "change", ["missing", "duplicate", "unknown", "venue", "currency", "status", "extra"]
)
@pytest.mark.parametrize("scope", ["fixture", "real"])
def test_bad_catalog_identity_cannot_become_a_visible_financial_notice(scope, change):
    row = catalog(scope)
    expected = [(row["id"], "CNY")]
    values = [row]
    if change == "missing":
        values = []
    elif change == "duplicate":
        values = [row, deepcopy(row)]
    elif change == "unknown":
        row["id"] += "OTHER"
    elif change == "extra":
        row["approved"] = True
    else:
        row[{"status": "verification_status"}.get(change, change)] = "unverified"
    with pytest.raises(alerts.AlertsInvalid):
        gate.require_catalog(Session(values), scope, expected)


@pytest.mark.parametrize("scope", ["fixture", "real"])
def test_cross_mode_or_conflicting_currency_rejects_before_reading_catalog(scope):
    row = catalog("real" if scope == "fixture" else "fixture")
    session = Session([row])
    with pytest.raises(alerts.AlertsInvalid):
        gate.require_catalog(session, scope, [(row["id"], "CNY")])
    assert session.queries == []
    row = catalog(scope)
    with pytest.raises(alerts.AlertsInvalid):
        gate.require_catalog(session, scope, [(row["id"], "CNY"), (row["id"], "USD")])
    assert session.queries == []


def test_explicit_bound_rejects_excess_without_truncating_or_querying(monkeypatch):
    monkeypatch.setattr(gate, "MAX_SUBJECTS", 2)
    session = Session([])
    with pytest.raises(alerts.AlertsInvalid):
        gate.require_catalog(session, "real", [(f"XTEST:{index}", "CNY") for index in range(3)])
    assert session.queries == []


def test_no_candidates_needs_no_catalog_and_installs_no_provider_or_permission():
    session = Session([])
    gate.require_catalog(session, "real", [])
    assert session.queries == []


def notices_case(family, scope):
    from test_account_job_alerts import NOW, job
    from test_account_job_alerts import FakeSession as JobsSession
    from test_comparison_alerts import FakeSession as PairSession
    from test_comparison_alerts import row
    from test_confirmation_alerts import FakeSession as ConfirmationSession
    from test_confirmation_alerts import attempt, context, run
    from test_decision_window_alerts import FakeSession as DecisionSession
    from test_decision_window_alerts import window

    from laicai.platform import (
        account_job_alerts,
        comparison_alerts,
        confirmation_alerts,
        decision_window_alerts,
    )

    if family == "jobs":
        return (
            JobsSession(corporate=[job(scope=scope)]),
            account_job_alerts.load_account_job_alerts,
            NOW,
        )
    if family == "decision":
        return (
            DecisionSession([window(scope=scope)]),
            decision_window_alerts.load_decision_window_alerts,
            NOW,
        )
    if family == "confirmation":
        return (
            ConfirmationSession(
                runs=[run(**context(scope=scope))], history=[attempt(**context(scope=scope))]
            ),
            confirmation_alerts.load_confirmation_alerts,
            NOW,
        )
    return PairSession([row(scope=scope)]), comparison_alerts.load_comparison_alerts, NOW


@pytest.mark.parametrize("family", ["jobs", "decision", "comparison", "confirmation"])
@pytest.mark.parametrize("scope", ["fixture", "real"])
@pytest.mark.parametrize("change", ["missing", "currency", "verification_status", "venue"])
def test_normal_notice_readers_reject_actual_catalog_mismatch_in_either_mode(family, scope, change):
    from laicai.market.models import Instrument

    session, load, now = notices_case(family, scope)
    original = session.execute

    def changed(statement):
        values = original(statement)
        if statement.column_descriptions[0]["entity"] is Instrument:
            if change == "missing":
                return Rows([])
            values[0][change] = "unverified"
        return values

    session.execute = changed
    with pytest.raises(alerts.AlertsInvalid):
        load(session, scope=scope, checked_at=now)
    session.flush.assert_not_called()
    session.commit.assert_not_called()


@pytest.mark.parametrize("family", ["jobs", "decision", "comparison", "confirmation"])
@pytest.mark.parametrize("scope", ["fixture", "real"])
def test_actual_target_mismatch_precedes_any_financial_or_catalog_query(family, scope):
    session, load, now = notices_case(family, scope)
    session.connected = "another_database"
    with pytest.raises(ValueError):
        load(session, scope=scope, checked_at=now)
    assert session.statements == []
    assert session.scalar_calls == ["SELECT current_database()"]
