"""Current display-only source payload; frozen v1 is historical evidence only.

Shared non-distribution validators are inherited without changing their source
identities, units, dates or purpose. A query row cannot establish implementation
or payment. Only a new collection parsed here may produce a v2 receipt.
"""

from datetime import date, datetime, time, timedelta
from typing import Literal

from pydantic import Field, model_validator

from laicai.market import stock_profile_contract as frozen
from laicai.market.distribution_contract import digest

INSTRUMENT_ID = frozen.INSTRUMENT_ID
SOURCE_CODE = frozen.SOURCE_CODE
SSE_REQUEST_URLS = dict(frozen.SSE_REQUEST_URLS)
ZONE = frozen.ZONE
CONTRACT = "stock-profile/v2"
PARSER_VERSION = "600519-display-profile/v2"
StockNumber = frozen.StockNumber
StockProfileRejected = frozen.StockProfileRejected


class StockEvidence(frozen.StockEvidence):
    parser_version: Literal["600519-display-profile/v2"] = PARSER_VERSION


class StockCompany(frozen.StockCompany):
    evidence: StockEvidence
    identity_evidence: StockEvidence


class StockIndustry(frozen.StockIndustry):
    evidence: StockEvidence


class StockShares(frozen.StockShares):
    evidence: StockEvidence


class StockQuote(frozen.StockQuote):
    evidence: StockEvidence


class StockFinancials(frozen.StockFinancials):
    evidence: StockEvidence


class StockDistribution(frozen.StockDistribution):
    status: Literal["reported"] = "reported"
    implementation_status: Literal["unverified"] = "unverified"
    payment_status: Literal["unverified"] = "unverified"


class StockDistributions(frozen.StockDistributions):
    records: tuple[StockDistribution, ...] = Field(max_length=5)
    evidence: StockEvidence

    @model_validator(mode="after")
    def checked(self):
        dates = tuple(item.ex_date for item in self.records)
        if (
            self.evidence.source_id != "sse-stock-distributions/v1"
            or len(self.records) != min(self.total_reported, 5)
            # Distinct source rows can share an ex-date or cash amount. Their
            # positions remain material; this is not economic-event deduping.
            or dates != tuple(sorted(dates, reverse=True))
            or self.ttm_yield.value is not None
            or self.ttm_yield.unknown_reason != "coverage_unverified"
        ):
            raise ValueError("STOCK_PROFILE_DISTRIBUTIONS_INVALID")
        return self


class StockProfileBatch(frozen.StockProfileBatch):
    contract: Literal["stock-profile/v2"] = CONTRACT
    parser_version: Literal["600519-display-profile/v2"] = PARSER_VERSION
    company: StockCompany
    shares: StockShares
    quote: StockQuote
    financials: StockFinancials
    industry: StockIndustry
    distributions: StockDistributions


def _validated(value):
    raw = (
        value.model_dump(mode="json", warnings=False)
        if isinstance(value, StockProfileBatch)
        else value
    )
    return StockProfileBatch.model_validate(raw)


def admit(value, *, now: datetime) -> StockProfileBatch:
    """Current-only admission, preserving every original source clock boundary."""
    try:
        if not isinstance(now, datetime) or now.utcoffset() is None:
            raise ValueError
        batch = _validated(value)
        if batch.received_at > now or batch.received_at.astimezone(ZONE).year != 2026:
            raise ValueError
        dated = (
            (batch.company.listing_date, batch.company.evidence.received_at),
            (batch.company.listing_date, batch.company.identity_evidence.received_at),
            (batch.shares.as_of, batch.shares.evidence.received_at),
            (batch.quote.trade_date, batch.quote.evidence.received_at),
            (batch.financials.published_on, batch.financials.evidence.received_at),
            (batch.industry.updated_on, batch.industry.evidence.received_at),
        )
        if any(day is not None and day > receipt.astimezone(ZONE).date() for day, receipt in dated):
            raise ValueError
        if any(day is not None and day < batch.company.listing_date for day, _ in dated):
            raise ValueError
        if any(
            not batch.company.listing_date
            <= record.record_date
            <= record.ex_date
            <= batch.distributions.evidence.received_at.astimezone(ZONE).date()
            for record in batch.distributions.records
        ):
            raise ValueError
        if batch.quote.trade_date is not None and (
            datetime.combine(batch.quote.trade_date, time(17, 30), ZONE)
            > batch.quote.evidence.received_at
        ):
            raise ValueError
        if batch.quote.trade_date is not None:
            end = batch.quote.evidence.received_at.astimezone(ZONE).date() - timedelta(days=1)
            start = max(end - timedelta(days=30), date(2026, 1, 1))
            if not start <= batch.quote.trade_date <= end:
                raise ValueError
        return batch
    except (ValueError, TypeError, AttributeError, ArithmeticError):
        raise StockProfileRejected() from None


def _without(value, excluded):
    if isinstance(value, dict):
        return {key: _without(item, excluded) for key, item in value.items() if key not in excluded}
    if isinstance(value, list):
        return [_without(item, excluded) for item in value]
    return value


def evidence_digest(batch: StockProfileBatch) -> str:
    """Current evidence-content identity, excluding only original receipts."""
    try:
        batch = _validated(batch)
        return digest(_without(batch.model_dump(mode="json"), {"received_at"}))
    except (ValueError, TypeError, AttributeError, ArithmeticError):
        raise StockProfileRejected() from None


def semantic_digest(batch: StockProfileBatch) -> str:
    """Current display facts; source contract and reported status stay material."""
    try:
        batch = _validated(batch)
        return digest(_without(batch.model_dump(mode="json"), {"received_at", "body_sha256"}))
    except (ValueError, TypeError, AttributeError, ArithmeticError):
        raise StockProfileRejected() from None


def receipt_id(batch: StockProfileBatch) -> str:
    """An exact v2 collection retry, never a relabelled v1 collection receipt."""
    try:
        batch = _validated(batch)
        return digest(
            {
                "contract": "stock-profile-receipt/v2",
                "snapshot_id": semantic_digest(batch),
                "payload": batch.model_dump(mode="json"),
            }
        )
    except (ValueError, TypeError, AttributeError, ArithmeticError):
        raise StockProfileRejected() from None
