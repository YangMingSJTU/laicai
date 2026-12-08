"""Pure parent protocol checks with temporary files and forbidden resource seams."""

import hashlib
import json
from copy import deepcopy
from types import SimpleNamespace
from xml.etree import ElementTree

import accept_account_read_performance_pg as runner
import pytest


def identity():
    return {
        "database": "laicai_test_process_" + "1" * 32,
        "oid": 16385,
        "owner": "laicai",
        "owner_oid": 10,
        "marker": "laicai-process-smoke-owner:" + "2" * 32,
        "system_identifier": "7700130856057557020",
    }


@pytest.mark.parametrize(
    "argv,code",
    [
        ([], 0),
        (["--help"], 0),
        (["-h"], 0),
        (["--run", "--run"], 2),
        (["--with-browser"], 2),
        (["--run", "PRIVATE_ARGUMENT"], 2),
        (["--run=true"], 2),
        (["--help", "--run"], 2),
        (["--port", "8056"], 2),
    ],
)
def test_default_help_and_bad_arguments_never_touch_resources(monkeypatch, capsys, argv, code):
    def forbidden(*_args, **_kwargs):
        pytest.fail("unexpected resource operation")

    monkeypatch.setattr(runner, "run", forbidden)
    monkeypatch.setattr(runner.previous, "port_free", forbidden)
    monkeypatch.setattr(runner.support, "spawn", forbidden)
    monkeypatch.setattr(runner.support, "connect", forbidden)
    monkeypatch.setattr(runner.private, "_private_container", forbidden)
    monkeypatch.setattr(runner, "source_manifest", forbidden)
    assert runner.main(argv) == code
    assert capsys.readouterr() == (
        "Usage: accept_account_read_performance_pg.py --run [--with-browser] "
        "(new owned TEST cluster only)\n"
        if code == 0
        else "ACCOUNT_READ_PERFORMANCE_PG_ARGUMENTS_INVALID\n",
        "",
    )


@pytest.mark.parametrize("status,code", [("passed", 0), ("unknown", 3)])
def test_explicit_run_keeps_terminal_outcomes_distinct(monkeypatch, capsys, status, code):
    monkeypatch.setattr(runner, "run", lambda **_kwargs: {"status": status})
    assert runner.main(["--run"]) == code
    assert capsys.readouterr() == ("ACCOUNT_READ_PERFORMANCE_PG_" + status.upper() + "\n", "")


@pytest.mark.parametrize(
    "error", [RuntimeError("PRIVATE_PASSWORD_SESSION_PROBE"), KeyboardInterrupt(), SystemExit(7)]
)
def test_primary_failure_stays_unknown_without_secret_diagnostics(monkeypatch, capsys, error):
    def fail(**_kwargs):
        raise error

    monkeypatch.setattr(runner, "run", fail)
    assert runner.main(["--run"]) == 3
    assert capsys.readouterr() == (runner.UNKNOWN + "\n", "")


def test_contract_case_and_budgets_do_not_claim_browser_or_worker_coverage():
    assert runner.CONTRACT == "account-read-performance-pg-cluster/v1"
    assert runner.SCHEMA == "0046_forward_simulation"
    assert runner.CASE == "test_normal_account_command_batches_and_tcp_preserve_complete_ledger"
    assert runner.TEST == "backend/tests/test_account_read_performance_live_pg.py::" + runner.CASE
    assert runner.MODULE == "tests.test_account_read_performance_live_pg"
    assert runner.FLAGS == (
        "LAICAI_ACCOUNT_READ_PERFORMANCE_ACCEPTANCE",
        "LAICAI_E2E_DATABASE_ISOLATED",
    )
    assert runner.CLAIMS == {
        "bounded_command_queries_and_full_prefix_verified",
        "whole_database_unchanged",
        "normal_tcp_start_reuse_stop_verified",
    }
    assert (runner.TEST_SECONDS, runner.MAX_SECONDS) == (220, 300)


