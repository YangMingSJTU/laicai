"""Pure synthetic TEST oracle checks, separate from real-source acceptance."""

import importlib.util
import json
import os
import subprocess
import sys
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

import pytest

SPEC = importlib.util.spec_from_file_location(
    "tencent_live_acceptance", Path(__file__).with_name("verify_tencent_monitor_live.py")
)
runner = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(runner)
T0 = datetime(2026, 12, 7, 2, 0, tzinfo=UTC)


def snapshot():
    return {
        "contract": "intraday-monitor/v2",
        "quote_status": "ready",
        "availability": "scheduled",
        "source_id": runner.SOURCE,
        "last_error_code": None,
        "checked_at": T0.isoformat(),
        "collection_interval_seconds": 300,
        "poll_interval_seconds": 60,
        "instruments": [
            {
                "instrument_id": identity,
                "last_price": price,
                "availability": "snapshot",
                "quote_at": T0.isoformat(),
                "received_at": T0.isoformat(),
            }
            for identity, price in [(runner.IDS[0], "4.120"), (runner.IDS[1], "1485.00")]
        ],
    }


def fact(identity, price, quote_at, *, receipt_offset=0.1, label="TEST"):
    return {
        "id": label,
        "instrument_id": identity,
        "source_id": runner.SOURCE,
        "quote_at": quote_at.isoformat(),
        "received_at": (quote_at + timedelta(seconds=receipt_offset)).isoformat(),
        "payload": {"price": price, "market_status": "trading"},
    }


def pair(direction="cross_above"):
    old = fact(
        runner.IDS[0],
        "4.120" if direction == "cross_above" else "4.122",
        T0 + timedelta(seconds=300),
        label="TEST:OLD",
    )
    new = fact(
        runner.IDS[0],
        "4.122" if direction == "cross_above" else "4.120",
        T0 + timedelta(seconds=600),
        label="TEST:NEW",
    )
    rule = {
        "id": "TEST:RULE",
        "instrument_id": runner.IDS[0],
        "threshold": "4.1215",
        "side": "buy" if direction == "cross_above" else "sell",
        "direction": direction,
        "updated_at": (T0 + timedelta(seconds=1)).isoformat(),
        "version": 1,
    }
    return old, new, rule


def test_precommitted_grid_has_96_unique_requests_and_all_side_direction_combinations():
    value = snapshot()
    commands = runner.frozen_grid(value)
    assert len(commands) == 96 and len({item["request_id"] for item in commands}) == 96
    assert all(str(UUID(item["request_id"])) == item["request_id"] for item in commands)
    for identity in runner.IDS:
        rows = [item for item in commands if item["instrument_id"] == identity]
        thresholds = {item["threshold"] for item in rows}
        assert len(thresholds) == (16 if identity.startswith("ETF") else 8)
        for limit in thresholds:
            assert {item["direction"] for item in rows if item["threshold"] == limit} == {
                "cross_above",
                "cross_below",
            }
    assert Decimal(commands[0]["threshold"]) == Decimal("4.1125")
    assert value == snapshot()  # The original source snapshot was not edited.
    for limit in {item["threshold"] for item in commands}:
        assert {
            (item["side"], item["direction"]) for item in commands if item["threshold"] == limit
        } == {
            (side, direction)
            for side in ("buy", "sell")
            for direction in ("cross_above", "cross_below")
        }


@pytest.mark.parametrize("direction", ["cross_above", "cross_below"])
def test_synthetic_test_oracle_admits_both_directions_without_live_coverage_claim(direction):
    old, new, rule = pair(direction)
    assert runner.oracle_cross(old, new, rule)
    event = {
        "id": "TEST:EVENT",
        "rule_id": rule["id"],
        "previous_quote_id": old["id"],
        "quote_id": new["id"],
        "price": new["payload"]["price"],
        "threshold": rule["threshold"],
        "side": rule["side"],
        "direction": rule["direction"],
        "quote_at": new["quote_at"],
        "rule_version": 1,
    }
    assert runner.matching_events({runner.IDS[0]: old}, {runner.IDS[0]: new}, [rule], [event]) == [
        event
    ]


