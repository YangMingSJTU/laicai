"""CLI shell checks: no native process, network, Task or database is started."""

import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest


def script():
    path = Path(__file__).with_name("prepare_monitor_static_revision.py")
    spec = importlib.util.spec_from_file_location("test_static_cli_target", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_import_is_inert_and_help_does_not_load_backend(monkeypatch, capsys):
    module = script()
    monkeypatch.setattr(module, "implementation", lambda: pytest.fail("backend import"))
    with pytest.raises(SystemExit) as error:
        module.main(["--help"])
    assert error.value.code == 0
    assert "capture" in capsys.readouterr().out


def test_missing_review_is_argument_failure_before_loading_backend(monkeypatch):
    module = script()
    monkeypatch.setattr(module, "implementation", lambda: pytest.fail("backend import"))
    with pytest.raises(SystemExit) as error:
        module.main(
            ["prepare", "--root", "TEST", "--predecessor", "a" * 32, "--predecessor-sha", "b" * 64]
        )
    assert error.value.code == 2


def test_capture_uses_static_protocol_and_hides_arbitrary_library_text(monkeypatch, capsys):
    module = script()

    def fail(*args):
        print("TEST arbitrary output")
        print("TEST arbitrary stderr", file=sys.stderr)
        raise ValueError("TEST sensitive exception text")

    monkeypatch.setattr(module, "implementation", lambda: SimpleNamespace(capture_predecessor=fail))
    assert (
        module.main(
            ["capture", "--root", "TEST", "--predecessor", "a" * 32, "--predecessor-sha", "b" * 64]
        )
        == 3
    )
    result = capsys.readouterr()
    assert result.out == "" and result.err == "MONITOR_STATIC_REVISION_UNCONFIRMED\n"


def test_fixed_file_fallback_supports_original_installed_backend(monkeypatch):
    module = script()

    def missing(name):
        raise ModuleNotFoundError(name=name)

    monkeypatch.setattr(module.importlib, "import_module", missing)
    loaded = module.implementation()
    assert loaded.CONTRACT == "monitor-deployment/v2"
    assert loaded.profile.__name__ == "laicai.market.monitor_runtime"
