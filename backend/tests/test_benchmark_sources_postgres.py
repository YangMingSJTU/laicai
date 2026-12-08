"""Read-only loader authority and complete immutable snapshot binding."""
# ruff: noqa: F811

from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from benchmark_fixtures import prepare
from resume_fixtures import approve_fixture
from sqlalchemy import text
from test_execution_accounts_postgres import database, workspace  # noqa: F401

from laicai.execution import benchmark_sources, kernel, readiness, replay

pytestmark = pytest.mark.integration


def context(item):
    return SimpleNamespace(
        id="prospective",
        release_id=item.release_id,
        instrument_id=item.instrument_id,
        currency="CNY",
        data_mode="fixture",
        initial_cash=Decimal("100000"),
        created_at=item.clock.now,
        binding={
            "instrument_id": item.instrument_id,
            "currency": "CNY",
            "data_mode": "fixture",
            "subject": {
                "id": item.instrument_id,
                "venue": "TEST",
                "currency": "CNY",
                "timezone": "UTC",
                "data_mode": "fixture",
            },
        },
        binding_hash="",
        revision=0,
        state_hash="",
        projection={},
        archived=False,
    )


def load(session, item):
    return benchmark_sources.load(session, context(item), now=item.clock.now, rules=item.rules)


def test_full_snapshot_and_separate_approval_are_reproducible(workspace, monkeypatch):
    item = prepare(workspace, monkeypatch)
    result = load(workspace, item)
    request, bundle, registry = benchmark_sources.verify_prepared(result)
    assert request.checked_at == item.clock.now and len(bundle.market.samples) == 30
    assert result["reference"]["close"] == "170"
    assert len(registry.approvals) == 4


@pytest.mark.parametrize("after_commit", [False, True])
def test_provider_cannot_write_even_after_calling_session_commit(
    workspace, monkeypatch, after_commit
):
    item = prepare(workspace, monkeypatch)

    def provider(loader, *_):
        if after_commit:
            loader.commit()
        loader.execute(text("CREATE TABLE benchmark_provider_forbidden(value integer)"))
        return item.request, item.bundle, item.snapshot_id

    monkeypatch.setattr(benchmark_sources, "PROVIDERS", {item.instrument_id: provider})
    with pytest.raises(benchmark_sources.SourceRejected, match="STORAGE_UNAVAILABLE"):
        load(workspace, item)
    assert (
        workspace.scalar(text("SELECT to_regclass('public.benchmark_provider_forbidden')")) is None
    )


def test_provider_cannot_self_approve_by_replacing_external_registry(workspace, monkeypatch):
    item = prepare(workspace, monkeypatch)
    monkeypatch.setattr(benchmark_sources, "TRUSTED_REGISTRY", readiness.TrustedRegistry())

    def provider(*_):
        monkeypatch.setattr(benchmark_sources, "TRUSTED_REGISTRY", item.registry)
        return item.request, item.bundle, item.snapshot_id

    monkeypatch.setattr(benchmark_sources, "PROVIDERS", {item.instrument_id: provider})
    with pytest.raises(benchmark_sources.SourceRejected, match="READINESS_BLOCKED"):
        load(workspace, item)


@pytest.mark.parametrize(
    "change",
    ["close", "volume", "count", "calendar", "publication_future", "identity", "approval_expired"],
)
def test_different_or_unavailable_immutable_inputs_never_create_ready_proof(
    workspace, monkeypatch, change
):
    item = prepare(workspace, monkeypatch)
    bundle, request, registry = item.bundle, item.request, item.registry
    if change in ("close", "volume"):
        samples = list(bundle.market.samples)
        samples[-1] = replace(samples[-1], **{change: getattr(samples[-1], change) + 1})
        bundle = replace(bundle, market=replace(bundle.market, samples=tuple(samples)))
    elif change == "count":
        bundle = replace(bundle, market=replace(bundle.market, samples=bundle.market.samples[1:]))
        request = replace(request, history_start=bundle.market.samples[0].opens_at)
    elif change == "calendar":
        calendar = replace(
            bundle.calendar.calendar,
            available_at=bundle.calendar.calendar.available_at - timedelta(seconds=1),
        )
        bundle = replace(bundle, calendar=replace(bundle.calendar, calendar=calendar))
    elif change == "publication_future":
        item.clock.now = item.batch.cutoff
    elif change == "identity":
        request = replace(request, instrument_id="TEST:OTHER")
    else:
        registry = replace(
            registry,
            approvals=tuple(
                replace(entry, valid_through=item.clock.now) for entry in registry.approvals
            ),
        )
    monkeypatch.setattr(benchmark_sources, "TRUSTED_REGISTRY", approve_fixture(registry, bundle))
    monkeypatch.setattr(
        benchmark_sources,
        "PROVIDERS",
        {
            item.instrument_id: lambda *_: (request, bundle, item.snapshot_id),
        },
    )
    with pytest.raises(benchmark_sources.SourceRejected):
        load(workspace, item)


@pytest.mark.parametrize("offset", [-3600, 0, 3600])
def test_split_before_or_at_original_open_cannot_mix_old_reference_units(
    workspace, monkeypatch, offset
):
    item = prepare(workspace, monkeypatch)
    opening = kernel.next_legal_session(item.clock.now, item.calendar)
    split_at = min(opening.opens_at, item.clock.now + timedelta(seconds=offset))
    split = readiness.SplitEvent(
        "split",
        item.instrument_id,
        "CNY",
        split_at,
        item.clock.now - timedelta(days=2),
        Decimal("2"),
    )
    bundle = replace(item.bundle, actions=replace(item.bundle.actions, events=(split,)))
    monkeypatch.setattr(
        benchmark_sources, "TRUSTED_REGISTRY", approve_fixture(item.registry, bundle)
    )
    monkeypatch.setattr(
        benchmark_sources,
        "PROVIDERS",
        {
            item.instrument_id: lambda *_: (item.request, bundle, item.snapshot_id),
        },
    )
    with pytest.raises(benchmark_sources.SourceRejected, match="ACTION_PRICE_UNIT_MISMATCH"):
        load(workspace, item)


def test_provider_receives_detached_context_and_server_overrides_claimed_check_time(
    workspace, monkeypatch
):
    item = prepare(workspace, monkeypatch)
    outer = context(item)
    original_binding = deepcopy(outer.binding)

    def provider(loader, received, *_):
        received.binding["changed"] = True
        return (
            replace(item.request, checked_at=item.clock.now + timedelta(days=20)),
            item.bundle,
            item.snapshot_id,
        )

    monkeypatch.setattr(benchmark_sources, "PROVIDERS", {item.instrument_id: provider})
    proof = benchmark_sources.load(workspace, outer, now=item.clock.now, rules=item.rules)
    assert outer.binding == original_binding
    assert proof["proof"]["checked_at"] == replay.encode(item.clock.now)
