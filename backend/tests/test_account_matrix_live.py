"""Opt-in cold, read-only arithmetic audit of the retained TEST matrix.

The oracle below does not import fixture arithmetic, registered evaluators,
order planners or financial kernels. It covers this declared all-buy case,
not real-market execution, other fees, trading calendars or FX conversion.
"""

import json
import os
from datetime import datetime
from decimal import ROUND_FLOOR, Decimal, localcontext

import pytest
from accept_account_matrix import BASELINE, MANIFEST, checked_engine, fingerprint, validate_manifest
from accept_comparison_ui import read_only_app
from fastapi.testclient import TestClient
from sqlalchemy import text

from laicai.platform.config import Settings

pytestmark = pytest.mark.integration
D = Decimal
EXPECTED = {
    "CNY-dual-ma": ("700", "29930", "70", "117430"),
    "CNY-price-momentum": ("300", "69970", "30", "107470"),
    "USD-dual-ma": ("500", "5485.5", "14.5", "21485.5"),
    "USD-price-momentum": ("200", "14194.2", "5.8", "20594.2"),
}


def test_retained_matrix_cold_api_matches_independent_decimal_recalculation():
    if os.environ.get("LAICAI_ACCOUNT_MATRIX_LIVE_E2E") != "1":
        pytest.skip("Requires explicit retained account-matrix TEST acceptance")
    settings = Settings()
    engine = checked_engine(settings)
    try:
        manifest = validate_manifest(json.loads(MANIFEST.read_text(encoding="utf-8")))
        baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
        assert fingerprint(engine) == baseline
        snapshot_ids = {}
        with TestClient(read_only_app(settings)) as client:
            for item in manifest["items"]:
                endpoint = f"/api/v1/simulations/accounts/{item['strategy_account_id']}"
                response = client.get(endpoint, params={"scope": "fixture"})
                assert response.status_code == 200
                account = response.json()
                assert account["currency"] == item["currency"]
                assert account["instrument_id"] == item["instrument_id"]
                with engine.connect() as connection:
                    connection.execute(text("SET TRANSACTION READ ONLY"))
                    release = connection.execute(
                        text("SELECT config, version FROM strategy_releases WHERE id = :id"),
                        {"id": item["release_id"]},
                    ).one()
                    snapshot_id = account["source_context"][0]["snapshot_id"]
                    bars = connection.execute(
                        text(
                            "SELECT b.close, b.currency, b.instrument_id FROM snapshot_bars s "
                            "JOIN bar_revisions b ON b.id=s.bar_id "
                            "WHERE s.snapshot_id=:id ORDER BY s.position"
                        ),
                        {"id": snapshot_id},
                    ).all()
                    final_price = connection.scalar(
                        text(
                            "SELECT close FROM bar_revisions WHERE instrument_id=:id "
                            "ORDER BY trading_date DESC LIMIT 1"
                        ),
                        {"id": item["instrument_id"]},
                    )
                config = release.config
                assert account["strategy_release"]["version"] == release.version
                assert account["strategy_release"]["algorithm_id"] == config["algorithm_id"]
                assert config["algorithm_id"] == item["algorithm_id"]
                assert config["instrument_ids"] == [item["instrument_id"]]
                assert len(bars) == 21
                assert all(
                    row.currency == item["currency"] and row.instrument_id == item["instrument_id"]
                    for row in bars
                )
                snapshot_ids[item["key"]] = snapshot_id
                closes = [row.close for row in bars]
                with localcontext() as context:
                    context.prec = 60
                    parameters = config["parameters"]
                    if item["algorithm_id"] == "dual-ma":
                        fast, slow = parameters["fast_period"], parameters["slow_period"]
                        bullish = sum(closes[-fast:]) / fast > sum(closes[-slow:]) / slow
                    else:
                        lookback = parameters["lookback"]
                        bullish = closes[-1] / closes[-lookback - 1] - 1 > D(
                            parameters["threshold_ratio"]
                        )
                    assert bullish
                    target = D(config["risk"]["max_position_weight"])
                    assert D(account["source_context"][0]["target_weight"]) == target
                    rules = account["rules"]
                    assert (
                        rules["minimum_fee"]
                        == rules["buy_tax_rate"]
                        == rules["slippage_bps"]
                        == "0"
                    )
                    lot, rate = D(rules["lot_size"]), D(rules["buy_fee_rate"])
                    initial_cash = D(account["initial_cash"])
                    quantity = (
                        initial_cash * target / (closes[-1] * (1 + rate)) / lot
                    ).to_integral_value(rounding=ROUND_FLOOR) * lot
                    order = account["orders"][0]
                    assert order["status"] == "filled"
                    price = D(order["execution_price"])
                    fees = (quantity * price * rate).quantize(D(rules["money_quantum"]))
                    cash = initial_cash - quantity * price - fees
                    report_response = client.get(
                        f"{endpoint}/comparison-reports/{item['current_report_id']}",
                        params={"scope": "fixture"},
                    )
                    assert report_response.status_code == 200
                    report = report_response.json()
                    assert report["currency"] == item["currency"]
                    assert report["status"] == "complete"
                    assert final_price == (D("125") if item["currency"] == "CNY" else D("32"))
                    equity = cash + quantity * final_price
                    assert (quantity, cash, fees, equity) == tuple(map(D, EXPECTED[item["key"]]))
                    assert D(order["quantity"]) == D(order["filled_quantity"]) == quantity
                    assert D(account["cash"]) == cash
                    assert D(account["fees"]) == fees
                    assert D(report["summary"]["strategy"]["end_equity"]) == equity
                    assert D(report["summary"]["strategy"]["period_return"]) == (
                        equity / initial_cash - 1
                    )
                assert datetime.fromisoformat(order["submitted_at"]) > datetime.fromisoformat(
                    account["created_at"]
                )
                assert datetime.fromisoformat(report["known_at"]) >= datetime.fromisoformat(
                    account["processed_at"]
                )
                exports = []
                for _ in range(2):
                    result = client.get(
                        f"{endpoint}/export",
                        params={
                            "scope": "fixture",
                            "format": "json",
                            "expected_revision": account["revision"],
                        },
                    )
                    assert result.status_code == 200
                    assert result.json()["ledger_id"] == item["ledger_id"]
                    exports.append(result.content)
                assert exports[0] == exports[1]
        assert snapshot_ids["CNY-dual-ma"] == snapshot_ids["CNY-price-momentum"]
        assert snapshot_ids["USD-dual-ma"] == snapshot_ids["USD-price-momentum"]
        assert snapshot_ids["CNY-dual-ma"] != snapshot_ids["USD-dual-ma"]
        assert fingerprint(engine) == baseline
    finally:
        engine.dispose()
