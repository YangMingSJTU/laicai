"""One read-only, fixed-watermark history of submitted and no-trade decisions."""

import base64
import binascii
import json
import re

from sqlalchemy import select, text

from laicai.execution import account_views, accounts, decision_jobs, kernel, replay
from laicai.execution.decision_receipt_models import SimulationDecisionReceipt
from laicai.execution.decision_receipts import DecisionReceiptStorageRejected, validate_stored
from laicai.execution.models import SimulationAccount

CONTEXT_FIELDS = {
    "v",
    "database",
    "account_id",
    "scope",
    "limit",
    "binding_hash",
    "account_revision",
    "last_fact_id",
    "state_hash",
    "receipt_sequence",
    "members_hash",
    "members_count",
    "as_of",
}
NOTES = [
    "仅记录实际提交订单或已消费且无需交易的注册观察；无记录不表示当日无需交易。",
    "两类记录共享固定财务和消费回执水位；追加不混入后来结果，刷新才读取新水位。",
    "无需交易不改变余额、持仓或账户修订号；原始行情、完整审批回执和运行清单不公开。",
]


def _encode(value):
    return (
        base64.urlsafe_b64encode(
            json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
        )
        .decode()
        .rstrip("=")
    )


def _decode(value):
    try:
        if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,2048}", value):
            raise ValueError
        decoded = json.loads(
            base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)
        )
        if type(decoded) is not dict or _encode(decoded) != value:
            raise ValueError
        return decoded
    except (ValueError, TypeError, UnicodeError, binascii.Error, RecursionError):
        raise accounts.AccountConflict("INVALID_DECISION_CURSOR", 422) from None


