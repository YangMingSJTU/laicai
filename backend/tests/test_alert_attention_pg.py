"""Owned TEST DB: current attention never rewrites original diagnostics/history.

Only the reviewed helper migrates/drops its marked random DB. The retained 0028
source is fingerprinted, never seeded/upgraded. No API/Worker process is launched.
"""

import os
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import pytest
from accept_account_matrix import fingerprint
from fastapi.testclient import TestClient
from process_database_support import isolated_process_database
from resume_account_fixtures import key, seed
from sqlalchemy import event, select, text
from sqlalchemy.orm import Session
from test_decision_window_alerts_nonempty_pg import FLAGS as DECISION_FLAGS
from test_decision_window_alerts_nonempty_pg import _seed_history, _source_settings
from test_extended_alerts_nonempty_pg import _actual_identity, _no_private_fields
from test_incident_valuation_pg import _append, _read
from test_resume_accounts_postgres import dispatch, resume, window

from laicai import main
from laicai.execution import accounts, decision_jobs, resume_gate, signals
from laicai.execution.models import SimulationAccount, SimulationDecisionWindow
from laicai.platform import alert_routes, incident_collection
from laicai.platform.alert_schemas import AlertPage
from laicai.platform.database import create_database_engine
from laicai.platform.health import database_health
from laicai.platform.incident_schemas import Finding
from laicai.research.strategies import registry

FLAGS = (*DECISION_FLAGS, "LAICAI_ALERT_ATTENTION_ACCEPTANCE")
PATH = "/api/v1/system/alerts"
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in FLAGS),
        reason="Explicit current-attention acceptance and isolation flags required",
    ),
]


@contextmanager
def _readonly(engine):
    queries = []

    def guard(connection, _cursor, statement, _parameters, *_args):
        normalized = " ".join(statement.upper().split())
        assert (
            normalized.startswith(("SELECT ", "SHOW ")) or normalized == "SET TRANSACTION READ ONLY"
        )
        assert not any(
            marker in normalized
            for marker in ("FOR UPDATE", "FOR SHARE", "PG_ADVISORY", "SKIP LOCKED")
        )
        if normalized.startswith("SELECT ") and any(
            marker in normalized
            for marker in (
                " FROM SIMULATION_",
                " JOIN SIMULATION_",
                " FROM DECISION_WINDOWS",
                " FROM RESEARCH_RUNS",
                " FROM RESEARCH_ATTEMPTS",
                " FROM STRATEGY_",
                " FROM ACCOUNT_",
                " FROM CONFIRMATION_",
                " FROM PREDICTION",
            )
        ):
            assert connection.get_isolation_level() == "REPEATABLE READ"
            assert connection.exec_driver_sql("SHOW transaction_read_only").scalar_one() == "on"
        queries.append(normalized)

    event.listen(engine, "before_cursor_execute", guard)
    try:
        yield queries
    finally:
        event.remove(engine, "before_cursor_execute", guard)


def _get(client, engine, *, status="all", limit=20, cursor=None, expected=200):
    before = fingerprint(engine)
    params = {"scope": "fixture", "status": status, "limit": limit}
    if cursor is not None:
        params["cursor"] = cursor
    with _readonly(engine) as queries:
        response = client.get(PATH, params=params)
    assert response.status_code == expected
    assert response.headers["cache-control"] == "no-store"
    assert fingerprint(engine) == before
    assert engine.url.database not in response.text
    if expected != 200:
        assert response.json()["detail"]["code"] == "ALERTS_CONTEXT_CHANGED"
        return None
    body = response.json()
    AlertPage.model_validate(body)
    _no_private_fields(body)
    assert any("SIMULATION_ACCOUNTS" in statement for statement in queries)
    assert any("DECISION_WINDOWS" in statement for statement in queries)
    assert any("SIMULATION_FACTS" in statement for statement in queries)
    assert [item["alert_id"] for item in body["attention"]["items"]] == [
        item["id"] for item in body["items"]
    ]
    return body