@pytest.mark.parametrize("port", ["8055", "08056", "8056 ", "private", "", "65536"])
def test_nonfixed_or_malformed_port_rejects_before_any_resource_probe(monkeypatch, port):
    monkeypatch.setattr(runner.os, "environ", {"LAICAI_ACCOUNT_READ_PERFORMANCE_TEST_PORT": port})

    def forbidden(*_args, **_kwargs):
        pytest.fail("invalid port reached resource operation")

    monkeypatch.setattr(runner.previous, "port_free", forbidden)
    monkeypatch.setattr(runner.support, "spawn", forbidden)
    monkeypatch.setattr(runner.private, "_private_container", forbidden)
    with pytest.raises(runner.support.Rejected):
        runner.run()


@pytest.fixture
def evidence(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "ARTIFACTS", tmp_path)
    directory = tmp_path / ("account-read-performance-normal-" + "a" * 32)
    directory.mkdir()
    receipt = {
        "contract": "account-read-performance-normal/v1",
        "status": "backend_verified",
        "schema_revision": runner.SCHEMA,
        "identity": identity(),
    }
    (directory / "receipt.json").write_text(json.dumps(receipt), encoding="utf-8")
    document = ElementTree.Element("testsuites")
    suite = ElementTree.SubElement(
        document, "testsuite", tests="1", failures="0", errors="0", skipped="0"
    )
    case = ElementTree.SubElement(
        document[0], "testcase", name=runner.CASE, classname=runner.MODULE
    )
    properties = ElementTree.SubElement(case, "properties")
    values = {
        **dict.fromkeys(runner.CLAIMS, "True"),
        "owned_test_identity": json.dumps(identity()),
        "owned_database_cleanup_confirmed": "True",
        "artifact_directory": str(directory),
    }
    for name, value in values.items():
        ElementTree.SubElement(properties, "property", name=name, value=value)
    calls = []
    monkeypatch.setattr(runner, "revalidate", lambda path: calls.append(path) or identity())
    return SimpleNamespace(
        root=tmp_path,
        directory=directory,
        document=document,
        suite=suite,
        case=case,
        properties=properties,
        props={p.get("name"): p for p in properties},
        calls=calls,
    )


def accept(value, old=None):
    path = value.root / "junit.xml"
    ElementTree.ElementTree(value.document).write(path)
    return runner.resources_from_xml(path, set() if old is None else old)


def test_exact_xml_reopens_one_new_case_and_binds_six_identity_fields(evidence):
    assert accept(evidence) == {
        "resources": [identity()],
        "live": {"directory": str(evidence.directory), "identity": identity()},
    }
    assert evidence.calls == [evidence.directory]


