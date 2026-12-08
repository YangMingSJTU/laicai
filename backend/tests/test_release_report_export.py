"""Offline export framing and original-record admission; policy doubles are explicit."""

import copy
import csv
import io
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError
from test_backtest_engine import make_input
from test_backtest_export import RAW_KEYS, keys_recursively

from laicai.research.backtest.engine import report_to_dict, run_backtest
from laicai.research.backtest.types import input_to_dict
from laicai.research.backtests import routes, service
from laicai.research.backtests.models import BacktestDataset, BacktestReportRecord, BacktestRun
from laicai.research.strategies import service as strategies
from laicai.research.strategies.models import StrategyRelease


@pytest.fixture
def storage():
    source = make_input(manual=False)
    evidence = {"kind": "explicit synthetic export unit"}
    original = {**input_to_dict(source), "dataset_id": "content-addressed"}
    dataset_id = service.digest({"input": original, "evidence": evidence})
    dataset_input = input_to_dict(replace(source, dataset_id=dataset_id))
    release_id = str(uuid4())
    config = copy.deepcopy(strategies.templates()[0]["default_config"])
    config.update(
        instrument_ids=[source.instrument_id],
        parameters=dict(source.strategy.parameters),
        minimum_history=source.strategy.minimum_history,
    )
    config["risk"].update(max_position_weight="1", min_cash_weight="0")
    release = SimpleNamespace(
        id=release_id,
        config=config,
        config_hash=strategies.digest(config),
        code_hash=source.strategy.code_hash,
    )
    spec = replace(
        source,
        dataset_id=dataset_id,
        benchmark_budget=source.initial_cash,
        strategy=replace(source.strategy, release_id=release_id),
    )
    request = {
        "input": input_to_dict(spec),
        "strategy_config": copy.deepcopy(config),
        "data_mode": "fixture",
        "replaces_report_id": None,
        "revision_reason": None,
        "dataset_basis": None,
    }
    payload = {
        "kind": "historical_backtest",
        "data_mode": "fixture",
        "release_id": release_id,
        "dataset_id": dataset_id,
        "environment": {"original": "frozen-unit-environment"},
        "strategy_config": copy.deepcopy(config),
        "result": report_to_dict(run_backtest(spec)),
        "replaces_report_id": None,
        "revision_reason": None,
        "dataset_basis": None,
    }
    run = SimpleNamespace(
        id=str(uuid4()),
        release_id=release_id,
        dataset_id=dataset_id,
        status="succeeded",
        request=request,
        environment=copy.deepcopy(payload["environment"]),
    )
    record = SimpleNamespace(id="", run_id=run.id, created_at=datetime.now(UTC), payload=payload)
    dataset = SimpleNamespace(
        id=dataset_id,
        instrument_id=spec.instrument_id,
        data_mode="fixture",
        input=dataset_input,
        evidence=evidence,
        derived_export_allowed=True,
    )

    def reseal():
        record.id = service.digest({"run_id": record.run_id, "payload": record.payload})
        run.report_id = record.id

    reseal()
    return SimpleNamespace(record=record, run=run, dataset=dataset, release=release, reseal=reseal)


@pytest.fixture
def client(monkeypatch, storage):
    events = []

    class Connection:
        readonly = False
        active = False

        def execution_options(self, **options):
            assert options == {"isolation_level": "REPEATABLE READ"}
            events.append("RR")
            return self

        def __enter__(self):
            return self

        def __exit__(self, *_):
            events.append("connection-exit")

        @contextmanager
        def begin(self):
            self.active = True
            events.append("begin")
            try:
                yield
            finally:
                self.active = False
                events.append("transaction-exit")

        def execute(self, query):
            assert self.active and str(query) == "SET TRANSACTION READ ONLY"
            self.readonly = True
            events.append("RO")

    connection = Connection()

    class Session:
        def __init__(self, bind, *, autoflush):
            assert bind is connection and autoflush is False

        def __enter__(self):
            assert connection.active and connection.readonly
            events.append("session")
            return self

        def __exit__(self, *_):
            events.append("session-exit")

        def get(self, model, identity):
            assert connection.active and connection.readonly
            row = {
                BacktestReportRecord: storage.record,
                BacktestRun: storage.run,
                BacktestDataset: storage.dataset,
                StrategyRelease: storage.release,
            }[model]
            return row if row is not None and row.id == identity else None

        def scalar(self, query):
            assert connection.active and connection.readonly
            assert str(query) == "SELECT current_database()"
            events.append("original-policy-check")
            return "laicai_test_export_unit"

    # This fixture has no SQLAlchemy pool. Only this exact owned double bypasses
    # pool events; actual Engines retain the production cleanup witness.
    class FakeEngine:
        connect = Mock(return_value=connection)

    engine = FakeEngine()
    original_guard = routes._export_read_guard

    @contextmanager
    def fixture_pool_guard(candidate, state):
        if type(candidate) is FakeEngine and candidate is engine and state.engine is engine:
            yield
        else:
            with original_guard(candidate, state) as witness:
                yield witness

    monkeypatch.setattr(routes, "_export_read_guard", fixture_pool_guard)
    engine_check = Mock(return_value=engine)
    monkeypatch.setattr(routes, "Session", Session)
    monkeypatch.setattr(routes, "require_engine", engine_check)
    app = FastAPI()
    app.state.engine = engine
    app.include_router(routes.router, prefix="/api/v1")
    with TestClient(app) as http:
        yield SimpleNamespace(http=http, events=events, engine_check=engine_check, engine=engine)


