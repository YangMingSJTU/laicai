"""Synthetic, isolated stock-screen evidence. These are not actual recommendations."""

import hashlib
import json
import sqlite3
import threading
from contextlib import contextmanager
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, HTTPServer
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from laicai.market import opportunities_cli as cli
from laicai.market import opportunities_engine as engine
from laicai.market import opportunities_service as service
from laicai.market import opportunities_store as store
from laicai.market.opportunities_contract import (
    InputSnapshot,
    Snapshot,
    UseReview,
    canonical,
    decode,
    digest,
    parse_public_snapshot,
)
from laicai.market.opportunities_projection import monitor_quotes
from laicai.market.opportunities_routes import router

NOW = datetime(2026, 12, 8, 1, tzinfo=UTC)
DOCUMENT = b"TEST evidence only. This document grants no actual provider permissions."


def review(*, decision="approved", public=False, at=NOW):
    return {
        "contract": "opportunities-use-review/v1",
        "source_id": "TEST_SCREEN_SOURCE",
        "decision": decision,
        "local_analysis": decision == "approved",
        "public_display": public,
        "reviewed_at": (at - timedelta(minutes=5)).isoformat(),
        "reviewer": "TEST operator",
        "scope": "stock_daily_screening",
        "note": "Synthetic testing only, not a provider licence or real data.",
        "documents": [
            {
                "name": "test.txt",
                "source_uri": "https://example.invalid/test",
                "sha256": hashlib.sha256(DOCUMENT).hexdigest(),
                "bytes": len(DOCUMENT),
            }
        ],
    }


def source(*, count=1, permission=None, at=NOW):
    permission = permission or review(at=at)
    day = at.date()
    # Explicit TEST session calendar; never used by the product as a market calendar.
    dates = []
    while len(dates) < 61:
        day -= timedelta(days=1)
        if day.weekday() < 5:
            dates.append(day)
    dates.reverse()
    following = at.date()
    while following.weekday() > 4:
        following += timedelta(days=1)
    sessions = [
        {
            "trading_date": d.isoformat(),
            "close_at": datetime(d.year, d.month, d.day, 7, tzinfo=UTC).isoformat(),
        }
        for d in [*dates, following]
    ]
    securities = []
    for index in range(count):
        securities.append(
            {
                "instrument_id": f"TEST:SH.{600001 + index}",
                "name": f"TEST Stock {index}",
                "venue": "SH",
                "code": str(600001 + index),
                "asset_type": "stock",
                "listed_at": "2020-01-01",
                "listed": True,
                "risk_warning": False,
                "suspended": False,
                "status_as_of": dates[-1].isoformat(),
                "status_received_at": (at - timedelta(minutes=2)).isoformat(),
                "bars": [
                    {
                        "trading_date": d.isoformat(),
                        "close": str(Decimal(100) + Decimal(i) / 10),
                        "amount": "30000000",
                        "completed_at": s["close_at"],
                        "received_at": s["close_at"],
                        "is_complete": True,
                    }
                    for i, (d, s) in enumerate(zip(dates, sessions[:-1], strict=True))
                ],
            }
        )
    return {
        "contract": "opportunities-input/v1",
        "data_mode": "test",
        "source_id": permission["source_id"],
        "review_id": digest(UseReview.model_validate(permission).model_dump(mode="json")),
        "universe_id": "TEST_POOL",
        "universe_version": "v1",
        "as_of": dates[-1].isoformat(),
        "cutoff": (at - timedelta(minutes=1)).isoformat(),
        "price_basis": "unadjusted",
        "calendar_verified": True,
        "calendar_source_ref": "TEST explicit sessions only",
        "sessions": sessions,
        "securities": securities,
    }


def monitor(*, value="105", at=NOW, quote_at=None, symbol="TEST:SH.600001"):
    quoted = quote_at or at
    fresh = min(quoted, at) + timedelta(seconds=180)
    expiry = at + timedelta(seconds=330)
    return {
        "contract": "intraday-monitor/v3",
        "checked_at": at.isoformat(),
        "quote_status": "ready",
        "fresh_until": fresh.isoformat(),
        "poll_interval_seconds": 60,
        "source_id": "TEST_SOURCE",
        "last_error_code": None,
        "rules": [],
        "alerts": [],
        "alert_limit": 50,
        "has_more_alerts": False,
        "collection_interval_seconds": 300,
        "time_policy": "five-minute-snapshot-skew60/v1",
        "max_future_skew_seconds": 60,
        "last_success_at": at.isoformat(),
        "next_expected_check_at": (at + timedelta(seconds=300)).isoformat(),
        "snapshot_expires_at": expiry.isoformat(),
        "availability": "scheduled",
        "instruments": [
            {
                "instrument_id": symbol,
                "name": "TEST Stock 0",
                "last_price": value,
                "previous_close": "106",
                "quote_at": quoted.isoformat(),
                "received_at": at.isoformat(),
                "fresh_until": fresh.isoformat(),
                "snapshot_expires_at": expiry.isoformat(),
                "availability": "snapshot",
                "reason": None,
                "clock_policy": "source-clock-skew-60s/v1",
                "last_known_quote": None,
            }
        ],
    }


