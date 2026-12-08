"""Pure negative oracles for the opt-in stock-market harness; no resources."""

import http.client
import socket
import subprocess
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace

import pytest
import sqlalchemy
import test_stock_market_live_pg as live
from stock_daily_test_support import STARTED
from test_stock_daily_live_support import _worker_sample

from laicai.market import stock_dailies, stock_profiles
from laicai.market.stock_daily_refresh_contract import RefreshRecord as DailyRecord
from laicai.market.stock_daily_refresh_contract import encode_record as encode_daily
from laicai.market.stock_daily_refresh_contract import next_check_at
from laicai.market.stock_daily_refresh_contract import project_record as daily_status
from laicai.market.stock_profile_refresh_contract import SUCCESS_INTERVAL
from laicai.market.stock_profile_refresh_contract import RefreshRecord as ProfileRecord
from laicai.market.stock_profile_refresh_contract import encode_record as encode_profile_refresh
from laicai.market.stock_profile_refresh_contract import project_record as profile_status
from laicai.platform import database
from laicai.platform.scan_records import ScanRecord

PRIVATE = "SYNTHETIC_STOCK_MARKET_PRIVATE_DETAIL_MUST_NOT_ESCAPE"
ENABLED = {"LAICAI_STOCK_PROFILES_ENABLED", "LAICAI_STOCK_DAILY_DISPLAY_ENABLED"}
BASELINE = {"queue_schema_version": "synthetic-fixed-version"}


@pytest.fixture(autouse=True)
def no_external_resources(monkeypatch):
    def forbidden(*_args, **_kwargs):
        pytest.fail("STOCK_MARKET_SUPPORT_EXTERNAL_RESOURCE_FORBIDDEN", pytrace=False)

    for owner, names in (
        (
            live,
            (
                "create_database_engine",
                "Session",
                "isolated_process_database",
                "_http",
                "_start_api",
                "_browser",
            ),
        ),
        (
            live.daily,
            ("create_database_engine", "Session", "_powershell", "_get", "_anchor", "_stop_owned"),
        ),
        (database, ("create_database_engine",)),
        (sqlalchemy, ("create_engine",)),
        (http.client, ("HTTPConnection", "HTTPSConnection")),
        (socket, ("create_connection",)),
        (socket.socket, ("connect", "connect_ex")),
        (subprocess, ("Popen", "run")),
        (live.browser, ("_execute", "_spawn_suspended", "asset_manifest")),
        (live.resources, ("quiesce",)),
        (stock_profiles, ("publish", "load_profile")),
        (stock_dailies, ("publish", "load_daily")),
    ):
        for name in names:
            monkeypatch.setattr(owner, name, forbidden)


def _sample(start=STARTED, *, run_id="a" * 32, refreshes=None):
    """Extend the independent daily sample, rebuilding every actual phase clock."""
    values, _, _ = _worker_sample(start, run_id=run_id)
    profile = live.daily.decode_profile(values[live.daily.PROFILE_KEY])
    values[live.daily.PROFILE_KEY] = live.daily.encode_profile(
        replace(profile, stock_profiles_enabled=True)
    )
    phases, offset = {}, 2
    for key in live.daily.ORDER:
        phase = (
            "disabled"
            if key
            in {"market_collection", "fund_distributions", "fund_profiles", "fund_cash_sources"}
            else "skipped"
            if key
            in {
                "corporate_action",
                "account_valuation",
                "account_comparison",
                "decision_window",
                "order_confirmation",
            }
            else "returned"
        )
        begin = start + timedelta(seconds=offset) if phase == "returned" else None
        end = begin + timedelta(seconds=1) if begin is not None else None
        record = ScanRecord(run_id, 1, phase, begin, end)
        values[live.daily.metadata_key(key)] = live.daily.encode_record(record)
        phases[key] = record
        offset += phase == "returned"
    if refreshes is None:
        refreshes = {}
        for key, record_type, snapshot, receipt in (
            ("stock_daily", DailyRecord, "c" * 64, "d" * 64),
            ("stock_profiles", ProfileRecord, "e" * 64, "f" * 64),
        ):
            attempt = phases[key].started_at
            finished = attempt + timedelta(microseconds=1)
            refreshes[key] = record_type(
                attempt,
                finished,
                finished,
                next_check_at(finished) if key == "stock_daily" else finished + SUCCESS_INTERVAL,
                0,
                "published",
                "STOCK_DAILY_REFRESH_PUBLISHED"
                if key == "stock_daily"
                else "STOCK_PROFILE_REFRESH_PUBLISHED",
                snapshot,
                receipt,
            )
    values.update(encode_daily(refreshes["stock_daily"]))
    values.update(encode_profile_refresh(refreshes["stock_profiles"]))
    values[live.daily.REGISTERED_SCAN] = phases["registered_observation"].started_at.isoformat()
    worker = {
        "started_at": start.isoformat(),
        "finished_at": (start + timedelta(seconds=20)).isoformat(),
    }
    return values, worker, refreshes


