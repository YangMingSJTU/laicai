"""Detached normal-shaped evidence; never connect a database or start a monitor."""

import hashlib
import json
from contextlib import nullcontext
from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace

import current_api_monitor_checks as checks
import current_api_monitor_fixture as fixture
import current_worker_restore_checks as catalog
import pytest
from test_current_api_monitor_fixture import moment, run_row, source_row
from test_incident_store import Session as IncidentSession

from laicai.platform import incident_store, task_source_delivery
from laicai.platform.incident_models import PlatformIncident, PlatformIncidentEvent
from laicai.platform.incident_pages import build_page
from laicai.platform.incident_timeline_schemas import TimelineEntry, TimelinePage
from laicai.platform.task_transition_contract import source_fingerprint


def monitor(cycle=1, *, state="source_unavailable", checked=None):
    # Cycle2 begins 60 seconds AFTER cycle1 actually finished, not after enqueue.
    queued, entered, finished = (1, 2, 4) if cycle == 1 else (64, 65, 70)
    outcome = "source_unavailable" if state == "stopped" else state
    source = "unavailable" if outcome == "source_unavailable" else "sampled"
    delivery = "pending" if outcome == "delivery_pending" else "no_pending"
    return {
        "contract": "platform-incident-monitor/v2",
        "scope": "fixture",
        "authority": "serving_api",
        "observer_context": "a" * 64,
        "history_complete": False,
        "checked_at": moment(checked or (5 if cycle == 1 else 71)).isoformat(),
        "valid_until": moment((checked or (5 if cycle == 1 else 71)) + 30).isoformat(),
        "interval_seconds": 60,
        "stale_after_seconds": 180,
        "process_started_at": moment(1).isoformat(),
        "enabled": True,
        "state": state,
        "attempt": {
            "cycle": cycle,
            "queued_at": moment(queued).isoformat(),
            "started_at": moment(entered).isoformat(),
            "finished_at": moment(finished).isoformat(),
            "outcome": outcome,
        },
        "last_commit": {
            "cycle": cycle,
            "source_checked_at": moment(finished - 1).isoformat(),
            "confirmed_at": moment(finished).isoformat(),
            "source_outcome": source,
            "delivery_outcome": delivery,
        },
    }


