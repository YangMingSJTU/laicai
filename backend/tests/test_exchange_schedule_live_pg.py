"""One explicitly opted-in real-source/owned-PG/normal-ASGI reference acceptance.

This is not a TCP listener, browser, actual-session calendar or financial grant.
The four normal public source reads happen once, outside database sessions. Raw
originals, payload and original HTTP body bytes remain independently inspectable.
"""

import base64
import hashlib
import os
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from process_database_support import isolated_process_database
from sqlalchemy import text
from sqlalchemy.orm import Session
from test_exchange_schedule_pg import _fingerprint, _safe_pg, _settings, _write_json

from laicai.execution import (
    benchmark_sources,
    corporate_sources,
    readiness_service,
    resume_gate,
    valuation_sources,
)
from laicai.execution.readiness_routes import router
from laicai.market import baostock_prediction_review as prediction_review
from laicai.market import exchange_schedule_collection as collection
from laicai.market import exchange_schedule_contract as contract
from laicai.market import exchange_schedule_read as reader
from laicai.market import exchange_schedule_store as storage
from laicai.market import source_policy
from laicai.market.catalog import candidate_instrument
from laicai.platform.database import create_database_engine
from laicai.platform.health import SCHEMA_REVISION
from laicai.platform.http_safety import HttpSafetyMiddleware
from laicai.research.backtests import service as backtest_service
from laicai.research.predictions import service as prediction_service

FLAGS = (
    "LAICAI_EXCHANGE_SCHEDULE_PG",
    "LAICAI_EXCHANGE_SCHEDULE_LIVE_PG",
    "LAICAI_E2E_DATABASE_ISOLATED",
)
TABLE = "market_exchange_schedule_receipts"
ROOT = Path(__file__).resolve().parents[2]
UNKNOWN = "EXCHANGE_SCHEDULE_LIVE_OUTCOME_UNCONFIRMED"
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in FLAGS),
        reason="Explicit real schedule source, PG and owned TEST isolation flags required",
    ),
]


class LiveOutcomeUnconfirmed(RuntimeError):
    def __init__(self):
        self.code = UNKNOWN
        super().__init__(UNKNOWN)


def _store_once(engine, payload):
    primary = None
    try:
        with Session(engine) as session, session.begin():
            try:
                return storage.store_schedule_reference(session, payload)
            except BaseException as error:
                primary = error
                raise
    except BaseException as error:
        original = primary if primary is not None else error
        if isinstance(original, (KeyboardInterrupt, SystemExit)):
            original.code = UNKNOWN
            raise original from None
        # The test does not infer rollback from a driver/commit/session failure.
        raise LiveOutcomeUnconfirmed() from None


@pytest.fixture
def live_env(record_property):
    output = ROOT / "artifacts" / ("exchange-schedule-live-pg-" + uuid4().hex)
    output.mkdir(exist_ok=False)
    record_property("artifact_directory", str(output))
    descriptor = {}
    with (
        _safe_pg(),
        isolated_process_database(
            _settings(), preserve_on_error_codes=frozenset({UNKNOWN})
        ) as lease,
    ):
        engine = create_database_engine(lease.settings)
        primary = None
        try:
            with engine.connect() as connection:
                descriptor.update(
                    dict(
                        connection.execute(
                            text(
                                "SELECT current_database() AS database,d.oid,"
                                "d.datdba::bigint AS owner,"
                                "shobj_description(d.oid,'pg_database') AS marker "
                                "FROM pg_database d WHERE d.datname=current_database()"
                            )
                        )
                        .mappings()
                        .one()
                    )
                )
                descriptor["schema_revision"] = connection.scalar(
                    text("SELECT version_num FROM public.alembic_version")
                )
                descriptor["table_count"] = connection.scalar(
                    text("SELECT count(*) FROM pg_tables WHERE schemaname='public'")
                )
                descriptor["protection_count"] = connection.scalar(
                    text(
                        "SELECT count(*) FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid "
                        "JOIN pg_namespace n ON n.oid=c.relnamespace "
                        "WHERE n.nspname='public' AND NOT t.tgisinternal"
                    )
                )
                descriptor["sequence_count"] = connection.scalar(
                    text("SELECT count(*) FROM pg_sequences WHERE schemaname='public'")
                )
                assert descriptor["database"] == lease.name
                assert descriptor["schema_revision"] == SCHEMA_REVISION == "0046_forward_simulation"
                assert (
                    descriptor["table_count"],
                    descriptor["protection_count"],
                    descriptor["sequence_count"],
                ) == (69, 106, 13)
            _write_json(output / "resource.json", descriptor)
            initial = _fingerprint(engine)
            _write_json(output / "fingerprint-initial.json", initial)
            yield SimpleNamespace(engine=engine, output=output, initial=initial)
            _write_json(output / "fingerprint-final.json", _fingerprint(engine))
        except BaseException as error:
            primary = error
            raise
        finally:
            try:
                engine.dispose()
            except BaseException:
                if primary is not None:
                    raise primary from None
                raise LiveOutcomeUnconfirmed() from None
    descriptor["owned_database_cleanup_confirmed"] = True
    _write_json(output / "cleanup.json", descriptor)


def _original(path, body):
    with path.open("xb") as target:
        target.write(body)
    return {
        "filename": path.name,
        "byte_length": len(body),
        "sha256": hashlib.sha256(body).hexdigest(),
    }