@pytest.mark.parametrize(
    "issue",
    [
        "skipped",
        "failure",
        "error",
        "duplicate-case",
        "extra-suite",
        "wrong-case",
        "wrong-module",
        "count",
        "skip-count",
        "failure-count",
        "error-count",
        "duplicate-property",
        "missing-claim",
        "false-claim",
        "cleanup-unknown",
        "extra-property",
        "identity-extra",
        "identity-bool",
        "identity-duplicate",
        "old-directory",
        "wrong-prefix",
        "receipt-unknown",
        "receipt-head",
        "identity-mismatch",
    ],
)
def test_xml_rejects_missing_failed_stale_or_foreign_evidence(evidence, monkeypatch, issue):
    old = set()
    if issue in {"skipped", "failure", "error"}:
        ElementTree.SubElement(evidence.case, issue)
    elif issue == "duplicate-case":
        evidence.suite.append(deepcopy(evidence.case))
    elif issue == "extra-suite":
        ElementTree.SubElement(evidence.document, "testsuite", tests="0")
    elif issue in {"wrong-case", "wrong-module"}:
        evidence.case.set("name" if issue == "wrong-case" else "classname", "foreign")
    elif issue.endswith("count"):
        evidence.suite.set(
            {
                "count": "tests",
                "skip-count": "skipped",
                "failure-count": "failures",
                "error-count": "errors",
            }[issue],
            "2",
        )
    elif issue == "duplicate-property":
        evidence.properties.append(deepcopy(evidence.properties[0]))
    elif issue == "missing-claim":
        evidence.properties.remove(evidence.props[sorted(runner.CLAIMS)[0]])
    elif issue in {"false-claim", "cleanup-unknown"}:
        name = (
            sorted(runner.CLAIMS)[0]
            if issue == "false-claim"
            else "owned_database_cleanup_confirmed"
        )
        evidence.props[name].set("value", "False")
    elif issue == "extra-property":
        ElementTree.SubElement(evidence.properties, "property", name="extra", value="True")
    elif issue.startswith("identity-") and issue != "identity-mismatch":
        changed = identity()
        if issue == "identity-extra":
            changed["schema_revision"] = runner.SCHEMA
        elif issue == "identity-bool":
            changed["oid"] = True
        encoded = json.dumps(changed)
        if issue == "identity-duplicate":
            encoded = encoded[:-1] + ',"oid":16385}'
        evidence.props["owned_test_identity"].set("value", encoded)
    elif issue == "old-directory":
        old.add(evidence.directory.name)
    elif issue == "wrong-prefix":
        foreign = evidence.root / ("local-api-control-normal-" + "b" * 32)
        foreign.mkdir()
        evidence.props["artifact_directory"].set("value", str(foreign))
    elif issue.startswith("receipt-"):
        path = evidence.directory / "receipt.json"
        record = json.loads(path.read_text())
        record["status" if issue == "receipt-unknown" else "schema_revision"] = "unknown"
        path.write_text(json.dumps(record))
    else:
        monkeypatch.setattr(runner, "revalidate", lambda path: {**identity(), "oid": 16386})
    with pytest.raises((runner.support.Rejected, ValueError, KeyError)):
        accept(evidence, old)


def test_source_inventory_adds_four_powershell_originals_and_requires_both_parent_files(
    tmp_path, monkeypatch
):
    base = {
        "scripts/accept_account_read_performance_pg.py": "a" * 64,
        "scripts/test_accept_account_read_performance_pg.py": "b" * 64,
    }
    monkeypatch.setattr(runner, "ROOT", tmp_path)
    monkeypatch.setattr(runner.shared, "source_manifest", lambda: dict(base))
    (tmp_path / "scripts").mkdir()
    paths = [
        "scripts/start-backend.ps1",
        "scripts/stop-backend.ps1",
        "scripts/backend-local-control.ps1",
        "scripts/backend-runtime-check.ps1",
    ]
    for path in paths:
        (tmp_path / path).write_bytes(b"# synthetic exact source\n")
    result = runner.source_manifest()
    assert set(result) == set(base) | set(paths)
    assert all(
        result[path] == hashlib.sha256((tmp_path / path).read_bytes()).hexdigest() for path in paths
    )
    base.pop("scripts/test_accept_account_read_performance_pg.py")
    with pytest.raises(runner.support.Rejected):
        runner.source_manifest()


@pytest.fixture
def helper(monkeypatch):
    import importlib

    monkeypatch.syspath_prepend(str(runner.ROOT / "backend/tests"))
    return importlib.import_module("account_read_performance_live_pg")


def sql_records(counts):
    result = []
    for count in counts:
        result.append(
            {
                "sql": "SELECT simulation_commands.response FROM simulation_commands WHERE "
                "simulation_commands.account_id = :account_id "
                "AND simulation_commands.operation = :open",
                "parameters": {"account_id": "TEST:account", "open": "open"},
            }
        )
        for start in range(0, count, 32):
            size = min(32, count - start)
            result.append(
                {
                    "sql": "SELECT simulation_commands.request_hash,simulation_commands.response "
                    'FROM simulation_commands WHERE simulation_commands."key" IN (:keys)',
                    "parameters": {
                        f"key_{index}": f"TEST:key-{start + index}" for index in range(size)
                    },
                }
            )
    return result