@pytest.mark.parametrize(
    "mutation", ["created_after_baseline", "gap", "old_quote", "closed", "source", "future"]
)
def test_initial_or_discontinuous_observations_cannot_manufacture_a_cross(mutation):
    old, new, rule = pair()
    if mutation == "created_after_baseline":
        rule["updated_at"] = (T0 + timedelta(seconds=301)).isoformat()
    elif mutation == "gap":
        new["received_at"] = (T0 + timedelta(seconds=631.1)).isoformat()
    elif mutation == "old_quote":
        new["quote_at"] = old["quote_at"]
    elif mutation == "closed":
        new["payload"]["market_status"] = "closed"
    elif mutation == "source":
        new["source_id"] = "TEST:OTHER_SOURCE"
    else:
        new["quote_at"] = (T0 + timedelta(seconds=601)).isoformat()
    assert not runner.oracle_cross(old, new, rule)


def test_oracle_does_not_invent_event_when_price_is_unchanged_or_threshold_not_crossed():
    old, new, rule = pair()
    new["payload"]["price"] = old["payload"]["price"]
    assert not runner.oracle_cross(old, new, rule)
    assert runner.matching_events({runner.IDS[0]: old}, {runner.IDS[0]: new}, [rule], []) == []
    new["payload"]["price"] = "4.121"
    assert not runner.oracle_cross(old, new, rule)


def test_oracle_rejects_missing_or_unexpected_or_duplicate_actual_events():
    old, new, rule = pair()
    with pytest.raises(runner.Rejected):
        runner.matching_events({runner.IDS[0]: old}, {runner.IDS[0]: new}, [rule], [])
    event = {"rule_id": rule["id"], "quote_id": new["id"]}
    with pytest.raises(runner.Rejected):
        runner.matching_events({runner.IDS[0]: old}, {runner.IDS[0]: new}, [rule], [event, event])


@pytest.mark.parametrize("seconds", [180, 181, -1])
def test_visible_330_second_snapshot_is_not_relabelled_as_fresh_source(seconds):
    value = deepcopy(snapshot())
    value["checked_at"] = (T0 + timedelta(seconds=seconds)).isoformat()
    with pytest.raises(runner.Rejected):
        runner.fresh_snapshot(value)


def test_runner_help_is_inert_without_explicit_run(capsys, monkeypatch):
    monkeypatch.setattr(runner, "own_profile", lambda *args: pytest.fail("no profile IO"))
    assert runner.main([]) == 0
    assert "newly prepared owned TEST" in capsys.readouterr().out


def owned_case():
    host = {"pid": 10, "parent_pid": runner.os.getpid()}
    pg = {"pid": 11, "parent_pid": 10}
    relay = {"pid": 12, "parent_pid": 13}
    launcher = {"pid": 13, "parent_pid": 10}
    launch = {"host": host, "launcher": None, "ports": [19001, 19002, 19003, 19004]}
    ready = {"postgres": pg, "relay": {"server": relay, "launcher": launcher}}
    ticket = (
        Path("C:/TEST"),
        Path("C:/TEST/runs/owned"),
        "index",
        launch,
        "launch",
        ready,
        "ready",
    )
    natives = {
        item["pid"]: SimpleNamespace(identity=deepcopy(item), exit_code=lambda: 259)
        for item in (host, pg, relay, launcher)
    }
    owner_map = {19001: {10}, 19002: {10}, 19003: {11}, 19004: {12}}
    control = SimpleNamespace(_listeners=lambda port: owner_map[port])
    child = SimpleNamespace(pid=10, poll=lambda: None)
    return ticket, natives, control, child


def test_cleanup_authority_requires_original_popen_role_not_any_anchor_pid():
    ticket, natives, control, child = owned_case()
    runner.require_owned_run(ticket, child, natives, control)
    child.pid = 13  # Merely appearing as a relay launcher never owns the host.
    with pytest.raises(runner.Rejected, match="LINEAGE"):
        runner.require_owned_run(ticket, child, natives, control)


