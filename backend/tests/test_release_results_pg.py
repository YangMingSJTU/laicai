"""Opt-in fresh-owned0045 directory metadata + normal GET acceptance.

Normal TEST openings and historical task creation; one job may compute a real
synthetic report synchronously. No Worker, source IO or listener starts. The
excluded benchmark primitive is a role-filter negative control, not a paired
financial experiment or a submission.
"""

import hashlib
import json
import os
import re
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from process_database_support import isolated_process_database
from pydantic import SecretStr
from sqlalchemy import event, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from test_backtest_engine import make_input
from test_execution_accounts_postgres import rules

from laicai.execution import accounts
from laicai.main import create_app
from laicai.market.models import Instrument
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.tasks import create_task_app
from laicai.research.backtests import jobs
from laicai.research.backtests import service as backtests
from laicai.research.backtests.models import BacktestRun
from laicai.research.backtests.schemas import CreateBacktest
from laicai.research.strategies import service
from laicai.research.strategies.schemas import (
    CreateDraft,
    RevisionCommand,
    StrategyConfig,
    UpdateDraft,
    VisibilityCommand,
)

FLAGS = ("LAICAI_RELEASE_RESULTS_PG_ACCEPTANCE", "LAICAI_E2E_DATABASE_ISOLATED")
ADMIN = "LAICAI_RELEASE_RESULTS_TEST_ADMIN_URL"
UNKNOWN = "RELEASE_RESULTS_PG_CLEANUP_UNCONFIRMED"
IDENTITY_FIELDS = ("database", "oid", "owner", "owner_oid", "marker", "system_identifier")
GATES = (
    "market_collection_enabled",
    "fund_distributions_enabled",
    "fund_profiles_enabled",
    "fund_cash_sources_enabled",
    "stock_profiles_enabled",
    "stock_daily_display_enabled",
    "incident_monitor_enabled",
    "stock_cash_evidence_enabled",
    "auth_enabled",
)
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in FLAGS),
        reason="Explicit new-owned release-results PG and isolation opt-ins required",
    ),
]


class CleanupUnconfirmed(RuntimeError):
    def __init__(self):
        self.code = UNKNOWN
        super().__init__(self.code)


@pytest.fixture
def owned(record_property):
    try:
        assert all(os.environ.get(flag) == "1" for flag in FLAGS)
        url = make_url(os.environ.get(ADMIN, ""))
        assert (url.drivername, url.host, url.port, url.username, url.database) == (
            "postgresql+psycopg",
            "127.0.0.1",
            15432,
            "laicai",
            "laicai_test_release_results_admin",
        )
        assert url.password and not url.query
        assert not any(key.upper().startswith("PG") for key in os.environ)
    except Exception:
        pytest.fail("RELEASE_RESULTS_TEST_ADMIN_INVALID", pytrace=False)
    settings = Settings(
        database_url=SecretStr(os.environ[ADMIN]),
        static_dir=None,
        auth_enabled=False,
        incident_monitor_enabled=False,
    )
    with isolated_process_database(settings, preserve_on_error_codes=frozenset({UNKNOWN})) as lease:
        engine = create_database_engine(lease.settings)
        primary = None
        try:
            with engine.connect() as connection:
                row = connection.execute(
                    text(
                        "SELECT current_database(),d.oid,current_user,d.datdba,"
                        "shobj_description(d.oid,'pg_database'),"
                        "(pg_control_system()).system_identifier::text "
                        "FROM pg_database d WHERE d.datname=current_database()"
                    )
                ).one()
                assert row[0] == lease.name and row[2] == "laicai"
                assert re.fullmatch(r"laicai-process-smoke-owner:[0-9a-f]{32}", row[4])
                assert (
                    connection.scalar(text("SELECT version_num FROM alembic_version"))
                    == "0046_forward_simulation"
                )
            record_property(
                "owned_test_identity",
                json.dumps(
                    dict(
                        zip(
                            (
                                "database",
                                "oid",
                                "owner",
                                "owner_oid",
                                "marker",
                                "system_identifier",
                            ),
                            row,
                            strict=True,
                        )
                    ),
                    sort_keys=True,
                ),
            )
            configured = lease.settings.model_copy(
                update={"auth_enabled": False, "stock_cash_evidence_enabled": False}
            )
            state = SimpleNamespace(
                engine=engine,
                settings=configured,
                identity=dict(zip(IDENTITY_FIELDS, row, strict=True)),
                outcome_unconfirmed=False,
            )
            yield state
            # pytest resumes a yield fixture with next(), even if the test body
            # failed. The caller must explicitly bridge its unknown outcome.
            if getattr(state, "outcome_unconfirmed", None) is not False:
                raise CleanupUnconfirmed()
        except BaseException as error:
            primary = error
        finally:
            try:
                engine.dispose()
                with engine.connect() as connection:
                    assert (
                        connection.scalar(
                            text(
                                "SELECT count(*) FROM pg_stat_activity "
                                "WHERE datname=current_database() AND pid<>pg_backend_pid()"
                            )
                        )
                        == 0
                    )
                engine.dispose()
            except BaseException as error:
                raise CleanupUnconfirmed() from BaseExceptionGroup(
                    "Release directory case and cleanup", ([primary] if primary else []) + [error]
                )
            if primary is not None:
                raise primary
    record_property("owned_database_cleanup_confirmed", True)