@pytest.mark.parametrize("counts", [[0], [1], [32], [33], [64], [67], [67, 1]])
def test_command_sql_bound_has_one_opening_and_full_orm_batches_only(helper, counts):
    helper.validate_sql(sql_records(counts), counts)


@pytest.mark.parametrize("issue", ["extra", "missing", "pk-get", "too-many-keys", "projection"])
def test_sql_bound_rejects_n_plus_one_or_invalid_batch_proof(helper, issue):
    records = sql_records([67])
    if issue == "extra":
        records.append(deepcopy(records[-1]))
    elif issue == "missing":
        records.pop()
    elif issue == "pk-get":
        records[1]["sql"] = records[1]["sql"].replace(" IN (", " = (")
    elif issue == "too-many-keys":
        records[1]["parameters"]["extra"] = "TEST:extra"
    else:
        records[1]["sql"] = records[1]["sql"].replace("simulation_commands.response", "key")
    with pytest.raises(AssertionError):
        helper.validate_sql(records, [67])


def test_seed_uses_real_utc_anchor_then_normal_pause_and_sixty_six_archives(helper, monkeypatch):
    from contextlib import nullcontext
    from datetime import UTC, datetime

    original_clock = helper.accounts.utc_now
    calls, anchors = [], []
    monkeypatch.setattr(helper, "assert_fresh_source", lambda _owned: None)

    class Session:
        def __init__(self, _engine):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def begin(self):
            return nullcontext()

    def synthetic_seed(_session, patch, *, now):
        anchors.append(now)
        patch.setattr(helper.accounts, "utc_now", lambda: now)
        return SimpleNamespace(
            strategy_account_id="strategy",
            benchmark_account_id="benchmark",
            pair_id="pair",
            release_id="release",
            instrument_id="TEST:isolated",
        )

    def pause(_session, account_id, **kwargs):
        assert helper.accounts.utc_now is original_clock
        assert account_id == "strategy" and kwargs["expected_revision"] == 0
        assert kwargs["state"] == "paused" and kwargs["test_scope"] is True
        calls.append(("state", kwargs["key"]))

    def archive(_session, account_id, **kwargs):
        assert helper.accounts.utc_now is original_clock
        revision = kwargs["expected_revision"]
        assert account_id == "strategy" and revision == len(calls)
        assert kwargs["archived"] is bool(revision % 2) and kwargs["test_scope"] is True
        calls.append(("archive", kwargs["key"]))
        return {"revision": revision + 1, "archived": kwargs["archived"], "desired_state": "paused"}

    monkeypatch.setattr(helper, "Session", Session)
    monkeypatch.setattr(helper.benchmark_fixtures, "seed", synthetic_seed)
    monkeypatch.setattr(helper.accounts, "set_state", pause)
    monkeypatch.setattr(helper.accounts, "set_archived", archive)
    before = datetime.now(UTC)
    descriptor, setup = helper.seed(SimpleNamespace(engine=object()), monkeypatch)
    assert before <= anchors[0] <= datetime.now(UTC)
    assert len(anchors) == 1 and len(calls) == len({key for _, key in calls}) == 67
    assert setup["synthetic_setup_only"] is True
    assert setup["archive_commands"] == 66 and setup["pause_commands"] == 1
    assert descriptor["benchmark_account_id"] == "benchmark"


@pytest.mark.parametrize("with_browser", [False, True])
def test_explicit_browser_mode_is_forwarded_without_resource_start(monkeypatch, with_browser):
    seen = []
    monkeypatch.setattr(runner, "run", lambda **kwargs: seen.append(kwargs) or {"status": "passed"})
    assert runner.main(["--run", *(["--with-browser"] if with_browser else [])]) == 0
    assert seen == [{"with_browser": with_browser}]