@pytest.fixture
def prepared(tmp_path):
    root = tmp_path / "owned-test-opportunities"
    store.initialize(root, test=True)
    permission = review()
    service.register_review(
        root, permission, {"test.txt": DOCUMENT}, operator_approved=True, now=NOW
    )
    raw = canonical(source()).encode()
    receipt = service.import_snapshot(root, raw, request_id=str(uuid4()), now=NOW)
    return root, receipt, raw


def test_deterministic_complete_screen_and_five_limit():
    data, permission = source(count=8), review()
    result = engine.calculate(data, permission, created_at=NOW)
    assert result == engine.calculate(data, permission, created_at=NOW)
    assert len(result["candidates"]) == 5
    assert [x["instrument_id"] for x in result["candidates"]] == [
        f"TEST:SH.{600001 + i}" for i in range(5)
    ]
    assert result["analysis"]["coverage"] == {
        "universe_count": 8,
        "evaluated_count": 8,
        "eligible_count": 8,
        "insufficient_count": 0,
        "excluded_count": 0,
    }
    assert result["candidates"][0]["metrics"]["ma20"] == "105.05"
    assert all(x["state"] == "waiting_quote" for x in result["candidates"])


@pytest.mark.parametrize(
    "field,value,reason",
    [
        ("risk_warning", None, "RISK_STATUS_UNKNOWN"),
        ("risk_warning", True, "RISK_WARNING"),
        ("suspended", True, "SUSPENDED"),
        ("listed", False, "NOT_LISTED"),
    ],
)
def test_risk_data_missing_or_excluded_never_recommended(field, value, reason):
    data = source()
    data["securities"][0][field] = value
    result = engine.calculate(data, review(), created_at=NOW)
    assert result["candidates"] == []
    assert result["exclusions"][0]["reason_code"] == reason


@pytest.mark.parametrize(
    "change,reason",
    [
        ("short", "INSUFFICIENT_DATA"),
        ("incomplete", "INSUFFICIENT_DATA"),
        ("future", "INSUFFICIENT_DATA"),
        ("jump", "PRICE_DISCONTINUITY"),
        ("illiquid", "LIQUIDITY_TOO_LOW"),
        ("downtrend", "TREND_NOT_QUALIFIED"),
    ],
)
def test_bad_daily_inputs_never_fall_back(change, reason):
    data = source()
    bars = data["securities"][0]["bars"]
    if change == "short":
        bars.pop(0)
    elif change == "incomplete":
        bars[-1]["is_complete"] = False
    elif change == "future":
        bars[-1]["received_at"] = (NOW + timedelta(seconds=1)).isoformat()
    elif change == "jump":
        bars[-1]["close"] = "200"
    elif change == "illiquid":
        for row in bars:
            row["amount"] = "1"
    else:
        for index, row in enumerate(bars):
            row["close"] = str(106 - Decimal(index) / 10)
    result = engine.calculate(data, review(), created_at=NOW)
    assert not result["candidates"]
    assert result["exclusions"][0]["reason_code"] == reason


def test_unknown_calendar_and_source_review_rejected():
    data = source()
    data["calendar_verified"] = False
    with pytest.raises(ValueError):
        engine.calculate(data, review(), created_at=NOW)
    permission = review(decision="unverified")
    result = engine.calculate(source(permission=permission), permission, created_at=NOW)
    assert not result["candidates"] and result["reason_code"] == "SOURCE_USE_UNVERIFIED"


def test_strict_json_decimal_and_identity():
    with pytest.raises(ValueError):
        decode(b'{"a":1,"a":2}')
    for change in ("float", "identity", "extra", "clock"):
        data = source()
        if change == "float":
            data["securities"][0]["bars"][0]["close"] = 100.0
        elif change == "identity":
            data["securities"][0]["instrument_id"] = "STOCK:SH.600001"
        elif change == "extra":
            data["score"] = 100
        else:
            data["cutoff"] = 100
        with pytest.raises(ValueError):
            InputSnapshot.model_validate(data)


