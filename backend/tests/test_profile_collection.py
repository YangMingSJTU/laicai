import json
import logging
from types import SimpleNamespace

import pytest
from safe_logging_support import safe_logs  # noqa: F401
from sqlalchemy.log import InstanceLogger
from sqlalchemy.pool import QueuePool

from laicai.market import profile_collection as cli

# Each invocation replaces process-global logging handlers and hooks.
pytestmark = pytest.mark.usefixtures("safe_logs")


@pytest.mark.parametrize(
    "args", [[], ["--database", "private-sentinel"], ["--once", "private-sentinel"]]
)
def test_cli_never_echoes_unrecognized_arguments(args, capsys):
    assert cli.main(args) == 2
    assert "private-sentinel" not in capsys.readouterr().out


def test_default_closed_without_database_or_network(monkeypatch, capsys):
    monkeypatch.setattr(cli, "Settings", lambda: SimpleNamespace(fund_profiles_enabled=False))
    assert cli.main(["--once"]) == 2
    assert json.loads(capsys.readouterr().out)["reason_code"] == "PROFILE_COLLECTION_DISABLED"


@pytest.mark.parametrize("case", ["success", "failed", "bad-result", "cleanup-failed"])
def test_cli_output_is_closed_and_failed_cleanup_cannot_succeed(monkeypatch, capsys, case):
    monkeypatch.setattr(cli, "Settings", lambda: SimpleNamespace(fund_profiles_enabled=True))

    def dispose():
        if case == "cleanup-failed":
            raise RuntimeError("private-sentinel")

    monkeypatch.setattr(
        cli, "create_database_engine", lambda settings: SimpleNamespace(dispose=dispose)
    )

    def collect(engine):
        if case == "failed":
            raise RuntimeError("private-sentinel")
        return (
            {"snapshot_id": "a" * 64, "created": True}
            if case != "bad-result"
            else {"token": "private-sentinel"}
        )

    monkeypatch.setattr(cli, "collect_and_publish", collect)
    assert cli.main(["--once"]) == (0 if case == "success" else 1)
    text = capsys.readouterr().out
    assert "private-sentinel" not in text
    assert json.loads(text)["status"] == ("published" if case == "success" else "failed")


@pytest.mark.parametrize("wrapped", [False, True])
@pytest.mark.parametrize("close_fails", [False, True])
def test_actual_sqlalchemy_pool_close_is_witnessed_without_raw_fallback(
    monkeypatch, capsys, wrapped, close_fails
):
    class Connection:
        def close(self):
            if close_fails:
                raise RuntimeError("PROFILE_AUDIT_CLOSE_CANARY")

        def __repr__(self):
            return "PROFILE_AUDIT_CONNECTION_REPR_CANARY"

    pool = QueuePool(Connection, reset_on_return=None)
    if wrapped:
        pool.logger = InstanceLogger(True, pool.logger.name)
    underlying = pool.logger.logger if wrapped else pool.logger
    handle = pool.connect()
    handle.close()  # Return the connection; the real pool closes it on dispose.
    # Discard setup output from the deliberately echo-enabled test pool.
    capsys.readouterr()
    assert not any(isinstance(handler, cli._CleanupWitness) for handler in underlying.handlers)
    monkeypatch.setattr(cli, "Settings", lambda: SimpleNamespace(fund_profiles_enabled=True))
    monkeypatch.setattr(
        cli, "create_database_engine", lambda _: SimpleNamespace(pool=pool, dispose=pool.dispose)
    )
    monkeypatch.setattr(
        cli, "collect_and_publish", lambda _: {"snapshot_id": "a" * 64, "created": True}
    )
    code = cli.main(["--once"])
    captured = capsys.readouterr()
    assert code == (1 if close_fails else 0)
    assert json.loads(captured.out) == (
        {"status": "failed", "reason_code": "PROFILE_CLEANUP_FAILED"}
        if close_fails
        else {"status": "published", "snapshot_id": "a" * 64, "created": True}
    )
    assert "CANARY" not in captured.out + captured.err
    assert "Traceback" not in captured.err
    assert not any(isinstance(handler, cli._CleanupWitness) for handler in underlying.handlers)
    if close_fails:
        assert all(
            json.loads(line)["event"] == "process_diagnostic" for line in captured.err.splitlines()
        )


def test_logger_witness_is_limited_to_dispose_not_an_earlier_diagnostic(monkeypatch, capsys):
    pool = QueuePool(lambda: None, reset_on_return=None)
    monkeypatch.setattr(cli, "Settings", lambda: SimpleNamespace(fund_profiles_enabled=True))
    monkeypatch.setattr(
        cli, "create_database_engine", lambda _: SimpleNamespace(pool=pool, dispose=pool.dispose)
    )

    def collect(_):
        pool.logger.error("PROFILE_AUDIT_EARLIER_CANARY")
        return {"snapshot_id": "a" * 64, "created": True}

    monkeypatch.setattr(cli, "collect_and_publish", collect)
    assert cli.main(["--once"]) == 0
    captured = capsys.readouterr()
    assert "CANARY" not in captured.out + captured.err
    assert json.loads(captured.out)["status"] == "published"
    assert all(
        json.loads(line)["event"] == "process_diagnostic" for line in captured.err.splitlines()
    )


def test_runtime_import_failure_is_static_and_occurs_after_safe_logging(monkeypatch, capsys):
    def broken_runtime():
        logging.getLogger("profile.audit.import").error("PROFILE_AUDIT_IMPORT_CANARY")
        raise ImportError("PROFILE_AUDIT_IMPORT_CANARY")

    monkeypatch.setattr(cli, "_load_runtime", broken_runtime)
    assert cli.main(["--once"]) == 1
    captured = capsys.readouterr()
    assert "CANARY" not in captured.out + captured.err and "Traceback" not in captured.err
    assert json.loads(captured.out)["reason_code"] == "PROFILE_COLLECTION_UNAVAILABLE"
    assert json.loads(captured.err)["event"] == "process_diagnostic"


def test_safe_logging_bootstrap_failure_does_not_echo_the_exception(monkeypatch, capsys):
    monkeypatch.setattr(
        cli,
        "configure_safe_logging",
        lambda: (_ for _ in ()).throw(RuntimeError("PROFILE_AUDIT_BOOTSTRAP_CANARY")),
    )
    assert cli.main(["--once"]) == 1
    captured = capsys.readouterr()
    assert "CANARY" not in captured.out + captured.err
    assert json.loads(captured.out)["reason_code"] == "PROFILE_LOGGING_UNAVAILABLE"
