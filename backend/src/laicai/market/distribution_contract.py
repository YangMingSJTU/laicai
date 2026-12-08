"""Display-only official disclosure facts, never financial action approvals."""

import hashlib
import json
import re
from datetime import date
from decimal import Decimal
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

INSTRUMENT_ID = "XSHG:510300"
SOURCE_ID = "sse-fund-disclosure/v1"
PARSER_VERSION = "sse-etf-cash-dividend/v1"
Hash = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
ZONE = ZoneInfo("Asia/Shanghai")
DOCUMENT_PATTERN = re.compile(
    r"https://www\.sse\.com\.cn/disclosure/fund/announcement/c/(?:new/)?"
    r"(\d{4}-\d{2}-\d{2})/510300_(\d{8})_[A-Za-z0-9_]+\.pdf"
)


def digest(value) -> str:
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


class DistributionRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: Hash
    announced_on: date
    record_date: date
    ex_date: date
    payment_date: date
    cash_per_unit: Decimal = Field(gt=0, le=1000, max_digits=18, decimal_places=8)
    currency: Literal["CNY"] = "CNY"
    document_sha256: Hash
    document_url: str = Field(max_length=256)
    received_at: AwareDatetime

    @model_validator(mode="after")
    def checked(self):
        match = DOCUMENT_PATTERN.fullmatch(self.document_url)
        if (
            not match
            or match[1] != self.announced_on.isoformat()
            or match[2] != self.announced_on.strftime("%Y%m%d")
            or not self.announced_on <= self.record_date <= self.ex_date <= self.payment_date
            or self.announced_on > self.received_at.astimezone(ZONE).date()
            or digest(self.model_dump(mode="json", exclude={"id", "received_at"})) != self.id
        ):
            raise ValueError("DISTRIBUTION_RECORD_INVALID")
        return self


class DistributionBatch(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    instrument_id: Literal["XSHG:510300"] = INSTRUMENT_ID
    source_id: Literal["sse-fund-disclosure/v1"] = SOURCE_ID
    parser_version: Literal["sse-etf-cash-dividend/v1"] = PARSER_VERSION
    coverage_start: date
    coverage_end: date
    received_at: AwareDatetime
    listing_sha256: tuple[Hash, ...] = Field(min_length=1, max_length=20)
    announcement_count: int = Field(ge=0, le=500, strict=True)
    records: tuple[DistributionRecord, ...] = Field(max_length=200)

    @model_validator(mode="after")
    def checked(self):
        if (
            self.coverage_start < date(2026, 1, 5)
            or self.coverage_start > self.coverage_end
            or self.coverage_end >= self.received_at.astimezone(ZONE).date()
            or self.coverage_end.year != self.coverage_start.year
            or len(self.records) > self.announcement_count
            or len({item.id for item in self.records}) != len(self.records)
            or len({item.ex_date for item in self.records}) != len(self.records)
            or tuple(
                sorted(self.records, key=lambda item: (item.announced_on, item.id), reverse=True)
            )
            != self.records
            or any(
                not self.coverage_start <= item.announced_on <= self.coverage_end
                or item.received_at > self.received_at
                for item in self.records
            )
        ):
            raise ValueError("DISTRIBUTION_BATCH_INVALID")
        return self
