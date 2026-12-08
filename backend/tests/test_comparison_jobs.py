"""Database-free pair scheduling, bounded retries and safe diagnostic contracts."""

from copy import deepcopy
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy.dialects import postgresql
from test_valuation_jobs import FakeSession, candidate

from laicai.execution import comparison_jobs as jobs

NOW = datetime(2026, 9, 21, 12, tzinfo=UTC)
HEADS = {
    "strategy": {"revision": 3, "state_hash": "a" * 64},
    "benchmark": {"revision": 4, "state_hash": "b" * 64},
}
WATERMARKS = {"strategy": 10, "benchmark": 11}


def job(**changes):
    return SimpleNamespace(
        **{
            "pair_id": "a" * 64,
            "last_strategy_revision": 3,
            "last_benchmark_revision": 4,
            "last_strategy_valuation_sequence": 10,
            "last_benchmark_valuation_sequence": 11,
            "last_input_hash": "c" * 64,
            "last_report_id": "d" * 64,
            "last_checked_at": NOW,
            "next_check_at": NOW + timedelta(minutes=15),
            "status": "ready",
            "reason_code": None,
            **changes,
        }
    )


@pytest.mark.parametrize("name", ["laicai", "laicai_testing", "contest", "TESTING_DB"])
def test_ordinary_database_excludes_copied_fixture_pairs(monkeypatch, name):
    session = FakeSession(name, rows=("strategy-id",))
    monkeypatch.setattr(jobs, "Session", lambda _: session)
    monkeypatch.setattr(jobs, "dispatch", lambda *_: pytest.fail("copied TEST pair must not run"))
    assert jobs.scan(object(), now=NOW) == {"checked": 0, "failed": 0}
    assert session.statement.compile().params["data_mode_1"] == ["real"]


def test_real_pair_discovery_requires_both_modes_prefixes_and_activations(monkeypatch):
    def real(identifier, **changes):
        return candidate(identifier, mode="real", instrument="XSHG:510300", **changes)

    session = FakeSession(
        "laicai_preview",
        rows=(
            candidate("copied-test"),
            real("real"),
            real("cross-mode", benchmark_mode="fixture", benchmark_instrument="TEST:OTHER"),
            real("false-real", benchmark_instrument="TEST:OTHER"),
            real("pending-strategy", initial_state="created", activated=False),
            real("pending-benchmark", benchmark_initial_state="created", benchmark_activated=False),
            real("enabled", initial_state="created", benchmark_initial_state="created"),
        ),
    )
    visited = []
    monkeypatch.setattr(jobs, "Session", lambda _: session)
    monkeypatch.setattr(jobs, "dispatch", lambda _, identifier: visited.append(identifier) or True)
    assert jobs.scan(object(), now=NOW) == {"checked": 2, "failed": 0}
    assert visited == ["real", "enabled"]


def test_connected_database_mismatch_fails_closed(monkeypatch):
    session = FakeSession("laicai_test_comparison", "laicai")
    monkeypatch.setattr(jobs, "Session", lambda _: session)
    with pytest.raises(jobs.ComparisonJobRejected, match="DATABASE_MISMATCH"):
        jobs.scan(object(), now=NOW)


def test_scan_is_bounded_fair_lockless_and_watches_both_valuation_watermarks(monkeypatch):
    session = FakeSession("laicai_test_comparison", rows=range(80))
    visited = []
    monkeypatch.setattr(jobs, "Session", lambda _: session)
    monkeypatch.setattr(
        jobs,
        "dispatch",
        lambda _engine, identifier: visited.append(identifier) or identifier % 2 == 0,
    )
    assert jobs.scan(object(), now=NOW) == {"checked": 50, "failed": 25}
    assert visited == list(range(50))
    sql = str(
        session.statement.compile(
            dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
        )
    )
    assert "LIMIT 50" in sql and "FOR UPDATE" not in sql
    assert "LEFT OUTER JOIN comparison_jobs" in sql
    assert "desired_state" not in sql and "archived" not in sql
    for side in jobs.SIDES:
        assert f"comparison_jobs.last_{side}_revision != {side}.revision" in sql
        assert (
            f"comparison_jobs.last_{side}_valuation_sequence != coalesce({side}_values.sequence, 0)"
            in sql
        )
        assert f"{side}.instrument_id LIKE 'TEST:%%'" in sql
        assert f"{side}.data_mode = 'fixture'" in sql
        assert f"{side}_source.last_checked_at > comparison_jobs.last_checked_at" in sql
    assert "ORDER BY coalesce(" in sql
    assert "simulation_benchmark_pairs.created_at <= " in sql