def test_browser_claim_is_required_only_when_explicitly_selected(evidence):
    path = evidence.root / "junit.xml"
    ElementTree.ElementTree(evidence.document).write(path)
    with pytest.raises(runner.support.Rejected):
        runner.resources_from_xml(path, set(), with_browser=True)
    ElementTree.SubElement(
        evidence.properties, "property", name="normal_four_width_browser_verified", value="True"
    )
    receipt_path = evidence.directory / "receipt.json"
    value = json.loads(receipt_path.read_text())
    value["status"] = "passed"
    receipt_path.write_text(json.dumps(value))
    ElementTree.ElementTree(evidence.document).write(path)
    assert runner.resources_from_xml(path, set(), with_browser=True)["resources"] == [identity()]
    with pytest.raises(runner.support.Rejected):
        runner.resources_from_xml(path, set(), with_browser=False)


@pytest.fixture
def sealed_ledger(helper):
    from datetime import timedelta

    from laicai.execution import benchmark, kernel, replay
    from test_benchmark import prepared_inputs

    passive, rules, prepared = prepared_inputs()
    strategy = kernel.Account(
        "test-strategy", passive.currency, passive.initial_cash, passive.created_at
    )
    descriptor = {
        "strategy_account_id": strategy.account_id,
        "benchmark_account_id": passive.account_id,
        "release_id": "release",
        "pair_id": "f" * 64,
        "instrument_id": prepared["proof"]["instrument_id"],
    }
    result = {}
    for initial, operations in (
        (
            strategy,
            [("state", {"state": "paused"})]
            + [("archive", {"archived": bool(index % 2)}) for index in range(1, 67)],
        ),
        (
            passive,
            [
                (
                    "submit",
                    benchmark.submission(
                        passive,
                        benchmark.plan(passive, rules, prepared),
                        pair_id="f" * 64,
                        policy_hash="a" * 64,
                        submitted_at=passive.created_at + timedelta(seconds=1),
                    ),
                )
            ],
        ),
    ):
        current, facts = initial, []
        binding_hash = "b" * 64
        commands = [
            {
                "key": "open-" + initial.account_id,
                "request_hash": "a" * 64,
                "operation": "open",
                "account_id": initial.account_id,
                "created_at": replay.encode(initial.created_at),
                "response": {
                    "binding_hash": binding_hash,
                    "state_hash": replay.account_hash(initial),
                },
            }
        ]
        for sequence, (operation, payload) in enumerate(operations, 1):
            stamp = initial.created_at + timedelta(seconds=sequence)
            event_id = f"event-{sequence}"
            updated = replay.apply_operation(
                current, operation, payload, processed_at=stamp, event_id=event_id
            )
            fact = {
                "sequence": sequence,
                "operation": operation,
                "payload": payload,
                "payload_hash": replay.digest(payload),
                "processed_at": replay.encode(stamp),
                "event_id": event_id,
                "previous_hash": replay.account_hash(current),
                "result_hash": replay.account_hash(updated),
                "events": replay.encode(updated.events[len(current.events) :]),
            }
            key = f"command-{initial.account_id}-{sequence}"
            facts.append(
                {
                    "id": replay.digest({"account_id": initial.account_id, **fact}),
                    "command_key": key,
                    **fact,
                }
            )
            commands.append(
                {
                    "key": key,
                    "request_hash": "a" * 64,
                    "operation": operation,
                    "account_id": initial.account_id,
                    "created_at": replay.encode(stamp),
                    "response": {"revision": sequence, "state_hash": fact["result_hash"]},
                }
            )
            current = updated
        result[initial.account_id] = {
            "revision": len(facts),
            "binding_hash": binding_hash,
            "state_hash": replay.account_hash(current),
            "archived": False,
            "account": replay.account_payload(current),
            "facts": facts,
            "commands": commands,
        }
    return result, descriptor, rules


