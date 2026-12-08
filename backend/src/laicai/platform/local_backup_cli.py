"""Closed local backup CLI; logging is installed before runtime imports."""

import importlib
import json
import re
import sys
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from laicai.platform.safe_logging import configure_safe_logging

BackupSettings = Settings = initialize = create = inspect = restore = None
_RUNTIME = {
    "BackupSettings": ("laicai.platform.local_backup_service", "BackupSettings"),
    "Settings": ("laicai.platform.config", "Settings"),
    **{
        name: ("laicai.platform.local_backup_service", name)
        for name in ("initialize", "create", "inspect", "restore")
    },
}
_ID = re.compile(r"[0-9a-f]{32}\Z", re.ASCII)
_UNKNOWN = {"status": "unconfirmed", "reason_code": "LOCAL_BACKUP_OUTCOME_UNCONFIRMED"}


class _Discard:
    def write(self, value):
        return len(value)

    def flush(self):
        pass


def _load_runtime():
    for name, (module, attribute) in _RUNTIME.items():
        if globals()[name] is None:
            globals()[name] = getattr(importlib.import_module(module), attribute)


def _arguments(args):
    if any(type(item) is not str for item in args):
        raise ValueError
    if args == ["init"]:
        return "initialize", {}
    if args == ["--once"]:
        return "create", {"reason": "daily"}
    if (
        len(args) == 3
        and args[:2] == ["create", "--reason"]
        and args[2] in {"manual", "pre_upgrade"}
    ):
        return "create", {"reason": args[2]}
    if len(args) == 3 and args[:2] == ["inspect", "--backup-id"] and _ID.fullmatch(args[2]):
        return "inspect", {"backup_id": args[2]}
    if (
        len(args) == 4
        and args[:2] == ["restore", "--backup-id"]
        and _ID.fullmatch(args[2])
        and args[3] == "--new-empty"
    ):
        return "restore", {"backup_id": args[2]}
    raise ValueError


def _public(value):
    if type(value) is not dict or type(value.get("status")) is not str:
        raise ValueError
    status = value["status"]
    if status in {"disabled", "not_due"} and set(value) == {"status"}:
        return value
    if status == "initialized" and set(value) == {"status", "root_id"}:
        if type(value["root_id"]) is str and _ID.fullmatch(value["root_id"]):
            return value
    if status in {"created", "archive_verified"}:
        keys = {"status", "backup_id", "archive_verification"}
        keys |= {"retention", "removed_count"} if status == "created" else {"completed_at"}
        if (
            set(value) != keys
            or type(value["backup_id"]) is not str
            or not _ID.fullmatch(value["backup_id"])
            or value["archive_verification"] != "toc_only"
        ):
            raise ValueError
        if status == "archive_verified":
            from laicai.platform.local_backup_contract import utc_text

            if utc_text(value["completed_at"]) != value["completed_at"]:
                raise ValueError
            return value
        if (
            value["retention"] == "confirmed"
            and type(value["removed_count"]) is int
            and 0 <= value["removed_count"] <= 2000
        ) or (value["retention"] == "unconfirmed" and value["removed_count"] is None):
            return value
    if status == "restored_verified":
        from laicai.platform.local_backup_contract import utc_clock, utc_text
        from laicai.platform.local_backup_service import _verification

        keys = {
            "contract",
            "status",
            "root_id",
            "restore_id",
            "backup_id",
            "started_at",
            "completed_at",
            "database",
            "database_oid",
            "marker",
            "target_retained",
            "services_started",
            "verification",
        }
        if (
            set(value) != keys
            or value["contract"] != "local-backup-restore/v1"
            or any(
                type(value[key]) is not str or not _ID.fullmatch(value[key])
                for key in ("root_id", "restore_id", "backup_id")
            )
            or value["target_retained"] is not True
            or value["services_started"] is not False
            or type(value["database_oid"]) is not int
            or not 0 < value["database_oid"] < 2**32
            or type(value["database"]) is not str
            or re.fullmatch(r"laicai_(?:test_restore|restored)_[0-9a-f]{32}", value["database"])
            is None
            or type(value["marker"]) is not str
            or re.fullmatch(
                r"laicai-local-backup-restore:[0-9a-f]{32}(?::[0-9a-f]{32})?", value["marker"]
            )
            is None
        ):
            raise ValueError
        for key in ("started_at", "completed_at"):
            if utc_text(value[key]) != value[key]:
                raise ValueError
        if utc_clock(value["completed_at"]) < utc_clock(value["started_at"]):
            raise ValueError
        _verification(value["verification"])
        return value
    raise ValueError