def test_originals_immutable_idempotent_and_get_no_write(prepared):
    root, receipt, raw = prepared
    with service.transaction(root) as conn:
        row = conn.execute("SELECT * FROM analyses").fetchone()
        request_id = row["request_id"]
        original = service._record(conn, row)
        assert store.original(original["input_original"]) == raw
    assert service.import_snapshot(root, raw, request_id=request_id, now=NOW) == receipt
    changed = decode(raw)
    changed["universe_version"] = "v2"
    with pytest.raises(ValueError, match="conflict"):
        service.import_snapshot(root, canonical(changed).encode(), request_id=request_id, now=NOW)
    before = store.path(root).read_bytes()
    assert service.read_snapshot(root, now=NOW)["status"] == "ready"
    assert service.read_history(root, now=NOW)["items"][0]["id"] == receipt["analysis_id"]
    assert store.path(root).read_bytes() == before
    with service.transaction(root, write=True) as conn:
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            conn.execute("DELETE FROM analyses")


def test_clock_regression_cannot_poison_first_observation(prepared):
    root, _, _ = prepared
    before = store.path(root).read_bytes()
    with pytest.raises(ValueError, match="precedes"):
        service.record_monitor(root, None, now=NOW - timedelta(microseconds=1))
    assert store.path(root).read_bytes() == before
    assert service.record_monitor(root, monitor(), now=NOW)["created"] is True
    assert service.read_snapshot(root, now=NOW)["candidates"][0]["state"] == "entry_condition_met"


def test_changed_protection_or_latest_fact_fails_closed(prepared):
    root, _, _ = prepared
    with sqlite3.connect(store.path(root)) as conn:
        conn.execute("DROP TRIGGER protect_analyses_update")
        conn.execute(
            "CREATE TRIGGER protect_analyses_update BEFORE UPDATE ON analyses BEGIN SELECT 1; END"
        )
    with pytest.raises(ValueError, match="schema or protections"):
        service.read_snapshot(root, now=NOW)


def test_future_or_regressed_analysis_import_never_writes(prepared):
    root, _, raw = prepared
    before = store.path(root).read_bytes()
    with pytest.raises(ValueError):
        service.import_snapshot(root, raw, request_id=str(uuid4()), now=NOW - timedelta(seconds=1))
    assert store.path(root).read_bytes() == before


def test_review_requires_explicit_decision_original_and_public_test_gate(prepared, tmp_path):
    root, _, _ = prepared
    assert (
        service.read_snapshot(root, public=True, now=NOW)["reason_code"] == "TEST_DATA_NOT_PUBLIC"
    )
    with pytest.raises(ValueError):
        service.register_review(root, review(), {"test.txt": DOCUMENT}, now=NOW)
    with pytest.raises(ValueError):
        service.register_review(
            root, review(), {"test.txt": b"changed"}, operator_approved=True, now=NOW
        )
    denied = review(decision="denied", at=NOW + timedelta(minutes=6))
    service.register_review(root, denied, {"test.txt": DOCUMENT}, now=NOW + timedelta(minutes=6))
    assert (
        service.read_snapshot(root, now=NOW + timedelta(minutes=6))["reason_code"]
        == "SOURCE_USE_DENIED"
    )
    assert not service.read_history(root, now=NOW + timedelta(minutes=6))["items"]
    other = tmp_path / "real-store"
    store.initialize(other)
    service.register_review(
        other, review(), {"test.txt": DOCUMENT}, operator_approved=True, now=NOW
    )
    with pytest.raises(ValueError, match="separate"):
        service.import_snapshot(
            other, canonical(source()).encode(), request_id=str(uuid4()), now=NOW
        )


def test_success_failure_success_failure_is_ordered_not_globally_deduplicated(prepared):
    root, _, _ = prepared
    observed = monitor()
    receipts = []
    for offset, current in enumerate((observed, None, observed, None)):
        receipts.append(service.record_monitor(root, current, now=NOW + timedelta(seconds=offset)))
    assert all(x["created"] for x in receipts)
    assert len({x["observation_id"] for x in receipts}) == 4
    latest = service.read_snapshot(root, now=NOW + timedelta(seconds=4))
    assert latest["candidates"][0]["state"] == "waiting_quote"
    assert service.record_monitor(root, None, now=NOW + timedelta(seconds=5))["created"] is False
    with service.transaction(root) as conn:
        rows = conn.execute("SELECT * FROM observations ORDER BY seq").fetchall()
        assert len(rows) == 4
        assert store.sealed(rows[-1])["previous_id"] == rows[-2]["id"]


