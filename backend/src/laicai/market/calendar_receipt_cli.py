"""Explicit calendar capture/inspection shell; default/help performs no runtime IO."""

import importlib
import io
import json
import re
import sys
from contextlib import redirect_stderr, redirect_stdout
from datetime import UTC, date, datetime

_HASH = re.compile(r"[0-9a-f]{64}\Z", re.ASCII)
_HELP = (
    "Usage: python -m laicai.market.calendar_receipt_cli collect | inspect --receipt LOWER64HEX\n"
    "Collect requires the existing enabled market-collection configuration and source approvals. "
    "Inspect reads one retained receipt; neither command grants financial readiness."
)
_ARGUMENTS = '{"status":"rejected","reason_code":"CALENDAR_RECEIPT_ARGUMENTS_REJECTED"}'
_UNKNOWN = '{"status":"unconfirmed","reason_code":"CALENDAR_RECEIPT_UNCONFIRMED"}'


class _Discard(io.TextIOBase):
    @property
    def encoding(self):
        return "utf-8"

    def writable(self):
        return True

    def write(self, value):
        return len(value)


def _diagnostic(message):
    try:
        print(message, file=sys.stderr)
    except BaseException:
        pass


def _options(values):
    if values == ["collect"]:
        return "collect", None
    if len(values) == 3 and values[:2] == ["inspect", "--receipt"]:
        if type(values[2]) is str and _HASH.fullmatch(values[2]):
            return "inspect", values[2]
    raise ValueError


def _runtime(command, receipt_id):
    config = importlib.import_module("laicai.platform.config")
    reader = importlib.import_module("laicai.market.calendar_receipt_read")
    settings = config.Settings()
    if command == "inspect":
        return reader.read_receipt(settings, receipt_id=receipt_id)
    collection = importlib.import_module("laicai.market.collection")
    calendars = importlib.import_module("laicai.market.calendars")
    database = importlib.import_module("laicai.platform.database")
    control = importlib.import_module("laicai.platform.local_control")
    transport = importlib.import_module("laicai.market.providers.baostock_transport")
    if settings.market_collection_enabled is not True or collection._approval_reason() is not None:
        raise ValueError
    reader.validate_target(settings)
    year = datetime.now(UTC).astimezone(collection.ZONE).year
    if year != calendars.REVIEWED_YEAR:
        raise ValueError
    expected_identity = reader.preflight_target(settings)
    engine = primary = result = witness = None
    try:
        engine = database.create_database_engine(settings)
        witness = reader._PoolFailureWitness()
        witness.attach(engine)
        capture = transport.fetch_metadata_capture(date(year, 1, 1), date(year, 12, 31))
        identity = collection.persist_captured_metadata(
            engine, capture, expected_database_identity=expected_identity
        )
        if type(identity) is not str or _HASH.fullmatch(identity) is None:
            raise ValueError
        inspected = reader.read_receipt(settings, receipt_id=identity)
        if (
            inspected["receipt"]["id"] != identity
            or inspected["database_identity"] != expected_identity
        ):
            raise ValueError
        result = {
            "status": "registered",
            "receipt_id": identity,
            "calendar_snapshot_id": inspected["receipt"]["calendar_snapshot_id"],
            "registered_at": inspected["receipt"]["registered_at"],
            "registered_at_semantics": "database_insert_clock_not_commit_timestamp",
            "purpose": "retained_collection_evidence_only",
            "financial_use": "not_approved_by_receipt",
        }
    except BaseException as error:
        primary = error
    finally:
        if engine is not None:
            try:
                closed = control.dispose_checked(engine) is True
            except BaseException:
                closed = False
            try:
                observed = witness is not None and witness.finish() is True
            except BaseException:
                observed = False
            closed = closed and observed
            if not closed and primary is None:
                primary = ValueError()
    if primary is not None:
        raise primary from None
    if result is None:
        raise ValueError
    return result


def main(argv=None):
    try:
        values = list(sys.argv[1:] if argv is None else argv)
        if values in ([], ["--help"], ["collect", "--help"], ["inspect", "--help"]):
            print(_HELP)
            return 0
        command, receipt_id = _options(values)
    except BaseException:
        _diagnostic(_ARGUMENTS)
        return 2
    try:
        with redirect_stdout(_Discard()), redirect_stderr(_Discard()):
            safe = importlib.import_module("laicai.platform.safe_logging")
            safe.configure_safe_logging(stream=sys.__stderr__)
            result = _runtime(command, receipt_id)
        print(json.dumps(result, ensure_ascii=True, allow_nan=False, separators=(",", ":")))
        return 0
    except BaseException as error:
        _diagnostic(_UNKNOWN)
        return 130 if isinstance(error, KeyboardInterrupt) else 1


if __name__ == "__main__":
    raise SystemExit(main())
