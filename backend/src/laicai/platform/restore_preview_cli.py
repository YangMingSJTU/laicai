"""Finite explicit restore-preview entry. Default help performs no runtime IO."""

import json
import re
import sys
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from laicai.platform.safe_logging import configure_safe_logging


class _Discard:
    def write(self, value):
        return len(value)

    def flush(self):
        pass


def arguments(values):
    if (
        len(values) == 5
        and values[:2] == ["start", "--backup-id"]
        and re.fullmatch(r"[0-9a-f]{32}", values[2])
        and values[3] == "--port"
        and re.fullmatch(r"[1-9][0-9]{3,4}", values[4])
        and 1024 <= int(values[4]) <= 65535
    ):
        return "start", {"backup_id": values[2], "port": int(values[4])}
    if len(values) == 3 and values[:2] == ["stop", "--descriptor"]:
        path = Path(values[2])
        if path.is_absolute() and path.name == "descriptor.json":
            return "stop", {"descriptor_path": path}
    raise ValueError


def main(argv=None):
    values = list(sys.argv[1:] if argv is None else argv)
    if values in ([], ["--help"]):
        print(
            "Usage: python -m laicai.platform.restore_preview_cli "
            "start --backup-id LOWER32HEX --port PORT | stop --descriptor ABSOLUTE_PATH\n"
            "Always restores a fresh, retained database; starts only a read-only local API. "
            "No Worker, schedule, current-service takeover or deletion. "
            "Existing explicit LAICAI_BACKUP_* configuration is required for start."
        )
        return 0
    try:
        command, options = arguments(values)
    except (ValueError, TypeError):
        print('{"status":"rejected","reason_code":"RESTORE_PREVIEW_ARGUMENTS_REJECTED"}')
        return 2
    runtime = None
    try:
        original_stderr = sys.stderr
        with redirect_stdout(_Discard()), redirect_stderr(_Discard()):
            configure_safe_logging(stream=original_stderr)
            from laicai.platform import restore_preview as runtime

            if command == "start":
                from laicai.platform.config import Settings
                from laicai.platform.local_backup_service import BackupSettings

                result = runtime.start(
                    BackupSettings(),
                    settings=Settings(),
                    workspace=Path(__file__).resolve().parents[4],
                    **options,
                )
            else:
                result = runtime.stop(**options)
        print(json.dumps(result, ensure_ascii=True, sort_keys=True, separators=(",", ":")))
        return 0
    except BaseException as error:
        value = {"status": "unconfirmed", "reason_code": "RESTORE_PREVIEW_UNCONFIRMED"}
        if runtime is not None and type(error) is runtime.PreviewRejected:
            identifier = error.operation_id
            if type(identifier) is str and re.fullmatch(r"[0-9a-f]{32}", identifier):
                value["operation_id"] = identifier
        print(json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":")))
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
