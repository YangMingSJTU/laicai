"""Explicit, bounded BaoStock SSE50 daily import, independent of store and GET.

No provider-use permission is inferred here. The caller supplies an independently
reviewed review_id. Risk means the source's LAST COMPLETED DAILY isST/tradestatus,
not current announcements or all investment risks. SDK result strings and actual
receipt clocks are retained; source publication timestamps are unavailable.
"""

import hashlib
import os
import re
import subprocess
import sys
import sysconfig
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from laicai.market.opportunities_contract import InputSnapshot, canonical, day, decode, instant
from laicai.market.providers.baostock_transport import _child_environment, _network_lock

SOURCE_ID = "baostock-stock-opportunities-v1"
RAW = "opportunities-baostock-raw/v1"
CAP = 16 * 1024 * 1024
TOTAL_SECONDS = 180
ZONE = ZoneInfo("Asia/Shanghai")
BASIC = ("code", "code_name", "ipoDate", "outDate", "type", "status")
STATUS = ("code", "tradeStatus", "code_name")
POOL = ("updateDate", "code", "code_name")
CALENDAR = ("calendar_date", "is_trading_day")
BARS = ("date", "code", "close", "amount", "adjustflag", "tradestatus", "isST")
RECORD_KEYS = {
    "operation",
    "parameters",
    "started_at",
    "received_at",
    "error_code",
    "fields",
    "rows",
}


def utc_now():
    return datetime.now(UTC)


def close_at(value):
    return datetime.combine(value, time(15), ZONE).astimezone(UTC)


def publication_at(value):
    # Official documented daily availability, never an actual source event clock.
    return datetime.combine(value, time(17, 30), ZONE).astimezone(UTC)


def _closed(value, fields):
    if type(value) is not dict or set(value) != fields:
        raise ValueError("BAOSTOCK_INVALID")
    return value


def _text(value, maximum=128):
    if (
        type(value) is not str
        or len(value) > maximum
        or any(ord(c) < 32 or ord(c) == 127 or c == "\ufffd" for c in value)
    ):
        raise ValueError("BAOSTOCK_INVALID")
    return value


def _table(record, fields, maximum, parameters):
    _closed(record, RECORD_KEYS)
    if (
        record["fields"] != list(fields)
        or record["parameters"] != parameters
        or record["error_code"] != "0"
        or type(record["rows"]) is not list
        or len(record["rows"]) > maximum
    ):
        raise ValueError("BAOSTOCK_INVALID")
    rows = []
    for row in record["rows"]:
        if type(row) is not list or len(row) != len(fields):
            raise ValueError("BAOSTOCK_INVALID")
        rows.append(dict(zip(fields, (_text(x) for x in row), strict=True)))
    return rows


def calendar_dates(record, requested_at):
    parameters = _closed(record["parameters"], {"start_date", "end_date"})
    start, end = day(parameters["start_date"]), day(parameters["end_date"])
    if not 200 <= (end - start).days <= 300:
        raise ValueError("BAOSTOCK_CALENDAR_INVALID")
    rows = _table(record, CALENDAR, 301, parameters)
    expected = [start + timedelta(days=n) for n in range((end - start).days + 1)]
    if [day(x["calendar_date"]) for x in rows] != expected:
        raise ValueError("BAOSTOCK_CALENDAR_INVALID")
    if any(x["is_trading_day"] not in {"0", "1"} for x in rows):
        raise ValueError("BAOSTOCK_CALENDAR_INVALID")
    trading = [day(x["calendar_date"]) for x in rows if x["is_trading_day"] == "1"]
    past = [d for d in trading if close_at(d) <= requested_at]
    if len(past) < 61 or not any(close_at(d) > requested_at for d in trading):
        raise ValueError("BAOSTOCK_CALENDAR_INVALID")
    as_of = past[-1]
    if requested_at < publication_at(as_of):
        raise ValueError("BAOSTOCK_PUBLICATION_PENDING")
    return trading, as_of


