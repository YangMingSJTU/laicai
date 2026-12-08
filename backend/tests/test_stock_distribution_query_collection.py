"""Finite CLI mocks; no HTTP, real database, Worker or source credentials."""

import json
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from laicai.market import stock_distribution_query_collection as cli


def result(**changes):
    return {
        "snapshot_id": "a" * 64,
        "receipt_id": "b" * 64,
        "snapshot_created": True,
        "receipt_created": True,
        **changes,
    }


@pytest.fixture
def runtime(monkeypatch):
    operations = []
    engine = object()
    monkeypatch.setattr(cli, "configure_safe_logging", lambda: None)
    monkeypatch.setattr(cli, "_load_runtime", lambda: operations.append("runtime"))
    monkeypatch.setattr(cli, "Settings", lambda: object())
    monkeypatch.setattr(
        cli, "create_database_engine", lambda _: operations.append("engine") or engine
    )
    monkeypatch.setattr(
        cli, "dispose", lambda value: operations.append("dispose") or value is engine
    )
    monkeypatch.setattr(
        cli, "collect_and_publish", lambda _: operations.append("collect") or result()
    )
    monkeypatch.setenv(cli.ENABLE_VARIABLE, "1")
    return operations


@pytest.mark.parametrize("args", [[], ["--once", "--force"], ["--url", "PRIVATE_SENTINEL"]])
def test_unknown_arguments_refused_before_runtime_or_source(args, runtime, capsys):
    assert cli.main(args) == 2
    assert runtime == []
    assert json.loads(capsys.readouterr().out)["reason_code"] == (
        "STOCK_DISTRIBUTION_QUERY_COMMAND_REQUIRED"
    )


def test_help_is_read_only(runtime, capsys):
    assert cli.main(["--help"]) == 0
    assert runtime == []
    assert "no Worker" in capsys.readouterr().out


@pytest.mark.parametrize("value", [None, "", "true", "0", "01", "1 "])
def test_independent_gate_defaults_off_and_is_exact_one(value, runtime, monkeypatch, capsys):
    if value is None:
        monkeypatch.delenv(cli.ENABLE_VARIABLE)
    else:
        monkeypatch.setenv(cli.ENABLE_VARIABLE, value)
    monkeypatch.setenv("LAICAI_STOCK_PROFILES_ENABLED", "1")
    assert cli.main(["--once"]) == 2
    assert runtime == []
    assert json.loads(capsys.readouterr().out)["reason_code"].endswith("COLLECTION_DISABLED")


def test_success_reports_only_closed_local_ids_after_normal_commit(runtime, capsys):
    assert cli.main(["--once"]) == 0
    assert runtime == ["runtime", "engine", "collect", "dispose"]
    assert json.loads(capsys.readouterr().out) == {"status": "published", **result()}


@pytest.mark.parametrize(
    "error", [RuntimeError("PRIVATE_SENTINEL"), SystemExit("PRIVATE_SENTINEL")]
)
def test_unknown_errors_never_claim_rollback_or_expose_messages(
    error, runtime, monkeypatch, capsys
):
    def failed(_):
        raise error

    monkeypatch.setattr(cli, "collect_and_publish", failed)
    assert cli.main(["--once"]) == 1
    captured = capsys.readouterr()
    assert "PRIVATE_SENTINEL" not in captured.out + captured.err
    assert json.loads(captured.out) == {
        "status": "unconfirmed",
        "reason_code": "STOCK_DISTRIBUTION_QUERY_COLLECTION_UNCONFIRMED",
    }
    assert runtime[-1] == "dispose"


@pytest.mark.parametrize(
    "change",
    [
        {"snapshot_id": "PRIVATE_SENTINEL"},
        {"receipt_id": True},
        {"receipt_created": 1},
        {"snapshot_created": True, "receipt_created": False},
        {"extra": "PRIVATE_SENTINEL"},
    ],
)
def test_public_result_does_not_trust_provider_or_writer_shape(change):
    with pytest.raises(ValueError):
        cli._public_result(result(**change))


