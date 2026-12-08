"""Pure formatting of an already admitted prediction export payload."""

import csv
import io
import json
from dataclasses import dataclass
from typing import Literal

ExportFormat = Literal["json", "csv"]


@dataclass(frozen=True)
class ExportedPrediction:
    content: bytes
    media_type: str
    filename: str


def render(payload: dict, format: ExportFormat) -> ExportedPrediction:
    filename = f"prediction-{payload['record']['id']}.{format}"
    if format == "json":
        return ExportedPrediction(
            json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8"),
            "application/json",
            filename,
        )
    if format != "csv":
        raise ValueError("INVALID_PREDICTION_EXPORT_FORMAT")
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer)
    writer.writerow(
        [
            "prediction_id",
            "release_id",
            "instrument_id",
            "kind",
            "data_mode",
            "as_of",
            "start_date",
            "end_date",
            "direction",
            "target_weight",
            "cash_weight",
            "status",
            "evaluation_id",
            "evaluation_version",
            "realized_return",
            "matched",
            "use_review",
            "unit",
        ]
    )
    row = payload["record"]
    evaluation = row["evaluation"] or {}
    writer.writerow(
        [
            row["id"],
            row["release_id"],
            row["instrument_id"],
            row["kind"],
            row["data_mode"],
            payload["as_of"],
            row["start_date"],
            row["end_date"],
            row["direction"],
            row["target_weight"],
            row["cash_weight"],
            row["status"],
            evaluation.get("id"),
            evaluation.get("version"),
            evaluation.get("realized_return"),
            evaluation.get("hit"),
            json.dumps(row["use_review"], sort_keys=True, separators=(",", ":"), ensure_ascii=True),
            payload["unit"],
        ]
    )
    return ExportedPrediction(
        ("\ufeff" + buffer.getvalue()).encode("utf-8"),
        "text/csv; charset=utf-8",
        filename,
    )
