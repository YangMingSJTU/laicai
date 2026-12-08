"""Pure current/historical projection; no source outcome or incident is rewritten."""

from dataclasses import replace
from datetime import timedelta

import pytest
from test_alert_pagination import record
from test_decision_window_alerts import (
    ACCOUNT,
    EPOCH,
    NOW,
    RELEASE,
    project,
    rehash,
    terminal,
    window,
)

from laicai.platform import alert_attention as attention
from laicai.platform import alerts
from laicai.platform.alert_schemas import AlertItem, AttentionWindow
from laicai.platform.incident_contract import digest


def registration(raw):
    return attention.VerifiedDecisionWindow(
        reference=AttentionWindow(
            window_id=raw["id"],
            resume_fact_id=raw["resume_fact_id"],
            created_at=raw["created_at"],
            decision_close=raw["decision_close"],
            window_start=raw["window_start"],
            window_end=raw["window_end"],
            status=raw["status"],
            next_check_at=raw["next_check_at"],
        ),
        successor_missing=raw["successor_reason_code"] is not None,
    )


def context(raw, *, more=(), **changes):
    return replace(
        attention.VerifiedDecisionContext(
            account_id=ACCOUNT,
            release_id=RELEASE,
            instrument_id=raw["instrument_id"],
            account_revision=2,
            head_fact_id="b" * 64,
            head_state_hash="c" * 64,
            control_fact_id=EPOCH,
            control_processed_at=raw["resume_processed_at"],
            desired_state="running",
            archived=False,
            current_resume_fact_id=EPOCH,
            windows=tuple(registration(value) for value in (raw, *more)),
            context_fingerprint="d" * 64,
            observed_at=(raw["created_at"],),
        ),
        **changes,
    )


def successor(raw, *, epoch=None, status="waiting"):
    value = dict(raw)
    for key in ("decision_close", "window_start", "window_end", "opens_at", "execution_closes_at"):
        value[key] += timedelta(days=1)
    value.update(
        created_at=NOW - timedelta(seconds=1),
        status=status,
        resume_fact_id=epoch or raw["resume_fact_id"],
        last_checked_at=None,
        next_check_at=value["window_start"],
        reason_code=None,
        successor_reason_code=None,
        order_id=None,
    )
    if status == "superseded":
        value.update(last_checked_at=NOW, next_check_at=None)
    return rehash(value)


def decision(raw=None, *, more=(), ctx=None, now=NOW):
    raw = window() if raw is None else raw
    item = AlertItem.model_validate(project(raw, checked_at=now))
    batch = attention.build_attention(
        [item],
        scope="fixture",
        checked_at=now,
        contexts={ACCOUNT: context(raw, more=more) if ctx is None else ctx},
    )
    return item, batch.items[0], batch


@pytest.mark.parametrize("kind", ["market_research", "registered_observation", "backtest"])
def test_actual_terminal_missed_runs_leave_current_without_becoming_closed_or_recovered(kind):
    raw = record()
    raw.update(kind=kind, source_status="missed")
    item = AlertItem.model_validate(raw)
    frozen = digest(item.model_dump(mode="json"))
    [value] = attention.build_attention([item], scope="real", checked_at=NOW).items
    assert value.state is None and value.historical_missed
    assert value.reason_code == "HISTORICAL_MISSED" and value.evidence is None
    assert item.state == "active" and item.recovery is None
    assert digest(item.model_dump(mode="json")) == frozen


@pytest.mark.parametrize("source", ["queued", "running", "retry_wait", "failed", "blocked"])
def test_a_missed_attempt_does_not_hide_a_non_missed_run(source):
    raw = record()
    raw.update(source_status=source, reason_code="WINDOW_EXPIRED", severity="error")
    [value] = attention.build_attention(
        [AlertItem.model_validate(raw)], scope="real", checked_at=NOW
    ).items
    assert value.state == "active" and not value.historical_missed
    assert value.reason_code == "SOURCE_ACTIVE"


@pytest.mark.parametrize("gap", [False, True])
def test_missed_history_and_current_successor_gap_are_independent_dimensions(gap):
    raw = terminal("missed", successor=gap)
    original, value, _ = decision(raw)
    assert value.historical_missed and value.state == ("active" if gap else None)
    assert value.reason_code == ("CURRENT_SUCCESSOR_GAP" if gap else "HISTORICAL_WINDOW")
    assert original.source_status == "missed" and original.state == "active"
    assert original.recovery is None


@pytest.mark.parametrize("status", ["missed", "submitted", "no_trade"])
def test_verified_same_epoch_normal_window_removes_only_old_current_gap(status):
    raw = terminal(status)
    following = successor(raw)
    assert project(following) is None  # Not an alert, but still a verified registration.
    original, value, _ = decision(raw, more=(following,))
    assert value.state is None and value.reason_code == "SUCCESSOR_REGISTERED"
    assert value.historical_missed == (status == "missed")
    assert value.evidence.successor.window_id == following["id"]
    assert original.decision_window.successor_missing
    assert original.state == "active" and original.recovery is None


@pytest.mark.parametrize(
    "state,reason", [("waiting", "CURRENT_WINDOW_WAITING"), ("active", "CURRENT_WINDOW_ACTIVE")]
)
def test_unfinished_current_window_is_not_hidden_by_newer_same_epoch_registration(state, reason):
    raw = window()
    if state == "active":
        raw.update(status="blocked", reason_code="PRIVATE_UNKNOWN_CODE")
    following = successor(raw)
    _, value, _ = decision(raw, more=(following,))
    assert value.state == state and value.reason_code == reason
    assert value.evidence.frontier.window_id == following["id"]
    assert not value.historical_missed


