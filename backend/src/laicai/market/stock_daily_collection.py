"""Finite daily checks share the Worker lease and persisted due schedule."""

import importlib
import json
import re
import sys
from datetime import UTC, datetime

from laicai.platform.safe_logging import configure_safe_logging

Settings = create_database_engine = sweep = dispose = None
_RUNTIME = {
    "Settings": ("laicai.platform.config", "Settings"),
    "create_database_engine": ("laicai.platform.database", "create_database_engine"),
    "sweep": ("laicai.market.stock_daily_refresh", "sweep"),
    # Generic audited pool cleanup only; no ETF identity, state or capability is reused.
    "dispose": ("laicai.market.profile_collection", "_dispose"),
}
_FAILED_REASONS = frozenset(
    {
        "STOCK_DAILY_REFRESH_SOURCE_REJECTED",
        "STOCK_DAILY_REFRESH_ACCESS_WITHDRAWN",
        "STOCK_DAILY_REFRESH_FAILED",
    }
)


def _load_runtime():
    for name, (module, attribute) in _RUNTIME.items():
        if globals()[name] is None:
            globals()[name] = getattr(importlib.import_module(module), attribute)


def utc_now():
    return datetime.now(UTC)


def _public_result(result):
    """Accept only the shared sweep's closed result, never a raw provider dict."""
    if type(result) is not dict or type(result.get("status")) is not str:
        raise ValueError
    status = result["status"]
    if status in {"busy", "not_due"}:
        if set(result) != {"status"}:
            raise ValueError
    elif status == "failed":
        if (
            set(result) != {"status", "reason_code"}
            or type(result["reason_code"]) is not str
            or result["reason_code"] not in _FAILED_REASONS
        ):
            raise ValueError
    elif status in {"published", "unchanged"}:
        if (
            set(result)
            != {"status", "snapshot_id", "receipt_id", "snapshot_created", "receipt_created"}
            or any(
                type(result[name]) is not str or re.fullmatch(r"[0-9a-f]{64}", result[name]) is None
                for name in ("snapshot_id", "receipt_id")
            )
            or any(
                type(result[name]) is not bool for name in ("snapshot_created", "receipt_created")
            )
            or result["receipt_created"] is not True
            or (status == "unchanged" and result["snapshot_created"] is not False)
        ):
            raise ValueError
    else:
        raise ValueError
    return dict(result)


def check_once(engine):
    """One normal due check: no force, alternate collector or independent writer."""
    _load_runtime()
    return _public_result(sweep(engine, now=utc_now()))


def main(argv=None):
    try:
        configure_safe_logging()
    except BaseException:
        print('{"status":"unconfirmed","reason_code":"STOCK_DAILY_LOGGING_UNAVAILABLE"}')
        return 1
    args = list(sys.argv[1:] if argv is None else argv)
    if args == ["--help"]:
        print(
            "Usage: python -m laicai.market.stock_daily_collection --once "
            "(display only; shared due check; requires LAICAI_STOCK_DAILY_DISPLAY_ENABLED=1)"
        )
        return 0
    if args != ["--once"]:
        print('{"status":"rejected","reason_code":"STOCK_DAILY_COMMAND_REQUIRED"}')
        return 2
    engine = None
    code = 1
    output = {"status": "unconfirmed", "reason_code": "STOCK_DAILY_COLLECTION_UNCONFIRMED"}
    try:
        _load_runtime()
        settings = Settings()
        if settings.stock_daily_display_enabled is not True:
            print('{"status":"rejected","reason_code":"STOCK_DAILY_COLLECTION_DISABLED"}')
            return 2
        engine = create_database_engine(settings)
        output = _public_result(check_once(engine))
        code = 1 if output["status"] == "failed" else 0
    except (Exception, SystemExit) as error:
        # Unknown COMMIT results are never described as rollback or failure.
        if vars(error).get("code") == "STOCK_DAILY_CLEANUP_UNCONFIRMED":
            output = {
                "status": "cleanup_unconfirmed",
                "reason_code": "STOCK_DAILY_CLEANUP_UNCONFIRMED",
                "child_exit_confirmed": False,
            }
            code = 3
    finally:
        cleaned = True
        if engine is not None:
            try:
                cleaned = dispose(engine) is True
            except BaseException:
                cleaned = False
        if not cleaned:
            if code == 3:
                output = {**output, "database_cleanup_confirmed": False}
            else:
                output = {"status": "unconfirmed", "reason_code": "STOCK_DAILY_CLEANUP_UNCONFIRMED"}
                code = 1
    print(json.dumps(output, sort_keys=True))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
