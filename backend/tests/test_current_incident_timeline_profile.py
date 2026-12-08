"""No sockets, PostgreSQL, subprocesses or sleeps: pure profiling boundaries."""

import json

import current_incident_timeline_profile as profile
import pytest


@pytest.fixture
def corpus():
    return profile.prepare_corpus(3)


@pytest.mark.parametrize("value", [True, False, 0, -1, 1002, 3.0, "3", None])
def test_preparation_rejects_unbounded_or_noninteger_inputs(value):
    with pytest.raises(ValueError, match="PROFILE_BOUND_INVALID"):
        profile.prepare_corpus(value)


def test_preparation_calls_real_writer_and_contains_scan_facts_only(monkeypatch):
    calls = []
    original = profile.store.append_finding

    def observed(session, finding, **kwargs):
        calls.append(finding)
        return original(session, finding, **kwargs)

    monkeypatch.setattr(profile.store, "append_finding", observed)
    result = profile.prepare_corpus(5)
    assert len(calls) == len(result.session.events) == 5
    assert [row.state for row in result.session.events] == [
        "open",
        "recovered",
        "open",
        "recovered",
        "open",
    ]
    assert len(result.session.bindings) == 1
    assert result.session.database == profile.DATABASE
    for row in calls:
        assert row.binding.source_scope == "shared"
        assert row.binding.instrument_id is None
        assert row.snapshot.task is None and row.snapshot.monitor is None
        assert row.snapshot.scan is not None
    assert result.session.calls == []


def test_public_page_is_complete_pipeline_and_fixture_scoped(corpus, monkeypatch):
    operations = []
    original_read, original_build = profile.store.read_timeline, profile.build_page

    def read(*args, **kwargs):
        operations.append(("read", kwargs["scope"], kwargs["watermark"]))
        return original_read(*args, **kwargs)

    def build(entries, **kwargs):
        operations.append(("build", len(entries), kwargs["limit"]))
        return original_build(entries, **kwargs)

    monkeypatch.setattr(profile.store, "read_timeline", read)
    monkeypatch.setattr(profile, "build_page", build)
    page = profile.read_page(corpus)
    assert operations == [("read", "fixture", 3), ("build", 3, 20)]
    assert page.total_events == 3 and page.watermark == 3
    assert len(page.items) == 3 and page.next_cursor is None


def test_saved_input_is_detached_and_replays_exact_output(corpus, monkeypatch):
    payload = profile.input_payload(corpus)
    expected = profile.digest(payload)
    output = profile.read_page(corpus)

    def writer_forbidden(*_args, **_kwargs):
        raise AssertionError("saved input must not be regenerated")

    monkeypatch.setattr(profile, "prepare_corpus", writer_forbidden)
    monkeypatch.setattr(profile.store, "append_finding", writer_forbidden)
    restored = profile.load_input(payload, expected_sha256=expected)
    assert profile.read_page(restored) == output
    assert profile.input_payload(restored) == payload
    payload["events"][0]["snapshot"]["scan"]["item"]["state"] = "invalid"
    assert corpus.session.events[0].snapshot["scan"]["item"]["state"] == "failed"


def test_input_hash_is_checked_before_replay(corpus):
    with pytest.raises(ValueError, match="PROFILE_INPUT_HASH_OR_SHAPE"):
        profile.load_input(profile.input_payload(corpus), expected_sha256="0" * 64)


@pytest.mark.parametrize("change", ["column", "identity", "clock", "old_hash", "ordinal"])
def test_replay_refuses_bad_frozen_input(corpus, change):
    payload = profile.input_payload(corpus)
    if change == "column":
        payload["events"][0]["extra"] = "invalid"
    elif change == "identity":
        payload["database"] = "laicai_daily"
    elif change == "clock":
        payload["checked_at"] = "2026-10-16T09:00:03+08:00"
    elif change == "old_hash":
        payload["events"][0]["id"] = "0" * 64
    else:
        payload["events"][0]["ordinal"] = 2
    with pytest.raises((ValueError, profile.store.IncidentError)):
        profile.load_input(payload, expected_sha256=profile.digest(payload))