def _normal_successor_history(session, monkeypatch, *, close):
    """A repeated normal advance can mark an old gap after a child already exists."""
    item = seed(session, monkeypatch, decision_close=close, extra_sessions=1)
    resume(session, item)
    original = window(session, item)
    item.clock.now = original.window_end
    dispatch(session, item, original)
    assert original.status == "missed" and original.successor_reason_code is None
    following = session.scalar(
        select(SimulationDecisionWindow).where(
            SimulationDecisionWindow.account_id == item.account_id,
            SimulationDecisionWindow.id != original.id,
        )
    )
    assert following is not None and following.status == "waiting"
    item.clock.now = following.decision_close + timedelta(seconds=1)
    row = session.get(SimulationAccount, item.account_id)
    result = decision_jobs.advance(session, original, row=row, now=item.clock.now)
    assert result is None and original.successor_reason_code == "NEXT_COVERAGE_MISSING"
    assert following.status == "waiting" and item.clock.now < following.window_end
    return item, original.id, following.id


def _acceptance(monkeypatch, progress):
    settings = _source_settings()
    source = create_database_engine(settings)
    original_source = None
    try:
        _actual_identity(source)
        original_source = fingerprint(source)
        with isolated_process_database(settings) as lease:
            engine = create_database_engine(lease.settings)
            try:
                assert database_health(engine).status == "ready"
                progress["stage"] = "normal-account-control-and-window-history"
                with Session(engine, expire_on_commit=False) as session, session.begin():
                    expected, now = _seed_history(session, monkeypatch, progress)
                    close = now - timedelta(days=1, hours=1, seconds=1)
                    with monkeypatch.context() as patch:
                        item, original_id, successor_id = _normal_successor_history(
                            session, patch, close=close
                        )
                    now = max(now, item.clock.now) + timedelta(seconds=1)
                clock = [now]

                class Clock(datetime):
                    @classmethod
                    def now(cls, tz=None):
                        return clock[0].astimezone(tz or UTC)

                def forbidden(*_args, **_kwargs):
                    raise AssertionError("ATTENTION_GET_CALLED_BUSINESS_PRODUCER")

                progress["stage"] = "actual-readonly-current-and-historical-api"
                with monkeypatch.context() as patch:
                    patch.setattr(main, "create_database_engine", lambda _settings: engine)
                    patch.setattr(alert_routes, "datetime", Clock)
                    for module, name in (
                        (accounts, "submit_scheduled"),
                        (accounts, "resume_account"),
                        (decision_jobs, "scan"),
                        (decision_jobs, "dispatch"),
                        (resume_gate, "evaluate_submission"),
                        (signals, "build_registered_decision"),
                        (registry, "evaluate_snapshot"),
                    ):
                        patch.setattr(module, name, forbidden)
                    with TestClient(
                        main.create_app(
                            lease.settings.model_copy(update={"incident_monitor_enabled": False})
                        )
                    ) as client:
                        all_items = _get(client, engine)
                        by_window = {
                            raw["decision_window"]["window_id"]: raw for raw in all_items["items"]
                        }
                        by_attention = {
                            value["alert_id"]: value for value in all_items["attention"]["items"]
                        }
                        old = by_window[original_id]
                        old_attention = by_attention[old["id"]]
                        assert old["source_status"] == "missed" and old["state"] == "active"
                        assert old["decision_window"]["successor_missing"]
                        assert old_attention["state"] is None and old_attention["historical_missed"]
                        assert old_attention["reason_code"] == "SUCCESSOR_REGISTERED"
                        assert old_attention["evidence"]["successor"]["window_id"] == successor_id
                        assert (
                            successor_id not in by_window
                        )  # Healthy registration omitted from raw alerts.
                        assert all_items["counts"] == {
                            "active": 4,
                            "waiting": 1,
                            "recovered": 0,
                            "closed": 0,
                        }
                        assert all_items["attention"]["counts"] == {
                            "active": 2,
                            "waiting": 1,
                            "historical_missed": 2,
                        }
                        current = _get(client, engine, status="active")
                        assert current["filtered_count"] == 3
                        assert old["id"] not in {raw["id"] for raw in current["items"]}
                        assert by_window[expected["missed"]["window_id"]]["id"] not in {
                            raw["id"] for raw in current["items"]
                        }
                        first = _get(client, engine, limit=1)
                        assert first["next_cursor"] is not None
                        _get(client, engine, limit=1, cursor=first["next_cursor"])

                        progress["stage"] = "old-incident-snapshot-and-collector-preserved"
                        finding = Finding.model_validate(
                            {
                                "binding": {
                                    "source_scope": "fixture",
                                    "source_type": "task",
                                    "source_key": "decision_window",
                                    "source_id": old["id"],
                                    "instrument_id": old["instrument_id"],
                                },
                                "state": "open",
                                "source_occurred_at": old["occurred_at"],
                                "snapshot": {"task": old, "scan": None, "monitor": None},
                            }
                        )
                        saved = _append(engine, finding, now)
                        watermark, frozen = _read(engine, now)
                        assert saved is not None and len(frozen) == 1
                        before = fingerprint(engine)
                        with engine.connect().execution_options(
                            isolation_level="REPEATABLE READ"
                        ) as connection:
                            with (
                                connection.begin(),
                                Session(connection, autoflush=False) as session,
                            ):
                                connection.execute(text("SET TRANSACTION READ ONLY"))
                                with _readonly(engine):
                                    tasks, scans, references = incident_collection.collect_sources(
                                        session,
                                        scope="fixture",
                                        checked_at=now,
                                        settings=lease.settings,
                                    )
                        assert fingerprint(engine) == before
                        collected = incident_collection.source_findings(
                            tasks, scans, scope="fixture", record_fingerprints=references
                        )
                        unchanged = next(
                            value for value in collected if value.binding.source_id == old["id"]
                        )
                        assert (
                            unchanged.state == "open"
                            and unchanged.snapshot.task == finding.snapshot.task
                        )

                progress["stage"] = "normal-control-change-does-not-rewrite-source-alert"
                clock[0] += timedelta(seconds=1)
                with monkeypatch.context() as patch:
                    patch.setattr(accounts, "utc_now", lambda: clock[0])
                    with Session(engine) as session, session.begin():
                        row = session.get(SimulationAccount, item.account_id)
                        accounts.set_state(
                            session,
                            item.account_id,
                            state="paused",
                            expected_revision=row.revision,
                            key=key(),
                            test_scope=True,
                        )

                progress["stage"] = "actual-context-cursor-change-with-identical-raw-items"
                with monkeypatch.context() as patch:
                    patch.setattr(main, "create_database_engine", lambda _settings: engine)
                    patch.setattr(alert_routes, "datetime", Clock)
                    with TestClient(
                        main.create_app(
                            lease.settings.model_copy(update={"incident_monitor_enabled": False})
                        )
                    ) as client:
                        _get(client, engine, limit=1, cursor=first["next_cursor"], expected=409)
                        paused = _get(client, engine)
                        assert (
                            paused["items"] == all_items["items"]
                            and paused["counts"] == all_items["counts"]
                        )
                        changed = next(
                            value
                            for value in paused["attention"]["items"]
                            if value["alert_id"] == old["id"]
                        )
                        assert (
                            changed["reason_code"] == "ACCOUNT_INACTIVE"
                            and changed["state"] is None
                        )
                        assert (
                            changed["evidence"]["account_revision"]
                            > old_attention["evidence"]["account_revision"]
                        )
                        assert (
                            changed["evidence"]["context_fingerprint"]
                            != old_attention["evidence"]["context_fingerprint"]
                        )
                        assert paused["attention"]["counts"] == all_items["attention"]["counts"]
                progress["stage"] = "immutable-platform-snapshot-still-pinned"
                after_watermark, after_rows = _read(engine, clock[0], watermark=watermark)
                assert after_watermark == watermark and after_rows == frozen
                latest_watermark, latest_rows = _read(engine, clock[0])
                assert latest_watermark == watermark and latest_rows == frozen
            finally:
                engine.dispose()
    finally:
        try:
            if original_source is not None:
                previous = progress["stage"]
                progress["stage"] = "retained-source-preservation"
                assert fingerprint(source) == original_source
                progress["stage"] = previous
        finally:
            source.dispose()


def test_current_attention_uses_registered_continuation_and_control_without_mutating_history(
    monkeypatch,
):
    progress = {"stage": "source-isolation-guard"}
    failed = None
    try:
        _acceptance(monkeypatch, progress)
    except Exception:
        failed = progress["stage"]
    if failed is not None:
        pytest.fail("ALERT_ATTENTION_ACCEPTANCE_FAILED: " + failed, pytrace=False)
