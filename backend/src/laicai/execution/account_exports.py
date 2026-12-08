"""Read-only, lossless statements of one verified account head.

This is deliberately not a replay input, raw provider export or backup. Frozen
financial code and immutable histories are reused, never rewritten. A caller
must supply the revision it actually read; a concurrent update requires refresh.
"""

import csv
import io
import json
import re
from copy import deepcopy
from dataclasses import dataclass
from typing import Literal

from sqlalchemy.orm import Session

from laicai.execution import account_views, accounts, kernel, replay

ExportFormat = Literal["csv", "json"]
CONTRACT = "account-ledger-export/v1"
ACCOUNT_FIELDS = (
    "id",
    "role",
    "release_id",
    "instrument_id",
    "name",
    "currency",
    "data_mode",
    "revision",
    "created_at",
    "processed_at",
    "initial_cash",
    "desired_state",
    "archived",
    "state_hash",
    "binding_hash",
)
ORDER_FIELDS = (
    "id",
    "intent_id",
    "instrument_id",
    "side",
    "quantity",
    "cash_budget",
    "status",
    "decision_at",
    "submitted_at",
    "cutoff_at",
    "opens_at",
    "confirmation_due_at",
    "filled_quantity",
    "cancelled_quantity",
    "reason",
    "liquidity_cap",
    "execution_price",
    "confirmed_at",
    "commission",
    "tax",
)
EVENT_FIELDS = (
    "event_id",
    "kind",
    "effective_at",
    "booked_at",
    "instrument_id",
    "claim_id",
    "cash",
    "frozen",
    "quantity",
    "cost",
    "receivable",
    "payable",
    "commission",
    "tax",
    "realized_pnl",
    "reason",
)
FACT_FIELDS = (
    "id",
    "sequence",
    "operation",
    "processed_at",
    "event_id",
    "payload_hash",
    "previous_hash",
    "result_hash",
)
REF_FIELDS = (
    "fact_id",
    "sequence",
    "kind",
    "snapshot_id",
    "calendar_id",
    "receipt_id",
    "source_id",
    "input_hash",
    "received_at",
    "observation_id",
    "registered_observation_id",
    "registered_run_id",
    "registered_attempt",
    "registered_instance_revision",
    "registered_input_hash",
    "registered_result_hash",
    "registered_contract_hash",
    "registered_generated_at",
    "registered_recorded_at",
    "registered_valid_until",
)
REGISTERED_REF_FIELDS = {
    "registered_observation_id": "id",
    **{
        "registered_" + name: name
        for name in account_views.REGISTERED_OBSERVATION_FIELDS
        if name != "id"
    },
}
NOTES = (
    "仅为一个账户固定事实水位的账本报表，不是原始行情、完整证据或可恢复备份。",
    "fixture 与 TEST 身份表示合成机制验收，不代表真实证券成交或业绩。",
    "金额、数量与比例使用精确十进制字符串；所有时间为 UTC，空值不补零。",
    "余额是初始本金与事件的投影，现金不等于权益；本报表不计算净值或收益。",
    "事件列为增减量；应收、应付与支付分开记录，分红税不重复计入交易费用。",
    "事件 sequence 是账本顺序；facts.sequence 是操作水位，零事件操作仍保留。",
    "仅导出来源标识和指纹，不含原始价格序列、完整回执、规则绑定或凭据。",
    "CSV 每行 record_type 标明账户、事件、订单、操作、持仓或来源；账户元信息重复。",
    "CSV 文本危险前缀加单引号以防公式注入；金融数值保留原精度。",
)


@dataclass(frozen=True)
class ExportedLedger:
    content: bytes
    media_type: str
    filename: str


def _reference(fact):
    """Only stable identifiers cross this boundary, never arbitrary proof JSON."""
    result = dict.fromkeys(REF_FIELDS)
    result.update(fact_id=fact.id, sequence=fact.sequence)
    payload = fact.payload
    if fact.operation == "submit":
        provenance = payload["provenance"]
        result.update(
            kind="decision",
            snapshot_id=provenance["snapshot_id"],
            calendar_id=provenance["calendar_id"],
            observation_id=provenance["observation_id"],
        )
        registered = account_views._registered_observation(
            provenance, submitted_at=payload["request"]["submitted_at"]
        )
        if registered is not None:
            result.update(
                {target: registered[name] for target, name in REGISTERED_REF_FIELDS.items()}
            )
    elif fact.operation in ("confirm", "action"):
        receipt = payload.get("receipt")
        if receipt is None:
            return None
        result.update(
            kind="confirmation" if fact.operation == "confirm" else "company_action",
            receipt_id=receipt["id"],
            source_id=receipt["source_id"],
            input_hash=receipt["input_hash"],
            received_at=receipt["recorded_at"],
        )
    elif fact.operation == "resume":
        result.update(kind="resume", input_hash=payload["check_id"])
    else:
        return None
    return deepcopy(result)


