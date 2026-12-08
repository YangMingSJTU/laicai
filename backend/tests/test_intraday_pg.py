"""Synthetic clocks in a new ownership-verified TEST DB supplied by the parent runner.

No source calls, migrations, record deletion or database cleanup. Do not reuse
this synthetic-clock database for normal current-time HTTP acceptance afterwards.
"""

import hashlib
import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, timedelta
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import event as sql_event
from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from laicai.market import intraday_service as service
from laicai.market.intraday_contract import (
    CreateRule,
    IntradayRejected,
    SetRuleEnabled,
    SourceBatch,
    utc_now,
)
from laicai.market.intraday_models import IntradayEvent, IntradayRuntime
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not os.environ.get("LAICAI_INTRADAY_TEST_DATABASE_URL"),
        reason="Requires a new ownership-verified intraday TEST database",
    ),
]


@pytest.fixture
def env():
    raw = os.environ["LAICAI_INTRADAY_TEST_DATABASE_URL"]
    url = make_url(raw)
    marker = os.environ.get("LAICAI_INTRADAY_TEST_DATABASE_MARKER")
    assert (
        url.drivername == "postgresql+psycopg"
        and url.host == "127.0.0.1"
        and type(url.port) is int
        and url.username
        and url.password
        and url.database
        and "test" in url.database.lower().split("_")
        and not url.query
        and marker
    ), "INTRADAY_TEST_TARGET_INVALID"
    engine = create_database_engine(Settings(database_url=SecretStr(raw)))
    try:
        with engine.connect() as connection:
            actual = connection.execute(
                text(
                    "SELECT current_database(),current_user,pg_get_userbyid(datdba),"
                    "shobj_description(oid,'pg_database') FROM pg_database "
                    "WHERE datname=current_database()"
                )
            ).one()
            assert tuple(actual) == (url.database, url.username, url.username, marker)
            assert connection.scalar(text("SELECT version_num FROM alembic_version")) == (
                "0052_intraday_clock_skew"
            )
        with Session(engine) as session:
            runtime = session.get(IntradayRuntime, "collector")
            now = (
                max(utc_now(), runtime.checked_at + timedelta(seconds=1)) if runtime else utc_now()
            ).astimezone(UTC)
        token = uuid4().hex[:12]
        relay = f"http://127.0.0.1:18080/test-{token}"
        yield SimpleNamespace(
            engine=engine,
            settings=SimpleNamespace(
                intraday_monitor_enabled=True, intraday_source_url=SecretStr(relay)
            ),
            url=relay,
            now=now,
            instrument="TEST:" + token,
        )
    finally:
        engine.dispose()


def sample(env, price, seconds, *, status="trading", quote_seconds=None):
    received = env.now + timedelta(seconds=seconds)
    quote = env.now + timedelta(seconds=seconds if quote_seconds is None else quote_seconds)
    batch = SourceBatch.model_validate(
        {
            "contract": "intraday-quotes/v1",
            "source_id": "test-relay",
            "quotes": [
                {
                    "instrument_id": env.instrument,
                    "name": "合成分钟报价",
                    "price": price,
                    "previous_close": "9",
                    "quote_at": quote.isoformat(),
                    "market_status": status,
                }
            ],
        }
    )
    return service.ingest(
        env.engine,
        env.url,
        batch,
        received_at=received,
        now=received + timedelta(milliseconds=1),
    )


def create(env, *, side="buy", direction="cross_above"):
    sample(env, "9", 0)
    command = CreateRule(
        request_id=str(uuid4()),
        instrument_id=env.instrument,
        side=side,
        direction=direction,
        threshold="10",
    )
    receipt = service.create_rule(
        env.engine, command, settings=env.settings, now=env.now + timedelta(seconds=1)
    )
    return command, receipt


def read(env, seconds):
    return service.read_monitor(env.engine, env.settings, now=env.now + timedelta(seconds=seconds))


def alerts(env, result):
    return [item for item in result["alerts"] if item["instrument_id"] == env.instrument]