@pytest.mark.parametrize(
    "value", [None, 1, "2026", NOW.replace(tzinfo=None), NOW - timedelta(seconds=1)]
)
def test_clock_must_be_aware_and_monotonic(value):
    with pytest.raises(jobs.ComparisonJobRejected, match="CLOCK_INVALID"):
        jobs._time(value, after=NOW)


@pytest.mark.parametrize("status", jobs.STATUSES)
def test_result_always_has_bounded_recheck_and_retains_immutable_report(status):
    session, value = FakeSession(), job()
    jobs.update_job(session, value, now=NOW, heads=HEADS, watermarks=WATERMARKS, status=status)
    assert value.status == status and value.last_report_id == "d" * 64
    assert value.last_input_hash == "c" * 64 and value.next_check_at == NOW + timedelta(minutes=15)
    assert session.flushes == 1


@pytest.mark.parametrize(
    "category,side,field,value",
    [
        ("heads", "strategy", "revision", -1),
        ("heads", "strategy", "revision", True),
        ("heads", "benchmark", "state_hash", "bad"),
        ("heads", "strategy", "extra", 1),
        ("watermarks", "strategy", None, -1),
        ("watermarks", "benchmark", None, True),
        ("watermarks", "strategy", None, "10"),
    ],
)
def test_typed_progress_rejected_before_mutating_job(category, side, field, value):
    heads, watermarks = deepcopy(HEADS), deepcopy(WATERMARKS)
    if category == "heads":
        heads[side][field] = value
    else:
        watermarks[side] = value
    cursor = job()
    before = jobs._marker(cursor)
    with pytest.raises(jobs.ComparisonJobRejected, match="PROGRESS_INVALID"):
        jobs.update_job(
            FakeSession(), cursor, now=NOW, heads=heads, watermarks=watermarks, status="ready"
        )
    assert jobs._marker(cursor) == before


@pytest.mark.parametrize("side", jobs.SIDES)
@pytest.mark.parametrize(
    "field,code", [("revision", "HEAD_REGRESSED"), ("sequence", "WATERMARK_REGRESSED")]
)
def test_either_head_or_valuation_watermark_cannot_regress(side, field, code):
    heads, watermarks = deepcopy(HEADS), deepcopy(WATERMARKS)
    if field == "revision":
        heads[side]["revision"] -= 1
    else:
        watermarks[side] -= 1
    cursor = job()
    before = jobs._marker(cursor)
    with pytest.raises(jobs.ComparisonJobRejected, match=code):
        jobs.update_job(
            FakeSession(), cursor, now=NOW, heads=heads, watermarks=watermarks, status="ready"
        )
    assert jobs._marker(cursor) == before


@pytest.mark.parametrize(
    "changes,code",
    [
        ({"status": "running"}, "STATE_INVALID"),
        ({"input_hash": "x" * 64}, "REFERENCE_INVALID"),
        ({"report_id": "bad"}, "REFERENCE_INVALID"),
        ({"now": NOW - timedelta(seconds=1)}, "CLOCK_INVALID"),
    ],
)
def test_invalid_job_result_is_rejected_before_any_mutation(changes, code):
    value = job()
    before = jobs._marker(value)
    with pytest.raises(jobs.ComparisonJobRejected, match=code):
        jobs.update_job(
            FakeSession(),
            value,
            **{
                "now": NOW,
                "heads": HEADS,
                "watermarks": WATERMARKS,
                "status": "ready",
                **changes,
            },
        )
    assert jobs._marker(value) == before


@pytest.mark.parametrize(
    "code", [None, "postgresql://secret:password@host/db", "bad code", "A" * 65]
)
def test_diagnostic_never_exposes_exception_or_connection_text(code):
    value = job()
    jobs.update_job(
        FakeSession(),
        value,
        now=NOW,
        heads=HEADS,
        watermarks=WATERMARKS,
        status="blocked",
        reason_code=code,
    )
    assert value.reason_code == (None if code is None else "COMPARISON_FAILED")


def test_jobs_remain_outside_frozen_account_and_valuation_runtime():
    from laicai.execution import accounts, valuation_service

    assert "laicai.execution.comparison_jobs" not in {
        module.__name__ for module in accounts._FROZEN_MODULES
    }
    assert "laicai.execution.comparison_jobs" not in {
        module.__name__ for module in valuation_service._MODULES
    }
