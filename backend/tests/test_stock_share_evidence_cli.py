"""Closed CLI output and owned engine/session cleanup; no external resources."""

import importlib
import json
import logging
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from safe_logging_support import safe_logs as safe_logs  # noqa: F401

from laicai.market import stock_share_evidence_cli as cli

pytestmark = pytest.mark.usefixtures("safe_logs")
PRIVATE = "PRIVATE_SHARE_PROVIDER_PASSWORD_CANARY"
RESULT = {
    "snapshot_id": "a" * 64,
    "receipt_id": "b" * 64,
    "snapshot_created": True,
    "receipt_created": True,
}


@pytest.fixture
def safe_shell(monkeypatch):
    original = importlib.import_module

    def load(name, package=None):
        if name == "laicai.platform.safe_logging":
            return SimpleNamespace(configure_safe_logging=lambda **_: None)
        return original(name, package)

    monkeypatch.setattr(cli.importlib, "import_module", load)


@pytest.mark.parametrize("args", [[], ["--help"], ["collect", "--help"]])
def test_help_and_default_never_load_runtime(monkeypatch, capsys, args):
    monkeypatch.setattr(cli, "_runtime", lambda: pytest.fail("runtime called"))
    assert cli.main(args) == 0
    assert capsys.readouterr().out.startswith("Usage:")


@pytest.mark.parametrize(
    "args", [["collect"], ["inspect"], ["collect", PRIVATE], ["--help", PRIVATE]]
)
def test_invalid_arguments_are_closed_and_do_not_import_runtime(monkeypatch, capsys, args):
    monkeypatch.setattr(cli, "_runtime", lambda: pytest.fail("runtime called"))
    assert cli.main(args) == 2
    output = capsys.readouterr()
    assert output.out == "" and PRIVATE not in output.err
    assert json.loads(output.err)["reason_code"] == "STOCK_SHARE_EVIDENCE_ARGUMENTS_REJECTED"


def test_success_only_after_runtime_returns_and_direct_runtime_prints_are_discarded(
    monkeypatch, capsys, safe_shell
):
    def run():
        print(PRIVATE)
        print(PRIVATE, file=sys.stderr)
        return dict(RESULT)

    monkeypatch.setattr(cli, "_runtime", run)
    assert cli.main(["collect", "--display-only"]) == 0
    output = capsys.readouterr()
    assert json.loads(output.out) == {"status": "stored_evidence", **RESULT}
    assert PRIVATE not in output.out + output.err


@pytest.mark.parametrize(
    "error,code",
    [
        (RuntimeError(PRIVATE), 1),
        (KeyboardInterrupt(), 130),
        (SystemExit(130), 130),
        (SystemExit(0), 1),
    ],
)
def test_unknown_never_outputs_ids_or_arbitrary_text(monkeypatch, capsys, safe_shell, error, code):
    def run():
        raise error

    monkeypatch.setattr(cli, "_runtime", run)
    assert cli.main(["collect", "--display-only"]) == code
    output = capsys.readouterr()
    assert output.out == "" and PRIVATE not in output.err
    assert json.loads(output.err) == {
        "status": "unconfirmed",
        "reason_code": "STOCK_SHARE_EVIDENCE_UNCONFIRMED",
    }


@pytest.mark.parametrize(
    "result",
    [
        None,
        {},
        {**RESULT, "receipt_created": 1},
        {**RESULT, "extra": True},
        {**RESULT, "receipt_id": PRIVATE},
    ],
)
def test_success_format_revalidates_complete_result_after_cleanup(
    monkeypatch, capsys, safe_shell, result
):
    monkeypatch.setattr(cli, "_runtime", lambda: result)
    assert cli.main(["collect", "--display-only"]) == 1
    output = capsys.readouterr()
    assert output.out == "" and PRIVATE not in output.err


