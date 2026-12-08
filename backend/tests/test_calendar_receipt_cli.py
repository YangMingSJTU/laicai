"""Safe explicit CLI boundaries with fake runtimes; no source/DB/global hooks."""

import inspect
import json
import logging
import sys
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from test_calendar_receipt_read import IDENTITY

from laicai.market import calendar_receipt_cli as cli
from laicai.market import calendar_receipt_read as read
from laicai.market.collection import persist_captured_metadata

ID = "a" * 64
PRIVATE = "PRIVATE_DSN_OR_PROVIDER_ERROR"


@pytest.fixture
def runtime(monkeypatch):
    state = SimpleNamespace(
        events=[], enabled=True, approval=None, fail=None, emit=None, closed=True
    )
    logger = logging.Logger("test.calendar.cli.owned.pool")
    logger.propagate = False
    state.logger = logger
    engine = SimpleNamespace(pool=SimpleNamespace(logger=logger))
    settings = SimpleNamespace(market_collection_enabled=True)

    def operation(name, value=None):
        def invoke(*args, **kwargs):
            state.events.append(name)
            print(PRIVATE)
            print(PRIVATE, file=sys.stderr)
            if state.emit == name:
                logger.error(PRIVATE)
            if state.fail == name:
                raise ValueError(PRIVATE)
            return value

        return invoke

    def persist(actual_engine, capture, *, expected_database_identity):
        assert actual_engine is engine and capture == "capture"
        assert expected_database_identity == IDENTITY
        return operation("persist", ID)()

    def inspected(*args, **kwargs):
        assert kwargs == {"receipt_id": ID}
        return operation(
            "inspect",
            {
                "receipt": {
                    "id": ID,
                    "calendar_snapshot_id": "b" * 64,
                    "registered_at": "2026-10-26T01:00:01.000000+00:00",
                },
                "database_identity": dict(IDENTITY, oid=17003)
                if state.fail == "identity"
                else IDENTITY,
                "purpose": "retained_collection_evidence_only",
            },
        )()

    def settings_factory():
        settings.market_collection_enabled = state.enabled
        return settings

    modules = {
        "laicai.platform.safe_logging": SimpleNamespace(configure_safe_logging=operation("safe")),
        "laicai.platform.config": SimpleNamespace(Settings=settings_factory),
        "laicai.market.calendar_receipt_read": SimpleNamespace(
            validate_target=operation("validate"),
            preflight_target=operation("preflight", IDENTITY),
            read_receipt=inspected,
            _PoolFailureWitness=read._PoolFailureWitness,
        ),
        "laicai.market.collection": SimpleNamespace(
            ZONE=UTC,
            _approval_reason=lambda: state.approval,
            persist_captured_metadata=persist,
        ),
        "laicai.market.calendars": SimpleNamespace(REVIEWED_YEAR=2026),
        "laicai.platform.database": SimpleNamespace(
            create_database_engine=operation("engine", engine)
        ),
        "laicai.platform.local_control": SimpleNamespace(
            dispose_checked=lambda actual: operation("dispose", state.closed)()
        ),
        "laicai.market.providers.baostock_transport": SimpleNamespace(
            fetch_metadata_capture=operation("fetch", "capture")
        ),
    }

    def import_module(name):
        assert name in modules
        state.events.append("import:" + name)
        return modules[name]

    class Clock:
        @staticmethod
        def now(zone):
            return datetime(2026, 10, 26, 1, tzinfo=zone)

    monkeypatch.setattr(cli.importlib, "import_module", import_module)
    monkeypatch.setattr(cli, "datetime", Clock)
    return state


@pytest.mark.parametrize("args", [[], ["--help"], ["collect", "--help"], ["inspect", "--help"]])
def test_help_has_no_runtime_import_or_io(monkeypatch, capsys, args):
    monkeypatch.setattr(
        cli.importlib, "import_module", lambda name: pytest.fail("runtime imported")
    )
    assert cli.main(args) == 0
    assert "Usage:" in capsys.readouterr().out


