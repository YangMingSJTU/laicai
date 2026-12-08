"""Closed finite CLI lifecycle with injected runtime; never external resources."""

import json
import logging
import sys
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from safe_logging_support import safe_logs as safe_logs  # noqa: F401

from laicai.market import stock_cash_evidence_cli as cli

pytestmark = pytest.mark.usefixtures("safe_logs")
PRIVATE = "PRIVATE_SOURCE_PASSWORD_CANARY"
RESULT = {
    "snapshot_id": "a" * 64,
    "receipt_id": "b" * 64,
    "snapshot_created": True,
    "receipt_created": True,
}


@pytest.fixture(autouse=True)
def logging_isolation(monkeypatch):
    monkeypatch.setattr(cli, "configure_safe_logging", lambda **_: None)


@pytest.mark.parametrize("args", [[], ["collect"], ["--help", PRIVATE], ["collect", PRIVATE]])
def test_bad_arguments_do_not_load_runtime(monkeypatch, capsys, args):
    monkeypatch.setattr(cli, "_run", lambda: pytest.fail("runtime must not load"))
    assert cli.main(args) == 2
    output = capsys.readouterr()
    assert PRIVATE not in output.out + output.err
    assert json.loads(output.out)["status"] == "rejected"


def test_help_does_no_io(monkeypatch, capsys):
    monkeypatch.setattr(cli, "_run", lambda: pytest.fail("runtime must not load"))
    assert cli.main(["--help"]) == 0
    assert capsys.readouterr().out.startswith("Usage:")


def test_success_is_only_after_closed_runtime_and_discards_prints(monkeypatch, capsys):
    def run():
        print(PRIVATE)
        print(PRIVATE, file=sys.stderr)
        return dict(RESULT)

    monkeypatch.setattr(cli, "_run", run)
    assert cli.main(["collect", "--display-only"]) == 0
    output = capsys.readouterr()
    assert PRIVATE not in output.out + output.err
    assert json.loads(output.out) == {"status": "stored_evidence", **RESULT}


@pytest.mark.parametrize(
    "error,exit_code", [(RuntimeError(PRIVATE), 1), (KeyboardInterrupt(), 130)]
)
def test_unknown_never_reports_success_or_rollback(monkeypatch, capsys, error, exit_code):
    def run():
        raise error

    monkeypatch.setattr(cli, "_run", run)
    assert cli.main(["collect", "--display-only"]) == exit_code
    output = capsys.readouterr()
    assert json.loads(output.out) == {
        "status": "unconfirmed",
        "reason_code": "STOCK_CASH_EVIDENCE_UNCONFIRMED",
    }
    assert PRIVATE not in output.out + output.err and "rollback" not in output.out


@pytest.mark.parametrize(
    "value",
    [
        None,
        {},
        {**RESULT, "snapshot_id": PRIVATE},
        {**RESULT, "receipt_created": 1},
        {**RESULT, "extra": True},
    ],
)
def test_runtime_result_is_closed(monkeypatch, capsys, value):
    monkeypatch.setattr(cli, "_run", lambda: value)
    assert cli.main(["collect", "--display-only"]) == 1
    assert json.loads(capsys.readouterr().out)["status"] == "unconfirmed"


@pytest.mark.parametrize(
    "failure",
    [None, "health", "collect", "publish", "commit", "session", "dispose", "swallowed_pool"],
)
def test_real_library_order_keeps_source_outside_session_and_cleanup_before_result(
    monkeypatch, failure
):
    seen = []
    pool = logging.Logger("isolated-stock-cash-evidence-pool")

    def step(name):
        seen.append(name)
        if name == failure:
            raise RuntimeError(PRIVATE)

    class Settings:
        stock_cash_evidence_enabled = True

        def require_database_url(self):
            step("configuration")

    class Session:
        def __init__(self, engine):
            assert engine is sentinel

        def __enter__(self):
            step("session_enter")
            assert "collect" in seen
            return self

        def __exit__(self, *_):
            step("session")

        @contextmanager
        def begin(self):
            yield
            step("commit")

    def collect():
        assert "session_enter" not in seen
        step("collect")
        return object()

    def publish(*_):
        step("publish")
        return dict(RESULT)

    def dispose():
        step("dispose")
        if failure == "swallowed_pool":
            pool.error(PRIVATE)

    sentinel = SimpleNamespace(dispose=dispose, pool=SimpleNamespace(logger=pool))
    modules = {
        "laicai.platform.config": SimpleNamespace(Settings=Settings),
        "laicai.platform.database": SimpleNamespace(create_database_engine=lambda _: sentinel),
        "laicai.platform.health": SimpleNamespace(
            database_health=lambda _: (step("health"), SimpleNamespace(status="ready"))[1]
        ),
        "laicai.market.providers.moutai_cash_evidence_collection": SimpleNamespace(
            collect_bounded=collect
        ),
        "laicai.market.stock_cash_evidence_contract": SimpleNamespace(assemble=lambda x: x),
        "laicai.market.stock_cash_evidence_store": SimpleNamespace(publish=publish),
        "sqlalchemy.orm": SimpleNamespace(Session=Session),
    }
    monkeypatch.setattr(cli.importlib, "import_module", modules.__getitem__)
    if failure is None:
        assert cli._run() == RESULT
        assert seen == [
            "configuration",
            "health",
            "collect",
            "session_enter",
            "publish",
            "commit",
            "session",
            "dispose",
        ]
    else:
        with pytest.raises(ValueError if failure == "swallowed_pool" else RuntimeError):
            cli._run()
        assert "dispose" in seen
    assert not pool.handlers


