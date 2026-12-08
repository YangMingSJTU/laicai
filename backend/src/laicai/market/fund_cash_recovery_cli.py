"""Closed finite recovery shell; no source collection or force operation."""

import importlib
import json
import re
import sys
from contextlib import redirect_stdout
from datetime import UTC, datetime, timedelta

from laicai.platform.safe_logging import configure_safe_logging

Settings = create_database_engine = dispose = preview = apply = result = None
Preview = Rearm = RecoveryRejected = GuardRejected = next_check_at = None
_RUNTIME = {
    "Preview": ("laicai.market.fund_cash_recovery_contract", "Preview"),
    "Rearm": ("laicai.market.fund_cash_recovery_contract", "Rearm"),
    "RecoveryRejected": ("laicai.market.fund_cash_recovery_contract", "RecoveryRejected"),
    "GuardRejected": ("laicai.market.providers._fund_cash_process_guard", "GuardRejected"),
    "next_check_at": ("laicai.market.fund_cash_refresh_contract", "next_check_at"),
    "Settings": ("laicai.platform.config", "Settings"),
    "create_database_engine": ("laicai.platform.database", "create_database_engine"),
    "dispose": ("laicai.market.profile_collection", "_dispose"),
    "preview": ("laicai.market.fund_cash_recovery", "preview"),
    "apply": ("laicai.market.fund_cash_recovery", "apply"),
    "result": ("laicai.market.fund_cash_recovery", "result"),
}
_TOKEN = re.compile(r"v1:(0|[1-9][0-9]{0,17}):[0-9a-f]{64}\Z", re.ASCII)
_UUID = re.compile(r"[0-9a-f]{32}\Z", re.ASCII)
_UNKNOWN = frozenset(
    {
        "FUND_CASH_RECOVERY_UNCONFIRMED",
        "FUND_CASH_GUARD_CLEANUP_UNCONFIRMED",
        "FUND_CASH_COLLECTION_CLEANUP_UNCONFIRMED",
        "FUND_CASH_REFRESH_CLEANUP_FAILED",
        "FUND_CASH_REFRESH_OWNERSHIP_LOST",
    }
)
_UNCONFIRMED = {"status": "unconfirmed", "reason_code": "FUND_CASH_RECOVERY_UNCONFIRMED"}


class _Discard:
    def write(self, value):
        return len(value)

    def flush(self):
        pass


def _load_runtime():
    for name, (module, attribute) in _RUNTIME.items():
        if globals()[name] is None:
            globals()[name] = getattr(importlib.import_module(module), attribute)


def utc_now():
    return datetime.now(UTC)


def _arguments(args):
    if any(type(item) is not str for item in args):
        raise ValueError
    if args == ["preview"]:
        return "preview", {}
    if len(args) == 3 and args[:2] == ["result", "--request-id"] and _UUID.fullmatch(args[2]):
        return "result", {"request_id": args[2]}
    if (
        len(args) == 5
        and args[:2] == ["apply", "--token"]
        and args[3] == "--request-id"
        and _TOKEN.fullmatch(args[2])
        and _UUID.fullmatch(args[4])
    ):
        return "apply", {"token": args[2], "request_id": args[4]}
    raise ValueError


def _public_result(value, command, parameters):
    if type(value) is not dict or type(value.get("status")) is not str:
        raise ValueError
    status = value["status"]
    if status == "busy" or (command == "result" and status == "not_found"):
        if set(value) != {"status"}:
            raise ValueError
        return {"status": status}
    if command == "preview" and status == "preview" and set(value) == {"status", "preview"}:
        checked = Preview.model_validate(value["preview"])
        created, expires, next_at = map(
            datetime.fromisoformat,
            (
                checked.created_at,
                checked.expires_at,
                checked.next_attempt_at,
            ),
        )
        delta = created - datetime(1970, 1, 1, tzinfo=UTC)
        micros = (delta.days * 86400 + delta.seconds) * 1_000_000 + delta.microseconds
        match = _TOKEN.fullmatch(checked.token)
        if (
            match is None
            or int(match[1]) != micros
            or next_at != next_check_at(created)
            or not created < expires <= min(created + timedelta(seconds=60), next_at)
        ):
            raise ValueError
        return {"status": status, "preview": checked.model_dump(mode="json")}
    if command in {"apply", "result"} and status == "rearmed" and set(value) == {"status", "rearm"}:
        checked = Rearm.model_validate(value["rearm"])
        if checked.request_id != parameters["request_id"]:
            raise ValueError
        return {"status": status, "rearm": checked.model_dump(mode="json")}
    raise ValueError


def _unknown(error, ancestry=(), budget=None):
    """Bounded exception ancestry; shared DAG nodes are not cycles or success proof."""
    budget = [64] if budget is None else budget
    budget[0] -= 1
    if budget[0] < 0 or len(ancestry) >= 16 or id(error) in ancestry:
        return True
    if vars(error).get("code") in _UNKNOWN:
        return True
    children = [error.__cause__, error.__context__]
    if isinstance(error, BaseExceptionGroup):
        children.extend(error.exceptions)
    return any(
        _unknown(child, (*ancestry, id(error)), budget) for child in children if child is not None
    )


def _rejected(error):
    try:
        classes = tuple(
            item for item in (RecoveryRejected, GuardRejected) if isinstance(item, type)
        )
        return bool(classes) and isinstance(error, classes) and not _unknown(error)
    except BaseException:
        return False


def main(argv=None):
    try:
        with redirect_stdout(_Discard()):
            configure_safe_logging()
    except BaseException:
        print(json.dumps(_UNCONFIRMED))
        return 3
    try:
        args = list(sys.argv[1:] if argv is None else argv)
        if args == ["--help"]:
            print(
                "Usage: python -m laicai.market.fund_cash_recovery_cli "
                "preview | apply --token TOKEN --request-id LOWER32HEX | "
                "result --request-id LOWER32HEX\n"
                "preview/apply require LAICAI_FUND_CASH_SOURCES_ENABLED=1. "
                "If apply is unconfirmed, query result with the same request-id; "
                "do not resend a new id.\n"
                "A rearmed result confirms the original future-check intent, "
                "not current source readiness or completion."
            )
            return 0
        command, parameters = _arguments(args)
    except BaseException:
        print('{"status":"rejected","reason_code":"FUND_CASH_RECOVERY_COMMAND_REQUIRED"}')
        return 2
    engine, output, code = None, dict(_UNCONFIRMED), 3
    try:
        with redirect_stdout(_Discard()):
            _load_runtime()
            settings = Settings()
            if command != "result" and settings.fund_cash_sources_enabled is not True:
                output = {"status": "rejected", "reason_code": "FUND_CASH_RECOVERY_DISABLED"}
                code = 2
            else:
                engine = create_database_engine(settings)
                output = _public_result(
                    globals()[command](engine, **parameters, now=utc_now()), command, parameters
                )
                code = 0
    except BaseException as error:
        with redirect_stdout(_Discard()):
            if _rejected(error):
                output = {"status": "rejected", "reason_code": "FUND_CASH_RECOVERY_REJECTED"}
                code = 2
    finally:
        if engine is not None:
            try:
                with redirect_stdout(_Discard()):
                    cleaned = dispose(engine) is True
            except BaseException:
                cleaned = False
            if not cleaned:
                # Neither cleanup nor a prior rejection establishes the COMMIT outcome.
                output, code = dict(_UNCONFIRMED), 3
    print(json.dumps(output, sort_keys=True, allow_nan=False))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