def test_exclusive_deadline_keeps_unupdated_registration_current_without_invented_missed():
    raw = window(window_end=NOW, next_check_at=NOW)
    original, value, _ = decision(raw, more=(successor(raw),))
    assert value.state == "active" and value.reason_code == "CURRENT_WINDOW_OVERDUE"
    assert not value.historical_missed and original.source_status == "waiting_input"


@pytest.mark.parametrize(
    "state,archived", [("paused", False), ("stopped", False), ("running", True)]
)
@pytest.mark.parametrize("kind", ["missed", "waiting_input", "submitted"])
def test_current_control_can_suppress_attention_but_does_not_recover_original_outcome(
    state, archived, kind
):
    raw = window() if kind == "waiting_input" else terminal(kind)
    original, value, _ = decision(raw, ctx=context(raw, desired_state=state, archived=archived))
    assert value.state is None and value.reason_code == "ACCOUNT_INACTIVE"
    assert value.historical_missed == (kind == "missed")
    assert original.state in {"active", "waiting"} and original.recovery is None


@pytest.mark.parametrize("kind", ["missed", "waiting_input", "submitted"])
def test_new_resume_epoch_does_not_resurrect_or_recover_old_window(kind):
    raw = window() if kind == "waiting_input" else terminal(kind)
    following = successor(raw, epoch="e" * 64)
    _, value, _ = decision(
        raw, ctx=context(raw, more=(following,), current_resume_fact_id="e" * 64)
    )
    assert value.state is None and value.reason_code == "OLD_RESUME_EPOCH"
    assert value.evidence.frontier.resume_fact_id == "e" * 64
    assert value.evidence.successor is None


def test_superseded_registration_is_not_proof_of_later_coverage():
    raw = terminal("missed")
    _, value, _ = decision(raw, more=(successor(raw, status="superseded"),))
    assert value.state == "active" and value.reason_code == "CURRENT_SUCCESSOR_GAP"
    assert value.evidence.successor is None


def test_new_gap_counts_once_while_prior_missed_remains_history():
    raw = terminal("missed")
    following = successor(raw)
    # Use a second legal original opportunity already elapsed at the read clock.
    for key in ("decision_close", "window_start", "window_end", "opens_at", "execution_closes_at"):
        following[key] -= timedelta(hours=23)
    following.update(
        created_at=NOW - timedelta(minutes=20),
        status="missed",
        last_checked_at=NOW,
        next_check_at=None,
        successor_reason_code="NEXT_COVERAGE_MISSING",
        reason_code="REGISTERED_VALIDITY_EXPIRED",
    )
    following["decision_close"] = NOW - timedelta(minutes=10)
    following["window_start"] = NOW - timedelta(minutes=1)
    following["window_end"] = NOW + timedelta(minutes=30)
    following = rehash(following)
    items = [AlertItem.model_validate(project(value)) for value in (raw, following)]
    result = attention.build_attention(
        items, scope="fixture", checked_at=NOW, contexts={ACCOUNT: context(raw, more=(following,))}
    )
    assert sum(value.state == "active" for value in result.items) == 1
    assert sum(value.historical_missed for value in result.items) == 2


def test_read_clock_and_future_plan_are_not_source_observations_or_context_changes():
    raw = window()
    _, _, before = decision(raw)
    _, _, later = decision(raw, now=NOW + timedelta(seconds=1))
    assert before.context_digest == later.context_digest
    assert max(before.observed_at) <= NOW
    assert raw["next_check_at"] > NOW


@pytest.mark.parametrize(
    "change",
    [
        {"account_revision": True},
        {"account_revision": 0},
        {"head_fact_id": None},
        {"head_state_hash": "PRIVATE"},
        {"control_fact_id": None},
        {"control_processed_at": NOW + timedelta(microseconds=1)},
        {"control_processed_at": NOW.replace(tzinfo=None)},
        {"current_resume_fact_id": "f" * 64},
        {"context_fingerprint": "PRIVATE"},
        {"archived": 0},
        {"desired_state": "unknown"},
        {"windows": ()},
        {"observed_at": (NOW + timedelta(microseconds=1),)},
    ],
)
def test_invalid_current_context_is_unknown_not_zero_healthy(change):
    raw = terminal("missed")
    with pytest.raises(alerts.AlertsInvalid):
        decision(raw, ctx=context(raw, **change))


@pytest.mark.parametrize("contexts", [{}, {"WRONG_ACCOUNT": None}])
def test_missing_or_foreign_affected_context_fails_closed(contexts):
    item = AlertItem.model_validate(project(terminal("missed")))
    with pytest.raises(alerts.AlertsInvalid):
        attention.build_attention([item], scope="fixture", checked_at=NOW, contexts=contexts)


def test_duplicate_window_identity_fails_even_when_it_is_not_a_candidate():
    raw = terminal("missed")
    following = successor(raw)
    with pytest.raises(alerts.AlertsInvalid):
        decision(raw, ctx=context(raw, more=(following, following)))


def test_projection_never_adds_fields_to_frozen_source_snapshot():
    raw = terminal("missed")
    original, _, _ = decision(raw, more=(successor(raw),))
    payload = original.model_dump(mode="json")
    assert "attention" not in payload and "historical_missed" not in payload
    assert set(payload["decision_window"]) == set(project(raw)["decision_window"])
