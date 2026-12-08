"""Pure raw-body/fingerprint and operational-delta guards; no live resources."""

import copy
import hashlib
import json

import local_active_drain_pg as support
import pytest


def state():
    tables = {f"table_{index}": [] for index in range(64)}
    tables.update(research_runs=[], platform_task_source_events=[])
    tables.update({key: [] for key in support.MONITOR_TABLES})
    fp = {
        table: hashlib.sha256(json.dumps(rows, ensure_ascii=False).encode()).hexdigest()
        for table, rows in tables.items()
    }
    sequences = [
        ("platform_incident_events_sequence_seq", [1, False]),
        ("platform_task_source_events_id_seq", [1, False]),
        *[(f"seq_{index}", [1, False]) for index in range(11)],
    ]
    fp.update(
        triggers=[["trigger"]],
        sequence_definition=[[name, 1, None] for name, _ in sequences],
        sequence_state=sequences,
    )
    return {"fingerprint": fp, "tables": tables}


def seal(snapshot, table, rows):
    snapshot["tables"][table] = sorted(json.dumps(row) for row in rows)
    snapshot["fingerprint"][table] = hashlib.sha256(
        json.dumps(snapshot["tables"][table], ensure_ascii=False).encode()
    ).hexdigest()


def test_original_rows_are_bound_to_every_table_fingerprint():
    support.bind_tables(state())


@pytest.mark.parametrize("kind", ["body", "hash", "missing_table", "extra_table", "order"])
def test_substituted_or_incomplete_raw_rows_reject(kind):
    changed = state()
    if kind == "body":
        changed["tables"]["table_0"] = ['{"changed":true}']
    elif kind == "hash":
        changed["fingerprint"]["table_0"] = "0" * 64
    elif kind == "missing_table":
        changed["tables"].pop("table_0")
    elif kind == "extra_table":
        changed["tables"]["other"] = []
    else:
        seal(changed, "table_0", [{"id": 1}, {"id": 2}])
        changed["tables"]["table_0"].reverse()
    with pytest.raises(AssertionError):
        support.bind_tables(changed)


def delivered():
    result = state()
    seal(result, "platform_incident_events", [{"sequence": 1}])
    result["fingerprint"]["sequence_state"][0] = (
        "platform_incident_events_sequence_seq",
        [1, True],
    )
    return result


def test_only_declared_operational_append_is_admitted():
    support.monitor_boundaries(state(), delivered())


def test_normal_first_publication_can_have_no_fault_events_or_sequence_advance():
    support.monitor_boundaries(state(), state())


@pytest.mark.parametrize(
    "kind",
    [
        "business",
        "protection",
        "extra_sequence",
        "sequence_jump",
        "sequence_definition",
        "rewrite_event",
    ],
)
def test_hidden_write_or_rewritten_prefix_rejects(kind):
    before, after = state(), delivered()
    if kind == "business":
        seal(after, "table_0", [{"id": 1}])
    elif kind == "protection":
        after["fingerprint"]["triggers"] = []
    elif kind == "extra_sequence":
        after["fingerprint"]["sequence_state"][1][1][0] = 2
    elif kind == "sequence_jump":
        after["fingerprint"]["sequence_state"][0][1][0] = 2
    elif kind == "sequence_definition":
        after["fingerprint"]["sequence_definition"][1][1] = 2
    else:
        before = copy.deepcopy(delivered())
        seal(after, "platform_incident_events", [{"sequence": 1, "changed": True}])
    with pytest.raises(AssertionError):
        support.monitor_boundaries(before, after)


def test_source_creation_changes_only_the_normal_run_and_journal():
    before, after = state(), state()
    seal(after, "research_runs", [{"id": "original"}])
    seal(after, "platform_task_source_events", [{"id": 1}])
    after["fingerprint"]["sequence_state"][1] = ("platform_task_source_events_id_seq", [1, True])
    support.source_creation_boundaries(before, after)
    seal(after, "table_0", [{"hidden": True}])
    with pytest.raises(AssertionError):
        support.source_creation_boundaries(before, after)


def response():
    return {
        "url": "http://127.0.0.1:8052/api/v1/runtime",
        "method": "GET",
        "status": 200,
        "started_at": "2026-10-24T00:00:00Z",
        "finished_at": "2026-10-24T00:00:00Z",
        "headers": [["Content-Type", "application/json"], ["Cache-Control", "no-store"]],
        "body": {"file": "body.bin", "bytes": 1, "sha256": "not-used-by-this-unit"},
    }


def test_http_metadata_binds_the_original_endpoint_and_runtime_body():
    value = {"original": True}
    assert (
        support.validate_http(response(), support.control.encode(value), {"runtime": value})
        == value
    )


@pytest.mark.parametrize(
    ("field", "changed"),
    [
        ("url", "http://127.0.0.1:8053/api/v1/runtime"),
        ("method", "POST"),
        ("status", 503),
        ("headers", [["Content-Type", "text/html"], ["Cache-Control", "no-store"]]),
        ("headers", [["Content-Type", "application/json"], ["content-type", "application/json"]]),
        ("headers", [["Content-Type", "application/json"], ["Cache-Control", "private"]]),
    ],
)
def test_foreign_http_scope_or_response_semantics_reject(field, changed):
    original = response()
    original[field] = changed
    with pytest.raises(AssertionError):
        support.validate_http(original, b'{"original":true}', {"runtime": {"original": True}})


def test_another_runtime_body_cannot_replace_original_api_identity():
    with pytest.raises(AssertionError):
        support.validate_http(response(), b'{"original":false}', {"runtime": {"original": True}})


def test_cross_clock_quantization_is_fixed_and_does_not_reorder_same_domain_clocks():
    support.cross_clock_after("2026-10-24T00:00:00.031250Z", "2026-10-24T00:00:00Z")
    with pytest.raises(AssertionError):
        support.cross_clock_after("2026-10-24T00:00:00.031251Z", "2026-10-24T00:00:00Z")


def test_clock_allowance_requires_the_observed_runtime_implementation(monkeypatch):
    from types import SimpleNamespace

    def actual(name):
        item = support.EXPECTED_CLOCKS[name]
        return SimpleNamespace(
            implementation=item["implementation"],
            resolution=item["resolution_nanoseconds"] / 1_000_000_000,
        )

    monkeypatch.setattr(support.time, "get_clock_info", actual)
    assert support.clock_observation() == support.EXPECTED_CLOCKS
    monkeypatch.setattr(
        support.time,
        "get_clock_info",
        lambda _name: SimpleNamespace(implementation="unknown", resolution=1),
    )
    with pytest.raises(AssertionError):
        support.clock_observation()
