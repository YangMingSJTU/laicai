"""Closed child protocol and watchdog/real-venv bootstrap checks without HTTP."""

import importlib.util
import json
import os
import site
import subprocess
import sys
import sysconfig
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_moutai_share_evidence_collection import bundle

from laicai.market.providers import _moutai_share_evidence_bootstrap as bootstrap
from laicai.market.providers import _moutai_share_evidence_child as child
from laicai.market.providers import moutai_share_evidence_collection as source


def test_child_discards_runtime_prints_and_emits_one_complete_closed_json(monkeypatch, capsys):
    original = bundle()

    def collect(*, deadline):
        print("private diagnostics")
        print("private stderr", file=sys.stderr)
        assert deadline == 123
        return original

    monkeypatch.setattr(child, "collect", collect)
    assert child.main(deadline=123) == 0
    captured = capsys.readouterr()
    assert captured.err == "" and "private" not in captured.out
    assert source.validate_bundle(json.loads(captured.out)) == original


@pytest.mark.parametrize(
    "error",
    [
        RuntimeError("private"),
        source.CollectionRejected("private"),
        source.CollectionRejected("MOUTAI_SHARE_EVIDENCE_COLLECTION_TIMEOUT"),
    ],
)
def test_child_failure_codes_never_render_arbitrary_exception_content(monkeypatch, capsys, error):
    def collect(**kwargs):
        raise error

    monkeypatch.setattr(child, "collect", collect)
    assert child.main(deadline=123) == 1
    captured = capsys.readouterr()
    assert captured.err == "" and "private" not in captured.out
    assert json.loads(captured.out)["error"] in source.ERROR_CODES


def test_child_revalidates_the_complete_payload_before_stdout(monkeypatch, capsys):
    original = bundle().model_copy(update={"permission": True})
    monkeypatch.setattr(child, "collect", lambda **kwargs: original)
    assert child.main(deadline=123) == 1
    assert json.loads(capsys.readouterr().out) == {
        "error": "MOUTAI_SHARE_EVIDENCE_COLLECTION_BUNDLE_INVALID"
    }


def test_child_protocol_size_is_checked_before_any_success_payload(monkeypatch, capsys):
    monkeypatch.setattr(child, "collect", lambda **kwargs: bundle())
    monkeypatch.setattr(child, "MAX_PROTOCOL_BYTES", 1)
    assert child.main(deadline=123) == 1
    assert json.loads(capsys.readouterr().out) == {
        "error": "MOUTAI_SHARE_EVIDENCE_COLLECTION_PROTOCOL_INVALID"
    }


def test_watchdog_uses_original_remaining_deadline_before_runtime_import(monkeypatch):
    calls = []
    monkeypatch.setattr(bootstrap.time, "monotonic", lambda: 100)
    timer = SimpleNamespace(start=lambda: calls.append("started"), daemon=False)
    monkeypatch.setattr(
        bootstrap.threading,
        "Timer",
        lambda delay, fn, *, args: calls.append((delay, fn, args)) or timer,
    )
    bootstrap._start_watchdog(110)
    assert calls[0][0] == 10 and calls[0][2] == (124,)
    assert calls[-1] == "started" and timer.daemon is True


@pytest.mark.parametrize("deadline", [True, 100, 151, float("nan"), float("inf")])
def test_watchdog_cannot_restart_or_expand_its_original_budget(monkeypatch, deadline):
    monkeypatch.setattr(bootstrap.time, "monotonic", lambda: 100)
    with pytest.raises(ValueError):
        bootstrap._start_watchdog(deadline)


