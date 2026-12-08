"""Offline journal red controls; toy row contexts are not financial-chain replay."""

import ast
import inspect
import json
from copy import deepcopy
from datetime import timedelta

import current_worker_partial_journal as journal
import pytest
import test_current_worker_partial_fixture as fixture_test
from sqlalchemy import JSON, Boolean, DateTime, Integer, Numeric

from laicai.execution import replay
from laicai.platform import corporate_source_contract as corporate

T = fixture_test.ANCHOR + timedelta(seconds=20)
START = T + timedelta(seconds=10)
CHECKED = T + timedelta(minutes=15, seconds=15)
STOP = CHECKED + timedelta(seconds=3)


def raw(value):
    return json.dumps(replay.encode(value), sort_keys=True, ensure_ascii=False)


def rows(values):
    return sorted(raw(value) for value in values)


def schema_row(model, **values):
    result = {}
    for column in model.__table__.columns:
        result[column.name] = (
            None
            if column.nullable
            else T
            if isinstance(column.type, DateTime)
            else False
            if isinstance(column.type, Boolean)
            else 1
            if isinstance(column.type, Integer)
            else 100000
            if isinstance(column.type, Numeric)
            else {}
            if isinstance(column.type, JSON)
            else "synthetic"
        )
    result.update(values)
    return replay.encode(result)


def prepare_descriptor(descriptor):
    for role in ("strategy", "benchmark"):
        binding = {"role": role, "pair_id": descriptor["chain"]["pair_id"]}
        descriptor["chain"]["prepared_accounts"][role]["binding_hash"] = replay.digest(binding)
    for value in (descriptor["chain"], descriptor):
        value["context_hash"] = replay.digest(
            {key: item for key, item in value.items() if key != "context_hash"}
        )