def publish(session, instrument):
    config = StrategyConfig.model_validate(
        {
            **service.templates()[0]["default_config"],
            "instrument_ids": [instrument],
            "parameters": {"fast_period": 1, "slow_period": 2},
            "minimum_history": 2,
            "prediction_target": {
                "horizon_sessions": 1,
                "up_threshold": "0.01",
                "down_threshold": "-0.01",
            },
        }
    )
    draft = service.create_draft(session, CreateDraft(config=config, idempotency_key=uuid4().hex))
    service.validate_draft(
        session, draft["id"], RevisionCommand(expected_revision=1, idempotency_key=uuid4().hex)
    )
    return service.publish_draft(
        session, draft["id"], RevisionCommand(expected_revision=1, idempotency_key=uuid4().hex)
    )


def assert_fresh_source(owned):
    """Only the caller's newly owned, empty TEST source; no retained adoption."""
    expected = owned.identity
    assert type(expected) is dict and set(expected) == set(IDENTITY_FIELDS)
    assert re.fullmatch(r"laicai_test_process_[0-9a-f]{32}", expected["database"])
    assert re.fullmatch(r"laicai-process-smoke-owner:[0-9a-f]{32}", expected["marker"])
    assert all(getattr(owned.settings, key) is False for key in GATES)
    assert (owned.engine.url.host, owned.engine.url.port, owned.engine.url.username) == (
        "127.0.0.1",
        15432,
        "laicai",
    )
    assert owned.engine.url.database == expected["database"] and not owned.engine.url.query
    with owned.engine.connect() as connection:
        row = connection.execute(
            text(
                "SELECT current_database(),d.oid,current_user,d.datdba,"
                "shobj_description(d.oid,'pg_database'),"
                "(pg_control_system()).system_identifier::text "
                "FROM pg_database d WHERE d.datname=current_database()"
            )
        ).one()
        assert dict(zip(IDENTITY_FIELDS, row, strict=True)) == expected
        assert (
            connection.scalar(text("SELECT oid FROM pg_roles WHERE rolname=current_user"))
            == expected["owner_oid"]
        )
        assert connection.execute(
            text("SELECT host(inet_server_addr()),inet_server_port()")
        ).one() == ("127.0.0.1", 15432)
        assert (
            connection.scalar(text("SELECT version_num FROM alembic_version"))
            == "0046_forward_simulation"
        )
        for table in ("strategy_releases", "simulation_accounts", "backtest_runs"):
            assert connection.scalar(text(f"SELECT count(*) FROM {table}")) == 0


