"""Pure checks for the independent HTTP/download byte oracle; no database or browser."""

import copy
import csv
import io
import json

import pytest
import release_report_export_live_pg as support


@pytest.fixture
def report():
    return {
        "id": "a" * 64,
        "run_id": "a" * 8 + "-" + "b" * 4 + "-" + "c" * 4 + "-" + "d" * 4 + "-" + "e" * 12,
        "kind": "historical_backtest",
        "data_mode": "fixture",
        "release_id": "f" * 8 + "-" + "b" * 4 + "-" + "c" * 4 + "-" + "d" * 4 + "-" + "e" * 12,
        "version": 1,
        "result": {
            "research_quality": "limited",
            "manifest": {"input": {"instrument_id": "TEST:EXPORT", "currency": "CNY"}},
            "series": [
                {
                    "as_of": "2026-01-02T07:00:00+00:00",
                    "known_at": "2026-01-02T07:10:00+00:00",
                    "strategy": {"nav": "0.9999999999999999", "equity": "999999999999.99"},
                    "benchmark": {"nav": "1.0000000000000001", "equity": "999999999999.98"},
                    "strategy_daily_return": None,
                    "benchmark_daily_return": "0.0000000000000001",
                }
            ],
        },
    }


def test_csv_oracle_keeps_exact_decimal_strings_bom_crlf_and_null(report):
    body = support.expected_csv(report)
    assert body.startswith(b"\xef\xbb\xbf") and body.endswith(b"\r\n")
    assert b"\n" not in body.replace(b"\r\n", b"")
    rows = list(csv.DictReader(io.StringIO(body.decode("utf-8-sig"))))
    assert len(rows) == 1 and list(rows[0]) == support.CSV_COLUMNS
    assert rows[0]["strategy_equity"] == "999999999999.99"
    assert rows[0]["strategy_nav"] == "0.9999999999999999"
    assert rows[0]["strategy_return"] == ""
    assert rows[0]["benchmark_return"] == "0.0000000000000001"
    support.check_export(body, report, "csv")


@pytest.mark.parametrize("change", ["money", "nav", "mode", "header", "bom", "newline"])
def test_csv_oracle_rejects_changed_download_bytes(report, change):
    original = support.expected_csv(report)
    replacements = {
        "money": (b"999999999999.99", b"999999999999.98"),
        "nav": (b"0.9999999999999999", b"1.0000000000000000"),
        "mode": (b"fixture", b"real"),
        "header": (b"strategy_nav", b"strategy_price"),
        "bom": (b"\xef\xbb\xbf", b""),
        "newline": (b"\r\n", b"\n"),
    }
    old, new = replacements[change]
    changed = original.replace(old, new)
    assert changed != original
    with pytest.raises(AssertionError):
        support.check_export(changed, report, "csv")


def test_json_oracle_ignores_object_order_but_not_content(report):
    reverse = dict(reversed(list(report.items())))
    support.check_export(json.dumps(reverse).encode(), report, "json")


@pytest.mark.parametrize("change", ["report", "type", "money", "mode", "private"])
def test_json_oracle_rejects_identity_type_or_fact_changes(report, change):
    changed = copy.deepcopy(report)
    if change == "report":
        changed["id"] = "b" * 64
    elif change == "type":
        changed["version"] = True
    elif change == "money":
        changed["result"]["series"][0]["strategy"]["equity"] = "1000000000000.00"
    elif change == "mode":
        changed["data_mode"] = "real"
    else:
        changed["result"]["manifest"]["input"]["bars"] = []
    with pytest.raises(AssertionError):
        support.check_export(json.dumps(changed).encode(), report, "json")


def test_json_oracle_rejects_duplicate_identity_even_when_final_value_matches(report):
    raw = json.dumps(report)
    duplicate = ('{"id":"' + "b" * 64 + '",' + raw[1:]).encode()
    with pytest.raises(AssertionError):
        support.check_export(duplicate, report, "json")


@pytest.mark.parametrize(
    "missing", ["cache-control", "x-content-type-options", "content-disposition", "content-type"]
)
def test_download_header_oracle_rejects_missing_framing(missing):
    fields = {
        "cache-control": "no-store",
        "x-content-type-options": "nosniff",
        "content-disposition": 'attachment; filename="backtest-' + "a" * 64 + '.json"',
        "content-type": "application/json",
    }
    support.export_headers(list(fields.items()), "a" * 64, "json")
    fields.pop(missing)
    with pytest.raises(KeyError):
        support.export_headers(list(fields.items()), "a" * 64, "json")