def evidence(descriptor, jobs, current):
    chain = descriptor["chain"]
    proof = dict.fromkeys(journal.PROOF_MODELS)
    financial = {
        "contract": "current-worker-partial-checks/v1",
        "variant": "priced",
        "context_hash": descriptor["context_hash"],
        "financial": {},
        "valuation_reports": {},
        "comparison_reports": [],
        "comparison_export_hashes": {"json": "f" * 64, "csv": "f" * 64},
        "price_publication": {"snapshot": {}, "bar": {}, "observation": {}, "member": {}},
        "current": {
            "watermarks": {},
            "valuation_report_ids": {},
            "comparison_report_id": jobs["comparison"]["last_report_id"],
        },
    }
    accounts, facts, reports = [], [], []
    for index, role in enumerate(("strategy", "benchmark")):
        identity = chain[role + "_account_id"]
        revision = jobs["valuation"][role]["last_seen_revision"]
        state_hash = str(index + 4) * 64
        binding = {"role": role, "pair_id": chain["pair_id"]}
        account = schema_row(
            journal.SimulationAccount,
            id=identity,
            role=role,
            instrument_id=chain["instrument_id"],
            release_id=chain["release_id"],
            currency="CNY",
            data_mode="fixture",
            binding=binding,
            binding_hash=replay.digest(binding),
            revision=revision,
            state_hash=state_hash,
        )
        own_facts = [
            schema_row(
                journal.SimulationFact,
                id=replay.digest([role, sequence]),
                account_id=identity,
                sequence=sequence,
                result_hash=state_hash if sequence == revision else "9" * 64,
                payload={},
                payload_hash=replay.digest({}),
            )
            for sequence in range(1, revision + 1)
        ]
        sequence = jobs["comparison"]["last_" + role + "_valuation_sequence"]
        report = schema_row(
            journal.SimulationValuationReport,
            id=jobs["valuation"][role]["last_report_id"],
            sequence=sequence,
            account_id=identity,
            account_revision=revision,
            state_hash=state_hash,
            binding_hash=account["binding_hash"],
            last_fact_id=own_facts[-1]["id"],
            input_hash=jobs["valuation"][role]["last_input_hash"],
            manifest_hash="d" * 64,
            payload_hash="e" * 64,
            status="complete",
            as_of=T - timedelta(seconds=5),
            known_at=T - timedelta(seconds=4),
            recorded_at=T - timedelta(seconds=3),
        )
        accounts.append(account)
        facts.extend(own_facts)
        reports.append(report)
        financial["financial"][role] = {
            "account": {
                key: account[key] for key in ("id", "revision", "state_hash", "binding_hash")
            },
            "facts": own_facts,
            "run": {},
            "attempts": [],
            "commands": [],
            "fact_receipts": [],
        }
        financial["financial"][role]["account"].update(
            cash="70240" if role == "strategy" else "50400",
            fees="30" if role == "strategy" else "50",
            frozen_cash="0",
            available_cash="70240" if role == "strategy" else "50400",
            positions=[],
            orders=[],
        )
        if role == "strategy":
            financial["financial"][role]["export_hashes"] = {"json": "f" * 64, "csv": "f" * 64}
        financial["valuation_reports"][role] = [report]
        financial["current"]["watermarks"][role] = sequence
        financial["current"]["valuation_report_ids"][role] = report["id"]
    pair = schema_row(
        journal.SimulationBenchmarkPair,
        id=chain["pair_id"],
        strategy_account_id=chain["strategy_account_id"],
        benchmark_account_id=chain["benchmark_account_id"],
        policy={},
        policy_hash=replay.digest({}),
        created_at=T - timedelta(days=4),
    )
    comp = schema_row(
        journal.SimulationComparisonReport,
        id=jobs["comparison"]["last_report_id"],
        pair_id=pair["id"],
        input_hash=jobs["comparison"]["last_input_hash"],
    )
    financial["comparison_reports"] = [comp]
    identity = schema_row(
        journal.Instrument,
        id=chain["instrument_id"],
        currency="CNY",
        venue="TEST",
        timezone="UTC",
        verification_status="fixture",
    )
    for table, values in (
        ("simulation_accounts", accounts),
        ("simulation_facts", facts),
        ("account_valuations", reports),
        ("account_comparisons", [comp]),
        ("simulation_benchmark_pairs", [pair]),
        ("instruments", [identity]),
    ):
        proof[table] = rows(values)
    decoded = {
        table: [journal._typed(journal.decode(value), model) for value in proof[table]]
        for table, model in journal.PROOF_MODELS.items()
    }
    contexts = journal._contexts(
        decoded, {row["id"]: row for row in accounts}, financial, descriptor
    )
    markers = {
        name: rows([{"singleton": True, "contract": contract, "started_at": T - timedelta(days=5)}])
        for name, contract in journal.MARKERS.items()
    }
    old, added = [], []
    for index, (key, row) in enumerate(journal._job_map(jobs).items(), 1):
        context = contexts[key].model_dump(mode="json")
        contract = {
            "action_jobs": corporate.CONTRACT,
            "valuation_jobs": journal.valuation.CONTRACT,
            "comparison_jobs": journal.comparison.CONTRACT,
        }[key[0]]
        old.append(
            {
                "id": index,
                "contract": contract,
                "source_relation": key[0],
                "run_id": key[1],
                "captured_at": T + timedelta(microseconds=index),
                "operation": "insert",
                "before": None,
                "after": row,
                "context": context,
            }
        )
    # Normal producer ordering is not an oracle assumption. Pick one legal order.
    ordered = (
        [key for key in contexts if key[0] == "action_jobs"]
        + [key for key in contexts if key[0] == "valuation_jobs"]
        + [key for key in contexts if key[0] == "comparison_jobs"]
    )
    old_by_key = {(row["source_relation"], row["run_id"]): row for row in old}
    final = journal._job_map(current)
    for identifier, key in enumerate(ordered, len(old) + 1):
        added.append(
            {
                **old_by_key[key],
                "id": identifier,
                "operation": "update",
                "before": old_by_key[key]["after"],
                "after": final[key],
                "captured_at": CHECKED + timedelta(microseconds=identifier),
            }
        )
    return financial, proof, markers, rows(old), rows([*old, *added])