def main(argv=None):
    try:
        original_stderr = sys.stderr
        with redirect_stdout(_Discard()), redirect_stderr(_Discard()):
            configure_safe_logging(stream=original_stderr)
    except BaseException:
        print(json.dumps(_UNKNOWN))
        return 3
    try:
        args = list(sys.argv[1:] if argv is None else argv)
        if args == ["--help"]:
            print(
                "Usage: python -m laicai.platform.local_backup_cli init | --once | "
                "create --reason manual|pre_upgrade | inspect --backup-id LOWER32HEX | "
                "restore --backup-id LOWER32HEX --new-empty\n"
                "Default off. Explicit LAICAI_BACKUP_ENABLED, LAICAI_BACKUP_ROOT and "
                "LAICAI_BACKUP_PG_BIN_DIR required. "
                "init creates a new private root, never adopts one.\n"
                "restore requires LAICAI_BACKUP_RESTORE_ADMIN_URL (database postgres), always "
                "creates and retains a new database, never starts services or installs a schedule."
            )
            return 0
        command, parameters = _arguments(args)
    except BaseException:
        print('{"status":"rejected","reason_code":"LOCAL_BACKUP_ARGUMENTS_REJECTED"}')
        return 2
    output, code = dict(_UNKNOWN), 3
    journal = attempt = audit = None
    try:
        with redirect_stdout(_Discard()), redirect_stderr(_Discard()):
            _load_runtime()
            options = BackupSettings()
            if command in {"create", "inspect", "restore"}:
                from laicai.platform import host_journal as journal

                try:
                    attempt = journal.begin_cli(
                        "backup." + command,
                        forbidden_roots=(getattr(options, "root", None),),
                    )
                except Exception:
                    attempt = journal.Attempt(None, "unconfirmed")
            if options.enabled is not True:
                output = {"status": "disabled"}
            else:
                workspace = Path(__file__).resolve().parents[4]
                kwargs = dict(parameters)
                if command in {"create", "restore"}:
                    kwargs["workspace"] = workspace
                args = (Settings(), options) if command == "create" else (options,)
                output = _public(globals()[command](*args, **kwargs))
            if attempt is not None:
                try:
                    from laicai.platform.host_journal_adapters import backup_result

                    audit = journal.finish_from(
                        attempt, backup_result, "backup." + command, output, options=options
                    )
                except BaseException:
                    audit = {"occurrence_id": attempt.occurrence_id, "status": "unconfirmed"}
            code = 3 if output.get("retention") == "unconfirmed" else 0
    except BaseException as error:
        output, code = dict(_UNKNOWN), 130 if isinstance(error, KeyboardInterrupt) else 3
        if attempt is not None:
            try:
                with redirect_stdout(_Discard()), redirect_stderr(_Discard()):
                    audit = journal.finish_unknown(attempt)
            except BaseException:
                audit = {"occurrence_id": attempt.occurrence_id, "status": "unconfirmed"}
    print(json.dumps(output, sort_keys=True, allow_nan=False))
    if audit is not None:
        try:
            journal.cli_notice(audit)
        except BaseException:
            pass
    return code


if __name__ == "__main__":
    raise SystemExit(main())