def test_original_command_replay_conflict_and_restart_lookup(env):
    command, first = create(env)
    assert service.create_rule(env.engine, command, settings=env.settings) == first
    with pytest.raises(IntradayRejected, match="INTRADAY_COMMAND_CONFLICT"):
        service.create_rule(
            env.engine, command.model_copy(update={"threshold": "11"}), settings=env.settings
        )
    env.engine.dispose()
    assert service.read_command(env.engine, command.request_id) == first
    toggle = SetRuleEnabled(request_id=str(uuid4()), expected_version=1, enabled=False)
    changed = service.set_enabled(
        env.engine, first["rule"]["id"], toggle, now=env.now + timedelta(seconds=3)
    )
    assert changed["rule"]["enabled"] is False
    assert changed["rule"]["version"] == 2
    assert service.read_command(env.engine, command.request_id) == first
    assert service.set_enabled(env.engine, first["rule"]["id"], toggle) == changed
    with pytest.raises(IntradayRejected, match="INTRADAY_RULE_VERSION_CONFLICT"):
        service.set_enabled(
            env.engine, first["rule"]["id"], toggle.model_copy(update={"request_id": str(uuid4())})
        )


def test_initial_sample_cross_once_and_restart_dedup(env):
    create(env)
    assert sample(env, "9", 60)["alerts"] == 0
    assert sample(env, "10", 120)["alerts"] == 1
    env.engine.dispose()
    assert sample(env, "10", 120)["alerts"] == 0
    assert sample(env, "11", 150)["alerts"] == 0
    result = read(env, 151)
    (alert,) = alerts(env, result)
    assert (alert["price"], alert["active"]) == ("10", True)
    assert "rule_snapshot" not in alert
    assert result["instruments"][0]["last_price"] == "11"
    between = read(env, 331)
    assert between["quote_status"] == "ready"
    assert between["instruments"][0]["availability"] == "snapshot"
    assert between["instruments"][0]["last_price"] == "11"
    assert alerts(env, between)[0]["active"] is False
    stale = read(env, 481)
    assert stale["quote_status"] == "stale"
    assert stale["instruments"][0]["last_price"] is None
    assert alerts(env, stale)[0]["active"] is False


def test_sell_cross_and_reverse_withdraw_active_meaning(env):
    create(env, side="sell", direction="cross_below")
    sample(env, "11", 60)
    assert sample(env, "10", 120)["alerts"] == 1
    sample(env, "11", 150)
    (alert,) = alerts(env, read(env, 151))
    assert alert["side"] == "sell"
    assert alert["active"] is False


def test_failure_reconnect_and_stale_gap_do_not_backfill(env):
    create(env)
    sample(env, "9", 60)
    service.record_failure(
        env.engine,
        env.url,
        reason="INTRADAY_SOURCE_UNAVAILABLE",
        now=env.now + timedelta(seconds=90),
    )
    assert read(env, 91)["quote_status"] == "unavailable"
    assert sample(env, "11", 120)["alerts"] == 0
    assert sample(env, "9", 150)["alerts"] == 0
    assert sample(env, "11", 180)["alerts"] == 1
    assert sample(env, "9", 400)["alerts"] == 0
    assert sample(env, "11", 760)["alerts"] == 0


def test_source_change_or_disable_preserves_only_historical_alerts(env):
    create(env)
    sample(env, "9", 60)
    sample(env, "11", 120)
    changed = SimpleNamespace(
        intraday_monitor_enabled=True, intraday_source_url=SecretStr(env.url + "-changed")
    )
    result = service.read_monitor(env.engine, changed, now=env.now + timedelta(seconds=121))
    assert result["quote_status"] == "unavailable"
    assert alerts(env, result)[0]["active"] is False
    disabled = SimpleNamespace(intraday_monitor_enabled=False, intraday_source_url=None)
    result = service.read_monitor(env.engine, disabled, now=env.now + timedelta(seconds=121))
    assert result["quote_status"] == "unconfigured"
    assert alerts(env, result)[0]["active"] is False


def test_late_conflicting_future_closed_and_stale_source_clocks(env):
    create(env)
    sample(env, "9", 60)
    sample(env, "11", 120)
    assert sample(env, "8", 130, quote_seconds=30)["alerts"] == 0
    assert read(env, 131)["instruments"][0]["last_price"] == "11"
    with pytest.raises(IntradayRejected, match="INTRADAY_SOURCE_CLOCK_CONFLICT"):
        sample(env, "12", 140, quote_seconds=120)
    with pytest.raises(IntradayRejected, match="INTRADAY_SOURCE_CLOCK_INVALID"):
        sample(env, "12", 140, quote_seconds=150)
    assert sample(env, "8", 150, status="closed")["alerts"] == 0
    assert read(env, 151)["instruments"][0]["availability"] == "closed"
    assert sample(env, "11", 180)["alerts"] == 0
    with pytest.raises(IntradayRejected, match="INTRADAY_SOURCE_STALE"):
        sample(env, "8", 500, quote_seconds=200)
    assert read(env, 511)["quote_status"] == "stale"