@pytest.fixture
def sample():
    from test_current_worker_report_restore_checks import job_values

    descriptor = fixture_test.descriptor()
    prepare_descriptor(descriptor)
    jobs, current = job_values(descriptor), job_values(descriptor, CHECKED)
    financial, proof, markers, old, new = evidence(descriptor, jobs, current)
    before = {
        "tables": {journal.TABLE: old},
        "capture_markers": markers,
        "proof_tables": proof,
        "sequence_runtime": {journal.SEQUENCE: {"last_value": 5, "is_called": True}},
    }
    after = deepcopy(before)
    after["tables"][journal.TABLE] = new
    after["sequence_runtime"][journal.SEQUENCE]["last_value"] = 10
    return {
        "before": before,
        "after": after,
        "descriptor": descriptor,
        "baseline_financial": financial,
        "baseline_jobs": jobs,
        "final_jobs": current,
        "started_at": START,
        "stopped_at": STOP,
    }


def catalog(operations):
    return {
        "logical": {
            name: journal.rows_hash(raws)
            for name, raws in (
                *operations["proof_tables"].items(),
                *operations["capture_markers"].items(),
            )
        },
        "protection_and_sequences": {"sequences": {"items": [sequence_config()]}},
    }


def sequence_config():
    return {
        "name": journal.SEQUENCE,
        "schema": "public",
        "data_type": "bigint",
        "start": 1,
        "minimum": 1,
        "maximum": 9223372036854775807,
        "increment": 1,
        "cache": 1,
        "cycle": False,
        "owner": "laicai",
        "persistence": "p",
        "acl": None,
        "owned_by": [
            {"schema": "public", "table": journal.TABLE, "column": "id", "dependency": "i"}
        ],
    }


def audit(sample):
    return journal.verify(
        **sample, baseline_catalog=catalog(sample["before"]), after_catalog=catalog(sample["after"])
    )


def test_positive_full_column_rows_close_to_independent_fixed_financial_and_markers(sample):
    original = deepcopy(sample)
    assert audit(sample) == {
        "contract": journal.CONTRACT,
        "new_events": 5,
        "source_ids": list(range(6, 11)),
        "subjects": 5,
        "comparison_causes": {
            "own_due": {"count": 1, "source_ids": [10]},
            "valuation_dependency": {"count": 0, "source_ids": []},
        },
        "by_relation": {"action_jobs": 2, "valuation_jobs": 2, "comparison_jobs": 1},
    }
    assert sample == original


