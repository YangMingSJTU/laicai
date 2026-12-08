"""Fixed report derivatives preserve decimals, gaps and spreadsheet safety."""

import csv
import io
import json
from copy import deepcopy
from datetime import timedelta

import pytest
from test_comparison import FIRST, fixture_input, reference

from laicai.execution import comparison, replay
from laicai.execution import comparison_exports as exports


def payload(*, missing=False):
    inputs = fixture_input()
    inputs["points"] = [
        {
            "as_of": replay.encode(FIRST),
            "strategy": reference(inputs, "strategy", equity="100000"),
            "benchmark": None
            if missing
            else reference(inputs, "benchmark", equity="114160", fees="20", net="180", tax="20"),
        }
    ]
    return {
        **comparison.evaluate(inputs),
        "report_id": "a" * 64,
        "known_at": replay.encode(FIRST + timedelta(hours=1)),
        "published_at": replay.encode(FIRST + timedelta(hours=1, seconds=1)),
    }


def csv_rows(exported):
    return list(csv.DictReader(io.StringIO(exported.content.decode("utf-8-sig"))))


@pytest.mark.parametrize("missing", [False, True])
def test_json_preserves_exact_summary_points_nulls_and_original_clocks(missing):
    original = payload(missing=missing)
    before = deepcopy(original)
    output = exports.render(original, "json")
    decoded = json.loads(output.content)
    assert decoded["contract"] == "account-comparison-export/v1"
    assert decoded["source_contract"] == "account-comparison/v1"
    assert decoded["export_kind"] == "fixed-report-derivative"
    assert decoded["data_mode"] == "fixture"
    for key in (*exports.METADATA, "summary", "points"):
        assert decoded[key] == original[key]
    assert decoded["notes"] == list(exports.NOTES)
    assert output.filename == "comparison-report.json" and output.media_type == "application/json"
    assert exports.render(original, "json").content == output.content
    assert original == before


@pytest.mark.parametrize("missing", [False, True])
def test_csv_has_one_row_per_same_point_and_exact_summary(missing):
    original = payload(missing=missing)
    output = exports.render(original)
    assert output.content.startswith(b"\xef\xbb\xbf")
    assert output.filename == "comparison-report.csv" and output.media_type == "text/csv"
    rows = csv_rows(output)
    assert len(rows) == len(original["points"])
    for row, point in zip(rows, original["points"], strict=True):
        for name in ("report_id", "pair_id", "start_at", "end_at", "known_at", "published_at"):
            assert row[name] == original[name]
        assert row["point_as_of"] == point["as_of"]
        assert row["summary_excess_return"] == ("" if missing else "-0.1416")
        assert row["summary_status"] == original["status"]
        for role in exports.ROLES:
            for name in ("nav", "equity", "fees", "dividend_net_paid", "dividend_tax_paid"):
                assert row[f"point_{role}_{name}"] == (point[role][name] or "")
            assert row[f"point_{role}_status"] == point[role]["status"]
    if missing:
        assert rows[-1]["point_benchmark_nav"] == ""
        assert "VALUATION_MISSING" in rows[-1]["point_benchmark_reasons"]
        assert rows[-1]["point_comparable"] == "false"


@pytest.mark.parametrize("format", ["csv", "json"])
def test_exact_single_point_range_does_not_rebase_nav_or_rename_report(format):
    original = payload()
    selected = comparison.select_range(original, start_at=original["end_at"])
    output = exports.render(selected, format)
    if format == "json":
        value = json.loads(output.content)
        assert value["points"] == [original["points"][-1]]
        assert value["summary"]["benchmark"]["period_return"] == "0"
        assert value["summary"]["benchmark"]["cumulative_return"] == "0.1416"
        assert value["report_id"] == original["report_id"]
    else:
        rows = csv_rows(output)
        assert len(rows) == 1 and rows[0]["point_benchmark_nav"] == "1.1416"
        assert rows[0]["summary_benchmark_period_return"] == "0"
        assert rows[0]["report_id"] == original["report_id"]


@pytest.mark.parametrize("format", ["csv", "json"])
def test_nested_internal_fields_are_never_exported(format):
    original = payload()
    original["inputs"] = {"sensitive": "SECRET_RAW_INPUT"}
    original["receipts"] = "SECRET_RECEIPT"
    original["points"][-1]["ledger"] = "SECRET_LEDGER"
    original["points"][-1]["benchmark"]["prices"] = "SECRET_PRICES"
    original["summary"]["strategy"]["binding"] = "SECRET_BINDING"
    output = exports.render(original, format)
    assert b"SECRET" not in output.content


@pytest.mark.parametrize(
    "dangerous",
    ["=1+2", "+SUM(1,2)", "-1+2", "@SUM(A1:A2)", "  =1", "\t1", "\r1", "\n1", "\ufeff=1"],
)
def test_textual_cells_have_spreadsheet_formula_protection(dangerous):
    original = payload()
    original["pair_id"] = dangerous
    original["currency"] = dangerous
    original["points"][-1]["benchmark"]["valuation_report_id"] = dangerous
    rows = csv_rows(exports.render(original))
    assert rows[-1]["pair_id"] == "'" + dangerous
    assert rows[-1]["currency"] == "'" + dangerous
    assert rows[-1]["point_benchmark_valuation_report_id"] == "'" + dangerous
    assert rows[-1]["summary_excess_return"] == "-0.1416"


def test_csv_quotes_delimiters_without_inventing_additional_rows():
    original = payload()
    original["currency"] = 'CNY,"label"\ncontinued'
    rows = csv_rows(exports.render(original))
    assert len(rows) == 2 and rows[0]["currency"] == original["currency"]


def test_decimal_strings_are_never_rounded_or_recomputed_during_serialization():
    original = payload()
    exact = "-0.123456789012345678901234567890123456789"
    original["summary"]["excess_return"] = exact
    assert json.loads(exports.render(original, "json").content)["summary"]["excess_return"] == exact
    assert csv_rows(exports.render(original))[0]["summary_excess_return"] == exact


@pytest.mark.parametrize("format", ["xlsx", "CSV", "", None])
def test_unsupported_formats_fail_explicitly(format):
    with pytest.raises(ValueError, match="UNSUPPORTED_COMPARISON_EXPORT_FORMAT"):
        exports.render(payload(), format)


def test_export_module_is_not_added_to_existing_frozen_manifests():
    from laicai.execution import accounts, comparison_service, valuation_service

    for modules in (
        accounts._FROZEN_MODULES,
        comparison_service._MODULES,
        valuation_service._MODULES,
    ):
        assert exports not in modules