def document(summary, account, facts):
    """Explicit allowlist on a fully replay-verified head, with no clock or I/O."""
    projection = kernel.project(account)
    exported = {
        "contract": CONTRACT,
        "export_kind": "account-ledger-statement",
        "account": {name: deepcopy(summary[name]) for name in ACCOUNT_FIELDS},
        "balances": {
            "cash": replay.encode(projection.cash),
            "frozen_cash": replay.encode(projection.frozen),
            "available_cash": replay.encode(projection.available_cash),
            "trading_fees": replay.encode(projection.fees),
            "realized_pnl": replay.encode(projection.realized_pnl),
            "positions": replay.encode(projection.positions),
            "receivables": [
                {"claim_id": claim, "amount": replay.encode(amount)}
                for claim, amount in projection.receivables
            ],
            "payables": [
                {"claim_id": claim, "amount": replay.encode(amount)}
                for claim, amount in projection.payables
            ],
        },
        "orders": [
            {name: deepcopy(order[name]) for name in ORDER_FIELDS} for order in summary["orders"]
        ],
        "events": [
            {"sequence": index, **{name: encoded[name] for name in EVENT_FIELDS}}
            for index, encoded in enumerate(replay.encode(account.events), 1)
        ],
        "facts": [
            {name: replay.encode(getattr(fact, name)) for name in FACT_FIELDS} for fact in facts
        ],
        "source_refs": [value for fact in facts if (value := _reference(fact)) is not None],
        "notes": list(NOTES),
    }
    return {"ledger_id": replay.digest(exported), **exported}


def load(session: Session, account_id: str, *, scope: str, expected_revision: int) -> dict:
    if type(expected_revision) is not int or expected_revision < 0:
        raise accounts.AccountConflict("INVALID_ACCOUNT_EXPORT_REVISION", 422)
    # Gates are identical to detail. A download is not authority to open real
    # accounts or to redistribute a provider's data or derived measurements.
    account_views.require_scope(session, scope)
    row = accounts._row(session, account_id)
    account_views.require_scope(session, scope, row)
    account_views.require_strategy(row)
    if scope != "fixture":
        raise accounts.AccountConflict("DERIVED_EXPORT_NOT_ALLOWED", 403)
    if row.revision != expected_revision:
        raise accounts.AccountConflict("REVISION_CONFLICT")
    account, facts, _ = accounts._reconstruct(session, row)
    summary = {
        **accounts._summary(row, account, facts[-1].processed_at if facts else row.created_at),
        "name": account_views._name(session, row),
    }
    return document(summary, account, facts)


_NUMERIC = {
    "sequence",
    "quantity",
    "cash_budget",
    "filled_quantity",
    "cancelled_quantity",
    "liquidity_cap",
    "execution_price",
    "cash",
    "frozen",
    "frozen_cash",
    "available_cash",
    "cost",
    "receivable",
    "payable",
    "commission",
    "tax",
    "trading_fees",
    "realized_pnl",
    "amount",
}


def _cell(value, *, numeric=False):
    if value is None:
        return ""
    if type(value) is bool:
        return "true" if value else "false"
    text = str(value)
    if numeric and re.fullmatch(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?", text):
        return text
    candidate = text.lstrip(" \t\r\n\ufeff")
    if (text and text[0] in "\t\r\n") or (candidate and candidate[0] in "=+-@"):
        return "'" + text
    return text


def render(payload: dict, format: ExportFormat = "csv") -> ExportedLedger:
    if format == "json":
        return ExportedLedger(
            json.dumps(payload, ensure_ascii=False, allow_nan=False, indent=2).encode("utf-8"),
            "application/json",
            "account-ledger.json",
        )
    if format != "csv":
        raise ValueError("UNSUPPORTED_ACCOUNT_EXPORT_FORMAT")
    fixed = {
        "contract": payload["contract"],
        "export_kind": payload["export_kind"],
        "ledger_id": payload["ledger_id"],
        **{
            "account_" + key: _cell(value, numeric=key in ("initial_cash", "revision"))
            for key, value in payload["account"].items()
        },
        "notes": " | ".join(payload["notes"]),
    }
    records = [
        (
            "account",
            {key: value for key, value in payload["balances"].items() if type(value) is str},
        )
    ]
    for kind, values in (
        ("position", payload["balances"]["positions"]),
        ("receivable", payload["balances"]["receivables"]),
        ("payable", payload["balances"]["payables"]),
        ("order", payload["orders"]),
        ("event", payload["events"]),
        ("fact", payload["facts"]),
        ("source_ref", payload["source_refs"]),
    ):
        records.extend((kind, value) for value in values)
    fields = list(fixed) + ["record_type"]
    # Stable schema, including empty sections; never infer columns from a row.
    for names in (
        ("cash", "frozen_cash", "available_cash", "trading_fees", "realized_pnl"),
        ("instrument_id", "quantity", "cost", "claim_id", "amount"),
        ORDER_FIELDS,
        ("sequence", *EVENT_FIELDS),
        FACT_FIELDS,
        REF_FIELDS,
    ):
        for name in names:
            if name not in fields:
                fields.append(name)
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=fields, lineterminator="\r\n")
    writer.writeheader()
    for kind, values in records:
        writer.writerow(
            {
                **fixed,
                "record_type": kind,
                **{key: _cell(value, numeric=key in _NUMERIC) for key, value in values.items()},
            }
        )
    return ExportedLedger(buffer.getvalue().encode("utf-8-sig"), "text/csv", "account-ledger.csv")