def test_measure_preserves_all_samples_and_separates_instrumentation(corpus, monkeypatch):
    stages = []
    original_read = profile.read_page
    wall = iter([100, 130, 200, 220, 300, 350])
    cpu = iter([10, 30, 40, 55, 60, 90])
    monkeypatch.setattr(profile.time, "perf_counter_ns", lambda: next(wall))
    monkeypatch.setattr(profile.time, "process_time_ns", lambda: next(cpu))

    def read(value, **kwargs):
        stages.append("read")
        return original_read(value, **kwargs)

    def profiling(value, expected, **kwargs):
        stages.append("profile")
        assert value is corpus and len(expected) == 64
        assert kwargs == {"pipeline": "complete"}
        return {"functions": []}

    def memory(value, expected, **kwargs):
        stages.append("memory")
        assert value is corpus and len(expected) == 64
        assert kwargs == {"pipeline": "complete"}
        return {"peak_bytes": 10}

    monkeypatch.setattr(profile, "read_page", read)
    monkeypatch.setattr(profile, "profile_once", profiling)
    monkeypatch.setattr(profile, "memory_once", memory)
    result = profile.measure(corpus, samples=3, warmups=1)
    assert stages == ["read"] * 5 + ["profile", "memory"]
    assert result["samples"] == [
        {"sample": 1, "wall_ns": 30, "cpu_ns": 20},
        {"sample": 2, "wall_ns": 20, "cpu_ns": 15},
        {"sample": 3, "wall_ns": 50, "cpu_ns": 30},
    ]
    assert result["wall_median_ns"] == 30
    assert result["wall_p95_nearest_rank_ns"] == 50
    assert corpus.session.calls == []


@pytest.mark.parametrize(
    "field,value",
    [
        ("samples", 0),
        ("samples", True),
        ("samples", 102),
        ("warmups", -1),
        ("warmups", True),
        ("warmups", 21),
    ],
)
def test_measure_bounds_before_any_read(corpus, monkeypatch, field, value):
    monkeypatch.setattr(profile, "read_page", lambda *_: pytest.fail("unexpected read"))
    with pytest.raises(ValueError, match="PROFILE_BOUND_INVALID"):
        profile.measure(corpus, **{field: value})


def test_profile_collects_full_function_statistics_separately(corpus):
    expected = profile.digest(profile.read_page(corpus).model_dump(mode="json"))
    result = profile.profile_once(corpus, expected)
    assert result["total_calls"] > 0 and result["total_seconds"] > 0
    names = {row["function"] for row in result["functions"]}
    assert {"read_page", "read_timeline", "build_page", "_validate_stream"} <= names
    assert all(row["calls"] >= row["primitive_calls"] >= 1 for row in result["functions"])
    assert corpus.session.calls == []


def test_memory_run_does_not_take_ordinary_timing_samples(corpus, monkeypatch):
    expected = profile.digest(profile.read_page(corpus).model_dump(mode="json"))
    monkeypatch.setattr(profile.time, "perf_counter_ns", lambda: pytest.fail("wall timer"))
    monkeypatch.setattr(profile.time, "process_time_ns", lambda: pytest.fail("CPU timer"))
    result = profile.memory_once(corpus, expected)
    assert result["peak_bytes"] >= result["current_bytes"] > 0
    assert not profile.tracemalloc.is_tracing()


def test_memory_failure_restores_its_own_tracing(monkeypatch, corpus):
    error = KeyboardInterrupt("original")

    def fail(*_args, **_kwargs):
        raise error

    monkeypatch.setattr(profile, "read_page", fail)
    with pytest.raises(KeyboardInterrupt) as raised:
        profile.memory_once(corpus, "0" * 64)
    assert raised.value is error and not profile.tracemalloc.is_tracing()


