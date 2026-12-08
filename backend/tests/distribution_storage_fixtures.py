"""Synthetic disclosure DTOs for isolated tests, never source approvals."""

from datetime import UTC, date, datetime, timedelta

from laicai.market.distribution_contract import DistributionBatch, DistributionRecord, digest
from laicai.market.distribution_models import FundDistributionSnapshot

RECEIVED = datetime(2026, 10, 10, 12, tzinfo=UTC)


def batch(count=25, *, received_at=RECEIVED, marker="synthetic-storage-unit-test"):
    records = []
    for index in range(count):
        announced = date(2026, 1, 5) + timedelta(days=index)
        payload = {
            "announced_on": announced.isoformat(),
            "record_date": (announced + timedelta(days=1)).isoformat(),
            "ex_date": (announced + timedelta(days=2)).isoformat(),
            "payment_date": (announced + timedelta(days=3)).isoformat(),
            "cash_per_unit": "0.1234",
            "currency": "CNY",
            "document_sha256": digest([marker, index]),
            "document_url": (
                "https://www.sse.com.cn/disclosure/fund/announcement/c/new/"
                f"{announced.isoformat()}/510300_{announced:%Y%m%d}_synthetic.pdf"
            ),
        }
        records.append(
            DistributionRecord.model_validate(
                {**payload, "id": digest(payload), "received_at": received_at}
            )
        )
    return DistributionBatch(
        coverage_start=date(2026, 1, 5),
        coverage_end=date(2026, 9, 30),
        received_at=received_at,
        listing_sha256=(digest([marker, "listing"]),),
        announcement_count=count,
        records=tuple(
            sorted(records, key=lambda record: (record.announced_on, record.id), reverse=True)
        ),
    )


def snapshot(supplied=None):
    supplied = supplied or batch()
    payload = supplied.model_dump(mode="json")
    return FundDistributionSnapshot(
        id=digest(payload),
        instrument_id=supplied.instrument_id,
        received_at=supplied.received_at,
        coverage_start=supplied.coverage_start,
        coverage_end=supplied.coverage_end,
        payload=payload,
    )
