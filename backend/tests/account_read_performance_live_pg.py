"""Finite current-account read acceptance; import allocates no external resource.

Synthetic setup uses one explicit real UTC anchor. Its scoped provider/clock
patch ends before archival commands or reads. SQL counts describe only the
in-process TestClient engine, never the separate normal TCP process.
"""

import math
import re
import time
from contextlib import ExitStack, contextmanager
from copy import deepcopy
from dataclasses import fields
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import benchmark_fixtures
import local_api_control_live_pg as base
from auth_local_runtime_live_pg import native_json
from current_api_monitor_browser import asset_manifest
from fastapi.testclient import TestClient
from sqlalchemy import event, select, text
from sqlalchemy.orm import Session
from test_release_results_pg import assert_fresh_source, fingerprint

from laicai.execution import accounts, kernel, replay
from laicai.execution.models import SimulationAccount, SimulationCommand, SimulationFact
from laicai.main import create_app
from laicai.platform import local_control as control

ROOT = base.ROOT
PORT = 8056
ORIGIN = f"http://127.0.0.1:{PORT}"
SCHEMA = "0046_forward_simulation"
FLAG = "LAICAI_ACCOUNT_READ_PERFORMANCE_ACCEPTANCE"
BROWSER_FLAG = "LAICAI_ACCOUNT_READ_PERFORMANCE_LIVE_E2E"
CONTRACT = "account-read-performance-normal/v1"
CLAIMS = (
    "bounded_command_queries_and_full_prefix_verified",
    "normal_tcp_start_reuse_stop_verified",
    "whole_database_unchanged",
)
ARCHIVES = 66
FACTS = ARCHIVES + 1
ACCOUNT_FIELDS = frozenset(
    "id role release_id instrument_id currency data_mode revision desired_state archived "
    "created_at processed_at initial_cash cash frozen_cash available_cash fees positions "
    "state_hash binding_hash orders event_count simulation_enabled confirmation_enabled "
    "valuation limitations name health reason_code order_count strategy_release checked_at "
    "decision_schedule events rules source_context".split()
)
BENCHMARK_FIELDS = frozenset(
    "contract strategy_account_id instrument_id currency data_mode current_revision "
    "current_state_hash checked_at status pair".split()
)


def paths(descriptor):
    prefix = "/api/v1/simulations/accounts/" + descriptor["strategy_account_id"]
    return {"account": prefix + "?scope=fixture", "benchmark": prefix + "/benchmark?scope=fixture"}