def test_memory_never_stops_callers_existing_trace(corpus):
    profile.tracemalloc.start()
    try:
        with pytest.raises(ValueError, match="PROFILE_TRACING_ALREADY_ACTIVE"):
            profile.memory_once(corpus, "0" * 64)
        assert profile.tracemalloc.is_tracing()
    finally:
        profile.tracemalloc.stop()


def test_source_manifest_contains_pipeline_fixtures_and_helper():
    paths = profile.source_hashes()
    for path in (
        "backend/src/laicai/platform/incident_store.py",
        "backend/src/laicai/platform/incident_schemas.py",
        "backend/src/laicai/platform/incident_timeline_pages.py",
        "backend/tests/test_incident_timeline_store.py",
        "backend/tests/test_incident_store.py",
        "backend/tests/current_incident_timeline_profile.py",
    ):
        assert len(paths[path]) == 64


def _small_run(monkeypatch, *, changed=False):
    calls = []
    monkeypatch.setattr(
        profile,
        "source_hashes",
        lambda: {"test.py": "b" * 64} if changed and calls else {"test.py": "a" * 64},
    )
    original = profile.measure

    def measure(corpus, **kwargs):
        calls.append(len(corpus.session.events))
        # Keep artifact tests quick; full measurement has independent tests above.
        monkeypatch.setattr(profile, "profile_once", lambda *_, **_kwargs: {"functions": []})
        monkeypatch.setattr(profile, "memory_once", lambda *_, **_kwargs: {"peak_bytes": 1})
        return original(corpus, **kwargs)

    monkeypatch.setattr(profile, "measure", measure)
    return calls


def test_run_preserves_exclusive_originals_and_all_hashes(tmp_path, monkeypatch):
    calls = _small_run(monkeypatch)
    destination = tmp_path / "new"
    receipt = profile.run(destination, counts=(3,), samples=1, warmups=0)
    assert calls == [3]
    assert receipt["status"] == "passed" and receipt["source_endpoints_match"]
    assert receipt["baseline_sha256"] == profile.digest(receipt["baseline_identity"])
    assert json.loads((destination / "receipt.json").read_text()) == receipt
    for item in receipt["artifacts"]:
        raw = (destination / item["file"]).read_bytes()
        assert len(raw) == item["bytes"]
        assert profile.hashlib.sha256(raw).hexdigest() == item["sha256"]
    originals = {path.name: path.read_bytes() for path in destination.iterdir()}
    with pytest.raises(FileExistsError):
        profile.run(destination, counts=(3,), samples=1, warmups=0)
    assert originals == {path.name: path.read_bytes() for path in destination.iterdir()}


def test_source_change_is_retained_but_not_reported_passed(tmp_path, monkeypatch):
    _small_run(monkeypatch, changed=True)
    destination = tmp_path / "changed"
    with pytest.raises(ValueError, match="PROFILE_SOURCE_CHANGED"):
        profile.run(destination, counts=(3,), samples=1, warmups=0)
    receipt = json.loads((destination / "receipt.json").read_text())
    assert receipt["status"] == "source_changed" and not receipt["source_endpoints_match"]


def test_reused_inputs_do_not_reappend_or_regenerate(tmp_path, monkeypatch, corpus):
    _small_run(monkeypatch)
    payload = profile.input_payload(corpus)
    monkeypatch.setattr(profile, "prepare_corpus", lambda *_: pytest.fail("regeneration"))
    receipt = profile.run(
        tmp_path / "reused",
        counts=(3,),
        samples=1,
        warmups=0,
        inputs={3: {"payload": payload, "sha256": profile.digest(payload)}},
    )
    result = json.loads((tmp_path / "reused" / "result-3.json").read_text())
    assert result["preparation"] == "sealed-input-reload"
    assert receipt["results"][0]["input_sha256"] == profile.digest(payload)


