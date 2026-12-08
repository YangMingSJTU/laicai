"""A newly created forward experiment owns cash without permission to submit."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from laicai.execution import kernel, replay

NOW = datetime(2026, 10, 25, 10, tzinfo=UTC)


def created():
    return kernel.Account(
        "TEST:created-account", "CNY", Decimal("10000"), NOW, desired_state="created"
    )


def test_created_account_has_only_its_original_capital_and_no_order_or_running_event():
    account = created()
    projected = kernel.project(account)
    assert account.desired_state == "created"
    assert account.orders == account.events == ()
    assert projected.cash == Decimal("10000")
    assert projected.frozen == projected.fees == Decimal("0")
    assert replay.replay(account, ()) == account


def test_created_is_initial_only_and_cannot_be_reentered_or_disguised_as_paused():
    account = created()
    with pytest.raises(ValueError):
        kernel.set_desired_state(account, "paused", NOW + timedelta(seconds=1), "TEST:pause")
    with pytest.raises(ValueError):
        kernel.set_desired_state(account, "created", NOW + timedelta(seconds=1), "TEST:created")
    running = kernel.set_desired_state(account, "running", NOW + timedelta(seconds=1), "TEST:start")
    assert running.desired_state == "running"
    assert account.desired_state == "created" and not account.events
    with pytest.raises(ValueError):
        kernel.set_desired_state(running, "created", NOW + timedelta(seconds=2), "TEST:reset")


def test_created_can_be_permanently_stopped_without_ever_being_activated():
    stopped = kernel.set_desired_state(
        created(), "stopped", NOW + timedelta(seconds=1), "TEST:stop"
    )
    assert stopped.desired_state == "stopped"
    assert len(stopped.events) == 1 and stopped.events[0].reason == "stopped"
    assert stopped.orders == () and kernel.project(stopped).cash == Decimal("10000")


def test_created_and_running_initial_accounts_have_distinct_frozen_state_hashes():
    pending = created()
    running = kernel.Account(pending.account_id, pending.currency, pending.initial_cash, NOW)
    assert replay.account_hash(pending) != replay.account_hash(running)