def test_concurrent_replay_and_quote_delivery_are_exactly_once(env):
    command, receipt = create(env)
    with ThreadPoolExecutor(max_workers=2) as pool:
        receipts = list(
            pool.map(
                lambda _: service.create_rule(env.engine, command, settings=env.settings), range(2)
            )
        )
    assert receipts == [receipt, receipt]
    sample(env, "9", 60)
    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(lambda _: sample(env, "11", 120), range(2)))
    assert sum(item["alerts"] for item in outcomes) == 1
    assert len(alerts(env, read(env, 121))) == 1


def test_append_only_facts_commands_and_current_reads(env):
    command, receipt = create(env)
    sample(env, "9", 60)
    sample(env, "11", 120)
    with Session(env.engine) as session:
        event = session.scalar(
            select(IntradayEvent).where(IntradayEvent.rule_id == receipt["rule"]["id"])
        )
        quote_id, event_id = event.quote_id, event.id
    for table, key, value in (
        ("intraday_quotes", "id", quote_id),
        ("intraday_events", "id", event_id),
        ("intraday_commands", "request_id", command.request_id),
    ):
        with pytest.raises(DBAPIError), env.engine.begin() as connection:
            connection.execute(text(f"DELETE FROM {table} WHERE {key}=:id"), {"id": value})
    assert alerts(env, read(env, 121))[0]["id"] == event_id
    assert service.read_command(env.engine, command.request_id) == receipt


def test_untrusted_runtime_metadata_rejects_without_echo(env):
    create(env)
    with Session(env.engine) as session, session.begin():
        runtime = session.get(IntradayRuntime, "collector")
        previous = runtime.last_error_code
        runtime.last_error_code = "PRIVATE_UNTRUSTED_DIAGNOSTIC"
    try:
        with pytest.raises(IntradayRejected, match="INTRADAY_SAVED_FACT_INVALID"):
            read(env, 2)
    finally:
        with Session(env.engine) as session, session.begin():
            session.get(IntradayRuntime, "collector").last_error_code = previous


def test_creation_needs_current_configuration_and_sample(env):
    command = CreateRule(
        request_id=str(uuid4()),
        instrument_id=env.instrument,
        side="buy",
        direction="cross_above",
        threshold="10",
    )
    with pytest.raises(IntradayRejected, match="INTRADAY_SOURCE_NOT_READY"):
        service.create_rule(env.engine, command, now=env.now)
    sample(env, "9", 0)
    with pytest.raises(IntradayRejected, match="INTRADAY_INSTRUMENT_NOT_AVAILABLE"):
        service.create_rule(
            env.engine,
            command.model_copy(update={"instrument_id": "TEST:ABSENT"}),
            settings=env.settings,
            now=env.now + timedelta(seconds=1),
        )


def test_database_clock_decoding_is_transaction_local_utc(env):
    with env.engine.connect() as connection:
        original_zone = connection.scalar(text("SHOW TIME ZONE"))
        connection.rollback()
        with connection.begin(), Session(connection) as session:
            connection.execute(text("SET LOCAL TIME ZONE 'Asia/Shanghai'"))
            assert connection.scalar(text("SHOW TIME ZONE")) == "Asia/Shanghai"
            service._target(session)
            assert connection.scalar(text("SHOW TIME ZONE")) == "UTC"
            observed = connection.scalar(text("SELECT current_timestamp"))
            assert observed.utcoffset() == timedelta(0)
        assert connection.scalar(text("SHOW TIME ZONE")) == original_zone


