import asyncio
import json
import logging
import os
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest
from safe_logging_support import safe_logs as safe_logs  # noqa: F401

from laicai.market import exchange_schedule_cli as cli

pytestmark = pytest.mark.usefixtures("safe_logs")
PRIVATE = "PRIVATE_SOURCE_URL_PASSWORD_CANARY"


@pytest.fixture(autouse=True)
def no_logging_reconfigure(monkeypatch):
    # safe_logs restores process-global hooks; do not let this CLI steal pytest's sink.
    monkeypatch.setattr(cli, "configure_safe_logging", lambda **_: None)


@pytest.mark.parametrize("args", [[], ["collect"], ["--help", PRIVATE], ["collect", PRIVATE]])
def test_arguments_do_not_import_runtime(args, monkeypatch, capsys):
    monkeypatch.setattr(cli, "_run", lambda: pytest.fail("runtime must not run"))
    assert cli.main(args) == 2
    output = capsys.readouterr()
    assert PRIVATE not in output.out + output.err
    assert json.loads(output.out)["status"] == "rejected"


def test_help_is_no_io(monkeypatch, capsys):
    monkeypatch.setattr(cli, "_run", lambda: pytest.fail("runtime must not run"))
    assert cli.main(["--help"]) == 0
    assert capsys.readouterr().out.startswith("Usage:")


def test_success_only_closed_id_and_runtime_prints_discarded(monkeypatch, capsys):
    def run():
        print(PRIVATE)
        print(PRIVATE, file=sys.stderr)
        return "a" * 64

    monkeypatch.setattr(cli, "_run", run)
    assert cli.main(["collect", "--reference-only"]) == 0
    output = capsys.readouterr()
    assert output.err == ""
    assert json.loads(output.out) == {"status": "stored_reference", "evidence_id": "a" * 64}


@pytest.mark.parametrize("error,code", [(RuntimeError(PRIVATE), 1), (KeyboardInterrupt(), 130)])
def test_unknown_commit_or_cleanup_never_claims_success_or_rollback(
    monkeypatch, capsys, error, code
):
    def run():
        raise error

    monkeypatch.setattr(cli, "_run", run)
    assert cli.main(["collect", "--reference-only"]) == code
    output = capsys.readouterr()
    assert json.loads(output.out) == {
        "status": "unconfirmed",
        "reason_code": "SESSION_REFERENCE_UNCONFIRMED",
    }
    assert PRIVATE not in output.out + output.err and "rollback" not in output.out


@pytest.mark.parametrize("value", [None, "a" * 63, "a" * 65, "A" * 64, PRIVATE])
def test_runtime_result_is_not_trusted(monkeypatch, capsys, value):
    monkeypatch.setattr(cli, "_run", lambda: value)
    assert cli.main(["collect", "--reference-only"]) == 1
    output = capsys.readouterr()
    assert PRIVATE not in output.out + output.err
    assert json.loads(output.out)["status"] == "unconfirmed"


@pytest.mark.parametrize("failure", [None, "health", "collect", "commit", "session", "dispose"])
def test_library_lifecycle_keeps_success_after_all_cleanup(monkeypatch, failure):
    seen = []

    def step(name):
        seen.append(name)
        if name == failure:
            raise RuntimeError(PRIVATE)

    class Settings:
        def require_database_url(self):
            step("configuration")

    class Session:
        def __init__(self, engine):
            assert engine is sentinel

        def __enter__(self):
            step("session_enter")
            return self

        def __exit__(self, *_):
            step("session")

        @contextmanager
        def begin(self):
            step("transaction_enter")
            yield
            step("commit")

    sentinel = SimpleNamespace(
        dispose=lambda: step("dispose"), pool=SimpleNamespace(logger=logging.Logger("test-pool"))
    )
    modules = {
        "laicai.platform.config": SimpleNamespace(Settings=Settings),
        "laicai.platform.database": SimpleNamespace(create_database_engine=lambda _: sentinel),
        "laicai.platform.health": SimpleNamespace(
            database_health=lambda _: step("health") or SimpleNamespace(status="ready")
        ),
        "laicai.market.exchange_schedule_collection": SimpleNamespace(
            collect_reference=lambda: step("collect") or {"test": "synthetic"}
        ),
        "laicai.market.exchange_schedule_store": SimpleNamespace(
            store_schedule_reference=lambda session, payload: step("store") or "a" * 64
        ),
        "sqlalchemy.orm": SimpleNamespace(Session=Session),
    }
    monkeypatch.setattr(cli.importlib, "import_module", modules.__getitem__)
    if failure is None:
        assert cli._run() == "a" * 64
        assert seen == [
            "configuration",
            "health",
            "collect",
            "session_enter",
            "transaction_enter",
            "store",
            "commit",
            "session",
            "dispose",
        ]
    else:
        with pytest.raises(RuntimeError, match=PRIVATE):
            cli._run()
        assert seen[-1] == "dispose"
        if failure in {"health", "collect"}:
            assert "store" not in seen


