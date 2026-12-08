"""Current v8 transactions in an explicitly dedicated TEST database.

The fixture clock is deliberately fixed in the future. These cases prove atomic
storage and ordinary service admission, never natural Worker timing or real
financial-source permission. Every history is TEST-owned and rolled back.
"""

from datetime import UTC, datetime, timedelta

import pytest
from benchmark_fixtures import key, prepare
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_execution_accounts_postgres import database, workspace

from laicai.execution import (
    account_views,
    accounts,
    benchmark_sources,
    benchmark_views,
    corporate_service,
    creation_service,
    readiness_service,
    resume_gate,
    valuation_service,
)
from laicai.execution.benchmark_models import SimulationBenchmarkPair
from laicai.execution.models import (
    SimulationAccount,
    SimulationCommand,
    SimulationConfirmationRun,
    SimulationDecisionWindow,
    SimulationFact,
)
from laicai.main import create_app
from laicai.platform.config import Settings

pytestmark = pytest.mark.integration
__all__ = ["database", "workspace"]


def prepared(session, monkeypatch):
    item = prepare(session, monkeypatch, extra_sessions=1)

    class FixtureDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls.fromtimestamp(item.clock.now.timestamp(), tz or UTC)

    monkeypatch.setattr(creation_service, "datetime", FixtureDateTime)
    monkeypatch.setattr(readiness_service, "TRUSTED_REGISTRY", item.registry)
    monkeypatch.setattr(
        readiness_service,
        "READINESS_PROVIDERS",
        {item.instrument_id: lambda *_: (item.request, item.bundle)},
    )
    monkeypatch.setattr(resume_gate, "TRUSTED_REGISTRY", item.registry)
    monkeypatch.setattr(
        resume_gate, "PROVIDERS", {item.instrument_id: lambda *_: (item.request, item.bundle)}
    )
    item.inputs = {
        "scope": "fixture",
        "release_id": item.release_id,
        "name": "合成 v8 开户事务验收",
        "initial_cash": "100000.00",
        "execution_profile_id": "daily-next-open-eod/v1",
    }
    return item


def counts(session):
    return tuple(
        session.scalar(select(func.count()).select_from(model))
        for model in (
            SimulationAccount,
            SimulationBenchmarkPair,
            SimulationCommand,
            SimulationFact,
            SimulationConfirmationRun,
            SimulationDecisionWindow,
        )
    )


def create(session, item):
    checked = creation_service.prepare(session, item.inputs).preview
    assert checked["status"] == "ready" and checked["creation_allowed"] is True, checked
    item.command = {
        **item.inputs,
        "check_id": checked["check_id"],
        "confirmed": True,
        "idempotency_key": key(),
    }
    return creation_service.create(session, item.command)


def test_normal_creation_commits_only_two_empty_created_accounts(workspace, monkeypatch):
    item = prepared(workspace, monkeypatch)
    before = counts(workspace)
    result = create(workspace, item)
    after = counts(workspace)
    # One user command plus the independently bound benchmark opening command.
    assert tuple(a - b for a, b in zip(after, before, strict=True)) == (2, 1, 2, 0, 0, 0)
    assert result["state"] == "created" and result["revision"] == 0
    for identifier in (result["id"], result["benchmark_account_id"]):
        value = accounts.read_account(workspace, identifier, test_scope=True)
        assert value["desired_state"] == "created"
        assert value["orders"] == value["positions"] == []
        assert value["cash"] == "100000" and value["frozen_cash"] == "0"
        assert corporate_service.refresh(workspace, identifier, test_scope=True)["status"] == (
            "not_started"
        )
        assert valuation_service.refresh(workspace, identifier, test_scope=True)["status"] == (
            "not_started"
        )
    baseline = benchmark_views.detail(workspace, result["id"], scope="fixture")
    assert baseline["pair"]["plan"] is None
    assert baseline["pair"]["account"]["revision"] == 0
    assert baseline["pair"]["account"]["orders"] == []
    assert counts(workspace) == after


def test_original_key_remains_readable_after_sources_are_withdrawn(workspace, monkeypatch):
    item = prepared(workspace, monkeypatch)
    result = create(workspace, item)
    before = counts(workspace)
    monkeypatch.setattr(readiness_service, "READINESS_PROVIDERS", {})
    monkeypatch.setattr(benchmark_sources, "PROVIDERS", {})
    assert creation_service.create(workspace, item.command) == result
    found = creation_service.lookup(
        workspace,
        key=item.command["idempotency_key"],
        scope="fixture",
        release_id=item.release_id,
    )
    assert found["status"] == "created" and found["result"] == result
    assert found["request"] == item.inputs and counts(workspace) == before