def _restart():
    first, first_worker, refreshes = _sample()
    second, second_worker, _ = _sample(
        STARTED + timedelta(seconds=30), run_id="b" * 32, refreshes=refreshes
    )
    return first, first_worker, second, second_worker, refreshes


def test_two_workers_add_exactly_twenty_six_keys_and_keep_both_refresh_chains():
    first, first_worker, second, second_worker, _ = _restart()
    assert len(BASELINE) == 1 and len(first) == len(second) == 27
    scans = {live.daily.PROFILE_KEY, *(live.daily.metadata_key(key) for key in live.daily.COVERAGE)}
    fixed = {*live.daily.REFRESH_KEYS, *live.PROFILE_KEYS, *live.daily.CURSORS}
    assert len(scans) == 16 and len(fixed) == 9
    assert set(first) - set(BASELINE) == scans | fixed | {live.daily.REGISTERED_SCAN}
    assert {key for key in first if first[key] != second[key]} == scans | {
        live.daily.REGISTERED_SCAN
    }
    for key in fixed | set(BASELINE):
        assert first[key] == second[key]
    for values, window, previous in ((first, first_worker, None), (second, second_worker, first)):
        result = live._metadata(
            BASELINE if previous is None else first, values, window, previous=previous
        )
        assert result == {
            "run_id": ("a" if previous is None else "b") * 32,
            "cycle": 1,
            "coverage": list(live.daily.COVERAGE),
        }
        assert len(result["coverage"]) == 15
        assert all(
            len(values[key]) <= 128
            for key in scans | set(live.daily.REFRESH_KEYS) | set(live.PROFILE_KEYS)
        )


@pytest.mark.parametrize("source", ["stock_profiles", "stock_daily"])
@pytest.mark.parametrize("phase", ["raised", "pending"])
def test_both_source_phases_retain_unknown_outcome(source, phase):
    first, worker, _ = _sample()
    key = live.daily.metadata_key(source)
    record = live.daily.decode_record(first[key])
    first[key] = live.daily.encode_record(
        replace(
            record,
            phase=phase,
            started_at=None if phase == "pending" else record.started_at,
            finished_at=None if phase == "pending" else record.finished_at,
        )
    )
    with pytest.raises(live.OutcomeUnconfirmed):
        live._metadata(BASELINE, first, worker)


@pytest.mark.parametrize("source", ["stock_profiles", "stock_daily"])
def test_pending_refresh_is_not_a_confirmed_publication(source):
    first, worker, refreshes = _sample()
    old = refreshes[source]
    pending = replace(
        old,
        finished=None,
        success=None,
        next_attempt=old.attempt + timedelta(minutes=15),
        outcome="in_progress",
        reason="STOCK_PROFILE_REFRESH_IN_PROGRESS"
        if source == "stock_profiles"
        else "STOCK_DAILY_REFRESH_IN_PROGRESS",
        snapshot_id=None,
        receipt_id=None,
    )
    first.update((encode_profile_refresh if source == "stock_profiles" else encode_daily)(pending))
    with pytest.raises(live.OutcomeUnconfirmed):
        live._metadata(BASELINE, first, worker)


