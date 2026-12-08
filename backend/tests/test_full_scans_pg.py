"""Opt-in complete scanner records in one normally migrated, owned TEST DB.

Only stub callables are dispatched in-process: this is NOT business dispatch,
queue consumption, or a Worker/API subprocess. The reviewed helper alone creates,
migrates and ownership-checks cleanup of its random database. Source stays readonly.
"""

import os
from datetime import UTC, datetime, timedelta

import pytest
from accept_account_matrix import fingerprint
from fastapi.testclient import TestClient
from process_database_support import isolated_process_database
from pydantic import SecretStr
from sqlalchemy import event, select, text
from sqlalchemy.engine import make_url
from test_extended_alerts_nonempty_pg import _actual_identity

from laicai.main import create_app
from laicai.platform import scan_records as records
from laicai.platform import scan_routes
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.health import database_health
from laicai.platform.models import PlatformMetadata
from laicai.platform.worker_guard import WorkerRejected
from laicai.platform.worker_presence import WorkerPresence
from laicai.platform.worker_scans import WorkerScans

FLAGS = ("LAICAI_FULL_SCANS_ACCEPTANCE", "LAICAI_E2E_DATABASE_ISOLATED")
PATH = "/api/v1/system/scans"
PRIVATE = "PRIVATE_SCANNER_FAILURE_PASSWORD_DO_NOT_PUBLISH"
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in FLAGS),
        reason="Explicit complete-scans acceptance and isolation flags required",
    ),
]


def _source_settings():
    if any(os.environ.get(flag) != "1" for flag in FLAGS):
        raise RuntimeError("FULL_SCANS_EXPLICIT_ISOLATION_REQUIRED")
    configured = make_url(os.environ.get("LAICAI_TEST_DATABASE_URL", ""))
    if (
        configured.drivername != "postgresql+psycopg"
        or (configured.host, configured.port, configured.username) != ("127.0.0.1", 15432, "laicai")
        or not configured.database
        or "test" not in configured.database.lower().split("_")
        or configured.query
    ):
        raise RuntimeError("FULL_SCANS_SOURCE_TARGET_INVALID")
    return Settings(
        database_url=SecretStr(os.environ["LAICAI_TEST_DATABASE_URL"]),
        static_dir=None,
        market_collection_enabled=False,
        fund_distributions_enabled=False,
        fund_profiles_enabled=False,
        fund_cash_sources_enabled=False,
        stock_profiles_enabled=False,
        stock_daily_display_enabled=False,
    )


def _stored(engine):
    with engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
        with connection.begin():
            connection.execute(text("SET TRANSACTION READ ONLY"))
            return dict(
                connection.execute(select(PlatformMetadata.key, PlatformMetadata.value)).all()
            )


def _stub_producers(calls, *, inspect_policy=None):
    def call(key):
        def producer():
            calls.append(key)
            if inspect_policy is not None and key == "backtest":
                inspect_policy()
            if key == "account_comparison":
                raise RuntimeError(PRIVATE)
            if key == "corporate_action":
                return {"checked": 2, "failed": 1}
            if key == "market_research":
                return {"requeued": 0, "discovery_failed": 1, "registration_failed": 0}
            if key in {"account_valuation", "prediction"}:
                # An internally blocked/zero result is not a failed scanner call.
                return {"status": "blocked", "private": PRIVATE}
            if key == "order_confirmation":
                # This entry point has no checked/failed structured contract.
                return {"checked": 1, "failed": 1}
            return 0

        return producer

    return {key: call(key) for key in records.COVERAGE}


