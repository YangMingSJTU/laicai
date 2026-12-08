"""Independent saved company evidence; no prices, provider IO or refresh jobs."""

from datetime import UTC, datetime

from laicai.market import stock_cash_evidence_store as storage
from laicai.market.stock_cash_evidence_contract import (
    INSTRUMENT_ID,
    StockCashEvidenceRead,
    database_stamp,
    public_evidence,
)


def utc_now():
    return datetime.now(UTC)


def load_evidence(session, instrument_id, *, now=None):
    checked = now if now is not None else utc_now()
    with session.no_autoflush:
        loaded = storage.load_evidence(session, instrument_id, now=checked)
        values = {
            "checked_at": database_stamp(checked),
            "instrument_id": INSTRUMENT_ID,
            "state": "not_collected",
            "snapshot_id": None,
            "receipt_id": None,
            "receipt_ordinal": None,
            "recorded_at": None,
            "started_at": None,
            "completed_at": None,
            "evidence": None,
        }
        if loaded is not None:
            values.update(
                state="stored",
                snapshot_id=loaded.snapshot.id,
                receipt_id=loaded.receipt.id,
                receipt_ordinal=loaded.receipt.ordinal,
                recorded_at=database_stamp(loaded.receipt.recorded_at),
                started_at=loaded.batch.bundle.started_at,
                completed_at=loaded.batch.bundle.completed_at,
                evidence=public_evidence(loaded.batch),
            )
        return StockCashEvidenceRead.model_validate(values).model_dump(mode="json")