def test_price_projection_deadlines_withdrawal_and_persistent_invalidation(prepared):
    root, _, _ = prepared
    service.record_monitor(root, monitor(value="105"), now=NOW)
    current = service.read_snapshot(root, now=NOW)["candidates"][0]
    assert current["state"] == "entry_condition_met"
    assert current["state_valid_until"] == (NOW + timedelta(seconds=180)).isoformat().replace(
        "+00:00", "Z"
    )
    expired = service.read_snapshot(root, now=NOW + timedelta(seconds=180))["candidates"][0]
    assert expired["state"] == "waiting_quote" and expired["quote"] is None
    assert (
        service.read_snapshot(root, monitor_snapshot=None, now=NOW)["candidates"][0]["quote"]
        is None
    )
    service.record_monitor(
        root, monitor(value="90", at=NOW + timedelta(seconds=1)), now=NOW + timedelta(seconds=1)
    )
    service.record_monitor(
        root, monitor(value="105", at=NOW + timedelta(seconds=2)), now=NOW + timedelta(seconds=2)
    )
    invalid = service.read_snapshot(root, now=NOW + timedelta(seconds=3))["candidates"][0]
    assert invalid["state"] == "invalidated" and invalid["quote"] is None
    service.import_snapshot(
        root, canonical(source()).encode(), request_id=str(uuid4()), now=NOW + timedelta(seconds=4)
    )
    assert (
        service.read_snapshot(root, now=NOW + timedelta(seconds=4))["candidates"][0]["state"]
        == "waiting_quote"
    )


@pytest.mark.parametrize(
    "mutate", ["future", "top-old", "top-expiry", "next", "rules", "historical", "interval-bool"]
)
def test_corrupt_whole_monitor_withdraws_all(mutate):
    value = monitor()
    if mutate == "future":
        value = monitor(quote_at=NOW + timedelta(seconds=60, microseconds=1))
    elif mutate == "top-old":
        value["checked_at"] = (NOW - timedelta(seconds=61)).isoformat()
    elif mutate == "top-expiry":
        value["snapshot_expires_at"] = (NOW - timedelta(seconds=1)).isoformat()
    elif mutate == "next":
        value["next_expected_check_at"] = (NOW + timedelta(seconds=1)).isoformat()
    elif mutate == "rules":
        value["rules"] = [{"secret": "not a rule"}]
    elif mutate == "historical":
        value["instruments"][0]["last_known_quote"] = {"price": "1"}
    else:
        value["poll_interval_seconds"] = True
    assert monitor_quotes(value, ["TEST:SH.600001"], now=NOW)["TEST:SH.600001"]["quote"] is None


def test_exact_future_sixty_and_closed_last_known_not_current():
    assert monitor_quotes(
        monitor(quote_at=NOW + timedelta(seconds=60)), ["TEST:SH.600001"], now=NOW
    )["TEST:SH.600001"]["quote"]
    value = monitor()
    value.update(fresh_until=None, snapshot_expires_at=None)
    row = value["instruments"][0]
    row.update(
        availability="closed", last_price=None, previous_close=None, reason="INTRADAY_CLOSED"
    )
    assert monitor_quotes(value, ["TEST:SH.600001"], now=NOW)["TEST:SH.600001"]["quote"] is None


@pytest.mark.parametrize("change", ["wrong-state", "deadline", "duplicate", "future"])
def test_response_boundary_rejects_forged_current_state(prepared, change):
    root, _, _ = prepared
    value = service.read_snapshot(root, monitor_snapshot=monitor(), now=NOW)
    if change == "wrong-state":
        value["candidates"][0]["quote"]["price"] = "999"
    elif change == "deadline":
        value["candidates"][0]["state_valid_until"] = (NOW + timedelta(seconds=181)).isoformat()
    elif change == "duplicate":
        second = deepcopy(value["candidates"][0])
        second.update(rank=2, instrument_id="TEST:SH.600002")
        value["candidates"].append(second)
    else:
        value["analysis"]["created_at"] = (NOW + timedelta(seconds=1)).isoformat()
    with pytest.raises(ValueError):
        Snapshot.model_validate(value)
    with pytest.raises(ValueError):
        parse_public_snapshot(value, now=NOW)


