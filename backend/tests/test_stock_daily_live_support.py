"""Synthetic, offline regression for the actual-test receipt clock adapter."""

from copy import deepcopy
from datetime import UTC, timedelta, timezone
from subprocess import CompletedProcess
from types import SimpleNamespace

import pytest
import test_stock_daily_live_pg as live
from stock_daily_test_support import STARTED, collection

from laicai.market.stock_daily_contract import StockDailyRejected, admit
from laicai.market.stock_daily_refresh_contract import (
    RefreshRecord,
    next_check_at,
    project_record,
)
from laicai.market.stock_daily_refresh_contract import (
    encode_record as encode_refresh,
)
from laicai.platform.scan_records import Profile, ScanRecord


def test_receipt_database_offset_is_normalized_without_relaxing_admission(monkeypatch):
    def forbidden(*_args, **_kwargs):
        pytest.fail("SOURCE_DATABASE_OR_PROCESS_NOT_ALLOWED", pytrace=False)

    for name in ("_run_worker", "create_database_engine", "_powershell"):
        monkeypatch.setattr(live, name, forbidden)
    raw = collection()  # Explicit synthetic prices; never an actual-source batch.
    utc = (STARTED + timedelta(seconds=3)).astimezone(UTC)
    pg_offset = utc.astimezone(timezone(timedelta(hours=8)))
    expected = admit(raw, now=utc)
    assert live._receipt_batch(SimpleNamespace(payload=raw, recorded_at=utc)) == expected
    assert live._receipt_batch(SimpleNamespace(payload=raw, recorded_at=pg_offset)) == expected
    # The public source contract remains strict UTC; only the DB adapter converts.
    with pytest.raises(StockDailyRejected, match="STOCK_DAILY_TIME_INVALID"):
        admit(raw, now=pg_offset)


@pytest.mark.parametrize(
    "recognized", [True, False], ids=["expected-preflight", "unknown-shell-error"]
)
def test_startup_diagnostics_never_persist_arbitrary_stdout_or_stderr(recognized):
    private = "SYNTHETIC_PRIVATE_DSN_AND_PATH_NEVER_PERSIST"
    result = CompletedProcess(
        args=["fixed-local-script"],
        returncode=1,
        stdout=private,
        stderr=("Cannot verify the current backend configuration. " if recognized else "")
        + private,
    )
    safe = live._startup_diagnostic(result)
    assert safe == {
        "stage": "startup_script_returned",
        "exit_code": 1,
        "reason_code": (
            "STOCK_DAILY_LIVE_EXPECTED_RUNTIME_UNAVAILABLE"
            if recognized
            else "STOCK_DAILY_LIVE_STARTUP_FAILED"
        ),
    }
    assert private not in repr(safe)


