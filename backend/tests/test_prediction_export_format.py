"""Prediction formatter keeps the original JSON and BOM/CRLF CSV wire bytes."""

import copy
import csv
import io
import json

import pytest

from laicai.research.predictions.export import render


@pytest.fixture
def payload():
    return {
        "report_context": "opaque-original-context",
        "as_of": "2026-10-27T08:00:00+00:00",
        "unit": "price_return=ratio;weights=ratio",
        "record": {
            "id": "a" * 64,
            "release_id": "bd8f4134-e911-4158-b05a-6da14cb20273",
            "instrument_id": "TEST:导出",
            "kind": "backfill",
            "data_mode": "fixture",
            "start_date": "2026-10-26",
            "end_date": "2026-10-27",
            "direction": "up",
            "target_weight": "0.9999999999",
            "cash_weight": "0.0000000001",
            "status": "matured",
            "evaluation": {
                "id": "b" * 64,
                "version": "v1",
                "realized_return": "0.000000000000000001",
                "hit": True,
            },
            "use_review": {"review": "仅限合成", "approved": False},
        },
    }


def test_json_is_original_utf8_default_spacing_and_key_order(payload):
    original = copy.deepcopy(payload)
    exported = render(payload, "json")
    assert exported.content == json.dumps(original, ensure_ascii=False, allow_nan=False).encode(
        "utf-8"
    )
    assert "导出".encode() in exported.content
    assert b'"cash_weight": "0.0000000001"' in exported.content
    assert exported.media_type == "application/json"
    assert exported.filename == "prediction-" + "a" * 64 + ".json"
    assert payload == original


@pytest.mark.parametrize("evaluated", [False, True])
def test_csv_keeps_original_columns_decimal_strings_bom_crlf_and_json_cell(payload, evaluated):
    if not evaluated:
        payload["record"]["evaluation"] = None
    original = copy.deepcopy(payload)
    exported = render(payload, "csv")
    header = (
        "prediction_id,release_id,instrument_id,kind,data_mode,as_of,start_date,end_date,"
        "direction,target_weight,cash_weight,status,evaluation_id,evaluation_version,"
        "realized_return,matched,use_review,unit\r\n"
    )
    assert exported.content.startswith(b"\xef\xbb\xbf" + header.encode())
    assert exported.content.endswith(b"\r\n")
    assert exported.content.count(b"\r\n") == 2
    rows = list(csv.reader(io.StringIO(exported.content.decode("utf-8-sig"), newline="")))
    assert rows[1][:12] == [
        "a" * 64,
        "bd8f4134-e911-4158-b05a-6da14cb20273",
        "TEST:导出",
        "backfill",
        "fixture",
        "2026-10-27T08:00:00+00:00",
        "2026-10-26",
        "2026-10-27",
        "up",
        "0.9999999999",
        "0.0000000001",
        "matured",
    ]
    assert rows[1][12:16] == (
        ["b" * 64, "v1", "0.000000000000000001", "True"] if evaluated else ["", "", "", ""]
    )
    assert rows[1][16] == '{"approved":false,"review":"\\u4ec5\\u9650\\u5408\\u6210"}'
    assert rows[1][17] == payload["unit"]
    assert exported.media_type == "text/csv; charset=utf-8"
    assert exported.filename == "prediction-" + "a" * 64 + ".csv"
    assert payload == original


@pytest.mark.parametrize("value", [float("nan"), float("inf")])
def test_original_nonfinite_json_rejection_remains(payload, value):
    payload["record"]["bad"] = value
    with pytest.raises(ValueError):
        render(payload, "json")


def test_no_new_export_format_is_inferred(payload):
    with pytest.raises(ValueError, match="^INVALID_PREDICTION_EXPORT_FORMAT$"):
        render(payload, "xml")