def seed(owned, *, compute_report=False):
    """Reusable fresh-owned normal TEST seed; no fixture clocks or source reads."""
    assert_fresh_source(owned)
    instrument = "TEST:" + uuid4().hex
    task = create_task_app(owned.settings, synchronous=True).tasks["research.backtest"]
    with Session(owned.engine) as session, session.begin():
        session.add(
            Instrument(
                id=instrument,
                symbol=instrument[5:],
                venue="TEST",
                name="精确版本目录合成锚",
                asset_type="etf",
                currency="CNY",
                timezone="UTC",
                verification_status="fixture",
                capabilities={},
            )
        )
        session.flush()
        selected, unrelated = publish(session, instrument), publish(session, instrument)
        published = datetime.fromisoformat(selected["published_at"])
        account_ids = []
        for _ in range(21):
            opening = accounts.open_account(
                session,
                release_id=selected["id"],
                initial_cash=Decimal("100000"),
                rules=rules(),
                key=uuid4().hex,
                test_scope=True,
            )
            account_ids.append(opening["id"])
        accounts.set_state(
            session,
            account_ids[0],
            state="paused",
            expected_revision=0,
            key=uuid4().hex,
            test_scope=True,
        )
        accounts.set_archived(
            session,
            account_ids[0],
            archived=True,
            expected_revision=1,
            key=uuid4().hex,
            test_scope=True,
        )
        accounts.open_account(
            session,
            release_id=unrelated["id"],
            initial_cash=Decimal("100000"),
            rules=rules(),
            key=uuid4().hex,
            test_scope=True,
        )
        # A normal immutable primitive supplies a hidden-role negative control.
        # No paired benchmark/valid plan or public financial result is claimed.
        release_row = service.get_release(session, selected["id"])
        accounts._create_account(
            session,
            release=release_row,
            initial_cash=Decimal("100000"),
            rules=rules(),
            created_at=datetime.now(UTC),
            role="benchmark",
            pair_id="a" * 64,
            benchmark_plan={},
        )
        dataset = backtests.register_dataset(
            session,
            replace(make_input(manual=False), instrument_id=instrument),
            label="正常合成历史任务目录",
            evidence={"kind": "synthetic", "test_id": instrument},
        )
        dataset_id = dataset.id
        run_ids, tickets = [], []
        for index in range(112):
            release = unrelated if index == 111 else selected
            row = backtests.create_run(
                session,
                CreateBacktest(
                    release_id=release["id"],
                    dataset_id=dataset.id,
                    idempotency_key=uuid4().hex,
                    initial_cash=Decimal("999999999999.99") if index == 110 else Decimal("100000"),
                ),
                task,
            )
            if index < 111:
                run_ids.append(row.id)
                tickets.append((row.id, row.attempt, row.token))
        service.change_visibility(
            session,
            selected["id"],
            VisibilityCommand(expected_revision=1, idempotency_key=uuid4().hex, archived=True),
        )
        newer_draft_name = "较新未发布草稿，不替换原精确发布"
        service.update_draft(
            session,
            selected["draft_id"],
            UpdateDraft(
                expected_revision=1,
                idempotency_key=uuid4().hex,
                config=StrategyConfig.model_validate(
                    {**selected["config"], "name": newer_draft_name}
                ),
            ),
        )
        selected = service.release_dict(session, service.get_release(session, selected["id"]))
    if compute_report:
        jobs.execute(owned.engine, *tickets[-1])
        with Session(owned.engine) as session:
            computed = session.get(BacktestRun, tickets[-1][0])
            assert computed.status == "succeeded" and computed.report_id is not None
    return SimpleNamespace(
        instrument_id=instrument,
        release=selected,
        other_release=unrelated,
        run_ids=run_ids,
        account_ids=account_ids,
        tickets=tickets,
        dataset_id=dataset_id,
        published_at=published,
        newer_draft_name=newer_draft_name,
    )