@pytest.mark.parametrize(
    "gate",
    [
        "market_enabled",
        "disclosures_enabled",
        "profiles_enabled",
        "fund_cash_sources_enabled",
        "stock_profiles_enabled",
        "stock_daily_enabled",
        "fixture_database",
    ],
)
def test_v5_scan_profile_rejects_every_wrong_gate(gate):
    values, worker, _ = _sample()
    profile = live.daily.decode_profile(values[live.daily.PROFILE_KEY])
    values[live.daily.PROFILE_KEY] = live.daily.encode_profile(
        replace(profile, **{gate: not getattr(profile, gate)})
    )
    with pytest.raises(AssertionError):
        live._metadata(BASELINE, values, worker)


@pytest.mark.parametrize(
    "case",
    [
        "extra-key",
        "missing-key",
        "queue-change",
        "old-v3-profile",
        "old-v3-record",
        "full-mode",
        "cycle-two",
        "wrong-record-run",
        "wrong-record-cycle",
        "wrong-phase",
        "overlap",
        "stamp-before-phase",
        "stamp-after-phase",
        "noncanonical-stamp",
        "worker-before-profile",
        "worker-before-finish",
    ],
)
def test_metadata_rejects_unexplained_versions_scope_and_clock_changes(case):
    values, worker, _ = _sample()
    profile_key = live.daily.PROFILE_KEY
    phase_key = live.daily.metadata_key("registered_observation")
    record = live.daily.decode_record(values[phase_key])
    if case == "extra-key":
        values["unexplained"] = "value"
    elif case == "missing-key":
        del values[live.PROFILE_KEYS[0]]
    elif case == "queue-change":
        values["queue_schema_version"] = "changed"
    elif case == "old-v3-profile":
        values[profile_key] = values[profile_key].replace("[5,", "[3,", 1)
    elif case == "old-v3-record":
        values[phase_key] = values[phase_key].replace("[5,", "[3,", 1)
    elif case in {"full-mode", "cycle-two"}:
        profile = live.daily.decode_profile(values[profile_key])
        values[profile_key] = live.daily.encode_profile(
            replace(profile, **({"mode": "full"} if case == "full-mode" else {"cycle": 2}))
        )
    elif case in {"wrong-record-run", "wrong-record-cycle", "wrong-phase", "overlap"}:
        changes = {
            "wrong-record-run": {"run_id": "c" * 32},
            "wrong-record-cycle": {"cycle": 2},
            "wrong-phase": {"phase": "skipped", "started_at": None, "finished_at": None},
            "overlap": {"started_at": STARTED + timedelta(seconds=1)},
        }[case]
        values[phase_key] = live.daily.encode_record(replace(record, **changes))
    elif case in {"stamp-before-phase", "stamp-after-phase", "noncanonical-stamp"}:
        stamp = (
            record.started_at - timedelta(microseconds=1)
            if case == "stamp-before-phase"
            else record.finished_at + timedelta(microseconds=1)
        )
        values[live.daily.REGISTERED_SCAN] = (
            stamp.isoformat()
            if case != "noncanonical-stamp"
            else record.started_at.isoformat().replace("+00:00", "Z")
        )
    elif case == "worker-before-profile":
        worker["started_at"] = (STARTED + timedelta(seconds=2)).isoformat()
    else:
        worker["finished_at"] = (STARTED + timedelta(seconds=3)).isoformat()
    with pytest.raises((AssertionError, ValueError)):
        live._metadata(BASELINE, values, worker)


@pytest.mark.parametrize("cursor", list(live.daily.CURSORS))
def test_cursors_are_exact_empty_values(cursor):
    first, worker, _ = _sample()
    first[cursor] = "[1]"
    with pytest.raises(AssertionError):
        live._metadata(BASELINE, first, worker)


@pytest.mark.parametrize(
    "key",
    [*live.daily.REFRESH_KEYS, *live.PROFILE_KEYS, *live.daily.CURSORS, "queue_schema_version"],
)
def test_restart_cannot_change_a_refresh_cursor_or_queue_key(key):
    first, _, second, worker, _ = _restart()
    second[key] += " "
    with pytest.raises((AssertionError, ValueError)):
        live._metadata(first, second, worker, previous=first)


