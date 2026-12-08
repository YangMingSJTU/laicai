"""Opted-in normal sources -> normal writers -> normal GETs in one new owned DB.

No Worker, TCP server or browser is claimed. Default collection reads no private
files, credentials or artifacts and performs no source/database IO.
"""

import hashlib
import json
import os
from datetime import UTC, date, datetime, timedelta
from fractions import Fraction
from pathlib import Path
from uuid import uuid4

import pytest
from accept_account_matrix import fingerprint
from fastapi.testclient import TestClient
from process_database_support import isolated_process_database
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from test_task_source_capture_pg import _safe_pg

from laicai.main import create_app
from laicai.market import collection, fund_cash_sources
from laicai.market.fund_cash_source_contract import assemble
from laicai.market.providers.baostock_provider import BaoStockProvider, completed_at
from laicai.market.providers.baostock_transport import fetch_metadata
from laicai.market.providers.sse_fund_cash_collection import collect_bounded
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.health import SCHEMA_REVISION
from laicai.platform.research_jobs import Ticket, WindowSpec
from laicai.research.pipeline import commit_observation, prepare_batch

FLAGS = ("LAICAI_FUND_CASH_YIELD_LIVE", "LAICAI_E2E_DATABASE_ISOLATED")
ADMIN = "LAICAI_FUND_CASH_YIELD_TEST_ADMIN_URL"
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in FLAGS),
        reason="Explicit fund cash yield normal-source and owned TEST flags required",
    ),
]


def _settings():
    try:
        value = os.environ.get(ADMIN, "")
        url = make_url(value)
        valid = (
            (url.drivername, url.host, url.port, url.username, url.database)
            == (
                "postgresql+psycopg",
                "127.0.0.1",
                15432,
                "laicai",
                "laicai_test_fund_cash_yield_admin",
            )
            and bool(url.password)
            and not url.query
        )
    except Exception:
        valid = False
    if not valid:
        pytest.fail("FUND_CASH_YIELD_TEST_ADMIN_INVALID", pytrace=False)
    return Settings(database_url=SecretStr(value), static_dir=None)


def _save(output, name, value):
    raw = value if isinstance(value, bytes) else json.dumps(value, sort_keys=True).encode()
    with (output / name).open("xb") as stream:
        assert stream.write(raw) == len(raw)
    return hashlib.sha256(raw).hexdigest()


def _identity(engine):
    with engine.connect() as connection:
        result = dict(
            connection.execute(
                text(
                    "SELECT current_database() AS database,d.oid,current_user AS owner,"
                    "shobj_description(d.oid,'pg_database') AS marker "
                    "FROM pg_database d WHERE d.datname=current_database()"
                )
            )
            .mappings()
            .one()
        )
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar() == (
            SCHEMA_REVISION
        )
        assert connection.execute(text("SELECT count(*) FROM simulation_accounts")).scalar() == 0
    assert SCHEMA_REVISION == "0046_forward_simulation"
    return result


def _normal_quote(engine, output):
    before = datetime.now(UTC)
    assert before.year == 2026
    metadata = fetch_metadata(date(2026, 1, 1), date(2026, 12, 31))
    received = datetime.now(UTC)
    _save(output, "normal-price-metadata.json", metadata)
    calendar = collection.persist_metadata(engine, metadata, received_at=received)
    eligible = [
        session for session in calendar.sessions if completed_at(session.trading_date) <= received
    ]
    assert eligible
    latest = eligible[-1]
    # The normal provider owns receipt clocks and complete raw source range. A
    # direct normal publisher is not queue/Worker acceptance or a formal run.
    spec = WindowSpec(
        instrument_id="XSHG:510300",
        source_id=collection.SOURCE_ID,
        source_evidence_hash=collection.SOURCE_EVIDENCE_HASH,
        calendar_id=calendar.calendar_id,
        calendar_evidence_hash=calendar.evidence_hash,
        decision_date=latest.trading_date,
        session_close=latest.close_at,
        window_start=completed_at(latest.trading_date),
        window_end=received + timedelta(minutes=5),
        kind="initialization",
        request_key="fund-cash-yield-owned-normal-read",
    )
    ticket = Ticket(str(uuid4()), 1, str(uuid4()), spec, datetime.now(UTC))
    batch = BaoStockProvider(collection.source_evidence(), calendar).fetch(ticket)
    prepared = prepare_batch(batch)
    with Session(engine) as session, session.begin():
        published = commit_observation(
            session, prepared, run_id=ticket.run_id, attempt=1, observed_at=datetime.now(UTC)
        )
    _save(output, "normal-price-batch.json", batch.model_dump(mode="json"))
    return published, batch