def test_disabled_gate_rejects_before_any_other_runtime_or_connection(monkeypatch):
    settings = SimpleNamespace(stock_cash_evidence_enabled=False, require_database_url=lambda: None)

    def load(name):
        assert name == "laicai.platform.config"
        return SimpleNamespace(Settings=lambda: settings)

    monkeypatch.setattr(cli.importlib, "import_module", load)
    with pytest.raises(ValueError, match="DISABLED"):
        cli._run()


@pytest.mark.parametrize(
    "phase,cleanup",
    [
        (phase, cleanup)
        for phase in ("collect", "publish", "commit")
        for cleanup in ("session", "dispose", "swallowed_pool", "handler", "witness")
        if (phase, cleanup) != ("collect", "session")
    ],
)
def test_primary_unknown_survives_secondary_cleanup_and_public_output_stays_closed(
    monkeypatch, capsys, phase, cleanup
):
    from laicai.market.providers.moutai_cash_evidence_collection import (
        CollectionCleanupUnconfirmed,
    )

    seen = []
    primary = (
        CollectionCleanupUnconfirmed(child_pid=12345, child_started_at=PRIVATE)
        if phase == "collect"
        else ConnectionError(PRIVATE)
    )
    secondary = RuntimeError(PRIVATE)
    pool = logging.Logger("isolated-stock-cash-evidence-dual-failure")

    def step(name):
        seen.append(name)
        if name == phase:
            raise primary
        if name == cleanup:
            raise secondary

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
            yield
            step("commit")

    def dispose():
        step("dispose")
        if cleanup == "swallowed_pool":
            pool.error(PRIVATE)

    def remove_handler(handler):
        logging.Logger.removeHandler(pool, handler)
        step("handler")

    class Witness(cli._CleanupWitness):
        closed_once = False

        def close(self):
            if self.closed_once:
                return
            self.closed_once = True
            super().close()
            step("witness")

    sentinel = SimpleNamespace(dispose=dispose, pool=SimpleNamespace(logger=pool))
    modules = {
        "laicai.platform.config": SimpleNamespace(
            Settings=lambda: SimpleNamespace(
                stock_cash_evidence_enabled=True, require_database_url=lambda: None
            )
        ),
        "laicai.platform.database": SimpleNamespace(create_database_engine=lambda _: sentinel),
        "laicai.platform.health": SimpleNamespace(
            database_health=lambda _: SimpleNamespace(status="ready")
        ),
        "laicai.market.providers.moutai_cash_evidence_collection": SimpleNamespace(
            collect_bounded=lambda: step("collect")
        ),
        "laicai.market.stock_cash_evidence_contract": SimpleNamespace(assemble=lambda x: x),
        "laicai.market.stock_cash_evidence_store": SimpleNamespace(
            publish=lambda *_: (step("publish"), dict(RESULT))[1]
        ),
        "sqlalchemy.orm": SimpleNamespace(Session=Session),
    }
    monkeypatch.setattr(pool, "removeHandler", remove_handler)
    monkeypatch.setattr(cli, "_CleanupWitness", Witness)
    monkeypatch.setattr(cli.importlib, "import_module", modules.__getitem__)
    original = cli._run
    with pytest.raises(type(primary)) as caught:
        original()
    assert caught.value is primary
    assert "dispose" in seen and "handler" in seen and "witness" in seen
    assert not pool.handlers

    def public_run():
        try:
            return original()
        except BaseException as error:
            assert error is primary
            print(PRIVATE)
            print(PRIVATE, file=sys.stderr)
            raise

    monkeypatch.setattr(cli, "_run", public_run)
    assert cli.main(["collect", "--display-only"]) == 1
    output = capsys.readouterr()
    assert json.loads(output.out) == {
        "status": "unconfirmed",
        "reason_code": "STOCK_CASH_EVIDENCE_UNCONFIRMED",
    }
    assert PRIVATE not in output.out + output.err and "rollback" not in output.out
