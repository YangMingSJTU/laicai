"""Opt-in GET/PG checks in newly owned databases; no source or listening server.

Only source/writer fixture preparation uses synthetic clocks and rows. Every
HTTP read uses the actual UTC clock and proves RR/RO plus a full fingerprint.
"""

import json
import os
import re
from contextlib import contextmanager
from copy import deepcopy
from datetime import UTC, datetime, timedelta

import pytest
from accept_account_matrix import fingerprint
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlalchemy.orm import Session
from stock_distribution_query_storage_support import query_batch
from test_stock_distribution_queries_pg import FLAGS, _write
from test_stock_distribution_queries_pg import query_env as query_env

from laicai.market import stock_distribution_query_routes as routes
from laicai.market.models import Instrument
from laicai.market.stock_distribution_query_models import StockDistributionQueryReceipt
from laicai.market.stock_distribution_query_read_contract import admit_read, encode_cursor
from laicai.platform.http_safety import HttpSafetyMiddleware, validation_error_response

ID = "XSHG:600519"
PATH = f"/api/v1/instruments/{ID}/stock-distributions"
PRIVATE = "QUERY_HTTP_PRIVATE_SENTINEL"
FROM_TABLE = re.compile(r'\b(?:FROM|JOIN)\s+(?:PUBLIC\.)?"?([A-Z_][A-Z_0-9]*)"?')
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in FLAGS),
        reason="Explicit independent query acceptance and database isolation required",
    ),
]


@pytest.fixture
def query_client(query_env):
    app = FastAPI()
    app.state.engine = query_env.engine
    app.add_middleware(HttpSafetyMiddleware)
    app.add_exception_handler(RequestValidationError, validation_error_response)
    app.include_router(routes.router, prefix="/api/v1")
    # This router-only ASGI app has no main lifespan, background monitor or socket.
    with TestClient(app) as client:
        yield client


@pytest.fixture(scope="session")
def public_query_capture(record_testsuite_property):
    if os.environ.get("LAICAI_STOCK_DISTRIBUTION_QUERY_DTO_CAPTURE") != "1":
        return None

    def record(payload, *, params, database):
        value = {"path": PATH, "query": params or {}, "payload": payload}
        encoded = json.dumps(value, ensure_ascii=True, sort_keys=True, allow_nan=False)
        if database in encoded or any(
            marker in encoded.lower()
            for marker in (
                PRIVATE.lower(),
                "postgresql://",
                "postgresql+psycopg://",
                '"password"',
                '"token"',
            )
        ):
            pytest.fail("QUERY_PUBLIC_DTO_CAPTURE_INVALID", pytrace=False)
        record_testsuite_property("stock_distribution_query_public_dto", encoded)

    return record


@contextmanager
def _readonly_sql(engine):
    statements = []

    def guard(connection, _cursor, statement, _parameters, *_args):
        normalized = " ".join(statement.upper().split())
        assert (
            normalized.startswith(("SELECT ", "SHOW ")) or normalized == "SET TRANSACTION READ ONLY"
        )
        assert not any(
            word in normalized
            for word in (
                "FOR UPDATE",
                "FOR SHARE",
                "PG_ADVISORY",
                "SKIP LOCKED",
                "NEXTVAL",
                "SETVAL",
            )
        )
        assert set(FROM_TABLE.findall(normalized)) <= {
            "ALEMBIC_VERSION",
            "PLATFORM_METADATA",
            "INSTRUMENTS",
            "STOCK_DISTRIBUTION_QUERY_SNAPSHOTS",
            "STOCK_DISTRIBUTION_QUERY_RECEIPTS",
        }
        health = normalized == "SELECT 1" or normalized.startswith(
            (
                "SELECT TO_REGCLASS(",
                "SELECT VERSION_NUM FROM ALEMBIC_VERSION",
                "SELECT VALUE FROM PLATFORM_METADATA",
            )
        )
        if normalized.startswith("SELECT ") and not health:
            assert connection.get_isolation_level() == "REPEATABLE READ"
            assert connection.exec_driver_sql("SHOW transaction_read_only").scalar_one() == "on"
        statements.append(normalized)

    event.listen(engine, "before_cursor_execute", guard)
    try:
        yield statements
    finally:
        event.remove(engine, "before_cursor_execute", guard)


def _get(client, env, *, params=None, status=200, code=None, path=PATH, capture=None):
    before = fingerprint(env.engine)
    with _readonly_sql(env.engine) as statements:
        response = client.get(path, params=params)
    assert response.status_code == status
    assert response.headers["cache-control"] == "no-store"
    assert fingerprint(env.engine) == before
    assert env.engine.url.database not in response.text
    assert not any(
        marker in response.text for marker in (PRIVATE, "postgresql://", "postgresql+psycopg://")
    )
    payload = response.json()
    if code is not None:
        assert payload["detail"]["code"] == code
    if status == 200:
        # checked_at is produced by the real read, not the writer fixture clock.
        checked = datetime.fromisoformat(payload["checked_at"])
        assert abs((datetime.now(UTC) - checked).total_seconds()) < 30
        admit_read(payload, now=checked)
        assert any("CURRENT_DATABASE()" in statement for statement in statements)
        if capture:
            capture(payload, params=params, database=env.engine.url.database)
    return payload


