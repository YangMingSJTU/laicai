"""Read-only, bounded daily chart projection of one original stock screen.

The independent public-history switch is an operator publication choice, never a
provider licence. Historical readability does not restore current entry eligibility.
"""

import re
from datetime import date, datetime
from decimal import Decimal, localcontext
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from pydantic import Field, StrictBool, StrictStr, field_validator, model_validator

from laicai.market import opportunities_engine as engine
from laicai.market import opportunities_service as service
from laicai.market import opportunities_store as store
from laicai.market.intraday_contract import instant, price
from laicai.market.opportunities_contract import (
    ID,
    Closed,
    Hash,
    InputSnapshot,
    Text,
    day,
    decode,
    digest,
    number,
)

CHART_PATH = r"/api/v1/opportunities/([0-9a-f]{64})/charts"


class Unavailable(ValueError):
    def __init__(self, status, code):
        self.status, self.code = status, code
        super().__init__(code)


def moving_average(values):
    with localcontext() as context:
        context.prec = 50
        return engine.text(sum((Decimal(value) for value in values), Decimal(0)) / len(values))


class ChartBar(Closed):
    trading_date: date
    close: StrictStr
    amount: StrictStr
    ma20: StrictStr | None
    _day = field_validator("trading_date", mode="before")(day)
    _close = field_validator("close")(price)
    _amount = field_validator("amount")(number)

    @field_validator("ma20")
    @classmethod
    def average(cls, value):
        return None if value is None else price(value)

    @model_validator(mode="after")
    def nonnegative(self):
        if Decimal(self.amount) < 0:
            raise ValueError("Negative amount")
        return self


class ChartItem(Closed):
    candidate_id: Hash
    instrument_id: ID
    name: Text
    reference_close: StrictStr
    ma20: StrictStr
    ma60: StrictStr
    bars: Annotated[tuple[ChartBar, ...], Field(min_length=61, max_length=61)]
    _prices = field_validator("reference_close", "ma20", "ma60")(price)

    @field_validator("instrument_id")
    @classmethod
    def identity(cls, value):
        if re.fullmatch(r"(?:STOCK|TEST):(SH|SZ)\.[0-9]{6}", value) is None:
            raise ValueError("Stock identity required")
        return value

    @field_validator("name")
    @classmethod
    def safe_name(cls, value):
        if value != value.strip() or any(ord(c) < 32 or 127 <= ord(c) <= 159 for c in value):
            raise ValueError("Stock name invalid")
        return value

    @model_validator(mode="after")
    def complete(self):
        dates = [bar.trading_date for bar in self.bars]
        closes = [bar.close for bar in self.bars]
        if dates != sorted(set(dates)) or self.reference_close != closes[-1]:
            raise ValueError("Chart dates/reference mismatch")
        for index, bar in enumerate(self.bars):
            expected = None if index < 19 else moving_average(closes[index - 19 : index + 1])
            if bar.ma20 != expected:
                raise ValueError("Incomplete or inconsistent MA20")
        if self.ma20 != self.bars[-1].ma20 or self.ma60 != moving_average(closes[-60:]):
            raise ValueError("Chart summary mismatch")
        return self


class Charts(Closed):
    contract: Literal["opportunity-charts/v1"]
    checked_at: datetime
    analysis_id: Hash
    input_hash: Hash
    as_of: date
    input_cutoff: datetime
    source_id: ID
    price_basis: Literal["unadjusted"]
    public_eligible: StrictBool
    items: Annotated[tuple[ChartItem, ...], Field(max_length=5)]
    _times = field_validator("checked_at", "input_cutoff", mode="before")(instant)
    _day = field_validator("as_of", mode="before")(day)

    @model_validator(mode="after")
    def coherent(self):
        ids = [item.instrument_id for item in self.items]
        if len(ids) != len(set(ids)) or self.input_cutoff > self.checked_at:
            raise ValueError("Chart identity/clock invalid")
        if self.as_of > self.input_cutoff.astimezone(ZoneInfo("Asia/Shanghai")).date():
            raise ValueError("Future source date")
        for item in self.items:
            if (
                item.candidate_id
                != digest({"analysis_id": self.analysis_id, "instrument_id": item.instrument_id})
                or item.bars[-1].trading_date != self.as_of
                or self.public_eligible
                and not item.instrument_id.startswith("STOCK:")
            ):
                raise ValueError("Chart member binding invalid")
        if self.items and any(
            [bar.trading_date for bar in item.bars]
            != [bar.trading_date for bar in self.items[0].bars]
            for item in self.items
        ):
            raise ValueError("Chart calendar mismatch")
        return self


