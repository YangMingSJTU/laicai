"""Reviewed fixed-stock daily display scope, separate from research approvals."""

import hashlib
import json
from datetime import date

INSTRUMENT_ID = "XSHG:600519"
SOURCE_CODE = "sh.600519"
SOURCE_ID = "baostock-600519-daily-display/v1"
NORMALIZATION_VERSION = "600519-daily-display/v1"
START_DATE = date(2026, 1, 5)
END_DATE = date(2026, 12, 31)
REVIEWED_AT = "2026-10-20T23:50:09.009444+00:00"
DOCUMENT_HASHES = {
    "home.md": "6a931ebea4ff858c46cf89e6c8f448b755cceab10071a35265b576ff09545884",
    "stockKData.md": "2a6db3b24ab21a199aa17bd949dfbe545d3279007bea1664854f9b7c20542aac",
    "stockBasic.md": "f8d5ba4ff8f3f664dc7f3fa8205a03e7827aa025044f16e4aa41aa5d3f0f70c8",
}
SOURCE_REFS = tuple(
    f"https://www.baostock.com/mainContent?file={name}" for name in DOCUMENT_HASHES
) + (
    "https://www.baostock.com/agreement",
    "https://www.baostock.com/disclaimer",
    "https://www.baostock.com/blacklist",
    "docs/baostock-stock-daily-review-20261021.md",
)
BAR_FIELDS = (
    "date",
    "code",
    "open",
    "high",
    "low",
    "close",
    "preclose",
    "volume",
    "amount",
    "adjustflag",
    "tradestatus",
)
REVIEW_HASH = hashlib.sha256(
    json.dumps(
        {
            "source_id": SOURCE_ID,
            "documents": DOCUMENT_HASHES,
            "identity": {"code": SOURCE_CODE, "type": "1", "status": "1"},
            "purpose": "personal local daily display only; no research, prediction or simulation",
            "redistribution": "not approved; current legal pages are JavaScript shells",
            "price_basis": "unadjusted (adjustflag=3)",
            "price_unit": "CNY/share",
            "volume_unit": "share; no multiplier",
            "amount_unit": "CNY",
            "suspension": "tradestatus=0: OHLC=preclose, volume=amount=0; retain the source row",
            "completion": "17:30 Asia/Shanghai; original publication timestamp unknown",
            "coverage": [START_DATE.isoformat(), END_DATE.isoformat()],
            "fields": BAR_FIELDS,
            "normalization": NORMALIZATION_VERSION,
        },
        sort_keys=True,
        ensure_ascii=True,
        separators=(",", ":"),
    ).encode()
).hexdigest()
