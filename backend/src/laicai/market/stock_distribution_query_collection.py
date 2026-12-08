"""Explicit default-off one-shot collection; no Worker or financial authority."""

import importlib
import json
import os
import re
import sys

from laicai.platform.safe_logging import configure_safe_logging

ENABLE_VARIABLE = "LAICAI_STOCK_DISTRIBUTION_QUERIES_ENABLED"
Session = Instrument = INSTRUMENT_ID = _identity = publish = None
collect = Settings = create_database_engine = database_health = dispose = TransportError = None
_RUNTIME = {
    "Session": ("sqlalchemy.orm", "Session"),
    "Instrument": ("laicai.market.models", "Instrument"),
    "INSTRUMENT_ID": ("laicai.market.stock_distribution_query_contract", "INSTRUMENT_ID"),
    "_identity": ("laicai.market.stock_distribution_queries", "_identity"),
    "publish": ("laicai.market.stock_distribution_queries", "publish"),
    "collect": ("laicai.market.providers.stock_distribution_query_transport", "collect_bounded"),
    "TransportError": (
        "laicai.market.providers.stock_distribution_query_transport",
        "StockDistributionQueryTransportError",
    ),
    "Settings": ("laicai.platform.config", "Settings"),
    "create_database_engine": ("laicai.platform.database", "create_database_engine"),
    "database_health": ("laicai.platform.health", "database_health"),
    "dispose": ("laicai.market.profile_collection", "_dispose"),
}


def _load_runtime():
    for name, (module, attribute) in _RUNTIME.items():
        if globals()[name] is None:
            globals()[name] = getattr(importlib.import_module(module), attribute)


def _public_result(result):
    if (
        type(result) is not dict
        or set(result) != {"snapshot_id", "receipt_id", "snapshot_created", "receipt_created"}
        or any(
            type(result[name]) is not str or re.fullmatch(r"[0-9a-f]{64}", result[name]) is None
            for name in ("snapshot_id", "receipt_id")
        )
        or any(type(result[name]) is not bool for name in ("snapshot_created", "receipt_created"))
        or (result["receipt_created"] is False and result["snapshot_created"] is not False)
    ):
        raise ValueError
    return dict(result)


def collect_and_publish(engine):
    """One bounded source call, then one caller-owned publication transaction."""
    _load_runtime()
    if database_health(engine).status != "ready":
        raise ValueError("STOCK_DISTRIBUTION_QUERY_DATABASE_NOT_READY")
    with Session(engine, autoflush=False) as session, session.no_autoflush:
        _identity(session.get(Instrument, INSTRUMENT_ID))
    # Never hold a database connection/transaction during the HTTP child.
    batch = collect()
    with Session(engine) as session, session.begin():
        result = publish(session, batch)
    # Reaching this line confirms normal COMMIT, unlike an unknown exception.
    return _public_result(result)


def main(argv=None):
    try:
        configure_safe_logging()
    except BaseException:
        print(
            '{"status":"unconfirmed","reason_code":"STOCK_DISTRIBUTION_QUERY_LOGGING_UNAVAILABLE"}'
        )
        return 1
    args = list(sys.argv[1:] if argv is None else argv)
    if args == ["--help"]:
        print(
            "Usage: python -m laicai.market.stock_distribution_query_collection --once "
            f"(requires {ENABLE_VARIABLE}=1; display only; no Worker)"
        )
        return 0
    if args != ["--once"]:
        print('{"status":"rejected","reason_code":"STOCK_DISTRIBUTION_QUERY_COMMAND_REQUIRED"}')
        return 2
    if os.environ.get(ENABLE_VARIABLE) != "1":
        print('{"status":"rejected","reason_code":"STOCK_DISTRIBUTION_QUERY_COLLECTION_DISABLED"}')
        return 2
    engine, code = None, 1
    output = {
        "status": "unconfirmed",
        "reason_code": "STOCK_DISTRIBUTION_QUERY_COLLECTION_UNCONFIRMED",
    }
    try:
        _load_runtime()
        engine = create_database_engine(Settings())
        result = collect_and_publish(engine)
        output = {"status": "published" if result["receipt_created"] else "unchanged", **result}
        code = 0
    except (Exception, SystemExit) as error:
        # In particular, never label an unknown COMMIT outcome a rollback.
        if (
            TransportError is not None
            and isinstance(error, TransportError)
            and error.args == ("STOCK_DISTRIBUTION_QUERY_CLEANUP_UNCONFIRMED",)
        ):
            output = {
                "status": "cleanup_unconfirmed",
                "reason_code": "STOCK_DISTRIBUTION_QUERY_CLEANUP_UNCONFIRMED",
                "child_exit_confirmed": False,
                "published": False,
            }
            pid = error.child_pid
            if type(pid) is int and 0 < pid <= 2**32 - 1:
                output["child_pid"] = pid
            code = 3
    finally:
        if engine is not None:
            try:
                cleaned = dispose(engine) is True
            except BaseException:
                cleaned = False
            if not cleaned:
                # Keep a transport's explicit still-live-child warning visible.
                if code == 3:
                    output["database_cleanup_confirmed"] = False
                else:
                    output = {
                        "status": "unconfirmed",
                        "reason_code": "STOCK_DISTRIBUTION_QUERY_DATABASE_CLEANUP_UNCONFIRMED",
                    }
                    code = 1
    print(json.dumps(output, sort_keys=True))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