def test_explicit_activation_atomically_freezes_window_and_single_baseline_submit(
    workspace, monkeypatch
):
    item = prepared(workspace, monkeypatch)
    result = create(workspace, item)
    item.clock.now += timedelta(seconds=1)
    checked = account_views.resume_check(workspace, result["id"], scope="fixture")
    assert checked["resume_allowed"] is True
    before = counts(workspace)
    command_key = key()
    activated = accounts.resume_account(
        workspace,
        result["id"],
        expected_revision=0,
        check_id=checked["check_id"],
        key=command_key,
        test_scope=True,
    )
    after = counts(workspace)
    assert activated["desired_state"] == "running" and activated["revision"] == 1
    assert tuple(a - b for a, b in zip(after, before, strict=True)) == (0, 0, 2, 2, 1, 1)
    baseline = benchmark_views.detail(workspace, result["id"], scope="fixture")
    assert baseline["pair"]["plan"] is not None
    assert baseline["pair"]["account"]["revision"] == 1
    assert len(baseline["pair"]["account"]["orders"]) == 1
    assert baseline["pair"]["account"]["orders"][0]["status"] == "accepted"
    # An original command replay cannot acquire another opening or new sources.
    monkeypatch.setattr(resume_gate, "PROVIDERS", {})
    monkeypatch.setattr(benchmark_sources, "PROVIDERS", {})
    assert (
        accounts.resume_account(
            workspace,
            result["id"],
            expected_revision=0,
            check_id=checked["check_id"],
            key=command_key,
            test_scope=True,
        )
        == activated
    )
    assert counts(workspace) == after
    # Creation reconciliation remains its immutable original result after enable.
    assert (
        creation_service.lookup(
            workspace,
            key=item.command["idempotency_key"],
            scope="fixture",
            release_id=item.release_id,
        )["result"]
        == result
    )


def test_activation_missing_baseline_source_leaves_both_accounts_and_jobs_unchanged(
    workspace, monkeypatch
):
    item = prepared(workspace, monkeypatch)
    result = create(workspace, item)
    checked = account_views.resume_check(workspace, result["id"], scope="fixture")
    before = counts(workspace)
    monkeypatch.setattr(benchmark_sources, "PROVIDERS", {})
    with pytest.raises(accounts.AccountConflict, match="BENCHMARK_EVIDENCE_MISSING"):
        accounts.resume_account(
            workspace,
            result["id"],
            expected_revision=0,
            check_id=checked["check_id"],
            key=key(),
            test_scope=True,
        )
    assert counts(workspace) == before
    assert accounts.read_account(workspace, result["id"], test_scope=True)["revision"] == 0
    assert benchmark_views.detail(workspace, result["id"], scope="fixture")["pair"]["plan"] is None


def test_normal_http_creation_reads_back_committed_original_pair_and_command(
    database, monkeypatch, record_property
):
    """Actual PG/normal app serializers; TestClient, not a TCP/browser claim."""
    import hashlib
    import json

    with Session(database) as session, session.begin():
        item = prepared(session, monkeypatch)
    config = Settings(
        database_url=SecretStr(database.url.render_as_string(hide_password=False)),
        static_dir=None,
        market_collection_enabled=False,
        fund_distributions_enabled=False,
        fund_profiles_enabled=False,
        fund_cash_sources_enabled=False,
        stock_profiles_enabled=False,
        stock_daily_display_enabled=False,
        incident_monitor_enabled=False,
    )
    app = create_app(config)
    bodies = []

    def check(response, status):
        assert response.status_code == status
        assert response.headers["cache-control"] == "no-store"
        raw = response.content
        bodies.append(
            {"status": status, "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}
        )
        return response.json()

    with TestClient(app, base_url="http://127.0.0.1:8058") as client:
        preview = check(client.post("/api/v1/simulations/creation-check", json=item.inputs), 200)
        assert preview["creation_allowed"] is True, preview
        command = {
            **item.inputs,
            "check_id": preview["check_id"],
            "confirmed": True,
            "idempotency_key": key(),
        }
        result = check(client.post("/api/v1/simulations", json=command), 201)
        assert result["state"] == "created" and result["revision"] == 0
        found = check(
            client.get(
                "/api/v1/simulations/creation-commands/" + command["idempotency_key"],
                params={"scope": "fixture", "release_id": item.release_id},
            ),
            200,
        )
        assert found["status"] == "created" and found["result"] == result
        assert check(client.post("/api/v1/simulations", json=command), 201) == result
        prefix = "/api/v1/simulations/accounts/" + result["id"]
        detail = check(client.get(prefix, params={"scope": "fixture"}), 200)
        assert detail["desired_state"] == "created" and detail["orders"] == []
        passive = check(client.get(prefix + "/benchmark", params={"scope": "fixture"}), 200)
        assert passive["pair"]["plan"] is None
        assert passive["pair"]["account"]["id"] == result["benchmark_account_id"]
        assert passive["pair"]["account"]["orders"] == []
        # The same exact account cannot be read through a different mode.
        withdrawn = client.get(prefix, params={"scope": "real"})
        assert withdrawn.status_code == 403
        raw = withdrawn.content
        bodies.append({"status": 403, "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()})
    assert app.state.local_shutdown_state["engine_cleanup_confirmed"] is True
    record_property("received_testclient_body_metadata", json.dumps(bodies, sort_keys=True))
