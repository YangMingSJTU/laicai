"""Real production-parser subprocess, synthetic DTOs only; never publishes or fetches."""

import importlib.util
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest

SPEC = importlib.util.spec_from_file_location(
    "public_admission_publisher", Path(__file__).with_name("publish_monitor_pages.py")
)
publisher = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(publisher)


def snapshot():
    return {
        "contract": "intraday-monitor/v2",
        "checked_at": "2026-12-07T02:00:02Z",
        "quote_status": "ready",
        "fresh_until": "2026-12-07T02:03:00Z",
        "poll_interval_seconds": 60,
        "source_id": "fixture-contract-only",
        "last_error_code": None,
        "instruments": [
            {
                "instrument_id": "ETF:SH.510300",
                "name": "Synthetic fixture, never published",
                "last_price": "10.25",
                "previous_close": "9.25",
                "quote_at": "2026-12-07T02:00:00Z",
                "received_at": "2026-12-07T02:00:01Z",
                "fresh_until": "2026-12-07T02:03:00Z",
                "snapshot_expires_at": "2026-12-07T02:05:31Z",
                "availability": "snapshot",
                "reason": None,
            }
        ],
        "rules": [],
        "alerts": [],
        "alert_limit": 50,
        "has_more_alerts": False,
        "collection_interval_seconds": 300,
        "time_policy": "five-minute-snapshot/v1",
        "last_success_at": "2026-12-07T02:00:01Z",
        "next_expected_check_at": "2026-12-07T02:05:01Z",
        "snapshot_expires_at": "2026-12-07T02:05:31Z",
        "availability": "scheduled",
    }


def test_nonempty_complete_admission_preserves_zero_rules_and_zero_alerts():
    value = snapshot()
    original = deepcopy(value)
    receipt = publisher.admit_public_monitor(value)
    assert receipt["contract"] == "public-monitor-admission/v1"
    assert receipt["instrument_count"] == 1
    assert receipt["rule_count"] == receipt["alert_count"] == 0
    assert value == original


def snapshot_v3():
    value = snapshot()
    value.update(
        contract="intraday-monitor/v3",
        time_policy="five-minute-snapshot-skew60/v1",
        max_future_skew_seconds=60,
    )
    row = value["instruments"][0]
    row.update(
        quote_at="2026-12-07T02:00:05.400Z",
        fresh_until="2026-12-07T02:03:01Z",
        clock_policy="source-clock-skew-60s/v1",
    )
    row["last_known_quote"] = {
        "price": row["last_price"],
        "previous_close": row["previous_close"],
        "quote_at": row["quote_at"],
        "received_at": row["received_at"],
        "source_id": value["source_id"],
        "clock_policy": row["clock_policy"],
        "fresh_until": row["fresh_until"],
        "snapshot_expires_at": row["snapshot_expires_at"],
    }
    value["fresh_until"] = row["fresh_until"]
    return value


def test_v3_complete_subprocess_admission_preserves_future_source_time():
    value = snapshot_v3()
    before = deepcopy(value)
    receipt = publisher.admit_public_monitor(value)
    assert receipt["monitor_contract"] == "intraday-monitor/v3"
    assert value == before


def test_v3_publisher_preflight_uses_explicit_contract_without_auto_upgrading_v2(monkeypatch):
    from email.message import Message

    headers = Message()
    headers["Access-Control-Allow-Origin"] = publisher.PAGES_ORIGIN
    headers["Cache-Control"] = "no-store"
    value = snapshot_v3()
    health = {"contract": "public-monitor-health/v1", "read_only": True, "status": "alive"}
    monkeypatch.setattr(
        publisher,
        "request_json",
        lambda url, **kwargs: (200, headers, health if url.endswith("/health") else value),
    )
    assert (
        publisher.public_preflight("https://legion2022.tail01ae2e.ts.net")["monitor_admission"][
            "monitor_contract"
        ]
        == "intraday-monitor/v3"
    )
    value["contract"] = "intraday-monitor/v2"
    with pytest.raises(publisher.PublishRejected):
        publisher.public_preflight("https://legion2022.tail01ae2e.ts.net")


def test_public_preflight_rejects_cookie_setting_surface(monkeypatch):
    from email.message import Message

    headers = Message()
    headers["Access-Control-Allow-Origin"] = publisher.PAGES_ORIGIN
    headers["Cache-Control"] = "no-store"
    headers["Set-Cookie"] = "fixture_session=private"
    monkeypatch.setattr(publisher, "request_json", lambda *a, **k: (200, headers, {}))
    with pytest.raises(publisher.PublishRejected, match="PUBLIC_API_CORS_INVALID"):
        publisher.public_preflight("https://legion2022.tail01ae2e.ts.net")


@pytest.mark.parametrize("bad", ["quote_extra", "price_type", "clock", "expiry", "synthetic"])
def test_preflight_complete_production_parser_rejects_nested_bad_payload(bad):
    value = snapshot()
    if bad == "quote_extra":
        value["instruments"][0]["secret"] = "PRIVATE_CANARY"
    elif bad == "price_type":
        value["instruments"][0]["last_price"] = 10.25
    elif bad == "clock":
        value["instruments"][0]["quote_at"] = "2026-12-07T02:00:00+08:00"
    elif bad == "expiry":
        value["instruments"][0]["snapshot_expires_at"] = "2026-12-07T02:05:32Z"
    else:
        value["instruments"][0]["instrument_id"] = "TEST:QUOTE"
    with pytest.raises(publisher.PublishRejected, match="PUBLIC_API_MONITOR_INVALID"):
        publisher.admit_public_monitor(value)


@pytest.mark.parametrize("bad", ["exit", "stderr", "invalid", "timeout"])
def test_unknown_parser_process_never_becomes_a_successful_preflight(monkeypatch, bad):
    def run(*args, **kwargs):
        assert kwargs["timeout"] == 10
        assert not any(key.startswith(("LAICAI_", "VITE_", "GITHUB_")) for key in kwargs["env"])
        if bad == "timeout":
            raise TimeoutError("PRIVATE_CANARY")
        return SimpleNamespace(
            returncode=2 if bad == "exit" else 0,
            stderr=b"PRIVATE_CANARY" if bad == "stderr" else b"",
            stdout=b"invalid",
        )

    monkeypatch.setattr(publisher.subprocess, "run", run)
    with pytest.raises(publisher.PublishRejected) as error:
        publisher.admit_public_monitor(snapshot())
    assert str(error.value) == "PUBLIC_API_MONITOR_INVALID"
