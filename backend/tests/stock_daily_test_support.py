"""Synthetic protocol examples only: none of these prices are captured source facts."""

from datetime import UTC, date, datetime, timedelta

from laicai.market.stock_daily_review import REVIEW_HASH, SOURCE_ID

STARTED = datetime(2026, 10, 21, 10, tzinfo=UTC)
CLOSURES = (
    (date(2026, 1, 1), date(2026, 1, 4)),
    (date(2026, 2, 15), date(2026, 2, 23)),
    (date(2026, 4, 4), date(2026, 4, 6)),
    (date(2026, 5, 1), date(2026, 5, 5)),
    (date(2026, 6, 19), date(2026, 6, 21)),
    (date(2026, 9, 25), date(2026, 9, 27)),
    (date(2026, 10, 1), date(2026, 10, 7)),
)


def calendar_rows():
    result = []
    for offset in range(365):
        day = date(2026, 1, 1) + timedelta(days=offset)
        opened = day.weekday() < 5 and not any(first <= day <= last for first, last in CLOSURES)
        result.append({"calendar_date": day.isoformat(), "is_trading_day": "1" if opened else "0"})
    return result


def collection(*, started_at=STARTED, duration=timedelta(seconds=2)):
    # The independent fixture clock rule intentionally does not call contract.request_end.
    local = started_at + timedelta(hours=8)
    end = local.date() - timedelta(days=local.hour * 60 + local.minute < 17 * 60 + 30)
    calendar = calendar_rows()
    return {
        "contract": "stock-daily-collection/v1",
        "instrument_id": "XSHG:600519",
        "source_id": SOURCE_ID,
        "review_hash": REVIEW_HASH,
        "started_at": started_at.isoformat(),
        "completed_at": (started_at + duration).isoformat(),
        "request": {"start_date": "2026-01-05", "end_date": end.isoformat()},
        "metadata": {
            "basic": [
                {
                    "code": "sh.600519",
                    "code_name": "贵州茅台",
                    "ipoDate": "2001-08-27",
                    "outDate": "",
                    "type": "1",
                    "status": "1",
                }
            ],
            "calendar": calendar,
        },
        "rows": [
            {
                "date": row["calendar_date"],
                "code": "sh.600519",
                "open": "100.0000",
                "high": "102.0000",
                "low": "99.0000",
                "close": "101.0000",
                "preclose": "100.0000",
                "volume": "1000",
                "amount": "101000.0000",
                "adjustflag": "3",
                "tradestatus": "1",
            }
            for row in calendar
            if row["is_trading_day"] == "1"
            and "2026-01-05" <= row["calendar_date"] <= end.isoformat()
        ],
    }
