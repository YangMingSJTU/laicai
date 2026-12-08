"""Same-snapshot display evidence with explicit first/latest source-clock anchors."""

import hashlib
import json
import re
from copy import deepcopy
from datetime import UTC, datetime, timedelta

from laicai.market import stock_share_evidence_store as storage
from laicai.market.stock_share_evidence_contract import (
    INSTRUMENT_ID,
    MAX_ORDINAL,
    StockShareEvidenceProjection,
    database_stamp,
    public_evidence,
    received_ticks,
)

CONTRACT = "stock-share-evidence-read/v1"
SEMANTIC_CONTRACT = "stock-share-evidence-semantic/v1"
_HASH = re.compile(r"[0-9a-f]{64}\Z", re.ASCII)
_KEYS = {
    "contract",
    "instrument_id",
    "checked_at",
    "state",
    "snapshot_id",
    "source_clock_basis",
    "first_receipt",
    "latest_receipt",
    "evidence",
    "semantic_input",
}
_RECEIPT_KEYS = {
    "id",
    "ordinal",
    "recorded_at",
    "started_at",
    "completed_at",
    "document_received_at",
}


def utc_now():
    return datetime.now(UTC)


def _require(value):
    if not value:
        raise storage.StockShareEvidenceStorageRejected("PAYLOAD_INVALID")


def _database_clock(value):
    _require(type(value) is str)
    try:
        parsed = datetime.fromisoformat(value)
        _require(parsed.utcoffset() == timedelta(0) and database_stamp(parsed) == value)
        return parsed
    except (ValueError, TypeError):
        raise storage.StockShareEvidenceStorageRejected("TIME_INVALID") from None


def semantic_input(evidence):
    facts = {key: deepcopy(evidence[key]) for key in ("cancellation", "report")}
    for fact in facts.values():
        fact.pop("received_at")
    return {"contract": SEMANTIC_CONTRACT, "instrument_id": INSTRUMENT_ID, "facts": facts}


def _same_json(actual, expected):
    # Python equality alone equates 1 with 1.0/True; JSON types are part of the seal.
    _require(type(actual) is type(expected))
    if type(expected) is dict:
        _require(set(actual) == set(expected))
        for key in expected:
            _same_json(actual[key], expected[key])
    elif type(expected) is list:
        _require(len(actual) == len(expected))
        for left, right in zip(actual, expected, strict=True):
            _same_json(left, right)
    else:
        _require(actual == expected)


def _receipt(value, *, checked_at):
    _require(type(value) is dict and set(value) == _RECEIPT_KEYS)
    _require(type(value["id"]) is str and _HASH.fullmatch(value["id"]))
    _require(type(value["ordinal"]) is int and 1 <= value["ordinal"] <= MAX_ORDINAL)
    recorded = _database_clock(value["recorded_at"])
    _require(recorded <= checked_at)
    clocks = value["document_received_at"]
    _require(type(clocks) is dict and set(clocks) == {"board", "interim"})
    sequence = [value["started_at"], clocks["board"], clocks["interim"], value["completed_at"]]
    ticks = [received_ticks(clock) for clock in sequence]
    _require(all(left <= right for left, right in zip(ticks, ticks[1:], strict=False)))
    _require(ticks[-1] - ticks[0] <= 50 * 10_000_000)
    _require(0 <= received_ticks(recorded) - ticks[-1] <= 300 * 10_000_000)
    return value


def admit_read(value):
    """Validate our complete public DTO, never a private receipt-hash reconstruction."""
    try:
        _require(type(value) is dict and set(value) == _KEYS)
        _require(value["contract"] == CONTRACT and value["instrument_id"] == INSTRUMENT_ID)
        _require(value["source_clock_basis"] == "latest_receipt")
        checked = _database_clock(value["checked_at"])
        fields = ("snapshot_id", "first_receipt", "latest_receipt", "evidence", "semantic_input")
        if value["state"] == "not_collected":
            _require(all(value[field] is None for field in fields))
        else:
            _require(value["state"] == "stored")
            _require(type(value["snapshot_id"]) is str and _HASH.fullmatch(value["snapshot_id"]))
            first = _receipt(value["first_receipt"], checked_at=checked)
            latest = _receipt(value["latest_receipt"], checked_at=checked)
            _require(first["ordinal"] <= latest["ordinal"])
            _require(received_ticks(first["recorded_at"]) <= received_ticks(latest["recorded_at"]))
            if first["id"] == latest["id"]:
                _require(first == latest)
            else:
                _require(first["ordinal"] < latest["ordinal"])
                _require(
                    received_ticks(first["recorded_at"]) < received_ticks(latest["recorded_at"])
                )
                _require(
                    received_ticks(first["completed_at"]) < received_ticks(latest["started_at"])
                )
            projection = StockShareEvidenceProjection.model_validate(value["evidence"])
            evidence = projection.model_dump(mode="json")
            _require(type(value["evidence"]) is dict and evidence == value["evidence"])
            for name, kind in (("cancellation", "board"), ("report", "interim")):
                _require(evidence[name]["received_at"] == latest["document_received_at"][kind])
            expected = semantic_input(evidence)
            _same_json(value["semantic_input"], expected)
            raw = json.dumps(
                value["semantic_input"],
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            ).encode("utf-8")
            expected_raw = json.dumps(
                expected, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
            ).encode("utf-8")
            _require(raw == expected_raw)
            _require(hashlib.sha256(raw).hexdigest() == value["snapshot_id"])
        return deepcopy(value)
    except storage.StockShareEvidenceStorageRejected:
        raise
    except (ValueError, TypeError, AttributeError, KeyError, ArithmeticError):
        raise storage.StockShareEvidenceStorageRejected("PAYLOAD_INVALID") from None


def _anchor(row, batch):
    return {
        "id": row.id,
        "ordinal": row.ordinal,
        "recorded_at": database_stamp(storage._time(row.recorded_at)),
        "started_at": batch.bundle.started_at,
        "completed_at": batch.bundle.completed_at,
        "document_received_at": {item.kind: item.received_at for item in batch.bundle.documents},
    }


def load_evidence(session, instrument_id, *, now=None):
    """One caller-owned RR/read-only view; no sources, queues, flush or repair."""
    with session.no_autoflush:
        # The real identity SELECT establishes the RR snapshot before this one
        # check clock; a later-visible receipt cannot race a pre-query sample.
        storage.check_target(session, instrument_id)
        checked = storage._time(utc_now() if now is None else now)
        loaded = storage.load_evidence(session, instrument_id, now=checked)
        value = {
            "contract": CONTRACT,
            "instrument_id": INSTRUMENT_ID,
            "checked_at": database_stamp(checked),
            "state": "not_collected",
            "snapshot_id": None,
            "source_clock_basis": "latest_receipt",
            "first_receipt": None,
            "latest_receipt": None,
            "evidence": None,
            "semantic_input": None,
        }
        if loaded is not None:
            evidence = public_evidence(loaded.batch)
            value.update(
                state="stored",
                snapshot_id=loaded.snapshot.id,
                first_receipt=_anchor(loaded.first_receipt, loaded.first_batch),
                latest_receipt=_anchor(loaded.receipt, loaded.batch),
                evidence=evidence,
                semantic_input=semantic_input(evidence),
            )
        return admit_read(value)