def normalize(raw, review_id, *, now=None):
    """Pure source-to-input validation. Never manufactures missing IPO/risk/calendar."""
    _closed(raw, {"contract", "source_id", "started_at", "finished_at", "sdk_version", "queries"})
    if (
        raw["contract"] != RAW
        or raw["source_id"] != SOURCE_ID
        or raw["sdk_version"] != "0.9.4"
        or type(review_id) is not str
        or re.fullmatch(r"[0-9a-f]{64}", review_id) is None
        or type(raw["queries"]) is not list
        or len(raw["queries"]) != 103
    ):
        raise ValueError("BAOSTOCK_INVALID")
    started, finished = instant(raw["started_at"]), instant(raw["finished_at"])
    if not started <= finished <= instant(utc_now() if now is None else now):
        raise ValueError("BAOSTOCK_CLOCK_INVALID")
    queries, previous = {}, started
    for record in raw["queries"]:
        _closed(record, RECORD_KEYS)
        name = _text(record["operation"])
        begin, end = instant(record["started_at"]), instant(record["received_at"])
        if name in queries or not previous <= begin <= end <= finished:
            raise ValueError("BAOSTOCK_CLOCK_INVALID")
        previous, queries[name] = end, record
    trading, as_of = calendar_dates(queries["calendar"], started)
    # A collect spanning a new exchange close cannot backdate its cutoff to revive yesterday.
    if [d for d in trading if close_at(d) <= finished][-1] != as_of:
        raise ValueError("BAOSTOCK_PUBLICATION_PENDING")
    pool = _table(queries["pool"], POOL, 50, {"date": as_of.isoformat()})
    codes = [x["code"] for x in pool]
    membership_dates = {day(x["updateDate"]) for x in pool}
    if (
        len(pool) != 50
        or len(set(codes)) != 50
        or any(re.fullmatch(r"sh\.6[0-9]{5}", c) is None for c in codes)
        or len(membership_dates) != 1
        or set(queries)
        != {
            "calendar",
            "pool",
            "status",
            *("daily:" + c for c in codes),
            *("basic:" + c for c in codes),
        }
    ):
        raise ValueError("BAOSTOCK_POOL_INVALID")
    membership_date = membership_dates.pop()
    if not as_of - timedelta(days=14) <= membership_date <= as_of:
        raise ValueError("BAOSTOCK_POOL_INVALID")
    basics = []
    for code in codes:
        found = _table(queries["basic:" + code], BASIC, 1, {"code": code, "code_name": ""})
        if len(found) != 1 or found[0]["code"] != code:
            raise ValueError("BAOSTOCK_IDENTITY_INVALID")
        basics.extend(found)
    statuses = _table(queries["status"], STATUS, 15000, {"day": as_of.isoformat()})

    def index(rows):
        result = {x["code"]: x for x in rows}
        if len(result) != len(rows):
            raise ValueError("BAOSTOCK_IDENTITY_INVALID")
        return result

    basic_map, status_map = index(basics), index(statuses)
    required = [d for d in trading if d <= as_of][-61:]
    securities = []
    for constituent in sorted(pool, key=lambda x: x["code"]):
        code = constituent["code"]
        basic, status = basic_map.get(code), status_map.get(code)
        if (
            basic is None
            or status is None
            or basic["type"] != "1"
            or basic["status"] not in {"0", "1"}
            or status["tradeStatus"] not in {"0", "1"}
            or not basic["code_name"]
            or basic["code_name"] != constituent["code_name"]
            or basic["code_name"] != status["code_name"]
        ):
            raise ValueError("BAOSTOCK_IDENTITY_INVALID")
        ipo = day(basic["ipoDate"])
        if basic["outDate"]:
            out = day(basic["outDate"])
            if out < ipo or basic["status"] == "1":
                raise ValueError("BAOSTOCK_IDENTITY_INVALID")
        elif basic["status"] != "1":
            raise ValueError("BAOSTOCK_IDENTITY_INVALID")
        record = queries["daily:" + code]
        rows = _table(
            record,
            BARS,
            100,
            {
                "code": code,
                "fields": ",".join(BARS),
                "start_date": required[0].isoformat(),
                "end_date": as_of.isoformat(),
                "frequency": "d",
                "adjustflag": "3",
            },
        )
        dates = [day(x["date"]) for x in rows]
        if (
            dates != sorted(set(dates))
            or any(d not in required for d in dates)
            or any(x["code"] != code or x["adjustflag"] != "3" for x in rows)
            or any(
                x["tradestatus"] not in {"0", "1", ""} or x["isST"] not in {"0", "1", ""}
                for x in rows
            )
        ):
            raise ValueError("BAOSTOCK_DAILY_INVALID")
        latest = rows[-1] if rows and dates[-1] == as_of else None
        risk = None if latest is None or latest["isST"] == "" else latest["isST"] == "1"
        suspension = None
        if latest is not None and latest["tradestatus"] == status["tradeStatus"]:
            suspension = latest["tradestatus"] == "0"
        # Never infer 'not risky' from a display name when the explicit source flag disagrees.
        if risk is False and (
            re.match(r"^(?:N|C)?(?:\*?ST|S\*?ST)", basic["code_name"].upper())
            or "退" in basic["code_name"]
        ):
            risk = None
        received = instant(record["received_at"])
        securities.append(
            {
                "instrument_id": "STOCK:SH." + code[3:],
                "name": basic["code_name"],
                "venue": "SH",
                "code": code[3:],
                "asset_type": "stock",
                "listed_at": ipo.isoformat(),
                "listed": basic["status"] == "1",
                "risk_warning": risk,
                "suspended": suspension,
                "status_as_of": as_of.isoformat(),
                "status_received_at": received.isoformat(),
                "bars": [
                    {
                        "trading_date": row["date"],
                        "close": row["close"],
                        "amount": row["amount"],
                        "completed_at": received.isoformat(),
                        "received_at": received.isoformat(),
                        "is_complete": True,
                    }
                    for row in rows
                ],
            }
        )
    raw_hash = hashlib.sha256(canonical(raw).encode()).hexdigest()
    value = {
        "contract": "opportunities-input/v1",
        "data_mode": "real",
        "source_id": SOURCE_ID,
        "review_id": review_id,
        "universe_id": "sse50",
        "universe_version": "members-" + membership_date.isoformat(),
        "as_of": as_of.isoformat(),
        "cutoff": finished.isoformat(),
        "price_basis": "unadjusted",
        "calendar_verified": True,
        "calendar_source_ref": "baostock-collection:" + raw_hash,
        "sessions": [
            {"trading_date": d.isoformat(), "close_at": close_at(d).isoformat()} for d in trading
        ],
        "securities": securities,
    }
    return InputSnapshot.model_validate(value).model_dump(mode="json")


