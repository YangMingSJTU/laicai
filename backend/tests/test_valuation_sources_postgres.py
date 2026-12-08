"""Independent PostgreSQL probes for historical source visibility and authorization."""

from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import insert, select, text
from test_execution_accounts_postgres import counts, database, workspace
from valuation_fixtures import change_input, seed

from laicai.execution import kernel, replay
from laicai.execution import valuation_sources as sources
from laicai.execution.models import SimulationAccount
from laicai.market.models import DataSnapshot, Instrument, Observation, SnapshotBar

pytestmark = pytest.mark.integration
__all__ = ["database", "workspace"]


def load(session, item, *, now=None):
    return sources.load(
        session, session.get(SimulationAccount, item.account_id), now=now or item.clock.now
    )


def policy_change(monkeypatch, category, **changes):
    monkeypatch.setattr(
        sources,
        "TRUSTED_REGISTRY",
        tuple(
            replace(policy, **changes) if policy.category == category else policy
            for policy in sources.TRUSTED_REGISTRY
        ),
    )


def assert_unapproved(session, item, category):
    if category == "calendar":
        with pytest.raises(sources.SourceRejected, match="VALUATION_CALENDAR_UNAPPROVED"):
            load(session, item)
    else:
        _, prices, actions, reasons, inputs = load(session, item)
        code = (
            "VALUATION_MARKET_UNAPPROVED"
            if category == "market"
            else "VALUATION_ACTIONS_UNAPPROVED"
        )
        assert reasons == (code,) and inputs["reasons"] == [code]
        if category == "market":
            assert prices == ()
        else:
            assert actions is None


def test_published_inputs_are_bound_to_actual_snapshot_and_registry(workspace, monkeypatch):
    item = seed(workspace, monkeypatch)
    as_of, prices, actions, reasons, inputs = load(workspace, item)
    assert as_of == item.valuation_input.as_of
    assert prices == (item.price,) and actions == item.valuation_input.actions
    assert reasons == ()
    assert inputs["accepted_prices"] == replay.encode(prices)
    assert inputs["accepted_actions"] == replay.encode(actions)
    assert inputs["registry"] == sources.registry_payload(sources.TRUSTED_REGISTRY)


def test_future_publication_is_unavailable_even_when_bar_and_cutoff_are_old(workspace, monkeypatch):
    item = seed(workspace, monkeypatch)
    publication = workspace.scalar(
        select(Observation).where(Observation.snapshot_id == item.price.snapshot_id)
    )
    before = publication.observed_at - timedelta(microseconds=1)
    assert item.price.recorded_at < before and item.valuation_batch.cutoff < before
    monkeypatch.setattr(
        sources,
        "TRUSTED_REGISTRY",
        tuple(
            replace(policy, approved_at=item.valuation_input.as_of)
            for policy in sources.TRUSTED_REGISTRY
        ),
    )
    with pytest.raises(sources.SourceRejected, match="VALUATION_SNAPSHOT_PRICE_MISMATCH"):
        load(workspace, item, now=before)
    # Publication at the exact knowledge boundary is already known, not future.
    assert load(workspace, item, now=publication.observed_at)[1] == (item.price,)


def test_unpublished_snapshot_membership_is_not_an_available_price(workspace, monkeypatch):
    item = seed(workspace, monkeypatch)
    original = workspace.get(DataSnapshot, item.price.snapshot_id)
    cutoff = original.cutoff + timedelta(microseconds=1)
    identifier = replay.digest({"unpublished-fixture": uuid4().hex, "cutoff": cutoff})
    unsealed = DataSnapshot(
        id=identifier,
        instrument_id=original.instrument_id,
        calendar_id=original.calendar_id,
        data_mode="fixture",
        decision_date=original.decision_date,
        cutoff=cutoff,
        input_hash=original.input_hash,
        quality=deepcopy(original.quality),
    )
    workspace.add(unsealed)
    workspace.flush()
    members = list(
        workspace.scalars(select(SnapshotBar).where(SnapshotBar.snapshot_id == original.id))
    )
    workspace.add_all(
        [
            SnapshotBar(snapshot_id=identifier, position=member.position, bar_id=member.bar_id)
            for member in members
        ]
    )
    workspace.flush()
    assert (
        workspace.scalar(select(Observation.id).where(Observation.snapshot_id == identifier))
        is None
    )
    changed = replace(item.price, snapshot_id=identifier)
    change_input(item, monkeypatch, prices=(changed,))
    with pytest.raises(sources.SourceRejected, match="VALUATION_SNAPSHOT_PRICE_MISMATCH"):
        load(workspace, item)


