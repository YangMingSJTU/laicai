"""Closed synthetic history publication, never a real source/display permission."""

from copy import deepcopy
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from laicai.market.opportunities_charts import moving_average
from laicai.market.opportunities_contract import digest
from test_public_monitor_bridge import ORIGIN, assert_headers, bridge, request, serving

pytest_plugins = ["test_public_monitor_bridge"]

IDENTITY = "a" * 64
PATH = f"/api/v1/opportunities/{IDENTITY}/charts"


def fixture():
    now = datetime.now(UTC)
    dates = [(now - timedelta(days=61 - index)).date().isoformat() for index in range(61)]
    closes = [str(Decimal(100) + Decimal(index) / 10) for index in range(61)]
    symbol = "STOCK:SH.600001"
    return {
        "contract": "opportunity-charts/v1",
        "checked_at": now.isoformat(),
        "analysis_id": IDENTITY,
        "input_hash": "b" * 64,
        "as_of": dates[-1],
        "input_cutoff": (now - timedelta(minutes=1)).isoformat(),
        "source_id": "TEST-chart-source",
        "price_basis": "unadjusted",
        "public_eligible": True,
        "items": [
            {
                "candidate_id": digest({"analysis_id": IDENTITY, "instrument_id": symbol}),
                "instrument_id": symbol,
                "name": "TEST closed chart",
                "reference_close": closes[-1],
                "ma20": moving_average(closes[-20:]),
                "ma60": moving_average(closes[-60:]),
                "bars": [
                    {
                        "trading_date": date,
                        "close": close,
                        "amount": "30000000",
                        "ma20": None
                        if index < 19
                        else moving_average(closes[index - 19 : index + 1]),
                    }
                    for index, (date, close) in enumerate(zip(dates, closes, strict=True))
                ],
            }
        ],
    }


def test_chart_path_is_exact_and_cannot_expose_writes():
    calls = []
    body = bridge.encode(fixture())
    reader = SimpleNamespace(read_opportunities=lambda path: calls.append(path) or body)
    with serving(reader) as port:
        status, headers, received = request(port, PATH, headers={"Origin": ORIGIN})
        assert status == 200 and received == body
        assert headers["Access-Control-Allow-Origin"] == ORIGIN
        assert_headers(headers)
        for method, path, expected in [
            ("POST", PATH, 405),
            ("GET", PATH + "?symbols=all", 422),
            ("GET", PATH + "/", 404),
            ("GET", PATH.replace(IDENTITY, IDENTITY.upper()), 404),
            ("GET", "/api/v1/opportunities/all/charts", 404),
            ("GET", "/api/v1/opportunities/../../private/charts", 404),
        ]:
            assert request(port, path, method=method)[0] == expected
        assert calls == [PATH]


def test_chart_admission_is_bound_and_independent_of_current_quote_membership():
    value = fixture()
    config = {"source_id": "tencent-local-monitor-v1", "instrument_ids": []}
    now = datetime.now(UTC)
    bridge.validate_opportunities(value, PATH, config, now, instrument_ids=set())
    bad_values = [
        dict(value, local_root="private"),
        dict(value, analysis_id="c" * 64),
        dict(value, public_eligible=False),
        dict(value, checked_at=(now - timedelta(seconds=11)).isoformat()),
    ]
    bad = deepcopy(value)
    bad["items"][0]["bars"][19]["ma20"] = "999"
    bad_values.append(bad)
    for bad in bad_values:
        with pytest.raises(ValueError):
            bridge.validate_opportunities(bad, PATH, config, now)


def test_chart_pipeline_preserves_runtime_checks_and_rechecks_withdrawal(pipeline, monkeypatch):
    reader, holder = pipeline
    value = fixture()
    original = bridge.http_get
    checks = []

    def read(port, path):
        if path == PATH:
            holder.calls.append((port, path))
            return bridge.encode(value)
        return original(port, path)

    def permitted(*_):
        checks.append(True)
        return True

    monkeypatch.setattr(bridge, "http_get", read)
    monkeypatch.setattr(bridge, "historical_publication_enabled", permitted)
    assert reader.read_opportunities(PATH) == bridge.encode(value)
    assert [path for _, path in holder.calls] == ["/api/v1/runtime", PATH, "/api/v1/runtime"]
    assert checks == [True, True]
    assert holder.closed == [True]
    permitted_calls = iter([True, False])
    monkeypatch.setattr(bridge, "historical_publication_enabled", lambda *_: next(permitted_calls))
    with pytest.raises(ValueError):
        reader.read_opportunities(PATH)
    assert holder.closed == [True, True]