def _unlinked(path):
    path = Path(path).absolute()
    for part in (path, *path.parents):
        if part.is_symlink() or getattr(part, "is_junction", lambda: False)():
            raise ValueError("BAOSTOCK_OUTPUT_INVALID")
    return path


def _write(path, value):
    with path.open("xb") as stream:
        stream.write(canonical(value).encode())


def collect(output_dir: Path, review_id: str, *, now=None):
    """One bounded source session; caller owns daily cadence and review permission.

    Only an owned disposable SDK child can be terminated on its hard timeout;
    no existing API, relay, monitor, PG, Task or foreign process is controlled.
    The function waits/reaps that child before returning, including on failure.
    """
    requested = instant(utc_now() if now is None else now)
    if type(review_id) is not str or re.fullmatch(r"[0-9a-f]{64}", review_id) is None:
        raise ValueError("BAOSTOCK_REVIEW_INVALID")
    output = _unlinked(output_dir)
    output.mkdir(parents=True, exist_ok=False)
    request = {
        "contract": "opportunities-baostock-request/v1",
        "source_id": SOURCE_ID,
        "requested_at": requested.isoformat(),
        "review_id": review_id,
    }
    _write(output / "request.json", request)
    result = {
        "contract": "opportunities-collection/v1",
        "status": "unavailable",
        "source_id": SOURCE_ID,
        "as_of": None,
        "snapshot_path": None,
        "manifest_path": str(output / "manifest.json"),
        "reason_code": "BAOSTOCK_UNAVAILABLE",
    }
    process, timed_out = None, False
    try:
        with (
            _network_lock(),
            (output / "child.stdout").open("xb") as stdout,
            (output / "child.stderr").open("xb") as stderr,
        ):
            command = [
                sys._base_executable,
                "-I",
                "-S",
                "-X",
                "utf8",
                str(Path(__file__).with_name("opportunities_baostock_child.py")),
                str(Path(sysconfig.get_path("purelib")).absolute()),
                str(output),
            ]
            process = subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=stdout,
                stderr=stderr,
                env=_child_environment(),
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
            try:
                process.wait(timeout=TOTAL_SECONDS + 5)
            except subprocess.TimeoutExpired:
                timed_out = True
                raise ValueError("BAOSTOCK_TIMEOUT") from None
            finally:
                if process.poll() is None:
                    # Only the original disposable SDK Popen handle; never a service stop.
                    process.kill()
                    process.wait()
        if process.returncode != 0:
            raise ValueError("BAOSTOCK_UNAVAILABLE")
        raw_path = output / "raw.json"
        if raw_path.stat().st_size > CAP:
            raise ValueError("BAOSTOCK_CAPACITY")
        raw = decode(raw_path.read_bytes())
        snapshot = normalize(raw, review_id)
        _write(output / "snapshot.json", snapshot)
        result.update(
            status="collected",
            reason_code=None,
            as_of=snapshot["as_of"],
            snapshot_path=str(output / "snapshot.json"),
        )
    except Exception as error:
        code = str(error)
        allowed = {
            "BAOSTOCK_TIMEOUT",
            "BAOSTOCK_CALENDAR_INVALID",
            "BAOSTOCK_PUBLICATION_PENDING",
            "BAOSTOCK_POOL_INVALID",
            "BAOSTOCK_IDENTITY_INVALID",
            "BAOSTOCK_DAILY_INVALID",
            "BAOSTOCK_CLOCK_INVALID",
            "BAOSTOCK_INVALID",
            "BAOSTOCK_CAPACITY",
        }
        result["reason_code"] = code if code in allowed else "BAOSTOCK_UNAVAILABLE"
    files = {}
    for path in sorted(output.iterdir()):
        if (
            not path.is_file()
            or path.is_symlink()
            or path.stat().st_nlink != 1
            or path.stat().st_size > CAP
        ):
            raise ValueError("BAOSTOCK_OUTPUT_INVALID")
        raw_bytes = path.read_bytes()
        files[path.name] = {
            "bytes": len(raw_bytes),
            "sha256": hashlib.sha256(raw_bytes).hexdigest(),
        }
    _write(
        output / "manifest.json",
        {
            "contract": "opportunities-baostock-collection/v1",
            "result": result,
            "files": files,
            "finished_at": utc_now().isoformat(),
            "sdk_exit_code": None if process is None else process.returncode,
            "disposable_sdk_timeout": timed_out,
            "source_permission_verified": False,
            "risk_scope": (
                "Last completed daily isST/tradestatus; not intraday notices or all company risks"
            ),
            "completion_clock": (
                "first received complete-bar observation; source publication timestamp unknown"
            ),
        },
    )
    return result