@pytest.mark.parametrize("counts", [(), (3, 3), (True,), (0,)])
def test_invalid_run_has_no_filesystem_side_effect(tmp_path, counts):
    destination = tmp_path / "invalid"
    with pytest.raises(ValueError):
        profile.run(destination, counts=counts)
    assert not destination.exists()


def test_json_evidence_forbids_nonfinite_and_overwrite(tmp_path):
    path = tmp_path / "proof.json"
    with pytest.raises(ValueError):
        profile._save(path, {"value": float("nan")})
    assert not path.exists()
    profile._save(path, {"value": 1})
    with pytest.raises(FileExistsError):
        profile._save(path, {"value": 2})
    assert json.loads(path.read_text()) == {"value": 1}


def test_default_main_and_help_never_execute(monkeypatch):
    monkeypatch.setattr(profile, "run", lambda *_args, **_kwargs: pytest.fail("default resource"))
    with pytest.raises(SystemExit) as raised:
        profile.main([])
    assert raised.value.code == 2
    with pytest.raises(SystemExit) as raised:
        profile.main(["--help"])
    assert raised.value.code == 0


def test_cli_explicitly_delegates_bounded_values(tmp_path, monkeypatch, capsys):
    calls = []

    def run(output, **kwargs):
        calls.append((output, kwargs))
        return {
            "status": "passed",
            "baseline_sha256": "a" * 64,
            "source_endpoints_match": True,
            "results": [],
        }

    monkeypatch.setattr(profile, "run", run)
    output = tmp_path / "not-created"
    assert (
        profile.main(["--run", str(output), "--counts", "3", "--samples", "1", "--warmups", "0"])
        == 0
    )
    assert calls == [(output, {"counts": [3], "samples": 1, "warmups": 0, "pipeline": "complete"})]
    assert json.loads(capsys.readouterr().out)["status"] == "passed"
    assert not output.exists()


def test_explicit_window_uses_production_page_entry_only(corpus, monkeypatch):
    original = profile.store.read_timeline_page
    calls = []

    def page(session, **kwargs):
        calls.append((session, kwargs))
        return original(session, **kwargs)

    monkeypatch.setattr(profile.store, "read_timeline_page", page)
    monkeypatch.setattr(
        profile.store, "read_timeline", lambda *_args, **_kwargs: pytest.fail("complete read")
    )
    monkeypatch.setattr(
        profile, "build_page", lambda *_args, **_kwargs: pytest.fail("complete page builder")
    )
    result = profile.read_page(corpus, pipeline="window")
    assert result.total_events == 3
    assert calls == [
        (
            corpus.session,
            {
                "scope": "fixture",
                "incident_id": corpus.head.incident_id,
                "watermark": 3,
                "expected_event_id": corpus.head.id,
                "limit": 20,
                "now": corpus.checked_at,
                "database": profile.DATABASE_FINGERPRINT,
                "cursor": None,
            },
        )
    ]


@pytest.mark.parametrize("total", [3, 33])
def test_complete_and_window_preserve_exact_input_and_dto_bytes(total):
    corpus = profile.prepare_corpus(total)
    before = profile.digest(profile.input_payload(corpus))
    complete = profile.canonical(profile.read_page(corpus).model_dump(mode="json"))
    window = profile.canonical(profile.read_page(corpus, pipeline="window").model_dump(mode="json"))
    assert window.encode("utf-8") == complete.encode("utf-8")
    assert profile.digest(profile.input_payload(corpus)) == before


