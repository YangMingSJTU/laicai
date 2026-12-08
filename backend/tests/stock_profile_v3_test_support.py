"""Current provider fixture; source-only test input, never a live collection proof."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from laicai.market.providers import stock_profiles as source

NOW = datetime(2026, 10, 20, 7, tzinfo=UTC)
FIXTURES = Path(__file__).parent / "fixtures" / "stock-profiles"


def documents(*, minutes=0):
    result = {}
    for key in source.DOCUMENT_KEYS:
        filename = (
            f"sse-{key if key != 'distributions' else 'dividends'}-20261020.json"
            if key in source.SSE_SQL_IDS
            else f"baostock-{'profit-q2' if key == 'profit' else key}-20261020.json"
        )
        raw = json.loads((FIXTURES / filename).read_text(encoding="utf-8"))
        body = raw["body"]
        if key in source.SSE_SQL_IDS:
            # Selected-key public fixtures have their own byte identity.
            body = json.dumps(body, ensure_ascii=False).encode()
        result[key] = {
            "body": body,
            "received_at": datetime.fromisoformat(raw["received_at"]) + timedelta(minutes=minutes),
        }
        if key in source.SSE_SQL_IDS:
            result[key]["request_url"] = raw["source_url"]
    return result


def batch(value=None, *, minutes=0, changed=False, no_rows=False, received_at=None, now=None):
    """Parse current inputs; optional mutations explicitly create synthetic test cases."""
    value = documents(minutes=minutes) if value is None else value
    if no_rows:
        value["profit"]["body"]["rows"] = []
    if changed:
        body = value["profit"]["body"]
        body["rows"][0][body["fields"].index("netProfit")] = "46033330567.780000"
    received = NOW + timedelta(minutes=minutes) if received_at is None else received_at
    return source.parse_stock_profile(
        value, received_at=received, now=received if now is None else now
    )


parse = batch