@pytest.mark.parametrize(
    "case",
    ["same-run", "nonlater-profile", "nonlater-stamp", "existing-refresh", "existing-cursor"],
)
def test_freshness_and_restart_identity_are_not_relabelled(case):
    first, first_worker, second, worker, _ = _restart()
    if case.startswith("existing-"):
        key = live.PROFILE_KEYS[0] if case == "existing-refresh" else next(iter(live.daily.CURSORS))
        with pytest.raises(AssertionError, match="STOCK_MARKET_LIVE_NOT_FRESH"):
            live._metadata({**BASELINE, key: first[key]}, first, first_worker)
        return
    if case == "nonlater-stamp":
        second[live.daily.REGISTERED_SCAN] = first[live.daily.REGISTERED_SCAN]
    else:
        profile = live.daily.decode_profile(second[live.daily.PROFILE_KEY])
        old = live.daily.decode_profile(first[live.daily.PROFILE_KEY])
        second[live.daily.PROFILE_KEY] = live.daily.encode_profile(
            replace(
                profile,
                **(
                    {"run_id": old.run_id} if case == "same-run" else {"started_at": old.started_at}
                ),
            )
        )
    with pytest.raises(AssertionError):
        live._metadata(first, second, worker, previous=first)


def _status(profile, *, at=STARTED + timedelta(seconds=21)):
    _, _, refreshes = _sample()
    record = refreshes["stock_profiles" if profile else "stock_daily"]
    value = (profile_status if profile else daily_status)(record, checked_at=at, enabled=True)
    return (
        (live.ProfileStatus if profile else live.daily.RefreshStatus)
        .model_validate(value)
        .model_dump(mode="json")
    )


@pytest.mark.parametrize("profile", [False, True], ids=["daily", "profile"])
def test_refresh_only_renews_its_two_read_clocks(profile):
    original, later = _status(profile), _status(profile, at=STARTED + timedelta(seconds=22))
    static = set(original) - {"checked_at", "expires_at"}
    expected_fields = 16 if profile else 15
    assert len(original) == expected_fields and len(static) == expected_fields - 2
    if profile:
        assert original["source_contract"] == "stock-profile/v3"
    assert {key: original[key] for key in static} == {key: later[key] for key in static}
    parsed = live._refresh(
        later, original, lower=original["checked_at"], upper=later["checked_at"], profile=profile
    )
    assert (
        parsed.snapshot_id == original["snapshot_id"]
        and parsed.receipt_id == original["receipt_id"]
    )


STATIC_FIELDS = (
    "contract",
    "instrument_id",
    "collection_enabled",
    "state",
    "last_attempt_at",
    "last_finished_at",
    "last_success_at",
    "next_attempt_at",
    "consecutive_failures",
    "outcome",
    "reason_code",
    "snapshot_id",
    "receipt_id",
)


@pytest.mark.parametrize("profile", [False, True], ids=["daily", "profile"])
@pytest.mark.parametrize("key", STATIC_FIELDS)
def test_refresh_cannot_change_any_of_thirteen_static_fields(profile, key):
    original = _status(profile)
    altered = deepcopy(original)
    altered[key] = "0" * 64 if key in {"snapshot_id", "receipt_id"} else None
    with pytest.raises((AssertionError, ValueError)):
        live._refresh(altered, original, profile=profile)


@pytest.mark.parametrize("profile", [False, True], ids=["daily", "profile"])
@pytest.mark.parametrize(
    "case",
    [
        "other-contract",
        "other-snapshot",
        "other-receipt",
        "snapshot-as-receipt",
        "before-lower",
        "after-upper",
    ],
)
def test_refresh_chains_and_both_fact_receipt_anchors_cannot_be_crossed(profile, case):
    value, other = _status(profile), _status(not profile)
    altered = deepcopy(value)
    kwargs = {"profile": profile}
    if case == "other-contract":
        kwargs["profile"] = not profile
    elif case in {"other-snapshot", "other-receipt"}:
        key = "snapshot_id" if case == "other-snapshot" else "receipt_id"
        altered[key] = other[key]
    elif case == "snapshot-as-receipt":
        altered["receipt_id"] = altered["snapshot_id"]
    elif case == "before-lower":
        kwargs["lower"] = (STARTED + timedelta(seconds=22)).isoformat()
    else:
        kwargs["upper"] = (STARTED + timedelta(seconds=20)).isoformat()
    with pytest.raises((AssertionError, ValueError)):
        live._refresh(altered, value, **kwargs)