def raw(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def operations(tables=None):
    seqs = {name: {"last_value": 1, "is_called": False} for name in checks.SEQUENCES}
    seqs.update(
        {f"fixed_sequence_{number}": {"last_value": 1, "is_called": False} for number in range(11)}
    )
    return {
        "contract": checks.CONTRACT,
        "tables": tables or {name: [] for name in checks.MODELS},
        "stable_evidence": {
            "platform_metadata": [raw({"key": "queue_schema_version", "value": "3.0.2"})],
            "platform_task_source_capture": [
                raw(
                    {
                        "singleton": True,
                        "contract": "platform-task-source/v1",
                        "started_at": moment(-60).isoformat(),
                    }
                )
            ],
        },
        "sequence_runtime": seqs,
    }


def fingerprint(ops):
    logical = {
        name: checks.rows_hash(rows)
        for name, rows in (*ops["tables"].items(), *ops["stable_evidence"].items())
    }
    # Synthetic unrelated stable slots, not an inventory of real table names.
    logical.update({f"stable_{number}": checks.rows_hash([]) for number in range(55)})
    logical.update(
        {
            name: checks.rows_hash([])
            for name in (
                "stock_daily_snapshots",
                "stock_daily_receipts",
                "fund_cash_source_snapshots",
                "fund_cash_source_receipts",
                "fund_cash_recovery_events",
                "platform_security_audit_events",
                "stock_cash_evidence_snapshots",
                "stock_cash_evidence_receipts",
                "stock_share_evidence_snapshots",
                "stock_share_evidence_receipts",
            )
        }
    )
    states = [
        (name, (value["last_value"], value["is_called"]))
        for name, value in sorted(ops["sequence_runtime"].items())
    ]
    logical["schema"] = {
        "sha256": "a" * 64,
        "trigger_count": 112,
        "components": {
            name: "b" * 64
            for name in ("columns", "triggers", "constraints", "indexes", "functions")
        },
    }
    logical["schema"]["components"]["sequences"] = hashlib.sha256(
        json.dumps(states).encode()
    ).hexdigest()
    return {
        "contract": catalog.CONTRACT,
        "logical": logical,
        "protection_and_sequences": {
            "schema_revision": fixture.HEAD,
            "table_count": 72,
            "triggers": {"count": 112, "sha256": "c" * 64, "items": []},
            "sequences": {
                "count": 13,
                "sha256": "d" * 64,
                "items": [{"name": name} for name in sorted(ops["sequence_runtime"])],
            },
        },
    }


def evidence():
    source = source_row()
    creation = {
        "contract": fixture.CREATION_CONTRACT,
        "run_id": source.run_id,
        "run": fixture.columns(run_row()),
        "source": source.model_dump(mode="json"),
        "first_confirmed_at": fixture.replay.encode(moment(6)),
        "create_started_at": fixture.replay.encode(moment(7)),
        "precommit_at": fixture.replay.encode(moment(9)),
        "commit_confirmed_at": fixture.replay.encode(moment(10)),
    }
    finding = task_source_delivery._finding(
        None, source, [], None, started=moment(-60), checked=moment(66)
    )
    session = IncidentSession()
    incident_store.append_finding(session, finding, detected_at=moment(66), recorded_at=moment(67))
    binding, event = next(iter(session.bindings.values())), session.events[0]
    record = incident_store._validate_stream(binding, [event], checked_at=moment(74))
    rows = {
        "incident": fixture.columns(binding),
        "event": fixture.columns(event),
        "receipt": {
            "source_event_id": source.id,
            "contract": "platform-task-delivery/v1",
            "source_fingerprint": source_fingerprint(source),
            "outcome": "observed",
            "incident_id": binding.id,
            "event_id": event.id,
            "recorded_at": moment(68).isoformat(),
        },
    }
    page = build_page(
        [record],
        scope="fixture",
        status="all",
        limit=20,
        now=moment(72),
        watermark=event.sequence,
        database="a" * 64,
        cursor=None,
    ).model_dump(mode="json")
    timeline = TimelinePage(
        scope="fixture",
        incident_id=binding.id,
        head_event_id=event.id,
        checked_at=moment(73),
        watermark=event.sequence,
        total_events=1,
        items=[
            TimelineEntry(
                sequence=event.sequence,
                event_type="observed",
                previous_event_id=None,
                record=record,
            )
        ],
        next_cursor=None,
    ).model_dump(mode="json")
    first, final = monitor(), monitor(2)
    proof = checks.delivery(first, final, creation, rows, page, timeline, observed_at=moment(74))
    before = operations()
    after = deepcopy(before)
    after["tables"]["research_runs"] = [raw(creation["run"])]
    after["tables"]["platform_task_source_events"] = [raw(creation["source"])]
    for key, table in (
        ("incident", "platform_incidents"),
        ("event", "platform_incident_events"),
        ("receipt", "platform_task_source_deliveries"),
    ):
        after["tables"][table] = [raw(rows[key])]
    for name in checks.SEQUENCES:
        after["sequence_runtime"][name] = {"last_value": 1, "is_called": True}
    shutdown = {
        "monitor": monitor(2, state="stopped", checked=77),
        "stop_requested_at": moment(75).isoformat(),
        "serve_returned_at": moment(76).isoformat(),
    }
    return {
        "before_catalog": fingerprint(before),
        "after_catalog": fingerprint(after),
        "before": before,
        "after": after,
        "first_operations": deepcopy(before),
        "creation": creation,
        "proof": proof,
        "first_monitor": first,
        "final_monitor": final,
        "target_rows": rows,
        "http_history": page,
        "http_timeline": timeline,
        "shutdown": shutdown,
        "started_at": moment(),
        "stopped_at": moment(78),
        "last_http_at": moment(74),
    }


def check(value):
    return checks.after_run(**value)


def refresh(value):
    value["before_catalog"] = fingerprint(value["before"])
    value["after_catalog"] = fingerprint(value["after"])


def test_normal_shape_with_independent_sampler_failure_is_accepted():
    value = evidence()
    result = check(value)
    assert result == {
        "contract": checks.CONTRACT,
        "stable_tables": 67,
        "new_research_runs": 1,
        "new_sources": 1,
        "new_deliveries": 1,
        "incidents": 1,
        "events": 1,
        "delivery_cycle": 2,
        "cycle_interval_microseconds": 60_000_000,
        "cycle_quantization_budget_microseconds": 31_250,
        "get_only_requests": True,
        "graceful_shutdown_confirmed": True,
    }


@pytest.mark.parametrize("gap", [59_990_115, 59_968_750, 60_000_000])
def test_two_clock_tick_bound_in_live_delivery_and_stopped_replay(gap):
    case = evidence()
    queued = fixture.clock(case["first_monitor"]["attempt"]["finished_at"]) + timedelta(
        microseconds=gap
    )
    for monitor_key in (case["final_monitor"], case["shutdown"]["monitor"]):
        monitor_key["attempt"]["queued_at"] = queued.isoformat()
    proof = checks.delivery(
        case["first_monitor"],
        case["final_monitor"],
        case["creation"],
        case["target_rows"],
        case["http_history"],
        case["http_timeline"],
        observed_at=moment(74),
    )
    assert proof == case["proof"]
    result = check(case)
    assert result["cycle_interval_microseconds"] == gap
    assert result["cycle_quantization_budget_microseconds"] == 31_250


@pytest.mark.parametrize("gap", [59_968_749, 59_000_000])
def test_more_than_fixed_two_ticks_early_is_never_natural_delivery(gap):
    case = evidence()
    queued = fixture.clock(case["first_monitor"]["attempt"]["finished_at"]) + timedelta(
        microseconds=gap
    )
    case["final_monitor"]["attempt"]["queued_at"] = queued.isoformat()
    with pytest.raises(checks.ChecksRejected, match="DELIVERY_NOT_PROVEN"):
        checks.delivery(
            case["first_monitor"],
            case["final_monitor"],
            case["creation"],
            case["target_rows"],
            case["http_history"],
            case["http_timeline"],
            observed_at=moment(74),
        )
    with pytest.raises(checks.ChecksRejected, match="DELIVERY_NOT_PROVEN"):
        check(case)


def test_last_delivery_attempt_keeps_only_latest_real_evidence_and_static_reason():
    import current_api_monitor_acceptance as acceptance

    case, receipt = evidence(), {}
    assert (
        acceptance.delivery_attempt(
            receipt,
            case["first_monitor"],
            case["final_monitor"],
            case["creation"],
            case["target_rows"],
            case["http_history"],
            case["http_timeline"],
            observed_at=moment(74),
        )
        == case["proof"]
    )
    assert receipt["last_delivery_attempt"]["reason_code"] is None
    case["final_monitor"]["attempt"]["queued_at"] = moment(63).isoformat()
    assert (
        acceptance.delivery_attempt(
            receipt,
            case["first_monitor"],
            case["final_monitor"],
            case["creation"],
            case["target_rows"],
            case["http_history"],
            case["http_timeline"],
            observed_at=moment(75),
        )
        is None
    )
    assert set(receipt) == {"last_delivery_attempt"}
    attempt = receipt["last_delivery_attempt"]
    assert attempt["observed_at"] == moment(75).isoformat()
    assert attempt["monitor"] == case["final_monitor"]
    assert attempt["target_rows"] == case["target_rows"]
    assert attempt["http_history"] == case["http_history"]
    assert attempt["http_timeline"] == case["http_timeline"]
    assert attempt["reason_code"] == "CURRENT_API_MONITOR_DELIVERY_NOT_PROVEN"


@pytest.mark.parametrize("state", ["recorded", "source_unavailable", "delivery_pending"])
def test_committed_first_cycle_does_not_require_global_health(state):
    body = monitor(state=state)
    body["last_commit"]["delivery_outcome"] = "no_pending"
    if state == "delivery_pending":
        # First empty DB cannot claim pending, but real sampled/unavailable are both valid.
        with pytest.raises(checks.ChecksRejected):
            checks.first_cycle(body, api_started_at=moment())
    else:
        assert checks.first_cycle(body, api_started_at=moment())["state"] == state


@pytest.mark.parametrize(
    "path,value",
    [
        (("enabled",), False),
        (("scope",), "real"),
        (("state",), "busy"),
        (("attempt", "cycle"), 2),
        (("last_commit", "cycle"), 2),
        (("attempt", "queued_at"), moment(-1).isoformat()),
        (("last_commit", "delivery_outcome"), "pending"),
    ],
)
def test_invalid_first_cycle_never_becomes_confirmed(path, value):
    body = monitor()
    target = body
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    with pytest.raises(checks.ChecksRejected, match="FIRST_CYCLE_INVALID"):
        checks.first_cycle(body, api_started_at=moment())


@pytest.mark.parametrize(
    "path,value",
    [
        (("creation", "first_confirmed_at"), moment(4).isoformat()),
        (("creation", "first_confirmed_at"), moment(7).isoformat()),
        (("creation", "create_started_at"), moment(9).isoformat()),
        (("creation", "precommit_at"), moment(7).isoformat()),
        (("creation", "commit_confirmed_at"), moment(86400).isoformat()),
        (("proof", "cycle"), 3),
        (("proof", "cycle"), True),
        (("proof", "confirmed_at"), moment(71).isoformat()),
        (("proof", "http_observed_at"), moment(72).isoformat()),
        (("final_monitor", "observer_context"), "f" * 64),
        (("final_monitor", "attempt", "queued_at"), moment(63).isoformat()),
        (("target_rows", "receipt", "recorded_at"), moment(71).isoformat()),
        (("target_rows", "receipt", "source_fingerprint"), "0" * 64),
        (("shutdown", "monitor", "observer_context"), "f" * 64),
        (("shutdown", "stop_requested_at"), moment(73).isoformat()),
    ],
)
def test_stopped_replay_rejects_clock_cycle_incarnation_or_row_swap(path, value):
    case = evidence()
    target = case
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    with pytest.raises(checks.ChecksRejected):
        check(case)


@pytest.mark.parametrize("kind", ["missing", "oldcontract", "extra"])
def test_creation_contract_must_retain_actual_parent_confirmation(kind):
    case = evidence()
    if kind == "missing":
        del case["creation"]["first_confirmed_at"]
    elif kind == "oldcontract":
        case["creation"]["contract"] = "other/v1"
    else:
        case["creation"]["raw_secret"] = "private"
    with pytest.raises(checks.ChecksRejected):
        check(case)


@pytest.mark.parametrize("part", ["table", "trigger", "head", "component", "unknown_table"])
def test_current_schema_or_any_other_table_must_be_identical(part):
    case = evidence()
    if part == "table":
        case["after_catalog"]["logical"]["stable_0"] = {"count": 1, "sha256": "e" * 64}
    elif part == "trigger":
        case["after_catalog"]["protection_and_sequences"]["triggers"]["sha256"] = "e" * 64
    elif part == "head":
        case["after_catalog"]["protection_and_sequences"]["schema_revision"] = (
            "0038_comparison_source_events"
        )
    elif part == "component":
        case["after_catalog"]["logical"]["schema"]["components"]["new"] = "e" * 64
    else:
        case["after_catalog"]["logical"]["unknown"] = checks.rows_hash([])
    with pytest.raises(checks.ChecksRejected):
        check(case)


@pytest.mark.parametrize("kind", ["bool", "advance", "missing", "hash", "gap"])
def test_sequences_are_exact_allocations_not_max_delivery_watermarks(kind):
    case = evidence()
    seq = case["after"]["sequence_runtime"]
    if kind == "bool":
        seq[next(iter(seq))]["last_value"] = True
    elif kind == "advance":
        seq["fixed_sequence_0"]["last_value"] += 1
    elif kind == "missing":
        seq.pop("fixed_sequence_0")
    elif kind == "hash":
        case["after_catalog"]["logical"]["schema"]["components"]["sequences"] = "e" * 64
    else:
        seq["platform_task_source_events_id_seq"]["last_value"] = 2
    if kind != "hash":
        refresh(case)
    with pytest.raises(checks.ChecksRejected):
        check(case)


@pytest.mark.parametrize("table", list(checks.MODELS))
def test_raw_rows_cannot_be_replaced_behind_catalog_hashes(table):
    case = evidence()
    case["after"]["tables"][table].append(raw({"unknown": "PRIVATE"}))
    with pytest.raises(checks.ChecksRejected):
        check(case)


@pytest.mark.parametrize(
    "table",
    [
        "stock_daily_snapshots",
        "stock_daily_receipts",
        "fund_cash_source_snapshots",
        "fund_cash_source_receipts",
        "fund_cash_recovery_events",
        "platform_security_audit_events",
        "stock_cash_evidence_snapshots",
        "stock_cash_evidence_receipts",
        "stock_share_evidence_snapshots",
        "stock_share_evidence_receipts",
    ],
)
@pytest.mark.parametrize("both", [False, True])
def test_source_tables_are_empty_and_never_join_monitor_write_allowlist(table, both):
    case = evidence()
    case["after_catalog"]["logical"][table] = {"count": 1, "sha256": "1" * 64}
    if both:
        case["before_catalog"]["logical"][table] = deepcopy(case["after_catalog"]["logical"][table])
    with pytest.raises(checks.ChecksRejected, match="STABLE_CHANGED"):
        check(case)


@pytest.mark.parametrize("missing", [("stable_0",), ("stable_0", "stable_1")])
def test_current_catalog_requires_72_real_tables_without_counting_schema(missing):
    case = evidence()
    for key in ("before_catalog", "after_catalog"):
        logical = case[key]["logical"]
        assert len(logical.keys() - {"schema"}) == 72
        for table in ("stock_share_evidence_snapshots", "stock_share_evidence_receipts"):
            assert logical[table] == checks.rows_hash([])
        for table in missing:
            logical.pop(table)
    # One absent real table leaves 72 total keys only because schema is metadata.
    with pytest.raises(checks.ChecksRejected, match="SCHEMA_CHANGED"):
        check(case)


@pytest.mark.parametrize(
    "kind", ["metadata", "marker", "firstprefix", "sourcefamily", "runrequest", "typedbool"]
)
def test_rehashed_operational_tampering_is_still_rejected(kind):
    case = evidence()
    if kind == "metadata":
        case["after"]["stable_evidence"]["platform_metadata"][0] = raw({"key": "new", "value": "1"})
    elif kind == "marker":
        case["before"]["stable_evidence"]["platform_task_source_capture"][0] = raw(
            {
                "singleton": True,
                "contract": "platform-task-source/v1",
                "started_at": moment(9).isoformat(),
            }
        )
        case["after"]["stable_evidence"] = deepcopy(case["before"]["stable_evidence"])
        case["first_operations"]["stable_evidence"] = deepcopy(case["before"]["stable_evidence"])
    elif kind == "firstprefix":
        case["first_operations"]["tables"]["platform_incidents"] = [
            raw(case["target_rows"]["incident"])
        ]
        row = checks.decode(case["first_operations"]["tables"]["platform_incidents"][0])
        row["first_detected_at"] = moment(3).isoformat()
        case["first_operations"]["tables"]["platform_incidents"] = [raw(row)]
    else:
        table = "platform_task_source_events" if kind == "sourcefamily" else "research_runs"
        row = checks.decode(case["after"]["tables"][table][0])
        if kind == "sourcefamily":
            row["source_relation"] = "confirmation_runs"
        elif kind == "runrequest":
            row["source_id"] = "external"
        else:
            row["attempt"] = False
        case["after"]["tables"][table] = [raw(row)]
    refresh(case)
    with pytest.raises(checks.ChecksRejected):
        check(case)


@pytest.mark.parametrize("raw_value", ['{"x":1,"x":2}', '{"x":NaN}', "[]", "true"])
def test_raw_json_rejects_duplicates_nonfinite_and_nonobjects(raw_value):
    with pytest.raises(checks.ChecksRejected):
        checks.decode(raw_value)


def test_raw_budget_applies_to_independent_replay_too(monkeypatch):
    case = evidence()
    monkeypatch.setattr(checks, "MAX_TOTAL_BYTES", 10)
    with pytest.raises(checks.ChecksRejected, match="EVIDENCE_INVALID"):
        check(case)


def test_monitor_unavailable_sampler_history_is_precisely_explained():
    case = evidence()
    finding = next(
        item
        for item in checks._sampler_findings([], moment()).values()
        if item.binding.source_type == "monitor" and item.binding.source_scope == "real"
    )
    session = IncidentSession()
    # Target already consumed sequence1; normal other-scope sampler event gets sequence2.
    session.counter = 1
    incident_store.append_finding(session, finding, detected_at=moment(69), recorded_at=moment(69))
    case["after"]["tables"]["platform_incidents"].append(
        raw(fixture.columns(next(iter(session.bindings.values()))))
    )
    case["after"]["tables"]["platform_incident_events"].append(
        raw(fixture.columns(session.events[0]))
    )
    for rows in case["after"]["tables"].values():
        rows.sort()
    case["after"]["sequence_runtime"]["platform_incident_events_sequence_seq"]["last_value"] = 2
    refresh(case)
    assert check(case)["events"] == 2


def test_operational_reader_refuses_non_readonly_before_row_queries():
    session = SimpleNamespace(
        execute=lambda _: SimpleNamespace(one=lambda: ("off", "repeatable read")),
        no_autoflush=nullcontext(),
    )
    with pytest.raises(checks.ChecksRejected, match="READ_ONLY_REQUIRED"):
        checks.operational_snapshot(session)


def test_model_whitelist_is_exactly_five_with_two_immutable_evidence_tables():
    assert set(checks.MODELS) == {
        "research_runs",
        "platform_task_source_events",
        "platform_task_source_deliveries",
        "platform_incidents",
        "platform_incident_events",
    }
    assert checks.STABLE_EVIDENCE == ("platform_metadata", "platform_task_source_capture")
    assert "procrastinate_jobs" not in checks.MODELS and "simulation_facts" not in checks.MODELS
    assert checks.MODELS["platform_incidents"] is PlatformIncident
    assert checks.MODELS["platform_incident_events"] is PlatformIncidentEvent