@pytest.mark.parametrize("change", ["index", "launch", "ready", "payload", "birth", "ports"])
def test_changed_original_controls_or_identity_never_trigger_stop(change):
    original, natives, control, child = owned_case()
    signature = runner.ticket_signature(original)
    current = list(deepcopy(original))
    if change in {"index", "launch", "ready"}:
        current[{"index": 2, "launch": 4, "ready": 6}[change]] = "foreign"
    elif change == "payload":
        current[3]["unexpected"] = True
    elif change == "birth":
        natives[10].identity["created_at_ticks"] = 999
    else:
        control._listeners = lambda port: {999}
    host = SimpleNamespace(
        read_run=lambda root: tuple(current),
        stop=lambda *args, **kwargs: pytest.fail("foreign stop forbidden"),
    )
    with pytest.raises(runner.Rejected):
        runner.stop_original(Path("C:/TEST"), signature, child, natives, host, control)


def test_original_stop_does_not_require_sql_or_current_source_admission():
    ticket, natives, control, child = owned_case()
    calls = []
    host = SimpleNamespace(
        read_run=lambda root: ticket,
        stop=lambda root, timeout: calls.append((root, timeout)) or {"status": "stopped"},
    )
    assert runner.stop_original(
        Path("C:/TEST"), runner.ticket_signature(ticket), child, natives, host, control
    ) == {"status": "stopped"}
    assert calls == [(Path("C:/TEST"), 30)]


def binding_case():
    value = snapshot()
    facts, batch = {}, []
    for item in value["instruments"]:
        item.update(name="TEST quote", previous_close=item["last_price"])
        payload = {
            "instrument_id": item["instrument_id"],
            "name": item["name"],
            "price": item["last_price"],
            "previous_close": item["previous_close"],
            "quote_at": item["quote_at"],
            "market_status": "trading",
        }
        batch.append(deepcopy(payload))
        facts[item["instrument_id"]] = {
            "payload": payload,
            "quote_at": item["quote_at"],
            "received_at": item["received_at"],
        }
    source = {
        "received_at": T0.isoformat(),
        "batch": {"contract": "intraday-quotes/v1", "source_id": runner.SOURCE, "quotes": batch},
    }
    return value, facts, source


def test_first_sample_requires_raw_sql_http_and_original_receipt_binding():
    value, facts, source = binding_case()
    runner.bind_sample(value, facts, source)
    facts[runner.IDS[0]]["payload"]["price"] = "9.999"
    with pytest.raises(runner.Rejected, match="RAW_SQL"):
        runner.bind_sample(value, facts, source)


def test_first_sample_does_not_accept_a_different_api_price_or_source_time():
    value, facts, source = binding_case()
    value["instruments"][0]["last_price"] = "9.999"
    with pytest.raises(runner.Rejected, match="SQL_HTTP"):
        runner.bind_sample(value, facts, source)
    value, facts, source = binding_case()
    source["received_at"] = (T0 - timedelta(seconds=4)).isoformat()
    with pytest.raises(runner.Rejected, match="RECEIPT"):
        runner.bind_sample(value, facts, source)


def test_zero_fraction_sql_representation_is_same_instant_without_clock_tolerance():
    value, facts, source = binding_case()
    facts[runner.IDS[0]]["received_at"] = "2026-12-07T02:00:00.000000+00:00"
    runner.bind_sample(value, facts, source)
    facts[runner.IDS[0]]["received_at"] = "2026-12-07T02:00:00.000001+00:00"
    with pytest.raises(runner.Rejected):
        runner.bind_sample(value, facts, source)


def test_ledger_sets_transaction_local_utc_before_timestamp_json_queries(monkeypatch):
    import psycopg
    from laicai.market import monitor_runtime

    executed = []

    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, sql):
            executed.append(sql)
            return SimpleNamespace(fetchall=lambda: [])

    monkeypatch.setattr(monitor_runtime, "inspect_database", lambda *args: None)
    monkeypatch.setattr(psycopg, "connect", lambda *args, **kwargs: Connection())
    runner.ledger("postgresql+psycopg://TEST:TEST@127.0.0.1:19003/laicai_test_runner", {})
    assert executed[:2] == [
        "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY",
        "SET LOCAL TIME ZONE 'UTC'",
    ]
    assert all(sql.startswith("SELECT row_to_json") for sql in executed[2:])