def stable_dto(value, kind, descriptor):
    """Remove only the documented independent root read clock, never facts."""
    assert kind in {"account", "benchmark"}
    assert type(value) is dict
    assert set(value) == (ACCOUNT_FIELDS if kind == "account" else BENCHMARK_FIELDS)
    assert value["data_mode"] == "fixture" and value["currency"] == "CNY"
    assert value["instrument_id"] == descriptor["instrument_id"]
    control.clock(value["checked_at"])
    if kind == "account":
        assert value["id"] == descriptor["strategy_account_id"]
        assert value["release_id"] == descriptor["release_id"]
        assert value["role"] == "strategy" and value["revision"] == FACTS
        assert value["archived"] is False and value["desired_state"] == "paused"
        assert value["health"] == "ready" and value["reason_code"] is None
        assert value["orders"] == value["source_context"] == []
        assert value["event_count"] == len(value["events"]) == 1 and value["order_count"] == 0
        assert value["events"][0]["kind"] == "desired_state"
        assert value["events"][0]["reason"] == "paused"
        assert set(value["events"][0]) == {field.name for field in fields(kernel.Event)}
        assert value["simulation_enabled"] is False and value["confirmation_enabled"] is True
        assert value["initial_cash"] == value["cash"] == value["available_cash"] == "100000"
        assert value["frozen_cash"] == value["fees"] == "0"
        assert set(value["strategy_release"]) == {
            "id",
            "version",
            "algorithm_id",
            "published_at",
            "config_hash",
            "code_hash",
        }
        assert value["strategy_release"]["id"] == descriptor["release_id"]
        assert set(value["rules"]) == {field.name for field in fields(kernel.Rules)}
        assert value["decision_schedule"] is None and value["positions"] == []
    else:
        assert value["contract"] == "account-benchmark/v1" and value["status"] == "linked"
        assert value["strategy_account_id"] == descriptor["strategy_account_id"]
        assert value["current_revision"] == FACTS
        assert type(value["pair"]) is dict and set(value["pair"]) == {
            "id",
            "created_at",
            "policy",
            "plan",
            "account",
        }
        assert value["pair"]["id"] == descriptor["pair_id"]
        assert set(value["pair"]["plan"]) == {
            "opens_at",
            "closes_at",
            "submitted_at",
            "quantity",
            "budget",
            "reference_close",
            "history_volume",
        }
        passive = value["pair"]["account"]
        assert set(passive) == {
            "id",
            "binding_hash",
            "revision",
            "state_hash",
            "initial_cash",
            "cash",
            "available_cash",
            "frozen_cash",
            "fees",
            "positions",
            "orders",
            "corporate",
        }
        assert passive["id"] == descriptor["benchmark_account_id"] and passive["revision"] == 1
        assert len(passive["orders"]) == 1 and passive["orders"][0]["status"] == "accepted"
        order = passive["orders"][0]
        assert set(order) == {
            "id",
            "status",
            "quantity",
            "filled_quantity",
            "tax",
            "opens_at",
            "reason",
            "fees",
            "closes_at",
            "confirmation",
        }
        assert set(order["confirmation"]) == {
            "status",
            "reason_code",
            "attempt",
            "next_attempt_at",
            "updated_at",
        }
        assert set(passive["corporate"]) == {
            "receivables",
            "payables",
            "net_dividend_paid",
            "dividend_tax_paid",
        }
    return {key: deepcopy(item) for key, item in value.items() if key != "checked_at"}


def compare_dto(value, original, kind, descriptor, *, started_at, finished_at):
    assert (
        control.clock(started_at)
        <= control.clock(value["checked_at"])
        <= control.clock(finished_at)
    )
    assert stable_dto(value, kind, descriptor) == stable_dto(original, kind, descriptor)


def ledger(engine, descriptor):
    result = {}
    identifiers = [descriptor["strategy_account_id"], descriptor["benchmark_account_id"]]
    with Session(engine, autoflush=False) as session:
        for identifier in identifiers:
            row = session.get(SimulationAccount, identifier)
            account, facts, archived = accounts._reconstruct(session, row)
            assert replay.account_hash(account) == row.state_hash
            result[identifier] = {
                "revision": row.revision,
                "binding_hash": row.binding_hash,
                "state_hash": row.state_hash,
                "archived": archived,
                "account": replay.account_payload(account),
                "facts": [
                    {"id": fact.id, "command_key": fact.command_key, **accounts.fact_dict(fact)}
                    for fact in facts
                ],
                "commands": [
                    {
                        field: replay.encode(getattr(command, field))
                        for field in (
                            "key",
                            "request_hash",
                            "operation",
                            "account_id",
                            "response",
                            "created_at",
                        )
                    }
                    for command in session.scalars(
                        select(SimulationCommand)
                        .where(
                            SimulationCommand.account_id == identifier,
                        )
                        .order_by(SimulationCommand.key)
                    )
                ],
            }
    strategy, passive = (result[identifier] for identifier in identifiers)
    assert strategy["revision"] == len(strategy["facts"]) == FACTS
    assert strategy["archived"] is False
    assert strategy["facts"][0]["operation"] == "state"
    assert strategy["facts"][0]["payload"] == {"state": "paused"}
    assert all(fact["operation"] == "archive" for fact in strategy["facts"][1:])
    assert [fact["payload"] for fact in strategy["facts"][1:]] == [
        {"archived": bool(index % 2)} for index in range(1, ARCHIVES + 1)
    ]
    assert passive["revision"] == len(passive["facts"]) == 1
    assert passive["facts"][0]["operation"] == "submit"
    validate_ledger(result, descriptor)
    return result