def test_public_testclient_actual_engine_preserves_full_database_and_sequences(env, monkeypatch):
    from restore_test_support import fingerprint

    from laicai.market import intraday_public

    create(env)
    sample(env, "9", 60)
    sample(env, "11", 120)
    monkeypatch.setattr(service, "utc_now", lambda: env.now + timedelta(seconds=121))
    expected = read(env, 121)
    assert alerts(env, expected)[0]["active"] is True

    def snapshot():
        with env.engine.connect() as connection:
            return fingerprint(connection.connection.driver_connection)

    before = snapshot()
    public_config = intraday_public.PublicMonitorSettings(
        enabled=True,
        allowed_origin="https://example.github.io",
        database_url=SecretStr(env.engine.url.render_as_string(hide_password=False)),
        intraday_monitor_enabled=True,
        intraday_source_url=SecretStr(env.url),
    )
    app = intraday_public.create_public_app(public_config)
    statements = []
    with TestClient(app, base_url="https://owned-reader.example.ts.net") as client:
        public_engine = app.state.engine
        assert public_engine is not env.engine

        def observed(_connection, _cursor, statement, _parameters, _context, _many):
            statements.append(statement)

        sql_event.listen(public_engine, "before_cursor_execute", observed)
        response = client.get("/api/v1/monitor", headers={"Origin": public_config.allowed_origin})
        assert response.status_code == 200
        assert response.json() == expected
        assert response.headers["access-control-allow-origin"] == public_config.allowed_origin
        assert response.headers["cache-control"] == "no-store"
        assert statements and statements[0] == "SET TRANSACTION READ ONLY"
        assert all(statement.split()[0].upper() in {"SELECT", "SET"} for statement in statements)
        reads = len(statements)
        assert client.post("/api/v1/monitor/rules", json={"not": "a command"}).status_code == 404
        assert client.post("/api/v1/monitor", json={"not": "a command"}).status_code == 405
        assert client.get("/api/v1/accounts").status_code == 404
        assert client.get("/api/v1/monitor/commands/" + str(uuid4())).status_code == 404
        assert len(statements) == reads
        assert snapshot() == before
    assert app.state.engine is None
    assert app.state.public_engine_cleanup_confirmed is True
    assert public_engine.pool.checkedout() == 0
    after = snapshot()
    assert after == before
    artifact = os.environ.get("LAICAI_INTRADAY_PUBLIC_PG_ARTIFACT_DIR")
    if artifact:
        directory = Path(artifact).resolve(strict=True)
        assert directory.is_relative_to(Path(__file__).resolve().parents[2] / ".local")
        for name, value in (("before", before), ("after", after)):
            with (directory / f"public-testclient-{name}.json").open(
                "x", encoding="utf-8"
            ) as output:
                json.dump(value, output, sort_keys=True, ensure_ascii=True, indent=2)
        body = response.content
        with (directory / "public-testclient.body").open("xb") as output:
            output.write(body)
        with (directory / "public-testclient-proof.json").open("x", encoding="utf-8") as output:
            json.dump(
                {
                    "transport": "FastAPI TestClient ASGI; not TCP",
                    "source": "explicit TEST identity and synthetic clocks; no collector",
                    "status": response.status_code,
                    "headers": list(response.headers.multi_items()),
                    "body_sha256": hashlib.sha256(body).hexdigest(),
                    "body_bytes": len(body),
                    "tables": len(before) - 1,
                    "trigger_count": before["schema"]["trigger_count"],
                    "full_fingerprint_and_sequence_state_unchanged": before == after,
                    "public_statements": statements,
                    "private_reads_and_writes_rejected_before_sql": True,
                    "independent_engine_cleanup_confirmed": (
                        app.state.public_engine_cleanup_confirmed
                    ),
                },
                output,
                sort_keys=True,
                ensure_ascii=True,
                indent=2,
            )


def test_five_minute_samples_cross_with_separate_snapshot_and_alert_deadlines(env):
    create(env)
    assert sample(env, "9", 300)["alerts"] == 0
    assert sample(env, "11", 600)["alerts"] == 1
    result = read(env, 601)
    assert result["contract"] == "intraday-monitor/v3"
    assert result["poll_interval_seconds"] == 60
    assert result["collection_interval_seconds"] == 300
    assert result["availability"] == "scheduled"
    assert result["last_success_at"] == (env.now + timedelta(seconds=600)).isoformat()
    assert result["next_expected_check_at"] == (env.now + timedelta(seconds=900)).isoformat()
    assert result["snapshot_expires_at"] == (env.now + timedelta(seconds=930)).isoformat()
    (event,) = alerts(env, result)
    assert event["time_policy"] == "five-minute-snapshot/v1"
    assert event["valid_until"] == (env.now + timedelta(seconds=780)).isoformat()
    expired_alert = read(env, 781)
    assert alerts(env, expired_alert)[0]["active"] is False
    assert expired_alert["instruments"][0]["availability"] == "snapshot"
    assert expired_alert["instruments"][0]["last_price"] == "11"
    missed = read(env, 931)
    assert missed["availability"] == "overdue"
    assert missed["instruments"][0]["last_price"] is None