@pytest.mark.parametrize("transaction_action", ["none", "commit", "rollback"])
def test_provider_write_is_refused_without_aborting_account_transaction(
    workspace, monkeypatch, transaction_action
):
    item = seed(workspace, monkeypatch)
    before = counts(workspace, item.account_id)
    identifier = "TEST:" + uuid4().hex

    def provider(loader, context, now):
        if transaction_action != "none":
            getattr(loader, transaction_action)()
        loader.execute(
            insert(Instrument).values(
                id=identifier,
                symbol=identifier.partition(":")[2],
                venue="TEST",
                name="Forbidden provider write",
                asset_type="etf",
                currency="CNY",
                timezone="UTC",
                verification_status="fixture",
                capabilities={},
            )
        )
        return item.valuation_input

    monkeypatch.setattr(sources, "PROVIDERS", {item.instrument_id: provider})
    with pytest.raises(sources.SourceRejected, match="VALUATION_PROVIDER_STORAGE_UNAVAILABLE"):
        load(workspace, item)
    assert workspace.get(Instrument, identifier) is None
    assert workspace.scalar(text("SHOW transaction_read_only")) == "off"
    assert workspace.scalar(text("SELECT 1")) == 1
    assert counts(workspace, item.account_id) == before
    # The outer fixture transaction remains writable and rolls back at teardown.
    workspace.get(Instrument, item.instrument_id).name = "Outer transaction still usable"
    workspace.flush()


def test_provider_commit_keeps_readonly_connection_and_context_is_detached(workspace, monkeypatch):
    item = seed(workspace, monkeypatch)
    row = workspace.get(SimulationAccount, item.account_id)
    original = deepcopy(row.binding)
    outer_pid = workspace.scalar(text("SELECT pg_backend_pid()"))

    def provider(loader, context, now):
        assert loader.scalar(text("SHOW transaction_read_only")) == "on"
        loader.commit()
        assert loader.scalar(text("SHOW transaction_read_only")) == "on"
        assert loader.scalar(text("SELECT pg_backend_pid()")) != outer_pid
        assert now == item.clock.now
        context.binding["config"]["instrument_ids"].append("TEST:must-not-leak")
        context.projection["fake_cash"] = "0"
        assert loader.get(Instrument, item.instrument_id) is None  # Outer seed is uncommitted.
        return item.valuation_input

    monkeypatch.setattr(sources, "PROVIDERS", {item.instrument_id: provider})
    assert load(workspace, item)[1] == (item.price,)
    assert row.binding == original and "fake_cash" not in row.projection


@pytest.mark.parametrize("category", ["calendar", "market", "actions"])
@pytest.mark.parametrize(
    "field,value",
    [
        ("instrument_id", "TEST:OTHER"),
        ("currency", "USD"),
        ("timezone", "Asia/Shanghai"),
        ("data_mode", "real"),
    ],
)
def test_approval_must_match_account_identity_and_fixture_scope(
    workspace, monkeypatch, category, field, value
):
    item = seed(workspace, monkeypatch)
    policy_change(monkeypatch, category, **{field: value})
    assert_unapproved(workspace, item, category)


@pytest.mark.parametrize("category", ["calendar", "market", "actions"])
@pytest.mark.parametrize("boundary", ["valid_through", "max_age", "not_yet_approved"])
def test_approval_expiry_is_exclusive_and_future_approval_not_usable(
    workspace, monkeypatch, category, boundary
):
    item = seed(workspace, monkeypatch)
    if boundary == "valid_through":
        updates = {"valid_through": item.clock.now}
    elif boundary == "not_yet_approved":
        updates = {"approved_at": item.clock.now + timedelta(microseconds=1)}
    else:
        receipt = (
            item.valuation_input.calendar
            if category == "calendar"
            else item.price
            if category == "market"
            else item.valuation_input.actions
        )
        updates = {"max_age": item.clock.now - receipt.recorded_at}
    policy_change(monkeypatch, category, **updates)
    assert_unapproved(workspace, item, category)


