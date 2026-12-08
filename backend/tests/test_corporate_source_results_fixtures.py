"""Detached TEST corporate phases with real source gates, commands and replay.

No database, provider, process, patched calculation or mutable cursor is used.
The captured business clock deliberately permits all four phases at one instant.
"""

from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace as Row

from test_confirmation_source_results_fixtures import (
    _command,
    _fact,
    _response,
    fixture_benchmark,
)
from test_confirmation_source_results_fixtures import fixture_case as confirmation_case
from test_execution_readiness import inputs

from laicai.execution import (
    accounts,
    benchmark_service,
    corporate_actions,
    corporate_service,
    corporate_sources,
    kernel,
    readiness,
    replay,
)
from laicai.execution.corporate_models import SimulationActionEvidence
from laicai.platform.corporate_source_contract import CorporateSourceEvent

D = Decimal


def _receipt(row, identity, actions, anchor, checked):
    """Seal a complete, independently approved synthetic source at its own clock."""
    _, sample, registry = inputs()
    proof = replace(
        sample.actions.proof,
        evidence_id=replay.digest({"account": row.id, "source": "corporate-result"}),
        instrument_id=row.instrument_id,
        venue=identity.venue,
        currency=row.currency,
        data_mode=row.data_mode,
        covered_from=row.created_at - timedelta(days=1),
        covered_through=checked + timedelta(days=30),
        as_of=anchor + timedelta(seconds=6),
        available_at=anchor + timedelta(seconds=7),
        recorded_at=anchor + timedelta(seconds=8),
    )
    evidence = replace(sample.actions, proof=proof, events=actions)
    original = next(value for value in registry.approvals if value.category == "actions")
    approval = replace(
        original,
        instrument_id=row.instrument_id,
        venue=identity.venue,
        currency=row.currency,
        timezone=identity.timezone,
        data_mode=row.data_mode,
        approved_at=anchor + timedelta(seconds=9),
        valid_from=proof.covered_from,
        valid_through=proof.covered_through,
        max_age=timedelta(days=30),
        normalized_payload_hash=readiness.evidence_digest(evidence),
    )
    frozen_registry = readiness.TrustedRegistry((approval,), registry.known_cases)
    finalizations = tuple(
        corporate_sources.Finalization(
            event.action_id,
            corporate_actions.terms_hash(event),
            event.available_at,
            event.pay_at if isinstance(event, kernel.Dividend) else None,
        )
        for event in actions
    )
    supplied = corporate_sources.CorporateInput(evidence, finalizations)
    final_approvals = (
        corporate_sources.FinalizationApproval(
            corporate_sources.input_digest(supplied),
            proof.source_id,
            row.instrument_id,
            row.currency,
            anchor + timedelta(seconds=9),
            proof.covered_from,
            proof.covered_through,
        ),
    )
    validated, payload = corporate_sources.validate(
        supplied,
        row=row,
        identity=identity,
        now=checked,
        registry=frozen_registry,
        finalization_approvals=final_approvals,
    )
    assert validated == supplied
    input_hash = replay.digest(payload)
    receipt = SimulationActionEvidence(
        id=replay.digest({"account_id": row.id, "input_hash": input_hash}),
        account_id=row.id,
        input_hash=input_hash,
        payload=payload,
        **{
            name: getattr(proof, name)
            for name in (
                "instrument_id",
                "currency",
                "source_id",
                "data_mode",
                "covered_from",
                "covered_through",
                "available_at",
                "recorded_at",
            )
        },
    )
    corporate_service._validate_receipt(row, receipt)
    return receipt, supplied, frozen_registry, final_approvals