@pytest.fixture
def runtime(monkeypatch):
    seen = []
    state = {
        "failure": None,
        "secondary": None,
        "active": 0,
        "sessions": 0,
        "error": cli.StockShareEvidenceCLIUnconfirmed(),
        "enabled": True,
    }
    pool = logging.Logger("isolated-share-evidence-cli-pool")

    def step(name):
        seen.append(name)
        if name == state["failure"]:
            raise state["error"]
        if name == state["secondary"]:
            raise RuntimeError(PRIVATE)

    class Transaction:
        def __init__(self, label):
            self.label = label

        def __enter__(self):
            step(self.label + "_begin")
            return self

        def __exit__(self, kind, primary, traceback):
            seen.append((self.label + "_outcome", kind, primary))
            step(self.label + ("_commit" if kind is None else "_rollback"))

    class Session:
        def __init__(self, engine):
            assert engine is sentinel
            state["sessions"] += 1
            self.label = "preflight" if state["sessions"] == 1 else "publication"

        def __enter__(self):
            step(self.label + "_session_enter")
            state["active"] += 1
            return self

        def __exit__(self, *_):
            state["active"] -= 1
            step(self.label + "_session_exit")

        def begin(self):
            return Transaction(self.label)

        def execute(self, value):
            seen.append(str(value))

    def collect():
        assert state["active"] == 0
        step("collect")
        return object()

    def dispose(_):
        step("dispose")
        if state["failure"] == "pool_error":
            pool.error(PRIVATE)
        return state["failure"] != "dispose_false"

    sentinel = SimpleNamespace(pool=SimpleNamespace(logger=pool))
    settings = SimpleNamespace(require_database_url=lambda: step("configuration"))
    modules = {
        "laicai.platform.config": SimpleNamespace(Settings=lambda: settings),
        "laicai.platform.database": SimpleNamespace(create_database_engine=lambda _: sentinel),
        "laicai.platform.health": SimpleNamespace(
            database_health=lambda _: (step("health"), SimpleNamespace(status="ready"))[1]
        ),
        "laicai.platform.local_control": SimpleNamespace(dispose_checked=dispose),
        "laicai.market.stock_share_evidence_store": SimpleNamespace(
            check_target=lambda *_: step("target"),
            publish=lambda *_: (step("publish"), dict(RESULT))[1],
        ),
        "laicai.market.stock_share_evidence_contract": SimpleNamespace(
            INSTRUMENT_ID="XSHG:600519", make=lambda x: (step("make"), x)[1]
        ),
        "laicai.market.providers.moutai_share_evidence_collection": SimpleNamespace(
            collect_bounded=collect
        ),
        "sqlalchemy.orm": SimpleNamespace(Session=Session),
        "sqlalchemy": SimpleNamespace(text=lambda x: x),
    }
    original = importlib.import_module

    def load(name, package=None):
        settings.stock_share_evidence_enabled = state["enabled"]
        return modules[name] if name in modules else original(name, package)

    monkeypatch.setattr(cli.importlib, "import_module", load)
    try:
        yield state, seen, pool
    finally:
        # Isolate injected global logger-hook failures from subsequent CLI tests.
        for handler in list(pool.handlers):
            logging.Logger.removeHandler(pool, handler)
            logging.Handler.close(handler)


def test_actual_library_order_closes_preflight_before_source_and_publishes_before_all_cleanup(
    runtime,
):
    state, seen, pool = runtime
    assert cli._runtime() == RESULT
    assert (
        seen.index("preflight_session_exit")
        < seen.index("collect")
        < seen.index("publication_session_enter")
    )
    assert (
        seen.index("publication_commit")
        < seen.index("publication_session_exit")
        < seen.index("dispose")
    )
    assert "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY" in seen
    assert state["active"] == 0 and not pool.handlers