def _read_api(client, checked_at, *, mode):
    metadata_reads, all_reads = [], []
    scope = ["real"]

    def guard(connection, _cursor, statement, parameters, *_args):
        normalized = " ".join(statement.upper().split())
        assert (
            normalized.startswith(("SELECT ", "SHOW ")) or normalized == "SET TRANSACTION READ ONLY"
        )
        assert not any(
            marker in normalized
            for marker in ("FOR UPDATE", "FOR SHARE", "PG_ADVISORY", "SKIP LOCKED")
        )
        all_reads.append(normalized)
        if not normalized.startswith("SELECT PLATFORM_METADATA.KEY, PLATFORM_METADATA.VALUE"):
            return
        assert connection.get_isolation_level() == "REPEATABLE READ"
        assert connection.exec_driver_sql("SHOW transaction_read_only").scalar_one() == "on"
        expected = {
            records.PROFILE_KEY,
            *(
                records.metadata_key(key)
                for key in records.COVERAGE
                if records.COMPONENT_SCOPES[key] in {scope[0], "shared"}
            ),
        }
        assert set(parameters.values()) == expected
        metadata_reads.append(scope[0])

    def get(selected=None):
        scope[0] = selected or "real"
        before = len(metadata_reads)
        response = client.get(PATH, params={} if selected is None else {"scope": selected})
        assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
        assert len(metadata_reads) == before + 1
        body = response.json()
        assert body["coverage"] == list(records.COVERAGE) and len(body["items"]) == 15
        assert body["scope"] == scope[0] and body["worker_mode"] == mode
        assert body["configuration_match"] == "matched"
        assert datetime.fromisoformat(body["checked_at"]) == checked_at
        assert set(body) == {
            "scope",
            "checked_at",
            "expires_at",
            "threshold_seconds",
            "coverage",
            "items",
            "worker_mode",
            "configuration_match",
            "cycle_started_at",
        }
        assert PRIVATE not in response.text and "worker_scan." not in response.text
        assert not any(
            value in response.text
            for value in (
                "run_id",
                "generation",
                "raw_result",
                "worker_online",
                "task_success",
                "recovered",
                "postgresql://",
            )
        )
        assert all(
            set(item)
            == {
                "key",
                "execution_scope",
                "state",
                "reason_code",
                "started_at",
                "last_scan",
                "outcome",
            }
            for item in body["items"]
        )
        return {item["key"]: item for item in body["items"]}

    event.listen(client.app.state.engine, "before_cursor_execute", guard)
    try:
        default = get()
        assert get("real") == default
        assert default["market_collection"]["state"] == "disabled"
        assert default["fund_distributions"]["state"] == "disabled"
        assert default["fund_profiles"]["state"] == "disabled"
        assert default["stock_profiles"]["state"] == "disabled"
        assert default["market_research"]["outcome"] == "dispatch_errors"
        assert (
            default["prediction"]["state"] == "fresh"
            and default["prediction"]["outcome"] == "returned"
        )
        assert all(
            default[key]["state"] == "not_scheduled"
            and default[key]["reason_code"] == "REAL_SIMULATION_NOT_SCHEDULED"
            for key in records.COVERAGE
            if records.COMPONENT_SCOPES[key] == "fixture"
        )
        fixture = get("fixture")
        assert all(
            fixture[key]["reason_code"] == "COMPONENT_OTHER_SCOPE"
            for key in records.COVERAGE
            if records.COMPONENT_SCOPES[key] == "real"
        )
        if mode == "full":
            assert (
                fixture["corporate_action"]["state"] == "fresh"
                and fixture["corporate_action"]["outcome"] == "dispatch_errors"
            )
            assert fixture["account_valuation"]["outcome"] == "returned"
            assert (
                fixture["account_comparison"]["state"] == "failed"
                and fixture["account_comparison"]["outcome"] == "raised"
            )
            assert fixture["order_confirmation"]["outcome"] == "returned"
        else:
            assert all(
                fixture[key]["state"] == "not_scheduled"
                and fixture[key]["reason_code"] == "RESEARCH_ONLY_NOT_SCHEDULED"
                and fixture[key]["last_scan"] is None
                for key in records.COVERAGE
                if records.COMPONENT_SCOPES[key] == "fixture"
            )
        before = len(all_reads)
        for query, status in (
            ("scope=fixture&scope=real", 400),
            ("scope=PRIVATE_SCANNER_FAILURE_PASSWORD_DO_NOT_PUBLISH", 422),
            ("generation=PRIVATE_SCANNER_FAILURE_PASSWORD_DO_NOT_PUBLISH", 400),
        ):
            response = client.get(PATH + "?" + query)
            assert response.status_code == status
            assert response.headers["cache-control"] == "no-store"
            assert PRIVATE not in response.text and "items" not in response.json()
        for method in (client.post, client.put, client.patch, client.delete):
            assert method(PATH).status_code == 405
        assert len(all_reads) == before
        # Deliberate configured/actual identity mismatch, never a DB relabel.
        engine = client.app.state.engine
        original_url = engine.url
        try:
            engine.url = engine.url.set(database="laicai_preview")
            before = len(metadata_reads)
            response = client.get(PATH, params={"scope": "fixture"})
            assert response.status_code == 403
            assert response.json()["detail"]["code"] == "SCANS_FIXTURE_ISOLATION_REQUIRED"
            assert response.headers["cache-control"] == "no-store"
            assert len(metadata_reads) == before and PRIVATE not in response.text
        finally:
            engine.url = original_url
    finally:
        event.remove(client.app.state.engine, "before_cursor_execute", guard)


