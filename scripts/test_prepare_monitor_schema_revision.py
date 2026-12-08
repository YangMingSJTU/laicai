"""CLI boundaries only: never runs a real migration or control command."""

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

PATH = Path(__file__).with_name("prepare_monitor_schema_revision.py")
SPEC = importlib.util.spec_from_file_location("schema_revision_cli", PATH)
CLI = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CLI)
BASE = ["--root", "TEST/root", "--predecessor", "a" * 32, "--predecessor-sha", "b" * 64]
REVIEW = ["--review-id", "c" * 32, "--review-sha", "d" * 64]


@pytest.mark.parametrize(
    "operation,args",
    [
        ("migrate", REVIEW),
        ("prepare", REVIEW),
        ("check", []),
        ("capture", ["--run"]),
        ("prepare", REVIEW + ["--run"]),
    ],
)
def test_rejected_arguments_never_import_or_mutate(monkeypatch, operation, args):
    monkeypatch.setattr(CLI, "implementation", lambda: pytest.fail("unexpected runtime import"))
    with pytest.raises(SystemExit) as exit_info:
        CLI.main([operation, *BASE, *args])
    assert exit_info.value.code == 2


def test_capture_forwards_exact_original_identity(monkeypatch, capsys):
    calls = []
    module = SimpleNamespace(
        capture_predecessor=lambda *args: (
            calls.append(args) or {"review_id": "e" * 32, "review_sha256": "f" * 64}
        )
    )
    monkeypatch.setattr(CLI, "implementation", lambda: module)
    assert CLI.main(["capture", *BASE]) == 0
    assert calls == [(Path("TEST/root"), "a" * 32, "b" * 64)]
    assert json.loads(capsys.readouterr().out)["review_id"] == "e" * 32


def test_arbitrary_exception_never_becomes_protocol(monkeypatch, capsys):
    def fail():
        print("TEST secret diagnostic")
        raise RuntimeError("TEST secret diagnostic")

    monkeypatch.setattr(CLI, "implementation", fail)
    assert CLI.main(["capture", *BASE]) == 3
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "MONITOR_SCHEMA_REVISION_UNCONFIRMED\n"


def test_prepare_requires_all_reviewed_artifacts(monkeypatch, capsys):
    calls = []
    module = SimpleNamespace(
        control=SimpleNamespace(_read=lambda path: ({"TEST": "relay"}, "a" * 64)),
        prepare_upgrade=lambda *args, **kwargs: (
            calls.append((args, kwargs))
            or SimpleNamespace(deployment_id="e" * 32, deployment_seal="f" * 64)
        ),
    )
    monkeypatch.setattr(CLI, "implementation", lambda: module)
    assert (
        CLI.main(
            [
                "prepare",
                *BASE,
                *REVIEW,
                "--migration-id",
                "1" * 32,
                "--migration-sha",
                "2" * 64,
                "--relay-config",
                "TEST/relay.json",
                "--static-dir",
                "TEST/static",
            ]
        )
        == 0
    )
    assert calls[0][1] == {
        "review_id": "c" * 32,
        "review_seal": "d" * 64,
        "migration_id": "1" * 32,
        "migration_seal": "2" * 64,
    }
    assert json.loads(capsys.readouterr().out)["status"] == "prepared"