@pytest.mark.parametrize(
    "args",
    [
        ["latest"],
        ["collect", "--force"],
        ["inspect"],
        ["inspect", "--receipt", "A" * 64],
        ["collect", "--source-file", "x"],
    ],
)
def test_invalid_arguments_have_static_diagnostics_no_runtime(monkeypatch, capsys, args):
    monkeypatch.setattr(
        cli.importlib, "import_module", lambda name: pytest.fail("runtime imported")
    )
    assert cli.main(args) == 2
    output = capsys.readouterr()
    assert output.out == "" and output.err == cli._ARGUMENTS + "\n"


def test_collect_outputs_only_after_preflight_commit_exact_read_and_cleanup(runtime, capsys):
    assert cli.main(["collect"]) == 0
    output = capsys.readouterr()
    value = json.loads(output.out)
    assert output.err == "" and PRIVATE not in output.out
    assert value["status"] == "registered" and value["receipt_id"] == ID
    assert value["financial_use"] == "not_approved_by_receipt"
    assert value["registered_at_semantics"] == "database_insert_clock_not_commit_timestamp"
    events = [event for event in runtime.events if not event.startswith("import:")]
    assert events == [
        "safe",
        "validate",
        "preflight",
        "engine",
        "fetch",
        "persist",
        "inspect",
        "dispose",
    ]
    assert runtime.logger.handlers == []


@pytest.mark.parametrize("failure", ["disabled", "approval", "preflight"])
def test_gates_and_target_preflight_before_source_io(runtime, capsys, failure):
    if failure == "disabled":
        runtime.enabled = False
    elif failure == "approval":
        runtime.approval = "CALENDAR_NOT_APPROVED"
    else:
        runtime.fail = "preflight"
    assert cli.main(["collect"]) == 1
    assert "fetch" not in runtime.events and "persist" not in runtime.events
    output = capsys.readouterr()
    assert output.out == "" and output.err == cli._UNKNOWN + "\n"


@pytest.mark.parametrize("failure", ["fetch", "persist", "inspect", "identity"])
def test_runtime_failure_preserves_unknown_and_always_disposes(runtime, capsys, failure):
    runtime.fail = failure
    runtime.closed = False
    assert cli.main(["collect"]) == 1
    output = capsys.readouterr()
    assert output.out == "" and output.err == cli._UNKNOWN + "\n"
    assert runtime.events[-1] == "dispose" and runtime.logger.handlers == []


@pytest.mark.parametrize("place", ["persist", "inspect", "dispose"])
def test_swallowed_pool_error_before_dispose_blocks_cli_success(runtime, capsys, place):
    runtime.emit = place
    assert cli.main(["collect"]) == 1
    output = capsys.readouterr()
    assert output.out == "" and output.err == cli._UNKNOWN + "\n"
    assert runtime.logger.handlers == []


def test_inspect_is_independent_of_collection_switch(runtime, capsys):
    runtime.enabled = False
    runtime.approval = "SOURCE_NOT_VERIFIED"
    assert cli.main(["inspect", "--receipt", ID]) == 0
    value = json.loads(capsys.readouterr().out)
    assert value["receipt"]["id"] == ID
    assert "fetch" not in runtime.events and "engine" not in runtime.events


def test_collect_preserves_primary_object_when_later_dispose_is_unconfirmed(runtime, monkeypatch):
    primary = SystemExit(7)
    original = cli.importlib.import_module

    def import_module(name):
        value = original(name)
        if name == "laicai.market.providers.baostock_transport":
            value.fetch_metadata_capture = lambda *_: (_ for _ in ()).throw(primary)
        return value

    monkeypatch.setattr(cli.importlib, "import_module", import_module)
    runtime.closed = False
    with pytest.raises(SystemExit) as caught:
        cli._runtime("collect", None)
    assert caught.value is primary
    assert runtime.events[-1] == "dispose" and runtime.logger.handlers == []


def test_actual_writer_accepts_bound_identity_keyword():
    parameter = inspect.signature(persist_captured_metadata).parameters[
        "expected_database_identity"
    ]
    assert parameter.kind is inspect.Parameter.KEYWORD_ONLY and parameter.default is None
