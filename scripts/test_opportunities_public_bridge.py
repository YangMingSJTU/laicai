"""Closed HTTP publication tests; no source, database or live service."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from test_public_monitor_bridge import ORIGIN, assert_headers, bridge, request, serving

pytest_plugins = ["test_public_monitor_bridge"]


def empty():
    return {
        "contract": "opportunities/v1",
        "checked_at": datetime.now(UTC).isoformat(),
        "status": "not_ready",
        "reason_code": "UNCONFIGURED",
        "analysis": None,
        "candidates": [],
    }


def test_new_read_is_anonymous_bounded_and_never_exposes_writes():
    calls = []
    body = bridge.encode(empty())
    reader = SimpleNamespace(read_opportunities=lambda path: calls.append(path) or body)
    with serving(reader) as port:
        code, headers, received = request(port, "/api/v1/opportunities", headers={"Origin": ORIGIN})
        assert code == 200 and received == body
        assert headers["Access-Control-Allow-Origin"] == ORIGIN
        assert_headers(headers)
        assert calls == ["/api/v1/opportunities"]
        for method, path, expected in [
            ("POST", "/api/v1/opportunities", 405),
            ("GET", "/api/v1/opportunities?root=private", 422),
            ("GET", "/api/v1/opportunities/history/../private", 404),
            ("GET", "/api/v1/opportunities/import", 404),
            ("GET", "/api/v1/opportunities/history/" + "A" * 64, 404),
        ]:
            assert request(port, path, method=method)[0] == expected
        assert len(calls) == 1


def test_new_pipeline_retains_both_runtime_and_native_identity_checks(pipeline, monkeypatch):
    reader, holder = pipeline
    value = empty()
    original = bridge.http_get

    def read(port, path):
        if path == "/api/v1/opportunities":
            holder.calls.append((port, path))
            return bridge.encode(value)
        return original(port, path)

    monkeypatch.setattr(bridge, "http_get", read)
    assert reader.read_opportunities("/api/v1/opportunities") == bridge.encode(value)
    assert [path for _, path in holder.calls] == [
        "/api/v1/runtime",
        "/api/v1/opportunities",
        "/api/v1/runtime",
    ]
    assert holder.closed == [True]


def test_dynamic_publication_membership_requires_the_bound_runtime_and_checked_records(monkeypatch):
    from laicai.market import opportunities_runtime

    binding = {"root": "TEST-owned-store", "config_sha256": "a" * 64}
    upstream = SimpleNamespace(effective_document={"opportunities": binding})
    config = {"instrument_ids": ["STOCK:SH.600519", "ETF:SH.510300"]}
    calls = []
    monkeypatch.setattr(
        opportunities_runtime, "load_configuration", lambda *args: calls.append(args)
    )
    monkeypatch.setattr(
        opportunities_runtime, "admitted_quote_ids", lambda root: {"TEST:SH.600001"}
    )
    assert bridge.publication_instruments(config, upstream) == {"TEST:SH.600001"}
    assert calls == [(binding["root"], binding["config_sha256"])]
    with pytest.raises(ValueError):
        bridge.publication_instruments({"instrument_ids": ["STOCK:SH.600000"]}, upstream)


def test_dynamic_membership_failure_does_not_fall_back_to_arbitrary_symbol_ids(monkeypatch):
    from laicai.market import opportunities_runtime

    def failed(*args):
        raise ValueError("changed runtime")

    monkeypatch.setattr(opportunities_runtime, "load_configuration", failed)
    upstream = SimpleNamespace(
        effective_document={"opportunities": {"root": "TEST", "config_sha256": "a" * 64}}
    )
    with pytest.raises(ValueError):
        bridge.publication_instruments({"instrument_ids": []}, upstream)


def test_public_admission_rejects_unknown_fields_old_checked_time_and_private_history():
    value = empty()
    now = datetime.now(UTC)
    config = {"source_id": "tencent-local-monitor-v1", "instrument_ids": []}
    bridge.validate_opportunities(value, "/api/v1/opportunities", config, now)
    for bad in [
        dict(value, secret="private"),
        dict(value, checked_at=(now - timedelta(seconds=11)).isoformat()),
    ]:
        with pytest.raises(ValueError):
            bridge.validate_opportunities(bad, "/api/v1/opportunities", config, now)
    historical = {
        "contract": "opportunities-history/v1",
        "checked_at": now.isoformat(),
        "items": [],
        "has_more": False,
    }
    bridge.validate_opportunities(historical, "/api/v1/opportunities/history", config, now)
    with pytest.raises(ValueError):
        bridge.validate_opportunities(
            dict(historical, local_root="secret"), "/api/v1/opportunities/history", config, now
        )
