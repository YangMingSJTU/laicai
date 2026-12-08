"""Synthetic closed DTOs only: no DB, actual capture, real approval or live chain.

The real-only contract requires its literal identity. These parser inputs are
never inserted into a research database or relabeled as collected market facts.
"""

from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from laicai.market import baostock_review
from laicai.market import calendar_receipt_contract as capture_contract
from laicai.market.collection import calendar_for_capture
from laicai.market.exchange_schedule_contract import scheduled_dates
from laicai.research import pipeline

ZONE = ZoneInfo("Asia/Shanghai")
RECEIVED = datetime(2026, 10, 25, 1, 0, tzinfo=UTC)


def _synthetic_calendar_capture():
    dates = set(scheduled_dates())
    metadata = {
        "basic": [
            {
                "code": "sh.510300",
                "code_name": "TEST: synthetic packet DTO only",
                "ipoDate": "2012-05-28",
                "outDate": "",
                "type": "5",
                "status": "1",
            }
        ],
        "calendar": [
            {
                "calendar_date": (date(2026, 1, 1) + timedelta(days=offset)).isoformat(),
                "is_trading_day": "1"
                if date(2026, 1, 1) + timedelta(days=offset) in dates
                else "0",
            }
            for offset in range(365)
        ],
    }
    return capture_contract.MetadataCapture(
        request_start=date(2026, 1, 1),
        request_end=date(2026, 12, 31),
        request_started_at=RECEIVED - timedelta(minutes=1, seconds=1),
        received_at=RECEIVED - timedelta(minutes=1),
        stdout=capture_contract.canonical_bytes(metadata),
    )


def synthetic_calendar_receipt():
    """Four synthetic DTO columns only; never an actual source/DB registration."""
    capture = _synthetic_calendar_capture()
    calendar = calendar_for_capture(capture)
    return {
        "id": capture_contract.capture_id(capture),
        "calendar_snapshot_id": pipeline.digest(
            {"mode": "real", **calendar.model_dump(mode="json")}
        ),
        "registered_at": capture.received_at + timedelta(milliseconds=50),
        "payload": capture_contract.capture_payload(capture),
    }


def synthetic_closed_inputs():
    # These 365 rows, child stdout and all prices are synthetic parser inputs,
    # never collected SDK/network bytes. Return only original projection kwargs.
    dates = scheduled_dates()
    calendar = calendar_for_capture(_synthetic_calendar_capture())
    source = pipeline.SourceEvidence(
        source_id=baostock_review.SOURCE_ID,
        evidence_hash=baostock_review.SOURCE_EVIDENCE_HASH,
        identity_verified=True,
        usage_verified=True,
        units_verified=True,
        completion_verified=True,
        reviewed_at=datetime.fromisoformat(baostock_review.REVIEWED_AT),
        covered_start=date(2026, 1, 5),
        covered_end=date(2026, 12, 31),
        normalization_version=baostock_review.NORMALIZATION_VERSION,
        currency="CNY",
        evidence_refs=("synthetic unit source only; not financial approval",),
    )
    bars = tuple(
        pipeline.BarInput(
            trading_date=day,
            open=Decimal(100 + index),
            high=Decimal(102 + index),
            low=Decimal(99 + index),
            close=Decimal(101 + index),
            volume=Decimal("100000"),
            turnover=Decimal(101 + index) * Decimal("100000"),
            completed_at=datetime.combine(day, time(17, 30), ZONE),
            received_at=RECEIVED,
            raw_hash=pipeline.digest({"synthetic row, not upstream bytes": index}),
        )
        for index, day in enumerate(dates[:21])
    )
    batch = pipeline.ObservationBatch(
        instrument_id="XSHG:510300",
        data_mode="real",
        decision_date=bars[-1].trading_date,
        cutoff=RECEIVED,
        kind="backfill",
        source=source,
        calendar=calendar,
        bars=bars,
    )
    prepared = pipeline.prepare_batch(batch)
    members = []
    for index, (bar, content_hash) in enumerate(zip(bars, prepared.bar_hashes, strict=True)):
        members.append(
            (
                index,
                {
                    **bar.model_dump(mode="json", exclude={"is_complete"}),
                    "id": pipeline.digest({"instrument": batch.instrument_id, "bar": content_hash}),
                    "instrument_id": batch.instrument_id,
                    "data_mode": batch.data_mode,
                    "source_id": source.source_id,
                    "source_evidence": source.model_dump(mode="json"),
                    "normalization_version": source.normalization_version,
                    "price_basis": source.price_basis,
                    "currency": source.currency,
                    "volume_unit": source.volume_unit,
                    "content_hash": content_hash,
                    "revises_id": None,
                },
            )
        )
    strategy = {"id": pipeline.STRATEGY_ID, "code_hash": pipeline.STRATEGY_CODE_HASH}
    input_hash = pipeline.digest(
        {
            "bars": [bar["id"] for _, bar in members],
            "calendar": prepared.calendar_hash,
            "strategy": strategy["id"],
            "strategy_code": strategy["code_hash"],
            "decision_date": batch.decision_date.isoformat(),
        }
    )
    snapshot = {
        "id": pipeline.digest(
            {"input_hash": input_hash, "cutoff": pipeline.utc_string(batch.cutoff)}
        ),
        "instrument_id": batch.instrument_id,
        "calendar_id": prepared.calendar_hash,
        "data_mode": batch.data_mode,
        "decision_date": batch.decision_date.isoformat(),
        "cutoff": pipeline.utc_string(batch.cutoff),
        "input_hash": input_hash,
        "quality": {"status": "valid", "sample_count": len(members), "price_basis": "unadjusted"},
    }
    sealed_calendar = {
        "id": prepared.calendar_hash,
        "venue": calendar.venue,
        "timezone": calendar.timezone,
        "data_mode": "real",
        "covered_start": calendar.covered_start.isoformat(),
        "covered_end": calendar.covered_end.isoformat(),
        "as_of": calendar.as_of.isoformat(),
        "verified": True,
        "sessions": [item.model_dump(mode="json") for item in calendar.sessions],
        "evidence": calendar.model_dump(mode="json", exclude={"sessions"}),
    }
    subject = {
        "id": batch.instrument_id,
        "venue": "XSHG",
        "currency": "CNY",
        "timezone": "Asia/Shanghai",
        "data_mode": "real",
    }
    return {
        "snapshot": snapshot,
        "ordered_bars": members,
        "sealed_calendar": sealed_calendar,
        "subject": subject,
        "source_strategy": strategy,
    }