@pytest.mark.parametrize(
    "change",
    [
        "old-edit",
        "old-delete",
        "missing",
        "duplicate",
        "insert",
        "wrong-run",
        "wrong-family",
        "before",
        "head",
        "hash",
        "headfact",
        "W",
        "report",
        "report-clock",
        "blocker",
        "early",
        "future",
        "due",
        "schedule",
        "status",
        "reference",
        "allocation",
        "sequence",
    ],
)
def test_even_rehashed_catalog_cannot_hide_invalid_journal_delta(sample, change):
    values = [json.loads(value) for value in sample["after"]["tables"][journal.TABLE]]
    target = next(row for row in values if row["id"] == 10)
    if change == "old-edit":
        next(row for row in values if row["id"] == 1)["captured_at"] = replay.encode(T)
    elif change == "old-delete":
        values.remove(next(row for row in values if row["id"] == 1))
    elif change == "missing":
        values.remove(target)
    elif change == "duplicate":
        values.append(deepcopy(target))
    elif change == "insert":
        target.update(operation="insert", before=None)
    elif change == "wrong-run":
        target["run_id"] = "f" * 64
    elif change == "wrong-family":
        target["source_relation"] = "decision_windows"
    elif change == "before":
        target["before"]["last_input_hash"] = "f" * 64
    elif change in {"head", "hash", "headfact", "W", "report", "report-clock", "blocker"}:
        key, bad = {
            "head": ("head_revision", 10),
            "hash": ("head_state_hash", "f" * 64),
            "headfact": ("head_fact_id", "f" * 64),
            "W": ("valuation_sequence", 5),
            "report": ("valuation_report_id", "f" * 64),
            "report-clock": ("valuation_recorded_at", replay.encode(T)),
            "blocker": (
                "valuation_block",
                {
                    "status": "blocked",
                    "reason_code": "PRICE_MISSING",
                    "last_checked_at": None,
                    "last_seen_revision": None,
                    "last_report_id": None,
                },
            ),
        }[change]
        target["context"]["strategy"][key] = bad
    elif change == "early":
        target["captured_at"] = replay.encode(START - timedelta(microseconds=1))
    elif change == "future":
        target["captured_at"] = replay.encode(STOP + timedelta(microseconds=1))
    elif change == "due":
        target["after"]["last_checked_at"] = replay.encode(T + timedelta(seconds=1))
    elif change == "schedule":
        target["after"]["next_check_at"] = replay.encode(STOP + timedelta(minutes=1))
    elif change == "status":
        target["after"].update(status="blocked", reason_code="COMPARISON_FAILED")
    elif change == "reference":
        target["after"]["last_input_hash"] = "f" * 64
    elif change == "allocation":
        target["id"] += 1
    else:
        sample["after"]["sequence_runtime"][journal.SEQUENCE]["last_value"] += 1
    sample["after"]["tables"][journal.TABLE] = rows(values)
    with pytest.raises(journal.JournalRejected) as failure:
        audit(sample)
    assert failure.value.code in journal.ERROR_CODES


@pytest.mark.parametrize(
    "area",
    [
        "marker",
        "marker-bool",
        "marker-contract",
        "marker-time",
        "proof-row",
        "proof-type",
        "proof-extra",
        "financial",
        "prefix-rehash",
    ],
)
def test_independent_raw_proof_and_installation_not_self_claimed_context(sample, area):
    if area.startswith("marker"):
        table = "platform_corporate_source_capture"
        value = json.loads(sample["after"]["capture_markers"][table][0])
        if area == "marker":
            sample["after"]["capture_markers"].pop(table)
        else:
            key, bad = {
                "marker-bool": ("singleton", 1),
                "marker-contract": ("contract", "platform-task-source/v1"),
                "marker-time": ("started_at", replay.encode(STOP)),
            }[area]
            value[key] = bad
            sample["before"]["capture_markers"][table] = sample["after"]["capture_markers"][
                table
            ] = rows([value])
    elif area.startswith("proof"):
        table = "account_valuations"
        values = [json.loads(raw) for raw in sample["after"]["proof_tables"][table]]
        key, bad = {
            "proof-row": ("state_hash", "f" * 64),
            "proof-type": ("sequence", True),
            "proof-extra": ("secret", "not accepted"),
        }[area]
        values[0][key] = bad
        sample["before"]["proof_tables"][table] = sample["after"]["proof_tables"][table] = rows(
            values
        )
    elif area == "financial":
        sample["baseline_financial"]["current"]["watermarks"]["strategy"] = True
    else:
        for moment in ("before", "after"):
            values = [json.loads(raw) for raw in sample[moment]["tables"][journal.TABLE]]
            for value in values:
                if value["source_relation"] == "comparison_jobs":
                    value["context"]["strategy"]["head_fact_id"] = "f" * 64
            sample[moment]["tables"][journal.TABLE] = rows(values)
    with pytest.raises(journal.JournalRejected):
        audit(sample)


def test_no_process_source_writer_clock_or_resource_access():
    tree = ast.parse(inspect.getsource(journal))
    calls = {
        node.func.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
    }
    assert not calls & {
        "execute",
        "connect",
        "commit",
        "add",
        "flush",
        "Popen",
        "provide_inputs",
        "utcnow",
        "now",
    }
    assert "FOR UPDATE" not in inspect.getsource(journal)