def test_utc_z_and_plus_zero_representations_bind_without_changing_originals():
    value, facts, source = binding_case()
    for row in facts.values():
        row["payload"]["quote_at"] = row["payload"]["quote_at"].replace("+00:00", "Z")
    originals = deepcopy((value, facts, source))
    runner.bind_sample(value, facts, source)
    assert (value, facts, source) == originals
    facts[runner.IDS[0]]["payload"]["quote_at"] = "2026-12-07T02:00:00.000001Z"
    with pytest.raises(runner.Rejected, match="RAW_SQL"):
        runner.bind_sample(value, facts, source)


def test_sibling_loader_works_in_fresh_isolated_process_without_service_or_sql():
    code = (
        "import importlib.util;"
        f"s=importlib.util.spec_from_file_location('runner',{str(Path(runner.__file__))!r});"
        "m=importlib.util.module_from_spec(s);s.loader.exec_module(m);"
        "assert callable(m.load_database_snapshot());print('snapshot_helper_ready')"
    )
    result = subprocess.run(
        [sys.executable, "-I", "-B", "-c", code], capture_output=True, timeout=15
    )
    assert result.returncode == 0 and result.stderr == b""
    assert result.stdout.strip() == b"snapshot_helper_ready"


def browser_case(tmp_path, monkeypatch):
    from laicai.platform import local_control as control

    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    proof = artifacts / "browser-proof.json"
    monkeypatch.setattr(runner, "REPO", tmp_path)
    manifest = tmp_path / "browser-expired-manifest.json"
    manifest.write_bytes(b'{"run_id":"original","local_url":"http://127.0.0.1:19001"}')
    digest = runner.hashlib.sha256(manifest.read_bytes()).hexdigest()
    proof.write_bytes(
        runner.raw_json(
            {
                "contract": "live-monitor-stage-browser/v1",
                "stage": "expired",
                "run_id": "original",
                "manifest_sha256": digest,
                "status": "verified",
                "browser_close_completed": True,
                "browser_connected_after_close": False,
                "body_errors": [],
                "page_errors": [],
                "request_failures": [],
                "base": "http://127.0.0.1:19001",
                "widths": [
                    {"width": width, "status": "verified", "no_horizontal_overflow": True}
                    for width in (1440, 1024, 390, 320)
                ],
            }
        )
    )
    current = datetime.now(UTC)
    receipt = {
        "contract": "tencent-live-browser-complete/v1",
        "run_id": "original",
        "stage": "expired",
        "manifest_sha256": digest,
        "browser_exit_code": 0,
        "status": "passed",
        "proof_file": str(proof),
        "proof_sha256": runner.hashlib.sha256(proof.read_bytes()).hexdigest(),
        "recorded_at": current.isoformat(),
    }
    return control, receipt, digest, current


def test_browser_handoff_requires_bound_actual_completion_receipt(tmp_path, monkeypatch):
    control, receipt, digest, current = browser_case(tmp_path, monkeypatch)
    path = tmp_path / "browser-expired-complete.json"
    path.write_bytes(runner.raw_json(receipt))
    admitted = runner.browser_receipt(
        control,
        path,
        run_id="original",
        manifest_sha256=digest,
        requested_at=(current - timedelta(seconds=1)).isoformat(),
    )
    assert admitted["status"] == "confirmed"
    assert admitted["proof_sha256"] == receipt["proof_sha256"]