@pytest.mark.parametrize(
    "phase",
    [
        "health",
        "target",
        "collect",
        "make",
        "publish",
        "publication_commit",
        "publication_session_exit",
        "dispose",
        "dispose_false",
        "pool_error",
    ],
)
def test_every_operation_or_pool_unknown_disqualifies_success_and_attempts_cleanup(runtime, phase):
    state, seen, pool = runtime
    state["failure"] = phase
    with pytest.raises(cli.StockShareEvidenceCLIUnconfirmed):
        cli._runtime()
    assert "dispose" in seen and not pool.handlers
    if phase in {"health", "target"}:
        assert "collect" not in seen


def test_disabled_collection_gate_rejects_before_engine_or_source(runtime):
    state, seen, pool = runtime
    state["enabled"] = False
    with pytest.raises(cli.StockShareEvidenceCLIUnconfirmed):
        cli._runtime()
    assert seen == ["configuration"] and not pool.handlers


@pytest.mark.parametrize(
    "primary",
    [
        cli.StockShareEvidenceCLIUnconfirmed(),
        RuntimeError(PRIVATE),
        KeyboardInterrupt(),
        SystemExit(130),
    ],
)
def test_first_primary_survives_session_and_pool_cleanup_failures(runtime, primary):
    state, seen, _ = runtime
    state.update(failure="publish", secondary="publication_session_exit", error=primary)
    with pytest.raises(type(primary)) as observed:
        cli._runtime()
    assert observed.value is primary
    assert "dispose" in seen
    rollback = next(row for row in seen if type(row) is tuple and row[0] == "publication_outcome")
    assert rollback[1] is type(primary) and rollback[2] is primary


@pytest.mark.parametrize(
    "fault", ["add_noop", "add_then_raise", "remove_noop", "remove_raise", "close_raise"]
)
def test_witness_install_detach_close_must_be_observed_not_only_returned(
    runtime, monkeypatch, fault
):
    _, seen, pool = runtime
    if fault == "add_noop":
        monkeypatch.setattr(pool, "addHandler", lambda _: None)
    elif fault == "add_then_raise":

        def add(handler):
            logging.Logger.addHandler(pool, handler)
            raise RuntimeError(PRIVATE)

        monkeypatch.setattr(pool, "addHandler", add)
    elif fault == "remove_noop":
        monkeypatch.setattr(pool, "removeHandler", lambda _: None)
    elif fault == "remove_raise":
        monkeypatch.setattr(
            pool, "removeHandler", lambda _: (_ for _ in ()).throw(RuntimeError(PRIVATE))
        )
    else:
        monkeypatch.setattr(
            cli._PoolFailureWitness, "close", lambda _: (_ for _ in ()).throw(RuntimeError(PRIVATE))
        )
    expected = RuntimeError if fault == "add_then_raise" else cli.StockShareEvidenceCLIUnconfirmed
    with pytest.raises(expected):
        cli._runtime()
    assert "dispose" in seen


@pytest.mark.parametrize(
    "args,code", [([], 0), (["--help"], 0), (["inspect"], 2), (["collect", "--display-only"], 1)]
)
def test_fresh_normal_venv_help_arguments_and_unconfigured_collect_are_inert(args, code):
    environment = {
        key: value
        for key, value in os.environ.items()
        if not key.upper().startswith(("LAICAI_", "PG", "PYTHON"))
    }
    child = subprocess.run(
        [sys.executable, "-I", "-B", "-m", "laicai.market.stock_share_evidence_cli", *args],
        cwd=Path(__file__).parents[1],
        env=environment,
        capture_output=True,
        timeout=10,
        check=False,
    )
    assert child.returncode == code
    if code == 0:
        assert child.stdout.startswith(b"Usage:") and child.stderr == b""
    else:
        assert child.stdout == b""
        result = json.loads(child.stderr)
        assert result["reason_code"] in {
            "STOCK_SHARE_EVIDENCE_ARGUMENTS_REJECTED",
            "STOCK_SHARE_EVIDENCE_UNCONFIRMED",
        }