def _policies():
    provider_counts = {
        "readiness": len(readiness_service.READINESS_PROVIDERS),
        "resume": len(resume_gate.PROVIDERS),
        "benchmark": len(benchmark_sources.PROVIDERS),
        "corporate": len(corporate_sources.PROVIDERS),
        "valuation": len(valuation_sources.PROVIDERS),
    }
    registries = {
        "readiness": readiness_service.TRUSTED_REGISTRY,
        "resume": resume_gate.TRUSTED_REGISTRY,
        "benchmark": benchmark_sources.TRUSTED_REGISTRY,
        "corporate": corporate_sources.TRUSTED_REGISTRY,
    }
    assert all(count == 0 for count in provider_counts.values())
    assert all(
        registry.approvals == () and registry.known_cases == () for registry in registries.values()
    )
    assert valuation_sources.TRUSTED_REGISTRY == ()
    assert corporate_sources.FINALIZATION_APPROVALS == ()
    assert prediction_service.REAL_DERIVED_EXPORT_APPROVALS == set()
    assert source_policy.REAL_PREDICTION_APPROVALS == {
        prediction_review.SOURCE_ID: prediction_review.SOURCE_EVIDENCE_HASH,
    }
    assert all(value is False for value in backtest_service.REAL_EXECUTION_APPROVALS.values())
    return deepcopy(
        {
            "source_research": source_policy.REAL_SOURCE_APPROVALS,
            "source_calendar": source_policy.REAL_CALENDAR_APPROVALS,
            "formal_predictions": source_policy.REAL_PREDICTION_APPROVALS,
            "derived_exports": sorted(prediction_service.REAL_DERIVED_EXPORT_APPROVALS),
            "backtest_execution": backtest_service.REAL_EXECUTION_APPROVALS,
            "financial_provider_counts": provider_counts,
            "financial_registry_approvals": {key: 0 for key in registries},
            "financial_registry_known_cases": {key: 0 for key in registries},
            "valuation_approvals": 0,
            "corporate_finalization_approvals": 0,
        }
    )


def test_actual_sources_store_and_normal_asgi_reference_preserve_readonly_database(live_env):
    env = live_env
    approvals = _policies()
    _write_json(env.output / "policies-initial.json", approvals)
    started_at = datetime.now(UTC)
    payload = collection.collect_reference()  # The single normal real-source call.
    completed_at = datetime.now(UTC)
    assert started_at <= contract.instant(payload["documents"][0]["received_at"])
    assert contract.instant(payload["documents"][-1]["received_at"]) <= completed_at
    original_files = []
    for document in payload["documents"]:
        raw = base64.b64decode(document["body_base64"], validate=True)
        filename = document["kind"] + (
            ".docx" if document["kind"] in {"rules", "deferred"} else ".html"
        )
        proof = _original(env.output / filename, raw)
        assert (proof["byte_length"], proof["sha256"]) == (
            document["byte_length"],
            document["sha256"],
        )
        original_files.append(proof)
    payload_file = _original(env.output / "payload.json", contract.canonical_bytes(payload))
    identity = contract.payload_id(payload)
    assert _store_once(env.engine, payload) == identity
    published = _fingerprint(env.engine)
    assert set(published) == set(env.initial)
    assert {key for key in published if published[key] != env.initial[key]} == {TABLE}
    assert published[TABLE]["count"] == 1
    _write_json(env.output / "fingerprint-published.json", published)
    direct = reader.get_reference(candidate_instrument(), env.engine)
    assert direct["reference"]["evidence_id"] == identity
    assert direct["reference"]["simulation_enabled"] is False
    app = FastAPI()
    app.state.engine = env.engine
    app.add_middleware(HttpSafetyMiddleware)
    app.include_router(router, prefix="/api/v1")
    requests = (
        ("/api/v1/simulations/session-reference?instrument_id=XSHG:510300", "public-response.json"),
        (
            "/api/v1/simulations/session-reference?instrument_id=XSHG:600519",
            "stock-public-response.json",
        ),
        ("/api/v1/simulations/readiness?instrument_id=XSHG:510300", "readiness-response.json"),
        ("/api/v1/simulations/sources?instrument_id=XSHG:510300", "inventory-response.json"),
    )
    bodies = []
    with TestClient(app) as client:
        for path, filename in requests:
            before = datetime.now(UTC)
            response = client.get(path)
            after = datetime.now(UTC)
            proof = _original(env.output / filename, response.content)
            assert response.status_code == 200
            assert response.headers["cache-control"] == "no-store"
            body = response.json()
            assert before <= contract.instant(body["checked_at"]) <= after
            if "reference" in body:
                assert body["reference"] == direct["reference"]
                assert body["reference"]["exception_coverage"] == "unverified"
                assert "body_base64" not in response.text
            else:
                assert body["simulation_enabled"] is False
                assert body["formal_data_ready"] is False
            bodies.append(
                {
                    "request_path": path,
                    "status": response.status_code,
                    "cache_control": response.headers["cache-control"],
                    "started_at": before.isoformat(),
                    "completed_at": after.isoformat(),
                    **proof,
                }
            )
    final = _fingerprint(env.engine)
    assert final == published
    final_approvals = _policies()
    assert final_approvals == approvals
    _write_json(env.output / "policies-final.json", final_approvals)
    _write_json(
        env.output / "receipt.json",
        {
            "contract": "exchange-schedule-live-pg/v1",
            "status": "passed",
            "source_collection_calls": 1,
            "source_started_at": started_at.isoformat(),
            "source_completed_at": completed_at.isoformat(),
            "evidence_id": identity,
            "payload_file": payload_file,
            "original_files": original_files,
            "responses": bodies,
            "all_reads_preserved_published_fingerprint": True,
            "source_and_financial_approvals_unchanged": True,
            "scope": {
                "real_sources": True,
                "postgresql": True,
                "normal_asgi_get": True,
                "tcp_api": False,
                "browser": False,
                "worker": False,
                "actual_opening": False,
                "financial_permission": False,
            },
        },
    )