def validate_ledger(value, descriptor):
    identifiers = [descriptor["strategy_account_id"], descriptor["benchmark_account_id"]]
    assert type(value) is dict and set(value) == set(identifiers)
    for identifier, count in zip(identifiers, (FACTS, 1), strict=True):
        item = value[identifier]
        assert set(item) == {
            "revision",
            "binding_hash",
            "state_hash",
            "archived",
            "account",
            "facts",
            "commands",
        }
        assert item["revision"] == len(item["facts"]) == count
        if identifier == identifiers[0]:
            assert item["facts"][0]["operation"] == "state"
            assert item["facts"][0]["payload"] == {"state": "paused"}
            assert [fact["operation"] for fact in item["facts"][1:]] == ["archive"] * ARCHIVES
            assert [fact["payload"] for fact in item["facts"][1:]] == [
                {"archived": bool(index % 2)} for index in range(1, ARCHIVES + 1)
            ]
            assert item["archived"] is False
        else:
            assert item["facts"][0]["operation"] == "submit"
        raw_account = item["account"]
        initial = kernel.Account(
            identifier,
            raw_account["currency"],
            Decimal(raw_account["initial_cash"]),
            datetime.fromisoformat(raw_account["created_at"]),
        )
        facts = []
        for fact in item["facts"]:
            assert set(fact) == {
                "id",
                "command_key",
                "sequence",
                "operation",
                "payload",
                "payload_hash",
                "processed_at",
                "event_id",
                "previous_hash",
                "result_hash",
                "events",
            }
            record = {key: entry for key, entry in fact.items() if key not in {"id", "command_key"}}
            assert fact["id"] == replay.digest({"account_id": identifier, **record})
            facts.append(record)
        reconstructed = replay.replay(initial, facts)
        assert replay.account_payload(reconstructed) == raw_account
        assert replay.account_hash(reconstructed) == item["state_hash"]
        commands = {}
        for command in item["commands"]:
            assert set(command) == {
                "key",
                "request_hash",
                "operation",
                "account_id",
                "response",
                "created_at",
            }
            assert command["account_id"] == identifier and command["key"] not in commands
            commands[command["key"]] = command
        assert len(commands) == count + 1
        openings = [command for command in commands.values() if command["operation"] == "open"]
        assert len(openings) == 1
        assert openings[0]["response"]["binding_hash"] == item["binding_hash"]
        assert openings[0]["response"]["state_hash"] == replay.account_hash(initial)
        for fact in item["facts"]:
            command = commands[fact["command_key"]]
            assert command["operation"] == fact["operation"]
            assert command["response"]["revision"] == fact["sequence"]
            assert command["response"]["state_hash"] == fact["result_hash"]


def seed(owned, monkeypatch):
    assert_fresh_source(owned)
    started = base.now()
    anchor = datetime.now(UTC)
    with Session(owned.engine) as session, session.begin():
        with monkeypatch.context() as setup_patch:
            item = benchmark_fixtures.seed(session, setup_patch, now=anchor)
    # No provider, registry or clock remains installed while normal commands run.
    descriptor = {
        "strategy_account_id": item.strategy_account_id,
        "benchmark_account_id": item.benchmark_account_id,
        "pair_id": item.pair_id,
        "release_id": item.release_id,
        "instrument_id": item.instrument_id,
    }
    acknowledgements = []
    with Session(owned.engine) as session, session.begin():
        accounts.set_state(
            session,
            item.strategy_account_id,
            state="paused",
            expected_revision=0,
            key="read-performance-pause-" + uuid4().hex,
            test_scope=True,
        )
    for revision in range(1, FACTS):
        with Session(owned.engine) as session, session.begin():
            acknowledgements.append(
                accounts.set_archived(
                    session,
                    item.strategy_account_id,
                    archived=bool(revision % 2),
                    expected_revision=revision,
                    key="read-performance-" + uuid4().hex,
                    test_scope=True,
                )
            )
    assert acknowledgements[-1]["revision"] == FACTS
    assert acknowledgements[-1]["archived"] is False
    assert acknowledgements[-1]["desired_state"] == "paused"
    return descriptor, {
        "started_at": started,
        "finished_at": base.now(),
        "setup_anchor": anchor.isoformat(),
        "synthetic_setup_only": True,
        "archive_commands": ARCHIVES,
        "pause_commands": 1,
        "last_acknowledgement": acknowledgements[-1],
    }