def path(storage):
    return f"/api/v1/backtests/reports/{storage.record.id}/export"


def assert_failure(response, status, code):
    assert response.status_code == status
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert "content-disposition" not in response.headers
    assert set(response.json()["detail"]) == {"code", "message"}
    assert response.json()["detail"]["code"] == code


@pytest.mark.parametrize("format", ["json", "csv"])
def test_original_report_download_is_one_rr_ro_transaction_and_keeps_public_projection(
    client, storage, format
):
    before = copy.deepcopy(storage.record.payload)
    expected = routes.public_report(storage.record)
    result = client.http.get(path(storage), params={"format": format})
    assert result.status_code == 200
    assert result.headers["cache-control"] == "no-store"
    assert result.headers["x-content-type-options"] == "nosniff"
    assert (
        result.headers["content-disposition"]
        == f'attachment; filename="backtest-{storage.record.id}.{format}"'
    )
    if format == "json":
        assert result.json() == expected
        assert not RAW_KEYS.intersection(keys_recursively(result.json()))
    else:
        assert result.content.startswith(b"\xef\xbb\xbf")
        rows = list(csv.DictReader(io.StringIO(result.content.decode("utf-8-sig"))))
        assert len(rows) == len(expected["result"]["series"])
        assert all(
            row["report_id"] == storage.record.id and row["release_id"] == storage.release.id
            for row in rows
        )
        assert rows[-1]["strategy_nav"] == expected["result"]["series"][-1]["strategy"]["nav"]
    assert storage.record.payload == before
    assert client.events == [
        "RR",
        "begin",
        "RO",
        "session",
        "original-policy-check",
        "session-exit",
        "transaction-exit",
        "connection-exit",
    ]


@pytest.mark.parametrize(
    "query",
    [
        "format=xml",
        "format=",
        "format=JSON",
        "format=json&format=json",
        "format=json&anything=secret",
    ],
)
def test_bad_export_parameters_are_closed_before_database_work(client, storage, query):
    assert_failure(
        client.http.get(path(storage) + "?" + query), 422, "BACKTEST_EXPORT_INVALID_QUERY"
    )
    client.engine_check.assert_not_called()


@pytest.mark.parametrize("identifier", ["not-a-report", "A" * 64, "e" * 63])
def test_bad_export_identity_has_its_own_static_error_headers(client, identifier):
    assert_failure(
        client.http.get(f"/api/v1/backtests/reports/{identifier}/export"),
        422,
        "BACKTEST_EXPORT_INVALID_QUERY",
    )
    client.engine_check.assert_not_called()


def test_missing_report_has_closed404_and_normal_session_cleanup(client):
    assert_failure(
        client.http.get("/api/v1/backtests/reports/" + "f" * 64 + "/export"),
        404,
        "REPORT_NOT_FOUND",
    )
    assert client.events[-3:] == ["session-exit", "transaction-exit", "connection-exit"]


def test_each_read_checks_permission_with_explicit_policy_double_not_a_normal_database_revocation(
    client, storage
):
    assert client.http.get(path(storage)).status_code == 200
    # This is a mutable in-memory policy double, never an UPDATE of a sealed dataset.
    storage.dataset.derived_export_allowed = False
    assert_failure(client.http.get(path(storage)), 403, "DERIVED_EXPORT_NOT_ALLOWED")
    assert client.events.count("original-policy-check") == 2


