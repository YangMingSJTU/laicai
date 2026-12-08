"""Public historical reports expose derived accounting, not the sealed source inputs."""

import copy
from dataclasses import fields, replace
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from test_backtest_engine import make_input

from laicai.execution import kernel
from laicai.research.backtest.engine import report_to_dict, run_backtest
from laicai.research.backtests.routes import public_report
from laicai.research.backtests.service import digest

D = Decimal
ACCOUNT_KEYS = ("strategy_account", "benchmark_account")
RAW_KEYS = {
    "bars",
    "dividends",
    "splits",
    "sessions",
    "entitlements",
    "evidence",
    "historical_volume",
    "historical_volume_at",
    "historical_volume_available_at",
    "open",
    "high",
    "low",
    "close",
    "volume",
    "open_price",
    "source_hash",
    "gross_per_share",
    "withholding_rate",
    "record_at",
    "ex_at",
    "pay_at",
}


def keys_recursively(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from keys_recursively(item)
    elif isinstance(value, list):
        for item in value:
            yield from keys_recursively(item)


@pytest.fixture
def dividend_record():
    spec = make_input(("10", "10", "10", "9", "9", "9"))
    dividend = kernel.Dividend(
        "synthetic-dividend",
        spec.instrument_id,
        spec.currency,
        spec.calendar.sessions[2].closes_at + timedelta(hours=1),
        spec.calendar.sessions[3].opens_at,
        spec.calendar.sessions[4].opens_at,
        spec.start_at,
        D("1"),
        D("0.1"),
        D("0.01"),
    )
    result = run_backtest(
        replace(spec, dividends=(dividend,)),
        fixture_evaluator=lambda strategy, closes: D("0.1001") if len(closes) == 2 else None,
    )
    assert result.status == "completed"
    assert len(result.strategy_account.entitlements) == 1
    assert len(result.benchmark_account.entitlements) == 1
    return SimpleNamespace(
        id="a" * 64,
        run_id="fixture-run",
        created_at=spec.end_at,
        payload={
            "kind": "historical_backtest",
            "data_mode": "fixture",
            "result": report_to_dict(result),
        },
    )


def test_public_report_removes_raw_inputs_recursively_but_preserves_derived_accounting(
    dividend_record,
):
    public = public_report(dividend_record)
    result = public["result"]
    original = dividend_record.payload["result"]
    assert not RAW_KEYS.intersection(keys_recursively(public))
    for prefix in ("strategy", "benchmark"):
        assert result[prefix + "_trades"] == original[prefix + "_trades"]
        assert result[prefix + "_positions"] == original[prefix + "_positions"]
        assert result[prefix + "_metrics"] == original[prefix + "_metrics"]
        events = result[prefix + "_account"]["events"]
        assert events == original[prefix + "_account"]["events"]
        assert any(
            event["kind"] == "dividend_payment" and event["cash"] == "900.00" for event in events
        )
        assert result[prefix + "_trades"][0]["quantity"] == "1000"
        assert result[prefix + "_trades"][0]["price"] == "10"
    assert result["series"] == original["series"]
    assert result["series"][2]["strategy"]["receivables"] == "1000.00"
    assert result["series"][2]["strategy"]["payables"] == "100.00"


def test_public_report_does_not_mutate_or_alias_the_frozen_payload(dividend_record):
    before = copy.deepcopy(dividend_record.payload)
    public = public_report(dividend_record)
    assert dividend_record.payload == before
    assert public_report(dividend_record) == public
    public["result"]["strategy_account"]["events"].clear()
    public["result"]["manifest"]["input"]["rules"]["lot_size"] = "999"
    assert dividend_record.payload == before


def test_historical_report_reads_original_rules_shape_without_current_input_decode(
    dividend_record, monkeypatch
):
    from laicai.research.backtest import types

    # Simulate a stored earlier contract shape; do not decode, migrate or relabel it.
    original = dividend_record.payload["result"]
    del original["manifest"]["input"]["rules"]["max_order_quantity"]
    for key in ACCOUNT_KEYS:
        for order in original[key]["orders"]:
            del order["rules"]["max_order_quantity"]
    before = copy.deepcopy(dividend_record.payload)

    def reject_decode(*args, **kwargs):
        raise AssertionError("historical report reading must not decode current input contracts")

    monkeypatch.setattr(types, "input_from_dict", reject_decode)
    public = public_report(dividend_record)["result"]
    assert "max_order_quantity" not in public["manifest"]["input"]["rules"]
    assert public["report_hash"] == original["report_hash"]
    assert public["series"] == original["series"]
    assert dividend_record.payload == before


def test_removed_sources_have_accurate_count_and_hash_summaries(dividend_record):
    public = public_report(dividend_record)["result"]
    original = dividend_record.payload["result"]
    frozen = original["manifest"]["input"]
    for key in ("bars", "dividends", "splits"):
        assert public["manifest"]["input"][key + "_summary"] == {
            "count": len(frozen[key]),
            "sha256": digest(frozen[key]),
        }
    assert public["manifest"]["input"]["calendar"]["sessions_summary"] == {
        "count": len(frozen["calendar"]["sessions"]),
        "sha256": digest(frozen["calendar"]["sessions"]),
    }
    for key in ACCOUNT_KEYS:
        assert public[key]["entitlements_summary"] == {
            "count": 1,
            "sha256": digest(original[key]["entitlements"]),
        }
        assert public[key]["orders"][0]["evidence_summary"] == {
            "present": True,
            "sha256": digest(original[key]["orders"][0]["evidence"]),
        }


def test_missing_open_evidence_remains_missing_in_the_public_report():
    spec = make_input()
    missing = replace(spec.bars[2], open=None, state="missing")
    result = run_backtest(
        replace(spec, bars=(*spec.bars[:2], missing, *spec.bars[3:])),
        fixture_evaluator=lambda strategy, closes: D("0.1001") if len(closes) == 2 else None,
    )
    record = SimpleNamespace(
        id="b" * 64,
        run_id="missing-fixture",
        created_at=spec.end_at,
        payload={"result": report_to_dict(result)},
    )
    public = public_report(record)["result"]
    assert not RAW_KEYS.intersection(keys_recursively(public))
    assert public["status"] == "incomplete"
    assert public["strategy_metrics"]["nav"] is None
    assert public["strategy_trades"] == []
    for key in ACCOUNT_KEYS:
        order = public[key]["orders"][0]
        assert order["status"] == "pending"
        assert order["evidence_summary"] == {"present": False, "sha256": None}
        assert public[key]["entitlements_summary"]["count"] == 0


def test_frozen_account_contract_changes_require_an_export_field_review():
    # The current serializer removes known raw fields. A new kernel field must be
    # classified before it can silently flow through this public boundary.
    assert {field.name for field in fields(kernel.Account)} == {
        "account_id",
        "currency",
        "initial_cash",
        "created_at",
        "events",
        "orders",
        "entitlements",
        "desired_state",
        "issues",
    }
    assert {field.name for field in fields(kernel.Order)} == {
        "request",
        "rules",
        "session",
        "liquidity_cap",
        "status",
        "filled_quantity",
        "cancelled_quantity",
        "reason",
        "execution_price",
        "confirmed_at",
        "evidence",
    }
    assert {field.name for field in fields(kernel.Request)} == {
        "order_id",
        "intent_id",
        "instrument_id",
        "side",
        "quantity",
        "cash_budget",
        "decision_at",
        "data_available_at",
        "submitted_at",
        "historical_volume",
        "historical_volume_at",
        "historical_volume_available_at",
    }