def test_duplicate_nonfinite_and_oversized_json_are_closed():
    for value in ('{"id":1,"id":2}', '{"id":NaN}', "[]", "x" * (journal.MAX_ROW_BYTES + 1)):
        with pytest.raises(journal.JournalRejected):
            journal.decode(value)


def set_check(row, at):
    row.update(
        last_checked_at=replay.encode(at), next_check_at=replay.encode(at + timedelta(minutes=15))
    )


def regenerate(sample):
    financial, proof, markers, old, new = evidence(
        sample["descriptor"], sample["baseline_jobs"], sample["final_jobs"]
    )
    sample["baseline_financial"] = financial
    for name in ("before", "after"):
        sample[name]["proof_tables"] = deepcopy(proof)
        sample[name]["capture_markers"] = deepcopy(markers)
    old_values, new_values = [json.loads(item) for item in old], [json.loads(item) for item in new]
    for value in old_values:
        value["captured_at"] = replay.encode(START - timedelta(microseconds=1))
    by_id = {value["id"]: value for value in old_values}
    for index, value in enumerate(new_values):
        if value["id"] in by_id:
            new_values[index] = deepcopy(by_id[value["id"]])
        else:
            value["captured_at"] = replay.encode(
                journal._time(value["after"]["last_checked_at"])
                + timedelta(microseconds=value["id"])
            )
    sample["before"]["tables"][journal.TABLE] = rows(old_values)
    sample["after"]["tables"][journal.TABLE] = rows(new_values)


def early_dependency(sample):
    set_check(sample["baseline_jobs"]["comparison"], T + timedelta(seconds=5))
    for role in ("strategy", "benchmark"):
        set_check(sample["final_jobs"]["valuation"][role], T + timedelta(minutes=15, seconds=1))
    set_check(sample["final_jobs"]["comparison"], T + timedelta(minutes=15, seconds=2))
    regenerate(sample)


def test_comparison_may_recheck_before_own_due_only_from_already_captured_valuation(sample):
    early_dependency(sample)
    result = audit(sample)
    assert result["comparison_causes"] == {
        "own_due": {"count": 0, "source_ids": []},
        "valuation_dependency": {"count": 1, "source_ids": [10]},
    }
    from current_worker_report_restore_checks import _rechecked

    assert _rechecked(sample["final_jobs"], sample["baseline_jobs"], target_started_at=START)


@pytest.mark.parametrize(
    "change", ["future-id", "future-capture", "not-newer", "unrelated-subject"]
)
def test_final_valuation_state_is_not_a_license_to_borrow_future_or_unrelated_cause(sample, change):
    early_dependency(sample)
    values = [json.loads(value) for value in sample["after"]["tables"][journal.TABLE]]
    comp = next(row for row in values if row["id"] == 10)
    vals = [row for row in values if row["source_relation"] == "valuation_jobs" and row["id"] > 5]
    if change == "future-id":
        # Keep allocated IDs exact, but put both dependency edges after comparison.
        comp["id"] = 8
        for row, identifier in zip(vals, (9, 10), strict=True):
            row["id"] = identifier
    elif change == "future-capture":
        for row in vals:
            row["captured_at"] = replay.encode(STOP)
    elif change == "not-newer":
        for row in vals:
            set_check(row["after"], T + timedelta(seconds=4))
    else:
        for row in vals:
            row["run_id"] = "11111111-1111-4111-8111-111111111111"
    sample["after"]["tables"][journal.TABLE] = rows(values)
    with pytest.raises(journal.JournalRejected):
        audit(sample)