@pytest.mark.parametrize("category", ["calendar", "market", "actions"])
def test_duplicate_approvals_cannot_select_a_more_permissive_policy(
    workspace, monkeypatch, category
):
    item = seed(workspace, monkeypatch)
    duplicate = next(value for value in sources.TRUSTED_REGISTRY if value.category == category)
    monkeypatch.setattr(sources, "TRUSTED_REGISTRY", (*sources.TRUSTED_REGISTRY, duplicate))
    assert_unapproved(workspace, item, category)


@pytest.mark.parametrize("category", ["calendar", "market", "actions"])
def test_shared_receipt_approvals_for_other_identity_do_not_conflict(
    workspace, monkeypatch, category
):
    item = seed(workspace, monkeypatch)
    legitimate = next(policy for policy in sources.TRUSTED_REGISTRY if policy.category == category)
    other_identity = replace(legitimate, instrument_id="TEST:OTHER")
    monkeypatch.setattr(sources, "TRUSTED_REGISTRY", (*sources.TRUSTED_REGISTRY, other_identity))
    _, prices, actions, reasons, inputs = load(workspace, item)
    assert prices == (item.price,) and actions == item.valuation_input.actions
    assert reasons == ()
    assert inputs["registry"] == sources.registry_payload(sources.TRUSTED_REGISTRY)


def test_provider_cannot_replace_external_registry_to_self_approve(workspace, monkeypatch):
    item = seed(workspace, monkeypatch)
    legitimate = sources.TRUSTED_REGISTRY
    monkeypatch.setattr(sources, "TRUSTED_REGISTRY", ())

    def provider(*args):
        monkeypatch.setattr(sources, "TRUSTED_REGISTRY", legitimate)
        return item.valuation_input

    monkeypatch.setattr(sources, "PROVIDERS", {item.instrument_id: provider})
    with pytest.raises(sources.SourceRejected, match="VALUATION_CALENDAR_UNAPPROVED"):
        load(workspace, item)


@pytest.mark.parametrize(
    "kind", ["available_after_known", "recorded_after_known", "future_close", "coverage_ended"]
)
def test_calendar_future_or_expired_receipt_cannot_choose_valuation_time(
    workspace, monkeypatch, kind
):
    item = seed(workspace, monkeypatch)
    receipt = item.valuation_input.calendar
    if kind == "available_after_known":
        receipt = replace(
            receipt,
            calendar=replace(
                receipt.calendar, available_at=item.clock.now + timedelta(microseconds=1)
            ),
        )
    elif kind == "recorded_after_known":
        receipt = replace(receipt, recorded_at=item.clock.now + timedelta(microseconds=1))
    elif kind == "coverage_ended":
        through = item.clock.now - timedelta(microseconds=1)
        receipt = replace(
            receipt,
            calendar=replace(
                receipt.calendar,
                covers_through=through,
                sessions=tuple(
                    value for value in receipt.calendar.sessions if value.closes_at <= through
                ),
            ),
        )
    else:
        item.valuation_input = replace(
            item.valuation_input, as_of=item.clock.now + timedelta(microseconds=1)
        )
    change_input(item, monkeypatch, calendar=receipt)
    with pytest.raises(sources.SourceRejected, match="VALUATION_CALENDAR_UNAPPROVED"):
        load(workspace, item)


def test_old_close_cannot_be_reused_after_a_later_session_completed(workspace, monkeypatch):
    item = seed(workspace, monkeypatch)
    receipt = item.valuation_input.calendar
    close = item.valuation_input.as_of
    later = kernel.Session(close + timedelta(minutes=10), close + timedelta(minutes=20))
    sessions = tuple(sorted((*receipt.calendar.sessions, later), key=lambda value: value.opens_at))
    changed = replace(receipt, calendar=replace(receipt.calendar, sessions=sessions))
    change_input(item, monkeypatch, calendar=changed)
    with pytest.raises(sources.SourceRejected, match="VALUATION_CLOSE_MISMATCH"):
        load(workspace, item)


def test_provider_exception_does_not_expose_credentials(workspace, monkeypatch):
    item = seed(workspace, monkeypatch)

    def provider(*args):
        raise RuntimeError("postgresql://secret:password@private.invalid/data")

    monkeypatch.setattr(sources, "PROVIDERS", {item.instrument_id: provider})
    with pytest.raises(sources.SourceRejected) as error:
        load(workspace, item)
    assert str(error.value) == "VALUATION_PROVIDER_UNAVAILABLE"
    assert workspace.scalar(text("SELECT 1")) == 1
