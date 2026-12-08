"""Closed stock display DTO, with first facts and latest collection separated."""

from datetime import datetime
from typing import Literal

from pydantic import Field, model_validator

from laicai.market import stock_profile_v3_contract as current
from laicai.market.stock_profile_contract import (
    INSTRUMENT_ID,
    Hash,
    Receipt,
    StockModel,
    StockProfileRejected,
)
from laicai.market.stock_profile_facts import (
    admit,
    evidence_digest,
    receipt_id,
    semantic_digest,
)

REAL_REASON = (
    "公司资料、估值、财报和来源报告的分红记录按各自时点展示；实施与支付状态未核验，"
    "不代表完整TTM覆盖、研究或交易许可。"
)
EMPTY_REASON = "尚未收取已核验的股票资料；不以ETF行情或演示数据补齐。"
REAL_QUALITY = {"status": "partial", "reason_code": "STOCK_DISPLAY_PROFILE", "reason": REAL_REASON}
EMPTY_QUALITY = {
    "status": "not_connected",
    "reason_code": "STOCK_PROFILE_NOT_COLLECTED",
    "reason": EMPTY_REASON,
}
EVIDENCE_PATHS = (
    ("company", "identity_evidence"),
    ("industry", "evidence"),
    ("financials", "evidence"),
    ("quote", "evidence"),
    ("company", "evidence"),
    ("distributions", "evidence"),
    ("shares", "evidence"),
)
SOURCE_IDS = (
    "baostock-stock-basic/v1",
    "baostock-stock-industry/v1",
    "baostock-stock-profit/v1",
    "baostock-stock-quote/v1",
    "sse-stock-company/v1",
    "sse-stock-distributions/v1",
    "sse-stock-shares/v1",
)


def evidence_items(batch):
    return tuple(getattr(getattr(batch, section), name) for section, name in EVIDENCE_PATHS)


class StockProfileQuality(StockModel):
    status: Literal["partial", "not_connected"]
    reason_code: Literal["STOCK_DISPLAY_PROFILE", "STOCK_PROFILE_NOT_COLLECTED"]
    reason: str


class ProjectedDistribution(current.StockDistribution):
    status: Literal["reported"]
    implementation_status: Literal["unverified"]
    payment_status: Literal["unverified"]


class ProjectedDistributions(current.StockDistributions):
    records: tuple[ProjectedDistribution, ...] = Field(max_length=5)
    evidence: current.StockEvidence


class StockStoredProfile(current.StockProfileBatch):
    """The current v3 facts, without a legacy public projection branch."""

    contract: Literal["stock-profile-projection/v2"] = "stock-profile-projection/v2"
    source_contract: Literal["stock-profile/v3"]
    parser_version: Literal["600519-display-profile/v3"]
    snapshot_id: Hash
    company: current.StockCompany
    shares: current.StockShares
    quote: current.StockQuote
    financials: current.StockFinancials
    industry: current.StockIndustry
    distributions: ProjectedDistributions

    def batch(self):
        payload = current._plain(self)
        payload.pop("snapshot_id")
        payload.pop("source_contract")
        payload["contract"] = self.source_contract
        return current.admit(payload, now=self.received_at)


def project_profile(batch, snapshot_id):
    """Conservative, reversible view of already validated immutable facts."""
    batch = current.admit(batch, now=batch.received_at)
    payload = batch.model_dump(mode="json")
    source_contract = payload["contract"]
    payload.update(
        contract="stock-profile-projection/v2",
        source_contract=source_contract,
        snapshot_id=snapshot_id,
    )
    for record in payload["distributions"]["records"]:
        record.update(
            status="reported", implementation_status="unverified", payment_status="unverified"
        )
    return payload


class StockLatestReceipt(StockModel):
    receipt_id: Hash
    received_at: Receipt
    evidence_digest: Hash
    evidence: tuple[current.StockEvidence, ...] = Field(min_length=7, max_length=7)


def rebuild_receipt(profile, latest):
    """Rebuild complete current evidence without pretending its facts are newer."""
    if tuple(item.source_id for item in latest.evidence) != SOURCE_IDS:
        raise StockProfileRejected("STOCK_PROFILE_READ_INVALID")
    payload = profile.batch().model_dump(mode="json")
    payload["received_at"] = latest.received_at
    for (section, name), evidence in zip(EVIDENCE_PATHS, latest.evidence, strict=True):
        payload[section][name] = evidence.model_dump(mode="json")
    return admit(payload, now=latest.received_at)


class StockProfileRead(StockModel):
    contract: Literal["stock-profile-read/v3"] = "stock-profile-read/v3"
    current_source_contract: Literal["stock-profile/v3"]
    instrument_id: Literal["XSHG:600519"] = INSTRUMENT_ID
    data_mode: Literal["real", "unavailable"]
    quality: StockProfileQuality
    profile: StockStoredProfile | None
    latest_receipt: StockLatestReceipt | None

    @model_validator(mode="after")
    def coherent(self):
        if self.data_mode == "unavailable":
            if (
                self.profile is not None
                or self.latest_receipt is not None
                or self.quality.model_dump() != EMPTY_QUALITY
            ):
                raise ValueError("STOCK_PROFILE_READ_INVALID")
            return self
        if self.profile is None or self.latest_receipt is None:
            raise ValueError("STOCK_PROFILE_READ_INVALID")
        original = admit(self.profile.batch(), now=self.latest_receipt.received_at)
        latest = rebuild_receipt(self.profile, self.latest_receipt)
        if (
            self.quality.model_dump() != REAL_QUALITY
            or any(
                current.received_at < first.received_at
                for current, first in zip(
                    evidence_items(latest), evidence_items(original), strict=True
                )
            )
            or semantic_digest(original) != self.profile.snapshot_id
            or semantic_digest(latest) != self.profile.snapshot_id
            or receipt_id(latest) != self.latest_receipt.receipt_id
            or evidence_digest(latest) != self.latest_receipt.evidence_digest
        ):
            raise ValueError("STOCK_PROFILE_READ_INVALID")
        return self


def admit_read(value, *, now: datetime):
    try:
        payload = current._plain(value)
        result = StockProfileRead.model_validate(payload)
        if result.profile is not None:
            admit(result.profile.batch(), now=now)
            admit(rebuild_receipt(result.profile, result.latest_receipt), now=now)
        elif not isinstance(now, datetime) or now.utcoffset() is None:
            raise ValueError
        return result
    except (ValueError, TypeError, AttributeError, KeyError, ArithmeticError, RecursionError):
        raise StockProfileRejected("STOCK_PROFILE_READ_INVALID") from None


def empty_profile():
    return StockProfileRead(
        current_source_contract=current.CONTRACT,
        data_mode="unavailable",
        quality=EMPTY_QUALITY,
        profile=None,
        latest_receipt=None,
    ).model_dump(mode="json")
