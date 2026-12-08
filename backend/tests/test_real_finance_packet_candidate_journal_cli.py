"""Actual coordinator/files with closed CLI source seams; no PG or real export."""

import json
from contextlib import redirect_stderr, redirect_stdout

import pytest
from test_host_journal_candidate_adapter import NOW
from test_host_journal_candidate_adapter import storage as storage
from test_real_finance_packet_cli import IDENTIFIER, arguments
from test_real_finance_packet_cli import runtime as runtime

from laicai.execution import real_finance_packet_cli as cli
from laicai.platform import host_journal as journal
from laicai.platform import host_journal_candidate_adapter as adapter
from laicai.platform import host_journal_files as files


@pytest.fixture(autouse=True)
def isolate_configuration(monkeypatch):
    for name in tuple(journal.files.os.environ):
        if name.startswith(("LAICAI_", "PG")):
            monkeypatch.delenv(name)


@pytest.fixture
def enabled(tmp_path, storage, runtime, monkeypatch):
    root = files.open_root(tmp_path / "journal", create=True, now=NOW)
    monkeypatch.setenv("LAICAI_HOST_JOURNAL_ROOT", str(root.path))
    contexts = []

    def context():
        contexts.append(True)
        return {
            "api_instance_id": None,
            "schema_revision": "0050_sensitive_access",
            "source_fingerprint": None,
            "access_policy_fingerprint": None,
        }

    monkeypatch.setattr(journal, "cli_context", context)
    output, result, raw = storage
    runtime.written = result
    args = arguments()
    args[args.index("--output") + 1] = str(output)
    return root, args, output, raw, contexts


def notices(captured):
    return [
        json.loads(line)
        for line in captured.err.splitlines()
        if line.startswith('{"contract": "host-journal-registration/v1"')
    ]


def test_private_export_retains_original_writer_four_fields(runtime):
    with redirect_stdout(cli._Discard()), redirect_stderr(cli._Discard()):
        logging = cli.importlib.import_module("laicai.platform.safe_logging")
        logging.configure_safe_logging(stream=cli.sys.__stderr__)
        result = cli._export(cli._options(arguments()))
    assert result is runtime.written
    assert set(result) == {"status", "candidate_id", "output", "receipt"}
    assert runtime.events.count("read") == runtime.events.count("write") == 1


def test_default_disabled_has_zero_adapter_context_or_journal_root_io(runtime, monkeypatch, capsys):
    def forbidden(*_args, **_kwargs):
        pytest.fail("disabled journal must not inspect metadata or root/context")

    monkeypatch.setattr(journal, "cli_context", forbidden)
    monkeypatch.setattr(journal.files, "open_root", forbidden)
    monkeypatch.setattr(adapter, "candidate_result", forbidden)
    assert cli.main(arguments()) == 0
    captured = capsys.readouterr()
    assert captured.out == '{"status":"candidate_only","candidate_id":"' + IDENTIFIER + '"}\n'
    assert captured.err == ""
    assert runtime.events.count("read") == runtime.events.count("write") == 1


def test_enabled_success_records_receipt_and_notice_is_outside_discard(enabled, runtime, capsys):
    root, args, output, raw, contexts = enabled
    originals = {p.name: p.read_bytes() for p in output.iterdir()}
    assert cli.main(args) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out) == {
        "status": "candidate_only",
        "candidate_id": runtime.written["candidate_id"],
    }
    assert len(notices(captured)) == 1 and notices(captured)[0]["status"] == "recorded"
    assert "PRIVATE_CLI_SECRET" not in captured.out + captured.err
    assert str(output) not in captured.out + captured.err
    assert runtime.events.count("read") == runtime.events.count("write") == len(contexts) == 1
    records = files.read_all(root)
    assert len(records) == 1 and records[0].finished.outcome == "candidate_only"
    assert records[0].finished.details.files.receipt.bytes == len(raw)
    assert records[0].finished.object.id == runtime.written["candidate_id"]
    assert records[0].finished.occurred_at != records[0].finished.details.files_verified_at
    assert {p.name: p.read_bytes() for p in output.iterdir()} == originals


def test_original_inner_notice_is_really_discarded(enabled, capsys):
    with redirect_stdout(cli._Discard()), redirect_stderr(cli._Discard()):
        journal.cli_notice({"status": "unconfirmed", "occurrence_id": None})
    assert capsys.readouterr().err == ""
    _, args, _, _, _ = enabled
    assert cli.main(args) == 0
    assert len(notices(capsys.readouterr())) == 1


