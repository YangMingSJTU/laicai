"""Opt-in sealed-report recovery in a new normally migrated owned TEST database.

The retained source receives fingerprints only. Synthetic business fixtures use
the unchanged financial services; observation and ACK write platform rows only.
No API/Worker process, provider network call or history-trigger bypass is used.
"""

import os
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from accept_account_matrix import fingerprint
from corporate_fixtures import drain, install
from fastapi.testclient import TestClient
from process_database_support import isolated_process_database
from sqlalchemy import event, select, text
from sqlalchemy.orm import Session
from test_extended_alerts_nonempty_pg import _actual_identity
from test_incidents_http_pg import ORIGIN, PATH, _business_preserved, _sql_phase
from test_incidents_pg import FLAGS as INCIDENT_FLAGS
from test_incidents_pg import _source_settings
from valuation_fixtures import change_input, seed

from laicai import main
from laicai.execution import (
    accounts,
    corporate_jobs,
    corporate_service,
    readiness,
    valuation_jobs,
    valuation_service,
    valuation_sources,
)
from laicai.execution.valuation_models import SimulationValuationReport
from laicai.platform import account_job_alerts, incident_routes, incident_timeline_routes
from laicai.platform import incident_store as store
from laicai.platform.database import create_database_engine
from laicai.platform.health import database_health
from laicai.platform.incident_schemas import (
    AcknowledgeCommand,
    Finding,
    IncidentPage,
    ValuationSnapshot,
)
from laicai.platform.incident_timeline_schemas import TimelinePage
from laicai.platform.valuation_incident_sources import collect_valuation_candidates

FLAGS = (*INCIDENT_FLAGS, "LAICAI_VALUATION_INCIDENT_ACCEPTANCE")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in FLAGS),
        reason="Explicit valuation incident acceptance and isolation flags required",
    ),
]


def _read(engine, now, *, watermark=None):
    with engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
        with connection.begin(), Session(connection, autoflush=False) as session:
            connection.execute(text("SET TRANSACTION READ ONLY"))
            return store.read_rows(session, scope="fixture", checked_at=now, watermark=watermark)


def _candidates(engine, now, *, expected=None):
    before = fingerprint(engine)
    queries = []

    def guard(connection, _cursor, statement, _parameters, *_args):
        normalized = " ".join(statement.upper().split())
        assert normalized.startswith(("SELECT ", "SHOW "))
        assert not any(
            marker in normalized for marker in ("FOR UPDATE", "FOR SHARE", "PG_ADVISORY")
        )
        assert connection.get_isolation_level() == "REPEATABLE READ"
        queries.append(normalized)

    with engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
        with connection.begin(), Session(connection, autoflush=False) as session:
            connection.execute(text("SET TRANSACTION READ ONLY"))
            _, targets = store.read_rows(session, scope="fixture", checked_at=now)
            event.listen(engine, "before_cursor_execute", guard)
            try:
                values = collect_valuation_candidates(
                    session, scope="fixture", checked_at=now, targets=targets
                )
            finally:
                event.remove(engine, "before_cursor_execute", guard)
    assert queries
    assert fingerprint(engine) == before
    if expected is not None:
        assert [value.state for value in values] == expected
    return values


def _append(engine, value, now):
    before = fingerprint(engine)
    with Session(engine, expire_on_commit=False) as session, session.begin():
        saved = store.append_finding(session, value, detected_at=now, recorded_at=now)
    _business_preserved(before, fingerprint(engine))
    return saved