@contextmanager
def command_sql(engine):
    records = []

    def capture(_connection, _cursor, sql, parameters, _context, _many):
        normalized = " ".join(sql.split())
        if normalized.startswith("SELECT ") and " FROM simulation_commands " in normalized:
            records.append({"sql": normalized, "parameters": native_json(parameters)})

    event.listen(engine, "before_cursor_execute", capture)
    try:
        yield records
    finally:
        event.remove(engine, "before_cursor_execute", capture)


def validate_sql(records, counts):
    assert type(records) is list and len(records) == sum(1 + math.ceil(n / 32) for n in counts)
    cursor = 0
    for count in counts:
        opening = records[cursor]
        assert set(opening) == {"sql", "parameters"}
        assert "simulation_commands.operation = " in opening["sql"]
        assert "simulation_commands.account_id = " in opening["sql"]
        cursor += 1
        for size in [min(32, count - start) for start in range(0, count, 32)]:
            item = records[cursor]
            assert set(item) == {"sql", "parameters"}
            assert re.search(r'simulation_commands\."?key"? IN \(', item["sql"])
            assert type(item["parameters"]) in (dict, list) and len(item["parameters"]) == size
            assert "request_hash" in item["sql"] and "response" in item["sql"]
            cursor += 1


def response(directory, label, path, raw, status, headers, started, finished):
    record = {
        "method": "GET",
        "path": path,
        "status": status,
        "headers": [list(pair) for pair in headers],
        "started_at": started,
        "finished_at": finished,
        "body": base.blob(directory, label + ".body", raw),
    }
    base.save(directory, label + ".http.json", record)
    assert status == 200
    normalized = {key.lower(): value for key, value in record["headers"]}
    assert normalized["content-type"].split(";")[0] == "application/json"
    assert normalized["cache-control"] == "no-store"
    return control.decode(raw), record


def testclient_reads(owned, directory, descriptor):
    app = create_app(owned.settings)
    records, expected = {}, {}
    with TestClient(app) as client:
        engine = app.state.engine
        for kind, path in paths(descriptor).items():
            started, clock = base.now(), time.perf_counter_ns()
            with command_sql(engine) as queries:
                actual = client.get(path)
            elapsed_ns = time.perf_counter_ns() - clock
            finished = base.now()
            value, saved = response(
                directory,
                "testclient-" + kind,
                path,
                actual.content,
                actual.status_code,
                actual.headers.multi_items(),
                started,
                finished,
            )
            validate_sql(queries, [FACTS] if kind == "account" else [FACTS, 1])
            stable_dto(value, kind, descriptor)
            records[kind] = {
                "http": saved,
                "command_queries": queries,
                "elapsed_ns": elapsed_ns,
                "sql_scope": "inprocess_testclient_only",
            }
            base.save(directory, "testclient-" + kind + "-sql.json", records[kind])
            expected[kind] = value
        assert engine.pool.checkedout() == 0
    assert app.state.local_runtime_identity is None
    assert app.state.local_shutdown_state == {
        "monitor_drained": True,
        "engine_cleanup_confirmed": True,
    }
    assert engine.pool.checkedout() == 0
    return expected, records


