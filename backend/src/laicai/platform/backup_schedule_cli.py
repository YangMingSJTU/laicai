"""Finite explicit plan CLI. Import, help and bad arguments never touch a plan."""

import json
import sys
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from laicai.platform.safe_logging import configure_safe_logging


class _Discard:
    def write(self, value):
        return len(value)

    def flush(self):
        pass


def _arguments(args):
    if (
        len(args) < 3
        or args[0] not in {"plan", "install", "status", "remove", "run"}
        or args[1] != "--plan-root"
    ):
        raise ValueError
    path = Path(args[2])
    if not path.is_absolute() or ".." in path.parts or any(c in str(path) for c in '\r\n\0"'):
        raise ValueError
    binding = {"state": "disabled", "root": None}
    if len(args) != 3:
        if args[0] != "run" or len(args) not in {5, 7} or args[3] != "--host-journal-mode":
            raise ValueError
        if len(args) == 7 and args[5] != "--host-journal-root":
            raise ValueError
        from laicai.platform.backup_schedule_windows import _journal_binding

        binding = _journal_binding({"state": args[4], "root": args[6] if len(args) == 7 else None})
    return args[0], path, binding


def main(argv=None):
    try:
        original = sys.stderr
        with redirect_stdout(_Discard()), redirect_stderr(_Discard()):
            configure_safe_logging(stream=original)
        args = list(sys.argv[1:] if argv is None else argv)
        if args == ["--help"]:
            print(
                "Usage: python -m laicai.platform.backup_schedule_cli "
                "plan|install|status|remove|run --plan-root ABSOLUTE_PATH\n"
                "run may add --host-journal-mode disabled|configured|unconfirmed; "
                "configured also requires --host-journal-root ABSOLUTE_PATH. "
                "A run without these flags has audit disabled and never adopts terminal settings.\n"
                "plan requires an initialized private backup root and enabled backup settings. "
                "Only the current logged-in Windows user is supported. "
                "No password belongs in arguments. Removing a plan never removes archives."
            )
            return 0
        command, root, binding = _arguments(args)
    except BaseException:
        print('{"status":"rejected","reason_code":"SCHEDULE_ARGUMENTS_REJECTED"}')
        return 2
    output = {"status": "unconfirmed", "reason_code": "SCHEDULE_OUTCOME_UNCONFIRMED"}
    code = 3
    journal = attempt = audit = None
    try:
        with redirect_stdout(_Discard()), redirect_stderr(_Discard()):
            from laicai.platform import backup_schedule as service
            from laicai.platform.config import Settings

            if command in {"plan", "install", "remove", "run"}:
                from laicai.platform import host_journal as journal

                try:
                    if command == "run" and binding["state"] == "unconfirmed":
                        attempt = journal.Attempt(None, "unconfirmed")
                    elif command == "run":
                        attempt = journal.begin_cli(
                            "backup.schedule.run",
                            forbidden_roots=(root,),
                            root_path=Path(binding["root"])
                            if binding["state"] == "configured"
                            else None,
                        )
                    else:
                        attempt = journal.begin_cli(
                            "backup.schedule." + command, forbidden_roots=(root,)
                        )
                except Exception:
                    attempt = journal.Attempt(None, "unconfirmed")
            if command == "plan":
                from laicai.platform.local_backup_service import BackupSettings

                output = service.plan(
                    Settings(),
                    BackupSettings(),
                    plan_root=root,
                    workspace=Path(__file__).resolve().parents[4],
                )
            elif command == "status":
                output = service.status(Settings(), plan_root=root)
            else:
                output = getattr(service, command)(root)
            if type(output) is not dict:
                raise ValueError
            if command == "plan" and output == {"status": "disabled"}:
                code = 0
            elif command == "status":
                if set(output) != {
                    "contract",
                    "checked_at",
                    "state",
                    "reason_code",
                    "plan",
                    "last_run",
                    "last_archive",
                }:
                    raise ValueError
                code = 3 if output["state"] == "unavailable" else 0
            else:
                keys = (
                    {"status", "plan_id", "run_id"} if command == "run" else {"status", "plan_id"}
                )
                allowed = {
                    "plan": {"planned"},
                    "install": {"installed"},
                    "remove": {"removed"},
                    "run": {"created", "not_due", "rejected", "unconfirmed"},
                }
                if set(output) != keys or output["status"] not in allowed[command]:
                    raise ValueError
                service._id(output["plan_id"])
                if command == "run":
                    service._id(output["run_id"])
                code = (
                    3
                    if output["status"] == "unconfirmed"
                    else 2
                    if output["status"] == "rejected"
                    else 0
                )
            if attempt is not None:
                try:
                    if command == "run":
                        from laicai.platform.host_journal_adapters import schedule_run_result

                        audit = journal.finish_from(
                            attempt,
                            schedule_run_result,
                            output,
                            plan_root=root,
                            journal_binding=binding,
                        )
                    else:
                        from laicai.platform.host_journal_adapters import schedule_result

                        audit = journal.finish_from(
                            attempt,
                            schedule_result,
                            "backup.schedule." + command,
                            output,
                            plan_root=root,
                        )
                except BaseException:
                    audit = {"occurrence_id": attempt.occurrence_id, "status": "unconfirmed"}
    except BaseException:
        output, code = {"status": "unconfirmed", "reason_code": "SCHEDULE_OUTCOME_UNCONFIRMED"}, 3
        if attempt is not None:
            try:
                with redirect_stdout(_Discard()), redirect_stderr(_Discard()):
                    audit = journal.finish_unknown(attempt)
            except BaseException:
                audit = {"occurrence_id": attempt.occurrence_id, "status": "unconfirmed"}
    print(json.dumps(output, ensure_ascii=True, allow_nan=False))
    if audit is not None:
        try:
            journal.cli_notice(audit)
        except BaseException:
            pass
    return code


if __name__ == "__main__":
    raise SystemExit(main())