def _exercise_recovery(monkeypatch, progress):
    if any(os.environ.get(flag) != "1" for flag in FLAGS):
        raise RuntimeError("VALUATION_INCIDENT_EXPLICIT_ISOLATION_REQUIRED")
    source = _source_settings()
    source_engine = create_database_engine(source)
    original = None
    try:
        _actual_identity(source_engine)
        original = fingerprint(source_engine)
        with isolated_process_database(source) as lease:
            engine = create_database_engine(lease.settings)
            try:
                assert database_health(engine).status == "ready"
                with Session(engine, expire_on_commit=False) as session, session.begin():
                    progress["stage"] = "normal-financial-fixtures"
                    item = seed(session, monkeypatch)
                    complete = valuation_service.refresh(session, item.account_id, test_scope=True)
                    assert complete["status"] == "complete" and complete["created"] is True
                    original_registry = valuation_sources.TRUSTED_REGISTRY
                    # A real normal-service financial tail after as_of truncates
                    # the report prefix. Nonfinancial pause facts would not.
                    item.clock.now += timedelta(seconds=1)
                    as_of = item.valuation_input.as_of
                    item.actions = (
                        readiness.SplitEvent(
                            "valuation-incident-tail",
                            item.instrument_id,
                            "CNY",
                            as_of + timedelta(minutes=20),
                            as_of - timedelta(hours=1),
                            Decimal("2"),
                        ),
                    )
                    monkeypatch.setattr(corporate_service, "utc_now", lambda: item.clock.now)
                    monkeypatch.setattr(corporate_jobs, "utc_now", lambda: item.clock.now)
                    install(item, monkeypatch)
                    drain(session, item)
                    item.clock.now += timedelta(seconds=1)
                    change_input(item, monkeypatch, prices=())
                    incomplete = valuation_service.refresh(
                        session, item.account_id, test_scope=True
                    )
                    assert incomplete["status"] == "incomplete"
                    observed_at = item.clock.now + timedelta(seconds=1)
                    rows = account_job_alerts.load_account_job_alerts(
                        session, scope="fixture", checked_at=observed_at
                    )
                    task = next(row for row in rows if row["kind"] == "account_valuation")
                    fault = Finding.model_validate(
                        {
                            "binding": {
                                "source_scope": "fixture",
                                "source_type": "task",
                                "source_key": task["kind"],
                                "source_id": task["id"],
                                "instrument_id": task["instrument_id"],
                            },
                            "state": "waiting",
                            "source_occurred_at": task["occurred_at"],
                            "snapshot": {"task": task, "scan": None, "monitor": None},
                        }
                    )
                initial = _append(engine, fault, observed_at)
                progress["stage"] = "reused-report-older-prefix"
                pinned_watermark, pinned_rows = _read(engine, observed_at)
                assert set(initial.snapshot) == {"task", "scan", "monitor"}
                with Session(engine) as session, session.begin():
                    item.clock.now = observed_at + timedelta(seconds=1)
                    change_input(item, monkeypatch, prices=(item.price,))
                    # Reuse includes the original still-valid fixture approval
                    # receipt, not a newly dated approval of identical prices.
                    monkeypatch.setattr(valuation_sources, "TRUSTED_REGISTRY", original_registry)
                    reused = valuation_service.refresh(session, item.account_id, test_scope=True)
                    assert reused["report_id"] == complete["report_id"]
                    assert reused["created"] is False
                    latest = session.scalar(
                        select(SimulationValuationReport)
                        .where(SimulationValuationReport.account_id == item.account_id)
                        .order_by(SimulationValuationReport.sequence.desc())
                        .limit(1)
                    )
                    assert latest.id == incomplete["report_id"]  # Not MAX report ID.
                now = item.clock.now + timedelta(seconds=1)
                progress["stage"] = "readonly-reused-report-candidate"
                [ready] = _candidates(engine, now, expected=["recovered"])
                assert isinstance(ready.snapshot, ValuationSnapshot)
                evidence = ready.snapshot.valuation
                assert evidence.report.report_id == complete["report_id"]
                assert evidence.report.account_revision < evidence.checked_revision
                assert evidence.report.recorded_at < initial.source_occurred_at
                progress["stage"] = "append-reused-report-candidate"
                recovered = _append(engine, ready, now)
                assert recovered is not None
                assert _candidates(engine, now, expected=[]) == []  # Healthy routine is silent.

                # Normal cursor helper records a bad future check; no history is edited.
                # Stay inside the explicit original TEST calendar; extending it
                # would legitimately change the report input/approval receipt.
                future = now + timedelta(minutes=5)
                assert future + timedelta(seconds=3) <= item.calendar.covers_through
                progress["stage"] = "future-record-not-natural-recovery"
                with Session(engine) as session, session.begin():
                    head = accounts._row(session, item.account_id)
                    job = valuation_jobs.locked_job(session, item.account_id, now=future)
                    valuation_jobs.update_job(
                        session, job, now=future, head_revision=head.revision, status="ready"
                    )
                rejected_at = now + timedelta(seconds=1)
                [invalid] = _candidates(engine, rejected_at, expected=["unverified"])
                rejected = _append(engine, invalid, rejected_at)
                assert rejected is not None
                assert (
                    invalid.source_occurred_at is None and invalid.snapshot.valuation.report is None
                )
                before_ack = fingerprint(engine)
                with Session(engine) as session, session.begin():
                    store.acknowledge(
                        session,
                        incident_id=rejected.incident_id,
                        command=AcknowledgeCommand(
                            scope="fixture",
                            expected_event_id=rejected.id,
                            request_id=str(uuid4()),
                        ),
                        now=rejected_at,
                    )
                _business_preserved(before_ack, fingerprint(engine))
                later = future + timedelta(seconds=1)
                [unchanged] = _candidates(engine, later, expected=["unverified"])
                assert (
                    unchanged.snapshot.valuation.record_fingerprint
                    == invalid.snapshot.valuation.record_fingerprint
                )
                assert _append(engine, unchanged, later) is None  # Time alone is no recovery.

                item.clock.now = later + timedelta(seconds=1)
                progress["stage"] = "new-check-recovery-and-pinned-history"
                with Session(engine) as session, session.begin():
                    refreshed = valuation_service.refresh(session, item.account_id, test_scope=True)
                    assert refreshed["status"] == "complete"
                    assert refreshed["report_id"] == complete["report_id"]
                final_at = item.clock.now + timedelta(seconds=1)
                [final] = _candidates(engine, final_at, expected=["recovered"])
                restored = _append(engine, final, final_at)
                assert restored is not None
                _, old_prefix = _read(engine, final_at, watermark=pinned_watermark)
                assert old_prefix == pinned_rows  # New variant never rehashes old history.
                before_timeline = fingerprint(engine)
                with engine.connect().execution_options(
                    isolation_level="REPEATABLE READ"
                ) as connection:
                    with connection.begin(), Session(connection, autoflush=False) as session:
                        connection.execute(text("SET TRANSACTION READ ONLY"))
                        timeline = store.read_timeline(
                            session,
                            scope="fixture",
                            incident_id=restored.incident_id,
                            watermark=restored.sequence,
                            expected_event_id=restored.id,
                            checked_at=final_at,
                        )
                assert timeline[0].event_type == "observed"
                assert fingerprint(engine) == before_timeline
                progress["stage"] = "actual-asgi-sealed-evidence-readonly"

                class Clock(datetime):
                    @classmethod
                    def now(cls, tz=None):
                        return final_at.astimezone(tz or UTC)

                config = lease.settings.model_copy(update={"incident_monitor_enabled": False})
                with monkeypatch.context() as patch:
                    patch.setattr(main, "create_database_engine", lambda _settings: engine)
                    patch.setattr(incident_routes, "datetime", Clock)
                    patch.setattr(incident_timeline_routes, "datetime", Clock)
                    with TestClient(
                        main.create_app(config), base_url=ORIGIN, client=("127.0.0.1", 50000)
                    ) as client:
                        before_http = fingerprint(engine)
                        with _sql_phase(engine, "get"):
                            response = client.get(PATH, params={"scope": "fixture"})
                            assert response.status_code == 200
                            page = IncidentPage.model_validate(response.json())
                            assert (
                                page.items[0].snapshot.valuation.report
                                == final.snapshot.valuation.report
                            )
                            response = client.get(
                                PATH + f"/{restored.incident_id}/events",
                                params={
                                    "scope": "fixture",
                                    "head_event_id": restored.id,
                                    "watermark": page.watermark,
                                },
                            )
                            assert response.status_code == 200
                            page_timeline = TimelinePage.model_validate(response.json())
                            assert page_timeline.total_events == 5
                            assert page_timeline.items[-1].record == pinned_rows[0]
                        assert fingerprint(engine) == before_http
                        assert not any(
                            field in response.text
                            for field in (
                                '"account_payload"',
                                '"inputs"',
                                '"manifest"',
                                '"initial_cash"',
                                lease.name,
                            )
                        )
            finally:
                engine.dispose()
    finally:
        try:
            if original is not None:
                previous_stage = progress["stage"]
                progress["stage"] = "source-history-preservation"
                assert fingerprint(source_engine) == original
                progress["stage"] = previous_stage
        finally:
            source_engine.dispose()


def test_reused_older_complete_report_and_invalid_future_cursor_need_actual_new_check(monkeypatch):
    progress = {"stage": "explicit-source-isolation"}
    failed_stage = None
    try:
        _exercise_recovery(monkeypatch, progress)
    except Exception as error:
        trace = error.__traceback__
        while trace.tb_next is not None:
            trace = trace.tb_next
        # Only a source line number/type, never third-party exception text,
        # statement parameters, fixture payloads or credential-bearing locals.
        failed_stage = progress["stage"] + f" ({type(error).__name__}, line {trace.tb_lineno})"
    if failed_stage is not None:
        pytest.fail("VALUATION_INCIDENT_PG_FAILED: " + failed_stage, pytrace=False)