def dirty_tail(owned, descriptor):
    identifier = descriptor["strategy_account_id"]
    with Session(owned.engine, autoflush=False) as session:
        session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        session.execute(text("SET TRANSACTION READ ONLY"))
        try:
            row = session.get(SimulationAccount, identifier)
            tail = session.scalar(
                select(SimulationFact).where(
                    SimulationFact.account_id == identifier,
                    SimulationFact.sequence == FACTS,
                )
            )
            command = session.get(SimulationCommand, tail.command_key)
            command_key = tail.command_key
            original = deepcopy(command.response)
            command.response = {**original, "revision": FACTS - 1}
            assert command in session.dirty
            try:
                accounts._reconstruct(session, row)
            except accounts.AccountConflict as error:
                assert error.code == "FACT_COMMAND_MISMATCH"
            else:
                raise AssertionError("DIRTY_TAIL_NOT_REJECTED")
            assert command.response["revision"] == FACTS - 1 and command in session.dirty
        finally:
            session.rollback()
    with Session(owned.engine, autoflush=False) as session:
        command = session.get(SimulationCommand, command_key)
        assert command.response == original
        row = session.get(SimulationAccount, identifier)
        _account, facts, archived = accounts._reconstruct(session, row)
        assert len(facts) == FACTS and archived is False
    return {"code": "FACT_COMMAND_MISMATCH", "sequence": FACTS, "database_original_preserved": True}


def exercise(owned, directory, receipt, deadline, *, browser_runner=None):
    descriptor = receipt["descriptor"]
    baseline = native_json(fingerprint(owned.engine))
    original_ledger = ledger(owned.engine, descriptor)
    base.save(directory, "ledger-before.json", original_ledger)
    receipt.update(
        schema_revision=SCHEMA,
        identity=owned.identity,
        api_port=PORT,
        worker=False,
        source_io=False,
        database_before=baseline,
        browser=False,
        limits={"command_batch": 32, "strategy_facts": FACTS, "benchmark_facts": 1},
    )
    expected, receipt["testclient"] = testclient_reads(owned, directory, descriptor)
    receipt["dirty_tail"] = dirty_tail(owned, descriptor)
    assert native_json(fingerprint(owned.engine)) == baseline
    assert not control._listeners(PORT) and not control._index(PORT).exists()
    assert all(
        not (ROOT / f"artifacts/backend-{PORT}.{stream}.log").exists()
        for stream in ("stdout", "stderr")
    )
    assets = asset_manifest()
    base.save(directory, "asset-before.json", assets)
    env = base.environment(owned.settings)
    env["LAICAI_STATIC_DIR"] = str(ROOT / "frontend/dist")
    phase = {"commands": [], "http": []}
    receipt["normal_api"] = phase

    def run(name, *, stop=False):
        record = base.command(
            directory,
            name,
            base.ps("stop-backend.ps1" if stop else "start-backend.ps1", port=PORT),
            env,
            deadline=deadline,
            seconds=31,
        )
        phase["commands"].append(record)
        assert record["exit_confirmed"] is True and record["exit_code"] == 0
        return record

    started = run("normal-start")
    index, _ = control._read(control._index(PORT))
    ready = control.ready(index["control_directory"])
    phase["ready"] = ready
    base.save(directory, "normal-ready.json", ready)
    assert ready["launcher"]["parent_pid"] == started["pid"]
    with ExitStack() as stack:
        server = stack.enter_context(control.NativeProcess(ready["server"]["pid"]))
        launcher = stack.enter_context(control.NativeProcess(ready["launcher"]["pid"]))
        assert server.identity == ready["server"] and launcher.identity == ready["launcher"]
        assert server.exit_code() == launcher.exit_code() == 259
        run("normal-reuse")
        assert control.ready(ready["control_directory"]) == ready
        current = {}
        for kind, path in paths(descriptor).items():
            value, http = base.http(directory, "tcp-" + kind, path, port=PORT)
            phase["http"].append(http)
            assert {key.lower(): value for key, value in http["headers"]}[
                "cache-control"
            ] == "no-store"
            compare_dto(
                value,
                expected[kind],
                kind,
                descriptor,
                started_at=http["started_at"],
                finished_at=http["finished_at"],
            )
            current[kind] = value
        manifest = {
            "contract": "account-read-performance-browser/v1",
            "schema_revision": SCHEMA,
            "origin": ORIGIN,
            "created_at": base.now(),
            "identity": owned.identity,
            "account": current["account"],
            "benchmark": current["benchmark"],
            "assets": assets,
        }
        base.save(directory, "browser-manifest.json", manifest)
        if browser_runner is not None:
            receipt["browser"] = browser_runner(
                directory, directory / "browser-manifest.json", deadline
            )
        run("normal-stop", stop=True)
        assert server.wait(min(deadline, time.monotonic() + 10)) == 0
        assert launcher.wait(min(deadline, time.monotonic() + 10)) == 0
        assert not control._listeners(PORT) and not control._index(PORT).exists()
        phase["native_exit"] = {
            "server": server.identity,
            "launcher": launcher.identity,
            "server_exit_code": 0,
            "launcher_exit_code": 0,
        }
        phase["controls"] = base.stopped_files(directory, ready, port=PORT)
        phase["logs"] = base._logs(directory, "normal", port=PORT)
    assert asset_manifest() == assets
    base.save(directory, "asset-after.json", assets)
    final_ledger = ledger(owned.engine, descriptor)
    base.save(directory, "ledger-after.json", final_ledger)
    assert final_ledger == original_ledger and base.identity(owned.engine) == owned.identity
    receipt["database_after"] = native_json(fingerprint(owned.engine))
    assert receipt["database_after"] == baseline


