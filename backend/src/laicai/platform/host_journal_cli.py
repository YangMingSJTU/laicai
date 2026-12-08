"""Explicit private-root setup/read; no business commands or database access."""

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


def arguments(args):
    if len(args) != 3 or args[0] not in {"init", "read"} or args[1] != "--root":
        raise ValueError
    value = args[2]
    if type(value) is not str or any(char in value for char in '\r\n\0"'):
        raise ValueError
    path = Path(value)
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError
    return args[0], path


def main(argv=None):
    try:
        original = sys.stderr
        with redirect_stdout(_Discard()), redirect_stderr(_Discard()):
            configure_safe_logging(stream=original)
    except BaseException:
        print('{"status":"unconfirmed","reason_code":"HOST_JOURNAL_UNAVAILABLE"}')
        return 3
    try:
        args = list(sys.argv[1:] if argv is None else argv)
        if args == ["--help"]:
            print(
                "Usage: python -m laicai.platform.host_journal_cli init|read --root ABSOLUTE_PATH\n"
                "Default off. init creates one new private directory under an existing parent; "
                "it never adopts or repairs a root. Configure LAICAI_HOST_JOURNAL_ROOT explicitly."
            )
            return 0
        command, path = arguments(args)
    except BaseException:
        print('{"status":"rejected","reason_code":"HOST_JOURNAL_ARGUMENTS_REJECTED"}')
        return 2
    output = {"status": "unconfirmed", "reason_code": "HOST_JOURNAL_UNAVAILABLE"}
    code = 3
    try:
        with redirect_stdout(_Discard()), redirect_stderr(_Discard()):
            from laicai.platform import host_journal as journal
            from laicai.platform import host_journal_files as files

            forbidden = journal.configured_forbidden()
            path = journal.placement(path, forbidden_roots=forbidden)
            if command == "init":
                root = files.open_root(path, create=True, now=journal.now())
                output = {"status": "initialized", "root_id": root.descriptor.root_id}
            else:
                output = journal.read_page(
                    path, checked_at=journal.now(), forbidden_roots=forbidden
                ).model_dump(mode="json")
            code = 0
    except BaseException:
        pass
    print(json.dumps(output, sort_keys=True, ensure_ascii=True, allow_nan=False))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