def test_window_timing_profile_and_memory_all_call_selected_entry(corpus, monkeypatch):
    original_window = profile.store.read_timeline_page
    stage = "ordinary"
    calls = []

    def window(*args, **kwargs):
        calls.append(stage)
        return original_window(*args, **kwargs)

    original_profile, original_memory = profile.profile_once, profile.memory_once

    def profiling(*args, **kwargs):
        nonlocal stage
        stage = "profile"
        return original_profile(*args, **kwargs)

    def memory(*args, **kwargs):
        nonlocal stage
        stage = "memory"
        return original_memory(*args, **kwargs)

    wall = iter([100, 130, 200, 240])
    cpu = iter([10, 30, 40, 65])
    monkeypatch.setattr(profile.time, "perf_counter_ns", lambda: next(wall))
    monkeypatch.setattr(profile.time, "process_time_ns", lambda: next(cpu))
    monkeypatch.setattr(profile.store, "read_timeline_page", window)
    monkeypatch.setattr(
        profile.store, "read_timeline", lambda *_args, **_kwargs: pytest.fail("complete fallback")
    )
    monkeypatch.setattr(profile, "profile_once", profiling)
    monkeypatch.setattr(profile, "memory_once", memory)
    result = profile.measure(corpus, samples=2, warmups=1, pipeline="window")
    assert result["pipeline"] == "window"
    assert result["samples"] == [
        {"sample": 1, "wall_ns": 30, "cpu_ns": 20},
        {"sample": 2, "wall_ns": 40, "cpu_ns": 25},
    ]
    assert calls == ["ordinary"] * 4 + ["profile", "memory"]
    assert "read_timeline_page" in {row["function"] for row in result["profile"]["functions"]}
    assert result["memory"]["peak_bytes"] > 0


@pytest.mark.parametrize("pipeline", [None, True, "", "Window", "unknown", 1])
def test_invalid_pipeline_never_reads_or_creates_artifacts(corpus, tmp_path, monkeypatch, pipeline):
    monkeypatch.setattr(
        profile.store, "read_timeline", lambda *_args, **_kwargs: pytest.fail("unexpected read")
    )
    monkeypatch.setattr(
        profile.store,
        "read_timeline_page",
        lambda *_args, **_kwargs: pytest.fail("unexpected read"),
    )
    destination = tmp_path / "invalid"
    for call in (
        lambda: profile.read_page(corpus, pipeline=pipeline),
        lambda: profile.measure(corpus, pipeline=pipeline),
        lambda: profile.profile_once(corpus, "0" * 64, pipeline=pipeline),
        lambda: profile.memory_once(corpus, "0" * 64, pipeline=pipeline),
        lambda: profile.run(destination, counts=(3,), pipeline=pipeline),
    ):
        with pytest.raises(ValueError, match="PROFILE_PIPELINE_INVALID"):
            call()
    assert not destination.exists()


def test_pipeline_selection_is_sealed_and_changes_baseline_identity(tmp_path, monkeypatch, corpus):
    _small_run(monkeypatch)
    payload = profile.input_payload(corpus)
    inputs = {3: {"payload": payload, "sha256": profile.digest(payload)}}
    first = profile.run(
        tmp_path / "complete",
        counts=(3,),
        samples=1,
        warmups=0,
        inputs=inputs,
    )
    second = profile.run(
        tmp_path / "window",
        counts=(3,),
        samples=1,
        warmups=0,
        inputs=inputs,
        pipeline="window",
    )
    assert first["pipeline"] == first["baseline_identity"]["pipeline"] == "complete"
    assert second["pipeline"] == second["baseline_identity"]["pipeline"] == "window"
    assert first["baseline_sha256"] != second["baseline_sha256"]
    assert first["results"][0]["input_sha256"] == second["results"][0]["input_sha256"]
    assert first["results"][0]["output_sha256"] == second["results"][0]["output_sha256"]


def test_cli_window_is_explicit_and_never_inferred(tmp_path, monkeypatch, capsys):
    calls = []

    def run(output, **kwargs):
        calls.append(kwargs)
        return {
            "status": "passed",
            "baseline_sha256": "a" * 64,
            "source_endpoints_match": True,
            "results": [],
        }

    monkeypatch.setattr(profile, "run", run)
    assert profile.main(["--run", str(tmp_path / "new"), "--pipeline", "window"]) == 0
    assert calls == [{"counts": [33, 101, 201], "samples": 7, "warmups": 2, "pipeline": "window"}]
    assert json.loads(capsys.readouterr().out)["status"] == "passed"
