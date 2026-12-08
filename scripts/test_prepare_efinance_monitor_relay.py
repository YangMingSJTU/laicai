"""Preparation contract tests: sealed fake environment, no interpreter or source IO."""

import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "prepare_quote_relay", Path(__file__).with_name("prepare_efinance_monitor_relay.py")
)
prepare = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(prepare)
DEFAULT = ["1.600519", "1.510300"]
EXPANDED = [*DEFAULT, "1.600000", "1.601398", "1.603259", "1.688001", "0.000001"]


@pytest.mark.parametrize(
    "provider,contract",
    [
        (None, "monitor-efinance-relay-config/v1"),
        ("efinance", "monitor-local-quote-relay-config/v2"),
        ("tencent", "monitor-local-quote-relay-config/v2"),
    ],
)
def test_original_default_contract_and_explicit_provider_are_unchanged(provider, contract):
    symbols = list(DEFAULT)
    selected, actual, copied = prepare.selection(provider, symbols)
    assert selected == (provider or "efinance") and actual == contract
    assert copied == DEFAULT and copied is not symbols


def test_expansion_is_explicit_tencent_v3_and_cannot_import_a_sdk(monkeypatch):
    import builtins

    original = builtins.__import__

    def guard(name, *args, **kwargs):
        assert name.split(".")[0] not in {"efinance", "requests", "pandas"}
        return original(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", guard)
    assert prepare.selection("tencent", EXPANDED) == (
        "tencent",
        "monitor-local-quote-relay-config/v3",
        EXPANDED,
    )


def test_dynamic_selection_uses_v4_only_with_explicit_tencent_default_symbols(tmp_path):
    reference = {"root": str(tmp_path), "config_sha256": "a" * 64}
    assert prepare.selection("tencent", DEFAULT, reference) == (
        "tencent",
        "monitor-local-quote-relay-config/v4",
        DEFAULT,
    )
    for provider, symbols in [(None, DEFAULT), ("efinance", DEFAULT), ("tencent", EXPANDED)]:
        with pytest.raises(ValueError):
            prepare.selection(provider, symbols, reference)
    for invalid in [
        reference | {"extra": True},
        reference | {"config_sha256": "missing"},
        {"root": "relative", "config_sha256": "a" * 64},
    ]:
        with pytest.raises(ValueError):
            prepare.selection("tencent", DEFAULT, invalid)


@pytest.mark.parametrize(
    "provider,symbols",
    [
        (None, EXPANDED),
        ("efinance", EXPANDED),
        ("other", DEFAULT),
        ("tencent", [*EXPANDED, "1.600001"]),
        ("tencent", [*DEFAULT, "1.600519"]),
        ("tencent", [*DEFAULT, "1.510500"]),
        ("tencent", [*DEFAULT, "0.399001"]),
        ("tencent", list(reversed(DEFAULT))),
    ],
)
def test_invalid_or_unapproved_provider_selection_is_rejected_before_environment_work(
    provider, symbols
):
    with pytest.raises(ValueError):
        prepare.selection(provider, symbols)


def test_preparation_binds_expanded_selection_and_actual_script_seal_without_starting_source(
    tmp_path, monkeypatch
):
    from laicai.market import monitor_runtime as runtime
    from laicai.platform import local_control as control

    environment = tmp_path / "isolated-environment"
    python = environment / "Scripts/python.exe"
    python.parent.mkdir(parents=True)
    python.write_bytes(b"TEST interpreter, never executed")
    (environment / "pyvenv.cfg").write_text("TEST configuration")
    purelib = environment / "Lib/site-packages"
    purelib.mkdir(parents=True)
    base = tmp_path / "base-python.exe"
    base.write_bytes(b"TEST base interpreter, never executed")
    appdata = tmp_path / "local"
    appdata.mkdir()
    monkeypatch.setenv("LOCALAPPDATA", str(appdata))
    script = Path(__file__).with_name("efinance_monitor_relay.py")
    calls, admitted = [], []

    def private(path, *, create=False):
        path = Path(path)
        if create:
            path.mkdir()
        assert path.is_dir()
        return path

    def write(path, value):
        with Path(path).open("xb") as stream:
            stream.write(control.encode(value))

    class Probe:
        returncode = 0

        def __init__(self, args, **kwargs):
            calls.append((args, kwargs))
            assert args[:3] == [str(python), "-I", "-B"]
            assert "efinance_origin" not in args[-1]

        def communicate(self, timeout):
            assert timeout == 15
            return json.dumps(
                {
                    "prefix": str(environment),
                    "base_python": str(base),
                    "version": [3, 12],
                    "purelib": str(purelib),
                    "provider": "tencent",
                }
            ).encode(), b""

    monkeypatch.setattr(control, "_private", private)
    monkeypatch.setattr(control, "_unlinked", lambda path: Path(path))
    monkeypatch.setattr(control, "_write", write)
    monkeypatch.setattr(control, "REPO", script.parent.parent)
    monkeypatch.setattr(runtime, "environment_catalog", lambda _: {"pyvenv.cfg": "a" * 64})
    monkeypatch.setattr(
        runtime, "admit_relay", lambda value, ports: admitted.append((value, ports))
    )
    monkeypatch.setattr(prepare.subprocess, "Popen", Probe)
    result = prepare.prepare(python, 19063, EXPANDED, None, "tencent")
    config = json.loads(result.read_bytes())
    assert len(calls) == len(admitted) == 1
    assert config["contract"] == "monitor-local-quote-relay-config/v3"
    assert config["provider"] == "tencent" and config["symbols"] == EXPANDED
    assert config["script_sha256"] == hashlib.sha256(script.read_bytes()).hexdigest()
    assert admitted[0][0] == config
    intent = json.loads(result.with_name("intent.json").read_bytes())
    assert intent["symbols"] == EXPANDED and intent["relay_contract"] == config["contract"]
    assert not prepare._RETAINED
