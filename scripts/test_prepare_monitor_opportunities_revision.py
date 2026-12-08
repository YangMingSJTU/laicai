"""CLI protocol tests only; no process, SQL, Task or source is used."""

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

PATH = Path(__file__).with_name("prepare_monitor_opportunities_revision.py")
SPEC = importlib.util.spec_from_file_location("opportunity_revision_cli", PATH)
CLI = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CLI)
BASE = ["--root", "TEST/root", "--predecessor", "a" * 32, "--predecessor-sha", "b" * 64]
REVIEW = ["--review-id", "c" * 32, "--review-sha", "d" * 64]
ARTIFACTS = [
    "--relay-config",
    "TEST/relay.json",
    "--static-dir",
    "TEST/site",
    "--opportunities-root",
    "TEST/opportunities",
    "--opportunities-config-sha",
    "e" * 64,
]


@pytest.mark.parametrize(
    "operation,args",
    [
        ("check", []),
        ("prepare", REVIEW),
        ("prepare", REVIEW + ARTIFACTS[:-2]),
        ("capture", ["--run"]),
        ("migrate", REVIEW),
    ],
)
def test_incomplete_or_execution_arguments_do_not_import(monkeypatch, operation, args):
    monkeypatch.setattr(CLI, "implementation", lambda: pytest.fail("unexpected runtime import"))
    with pytest.raises(SystemExit) as exc:
        CLI.main([operation, *BASE, *args])
    assert exc.value.code == 2


def test_capture_has_only_original_explicit_identity(monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(
        CLI,
        "implementation",
        lambda: SimpleNamespace(
            capture_predecessor=lambda *args: (
                calls.append(args) or {"review_id": "1" * 32, "review_sha256": "2" * 64}
            ),
        ),
    )
    assert CLI.main(["capture", *BASE]) == 0
    assert calls == [(Path("TEST/root"), "a" * 32, "b" * 64)]
    assert json.loads(capsys.readouterr().out)["review_id"] == "1" * 32


def test_prepare_forwards_exact_bound_configuration_and_cannot_activate(monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(
        CLI,
        "implementation",
        lambda: SimpleNamespace(
            control=SimpleNamespace(_read=lambda path: ({"TEST": "relay"}, "0" * 64)),
            prepare_opportunities=lambda *args, **kwargs: (
                calls.append((args, kwargs))
                or SimpleNamespace(deployment_id="1" * 32, deployment_seal="2" * 64)
            ),
        ),
    )
    assert CLI.main(["prepare", *BASE, *REVIEW, *ARTIFACTS]) == 0
    assert calls == [
        (
            (
                Path("TEST/root"),
                "a" * 32,
                "b" * 64,
                {"TEST": "relay"},
                Path("TEST/site"),
                {"root": str(Path("TEST/opportunities")), "config_sha256": "e" * 64},
            ),
            {"review_id": "c" * 32, "review_seal": "d" * 64, "review_note": None},
        )
    ]
    assert json.loads(capsys.readouterr().out)["status"] == "prepared"


def test_failure_has_static_protocol_and_preserves_unknown(monkeypatch, capsys):
    def fail():
        print("TEST private diagnostic")
        raise RuntimeError("TEST private diagnostic")

    monkeypatch.setattr(CLI, "implementation", fail)
    assert CLI.main(["capture", *BASE]) == 3
    result = capsys.readouterr()
    assert result.out == ""
    assert result.err == "MONITOR_OPPORTUNITIES_REVISION_UNCONFIRMED\n"
