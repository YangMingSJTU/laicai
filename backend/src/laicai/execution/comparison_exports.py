"""Deterministic derivatives of a verified fixed report, never new market reports.

The HTTP adapter must obtain the payload from comparison_service.detail first.
No provider, account ledger, database lookup or clock is accessed here.
"""

import csv
import io
import json
import re
from copy import deepcopy
from dataclasses import dataclass
from typing import Literal

ExportFormat = Literal["csv", "json"]
CONTRACT = "account-comparison-export/v1"
ROLES = ("strategy", "benchmark")
METADATA = (
    "report_id",
    "pair_id",
    "currency",
    "data_mode",
    "start_at",
    "end_at",
    "known_at",
    "published_at",
    "status",
    "reasons",
)
SIDE_FIELDS = (
    "status",
    "valuation_report_id",
    "account_revision",
    "equity",
    "nav",
    "cumulative_return",
    "fees",
    "dividend_net_paid",
    "dividend_tax_paid",
    "reasons",
)
SUMMARY_FIELDS = (
    "start_at",
    "end_at",
    "status",
    "point_count",
    "comparable_points",
    "excess_return",
    "reasons",
)
SUMMARY_SIDE_FIELDS = (
    "start_equity",
    "end_equity",
    "start_nav",
    "end_nav",
    "cumulative_return",
    "period_return",
    "cumulative_fees",
    "period_fees",
    "cumulative_dividend_net_paid",
    "period_dividend_net_paid",
    "cumulative_dividend_tax_paid",
    "period_dividend_tax_paid",
    "reasons",
)
NUMERIC_FIELDS = {
    "point_count",
    "comparable_points",
    "excess_return",
    "account_revision",
    "equity",
    "nav",
    "cumulative_return",
    "fees",
    "dividend_net_paid",
    "dividend_tax_paid",
    *(name for name in SUMMARY_SIDE_FIELDS if name != "reasons"),
}
NOTES = (
    "仅为固定报告的衍生导出，不是原始行情、账户账本或可恢复备份。",
    "fixture 为明确的 TEST 合成验收数据，不代表真实证券业绩或投资建议。",
    "摘要与每日点使用同一 report_id 和精确区间；获知与发布时间沿用原报告。",
    "空值表示缺失或不可比较，不补零、不前向填充、不改用最近可用日期。",
    "NAV 相对原始本金，收益为小数比例；区间不重新设定累计 NAV。",
    "交易费用与分红税分别列示，已影响权益，不再重复扣除。",
    "CSV 文本危险前缀加单引号以防电子表格公式注入；数值保留原精度。",
)


@dataclass(frozen=True)
class ExportedReport:
    content: bytes
    media_type: str
    filename: str


def document(payload):
    """Explicit output allowlist prevents future internal evidence fields leaking."""
    result = {
        "contract": CONTRACT,
        "source_contract": payload["contract"],
        "export_kind": "fixed-report-derivative",
        **{name: deepcopy(payload[name]) for name in METADATA},
        "summary": {name: deepcopy(payload["summary"][name]) for name in SUMMARY_FIELDS},
        "points": [],
        "notes": list(NOTES),
    }
    for role in ROLES:
        result["summary"][role] = {
            name: deepcopy(payload["summary"][role][name]) for name in SUMMARY_SIDE_FIELDS
        }
    for point in payload["points"]:
        result["points"].append(
            {
                **{
                    name: deepcopy(point[name])
                    for name in ("kind", "as_of", "comparable", "reasons")
                },
                **{
                    role: {name: deepcopy(point[role][name]) for name in SIDE_FIELDS}
                    for role in ROLES
                },
            }
        )
    return result


def _cell(value, *, numeric=False):
    if value is None:
        return ""
    if type(value) is bool:
        return "true" if value else "false"
    if type(value) is list:
        value = " | ".join(value)
    text = str(value)
    if numeric and re.fullmatch(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?", text):
        return text
    # CSV quoting alone does not stop spreadsheet evaluation after opening.
    candidate = text.lstrip(" \t\r\n\ufeff")
    if (text and text[0] in "\t\r\n") or (candidate and candidate[0] in "=+-@"):
        return "'" + text
    return text


def _flatten(value, *, prefix=""):
    for name, item in value.items():
        column = prefix + name
        if type(item) is dict:
            yield from _flatten(item, prefix=column + "_")
        else:
            yield column, _cell(item, numeric=name in NUMERIC_FIELDS)


def render(payload, format: ExportFormat = "csv"):
    exported = document(payload)
    if format == "json":
        return ExportedReport(
            json.dumps(exported, ensure_ascii=False, allow_nan=False, indent=2).encode("utf-8"),
            "application/json",
            "comparison-report.json",
        )
    if format != "csv":
        raise ValueError("UNSUPPORTED_COMPARISON_EXPORT_FORMAT")
    fixed = dict(_flatten({key: value for key, value in exported.items() if key != "points"}))
    rows = [{**fixed, **dict(_flatten(point, prefix="point_"))} for point in exported["points"]]
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=list(rows[0]), lineterminator="\r\n")
    writer.writeheader()
    writer.writerows(rows)
    return ExportedReport(
        buffer.getvalue().encode("utf-8-sig"), "text/csv", "comparison-report.csv"
    )