def _walk(client, env, *, first=None, limit=5, capture=None):
    page = first or _get(client, env, params={"limit": str(limit)}, capture=capture)
    initial = page
    items = list(page["items"])
    while page["next_cursor"] is not None:
        page = _get(
            client,
            env,
            params={"limit": str(limit), "cursor": page["next_cursor"]},
            capture=capture,
        )
        assert page["snapshot"] == initial["snapshot"]
        assert page["receipt"] == initial["receipt"]
        assert page["context"]["offset"] == len(items)
        items.extend(page["items"])
    assert len(items) == initial["snapshot"]["total_reported"]
    assert [row["position"] for row in items] == list(range(1, len(items) + 1))
    return initial, items


def test_http_empty_full_pages_same_fact_later_receipt_and_current_changed_head(
    query_env, query_client, public_query_capture
):
    empty = _get(query_client, query_env, capture=public_query_capture)
    assert empty["data_mode"] == "unavailable" and empty["quality"]["status"] == "not_collected"
    with Session(query_env.engine) as session:
        before_identity = deepcopy(session.get(Instrument, ID).capabilities)
    first = _write(query_env, query_batch())
    page = _get(query_client, query_env, params={"limit": "5"}, capture=public_query_capture)
    assert len(page["items"]) == 5
    assert page["context"]["snapshot_id"] == first["snapshot_id"]
    # Insert a newer receipt between pages, even though its semantic facts match.
    later = _write(query_env, query_batch(seconds=60))
    _, old_items = _walk(query_client, query_env, first=page, capture=public_query_capture)
    assert len(old_items) == 9 and page["context"]["receipt_id"] == first["receipt_id"]
    latest, _ = _walk(query_client, query_env, capture=public_query_capture)
    assert latest["context"]["snapshot_id"] == first["snapshot_id"]
    assert latest["context"]["receipt_id"] == later["receipt_id"] != first["receipt_id"]
    assert latest["snapshot"] == page["snapshot"]
    changed = _write(query_env, query_batch(seconds=120, changed=True))
    changed_page, changed_items = _walk(query_client, query_env, capture=public_query_capture)
    assert changed_page["context"]["snapshot_id"] == changed["snapshot_id"] != first["snapshot_id"]
    assert changed_items[0]["gross_cash_per_share"] == "2.50000"
    for item in changed_items:
        assert item["status"] == "reported"
        assert item["implementation_status"] == item["payment_status"] == "unverified"
    with Session(query_env.engine) as session:
        assert session.get(Instrument, ID).capabilities == before_identity
        assert before_identity["distributions"]["status"] == "disabled"


def test_http_maximum_forty_records_are_real_pages_and_limit_is_pinned(query_env, query_client):
    _write(query_env, query_batch(total=40))
    first = _get(query_client, query_env, params={"limit": "5"})
    assert len(first["items"]) == 5
    assert all(
        "records" not in page for turn in first["receipt"]["rounds"] for page in turn["pages"]
    )
    _get(
        query_client,
        query_env,
        params={"limit": "20", "cursor": first["next_cursor"]},
        status=409,
        code="STOCK_DISTRIBUTION_QUERY_CONTEXT_MISMATCH",
    )
    _, rows = _walk(query_client, query_env, first=first)
    assert len(rows) == 40


def test_http_withdrawal_bad_queries_and_unknown_anchor_never_create_authority(
    query_env, query_client
):
    _write(query_env, query_batch())
    _get(
        query_client,
        query_env,
        path=PATH.replace(ID, "XSHG:510300"),
        status=404,
        code="INSTRUMENT_NOT_FOUND",
    )
    _get(
        query_client,
        query_env,
        params={"limit": "5", "refresh": "1"},
        status=422,
        code="INVALID_STOCK_DISTRIBUTION_QUERY",
    )
    cursor = encode_cursor(snapshot_id="e" * 64, receipt_id="f" * 64, limit=5, offset=5)
    _get(
        query_client,
        query_env,
        params={"cursor": cursor},
        status=409,
        code="STOCK_DISTRIBUTION_QUERY_CONTEXT_MISMATCH",
    )
    with Session(query_env.engine) as session, session.begin():
        identity = session.get(Instrument, ID)
        identity.capabilities = {
            **identity.capabilities,
            "profile": {**identity.capabilities["profile"], "status": "disabled"},
        }
    _get(query_client, query_env, status=403, code="STOCK_DISTRIBUTION_QUERY_DISABLED")


def test_http_bad_latest_receipt_rejects_without_fallback_but_explicit_valid_history_is_fixed(
    query_env, query_client
):
    first = _write(query_env, query_batch())
    valid_page = _get(query_client, query_env)
    # Corruption fixture is a new INSERT, never bypassing immutable history guards.
    candidate = query_batch(seconds=60)
    with Session(query_env.engine) as session, session.begin():
        session.add(
            StockDistributionQueryReceipt(
                id="e" * 64,
                snapshot_id=first["snapshot_id"],
                instrument_id=ID,
                ordinal=2,
                started_at=candidate.started_at,
                completed_at=candidate.completed_at,
                recorded_at=candidate.completed_at + timedelta(seconds=1),
                payload=candidate.model_dump(mode="json"),
            )
        )
    _get(query_client, query_env, status=503, code="STOCK_DISTRIBUTION_QUERY_RECEIPT_MISMATCH")
    pinned = _get(query_client, query_env, params={"cursor": valid_page["next_cursor"]})
    assert pinned["context"]["receipt_id"] == first["receipt_id"]