def test_routes_unconfigured_readonly_configured_and_failure_withdraw(prepared, monkeypatch):
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    client = TestClient(app)
    monkeypatch.setenv("LAICAI_OPPORTUNITIES_ROOT", "ignored-each-request")
    assert client.get("/api/v1/opportunities").json()["reason_code"] == "UNCONFIGURED"
    root, _, _ = prepared
    app.state.opportunities_root = root
    app.state.opportunities_public = False
    app.state.opportunities_monitor_reader = lambda: monitor(at=datetime.now(UTC))
    before = store.path(root).read_bytes()
    response = client.get("/api/v1/opportunities")
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    assert client.post("/api/v1/opportunities", json={}).status_code == 405
    assert client.get("/api/v1/opportunities?url=http://example.com").status_code == 422
    assert client.get("/api/v1/opportunities/history/not-a-hash").status_code == 422
    assert store.path(root).read_bytes() == before


def test_watch_only_saved_monitor_every_sixty_and_failure_persists(prepared, monkeypatch, capsys):
    root, _, _ = prepared
    monkeypatch.setattr(service, "now_utc", lambda: NOW)
    values = iter([(monitor(), canonical(monitor()).encode()), OSError("offline")])
    calls = []

    def reader():
        result = next(values)
        if isinstance(result, Exception):
            raise result
        return result

    def sleep(seconds):
        calls.append(seconds)
        if len(calls) == 2:
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        cli.watch(root, reader=reader, sleeper=sleep)
    assert calls == [60, 60]
    assert cli.MONITOR_URL == "http://127.0.0.1:8062/api/v1/monitor"
    assert service.read_snapshot(root, now=NOW)["candidates"][0]["state"] == "waiting_quote"
    assert len(capsys.readouterr().out.splitlines()) == 2


@contextmanager
def saved_monitor_server(mode):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append(self.path)
            status = 302 if mode == "redirect" else 200
            self.send_response(status)
            self.send_header("Content-Type", "text/html" if mode == "html" else "application/json")
            if mode == "redirect":
                self.send_header("Location", "/unexpected")
            self.end_headers()
            raw = canonical(monitor()).encode()
            if mode == "duplicate":
                raw = b'{"contract":"intraday-monitor/v3","contract":"other"}'
            elif mode == "oversized":
                raw = b"x" * (1024 * 1024 + 1)
            try:
                self.wfile.write(raw)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/api/v1/monitor", requests
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)
        assert not thread.is_alive()


@pytest.mark.parametrize("mode", ["json", "redirect", "html", "duplicate", "oversized"])
def test_fixed_monitor_transport_real_closed_loopback_only(mode, monkeypatch):
    with saved_monitor_server(mode) as (url, requests):
        # This explicit TEST-only URL injection does not alter the production fixed8062 entry.
        monkeypatch.setattr(cli, "MONITOR_URL", url)
        monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
        monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:1")
        if mode == "json":
            value, raw = cli.read_monitor()
            assert value == monitor() and decode(raw) == value
        else:
            with pytest.raises(ValueError):
                cli.read_monitor()
        assert requests == ["/api/v1/monitor"]


def test_cli_finite_test_import_observe_history_restart(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(service, "now_utc", lambda: NOW)
    root, files = tmp_path / "TEST-store", tmp_path / "inputs"
    files.mkdir()
    (files / "test.txt").write_bytes(DOCUMENT)
    (files / "review.json").write_text(canonical(review()), encoding="utf-8")
    (files / "input.json").write_text(canonical(source()), encoding="utf-8")
    (files / "monitor.json").write_text(canonical(monitor()), encoding="utf-8")
    assert cli.main(["init", "--root", str(root), "--test"]) == 0
    assert (
        cli.main(
            [
                "review",
                "--root",
                str(root),
                "--input",
                str(files / "review.json"),
                "--documents",
                str(files),
                "--operator-reviewed-use",
            ]
        )
        == 0
    )
    assert (
        cli.main(
            [
                "import",
                "--root",
                str(root),
                "--input",
                str(files / "input.json"),
                "--request-id",
                str(uuid4()),
            ]
        )
        == 0
    )
    assert cli.main(["observe", "--root", str(root), "--input", str(files / "monitor.json")]) == 0
    assert cli.main(["history", "--root", str(root)]) == 0
    assert cli.main(["read", "--root", str(root)]) == 0
    lines = [json.loads(x) for x in capsys.readouterr().out.splitlines()]
    assert lines[-1]["candidates"][0]["state"] == "entry_condition_met"
    assert lines[-2]["items"][0]["candidate_count"] == 1
    assert not service.read_snapshot(root, public=True, now=NOW)["candidates"]