def fixture_case(*, phases=4, cash=False, benchmark=False):
    """Build H2..H6 after record/accrue/pay/split, or a cash-only ready H0.

    Every noncash phase is already economically due at the same captured check.
    ``phases < 4`` therefore represents genuine remaining work, not future work.
    Cash mode has explicitly approved empty coverage; paired cash is unsupported.
    The benchmark base keeps its original plan, authority and historical clocks.
    """
    if (
        type(phases) is not int
        or not 0 <= phases <= 4
        or type(cash) is not bool
        or type(benchmark) is not bool
        or cash
        and benchmark
    ):
        raise ValueError("Choose valid detached corporate phases or one cash-only account")
    base = fixture_benchmark() if benchmark else confirmation_case("new")
    values = dict(vars(base))
    row, initial = base.row, base.initial
    facts, commands, openings = list(base.facts), list(base.commands), list(base.openings)
    if cash:
        facts, openings = [], []
        commands = [value for value in commands if value.operation == "open"]
    current = replay.replay(initial, [accounts.fact_dict(value) for value in facts])
    anchor = base.current.events[-1].booked_at
    source_checked = anchor + timedelta(seconds=10)
    identity = Row(
        id=row.instrument_id,
        venue="TEST",
        currency=row.currency,
        timezone="UTC",
    )
    dividend = kernel.Dividend(
        "source-result-dividend",
        row.instrument_id,
        row.currency,
        anchor + timedelta(seconds=2),
        anchor + timedelta(seconds=3),
        anchor + timedelta(seconds=4),
        anchor + timedelta(seconds=1),
        D("1"),
        D("0.1"),
        D("0.01"),
    )
    split = readiness.SplitEvent(
        "source-result-split",
        row.instrument_id,
        row.currency,
        anchor + timedelta(seconds=5),
        anchor + timedelta(seconds=1),
        D("2"),
    )
    actions = () if cash else (dividend, split)
    receipt, supplied, frozen_registry, final_approvals = _receipt(
        row, identity, actions, anchor, source_checked
    )
    stages = (
        ()
        if cash
        else (
            (dividend, "record"),
            (dividend, "accrue"),
            (dividend, "pay"),
            (split, "split"),
        )
    )
    action_facts, action_commands = [], []
    for event, phase in stages[:phases]:
        terms = corporate_actions.terms_hash(event)
        key = "action:" + replay.digest(
            {"account": row.id, "action": event.action_id, "phase": phase, "terms": terms}
        )
        payload = corporate_service.phase_payload(receipt, event, phase)
        current, fact = _fact(
            current,
            "action",
            payload,
            key=key,
            at=source_checked,
            sequence=len(facts) + 1,
        )
        facts.append(fact)
        action_facts.append(fact)
        more = len(action_facts) < len(stages)
        command = _command(
            key,
            "action",
            {
                "account_id": row.id,
                "action_key": event.action_id,
                "phase": phase,
                "terms_hash": terms,
                "test_scope": True,
            },
            {**_response(row, current, len(facts), source_checked), "more_due": more},
        )
        commands.append(command)
        action_commands.append(command)
    row = Row(
        **{
            **vars(row),
            "revision": len(facts),
            "state_hash": replay.account_hash(current),
            "projection": accounts._cache(current, False),
        }
    )
    remaining = stages[phases:]
    selected = corporate_service._choose(current, actions, facts, source_checked)
    assert selected == (remaining[0] if remaining else None)
    assert corporate_actions.coverage_status(current, actions) == []
    assert replay.replay(initial, [accounts.fact_dict(value) for value in facts]) == current
    if benchmark:
        assert benchmark_service.verify_pair(base.pair, base.owner, row, facts) == base.plan
    context = {
        "account_id": row.id,
        "visible_account_id": base.owner.id if benchmark else row.id,
        "account_role": row.role,
        "binding_hash": row.binding_hash,
        "pair_id": base.pair.id if benchmark else None,
        "instrument_id": row.instrument_id,
        "currency": row.currency,
        "data_mode": row.data_mode,
        "venue": identity.venue,
        "timezone": identity.timezone,
        "head_revision": row.revision,
        "head_state_hash": row.state_hash,
        "head_fact_id": facts[-1].id if facts else None,
    }
    job = {
        "account_id": row.id,
        "status": "waiting" if remaining else "ready",
        "reason_code": None,
        "last_seen_revision": row.revision,
        "last_input_hash": receipt.input_hash,
        "last_checked_at": source_checked,
        "next_check_at": source_checked + timedelta(minutes=1 if remaining else 15),
    }
    times = Row(
        **{
            **vars(base.source_times),
            "source_checked_at": source_checked,
            "captured_at": source_checked + timedelta(seconds=1),
            "checked_at": source_checked + timedelta(seconds=2),
        }
    )
    source = {
        "id": 3,
        "contract": "platform-corporate-source/v1",
        "source_relation": "action_jobs",
        "run_id": row.id,
        "captured_at": times.captured_at,
        "operation": "insert",
        "before": None,
        "after": deepcopy(job),
        "context": deepcopy(context),
    }
    CorporateSourceEvent.model_validate(source)
    values.update(
        base=base,
        row=row,
        initial=initial,
        current=current,
        facts=facts,
        commands=commands,
        openings=openings,
        evidence=openings[0] if openings else None,
        opening=openings[0] if openings else None,
        command=commands[-1],
        submit_fact=facts[0] if facts else None,
        owner=getattr(base, "owner", None),
        pair=getattr(base, "pair", None),
        identity=identity,
        actions=actions,
        dividend=dividend if actions else None,
        split=split if actions else None,
        phases=phases,
        remaining=remaining,
        action_facts=action_facts,
        action_commands=action_commands,
        receipts=[receipt],
        current_receipt=receipt,
        corporate_input=supplied,
        corporate_registry=frozen_registry,
        corporate_final_approvals=final_approvals,
        context=context,
        source=source,
        events=[source],
        job=job,
        run_id=row.id,
        source_times=times,
        source_checked=source_checked,
        source_checked_at=source_checked,
        checked_at=times.checked_at,
    )
    return Row(**values)