def test_cleanup_failure_withholds_prior_success(runtime, monkeypatch, capsys):
    monkeypatch.setattr(cli, "dispose", lambda _: False)
    assert cli.main(["--once"]) == 1
    output = json.loads(capsys.readouterr().out)
    assert output["status"] == "unconfirmed" and "snapshot_id" not in output
    assert output["reason_code"].endswith("DATABASE_CLEANUP_UNCONFIRMED")


@pytest.mark.parametrize("pid", [12345, True, None, -1, 2**32, "PRIVATE_SENTINEL"])
def test_transport_child_exit_unconfirmed_is_not_hidden_or_republished(
    pid, runtime, monkeypatch, capsys
):
    from laicai.market.providers.stock_distribution_query_transport import (
        StockDistributionQueryTransportError,
    )

    def failed(_):
        error = StockDistributionQueryTransportError(
            "STOCK_DISTRIBUTION_QUERY_CLEANUP_UNCONFIRMED", child_pid=pid
        )
        error.child_pid = pid
        raise error

    monkeypatch.setattr(cli, "TransportError", StockDistributionQueryTransportError)
    monkeypatch.setattr(cli, "collect_and_publish", failed)
    assert cli.main(["--once"]) == 3
    output = json.loads(capsys.readouterr().out)
    assert output["status"] == "cleanup_unconfirmed"
    assert output["published"] is False and output["child_exit_confirmed"] is False
    assert output.get("child_pid") == (pid if type(pid) is int and 0 < pid < 2**32 else None)


def test_collection_releases_preflight_session_before_source_and_commits_once(monkeypatch):
    operations = []

    class Session:
        no_autoflush = nullcontext()

        def __init__(self, *_a, **_k):
            self.preflight = not operations

        def __enter__(self):
            operations.append("preflight_enter" if self.preflight else "write_enter")
            return self

        def __exit__(self, *_):
            operations.append("session_close")

        def get(self, *_):
            return object()

        def begin(self):
            class Transaction:
                def __enter__(self):
                    operations.append("transaction")

                def __exit__(self, kind, *_):
                    assert kind is None
                    operations.append("commit")

            return Transaction()

    def collect():
        assert operations[-1] == "session_close"
        operations.append("source")
        return object()

    monkeypatch.setattr(cli, "_load_runtime", lambda: None)
    monkeypatch.setattr(cli, "database_health", lambda _: SimpleNamespace(status="ready"))
    monkeypatch.setattr(cli, "Session", Session)
    monkeypatch.setattr(cli, "_identity", lambda _: None)
    monkeypatch.setattr(cli, "collect", collect)
    monkeypatch.setattr(cli, "publish", lambda *_: operations.append("publish") or result())
    assert cli.collect_and_publish(object()) == result()
    assert operations == [
        "preflight_enter",
        "session_close",
        "source",
        "write_enter",
        "transaction",
        "publish",
        "commit",
        "session_close",
    ]


@pytest.mark.parametrize("kind", ["schema", "identity"])
def test_bad_database_or_withdrawn_display_refuses_before_source(monkeypatch, kind):
    monkeypatch.setattr(cli, "_load_runtime", lambda: None)
    monkeypatch.setattr(cli, "collect", lambda: pytest.fail("source IO"))
    monkeypatch.setattr(
        cli,
        "database_health",
        lambda _: SimpleNamespace(status="ready" if kind == "identity" else "not_ready"),
    )

    class Session:
        no_autoflush = nullcontext()

        def __init__(self, *_a, **_k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def get(self, *_):
            return None

    monkeypatch.setattr(cli, "Session", Session)
    monkeypatch.setattr(cli, "_identity", lambda _: (_ for _ in ()).throw(ValueError()))
    with pytest.raises(ValueError):
        cli.collect_and_publish(object())
