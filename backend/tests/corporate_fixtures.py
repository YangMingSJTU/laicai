"""Explicit synthetic approvals for action tests, never loaded by the application."""

from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

from test_execution_readiness import inputs
from valuation_fixtures import seed as seed_valuation

from laicai.execution import (
    corporate_actions,
    corporate_jobs,
    corporate_service,
    corporate_sources,
    kernel,
    readiness,
)


def seed(session, monkeypatch, *, mode="complete", paid=True, split=False):
    item = seed_valuation(session, monkeypatch, mode=mode)
    now = item.clock.now
    dividend = kernel.Dividend(
        "dividend-one",
        item.instrument_id,
        "CNY",
        now - timedelta(minutes=40),
        now - timedelta(minutes=30),
        now - timedelta(minutes=20),
        now - timedelta(days=1),
        Decimal("1"),
        Decimal("0.1"),
        Decimal("0.01"),
    )
    item.actions = (dividend,)
    if split:
        item.actions += (
            readiness.SplitEvent(
                "split-one",
                item.instrument_id,
                "CNY",
                now - timedelta(minutes=10),
                now - timedelta(days=1),
                Decimal("2"),
            ),
        )
    monkeypatch.setattr(corporate_service, "utc_now", lambda: item.clock.now)
    monkeypatch.setattr(corporate_jobs, "utc_now", lambda: item.clock.now)
    install(item, monkeypatch, paid=paid)
    return item


def install(item, monkeypatch, *, paid=True):
    _, sample, registry = inputs()
    now = item.clock.now
    proof = replace(
        sample.actions.proof,
        instrument_id=item.instrument_id,
        covered_from=item.calendar.covers_from,
        covered_through=now + timedelta(days=30),
        as_of=now - timedelta(seconds=2),
        available_at=now - timedelta(seconds=1),
        recorded_at=now - timedelta(seconds=1),
    )
    action_evidence = replace(sample.actions, proof=proof, events=item.actions)
    original = next(entry for entry in registry.approvals if entry.category == "actions")
    approval = replace(
        original,
        instrument_id=item.instrument_id,
        approved_at=now - timedelta(hours=1),
        valid_from=item.calendar.covers_from,
        valid_through=now + timedelta(days=30),
        normalized_payload_hash=readiness.evidence_digest(action_evidence),
        max_age=timedelta(days=30),
    )
    item.corporate_registry = readiness.TrustedRegistry((approval,), registry.known_cases)
    finals = tuple(
        corporate_sources.Finalization(
            action.action_id,
            corporate_actions.terms_hash(action),
            action.available_at,
            action.pay_at
            if paid and isinstance(action, kernel.Dividend) and action.pay_at < proof.available_at
            else None,
        )
        for action in item.actions
    )
    item.corporate_input = corporate_sources.CorporateInput(action_evidence, finals)
    item.corporate_final_approvals = (
        corporate_sources.FinalizationApproval(
            corporate_sources.input_digest(item.corporate_input),
            proof.source_id,
            item.instrument_id,
            "CNY",
            now - timedelta(hours=1),
            item.calendar.covers_from,
            now + timedelta(days=30),
        ),
    )
    monkeypatch.setattr(corporate_sources, "TRUSTED_REGISTRY", item.corporate_registry)
    monkeypatch.setattr(corporate_sources, "FINALIZATION_APPROVALS", item.corporate_final_approvals)
    monkeypatch.setattr(
        corporate_sources, "PROVIDERS", {item.instrument_id: lambda *_: item.corporate_input}
    )
    return item.corporate_input


def drain(session, item, limit=8):
    for _ in range(limit):
        result = corporate_service.refresh(session, item.account_id, test_scope=True)
        if not result["more_due"]:
            return result
    raise AssertionError("action drain exceeded fixture limit")