def _worker_sample(start=STARTED, *, run_id="a" * 32, refresh=None):
    profile = Profile(
        run_id,
        1,
        "research_only",
        False,
        False,
        False,
        False,
        False,
        True,
        True,
        start + timedelta(seconds=1),
    )
    values = {
        "queue_schema_version": "synthetic-fixed-version",
        live.PROFILE_KEY: live.encode_profile(profile),
    }
    values.update(live.CURSORS)
    phases, offset = {}, 2
    for key in live.ORDER:
        phase = (
            "disabled"
            if key
            in {
                "market_collection",
                "fund_distributions",
                "fund_profiles",
                "fund_cash_sources",
                "stock_profiles",
            }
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
        end = begin + timedelta(seconds=1) if begin else None
        item = ScanRecord(run_id, 1, phase, begin, end)
        phases[key] = item
        values[live.metadata_key(key)] = live.encode_record(item)
        offset += phase == "returned"
    if refresh is None:
        attempt = phases["stock_daily"].started_at
        finished = attempt + timedelta(microseconds=1)
        refresh = RefreshRecord(
            attempt,
            finished,
            finished,
            next_check_at(finished),
            0,
            "published",
            "STOCK_DAILY_REFRESH_PUBLISHED",
            "c" * 64,
            "d" * 64,
        )
    values.update(encode_refresh(refresh))
    values[live.REGISTERED_SCAN] = phases["registered_observation"].started_at.isoformat()
    worker = {
        "started_at": start.isoformat(),
        "finished_at": (start + timedelta(seconds=15)).isoformat(),
    }
    return values, worker, refresh


def test_exact_normal_worker_metadata_and_not_due_restart_keep_three_receipt_keys():
    first, first_worker, record = _worker_sample()
    baseline = {"queue_schema_version": "synthetic-fixed-version"}
    assert live._worker_metadata(baseline, first, first_worker)["run_id"] == "a" * 32
    second, second_worker, _ = _worker_sample(
        STARTED + timedelta(seconds=30),
        run_id="b" * 32,
        refresh=record,
    )
    assert live._worker_metadata(first, second, second_worker, previous=first)["run_id"] == "b" * 32
    assert len(set(first) - set(baseline)) == 23


def test_first_worker_cannot_claim_fresh_publication_over_existing_schedule():
    first, worker, _ = _worker_sample()
    baseline = {"queue_schema_version": "synthetic-fixed-version", **live.CURSORS}
    with pytest.raises(AssertionError, match="STOCK_DAILY_LIVE_DATABASE_NOT_FRESH"):
        live._worker_metadata(baseline, first, worker)


@pytest.mark.parametrize(
    "case",
    [
        "new-key",
        "wrong-cursor",
        "old-version",
        "future-stamp",
        "wrong-gate",
        "pending-source",
        "changed-receipt",
        "same-run",
        "raised-source",
    ],
)
def test_worker_metadata_rejects_unexplained_or_unconfirmed_evidence(case):
    first, _, record = _worker_sample()
    second, window, _ = _worker_sample(
        STARTED + timedelta(seconds=30), run_id="b" * 32, refresh=record
    )
    if case == "new-key":
        second["unexpected-worker-state"] = "x"
    elif case == "wrong-cursor":
        second["prediction:issuance_cursor"] = "[1]"
    elif case == "old-version":
        second[live.PROFILE_KEY] = second[live.PROFILE_KEY].replace("[5,", "[4,", 1)
    elif case == "future-stamp":
        second[live.REGISTERED_SCAN] = (STARTED + timedelta(days=1)).isoformat()
    elif case == "wrong-gate":
        profile = live.decode_profile(second[live.PROFILE_KEY])
        from dataclasses import replace

        second[live.PROFILE_KEY] = live.encode_profile(replace(profile, market_enabled=True))
    elif case == "pending-source":
        pending = RefreshRecord(
            record.attempt,
            None,
            None,
            record.attempt + timedelta(minutes=15),
            0,
            "in_progress",
            "STOCK_DAILY_REFRESH_IN_PROGRESS",
            None,
            None,
        )
        second.update(encode_refresh(pending))
    elif case == "changed-receipt":
        from dataclasses import replace

        second.update(encode_refresh(replace(record, receipt_id="e" * 64)))
    elif case == "same-run":
        second, window, _ = _worker_sample(STARTED + timedelta(seconds=30), refresh=record)
    elif case == "raised-source":
        key = live.metadata_key("stock_daily")
        from dataclasses import replace

        second[key] = live.encode_record(replace(live.decode_record(second[key]), phase="raised"))
    with pytest.raises((AssertionError, ValueError, live.OutcomeUnconfirmed)):
        live._worker_metadata(first, second, window, previous=first)


def _sequence_sample(ordinal):
    worker = "procrastinate_workers_id_seq"
    states = {worker: {"last_value": 1, "is_called": ordinal == 2}}
    states.update(
        {f"synthetic_fixed_sequence_{i}": {"last_value": 1, "is_called": False} for i in range(12)}
    )
    configs = [{"name": name} for name in states if name != worker]
    configs.append(
        {
            "name": worker,
            "schema": "public",
            "data_type": "bigint",
            "start": 1,
            "minimum": 1,
            "maximum": 9223372036854775807,
            "increment": 1,
            "cache": 1,
            "cycle": False,
            "persistence": "p",
            "owner": "laicai",
            "owned_by": [
                {
                    "schema": "public",
                    "table": "procrastinate_workers",
                    "column": "id",
                    "dependency": "i",
                }
            ],
        }
    )
    schema = {
        "sha256": "a" * 64,
        "trigger_count": 106,
        "components": dict.fromkeys(
            ["columns", "triggers", "sequences", "constraints", "indexes", "functions"], "c" * 64
        ),
    }
    schema["components"]["sequences"] = live._sequence_hash(states)
    before = {
        "protection_and_sequences": {"sequences": {"items": configs}},
        "logical": {"schema": schema, "procrastinate_workers": {"count": 0}},
    }
    after, new_states = deepcopy(before), deepcopy(states)
    new_states[worker] = {"last_value": ordinal, "is_called": True}
    after["logical"]["schema"]["sha256"] = "b" * 64
    after["logical"]["schema"]["components"]["sequences"] = live._sequence_hash(new_states)
    return before, after, states, new_states


@pytest.mark.parametrize("ordinal", [1, 2])
def test_only_exact_normal_worker_identity_allocation_is_allowed(ordinal):
    live._worker_sequence_delta(*_sequence_sample(ordinal), ordinal)


@pytest.mark.parametrize(
    "case",
    [
        "extra-worker",
        "financial-sequence",
        "bool-counter",
        "cache-change",
        "columns-change",
        "unbound-runtime",
    ],
)
def test_sequence_exception_cannot_hide_financial_or_structure_changes(case):
    before, after, old, new = _sequence_sample(1)
    if case == "extra-worker":
        new["procrastinate_workers_id_seq"]["last_value"] = 2
    elif case == "financial-sequence":
        new["synthetic_fixed_sequence_0"]["last_value"] = 2
    elif case == "bool-counter":
        new["procrastinate_workers_id_seq"]["last_value"] = True
    elif case == "cache-change":
        for snapshot in (before, after):
            snapshot["protection_and_sequences"]["sequences"]["items"][-1]["cache"] = 2
    elif case == "columns-change":
        after["logical"]["schema"]["components"]["columns"] = "f" * 64
    after["logical"]["schema"]["components"]["sequences"] = (
        "f" * 64 if case == "unbound-runtime" else live._sequence_hash(new)
    )
    with pytest.raises(AssertionError):
        live._worker_sequence_delta(before, after, old, new, 1)


def test_refresh_allows_new_read_clock_but_keeps_all_thirteen_static_fields():
    _, _, record = _worker_sample()

    def value(at):
        return live.RefreshStatus.model_validate(
            project_record(record, checked_at=at, enabled=True)
        ).model_dump(mode="json")

    original = value(STARTED + timedelta(seconds=20))
    later = value(STARTED + timedelta(seconds=21))
    live._refresh_value(later, original, lower=original["checked_at"], upper=later["checked_at"])
    later["receipt_id"] = "e" * 64
    with pytest.raises(AssertionError):
        live._refresh_value(later, original)


@pytest.mark.parametrize("fails", [False, True])
def test_worker_launch_is_fixed_observation_only_and_unknown_outcome_is_preserved(
    monkeypatch, tmp_path, fails
):
    observed = []

    def original(command, env):
        observed.append((command, env))
        return SimpleNamespace(pid=123)

    monkeypatch.setattr(live.browser_resources, "_spawn_suspended", original)

    def execute(command, env, logfile, timeout):
        assert timeout == 60
        assert command == [
            str(live.ROOT / "backend/.venv/Scripts/python.exe"),
            "-m",
            "laicai.worker",
            "--once",
            "--research-only",
        ]
        assert env["PYTHONPATH"] == str(live.ROOT / "backend/src")
        assert "LAICAI_STATIC_DIR" not in env
        process = live.browser_resources._spawn_suspended(command, env)
        assert process.pid == 123
        logfile.write_bytes(b"synthetic-fixed-safe-worker-log\n")
        if fails:
            raise live.browser_resources.BrowserRejected(
                "CURRENT_API_MONITOR_BROWSER_CLEANUP_UNCONFIRMED"
            )
        return 0

    monkeypatch.setattr(live.browser_resources, "_execute", execute)
    evidence = {}
    environment = dict.fromkeys(live.GATES, "0")
    environment["LAICAI_STOCK_DAILY_DISPLAY_ENABLED"] = "1"
    if fails:
        with pytest.raises(live.OutcomeUnconfirmed) as caught:
            live._run_worker(tmp_path, environment, evidence, label="first", timeout=60)
        assert live._unknown(caught.value) is True
        assert evidence["reason_code"] == "CURRENT_API_MONITOR_BROWSER_CLEANUP_UNCONFIRMED"
    else:
        live._run_worker(tmp_path, environment, evidence, label="first", timeout=60)
        assert evidence["direct_child_pid"] == 123 and evidence["descendants_confirmed"] is True
    assert len(observed) == 1 and live.browser_resources._spawn_suspended is original


@pytest.mark.parametrize("case", ["unknown-label", "over-budget", "cleanup-reserve", "gate"])
def test_worker_launch_rejects_invalid_scope_before_any_process(monkeypatch, tmp_path, case):
    def forbidden(*_args, **_kwargs):
        pytest.fail("PROCESS_NOT_ALLOWED", pytrace=False)

    monkeypatch.setattr(live.browser_resources, "_execute", forbidden)
    monkeypatch.setattr(live.browser_resources, "_spawn_suspended", forbidden)
    environment = dict.fromkeys(live.GATES, "0")
    environment["LAICAI_STOCK_DAILY_DISPLAY_ENABLED"] = "1"
    label, timeout = "first", 60
    if case == "unknown-label":
        label = "arbitrary"
    elif case == "over-budget":
        timeout = 61
    elif case == "cleanup-reserve":
        timeout = 5
    else:
        environment["LAICAI_MARKET_COLLECTION_ENABLED"] = "1"
    with pytest.raises(AssertionError):
        live._run_worker(tmp_path, environment, {}, label=label, timeout=timeout)
    assert list(tmp_path.iterdir()) == []
