"""New owned TEST PG only; original publisher/guards, synthetic mechanism clocks.

Run after applying the staged production patch. Cross-connection cases retain
UUID-owned immutable histories for the owner to drop with its dedicated database.
No trigger disabling, scheduler shortcuts, provider IO or real approvals.
"""

from datetime import UTC, datetime, timedelta

import pytest
import test_decision_jobs as window_fixture
import test_decision_jobs_postgres as storage_fixture
from resume_account_fixtures import approve, publish_market, publish_registered, seed
from sqlalchemy.orm import Session
from test_decision_jobs_postgres import add_window, registered
from test_execution_accounts_postgres import database, workspace
from test_registered_account_dispatch_postgres import peer_release
from test_resume_accounts_postgres import dispatch, resume, window

from laicai.execution import decision_jobs as jobs
from laicai.execution import resume_gate
from laicai.market.models import Instrument

pytestmark = pytest.mark.integration
__all__ = ["database", "workspace"]


def missing(session, monkeypatch):
    assert hasattr(jobs, "candidate_statement"), "Apply the staged patch before actual PG checks"
    # Explicit shifted synthetic fixture clock, after its actual release
    # publication. These ordinary PG mechanism tests are not a natural retry.
    close = (datetime.now(UTC) + timedelta(days=1)).replace(
        hour=15, minute=0, second=0, microsecond=0
    )
    item = seed(
        session,
        monkeypatch,
        decision_close=close,
        now=close - timedelta(hours=3),
    )
    resume(session, item)
    source = publish_market(session, item)
    item.clock.now = item.batch.cutoff + timedelta(seconds=2)
    approve(item, monkeypatch)
    assert dispatch(session, item)["orders"] == []
    selected = window(session, item)
    assert selected.status == "waiting_input"
    assert selected.reason_code == "REGISTERED_FORMAL_OBSERVATION_REQUIRED"
    assert selected.next_check_at > item.clock.now
    return item, source, selected


def selected_ids(session, at):
    return list(session.scalars(jobs.candidate_statement(session, at)))


def raw_window(session, item, monkeypatch):
    # Align fresh raw DDL fixtures to this case, rather than changing an already
    # frozen window or comparing an old September window with today's clock.
    with monkeypatch.context() as selected:
        selected.setattr(window_fixture, "NOW", item.close - timedelta(hours=3))
        selected.setattr(storage_fixture, "NOW", item.close - timedelta(hours=3))
        other_item = registered(session)
        return other_item, add_window(session, other_item)


def test_visible_formal_older_than_check_wakes_and_runs_original_submission(workspace, monkeypatch):
    item, source, selected = missing(workspace, monkeypatch)
    old_checked, old_retry = selected.last_checked_at, selected.next_check_at
    observed = publish_registered(workspace, item, source)
    assert observed.generated_at < old_checked and observed.recorded_at < old_checked
    item.clock.now += timedelta(seconds=1)
    approve(item, monkeypatch)
    assert selected.id in selected_ids(workspace, item.clock.now)
    assert selected.next_check_at == old_retry
    result = dispatch(workspace, item)
    assert len(result["orders"]) == 1 and selected.status == "submitted"
    assert datetime.fromisoformat(result["orders"][0]["opens_at"]) == selected.opens_at


def test_formal_not_visible_until_original_transaction_commits(database, monkeypatch):
    with Session(database, expire_on_commit=False) as setup:
        item, source, selected = missing(setup, monkeypatch)
        identifier, first_checked = selected.id, selected.last_checked_at
        setup.commit()
    with Session(database) as publisher:
        observed = publish_registered(publisher, item, source)
        publisher.flush()
        assert observed.generated_at < first_checked and observed.recorded_at < first_checked
        with Session(database) as reader:
            assert identifier not in selected_ids(reader, item.clock.now)
        publisher.commit()
    with Session(database) as reader:
        assert identifier in selected_ids(reader, item.clock.now)


def test_101_unmatched_earlier_candidates_do_not_hide_matching_formal(workspace, monkeypatch):
    item, source, selected = missing(workspace, monkeypatch)
    for _ in range(101):
        _, other = raw_window(workspace, item, monkeypatch)
        jobs.defer(
            workspace,
            other,
            now=item.clock.now - timedelta(minutes=10),
            reason_code="REGISTERED_FORMAL_OBSERVATION_REQUIRED",
        )
        assert item.clock.now < other.next_check_at < selected.next_check_at
    publish_registered(workspace, item, source)
    assert selected.id in selected_ids(workspace, item.clock.now)


def test_dirty_catalog_timezone_does_not_abort_other_eligible_window(workspace, monkeypatch):
    item, source, selected = missing(workspace, monkeypatch)
    other_item, other = raw_window(workspace, item, monkeypatch)
    jobs.defer(
        workspace, other, now=item.clock.now, reason_code="REGISTERED_FORMAL_OBSERVATION_REQUIRED"
    )
    identity = workspace.get(Instrument, other_item.row.instrument_id)
    identity.timezone = "Invalid/Timezone"
    workspace.flush()
    publish_registered(workspace, item, source)
    assert selected.id in selected_ids(workspace, item.clock.now)
    assert other.id not in selected_ids(workspace, item.clock.now)


def test_original_full_source_rejection_blocks_further_early_retry(workspace, monkeypatch):
    item, source, selected = missing(workspace, monkeypatch)
    publish_registered(workspace, item, source)
    monkeypatch.setattr(resume_gate, "PROVIDERS", {})
    assert selected.id in selected_ids(workspace, item.clock.now)
    assert dispatch(workspace, item)["orders"] == []
    assert selected.status == "blocked"
    assert selected.reason_code != "REGISTERED_FORMAL_OBSERVATION_REQUIRED"
    original_next = selected.next_check_at
    approve(item, monkeypatch)
    assert selected.id not in selected_ids(workspace, item.clock.now)
    assert selected.next_check_at == original_next


def test_formal_from_another_release_does_not_wake_original_window(workspace, monkeypatch):
    item, source, selected = missing(workspace, monkeypatch)
    observed = publish_registered(workspace, item, source, release_id=peer_release(workspace, item))
    assert observed.kind == "formal" and observed.release_id != item.release_id
    assert selected.id not in selected_ids(workspace, item.clock.now)


@pytest.mark.parametrize("case", ["blocked", "wrong_reason", "before_start", "at_deadline"])
def test_early_candidate_never_borrows_other_status_or_window(workspace, monkeypatch, case):
    item, source, selected = missing(workspace, monkeypatch)
    publish_registered(workspace, item, source)
    at = item.clock.now
    if case == "blocked":
        jobs.defer(workspace, selected, now=at, reason_code="BAD_FORMAL", status="blocked")
    elif case == "wrong_reason":
        jobs.defer(workspace, selected, now=at, reason_code="OTHER_INPUT_MISSING")
    elif case == "before_start":
        at = selected.window_start - timedelta(microseconds=1)
    else:
        # At the retry/deadline it is an ordinary due candidate, never an early
        # submission. The original service still terminates it as missed.
        item.clock.now = selected.window_end
        approve(item, monkeypatch)
        assert dispatch(workspace, item)["orders"] == []
        assert selected.status == "missed"
        return
    assert selected.id not in selected_ids(workspace, at)