def _environment():
    return {key: "1" if key in ENABLED else "0" for key in live.daily.GATES}


def _mock_runner(monkeypatch, *, code=0, error=None, pid=123, count=1):
    observed = []

    def spawn(command, environment):
        observed.append((command, environment))
        return SimpleNamespace(pid=pid)

    def execute(command, environment, log, timeout):
        assert command == [
            str(live.ROOT / "backend/.venv/Scripts/python.exe"),
            "-m",
            "laicai.worker",
            "--once",
            "--research-only",
        ]
        assert environment["PYTHONPATH"] == str(live.ROOT / "backend/src")
        assert "LAICAI_STATIC_DIR" not in environment
        assert {key: environment[key] for key in live.daily.GATES} == _environment()
        assert 5 < timeout <= 110
        for _ in range(count):
            live.browser._spawn_suspended(command, environment)
        log.write_bytes(b"synthetic-safe-offline-worker-output\n")
        if error is not None:
            raise error
        return code

    monkeypatch.setattr(live.browser, "_spawn_suspended", spawn)
    monkeypatch.setattr(live.browser, "_execute", execute)
    return observed, spawn


@pytest.mark.parametrize(
    "label,timeout",
    [("first", 5.01), ("first", 110), ("not-due-restart", 5.01), ("not-due-restart", 20)],
)
def test_worker_launch_is_fixed_observation_only_with_both_source_gates(
    monkeypatch, tmp_path, label, timeout
):
    assert len(live.daily.GATES) == 8  # Seven runtime gates plus independent query CLI gate.
    assert set(live.daily.GATES) == {
        "LAICAI_MARKET_COLLECTION_ENABLED",
        "LAICAI_FUND_DISTRIBUTIONS_ENABLED",
        "LAICAI_FUND_PROFILES_ENABLED",
        "LAICAI_FUND_CASH_SOURCES_ENABLED",
        "LAICAI_STOCK_PROFILES_ENABLED",
        "LAICAI_STOCK_DAILY_DISPLAY_ENABLED",
        "LAICAI_INCIDENT_MONITOR_ENABLED",
        "LAICAI_STOCK_DISTRIBUTION_QUERIES_ENABLED",
    }
    observed, spawn = _mock_runner(monkeypatch)
    environment = {**_environment(), "LAICAI_STATIC_DIR": PRIVATE}
    original = environment.copy()
    evidence = {}
    live._run_worker(tmp_path, environment, evidence, label=label, timeout=timeout)
    assert environment == original and len(observed) == 1
    assert live.browser._spawn_suspended is spawn
    assert evidence["status"] == "passed" and evidence["direct_child_pid"] == 123
    assert evidence["runner_exit_code"] == 0
    assert evidence["runner_exit_confirmed"] is evidence["descendants_confirmed"] is True
    assert evidence["timeout_seconds"] == timeout
    assert live.files.utc(evidence["started_at"]) <= live.files.utc(evidence["finished_at"])
    assert len(evidence["log_sha256"]) == 64
    assert PRIVATE not in repr(evidence)
    saved = live.files.strict_json((tmp_path / ("worker-" + label + "-process.json")).read_bytes())
    assert saved == evidence


@pytest.mark.parametrize(
    "label,timeout",
    [
        ("arbitrary", 10),
        ("first", 110.01),
        ("not-due-restart", 20.01),
        ("first", 5),
        ("first", 0),
        ("first", True),
        ("first", "10"),
        ("first", float("inf")),
        ("first", float("nan")),
    ],
)
def test_worker_invalid_label_and_budget_fail_before_any_process_or_artifact(
    tmp_path, label, timeout
):
    with pytest.raises(AssertionError):
        live._run_worker(tmp_path, _environment(), {}, label=label, timeout=timeout)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("gate", list(live.daily.GATES))
