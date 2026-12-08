"""Closed TEST revision evidence only; no source, process, Task or SQL IO."""

from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace

import pytest
from test_monitor_deployment import fresh as original_fresh
from test_monitor_runtime import replace_json
from test_monitor_static_deployment import (  # noqa: F401
    case,
    complete,
    original_bytes,
    running,
    runtime_case,
)

from laicai.market import monitor_deployment as deployment
from laicai.market import monitor_opportunities_deployment as opportunities
from laicai.market import monitor_runtime as profile
from laicai.market import monitor_static_deployment as static
from laicai.market import monitor_supervisor as supervisor
from laicai.platform import local_control as control

REJECTED = (profile.RuntimeRejected, control.ControlError, ValueError, KeyError, OSError)


@pytest.fixture
def fresh(case, monkeypatch):  # noqa: F811
    result = original_fresh.__wrapped__(case, monkeypatch)
    result.relay.config.update(contract=profile.RELAY_CONFIG_V2, provider="tencent")
    result.base["relay"] = deepcopy(result.relay.config)
    replace_json(case.root / "profile.json", result.base)
    return result


@pytest.fixture
def ready(running, monkeypatch):  # noqa: F811
    from laicai.market import opportunities_runtime

    r = running
    r.opportunities_root = r.case.root.parent / "TEST-opportunities"
    r.opportunities_root.mkdir()
    r.opportunities = {"root": str(r.opportunities_root), "config_sha256": "f" * 64}
    r.config_reads = []
    monkeypatch.setattr(
        opportunities_runtime,
        "load_configuration",
        lambda *args: r.config_reads.append(args) or {"TEST": "admitted configuration"},
    )
    r.new_static.mkdir()
    (r.new_static / "assets").mkdir()
    (r.new_static / "index.html").write_text("TEST opportunity normal UI")
    (r.new_static / "assets/app.js").write_text("// TEST opportunity assets")
    r.new_relay = deepcopy(r.relay.config)
    r.new_relay.update(
        contract=opportunities.RELAY, symbols=opportunities.ANCHOR_SYMBOLS + ["1.600000"]
    )
    return r


def capture(r):
    return opportunities.capture_predecessor(
        r.case.root, r.previous.deployment_id, r.previous.deployment_seal
    )


def prepare(r, review):
    return opportunities.prepare_opportunities(
        r.case.root,
        r.previous.deployment_id,
        r.previous.deployment_seal,
        r.new_relay,
        r.new_static,
        r.opportunities,
        review_id=review["review_id"],
        review_seal=review["review_sha256"],
    )


def test_same_store_revision_requires_original_normal_stop_and_keeps_evidence(ready, monkeypatch):
    r = ready
    before = original_bytes(r.case)
    review = capture(r)
    with pytest.raises(REJECTED):
        prepare(r, review)
    complete(r, monkeypatch)
    binding = prepare(r, review)
    assert original_bytes(r.case) == before
    assert binding.deployment_document["contract"] == opportunities.CONTRACT
    assert binding.deployment_document["kind"] == "stock-opportunities"
    assert binding.effective_document["opportunities"] == r.opportunities
    assert binding.effective_document["relay"] == r.new_relay
    assert binding.bootstrap == r.previous.bootstrap
    assert r.config_reads and all(
        args == (r.opportunities_root, "f" * 64) for args in r.config_reads
    )
    assert supervisor.desired(binding) == "stopped"
    assert supervisor.legacy_source_admission(binding) is None
    monkeypatch.setattr(profile, "inspect_database", lambda *_: pytest.fail("activation SQL"))
    monkeypatch.setattr(profile, "load_secret", lambda *_: pytest.fail("activation secret"))
    result = deployment.activation_admission(binding)
    assert result["task_activation_performed"] is False
    assert result["original"]["run_id"] == r.directory.name


def test_historical_revision_does_not_reopen_mutable_opportunity_store(ready, monkeypatch):
    from laicai.market import opportunities_runtime

    r = ready
    review = capture(r)
    complete(r, monkeypatch)
    binding = prepare(r, review)
    monkeypatch.setattr(
        opportunities_runtime, "load_configuration", lambda *_: pytest.fail("historical SQLite")
    )
    assert deployment.load(binding.root, binding.deployment_id, current=False) == binding
    with pytest.raises(BaseException, match="historical SQLite"):
        deployment.load(binding.root, binding.deployment_id)


