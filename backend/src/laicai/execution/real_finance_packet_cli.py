"""Explicit private review candidate. Default/help imports no runtime or performs IO."""

import importlib
import io
import json
import re
import sys
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

_HELP = (
    "Usage: python -m laicai.execution.real_finance_packet_cli export "
    "--instrument XSHG:510300 --snapshot LOWER64HEX --view-context ORIGINAL_CONTEXT "
    "--calendar-receipt LOWER64HEX --output ABS_NEW_PRIVATE_DIRECTORY\n"
    "Choose a new leaf under an existing verified private parent. "
    "Private engineering review only; no approval, scheduling or business export grant."
)
_ARGUMENTS = '{"status":"rejected","reason_code":"REAL_FINANCE_PACKET_ARGUMENTS_REJECTED"}'
_UNCONFIRMED = '{"status":"unconfirmed","reason_code":"REAL_FINANCE_PACKET_UNCONFIRMED"}'
_HASH = re.compile(r"[0-9a-f]{64}\Z", re.ASCII)
_CONTEXT = re.compile(r"v1:([0-9a-f]{64}):(none|[0-9a-f]{64}):([1-9][0-9]{0,18})\Z", re.ASCII)


class _Discard(io.TextIOBase):
    @property
    def encoding(self):
        return "utf-8"

    def writable(self):
        return True

    def write(self, value):
        return len(value)


def _diagnostic(value):
    try:
        print(value, file=sys.stderr)
    except BaseException:
        pass


def _options(argv):
    if len(argv) != 11 or argv[0] != "export" or any(type(v) is not str for v in argv):
        raise ValueError
    options = {}
    for index in range(1, 11, 2):
        name, value = argv[index : index + 2]
        if (
            name
            not in {
                "--instrument",
                "--snapshot",
                "--view-context",
                "--calendar-receipt",
                "--output",
            }
            or name in options
        ):
            raise ValueError
        options[name] = value
    match = _CONTEXT.fullmatch(options["--view-context"])
    output = Path(options["--output"])
    if (
        options["--instrument"] != "XSHG:510300"
        or _HASH.fullmatch(options["--snapshot"]) is None
        or _HASH.fullmatch(options["--calendar-receipt"]) is None
        or match is None
        or match[1] != options["--snapshot"]
        or int(match[3]) > 2**63 - 1
        or not output.is_absolute()
        or ".." in output.parts
        or str(output).startswith(("\\\\", "//"))
        or output == Path(output.anchor)
    ):
        raise ValueError
    return {
        "instrument_id": options["--instrument"],
        "snapshot_id": options["--snapshot"],
        "view_context": options["--view-context"],
        "calendar_receipt_id": options["--calendar-receipt"],
        "output": output,
    }


def _export(options):
    config = importlib.import_module("laicai.platform.config")
    reader = importlib.import_module("laicai.execution.real_finance_packet_read")
    writer = importlib.import_module("laicai.execution.real_finance_packet_files")
    settings = config.Settings()
    # The reader owns its transaction/engine and must return only after cleanup.
    result = reader.read_candidate(
        settings,
        instrument_id=options["instrument_id"],
        snapshot_id=options["snapshot_id"],
        view_context=options["view_context"],
        calendar_receipt_id=options["calendar_receipt_id"],
    )
    written = writer.write_review(
        result.packet,
        output=options["output"],
        read_started_at=result.read_started_at,
        read_completed_at=result.read_completed_at,
    )
    if (
        type(written) is not dict
        or written.get("status") != "candidate_only"
        or type(written.get("candidate_id")) is not str
        or _HASH.fullmatch(written["candidate_id"]) is None
    ):
        raise ValueError
    return written


def _candidate_observed(written, *, output):
    # finish_from never calls this builder when registration is disabled/unknown.
    from laicai.platform.host_journal_candidate_adapter import candidate_result

    return candidate_result(written, output=output)


def _notice(journal, audit):
    if journal is not None and audit is not None:
        try:
            journal.cli_notice(audit)
        except BaseException:
            pass


def main(argv=None):
    journal = attempt = audit = None
    try:
        args = list(sys.argv[1:] if argv is None else argv)
        if args in ([], ["--help"], ["export", "--help"]):
            print(_HELP)
            return 0
        options = _options(args)
    except BaseException:
        _diagnostic(_ARGUMENTS)
        return 2
    try:
        # Configure the original safe stderr before any runtime import. Direct
        # runtime prints are discarded without retaining their arbitrary text.
        with redirect_stdout(_Discard()), redirect_stderr(_Discard()):
            logging = importlib.import_module("laicai.platform.safe_logging")
            logging.configure_safe_logging(stream=sys.__stderr__)
            try:
                from laicai.platform import host_journal as journal

                attempt = journal.begin_cli(
                    "review_candidate.write", forbidden_roots=(options["output"],)
                )
            except BaseException:
                if journal is not None:
                    attempt = journal.Attempt(None, "unconfirmed")
            try:
                written = _export(options)
            except BaseException:
                if attempt is not None:
                    try:
                        audit = journal.finish_unknown(attempt)
                    except BaseException:
                        audit = {"occurrence_id": attempt.occurrence_id, "status": "unconfirmed"}
                raise
            result = {"status": "candidate_only", "candidate_id": written["candidate_id"]}
            if attempt is not None:
                try:
                    audit = journal.finish_from(
                        attempt, _candidate_observed, written, output=options["output"]
                    )
                except BaseException:
                    audit = {"occurrence_id": attempt.occurrence_id, "status": "unconfirmed"}
        print(json.dumps(result, ensure_ascii=True, allow_nan=False, separators=(",", ":")))
        _notice(journal, audit)
        return 0
    except BaseException as error:
        _diagnostic(_UNCONFIRMED)
        _notice(journal, audit)
        return 130 if isinstance(error, KeyboardInterrupt) else 1


if __name__ == "__main__":
    raise SystemExit(main())