def test_original_interrupt_wins_over_secondary_dispose_failure(monkeypatch):
    original = KeyboardInterrupt()

    def interrupt(_):
        raise original

    def fail_dispose():
        raise RuntimeError(PRIVATE)

    modules = {
        "laicai.platform.config": SimpleNamespace(
            Settings=lambda: SimpleNamespace(require_database_url=lambda: None)
        ),
        "laicai.platform.database": SimpleNamespace(
            create_database_engine=lambda _: SimpleNamespace(
                dispose=fail_dispose, pool=SimpleNamespace(logger=logging.Logger("test-pool"))
            )
        ),
        "laicai.platform.health": SimpleNamespace(database_health=interrupt),
        "laicai.market.exchange_schedule_collection": SimpleNamespace(
            collect_reference=lambda: None
        ),
        "laicai.market.exchange_schedule_store": SimpleNamespace(
            store_schedule_reference=lambda: None
        ),
        "sqlalchemy.orm": SimpleNamespace(Session=None),
    }
    monkeypatch.setattr(cli.importlib, "import_module", modules.__getitem__)
    with pytest.raises(KeyboardInterrupt) as caught:
        cli._run()
    assert caught.value is original


@pytest.mark.parametrize(
    "args,code", [(["--help"], 0), (["collect", "--reference-only"], 1), (["--help", PRIVATE], 2)]
)
def test_fresh_interpreter_never_uses_home_configuration_or_echoes_arguments(tmp_path, args, code):
    root = Path(__file__).resolve().parents[2]
    environment = {
        key: os.environ[key] for key in ("SYSTEMROOT", "WINDIR", "TEMP", "TMP") if key in os.environ
    }
    environment.update(
        PYTHONPATH=str(root / "backend/src"), PYTHONIOENCODING="utf-8", PYTHONNOUSERSITE="1"
    )
    result = subprocess.run(
        [sys.executable, "-m", "laicai.market.exchange_schedule_cli", *args],
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=15,
        check=False,
    )
    assert result.returncode == code
    assert PRIVATE not in result.stdout + result.stderr and "Traceback" not in result.stderr
    assert result.stdout.startswith("Usage:") if code == 0 else json.loads(result.stdout)


def _fault_runtime(
    monkeypatch, *, failures=None, diagnostics=(), level=logging.ERROR, wrapped=False
):
    failures = failures or {}
    seen = []
    logger = logging.Logger("test-only-exchange-schedule-pool")

    def step(name):
        seen.append(name)
        if name in diagnostics:
            logger.log(level, PRIVATE, exc_info=(RuntimeError, RuntimeError(PRIVATE), None))
        if name in failures:
            raise failures[name]

    class Session:
        def __init__(self, engine):
            assert engine is sentinel

        def __enter__(self):
            step("session_enter")
            return self

        def __exit__(self, *_):
            step("session")
            return False

        def begin(self):
            class Transaction:
                def __enter__(self):
                    step("transaction_enter")

                def __exit__(self, *_):
                    step("transaction")
                    return False

            return Transaction()

    sentinel = SimpleNamespace(
        dispose=lambda: step("dispose"),
        pool=SimpleNamespace(logger=SimpleNamespace(logger=logger) if wrapped else logger),
    )
    modules = {
        "laicai.platform.config": SimpleNamespace(
            Settings=lambda: SimpleNamespace(require_database_url=lambda: step("configuration"))
        ),
        "laicai.platform.database": SimpleNamespace(create_database_engine=lambda _: sentinel),
        "laicai.platform.health": SimpleNamespace(
            database_health=lambda _: step("health") or SimpleNamespace(status="ready")
        ),
        "laicai.market.exchange_schedule_collection": SimpleNamespace(
            collect_reference=lambda: step("collect") or {"synthetic": True}
        ),
        "laicai.market.exchange_schedule_store": SimpleNamespace(
            store_schedule_reference=lambda *_: step("store") or "a" * 64
        ),
        "sqlalchemy.orm": SimpleNamespace(Session=Session),
    }
    monkeypatch.setattr(cli.importlib, "import_module", modules.__getitem__)
    return SimpleNamespace(seen=seen, logger=logger, engine=sentinel)