@pytest.mark.parametrize(
    "error", [ValueError("private metadata"), KeyboardInterrupt("private metadata")]
)
@pytest.mark.parametrize("phase", ["begin", "adapter", "finish"])
def test_auxiliary_failure_keeps_business_and_does_not_retry(
    enabled, runtime, monkeypatch, capsys, phase, error
):
    root, args, output, _, _ = enabled
    originals = {p.name: p.read_bytes() for p in output.iterdir()}

    def fail(*_args, **_kwargs):
        raise error

    target, name = {
        "begin": (journal, "begin_cli"),
        "adapter": (adapter, "candidate_result"),
        "finish": (journal, "finish_from"),
    }[phase]
    monkeypatch.setattr(target, name, fail)
    assert cli.main(args) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out)["candidate_id"] == runtime.written["candidate_id"]
    assert notices(captured)[0]["status"] == "unconfirmed"
    assert "private metadata" not in captured.err
    assert runtime.events.count("read") == runtime.events.count("write") == 1
    assert {p.name: p.read_bytes() for p in output.iterdir()} == originals
    rows = files.read_all(root)
    assert len(rows) == (0 if phase == "begin" else 1)
    assert all(r.finished is None and r.journal_status == "unconfirmed" for r in rows)


@pytest.mark.parametrize(
    "error", [ValueError("private notice"), KeyboardInterrupt("private notice")]
)
def test_notice_failure_keeps_original_stdout_exit(enabled, runtime, monkeypatch, capsys, error):
    _, args, _, _, _ = enabled
    calls = []

    def fail(value):
        calls.append(value)
        raise error

    monkeypatch.setattr(journal, "cli_notice", fail)
    assert cli.main(args) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out)["candidate_id"] == runtime.written["candidate_id"]
    assert captured.err == "" and len(calls) == 1


@pytest.mark.parametrize("interrupted", [False, True])
def test_original_business_failure_never_guesses_partial_files(
    enabled, runtime, monkeypatch, capsys, interrupted
):
    root, args, _, _, _ = enabled
    runtime.read_error = (
        KeyboardInterrupt("private primary") if interrupted else ValueError("private primary")
    )
    monkeypatch.setattr(
        adapter, "candidate_result", lambda *_a, **_k: pytest.fail("no complete writer")
    )
    assert cli.main(args) == (130 if interrupted else 1)
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err.splitlines()[0] == cli._UNCONFIRMED
    assert "private primary" not in captured.err
    assert runtime.events.count("read") == 1 and runtime.events.count("write") == 0
    record = files.read_all(root)[0]
    assert record.finished.outcome == "unconfirmed" and record.finished.object is None
    assert record.finished.source_refs == [] and record.finished.details is None


@pytest.mark.parametrize("kind", ["missing_receipt", "wrong_descriptor"])
def test_bad_metadata_keeps_original_business_projection(enabled, runtime, capsys, kind):
    _, args, _, _, _ = enabled
    if kind == "missing_receipt":
        del runtime.written["receipt"]
    else:
        runtime.written["receipt"]["sha256"] = "0" * 64
    assert cli.main(args) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out)["candidate_id"] == runtime.written["candidate_id"]
    assert notices(captured)[0]["status"] == "unconfirmed"


@pytest.mark.parametrize("interrupted", [False, True])
@pytest.mark.parametrize("phase", ["read", "write"])
def test_secondary_finish_failure_preserves_original_business_exit(
    enabled, runtime, monkeypatch, capsys, interrupted, phase
):
    root, args, output, _, _ = enabled
    originals = {p.name: p.read_bytes() for p in output.iterdir()}
    primary = KeyboardInterrupt("private primary") if interrupted else ValueError("private primary")
    setattr(runtime, phase + "_error", primary)

    def fail(*_args, **_kwargs):
        raise KeyboardInterrupt("private secondary")

    monkeypatch.setattr(journal, "finish_unknown", fail)
    monkeypatch.setattr(
        adapter, "candidate_result", lambda *_a, **_k: pytest.fail("partial writer")
    )
    assert cli.main(args) == (130 if interrupted else 1)
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err.splitlines()[0] == cli._UNCONFIRMED
    assert "private primary" not in captured.err and "private secondary" not in captured.err
    assert notices(captured)[0]["status"] == "unconfirmed"
    assert runtime.events.count("read") == 1
    assert runtime.events.count("write") == (1 if phase == "write" else 0)
    rows = files.read_all(root)
    assert len(rows) == 1 and rows[0].finished is None
    assert {p.name: p.read_bytes() for p in output.iterdir()} == originals


def test_overlap_refuses_registration_before_context_or_builder(
    enabled, runtime, monkeypatch, capsys
):
    root, args, output, _, contexts = enabled
    args[args.index("--output") + 1] = str(root.path / "new-output")
    runtime.written["output"] = str(root.path / "new-output")
    monkeypatch.setattr(
        adapter, "candidate_result", lambda *_a, **_k: pytest.fail("unstarted builder")
    )
    assert cli.main(args) == 0
    assert notices(capsys.readouterr())[0]["status"] == "unconfirmed"
    assert files.read_all(root) == () and contexts == [] and output.is_dir()