@_safe_pg()
def test_normal_sources_to_committed_price_and_cash_yield_get_are_read_only():
    output = (
        Path(__file__).resolve().parents[2]
        / "artifacts"
        / ("fund-cash-yield-live-" + datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ-") + uuid4().hex)
    )
    output.mkdir(exist_ok=False)
    receipt = {"status": "running", "normal_tcp_or_browser": False, "worker_run": False}
    with isolated_process_database(_settings()) as lease:
        engine = create_database_engine(lease.settings)
        try:
            receipt["identity"] = _identity(engine)
            assert receipt["identity"]["database"] == lease.name
            _save(output, "owned-identity.json", receipt["identity"])
            # Use the actual finite collector through the normal publisher, not
            # frozen artifacts, injected clocks or a hand-built source batch.
            bundles = []

            def collect():
                bundle = collect_bounded()
                bundles.append(bundle)
                return bundle

            receipt["source"] = fund_cash_sources.collect_and_publish(engine, collect=collect)
            _save(output, "normal-source-batch.json", assemble(bundles[0]).model_dump(mode="json"))
            published, batch = _normal_quote(engine, output)
            receipt["price_snapshot_id"] = published.snapshot_id
            before = fingerprint(engine)
            assert len(before) == 70
            assert before["platform_security_audit_events"]["count"] == 0
            paths = []
            app = create_app(lease.settings)
            with TestClient(app) as client:
                overview = client.get("/api/v1/instruments/XSHG:510300/overview")
                assert overview.status_code == 200
                assert overview.headers["cache-control"] == "no-store"
                _save(output, "overview.json", overview.content)
                context = overview.json()["view_context"]
                assert context["snapshot_id"] == published.snapshot_id
                for interval in ("3m", "all"):
                    bars = client.get(
                        "/api/v1/instruments/XSHG:510300/bars",
                        params={"view_context": context["id"], "interval": interval},
                    )
                    assert bars.status_code == 200
                    assert bars.headers["cache-control"] == "no-store"
                    assert bars.json()["view_context"] == context
                    assert bars.json()["items"][-1]["id"] == overview.json()["quote"]["id"]
                    _save(output, f"bars-{interval}.json", bars.content)
                path = "/api/v1/instruments/XSHG:510300/cash-yield"
                for _ in range(2):
                    response = client.get(path, params={"view_context": context["id"]})
                    assert response.status_code == 200
                    assert response.headers["cache-control"] == "no-store"
                    body = response.json()
                    assert body["status"] == "ready"
                    assert body["view_context"] == context
                    assert body["price"]["bar_id"] == overview.json()["quote"]["id"]
                    assert body["price"]["close"] == overview.json()["quote"]["close"]
                    assert body["price"]["date"] == batch.decision_date.isoformat()
                    assert body["payment_status"] == "unverified"
                    result = body["result"]
                    assert Fraction(
                        **{k: int(v) for k, v in result["cash_per_unit"].items()}
                    ) == Fraction(123, 1000)
                    expected = Fraction(123, 1000) / Fraction(body["price"]["close"])
                    assert (
                        Fraction(**{k: int(v) for k, v in result["yield_ratio"].items()})
                        == expected
                    )
                    paths.append(
                        {
                            "path": path,
                            "status": response.status_code,
                            "sha256": hashlib.sha256(response.content).hexdigest(),
                        }
                    )
                    _save(output, f"cash-yield-{len(paths)}.json", response.content)
                for params, expected_status in (
                    ({}, 422),
                    ({"view_context": ""}, 422),
                    ({"view_context": "v1:" + "f" * 64 + ":none:1"}, 409),
                    ({"view_context": context["id"], "price": "1"}, 422),
                ):
                    response = client.get(path, params=params)
                    assert response.status_code == expected_status
                    assert response.headers["cache-control"] == "no-store"
                    paths.append(
                        {
                            "path": path,
                            "status": response.status_code,
                            "sha256": hashlib.sha256(response.content).hexdigest(),
                        }
                    )
                    _save(output, f"response-{len(paths)}.json", response.content)
            after = fingerprint(engine)
            assert after == before
            receipt.update(
                status="backend_verified",
                http=paths,
                logical_entries=70,
                read_fingerprint_unchanged=True,
            )
            _save(output, "before-reads.json", before)
            _save(output, "after-reads.json", after)
        finally:
            engine.dispose()
            _save(output, "receipt.json", receipt)
    _save(
        output,
        "owned-context-cleaned.json",
        {"database": lease.name, "context_cleanup_completed": True},
    )