@pytest.mark.parametrize("missing", [False, True])
def test_worker_rejects_each_wrong_or_absent_gate_before_launch(tmp_path, gate, missing):
    environment = _environment()
    if missing:
        del environment[gate]
    else:
        environment[gate] = "0" if gate in ENABLED else "1"
    with pytest.raises(AssertionError):
        live._run_worker(tmp_path, environment, {}, label="first", timeout=110)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "case",
    [
        "cleanup-error",
        "arbitrary-error",
        "base-exception",
        "bool-exit",
        "nonzero-exit",
        "zero-child",
        "two-children",
        "bool-pid",
        "negative-pid",
        "string-pid",
        "save-error",
    ],
)
def test_worker_unconfirmed_observation_never_becomes_success(monkeypatch, tmp_path, case):
    kwargs = {}
    if case == "cleanup-error":
        kwargs["error"] = live.browser.BrowserRejected(
            "CURRENT_API_MONITOR_BROWSER_CLEANUP_UNCONFIRMED"
        )
    elif case in {"arbitrary-error", "base-exception"}:
        kwargs["error"] = (RuntimeError if case == "arbitrary-error" else SystemExit)(PRIVATE)
    elif case in {"bool-exit", "nonzero-exit"}:
        kwargs["code"] = False if case == "bool-exit" else 1
    elif case in {"zero-child", "two-children"}:
        kwargs["count"] = 0 if case == "zero-child" else 2
    elif case in {"bool-pid", "negative-pid", "string-pid"}:
        kwargs["pid"] = {"bool-pid": True, "negative-pid": -1, "string-pid": "123"}[case]
    observed, spawn = _mock_runner(monkeypatch, **kwargs)
    if case == "save-error":

        def fail_save(*_args, **_kwargs):
            raise OSError(PRIVATE)

        monkeypatch.setattr(live.daily, "_save", fail_save)
    evidence = {}
    with pytest.raises(live.OutcomeUnconfirmed) as caught:
        live._run_worker(tmp_path, _environment(), evidence, label="first", timeout=110)
    assert live._unknown(caught.value) is True
    assert caught.value.code == live.UNKNOWN and str(caught.value) == live.UNKNOWN
    assert PRIVATE not in repr(evidence) + str(caught.value)
    assert live.browser._spawn_suspended is spawn
    assert len(observed) == kwargs.get("count", 1)
    if case != "save-error":
        assert evidence["status"] == "unconfirmed"
        assert evidence["direct_child_pids"] == [kwargs.get("pid", 123)] * len(observed)


@pytest.mark.parametrize("code", sorted(live.PRESERVE))
@pytest.mark.parametrize("link", ["direct", "cause", "context", "group"])
def test_unknown_outcome_is_preserved_through_each_exception_link(code, link):
    inner = RuntimeError("static-local-error")
    inner.code = code
    outer = RuntimeError("static-wrapper")
    if link == "direct":
        outer = inner
    elif link == "cause":
        outer.__cause__ = inner
    elif link == "context":
        outer.__context__ = inner
    else:
        outer = ExceptionGroup(
            "static-group", [RuntimeError("ordinary"), ExceptionGroup("nested", [inner])]
        )
    assert live._unknown(outer) is True


@pytest.mark.parametrize(
    "case",
    [
        "plain",
        "unknown-code",
        "wrong-code-type",
        "safe-group",
        "short-chain",
        "cycle",
        "long-chain",
    ],
)
def test_unknown_detector_bounds_cycles_without_inventing_retention_codes(case):
    error = RuntimeError("static-error")
    expected = case in {"cycle", "long-chain"}
    if case in {"unknown-code", "wrong-code-type"}:
        error.code = PRIVATE if case == "unknown-code" else [live.UNKNOWN]
    elif case == "safe-group":
        error = ExceptionGroup("static-group", [RuntimeError("one"), ValueError("two")])
    elif case == "cycle":
        error.__cause__ = error
    elif case in {"short-chain", "long-chain"}:
        for _ in range(10 if case == "short-chain" else 65):
            outer = RuntimeError("static-wrapper")
            outer.__context__ = error
            error = outer
    assert live._unknown(error) is expected