@pytest.mark.parametrize(
    "field", ["port", "provider", "outbound_proxy", "python", "environment_manifest_sha256"]
)
def test_revision_cannot_change_source_authority(ready, field):
    value = deepcopy(ready.new_relay)
    value[field] = {
        "port": 18063,
        "provider": "efinance",
        "outbound_proxy": "http://127.0.0.1:8080",
        "python": str(ready.case.root / "other/python.exe"),
        "environment_manifest_sha256": "0" * 64,
    }[field]
    with pytest.raises(REJECTED):
        opportunities._relay(ready.previous, value, current=False)


@pytest.mark.parametrize(
    "symbols",
    [
        [],
        ["1.510300", "1.600519"],
        ["1.600519", "1.510300", "1.510500"],
        ["1.600519", "1.510300", "1.600519"],
        ["1.600519", "1.510300"] + [f"1.60000{i}" for i in range(6)],
    ],
)
def test_expansion_is_bounded_and_keeps_original_prefix(ready, symbols):
    value = deepcopy(ready.new_relay)
    value["symbols"] = symbols
    with pytest.raises(REJECTED):
        opportunities._relay(ready.previous, value, current=False)


def test_dynamic_selection_is_bound_to_exact_runtime_configuration(ready, monkeypatch):
    r = ready
    r.new_relay.update(
        contract=opportunities.DYNAMIC_RELAY,
        symbols=opportunities.ANCHOR_SYMBOLS,
        candidate_selection=deepcopy(r.opportunities),
    )
    review = capture(r)
    complete(r, monkeypatch)
    binding = prepare(r, review)
    assert binding.effective_document["relay"]["symbols"] == opportunities.ANCHOR_SYMBOLS
    value = deepcopy(binding.deployment_document["approved"])
    value["relay"]["candidate_selection"]["config_sha256"] = "0" * 64
    with pytest.raises(REJECTED):
        opportunities._selection_binding(value)


@pytest.mark.parametrize(
    "change",
    [
        "source",
        "schema",
        "db",
        "python",
        "pg",
        "root",
        "config",
        "unknown",
        "review",
        "predecessor",
    ],
)
def test_revision_replay_rejects_unapproved_or_malformed_identity(ready, monkeypatch, change):
    r = ready
    review = capture(r)
    complete(r, monkeypatch)
    binding = prepare(r, review)
    path = binding.root / "deployments" / binding.deployment_id / "deployment.json"
    value = control._read(path)[0]
    if change == "source":
        value["approved"]["source_sha256"] = "bad"
    elif change == "schema":
        value["approved"]["schema_revision"] = "0051_intraday_monitor"
    elif change == "db":
        value["database_identity"]["oid"] += 1
    elif change == "python":
        value["approved"]["python"] = str(r.case.root / "unknown.exe")
    elif change == "pg":
        value["approved"]["pg_files"]["postgres.exe"] = "0" * 64
    elif change == "root":
        value["approved"]["opportunities"]["root"] = "relative"
    elif change == "config":
        value["approved"]["opportunities"]["config_sha256"] = "unknown"
    elif change == "unknown":
        value["approved"]["unexpected"] = True
    elif change == "review":
        value["admission"]["review"]["review_sha256"] = "0" * 64
    else:
        value["predecessor"]["deployment_id"] = binding.deployment_id
    replace_json(path, value)
    with pytest.raises(REJECTED):
        deployment.load(binding.root, binding.deployment_id, current=False)


def journal_case(tmp_path):
    root = tmp_path / ("c" * 32)
    directory = root / "source-cadence"
    directory.mkdir(parents=True)
    unsigned = {
        "contract": "monitor-source-cadence-binding/v1",
        "profile_root": str(root),
        "provider": "tencent",
        "symbols": opportunities.ANCHOR_SYMBOLS,
    }
    key = deployment.digest(control.encode(unsigned))
    (directory / "binding.json").write_bytes(control.encode(unsigned | {"source_key": key}))
    binding = SimpleNamespace(
        root=root,
        deployment_document={"contract": opportunities.CONTRACT},
        effective_document={"relay": {"symbols": opportunities.ANCHOR_SYMBOLS}},
    )
    return binding, directory, key