@pytest.mark.parametrize(
    "kind",
    [
        "hash",
        "dataset",
        "run-pointer",
        "release",
        "input",
        "environment",
        "dataset-address",
        "extra-private-field",
        "risk",
    ],
)
def test_corrupt_original_or_cross_bound_identity_is_refused(client, storage, kind):
    if kind == "hash":
        storage.record.payload["revision_reason"] = "changed without original digest"
    elif kind == "dataset":
        storage.record.payload["dataset_id"] = "d" * 64
        storage.reseal()
    elif kind == "run-pointer":
        storage.run.report_id = "f" * 64
    elif kind == "release":
        storage.release.config_hash = "f" * 64
    elif kind == "input":
        storage.record.payload["result"]["manifest"]["input"]["initial_cash"] = "9"
        storage.reseal()
    elif kind == "environment":
        storage.record.payload["environment"] = {"other": True}
        storage.reseal()
    elif kind == "dataset-address":
        storage.dataset.input["bars"][0]["close"] = "9"
    elif kind == "extra-private-field":
        storage.record.payload["raw_input"] = {"secret": "not public"}
        storage.reseal()
    else:
        storage.record.payload["result"]["manifest"]["input"]["strategy"]["max_position_weight"] = (
            "0.1"
        )
        storage.run.request["input"]["strategy"]["max_position_weight"] = "0.1"
        storage.reseal()
    assert_failure(client.http.get(path(storage)), 503, "BACKTEST_EXPORT_STORAGE_INVALID")


@pytest.mark.parametrize("kind", ["engine", "database", "serializer", "unknown-policy-code"])
def test_failures_never_expose_private_exception_or_an_attachment(
    client, storage, monkeypatch, kind
):
    if kind == "engine":
        client.engine_check.side_effect = HTTPException(503, detail={"code": "private-password"})
    elif kind == "database":
        client.engine.connect.side_effect = SQLAlchemyError("private-password")
    elif kind == "serializer":
        monkeypatch.setattr(
            routes, "_export_csv", Mock(side_effect=RuntimeError("private-password"))
        )
    else:
        monkeypatch.setattr(
            service,
            "check_dataset",
            Mock(side_effect=service.BacktestConflict("private-password", 403)),
        )
    result = client.http.get(path(storage), params={"format": "csv"})
    assert_failure(
        result,
        503,
        "BACKTEST_STORAGE_UNAVAILABLE"
        if kind in {"engine", "database"}
        else "BACKTEST_EXPORT_STORAGE_INVALID",
    )
    assert "private-password" not in result.text


@pytest.mark.parametrize("phase", ["session", "transaction", "connection"])
def test_cleanup_failure_discards_the_download_and_keeps_static_error_headers(
    client, storage, monkeypatch, phase
):
    if phase == "session":
        original = routes.Session

        class FailedSessionExit(original):
            def __exit__(self, *args):
                super().__exit__(*args)
                raise RuntimeError("private-cleanup-detail")

        monkeypatch.setattr(routes, "Session", FailedSessionExit)
    else:
        connection = client.engine.connect.return_value
        if phase == "transaction":
            original = connection.begin

            @contextmanager
            def failed_transaction_exit():
                with original():
                    yield
                raise RuntimeError("private-cleanup-detail")

            monkeypatch.setattr(connection, "begin", failed_transaction_exit)
        else:
            original = type(connection).__exit__

            def failed_connection_exit(self, *args):
                original(self, *args)
                raise RuntimeError("private-cleanup-detail")

            monkeypatch.setattr(type(connection), "__exit__", failed_connection_exit)
    response = client.http.get(path(storage))
    assert_failure(response, 503, "BACKTEST_EXPORT_STORAGE_INVALID")
    assert "private-cleanup-detail" not in response.text
    assert client.events[-3:] == ["session-exit", "transaction-exit", "connection-exit"]


def test_export_does_not_redecode_historical_rules_with_current_input_contract(
    client, storage, monkeypatch
):
    from laicai.research.backtest import types

    del storage.dataset.input["rules"]["max_order_quantity"]
    dataset_id = service.digest(
        {
            "input": {**storage.dataset.input, "dataset_id": "content-addressed"},
            "evidence": storage.dataset.evidence,
        }
    )
    storage.dataset.id = dataset_id
    storage.dataset.input["dataset_id"] = dataset_id
    storage.run.dataset_id = storage.record.payload["dataset_id"] = dataset_id
    for frozen in [
        storage.run.request["input"],
        storage.record.payload["result"]["manifest"]["input"],
    ]:
        frozen["dataset_id"] = dataset_id
        del frozen["rules"]["max_order_quantity"]
    storage.reseal()
    monkeypatch.setattr(
        types, "input_from_dict", Mock(side_effect=AssertionError("no current input decoding"))
    )
    response = client.http.get(path(storage))
    assert response.status_code == 200
    assert "max_order_quantity" not in response.json()["result"]["manifest"]["input"]["rules"]