@pytest.mark.parametrize(
    "field,value",
    [
        ("run_id", "foreign"),
        ("manifest_sha256", "foreign"),
        ("browser_exit_code", True),
        ("browser_exit_code", 1),
        ("proof_sha256", "wrong"),
        ("status", "unconfirmed"),
    ],
)
def test_foreign_or_failed_browser_receipt_is_not_admitted(tmp_path, monkeypatch, field, value):
    control, receipt, digest, current = browser_case(tmp_path, monkeypatch)
    receipt[field] = value
    path = tmp_path / "browser-expired-complete.json"
    path.write_bytes(runner.raw_json(receipt))
    with pytest.raises(runner.Rejected):
        runner.browser_receipt(
            control,
            path,
            run_id="original",
            manifest_sha256=digest,
            requested_at=(current - timedelta(seconds=1)).isoformat(),
        )


@pytest.mark.parametrize(
    "field,value",
    [
        ("contract", "wrong"),
        ("stage", "fresh"),
        ("run_id", "foreign"),
        ("manifest_sha256", "other"),
        ("status", "unknown"),
        ("browser_close_completed", False),
        ("browser_connected_after_close", True),
        ("body_errors", ["failure"]),
        ("page_errors", ["failure"]),
        ("request_failures", ["failure"]),
        ("widths", []),
        ("base", "http://127.0.0.1:19009"),
    ],
)
def test_success_receipt_cannot_adopt_wrong_or_failed_browser_proof(
    tmp_path, monkeypatch, field, value
):
    control, receipt, digest, current = browser_case(tmp_path, monkeypatch)
    proof_file = Path(receipt["proof_file"])
    proof = json.loads(proof_file.read_bytes())
    proof[field] = value
    proof_file.write_bytes(runner.raw_json(proof))
    receipt["proof_sha256"] = runner.hashlib.sha256(proof_file.read_bytes()).hexdigest()
    path = tmp_path / "browser-expired-complete.json"
    path.write_bytes(runner.raw_json(receipt))
    with pytest.raises(runner.Rejected):
        runner.browser_receipt(
            control,
            path,
            run_id="original",
            manifest_sha256=digest,
            requested_at=(current - timedelta(seconds=1)).isoformat(),
        )


def test_browser_handoff_deadline_without_receipt_records_pending_not_success(tmp_path):
    manifest = {"run_id": "original"}
    (tmp_path / "browser-expired-manifest.json").write_bytes(runner.raw_json(manifest))
    ticks = [0.0]

    def sleep(seconds):
        ticks[0] += seconds

    result = runner.await_browser(
        tmp_path, manifest, control=None, window=2, monotonic=lambda: ticks[0], sleep=sleep
    )
    assert ticks[0] == pytest.approx(2)
    assert result == {"status": "pending", "reason": "LIVE_BROWSER_RECEIPT_NOT_RECEIVED"}
    request = json.loads((tmp_path / "browser-expired-request.json").read_bytes())
    assert request["window_seconds"] == 2 and request["run_id"] == "original"


@pytest.mark.parametrize("direction", ["cross_above", "cross_below"])
def test_synthetic_four_combination_grid_proves_both_labels_but_only_actual_direction(direction):
    old, new, original = pair(direction)
    rules, events = [], []
    for side in ("buy", "sell"):
        for selected in ("cross_above", "cross_below"):
            rule = dict(original, id="TEST:" + side + selected, side=side, direction=selected)
            rules.append(rule)
            if selected == direction:
                events.append(
                    {
                        "id": "TEST:EVENT:" + side,
                        "rule_id": rule["id"],
                        "previous_quote_id": old["id"],
                        "quote_id": new["id"],
                        "price": new["payload"]["price"],
                        "threshold": rule["threshold"],
                        "side": side,
                        "direction": selected,
                        "quote_at": new["quote_at"],
                        "rule_version": 1,
                    }
                )
    admitted = runner.matching_events({runner.IDS[0]: old}, {runner.IDS[0]: new}, rules, events)
    assert {item["side"] for item in admitted} == {"buy", "sell"}
    assert {item["direction"] for item in admitted} == {direction}
    wrong = dict(
        events[0], rule_id=next(rule["id"] for rule in rules if rule["direction"] != direction)
    )
    with pytest.raises(runner.Rejected):
        runner.matching_events({runner.IDS[0]: old}, {runner.IDS[0]: new}, rules, events + [wrong])


