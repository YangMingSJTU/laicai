"""Safe independent Worker control CLI; imports runtime only after safe logging."""

import argparse
import io
import json
import sys
from contextlib import redirect_stderr, redirect_stdout


class Invalid(ValueError):
    pass


class Parser(argparse.ArgumentParser):
    def error(self, _message):
        raise Invalid()


class Discard(io.TextIOBase):
    def write(self, value):
        return len(value)


def arguments(argv):
    flags = [value.split("=", 1)[0] for value in argv if value.startswith("--")]
    if len(flags) != len(set(flags)):
        raise Invalid()
    parser = Parser(prog="laicai.worker_control", allow_abbrev=False)
    commands = parser.add_subparsers(dest="command", required=True, parser_class=Parser)
    prepare = commands.add_parser("prepare", allow_abbrev=False)
    mode = prepare.add_mutually_exclusive_group(required=True)
    mode.add_argument("--research-only", action="store_true")
    mode.add_argument("--full", action="store_true")
    ready = commands.add_parser("ready", allow_abbrev=False)
    ready.add_argument("--control-directory", required=True)
    stop = commands.add_parser("stop", allow_abbrev=False)
    stop.add_argument("--control-directory", required=True)
    stop.add_argument("--timeout-seconds", type=float, default=30)
    result = parser.parse_args(argv)
    if result.command == "stop" and not 0 < result.timeout_seconds <= 30:
        raise Invalid()
    return result


def diagnostic(code):
    try:
        print(code, file=sys.stderr)
    except BaseException:
        pass


def _notice(journal, audit):
    if journal is not None and audit is not None:
        try:
            journal.cli_notice(audit)
        except BaseException:
            pass


def _observed(action, value, *, research_only=None):
    from laicai.platform.host_journal_worker_adapter import worker_result

    return worker_result(action, value, research_only=research_only)


def main(argv=None):
    try:
        from laicai.platform.safe_logging import configure_safe_logging

        configure_safe_logging()
    except BaseException:
        diagnostic("LOCAL_WORKER_CONTROL_UNCONFIRMED")
        return 1
    try:
        args = arguments(sys.argv[1:] if argv is None else argv)
    except SystemExit as error:
        return 0 if error.code == 0 else 2
    except Exception:
        diagnostic("LOCAL_WORKER_CONTROL_INVALID")
        return 2
    control = journal = attempt = audit = None
    try:
        with redirect_stdout(Discard()), redirect_stderr(Discard()):
            from laicai.platform import worker_control as control

            action = "worker.control." + args.command
            if args.command in {"prepare", "stop"}:
                try:
                    from laicai.platform import host_journal as journal

                    attempt = journal.begin_cli(action)
                except BaseException:
                    if journal is not None:
                        attempt = journal.Attempt(None, "unconfirmed")
            try:
                if args.command == "prepare":
                    value = control.prepare(research_only=args.research_only)
                elif args.command == "ready":
                    value = control.ready(args.control_directory)
                else:
                    value = control.stop(
                        directory=args.control_directory, timeout=args.timeout_seconds
                    )
                output = json.dumps(
                    value, ensure_ascii=True, allow_nan=False, sort_keys=True, separators=(",", ":")
                )
            except BaseException:
                if attempt is not None:
                    try:
                        audit = journal.finish_unknown(attempt)
                    except BaseException:
                        audit = {"occurrence_id": attempt.occurrence_id, "status": "unconfirmed"}
                raise
            if attempt is not None:
                try:
                    audit = journal.finish_from(
                        attempt,
                        _observed,
                        action,
                        value,
                        research_only=args.research_only if args.command == "prepare" else None,
                    )
                except BaseException:
                    audit = {"occurrence_id": attempt.occurrence_id, "status": "unconfirmed"}
        print(output)
        return 0
    except Exception as error:
        if control is not None and isinstance(error, control.leaf.NotReady):
            diagnostic("LOCAL_WORKER_CONTROL_NOT_READY")
            return 3
        diagnostic("LOCAL_WORKER_CONTROL_UNCONFIRMED")
        return 1
    finally:
        _notice(journal, audit)


if __name__ == "__main__":
    raise SystemExit(main())