def test_saved_ledger_replays_normal_state_archive_prefix_and_original_benchmark(
    helper, sealed_ledger
):
    value, descriptor, _rules = sealed_ledger
    helper.validate_ledger(value, descriptor)


@pytest.mark.parametrize(
    "issue", ["tail-hash", "tail-missing", "archive-intent", "command", "opening", "extra-key"]
)
def test_saved_ledger_rejects_hidden_tail_or_command_changes(helper, sealed_ledger, issue):
    value, descriptor, _rules = sealed_ledger
    record = value[descriptor["strategy_account_id"]]
    if issue == "tail-hash":
        record["facts"][-1]["result_hash"] = "e" * 64
    elif issue == "tail-missing":
        record["facts"].pop()
    elif issue == "archive-intent":
        record["facts"][-1]["payload"]["archived"] = True
    elif issue == "command":
        record["commands"][-1]["response"]["revision"] -= 1
    elif issue == "opening":
        record["commands"][0]["response"]["binding_hash"] = "e" * 64
    else:
        record["facts"][-1]["private"] = "never accepted"
    with pytest.raises((AssertionError, ValueError)):
        helper.validate_ledger(value, descriptor)


def account_dto(helper, ledger, descriptor, rules):
    from datetime import timedelta

    record = ledger[descriptor["strategy_account_id"]]
    checked = helper.control.clock(record["facts"][-1]["processed_at"]) + timedelta(seconds=1)
    dto = dict.fromkeys(helper.ACCOUNT_FIELDS)
    dto.update(
        id=descriptor["strategy_account_id"],
        release_id=descriptor["release_id"],
        role="strategy",
        instrument_id=descriptor["instrument_id"],
        data_mode="fixture",
        currency="CNY",
        revision=67,
        archived=False,
        desired_state="paused",
        health="ready",
        reason_code=None,
        orders=[],
        events=deepcopy(record["account"]["events"]),
        source_context=[],
        event_count=1,
        order_count=0,
        simulation_enabled=False,
        confirmation_enabled=True,
        positions=[],
        decision_schedule=None,
        checked_at=checked.isoformat(),
        rules=helper.replay.encode(rules),
        strategy_release={
            "id": descriptor["release_id"],
            "version": 1,
            "algorithm_id": "dual-ma",
            "published_at": record["account"]["created_at"],
            "config_hash": "c" * 64,
            "code_hash": "d" * 64,
        },
        cash="100000",
        initial_cash="100000",
        available_cash="100000",
        frozen_cash="0",
        fees="0",
    )
    return dto


def test_dto_comparison_excludes_only_independent_checked_at(helper, sealed_ledger):
    from datetime import timedelta

    ledger, descriptor, rules = sealed_ledger
    before = account_dto(helper, ledger, descriptor, rules)
    actual = deepcopy(before)
    actual["checked_at"] = (
        helper.control.clock(before["checked_at"]) + timedelta(seconds=1)
    ).isoformat()
    helper.compare_dto(
        actual,
        before,
        "account",
        descriptor,
        started_at=before["checked_at"],
        finished_at=actual["checked_at"],
    )
    assert actual["checked_at"] != before["checked_at"]


@pytest.mark.parametrize(
    "issue", ["cash", "root-key", "release-key", "instrument", "event", "clock"]
)
def test_dto_comparison_rejects_finance_identity_private_or_unbounded_clock(
    helper, sealed_ledger, issue
):
    ledger, descriptor, rules = sealed_ledger
    original = account_dto(helper, ledger, descriptor, rules)
    actual = deepcopy(original)
    if issue == "cash":
        actual["cash"] = "99999"
    elif issue == "root-key":
        actual["token"] = "never accepted"
    elif issue == "release-key":
        actual["strategy_release"]["private"] = "never accepted"
    elif issue == "instrument":
        actual["instrument_id"] = "TEST:other"
    elif issue == "event":
        actual["events"] = []
    else:
        actual["checked_at"] = "2099-01-01T00:00:00+00:00"
    with pytest.raises(AssertionError):
        helper.compare_dto(
            actual,
            original,
            "account",
            descriptor,
            started_at=original["checked_at"],
            finished_at=original["checked_at"],
        )


