"""Fixed review for the anonymous ETF daily API and the 2026 SSE calendar.

This records the supported personal local research scope. Actual identity and
calendar responses are checked separately before the worker registers a source.
See docs/baostock-source-review.md for the official documents and live audit.
"""

import hashlib
import json

SOURCE_ID = "baostock-etf-daily-v1"
CALENDAR_ID = "baostock-xshg-2026"
NORMALIZATION_VERSION = "baostock-etf-daily/v1"
REVIEWED_AT = "2026-10-11T06:20:42+00:00"
DOCUMENT_HASHES = {
    "home.md": "4c36406af64644cb97110bb5bb399db40011915cf3673c983099e9a1c068bd1e",
    "stockKData.md": "2a6db3b24ab21a199aa17bd949dfbe545d3279007bea1664854f9b7c20542aac",
    "StockBasicInfoAPI.md": "91776c0baa6cb59c1d597f08d46e63c38c2365f2d68b05b63437963e7c6612c3",
    "stockBasic.md": "f8d5ba4ff8f3f664dc7f3fa8205a03e7827aa025044f16e4aa41aa5d3f0f70c8",
    "modifyRecord.md": "3c6a08854e08356f7c3a7f05a153374c314e300845e21fc2dd516b3f6eca0912",
}
SOURCE_REFS = tuple(
    f"https://www.baostock.com/mainContent?file={key}" for key in DOCUMENT_HASHES
) + ("https://www.baostock.com/blacklist", "docs/baostock-source-review.md")


def _hash(value: dict) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
    ).hexdigest()


SOURCE_EVIDENCE_HASH = _hash(
    {
        "source_id": SOURCE_ID,
        "documents": DOCUMENT_HASHES,
        "identity": {"code": "sh.510300", "type": "5", "status": "1"},
        "use": "personal local research; anonymous public API; no redistribution approval",
        "price_basis": "unadjusted",
        "currency": "CNY",
        "volume_unit": "share (ETF units); no multiplier",
        "completion": "daily publication 17:30 Asia/Shanghai; revisions preserved",
        "normalization": NORMALIZATION_VERSION,
        "coverage": ["2026-01-05", "2026-12-31"],
    }
)
CALENDAR_EVIDENCE_HASH = _hash(
    {
        "calendar_id": CALENDAR_ID,
        "metadata": DOCUMENT_HASHES["StockBasicInfoAPI.md"],
        "notice": "https://www.sse.com.cn/disclosure/announcement/general/c/c_20251222_10802507.shtml",
        "notice_sha256": "4e260b815ce1309175ed994e6490a4ccd51b998a5f92bcdc41cec00fc6823dc7",
        "validation": "all 365 civil dates; each flag matches reviewed SSE closures and weekends",
        "close": "15:00 Asia/Shanghai",
        "year": 2026,
    }
)