def _hash(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _integer(value):
    return type(value) is int and value >= 0


def _position(item):
    return (item["decision_close"], item["processed_at"], item["kind"], item["id"])


def _cursor(context, position):
    body = {"context": context, "before": list(position)}
    return _encode({**body, "checksum": replay.digest(body)})


def _validate_context(value):
    if (
        type(value) is not dict
        or set(value) != CONTEXT_FIELDS
        or (
            type(value["v"]) is not int
            or value["v"] != 1
            or not isinstance(value["account_id"], str)
            or not 1 <= len(value["account_id"]) <= 36
            or value["scope"] not in ("real", "fixture")
            or type(value["limit"]) is not int
            or not 1 <= value["limit"] <= 20
            or not all(
                _hash(value[name])
                for name in ("database", "binding_hash", "state_hash", "members_hash")
            )
            or not all(
                _integer(value[name])
                for name in ("account_revision", "receipt_sequence", "members_count")
            )
            or (value["last_fact_id"] is None) != (value["account_revision"] == 0)
            or (value["last_fact_id"] is not None and not _hash(value["last_fact_id"]))
        )
    ):
        raise ValueError
    if replay.encode(replay._timestamp(value["as_of"])) != value["as_of"]:
        raise ValueError
    return value


def decode_cursor(value):
    try:
        decoded = _decode(value)
        if set(decoded) != {"context", "before", "checksum"}:
            raise ValueError
        context = _validate_context(decoded["context"])
        before = decoded["before"]
        if (
            type(before) is not list
            or len(before) != 4
            or (
                before[2] not in ("submitted", "no_trade")
                or not _hash(before[3])
                or any(replay.encode(replay._timestamp(at)) != at for at in before[:2])
                or decoded["checksum"] != replay.digest({"context": context, "before": before})
            )
        ):
            raise ValueError
        return context, tuple(before)
    except (ValueError, TypeError, KeyError, OverflowError):
        raise accounts.AccountConflict("INVALID_DECISION_CURSOR", 422) from None


def _database(session):
    bind = session.get_bind()
    engine = getattr(bind, "engine", bind)
    configured = engine.url.database
    if not isinstance(configured, str) or configured != session.scalar(
        text("SELECT current_database()")
    ):
        raise accounts.AccountConflict("DECISION_HISTORY_STORAGE_MISMATCH", 503)
    return replay.digest({"host": engine.url.host, "port": engine.url.port, "database": configured})


def _source(provenance, at, *, expected_mode="fixture", expected_instrument_id=None):
    return {
        **{
            name: provenance[name]
            for name in (
                "snapshot_id",
                "calendar_id",
                "observation_id",
                "source_observed_at",
                "decision_generated_at",
                "input_cutoff",
                "target_weight",
            )
        },
        "registered_observation": account_views._registered_observation(
            provenance,
            submitted_at=replay.encode(at),
            expected_mode=expected_mode,
            expected_instrument_id=expected_instrument_id,
        ),
    }


def project_submit(fact, *, expected_mode="fixture", expected_instrument_id=None):
    provenance = fact.payload["provenance"]
    return {
        "id": fact.id,
        "kind": "submitted",
        "decision_close": replay.encode(replay._timestamp(provenance["decision_close_at"])),
        "processed_at": replay.encode(fact.processed_at),
        "window_id": provenance.get("decision_window_id"),
        "order_id": fact.payload["request"]["order_id"],
        "reason_code": None,
        "account_revision": fact.sequence,
        "source": _source(
            provenance,
            fact.processed_at,
            expected_mode=expected_mode,
            expected_instrument_id=expected_instrument_id,
        ),
    }


def project_no_trade(receipt, *, expected_mode="fixture", expected_instrument_id=None):
    return {
        "id": receipt.id,
        "kind": "no_trade",
        "decision_close": replay.encode(receipt.decision_close),
        "processed_at": replay.encode(receipt.consumed_at),
        "window_id": receipt.window_id,
        "order_id": None,
        "reason_code": receipt.reason_code,
        "account_revision": receipt.account_revision,
        "source": _source(
            receipt.payload["plan"]["provenance"],
            receipt.consumed_at,
            expected_mode=expected_mode,
            expected_instrument_id=expected_instrument_id,
        ),
    }


def load_page(session, account_id, *, scope="real", limit=10, cursor=None):
    """Caller supplies a REPEATABLE READ READ ONLY transaction; never locks a head."""
    try:
        with session.no_autoflush:
            return _load_page(session, account_id, scope=scope, limit=limit, cursor=cursor)
    except DecisionReceiptStorageRejected as error:
        raise accounts.AccountConflict(error.code, error.status) from None
    except accounts.AccountConflict:
        raise
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
        raise accounts.AccountConflict("DECISION_RECEIPT_INVALID") from None


def _load_page(session, account_id, *, scope, limit, cursor):
    if type(limit) is not int or not 1 <= limit <= 20:
        raise accounts.AccountConflict("INVALID_DECISION_CURSOR", 422)
    context, before = decode_cursor(cursor) if cursor is not None else (None, None)
    database = _database(session)
    row = session.get(SimulationAccount, account_id)
    if row is None:
        raise accounts.AccountConflict("ACCOUNT_NOT_FOUND", 404)
    account_views.require_scope(session, scope, row)
    account_views.require_strategy(row)
    # This verifies the complete financial chain, commands, projection and exact
    # current environment without calling accounts._row or acquiring FOR UPDATE.
    _, facts, _ = accounts._reconstruct(session, row)
    checked_at = accounts._clock(facts[-1].processed_at if facts else row.created_at)
    receipts = list(
        session.scalars(
            select(SimulationDecisionReceipt)
            .where(SimulationDecisionReceipt.account_id == account_id)
            .order_by(SimulationDecisionReceipt.sequence)
        )
    )
    if context is None:
        revision = len(facts)
        receipt_sequence = max((item.sequence for item in receipts), default=0)
    else:
        if any(
            context[name] != expected
            for name, expected in {
                "database": database,
                "account_id": account_id,
                "scope": scope,
                "limit": limit,
                "binding_hash": row.binding_hash,
            }.items()
        ):
            raise accounts.AccountConflict("DECISION_HISTORY_CONTEXT_MISMATCH")
        revision, receipt_sequence = context["account_revision"], context["receipt_sequence"]
        if revision > len(facts) or replay._timestamp(context["as_of"]) > checked_at:
            raise accounts.AccountConflict("DECISION_HISTORY_CONTEXT_MISMATCH")
    prefix = facts[:revision]
    prefix_account = replay.replay(
        kernel.Account(
            row.id,
            row.currency,
            row.initial_cash,
            row.created_at,
            desired_state=row.binding["initial_state"],
        ),
        (accounts.fact_dict(fact) for fact in prefix),
        expected_mode=row.data_mode,
        expected_instrument_id=row.instrument_id,
    )
    watermark = {
        "account_revision": revision,
        "last_fact_id": prefix[-1].id if prefix else None,
        "state_hash": replay.account_hash(prefix_account),
        "receipt_sequence": receipt_sequence,
    }
    selected_receipts = [item for item in receipts if item.sequence <= receipt_sequence]
    if receipt_sequence != max((item.sequence for item in selected_receipts), default=0):
        raise accounts.AccountConflict("DECISION_HISTORY_CONTEXT_MISMATCH")
    if context is not None and any(context[name] != value for name, value in watermark.items()):
        raise accounts.AccountConflict("DECISION_HISTORY_CONTEXT_MISMATCH")
    items = [
        project_submit(fact, expected_mode=row.data_mode, expected_instrument_id=row.instrument_id)
        for fact in prefix
        if fact.operation == "submit"
    ]
    for receipt in selected_receipts:
        if receipt.account_revision > revision:
            raise accounts.AccountConflict("DECISION_HISTORY_CONTEXT_MISMATCH")
        validate_stored(session, receipt, row=row, facts=facts)
        items.append(
            project_no_trade(
                receipt, expected_mode=row.data_mode, expected_instrument_id=row.instrument_id
            )
        )
    items.sort(key=_position, reverse=True)
    members = [{"kind": item["kind"], "id": item["id"]} for item in items]
    member_hash = replay.digest(members)
    if context is None:
        context = {
            "v": 1,
            "database": database,
            "account_id": account_id,
            "scope": scope,
            "limit": limit,
            "binding_hash": row.binding_hash,
            **watermark,
            "members_hash": member_hash,
            "members_count": len(items),
            "as_of": replay.encode(checked_at),
        }
    elif context["members_hash"] != member_hash or context["members_count"] != len(items):
        raise accounts.AccountConflict("DECISION_HISTORY_CONTEXT_MISMATCH")
    if before is not None:
        if before not in {_position(item) for item in items}:
            raise accounts.AccountConflict("INVALID_DECISION_CURSOR", 422)
        items = [item for item in items if _position(item) < before]
    page = items[:limit]
    return {
        "account_id": row.id,
        "data_mode": row.data_mode,
        "currency": row.currency,
        "binding_hash": row.binding_hash,
        "checked_at": replay.encode(checked_at),
        "context": _encode(context),
        "watermarks": watermark,
        "items": page,
        "next_cursor": _cursor(context, _position(page[-1])) if len(items) > limit else None,
        "current_schedule": decision_jobs.summary(session, account_id),
        "limitations": [
            *NOTES,
            (
                "TEST 合成机制验收不代表真实证券成交、正式模拟许可或持续后台在线。"
                if row.data_mode == "fixture"
                else "真实数据模拟记录不是实盘成交；读取历史不授予新的执行或导出权限。"
            ),
        ],
    }