def test_same_quote_receipt_does_not_extend_original_snapshot(env):
    create(env)
    assert sample(env, "9", 10, quote_seconds=0)["quotes"] == 0
    result = read(env, 11)
    assert result["last_success_at"] == (env.now + timedelta(seconds=10)).isoformat()
    assert result["instruments"][0]["received_at"] == env.now.isoformat()
    assert result["snapshot_expires_at"] == (env.now + timedelta(seconds=330)).isoformat()
    assert read(env, 331)["availability"] == "overdue"
    with pytest.raises(IntradayRejected, match="INTRADAY_SOURCE_STALE"):
        sample(env, "9", 300, quote_seconds=0)
    assert read(env, 332)["last_success_at"] == result["last_success_at"]


def test_failure_keeps_success_clock_and_recovery_only_sets_baseline(env):
    create(env)
    sample(env, "9", 300)
    service.record_failure(
        env.engine,
        env.url,
        reason="INTRADAY_SOURCE_UNAVAILABLE",
        now=env.now + timedelta(seconds=600),
    )
    failed = read(env, 601)
    assert failed["availability"] == "unavailable"
    assert failed["last_success_at"] == (env.now + timedelta(seconds=300)).isoformat()
    assert failed["next_expected_check_at"] == (env.now + timedelta(seconds=900)).isoformat()
    assert failed["snapshot_expires_at"] == (env.now + timedelta(seconds=630)).isoformat()
    assert sample(env, "11", 900)["alerts"] == 0
    assert sample(env, "9", 1200)["alerts"] == 0
    assert sample(env, "11", 1500)["alerts"] == 1


def test_legacy_immutable_history_and_runtime_keep_original_policy(env, monkeypatch):
    command, receipt = create(env)
    sample(env, "9", 60)
    original = service._event

    def original_v1_event(*args):
        event = original(*args)
        # Freeze the original v1 shape on INITIAL INSERT, never update history.
        event.payload = {key: value for key, value in event.payload.items() if key != "time_policy"}
        return event

    with monkeypatch.context() as legacy_writer:
        legacy_writer.setattr(service, "_event", original_v1_event)
        assert sample(env, "11", 120)["alerts"] == 1
    sample(env, "9", 180)
    with Session(env.engine) as session, session.begin():
        runtime = session.get(IntradayRuntime, "collector")
        runtime.quote_ids = service._runtime_ids(runtime)  # Original mutable v1 representation.
        saved = session.scalar(
            select(IntradayEvent).where(IntradayEvent.rule_id == receipt["rule"]["id"])
        )
        original_payload = dict(saved.payload)
        original_event_id = saved.id
    legacy = read(env, 181)
    # Other test histories can already contain v2 records; this new reader must
    # nevertheless retain the legacy event's exact 180-second validity.
    (event,) = alerts(env, legacy)
    assert event["valid_until"] == original_payload["valid_until"]
    assert event.get("time_policy", "minute-monitor/v1") == "minute-monitor/v1"
    assert sample(env, "11", 480)["alerts"] == 0  # Changing policy only establishes baseline.
    assert sample(env, "9", 780)["alerts"] == 0
    assert sample(env, "11", 1080)["alerts"] == 1
    both = alerts(env, read(env, 1081))
    assert {item["time_policy"] for item in both} == {
        "minute-monitor/v1",
        "five-minute-snapshot/v1",
    }
    with Session(env.engine) as session:
        assert session.get(IntradayEvent, original_event_id).payload == original_payload
    assert service.read_command(env.engine, command.request_id) == receipt


def test_new_policy_does_not_compare_across_local_midnight_or_closed_market(env):
    local = env.now.astimezone(ZoneInfo("Asia/Shanghai"))
    start = local.replace(hour=23, minute=54, second=0, microsecond=0)
    if start < local:
        start += timedelta(days=1)
    env.now = start.astimezone(UTC)  # Explicit TEST clocks, not a guessed exchange session.
    create(env)
    sample(env, "9", 300)
    assert sample(env, "11", 600)["alerts"] == 0
    assert sample(env, "9", 900, status="closed")["alerts"] == 0
    assert sample(env, "11", 1200)["alerts"] == 0
    assert sample(env, "9", 1500)["alerts"] == 0
    assert sample(env, "11", 1800)["alerts"] == 1
