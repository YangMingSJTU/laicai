"""Safe local API control shell; business/runtime imports follow safe logging."""

import argparse
import io
import json
import sys
from contextlib import redirect_stderr, redirect_stdout


class InvalidArguments(ValueError):
    pass


class Parser(argparse.ArgumentParser):
    def error(self, _message):
        raise InvalidArguments()


class _Discard(io.TextIOBase):
    def write(self, value):
        return len(value)


def _port(value):
    number = int(value)
    if not 1024 <= number <= 65535 or str(number) != value:
        raise InvalidArguments()
    return number


def arguments(argv):
    flags = [item.split("=", 1)[0] for item in argv if item.startswith("--")]
    if len(flags) != len(set(flags)):
        raise InvalidArguments()
    parser = Parser(prog="laicai.local_control", allow_abbrev=False)
    commands = parser.add_subparsers(dest="command", required=True, parser_class=Parser)
    prepare = commands.add_parser("prepare", allow_abbrev=False)
    prepare.add_argument("--host", choices=("127.0.0.1",), required=True)
    prepare.add_argument("--port", type=_port, required=True)
    ready = commands.add_parser("ready", allow_abbrev=False)
    ready.add_argument("--control-directory", required=True)
    probe = commands.add_parser("probe", allow_abbrev=False)
    probe.add_argument("--port", type=_port, required=True)
    probe.add_argument("--timeout-seconds", type=float, default=9)
    stop = commands.add_parser("stop", allow_abbrev=False)
    target = stop.add_mutually_exclusive_group(required=True)
    target.add_argument("--control-directory")
    target.add_argument("--port", type=_port)
    stop.add_argument("--timeout-seconds", type=float, default=30)
    result = parser.parse_args(argv)
    if result.command == "stop" and not 0 < result.timeout_seconds <= 30:
        raise InvalidArguments()
    if result.command == "probe" and not 0 < result.timeout_seconds <= 9:
        raise InvalidArguments()
    return result


def main(argv=None):
    try:
        from laicai.platform.safe_logging import configure_safe_logging

        configure_safe_logging()
    except BaseException:
        print("LOCAL_API_CONTROL_UNCONFIRMED", file=sys.stderr)
        return 1
    try:
        args = arguments(sys.argv[1:] if argv is None else argv)
    except SystemExit as error:
        return 0 if error.code == 0 else 2
    except Exception:
        print("LOCAL_API_CONTROL_INVALID", file=sys.stderr)
        return 2
    control = None
    try:
        with redirect_stdout(_Discard()), redirect_stderr(_Discard()):
            from laicai.platform import local_control as control

            if args.command == "prepare":
                value = control.prepare(host=args.host, port=args.port)
            elif args.command == "ready":
                value = control.ready(args.control_directory)
            elif args.command == "probe":
                value = control.probe(port=args.port, timeout=args.timeout_seconds)
            else:
                value = control.stop(
                    directory=args.control_directory, port=args.port, timeout=args.timeout_seconds
                )
            encoded = json.dumps(
                value, ensure_ascii=True, allow_nan=False, sort_keys=True, separators=(",", ":")
            )
        print(encoded)
        return 0
    except Exception as error:
        if control is not None and isinstance(error, control.NotReady):
            print("LOCAL_API_CONTROL_NOT_READY", file=sys.stderr)
            return 3
        print("LOCAL_API_CONTROL_UNCONFIRMED", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