def test_api_client_uses_close_without_increasing_timeout_or_retry(monkeypatch, tmp_path):
    import httpx

    selected = {}

    def client(**kwargs):
        selected.update(kwargs)
        return object()

    monkeypatch.setattr(httpx, "Client", client)
    runner.HTTP(tmp_path)
    assert selected == {"trust_env": False, "timeout": 5, "headers": {"Connection": "close"}}


def test_uncollected_http_response_keeps_request_intent_and_closed_failure(monkeypatch, tmp_path):
    import httpx

    def fail(*args, **kwargs):
        raise httpx.RemoteProtocolError("PRIVATE_TRANSPORT_TEXT")

    client = SimpleNamespace(get=fail)
    monkeypatch.setattr(httpx, "Client", lambda **kwargs: client)
    http = runner.HTTP(tmp_path)
    with pytest.raises(runner.Rejected, match="HTTP_TRANSPORT"):
        http.request("http://127.0.0.1:19001")
    intent = json.loads((tmp_path / "http-0001.request.json").read_bytes())
    error = json.loads((tmp_path / "http-0001.error.json").read_bytes())
    assert intent["automatic_retry"] is False and intent["timeout_seconds"] == 5
    assert error["kind"] == "RemoteProtocolError"
    assert error["response_body_collected"] is error["response_headers_collected"] is False
    assert not list(tmp_path.glob("*.body"))
    assert "PRIVATE" not in (tmp_path / "http-0001.error.json").read_text(encoding="utf8")


def crossing_case(direction="cross_above", *, previous=None, current=None, label="TEST:ROUND3"):
    old, new, original = pair(direction)
    old, new = previous or old, current or new
    rules, events = [], []
    for side in ("buy", "sell"):
        for selected in ("cross_above", "cross_below"):
            rule = dict(original, id="TEST:" + side + selected, side=side, direction=selected)
            rules.append(rule)
            if selected == direction:
                events.append(
                    {
                        "id": label + ":" + side,
                        "rule_id": rule["id"],
                        "instrument_id": rule["instrument_id"],
                        "previous_quote_id": old["id"],
                        "quote_id": new["id"],
                        "price": new["payload"]["price"],
                        "threshold": rule["threshold"],
                        "side": side,
                        "direction": selected,
                        "quote_at": new["quote_at"],
                        "rule_version": 1,
                    }
                )
    return old, new, rules, events


def event_rows(events):
    return [
        {"id": event["id"], "payload": deepcopy(event), "recorded_at": T0.isoformat()}
        for event in events
    ]


def test_default_any_retains_original_real_cross_success_semantics():
    old, new, rules, events = crossing_case()
    assessed = runner.assess_crosses({runner.IDS[0]: old}, {runner.IDS[0]: new}, rules, events)
    assert assessed["real_events"] == assessed["target_events"] == events
    assert assessed["non_target_events"] == []
    assert (
        runner.target_status("any", assessed["target_events"]) == "real_source_and_cross_verified"
    )
    assert runner.target_status("any", []) == "source_fresh_cross_pending"