def fingerprint(engine):
    result = {}
    with (
        engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection,
        connection.begin(),
    ):
        connection.execute(text("SET TRANSACTION READ ONLY"))
        tables = list(
            connection.scalars(
                text("SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename")
            )
        )
        assert len(tables) == 69
        for table in tables:
            assert re.fullmatch(r"[a-z_][a-z0-9_]*", table)
            rows = sorted(
                connection.scalars(text(f'SELECT to_jsonb(t)::text FROM public."{table}" t'))
            )
            result[table] = hashlib.sha256(
                json.dumps(rows, ensure_ascii=False).encode()
            ).hexdigest()
        triggers = list(
            connection.execute(
                text(
                    "SELECT c.relname,t.tgname,t.tgenabled,pg_get_triggerdef(t.oid) "
                    "FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid "
                    "JOIN pg_namespace n ON n.oid=c.relnamespace "
                    "WHERE n.nspname='public' AND NOT t.tgisinternal ORDER BY c.relname,t.tgname"
                )
            )
        )
        assert len(triggers) == 106
        result["triggers"] = [tuple(row) for row in triggers]
        seq = list(
            connection.execute(
                text("SELECT * FROM pg_sequences WHERE schemaname='public' ORDER BY sequencename")
            )
        )
        assert len(seq) == 13
        result["sequence_definition"] = [tuple(row) for row in seq]
        result["sequence_state"] = []
        for row in seq:
            name = row._mapping["sequencename"]
            assert re.fullmatch(r"[a-z_][a-z0-9_]*", name)
            result["sequence_state"].append(
                (
                    name,
                    tuple(
                        connection.execute(
                            text(f'SELECT last_value,is_called FROM public."{name}"')
                        ).one()
                    ),
                )
            )
    return result


@contextmanager
def readonly_sql(engine):
    queries = []

    def guard(connection, _cursor, sql, *_):
        normalized = " ".join(sql.upper().split())
        assert (
            normalized.startswith(("SELECT ", "SHOW ")) or normalized == "SET TRANSACTION READ ONLY"
        )
        assert not any(word in normalized for word in ("FOR UPDATE", "FOR SHARE", "PG_ADVISORY"))
        health = normalized == "SELECT 1" or normalized.startswith(
            (
                "SELECT TO_REGCLASS(",
                "SELECT VERSION_NUM FROM ALEMBIC_VERSION",
                "SELECT VALUE FROM PLATFORM_METADATA",
            )
        )
        if normalized.startswith("SELECT ") and not health:
            assert connection.get_isolation_level() == "REPEATABLE READ"
            # Avoid recursive instrumentation while independently observing RO.
            assert (
                connection.connection.driver_connection.execute(
                    "SHOW transaction_read_only"
                ).fetchone()[0]
                == "on"
            )
        queries.append(normalized)

    event.listen(engine, "before_cursor_execute", guard)
    try:
        yield queries
    finally:
        event.remove(engine, "before_cursor_execute", guard)