def test_two_comparison_checks_close_each_real_dependency_and_final_cursor(sample):
    set_check(sample["baseline_jobs"]["comparison"], T + timedelta(seconds=5))
    set_check(sample["baseline_jobs"]["valuation"]["benchmark"], T + timedelta(seconds=8))
    for role in ("strategy", "benchmark"):
        set_check(sample["final_jobs"]["corporate"][role], T + timedelta(minutes=15, seconds=1))
    set_check(sample["final_jobs"]["valuation"]["strategy"], T + timedelta(minutes=15, seconds=1))
    set_check(sample["final_jobs"]["valuation"]["benchmark"], T + timedelta(minutes=15, seconds=10))
    set_check(sample["final_jobs"]["comparison"], T + timedelta(minutes=15, seconds=11))
    regenerate(sample)
    values = [json.loads(value) for value in sample["after"]["tables"][journal.TABLE]]
    last = next(row for row in values if row["id"] == 10)
    first = deepcopy(last)
    first.update(id=9)
    set_check(first["after"], T + timedelta(minutes=15, seconds=2))
    first["captured_at"] = replay.encode(T + timedelta(minutes=15, seconds=2, microseconds=9))
    benchmark = next(row for row in values if row["id"] == 9)
    benchmark["id"] = 10
    last.update(id=11, before=deepcopy(first["after"]))
    values.append(first)
    sample["after"]["tables"][journal.TABLE] = rows(values)
    sample["after"]["sequence_runtime"][journal.SEQUENCE]["last_value"] = 11
    result = audit(sample)
    assert result["new_events"] == 6
    assert result["comparison_causes"]["valuation_dependency"] == {
        "count": 2,
        "source_ids": [9, 11],
    }


@pytest.mark.parametrize("change", [None, "edit", "delete", "reformat"])
def test_all_six_old_families_are_kept_byte_for_byte_without_filtering(sample, change):
    import test_confirmation_source_contract as confirmation_test
    import test_decision_source_contract as decision_test
    import test_task_source_contract as research_test

    def shift(value):
        if isinstance(value, journal.datetime):
            return value - timedelta(days=1)
        if type(value) is dict:
            return {key: shift(part) for key, part in value.items()}
        return value

    extra = [
        research_test.source_event(),
        shift(confirmation_test.source()),
        shift(decision_test.source(initial=True, update=False)),
    ]
    for identifier, value in enumerate(extra, 6):
        value["id"] = identifier
    old = [json.loads(value) for value in sample["before"]["tables"][journal.TABLE]]
    new = [
        json.loads(value)
        for value in sample["after"]["tables"][journal.TABLE]
        if json.loads(value)["id"] > 5
    ]
    for row in new:
        row["id"] += 3
    sample["before"]["tables"][journal.TABLE] = rows([*old, *extra])
    sample["after"]["tables"][journal.TABLE] = rows([*old, *extra, *new])
    sample["before"]["sequence_runtime"][journal.SEQUENCE]["last_value"] = 8
    sample["after"]["sequence_runtime"][journal.SEQUENCE]["last_value"] = 13
    assert len({row["contract"] for row in [*old, *extra]}) == 6
    if change is None:
        assert audit(sample)["new_events"] == 5
    else:
        target = raw(extra[0])
        values = sample["after"]["tables"][journal.TABLE]
        values.remove(target)
        if change == "edit":
            values.append(raw({**extra[0], "captured_at": T}))
        elif change == "reformat":
            values.append(json.dumps(replay.encode(extra[0]), separators=(",", ":")))
        sample["after"]["tables"][journal.TABLE] = sorted(values)
        with pytest.raises(journal.JournalRejected, match="PREFIX_CHANGED"):
            audit(sample)


@pytest.mark.parametrize(
    "key,bad",
    [
        ("cache", 2),
        ("increment", True),
        ("owner", "postgres"),
        ("cycle", True),
        ("owned_by", []),
        ("data_type", "integer"),
    ],
)
def test_journal_sequence_configuration_is_the_owned_identity_not_arbitrary_counter(
    sample, key, bad
):
    before, after = catalog(sample["before"]), catalog(sample["after"])
    for value in (before, after):
        value["protection_and_sequences"]["sequences"]["items"][0][key] = bad
    with pytest.raises(journal.JournalRejected, match="SEQUENCE_INVALID"):
        journal.verify(**sample, baseline_catalog=before, after_catalog=after)
