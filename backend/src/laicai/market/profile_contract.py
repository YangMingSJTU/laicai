"""Reported ETF information; never current trading or financial permission."""

import re
from datetime import date
from decimal import Decimal
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_serializer, model_validator

from laicai.market.distribution_contract import DOCUMENT_PATTERN, digest

INSTRUMENT_ID = "XSHG:510300"
SOURCE_ID = "sse-fund-report/v1"
PARSER_VERSION = "sse-510300-interim-profile/v1"
CONTRACT = "fund-profile/v1"
SOURCE_QUALITY_REASON = (
    "官方中期报告的期末基金资料；金额和年费率仅对应所列报告期，"
    "不代表当前规模、现行费率或完整持有成本。"
)
ZONE = ZoneInfo("Asia/Shanghai")
Hash = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Label = Annotated[str, Field(min_length=1, max_length=160)]
Amount = Annotated[Decimal, Field(gt=0, max_digits=26, decimal_places=8)]
Rate = Annotated[Decimal, Field(ge=0, le=Decimal("0.1"), max_digits=12, decimal_places=8)]


class ProfileReport(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    title: Label
    period_start: date
    period_end: date
    announced_on: date
    received_at: AwareDatetime
    document_url: str = Field(max_length=256)
    document_sha256: Hash
    evidence_pages: tuple[int, ...] = Field(min_length=1, max_length=8)
    audited: Literal[False] = False

    @model_validator(mode="after")
    def checked(self):
        match = DOCUMENT_PATTERN.fullmatch(self.document_url)
        if (
            not match
            or match[1] != self.announced_on.isoformat()
            or match[2] != self.announced_on.strftime("%Y%m%d")
            or not self.period_start <= self.period_end <= self.announced_on
            or self.announced_on > self.received_at.astimezone(ZONE).date()
            or tuple(sorted(set(self.evidence_pages))) != self.evidence_pages
            or any(type(page) is not int or not 1 <= page <= 100 for page in self.evidence_pages)
            or self.title.strip() != self.title
            or re.search(r"[\x00-\x1f\x7f]", self.title)
        ):
            raise ValueError("PROFILE_REPORT_INVALID")
        return self


class FundProfileBatch(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    contract: Literal["fund-profile/v1"] = CONTRACT
    instrument_id: Literal["XSHG:510300"] = INSTRUMENT_ID
    data_mode: Literal["real"] = "real"
    source_id: Literal["sse-fund-report/v1"] = SOURCE_ID
    parser_version: Literal["sse-510300-interim-profile/v1"] = PARSER_VERSION
    report: ProfileReport
    full_name: Label
    manager: Label
    custodian: Label
    benchmark: Label
    inception_date: date
    listing_date: date
    net_assets_cny: Amount
    total_units: Amount
    unit_nav_cny: Amount
    management_fee_annual_rate: Rate
    custody_fee_annual_rate: Rate
    fee_effective_from: None = None

    @field_serializer(
        "net_assets_cny",
        "total_units",
        "unit_nav_cny",
        "management_fee_annual_rate",
        "custody_fee_annual_rate",
        when_used="json",
    )
    def plain_decimal(self, value):
        if not isinstance(value, Decimal):
            raise ValueError("PROFILE_DECIMAL_INVALID")
        return format(value, "f")

    @model_validator(mode="after")
    def checked(self):
        if (
            not self.inception_date <= self.listing_date <= self.report.period_end
            or self.report.period_start != date(2026, 1, 1)
            or self.report.period_end != date(2026, 6, 30)
            or any(
                value.strip() != value or re.search(r"[\x00-\x1f\x7f]", value)
                for value in (self.full_name, self.manager, self.custodian, self.benchmark)
            )
        ):
            raise ValueError("PROFILE_PAYLOAD_INVALID")
        return self


def snapshot_id(batch: FundProfileBatch) -> str:
    return digest(batch.model_dump(mode="json"))