def revalidate(directory, *, receipt_name="receipt.json"):
    directory = Path(directory)
    record = base.read(directory / receipt_name)
    assert record["contract"] == CONTRACT and record["status"] in {"backend_verified", "passed"}
    assert record["schema_revision"] == SCHEMA and record["api_port"] == PORT
    assert record["worker"] is record["source_io"] is False
    assert record["database_before"] == record["database_after"]
    assert record["limits"] == {"command_batch": 32, "strategy_facts": FACTS, "benchmark_facts": 1}
    first_ledger = base.read(directory / "ledger-before.json")
    assert first_ledger == base.read(directory / "ledger-after.json")
    assert base.read(directory / "asset-before.json") == base.read(directory / "asset-after.json")
    descriptor = record["descriptor"]
    validate_ledger(first_ledger, descriptor)
    originals = {}
    begin, end = control.clock(record["started_at"]), control.clock(record["finished_at"])
    assert base.read(directory / "setup.json") == {
        "descriptor": descriptor,
        "setup": record["setup"],
    }
    setup = record["setup"]
    assert setup["synthetic_setup_only"] is True
    assert (setup["pause_commands"], setup["archive_commands"]) == (1, ARCHIVES)
    assert (
        begin
        <= control.clock(setup["started_at"])
        <= control.clock(setup["setup_anchor"])
        <= control.clock(setup["finished_at"])
        <= end
    )
    for kind, path in paths(descriptor).items():
        item = record["testclient"][kind]
        assert base.read(directory / ("testclient-" + kind + "-sql.json")) == item
        assert item["sql_scope"] == "inprocess_testclient_only" and type(item["elapsed_ns"]) is int
        validate_sql(item["command_queries"], [FACTS] if kind == "account" else [FACTS, 1])
        http = item["http"]
        assert base.read(directory / ("testclient-" + kind + ".http.json")) == http
        assert (http["method"], http["path"], http["status"]) == ("GET", path, 200)
        originals[kind] = control.decode(base.reopen(directory, http["body"]))
        stable_dto(originals[kind], kind, descriptor)
        owner = first_ledger[descriptor["strategy_account_id"]]
        if kind == "account":
            assert originals[kind]["events"] == owner["account"]["events"]
            assert originals[kind]["state_hash"] == owner["state_hash"]
            assert originals[kind]["binding_hash"] == owner["binding_hash"]
        else:
            passive = first_ledger[descriptor["benchmark_account_id"]]
            assert originals[kind]["current_state_hash"] == owner["state_hash"]
            assert originals[kind]["pair"]["account"]["state_hash"] == passive["state_hash"]
            assert originals[kind]["pair"]["account"]["binding_hash"] == passive["binding_hash"]
        assert (
            control.clock(http["started_at"])
            <= control.clock(originals[kind]["checked_at"])
            <= control.clock(http["finished_at"])
        )
        headers = {key.lower(): value for key, value in http["headers"]}
        assert headers["content-type"].split(";")[0] == "application/json"
        assert headers["cache-control"] == "no-store"
        assert (
            begin <= control.clock(http["started_at"]) <= control.clock(http["finished_at"]) <= end
        )
    phase = record["normal_api"]
    ready = base.read(directory / "normal-ready.json")
    assert ready == phase["ready"]
    assert phase["controls"] == base.stopped_files(directory, ready, port=PORT)
    assert phase["native_exit"] == {
        "server": ready["server"],
        "launcher": ready["launcher"],
        "server_exit_code": 0,
        "launcher_exit_code": 0,
    }
    assert [child["name"] for child in phase["commands"]] == [
        "normal-start",
        "normal-reuse",
        "normal-stop",
    ]
    for child in phase["commands"]:
        assert base.read(directory / (child["name"] + ".json")) == child
        assert child["exit_confirmed"] is True and child["exit_code"] == 0
        assert child["arguments"] == base.ps(
            "stop-backend.ps1" if child["name"] == "normal-stop" else "start-backend.ps1", port=PORT
        )
        assert (
            begin
            <= control.clock(child["started_at"])
            <= control.clock(child["finished_at"])
            <= end
        )
        for stream in ("stdout", "stderr"):
            base.reopen(directory, child[stream])
    assert len(phase["http"]) == 2
    for (kind, path), http in zip(paths(descriptor).items(), phase["http"], strict=True):
        assert base.read(directory / ("tcp-" + kind + ".json")) == http
        assert (http["method"], http["url"], http["status"]) == ("GET", ORIGIN + path, 200)
        headers = {key.lower(): value for key, value in http["headers"]}
        assert (
            headers["content-type"].split(";")[0] == "application/json"
            and headers["cache-control"] == "no-store"
        )
        compare_dto(
            control.decode(base.reopen(directory, http["body"])),
            originals[kind],
            kind,
            descriptor,
            started_at=http["started_at"],
            finished_at=http["finished_at"],
        )
        assert (
            begin <= control.clock(http["started_at"]) <= control.clock(http["finished_at"]) <= end
        )
    assert base.reopen(directory, phase["logs"]["stdout"]) == b""
    events = [
        control.decode(line)
        for line in base.reopen(directory, phase["logs"]["stderr"]).splitlines()
    ]
    assert sum(item["event"] == "server_started" for item in events) == 1
    assert sum(item["event"] == "server_stopped" for item in events) == 1
    assert not any(item["event"] == "server_failed" for item in events)
    assert record["dirty_tail"] == {
        "code": "FACT_COMMAND_MISMATCH",
        "sequence": FACTS,
        "database_original_preserved": True,
    }
    if record["browser"] is not False:
        from account_read_performance_browser import verify

        assert record["status"] == "passed"
        assert verify(directory, directory / "browser-manifest.json") == record["browser"]
    else:
        assert record["status"] == "backend_verified"
    manifest = base.read(directory / "browser-manifest.json")
    assert set(manifest) == {
        "contract",
        "schema_revision",
        "origin",
        "created_at",
        "identity",
        "account",
        "benchmark",
        "assets",
    }
    assert manifest["contract"] == "account-read-performance-browser/v1"
    assert manifest["schema_revision"] == SCHEMA and manifest["origin"] == ORIGIN
    assert manifest["identity"] == record["identity"]
    assert manifest["assets"] == base.read(directory / "asset-before.json")
    assert begin <= control.clock(manifest["created_at"]) <= end
    for (kind, _path), http in zip(paths(descriptor).items(), phase["http"], strict=True):
        assert manifest[kind] == control.decode(base.reopen(directory, http["body"]))
    return record["identity"]