def _acceptance(monkeypatch, progress):
    settings = _source_settings()
    source = create_database_engine(settings)
    try:
        _actual_identity(source)
        original = fingerprint(source)
        try:
            with monkeypatch.context() as environment:
                environment.setenv("LAICAI_MARKET_COLLECTION_ENABLED", "0")
                environment.setenv("LAICAI_FUND_DISTRIBUTIONS_ENABLED", "0")
                environment.setenv("LAICAI_STOCK_PROFILES_ENABLED", "0")
                with isolated_process_database(settings) as lease:
                    engine = create_database_engine(lease.settings)
                    try:
                        progress["stage"] = "owned-migrated-identity"
                        _actual_identity(engine)
                        assert lease.name != source.url.database
                        assert database_health(engine).status == "ready"
                        now = [datetime.now(UTC)]

                        def clock():
                            now[0] += timedelta(microseconds=10)
                            return now[0]

                        def read(mode):
                            baseline = fingerprint(engine)
                            checked = now[0] + timedelta(seconds=1)

                            class FixtureDateTime(datetime):
                                @classmethod
                                def now(cls, tz=None):
                                    return checked.astimezone(tz)

                            with monkeypatch.context() as patch:
                                patch.setattr(scan_routes, "datetime", FixtureDateTime)
                                with TestClient(create_app(lease.settings)) as client:
                                    _read_api(client, checked, mode=mode)
                            assert fingerprint(engine) == baseline

                        progress["stage"] = "live-session-owner-conflict"
                        with WorkerPresence(engine) as presence:
                            presence.assert_owned()
                            assert presence.database == lease.name
                            with pytest.raises(WorkerRejected, match="WORKER_INSTANCE_CONFLICT"):
                                with WorkerPresence(engine):
                                    raise AssertionError("SECOND_OWNER_ENTERED")
                            presence.assert_owned()
                            progress["stage"] = "stub-full-cycle"
                            calls = []
                            worker = WorkerScans(
                                engine,
                                presence,
                                research_only=False,
                                market_enabled=False,
                                disclosures_enabled=False,
                                profiles_enabled=False,
                                fund_cash_sources_enabled=False,
                                stock_profiles_enabled=False,
                                stock_daily_enabled=False,
                                clock=clock,
                            )
                            old_profile = worker.run_cycle(_stub_producers(calls))
                            assert set(calls) == set(records.COVERAGE) - {
                                "market_collection",
                                "fund_distributions",
                                "fund_profiles",
                                "fund_cash_sources",
                                "stock_profiles",
                                "stock_daily",
                            }
                            old_record = records.decode_record(
                                _stored(engine)[records.metadata_key("market_research")]
                            )
                            read("full")
                            progress["stage"] = "obsolete-cycle-fence"
                            worker.run_cycle(_stub_producers([]))
                            baseline = fingerprint(engine)
                            with pytest.raises(
                                WorkerRejected, match="WORKER_SCAN_GENERATION_CHANGED"
                            ):
                                worker._phase(
                                    old_profile, "market_research", old_record, old_record
                                )
                            assert fingerprint(engine) == baseline
                            current_profile = records.decode_profile(
                                _stored(engine)[records.PROFILE_KEY]
                            )
                            current_record = records.decode_record(
                                _stored(engine)[records.metadata_key("market_research")]
                            )
                            progress["stage"] = "atomic-research-only-policy"
                            inspected = []

                            def inspect_policy():
                                data = _stored(engine)
                                profile = records.decode_profile(data[records.PROFILE_KEY])
                                assert (
                                    profile.mode == "research_only"
                                    and profile.run_id != current_profile.run_id
                                )
                                decoded = {
                                    key: records.decode_record(data[records.metadata_key(key)])
                                    for key in records.COVERAGE
                                }
                                assert all(
                                    (row.run_id, row.cycle) == (profile.run_id, profile.cycle)
                                    for row in decoded.values()
                                )
                                assert all(
                                    decoded[key].phase == "skipped"
                                    and decoded[key].finished_at is None
                                    for key in records.COVERAGE
                                    if records.COMPONENT_SCOPES[key] == "fixture"
                                )
                                assert decoded["backtest"].phase == "running"
                                assert (
                                    decoded["prediction"].phase
                                    == decoded["market_research"].phase
                                    == "pending"
                                )
                                inspected.append(True)

                            calls = []
                            new_worker = WorkerScans(
                                engine,
                                presence,
                                research_only=True,
                                market_enabled=False,
                                disclosures_enabled=False,
                                profiles_enabled=False,
                                fund_cash_sources_enabled=False,
                                stock_profiles_enabled=False,
                                stock_daily_enabled=False,
                                clock=clock,
                            )
                            new_worker.run_cycle(
                                _stub_producers(calls, inspect_policy=inspect_policy)
                            )
                            assert inspected == [True]
                            assert set(calls) == {
                                "registered_observation",
                                "backtest",
                                "prediction",
                                "market_research",
                            }
                            progress["stage"] = "obsolete-run-fence"
                            baseline = fingerprint(engine)
                            with pytest.raises(
                                WorkerRejected, match="WORKER_SCAN_GENERATION_CHANGED"
                            ):
                                worker._phase(
                                    current_profile,
                                    "market_research",
                                    current_record,
                                    current_record,
                                )
                            assert fingerprint(engine) == baseline
                            progress["stage"] = "committed-complete-readonly-api"
                            read("research_only")
                        progress["stage"] = "owner-release-and-takeover"
                        with WorkerPresence(engine) as replacement:
                            replacement.assert_owned()
                            assert replacement.database == lease.name
                    finally:
                        engine.dispose()
        finally:
            previous = progress["stage"]
            progress["stage"] = "source-history-preservation"
            assert fingerprint(source) == original
            progress["stage"] = previous
    finally:
        source.dispose()


def test_complete_scan_records_owner_fencing_policy_and_readonly_api(monkeypatch):
    # No original driver exception/URL/conninfo is retained in a pytest traceback.
    progress = {"stage": "source-isolation-guard"}
    failed_stage = None
    try:
        _acceptance(monkeypatch, progress)
    except Exception:
        failed_stage = progress["stage"]
    if failed_stage is not None:
        pytest.fail("FULL_SCANS_ACCEPTANCE_FAILED: " + failed_stage, pytrace=False)