def test_bootstrap_installs_watchdog_then_standard_venv_before_runtime(monkeypatch):
    events = []
    monkeypatch.setattr(bootstrap.sys, "path", list(bootstrap.sys.path))
    prefix, packages = Path(sys.prefix).resolve(), Path(sysconfig.get_path("purelib")).resolve()
    monkeypatch.setattr(
        bootstrap.sys, "argv", [bootstrap.__file__, str(prefix), str(packages), "110"]
    )
    monkeypatch.setattr(bootstrap, "_start_watchdog", lambda at: events.append(("watchdog", at)))
    monkeypatch.setattr(
        bootstrap, "_activate_venv", lambda left, right: events.append(("site", left, right))
    )

    def runtime(*, deadline):
        assert events == [("watchdog", 110.0), ("site", prefix, packages)]
        assert len(bootstrap.sys.argv) == 1
        assert deadline == 110
        events.append("runtime")
        return 0

    monkeypatch.setattr(child, "main", runtime)
    assert bootstrap.main() == 0
    assert events[-1] == "runtime"


def test_standard_site_is_called_and_package_origins_must_remain_in_verified_venv(monkeypatch):
    prefix, packages = Path(sys.prefix).resolve(), Path(sysconfig.get_path("purelib")).resolve()
    called = []
    monkeypatch.setattr(site, "main", lambda: called.append("standard-site"))
    bootstrap._activate_venv(prefix, packages)
    assert called == ["standard-site"]
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: SimpleNamespace(origin=__file__))
    with pytest.raises(ValueError):
        bootstrap._activate_venv(prefix, packages)


def test_wrong_declared_venv_rejects_before_site_hooks(monkeypatch):
    called = []
    monkeypatch.setattr(site, "main", lambda: called.append("unexpected"))
    with pytest.raises(ValueError):
        bootstrap._activate_venv(
            Path(sys.base_prefix).resolve(), Path(sysconfig.get_path("purelib"))
        )
    assert called == []


def test_failed_standard_venv_activation_keeps_stdout_protocol_closed(monkeypatch, capsys):
    monkeypatch.setattr(
        bootstrap.sys,
        "argv",
        [bootstrap.__file__, sys.prefix, sysconfig.get_path("purelib"), "110"],
    )
    monkeypatch.setattr(bootstrap, "_start_watchdog", lambda deadline: None)

    def failed(*args):
        print("private site output")
        raise ValueError("private site error")

    monkeypatch.setattr(bootstrap, "_activate_venv", failed)
    assert bootstrap.main() == 1
    captured = capsys.readouterr()
    assert captured.err == "" and "private" not in captured.out
    assert json.loads(captured.out) == {"error": "MOUTAI_SHARE_EVIDENCE_COLLECTION_FAILED"}


@pytest.mark.skipif(
    os.environ.get("LAICAI_SHARE_EVIDENCE_BOOTSTRAP_PROCESS_E2E") != "1",
    reason="explicit short real-venv bootstrap check; no HTTP/DB/API/Worker",
)
def test_real_isolated_no_site_child_initializes_standard_venv_and_exits_without_collection():
    path = Path(bootstrap.__file__).resolve()
    prefix, packages = Path(sys.prefix).resolve(), Path(sysconfig.get_path("purelib")).resolve()
    program = (
        "import json,runpy,sys,time;from pathlib import Path;"
        "scope=runpy.run_path(sys.argv[1]);scope['_start_watchdog'](time.monotonic()+3);"
        "scope['_activate_venv'](Path(sys.argv[2]),Path(sys.argv[3]));"
        "import sysconfig;print(json.dumps({'prefix':sys.prefix,"
        "'purelib':sysconfig.get_path('purelib')}))"
    )
    environment = {
        key: value
        for key, value in os.environ.items()
        if key.lower() in {"systemroot", "windir", "temp", "tmp"}
    }
    process = subprocess.Popen(
        [
            sys.executable,
            "-I",
            "-S",
            "-X",
            "utf8",
            "-c",
            program,
            str(path),
            str(prefix),
            str(packages),
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=environment,
        shell=False,
        close_fds=True,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )
    # No timeout kill fallback. The child's own3s watchdog owns its bounded exit.
    try:
        stdout, stderr = process.communicate(timeout=6)
    except subprocess.TimeoutExpired:
        pytest.fail(f"original bootstrap child exit unknown; pid={process.pid}")
    assert process.returncode == 0 and stderr == b""
    value = json.loads(stdout)
    assert Path(value["prefix"]).resolve() == prefix
    assert Path(value["purelib"]).resolve() == packages