@pytest.mark.parametrize("phase", ["health", "store", "transaction", "session", "dispose"])
@pytest.mark.parametrize("wrapped", [False, True])
def test_swallowed_pool_error_during_session_or_disposal_never_returns_success(
    monkeypatch, phase, wrapped, capsys
):
    runtime = _fault_runtime(monkeypatch, diagnostics={phase}, wrapped=wrapped)
    assert cli.main(["collect", "--reference-only"]) == 1
    output = capsys.readouterr()
    assert json.loads(output.out) == {
        "status": "unconfirmed",
        "reason_code": "SESSION_REFERENCE_UNCONFIRMED",
    }
    assert PRIVATE not in output.out + output.err
    assert runtime.logger.handlers == [] and runtime.seen[-1] == "dispose"
    if phase == "health":
        assert "collect" not in runtime.seen and "store" not in runtime.seen


@pytest.mark.parametrize("phase", ["store", "transaction", "session"])
@pytest.mark.parametrize(
    "kind", [KeyboardInterrupt, SystemExit, asyncio.CancelledError, RuntimeError]
)
def test_original_body_or_transaction_failure_wins_over_every_later_cleanup(
    monkeypatch, phase, kind
):
    original = kind(PRIVATE)
    phases = ("store", "transaction", "session", "dispose")
    failures = {
        name: RuntimeError("PRIVATE_SECONDARY_" + name)
        for name in phases[phases.index(phase) + 1 :]
    }
    failures[phase] = original
    runtime = _fault_runtime(monkeypatch, failures=failures)
    with pytest.raises(kind) as caught:
        cli._run()
    assert caught.value is original
    assert runtime.logger.handlers == [] and runtime.seen[-1] == "dispose"


def test_pool_witness_does_not_retain_or_render_record_contents():
    witness = cli._CleanupWitness()

    class PrivateRecord:
        def __getattribute__(self, _):
            raise AssertionError("Do not inspect arbitrary diagnostic content")

    record = PrivateRecord()
    witness.emit(record)
    assert witness.failed is True and all(value is not record for value in vars(witness).values())
    witness.close()


def test_nonerror_diagnostic_is_not_an_unconfirmed_cleanup(monkeypatch):
    runtime = _fault_runtime(monkeypatch, diagnostics={"session", "dispose"}, level=logging.WARNING)
    assert cli._run() == "a" * 64 and runtime.logger.handlers == []


def test_library_runtime_never_reconfigures_global_logging(monkeypatch):
    runtime = _fault_runtime(monkeypatch)
    monkeypatch.setattr(cli, "configure_safe_logging", lambda **_: pytest.fail("No library hooks"))
    assert cli._run() == "a" * 64 and runtime.logger.handlers == []


@pytest.mark.parametrize("phase", ["remove", "witness_close"])
def test_witness_teardown_failure_refuses_success_without_leaking_diagnostics(
    monkeypatch, phase, capsys
):
    runtime = _fault_runtime(monkeypatch)
    witnesses = []
    witness_type = cli._CleanupWitness

    class Witness(witness_type):
        failed_close_once = False

        def __init__(self):
            super().__init__()
            witnesses.append(self)

        def close(self):
            if phase == "witness_close" and not self.failed_close_once:
                self.failed_close_once = True
                raise RuntimeError(PRIVATE)
            super().close()

    def failed_remove(_):
        raise RuntimeError(PRIVATE)

    monkeypatch.setattr(cli, "_CleanupWitness", Witness)
    if phase == "remove":
        monkeypatch.setattr(runtime.logger, "removeHandler", failed_remove)
    try:
        assert cli.main(["collect", "--reference-only"]) == 1
        output = capsys.readouterr()
        assert json.loads(output.out)["status"] == "unconfirmed"
        assert PRIVATE not in output.out + output.err
        assert runtime.seen[-1] == "dispose"
    finally:
        # This independent test-owned cleanup never relabels the original result.
        for witness in witnesses:
            logging.Logger.removeHandler(runtime.logger, witness)
            witness.close()