def write_journal(directory, key, records):
    raw, tail, offset = b"", None, 0
    at = control.clock("2026-12-08T00:00:00Z")
    for index, extra in enumerate(records):
        record = {
            "contract": "monitor-source-cadence-record/v1",
            "source_key": key,
            "sequence": index,
            "previous_sha256": tail,
            "epoch": "1" * 32,
            "recorded_at": (at + timedelta(seconds=index * 300)).isoformat(),
            "monotonic_ns": str(index * 300_000_000_000),
            **extra,
        }
        body = control.encode(record)
        offset = len(raw)
        raw += body + b"\n"
        tail = deployment.digest(body)
    (directory / "journal.jsonl").write_bytes(raw)
    replace_json(
        directory / "head.json",
        {
            "contract": "monitor-source-cadence-head/v1",
            "source_key": key,
            "sequence": len(records) - 1,
            "record_sha256": tail,
            "journal_bytes": len(raw),
            "tail_offset": offset,
        },
    )
    return raw


def activation(symbols=None):
    return {
        "contract": "monitor-source-cadence-record/v2",
        "kind": "activation",
        "not_before": "2026-12-08T00:05:00Z",
        "requested_symbols": opportunities.ANCHOR_SYMBOLS if symbols is None else symbols,
    }


def test_cadence_keeps_legacy_anchor_and_captured_prefix_across_dynamic_attempts(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(control, "_private", lambda path: path)
    binding, directory, key = journal_case(tmp_path)
    old = {"kind": "activation", "epoch": "0" * 32, "not_before": "2026-12-08T00:05:00Z"}
    dynamic = {
        "contract": "monitor-source-cadence-record/v2",
        "kind": "attempt",
        "attempt_id": "2" * 32,
        "not_before": "2026-12-08T00:15:00Z",
        "requested_symbols": opportunities.ANCHOR_SYMBOLS + ["1.600000"],
    }
    prefix = write_journal(directory, key, [old, activation(), dynamic])
    expected = static._cadence(binding)
    write_journal(
        directory,
        key,
        [
            old,
            activation(),
            dynamic,
            {
                "kind": "restriction",
                "attempt_id": "2" * 32,
                "restriction": "denied",
                "http_status": 403,
                "not_before": None,
            },
        ],
    )
    assert static._cadence(binding, expected) == expected
    assert (directory / "journal.jsonl").read_bytes().startswith(prefix)
    assert b'"restriction":"denied"' in (directory / "journal.jsonl").read_bytes()


@pytest.mark.parametrize(
    "change", ["chain", "head", "selection", "pending", "binding", "torn", "foreign_epoch"]
)
def test_cadence_unknown_or_changed_metadata_fails_closed(tmp_path, monkeypatch, change):
    monkeypatch.setattr(control, "_private", lambda path: path)
    binding, directory, key = journal_case(tmp_path)
    write_journal(directory, key, [activation()])
    if change == "chain":
        raw = (
            (directory / "journal.jsonl")
            .read_bytes()
            .replace(b'"previous_sha256":null', b'"previous_sha256":"x"')
        )
        (directory / "journal.jsonl").write_bytes(raw)
    elif change == "head":
        replace_json(directory / "head.json", {})
    elif change == "selection":
        binding.effective_document["relay"]["symbols"] = opportunities.ANCHOR_SYMBOLS + ["1.600000"]
    elif change == "pending":
        (directory / "record.pending").write_bytes(b"TEST unknown append")
    elif change == "binding":
        replace_json(directory / "binding.json", {})
    elif change == "foreign_epoch":
        write_journal(
            directory,
            key,
            [
                activation(),
                {
                    "kind": "attempt",
                    "epoch": "9" * 32,
                    "attempt_id": "2" * 32,
                    "not_before": "2026-12-08T00:10:00Z",
                },
            ],
        )
    else:
        (directory / "journal.jsonl").write_bytes((directory / "journal.jsonl").read_bytes()[:-1])
    with pytest.raises(REJECTED):
        static._cadence(binding)