def test_below_target_keeps_non_target_above_and_waits_for_next_real_sample():
    old, new, rules, above = crossing_case()
    assessed = runner.assess_crosses(
        {runner.IDS[0]: old}, {runner.IDS[0]: new}, rules, above, target_direction="cross_below"
    )
    assert assessed["real_events"] == assessed["non_target_events"] == above
    assert assessed["target_events"] == []
    assert not any(item["target_selected"] for item in assessed["oracle_pairs"])
    assert runner.target_status("cross_below", assessed["target_events"]) == "target_pending"
    later = fact(runner.IDS[0], "4.120", T0 + timedelta(seconds=900), label="TEST:ROUND4_QUOTE")
    _, _, next_rules, below = crossing_case(
        "cross_below", previous=new, current=later, label="TEST:ROUND4"
    )
    assert next_rules == rules  # The target never edits original rules/thresholds.
    previous_rows = event_rows(above)
    current_rows = event_rows(below) + deepcopy(previous_rows)  # SQL row order may vary.
    immutable_before = runner.raw_json(previous_rows)
    added, history = runner.event_delta(previous_rows, current_rows, {runner.IDS[0]: later})
    assert added == below and history["previous_rows_unchanged"] is True
    assert history["preserved_event_ids"] == sorted(event["id"] for event in above)
    assert history["new_event_ids"] == [event["id"] for event in below]
    assert runner.raw_json(previous_rows) == immutable_before
    selected = runner.assess_crosses(
        {runner.IDS[0]: new}, {runner.IDS[0]: later}, rules, added, target_direction="cross_below"
    )
    assert selected["real_events"] == selected["target_events"] == below
    assert selected["non_target_events"] == []
    assert {item["side"] for item in selected["target_events"]} == {"buy", "sell"}
    assert {item["quote_id"] for item in selected["target_events"]} == {later["id"]}
    assert not ({item["id"] for item in above} & {item["id"] for item in selected["target_events"]})
    assert (
        runner.target_status("cross_below", selected["target_events"])
        == "real_source_and_cross_verified"
    )


@pytest.mark.parametrize(
    "change",
    [
        "mutated_payload",
        "mutated_metadata",
        "missing",
        "duplicate",
        "old_quote_new_row",
        "payload_id",
    ],
)
def test_old_events_cannot_change_or_be_reintroduced_as_new_round(change):
    old, new, rules, events = crossing_case()
    previous = event_rows(events)
    current = deepcopy(previous)
    if change == "mutated_payload":
        current[0]["payload"]["price"] = "9.999"
    elif change == "mutated_metadata":
        current[0]["recorded_at"] = (T0 + timedelta(seconds=1)).isoformat()
    elif change == "missing":
        current.pop()
    elif change == "duplicate":
        current.append(deepcopy(current[0]))
    elif change == "payload_id":
        current[0]["payload"]["id"] = "TEST:FOREIGN"
    else:
        current.append({"id": "TEST:LATE", "payload": dict(events[0], id="TEST:LATE")})
    later = fact(runner.IDS[0], "4.120", T0 + timedelta(seconds=900), label="TEST:LATER")
    with pytest.raises(runner.Rejected, match="LIVE_EVENT"):
        runner.event_delta(previous, current, {runner.IDS[0]: later})


def test_current_round_ignores_preserved_history_without_reusing_candidate():
    _, new, _, events = crossing_case()
    original = event_rows(events)
    added, history = runner.event_delta(original, deepcopy(original), {runner.IDS[0]: new})
    assert added == [] and history["new_event_ids"] == []
    assert runner.target_status("cross_below", added) == "target_pending"


@pytest.mark.parametrize("target", ["any", "cross_below"])
def test_cli_freezes_target_and_preserves_original_limits(monkeypatch, target):
    from laicai.platform import safe_logging

    calls = []
    monkeypatch.setattr(safe_logging, "configure_safe_logging", lambda: None)
    monkeypatch.setattr(runner, "run", lambda root, **options: calls.append((root, options)) or 0)
    assert (
        runner.main(
            [
                "--run",
                "--root",
                "C:/TEST/new-profile",
                "--samples",
                "4",
                "--target-direction",
                target,
            ]
        )
        == 0
    )
    assert calls == [
        (Path("C:/TEST/new-profile"), {"samples": 4, "expire": True, "target_direction": target})
    ]


def test_cli_default_target_keeps_any(monkeypatch):
    from laicai.platform import safe_logging

    calls = []
    monkeypatch.setattr(safe_logging, "configure_safe_logging", lambda: None)
    monkeypatch.setattr(runner, "run", lambda root, **options: calls.append(options) or 0)
    assert runner.main(["--run", "--root", "C:/TEST/new-profile"]) == 0
    assert calls == [{"samples": 3, "expire": True, "target_direction": "any"}]


@pytest.mark.parametrize("target", ["cross_above", "other", "CROSS_BELOW"])
def test_unknown_target_is_rejected_before_any_run(monkeypatch, target):
    monkeypatch.setattr(runner, "run", lambda *a, **k: pytest.fail("must not run"))
    with pytest.raises(SystemExit):
        runner.main(["--run", "--root", "C:/TEST/new-profile", "--target-direction", target])