def read_charts(root, analysis_id, *, public=False, public_history=False, now=None):
    if type(analysis_id) is not str or re.fullmatch(r"[0-9a-f]{64}", analysis_id) is None:
        raise Unavailable(422, "OPPORTUNITIES_CHART_ID_INVALID")
    if type(public) is not bool or type(public_history) is not bool:
        raise ValueError("Invalid chart publication configuration")
    if public and not public_history:
        raise Unavailable(403, "OPPORTUNITIES_CHART_PUBLIC_DISABLED")
    if root is None:
        raise Unavailable(404, "OPPORTUNITIES_CHART_NOT_FOUND")
    at = service._time(now)
    with service.transaction(root) as connection:
        row = connection.execute("SELECT * FROM analyses WHERE id=?", (analysis_id,)).fetchone()
        if row is None:
            raise Unavailable(404, "OPPORTUNITIES_CHART_NOT_FOUND")
        # Original record admission reopens all source/review seals and recomputes
        # the fixed screening engine at its ORIGINAL creation time, never now.
        record = service._record(connection, row)
        analysis = record["result"]["analysis"]
        source = InputSnapshot.model_validate(decode(store.original(record["input_original"])))
        original_review = service._review(connection, record["review_id"])
        review = service._effective_review(connection, original_review)
        test = bool(connection.execute("SELECT test FROM meta WHERE id=1").fetchone()[0])
        if (
            service._time(analysis["created_at"]) > at
            or (source.data_mode == "test") != test
            or digest(source.model_dump(mode="json")) != analysis["input_hash"]
        ):
            raise ValueError("Original chart identity/clock mismatch")
        if review.decision != "approved" or not review.local_analysis:
            raise Unavailable(403, "OPPORTUNITIES_CHART_SOURCE_RESTRICTED")
        public_eligible = (
            not test and analysis["public_eligible"] and review.public_display and public_history
        )
        if public and not public_eligible:
            raise Unavailable(403, "OPPORTUNITIES_CHART_SOURCE_RESTRICTED")
        securities = {security.instrument_id: security for security in source.securities}
        items = []
        for candidate in record["result"]["candidates"]:
            security = securities[candidate["instrument_id"]]
            if security.name != candidate["name"]:
                raise ValueError("Original stock name mismatch")
            original = security.bars[-61:]
            closes = [bar.close for bar in original]
            items.append(
                {
                    "candidate_id": candidate["id"],
                    "instrument_id": security.instrument_id,
                    "name": security.name,
                    "reference_close": candidate["reference_close"],
                    "ma20": candidate["metrics"]["ma20"],
                    "ma60": candidate["metrics"]["ma60"],
                    "bars": [
                        {
                            "trading_date": bar.trading_date,
                            "close": bar.close,
                            "amount": bar.amount,
                            "ma20": None
                            if index < 19
                            else moving_average(closes[index - 19 : index + 1]),
                        }
                        for index, bar in enumerate(original)
                    ],
                }
            )
        result = Charts(
            contract="opportunity-charts/v1",
            checked_at=at,
            analysis_id=analysis_id,
            input_hash=analysis["input_hash"],
            as_of=source.as_of,
            input_cutoff=source.cutoff,
            source_id=source.source_id,
            price_basis=source.price_basis,
            public_eligible=public_eligible,
            items=items,
        ).model_dump(mode="json")
    return result


def parse_public_charts(value, analysis_id):
    parsed = Charts.model_validate(value)
    if parsed.analysis_id != analysis_id or not parsed.public_eligible:
        raise ValueError("Public chart identity/permission mismatch")
    return parsed