def test_exact_release_directories_page_beyond_one_hundred_without_financial_or_source_work(
    owned, monkeypatch, record_property
):
    seeded = seed(owned, compute_report=True)
    instrument, selected, expected = seeded.instrument_id, seeded.release, seeded.run_ids
    baseline = fingerprint(owned.engine)
    monkeypatch.setattr(accounts, "_reconstruct", lambda *_a, **_k: pytest.fail("financial replay"))
    monkeypatch.setattr(accounts, "read_account", lambda *_a, **_k: pytest.fail("financial read"))
    base = f"/api/v1/strategies/releases/{selected['id']}"
    params = {"scope": "fixture", "instrument_id": instrument, "limit": "20"}
    with TestClient(create_app(owned.settings)) as client:
        with readonly_sql(client.app.state.engine) as queries:
            response = client.get(base + "/accounts", params={**params, "include_archived": "true"})
            assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
            first = response.json()
            assert first["total_count"] == 21 and len(first["items"]) == 20
            second = client.get(
                base + "/accounts",
                params={
                    **params,
                    "include_archived": "true",
                    "context": first["context"],
                    "cursor": first["next_cursor"],
                },
            ).json()
            assert len(second["items"]) == 1 and second["next_cursor"] is None
            assert len({item["account_id"] for item in first["items"] + second["items"]}) == 21
            assert all(
                item["release"]["id"] == selected["id"] for item in first["items"] + second["items"]
            )
            assert all(item["release_archived"] for item in first["items"] + second["items"])
            assert sum(item["archived"] for item in first["items"] + second["items"]) == 1
            response = client.get(base + "/backtests", params=params)
            assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
            first = response.json()
            assert first["total_count"] == 111 and len(first["items"]) == 20
            ids = [row["id"] for row in first["items"]]
            cursor = first["next_cursor"]
            while cursor:
                response = client.get(
                    base + "/backtests",
                    params={**params, "context": first["context"], "cursor": cursor},
                )
                assert (
                    response.status_code == 200 and response.headers["cache-control"] == "no-store"
                )
                result = response.json()
                ids.extend(row["id"] for row in result["items"])
                cursor = result["next_cursor"]
            assert len(ids) == len(set(ids)) == 111 and set(ids) == set(expected)
            assert "bars" not in json.dumps(first) and "environment" not in json.dumps(first)
            assert any(
                item["status"] == "succeeded" and item["report_id"] for item in first["items"]
            )
            assert (
                client.get(base + "/backtests", params={**params, "scope": "real"}).status_code
                == 403
            )
            assert (
                client.get(
                    base + "/backtests", params=[*params.items(), ("scope", "fixture")]
                ).status_code
                == 422
            )
            assert not any(
                "FROM SIMULATION_FACTS" in sql or "FROM SIMULATION_COMMANDS" in sql
                for sql in queries
            )
            assert not any(
                "BACKTEST_RUNS.ENVIRONMENT" in sql or "FROM BACKTEST_REPORTS" in sql
                for sql in queries
            )
        assert fingerprint(owned.engine) == baseline

        # A normal cancellation changes current task metadata, not immutable membership.
        with Session(owned.engine) as session, session.begin():
            jobs.cancel(session, seeded.tickets[-2][0])
        cancelled_baseline = fingerprint(owned.engine)
        with readonly_sql(client.app.state.engine):
            same = client.get(base + "/backtests", params={**params, "context": first["context"]})
            assert same.status_code == 200 and same.json()["context"] == first["context"]
            assert any(
                item["id"] == seeded.tickets[-2][0] and item["status"] == "cancelled"
                for item in same.json()["items"]
            )
        assert fingerprint(owned.engine) == cancelled_baseline

        # The real producer allocates and creates the task BEFORE the first
        # reader's snapshot but commits AFTER it. No clock/ID is forged. Do not
        # take sequence fingerprints until that writer has normally exited.
        task = create_task_app(owned.settings, synchronous=True).tasks["research.backtest"]
        with Session(owned.engine) as writer:
            with writer.begin():
                late = backtests.create_run(
                    writer,
                    CreateBacktest(
                        release_id=selected["id"],
                        dataset_id=seeded.dataset_id,
                        idempotency_key=uuid4().hex,
                    ),
                    task,
                )
                late_created = late.created_at
                with readonly_sql(client.app.state.engine):
                    before_commit = client.get(base + "/backtests", params=params)
                    assert before_commit.status_code == 200
                    frozen = before_commit.json()
                    assert frozen["total_count"] == 111
                    assert late_created <= datetime.fromisoformat(frozen["checked_at"])
        committed_baseline = fingerprint(owned.engine)
        with readonly_sql(client.app.state.engine):
            changed = client.get(
                base + "/backtests", params={**params, "context": frozen["context"]}
            )
            assert changed.status_code == 409 and changed.headers["cache-control"] == "no-store"
            assert changed.json()["detail"]["code"] == "RELEASE_RESULTS_CONTEXT_CHANGED"
        assert fingerprint(owned.engine) == committed_baseline
    record_property("normal_test_openings_and_single_synchronous_job_not_worker", True)
    record_property("get_whole_database_unchanged_69_tables_106_protections_13_sequences", True)