@pytest.mark.skipif(
    not os.environ.get("LAICAI_LIVE_MONITOR_REPLAY_DIR"),
    reason="explicit read-only original real-run artifact replay",
)
def test_original_three_real_samples_remain_above_only_and_below_target_pending(
    monkeypatch, tmp_path
):
    directory = Path(os.environ["LAICAI_LIVE_MONITOR_REPLAY_DIR"])
    monkeypatch.setattr(runner, "HTTP", lambda *_: pytest.fail("no HTTP"))
    monkeypatch.setattr(runner, "own_profile", lambda *_: pytest.fail("no profile adoption"))
    monkeypatch.setattr(runner.subprocess, "Popen", lambda *a, **k: pytest.fail("no process start"))
    result = json.loads((directory / "result.json").read_bytes())
    assert result["status"] == "real_source_and_cross_verified"
    assert len(result["samples"]) == 3
    source_dir = Path(result["root"]) / "runs" / result["run_id"]
    sources = runner.source_records(source_dir)
    rules = json.loads((directory / "confirmed-test-rules.json").read_bytes())
    assert len(rules) == 96 and len(sources) == 3
    inputs = [directory / "result.json", directory / "confirmed-test-rules.json"]
    inputs.extend(directory / f"ledger-{number}.json" for number in (1, 2, 3))
    for source in sources:
        inputs.extend(
            [
                Path(source["observation_file"]),
                Path(source["observation_file"]).with_name("response-body.bin"),
            ]
        )
    before = {str(path): runner.hashlib.sha256(path.read_bytes()).hexdigest() for path in inputs}
    previous_facts, previous_rows = None, []
    all_events, non_target, target, evidence = [], [], [], []
    for number, sample in enumerate(result["samples"], 1):
        actual = json.loads((directory / f"ledger-{number}.json").read_bytes())
        facts = runner.latest_facts(actual["intraday_quotes"])
        runner.fresh_snapshot(sample["snapshot"])
        runner.bind_sample(sample["snapshot"], facts, sources[number - 1])
        new_events, history = runner.event_delta(previous_rows, actual["intraday_events"], facts)
        if number <= 2:
            assert not new_events
        else:
            selected = runner.assess_crosses(
                previous_facts, facts, rules, new_events, target_direction="cross_below"
            )
            default = runner.assess_crosses(previous_facts, facts, rules, new_events)
            assert default["target_events"] == selected["real_events"]
            all_events.extend(selected["real_events"])
            non_target.extend(selected["non_target_events"])
            target.extend(selected["target_events"])
        evidence.append(history)
        previous_facts, previous_rows = facts, actual["intraday_events"]
    assert len(all_events) == len(non_target) == 14 and not target
    assert {event["direction"] for event in all_events} == {"cross_above"}
    assert {
        side: sum(event["side"] == side for event in all_events) for side in ("buy", "sell")
    } == {"buy": 7, "sell": 7}
    assert runner.target_status("cross_below", target) == "target_pending"
    assert runner.target_status("any", all_events) == "real_source_and_cross_verified"
    after = {str(path): runner.hashlib.sha256(path.read_bytes()).hexdigest() for path in inputs}
    assert before == after
    output = Path(os.environ.get("LAICAI_LIVE_MONITOR_REPLAY_OUTPUT", tmp_path / "replay.json"))
    runner.write(
        output,
        {
            "contract": "tencent-live-target-replay/v1",
            "recorded_at": runner.now(),
            "original_directory": str(directory),
            "original_status": result["status"],
            "samples": 3,
            "real_events": len(all_events),
            "non_target_events": len(non_target),
            "target_events": 0,
            "target_direction": "cross_below",
            "target_met": False,
            "status": "target_pending",
            "originals_unchanged": True,
            "input_sha256": after,
            "event_history": evidence,
            "network_or_database_or_process_started": False,
        },
    )