def test_dirty_tail_rolls_back_and_does_not_dereference_expired_closed_orm(helper, monkeypatch):
    original = {"revision": helper.FACTS, "state_hash": "a" * 64}
    observations = []

    class Command:
        response = deepcopy(original)

    class Tail:
        @property
        def command_key(self):
            assert not sessions[0].closed
            return "original-tail-key"

    sessions = []

    class Session:
        def __init__(self, _engine, *, autoflush):
            assert autoflush is False
            self.closed, self.command = False, Command()
            sessions.append(self)

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            self.closed = True

        def connection(self, *, execution_options):
            assert execution_options == {"isolation_level": "REPEATABLE READ"}

        def execute(self, statement):
            assert str(statement) == "SET TRANSACTION READ ONLY"

        def get(self, model, key):
            if model is helper.SimulationAccount:
                return object()
            assert model is helper.SimulationCommand and key == "original-tail-key"
            observations.append(key)
            return self.command

        def scalar(self, _statement):
            return Tail()

        @property
        def dirty(self):
            return {self.command}

        def rollback(self):
            self.closed = True

    def reconstruct(session, _row):
        if session is sessions[0]:
            assert session.command.response["revision"] == helper.FACTS - 1
            raise helper.accounts.AccountConflict("FACT_COMMAND_MISMATCH")
        assert session.command.response == original
        return object(), [object()] * helper.FACTS, False

    monkeypatch.setattr(helper, "Session", Session)
    monkeypatch.setattr(helper.accounts, "_reconstruct", reconstruct)
    assert helper.dirty_tail(
        SimpleNamespace(engine=object()), {"strategy_account_id": "strategy"}
    ) == {
        "code": "FACT_COMMAND_MISMATCH",
        "sequence": helper.FACTS,
        "database_original_preserved": True,
    }
    assert observations == ["original-tail-key", "original-tail-key"]
    assert all(session.closed for session in sessions)


def test_body_unknown_keeps_owned_database_retention_flag_and_static_saved_diagnostic(
    helper,
    tmp_path,
    monkeypatch,
):
    import importlib
    from datetime import UTC, datetime, timedelta

    live = importlib.import_module("test_account_read_performance_live_pg")
    (tmp_path / "artifacts").mkdir()
    monkeypatch.setattr(helper, "ROOT", tmp_path)
    monkeypatch.setattr(helper.control, "_private", lambda path, *, create: path.mkdir())
    monkeypatch.setenv(
        "LAICAI_RELEASE_RESULTS_CASE_DEADLINE",
        (datetime.now(UTC) + timedelta(seconds=200)).isoformat(),
    )
    monkeypatch.delenv(helper.BROWSER_FLAG, raising=False)
    monkeypatch.setattr(helper, "seed", lambda *_args: ({}, {}))
    secret = "PRIVATE_CREDENTIAL_NEVER_SERIALIZED"

    def unknown(*_args, **_kwargs):
        raise KeyboardInterrupt(secret)

    monkeypatch.setattr(helper, "exercise", unknown)
    owned = SimpleNamespace(outcome_unconfirmed=False)
    with pytest.raises(live.CleanupUnconfirmed):
        live.test_normal_account_command_batches_and_tcp_preserve_complete_ledger(
            owned,
            monkeypatch,
            lambda *_args: None,
        )
    assert owned.outcome_unconfirmed is True
    receipts = list((tmp_path / "artifacts").glob("*/receipt.json"))
    assert len(receipts) == 1
    body = receipts[0].read_text()
    assert secret not in body and json.loads(body)["status"] == "unknown"
