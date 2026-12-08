"""Detached, explicitly synthetic long-history inputs; no external resources."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

from market_summaries_test_support import example
from test_snapshot_pipeline import make_batch

from laicai.research.pipeline import (
    STRATEGY_CODE_HASH,
    STRATEGY_ID,
    CalendarSession,
    digest,
    prepare_batch,
    utc_string,
)


def long_batch(identifier="TEST:SEAL_PERFORMANCE", *, count=1250):
    if not identifier.startswith("TEST:") or type(count) is not int or not 1 <= count <= 5000:
        raise ValueError("INVALID_SYNTHETIC_PERFORMANCE_INPUT")
    template = make_batch(identifier)
    end = datetime(2026, 10, 20, 8, tzinfo=UTC)
    start = end.date() - timedelta(days=count - 1)
    days = [start + timedelta(days=index) for index in range(count)]
    reviewed = datetime.combine(start - timedelta(days=1), datetime.min.time(), tzinfo=UTC)
    sessions = tuple(
        CalendarSession(
            trading_date=day,
            close_at=datetime.combine(day, datetime.min.time(), tzinfo=UTC) + timedelta(hours=7),
        )
        for day in days
    )
    bars = tuple(
        template.bars[0].model_copy(
            update={
                "trading_date": day,
                "open": Decimal(100 + index),
                "high": Decimal(102 + index),
                "low": Decimal(99 + index),
                "close": Decimal(101 + index),
                "completed_at": sessions[index].close_at,
                "received_at": sessions[index].close_at + timedelta(minutes=30),
                "raw_hash": digest({"synthetic_seal_performance": day.isoformat()}),
            }
        )
        for index, day in enumerate(days)
    )
    return template.model_copy(
        update={
            "decision_date": days[-1],
            "cutoff": end,
            "bars": bars,
            "source": template.source.model_copy(
                update={"reviewed_at": reviewed, "covered_start": days[0], "covered_end": days[-1]}
            ),
            "calendar": template.calendar.model_copy(
                update={
                    "as_of": reviewed,
                    "covered_start": days[0],
                    "covered_end": days[-1],
                    "sessions": sessions,
                }
            ),
        }
    )


def detached_case(*, count=1250):
    """Full publication hashes are produced by the normal pure writer preparation."""
    case = example(count=1, stock=False)
    batch = long_batch(case.identities[0].id, count=count)
    prepared = prepare_batch(batch)
    bars = [
        SimpleNamespace(
            **bar.model_dump(),
            id=digest({"instrument": batch.instrument_id, "bar": hashed}),
            content_hash=hashed,
            instrument_id=batch.instrument_id,
            data_mode="fixture",
            source_id=batch.source.source_id,
            source_evidence=batch.source.model_dump(mode="json"),
            normalization_version=batch.source.normalization_version,
            volume_unit=batch.source.volume_unit,
            currency=batch.source.currency,
            price_basis=batch.source.price_basis,
        )
        for bar, hashed in zip(batch.bars, prepared.bar_hashes, strict=True)
    ]
    case.calendar = SimpleNamespace(
        **batch.calendar.model_dump(
            exclude={"calendar_id", "evidence_hash", "sessions", "evidence_refs"}
        ),
        id=prepared.calendar_hash,
        data_mode="fixture",
        evidence=batch.calendar.model_dump(mode="json", exclude={"sessions"}),
        sessions=[item.model_dump(mode="json") for item in batch.calendar.sessions],
    )
    original = digest(
        {
            "bars": [bar.id for bar in bars],
            "calendar": case.calendar.id,
            "strategy": STRATEGY_ID,
            "strategy_code": STRATEGY_CODE_HASH,
            "decision_date": batch.decision_date.isoformat(),
        }
    )
    case.snapshot = SimpleNamespace(
        id=digest({"input_hash": original, "cutoff": utc_string(batch.cutoff)}),
        instrument_id=batch.instrument_id,
        calendar_id=case.calendar.id,
        data_mode="fixture",
        cutoff=batch.cutoff,
        decision_date=batch.decision_date,
        input_hash=original,
        quality={"status": "valid", "sample_count": count, "price_basis": "unadjusted"},
    )
    case.observation = SimpleNamespace(
        id=digest({"input_hash": original, "instrument": batch.instrument_id, "kind": "formal"}),
        instrument_id=batch.instrument_id,
        strategy_version_id=STRATEGY_ID,
        snapshot_id=case.snapshot.id,
        input_hash=original,
        decision_date=batch.decision_date,
        kind="formal",
        status=prepared.result.status,
        observed_at=batch.cutoff + timedelta(seconds=1),
        sequence=1,
    )
    case.members = list(enumerate(bars))
    case.now = batch.cutoff + timedelta(seconds=2)
    case.batch = batch
    return case
