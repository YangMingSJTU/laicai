"""Detached, genuinely calculated TEST valuation and immutable-source builders.

No database, provider, process, job writer or patched calculation is used. The
older-prefix case keeps a real later financial reservation, not an archive noop.
"""

from copy import deepcopy
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace as Row
from uuid import uuid4

from test_confirmation_source_results_fixtures import fixture_benchmark
from test_confirmation_source_results_fixtures import fixture_case as confirmation_case

from laicai.execution import (
    accounts,
    kernel,
    replay,
    valuation,
    valuation_service,
    valuation_sources,
)
from laicai.execution.resume_gate import registry_payload
from laicai.market.models import BarRevision, DataSnapshot, Observation, SnapshotBar
from laicai.research import pipeline

D = Decimal


def _market(row, as_of, calendar_receipt):
    """Rows satisfy the actual immutable membership/publication matching gate."""
    source_id = "fixture-valuation-source-close/v1"
    received, cutoff = as_of + timedelta(seconds=1), as_of + timedelta(seconds=2)
    content = {
        "instrument_id": row.instrument_id,
        "as_of": replay.encode(as_of),
        "source_id": source_id,
        "close": "11",
    }
    content_hash = replay.digest(content)
    bar = Row(
        id=replay.digest({"bar": content_hash}),
        instrument_id=row.instrument_id,
        trading_date=as_of.date(),
        data_mode="fixture",
        open=D("11"),
        high=D("11"),
        low=D("11"),
        close=D("11"),
        volume=D("100000"),
        turnover=D("1100000"),
        source_id=source_id,
        source_evidence={"fixture": True},
        normalization_version="fixture-valuation/v1",
        price_basis="unadjusted",
        currency=row.currency,
        volume_unit="shares",
        raw_hash=replay.digest({"raw": content}),
        content_hash=content_hash,
        received_at=received,
        completed_at=as_of,
        source_published_at=as_of,
        revises_id=None,
    )
    input_hash = replay.digest(
        {"bars": [bar.id], "calendar": calendar_receipt.input_hash, "instrument": row.instrument_id}
    )
    snapshot = Row(
        id=pipeline.digest({"input_hash": input_hash, "cutoff": pipeline.utc_string(cutoff)}),
        instrument_id=row.instrument_id,
        calendar_id=calendar_receipt.input_hash,
        data_mode="fixture",
        decision_date=as_of.date(),
        cutoff=cutoff,
        input_hash=input_hash,
        quality={"status": "valid", "sample_count": 1},
    )
    member = Row(snapshot_id=snapshot.id, position=0, bar_id=bar.id)
    publication = Row(
        id=replay.digest({"snapshot": snapshot.id, "kind": "formal"}),
        sequence=1,
        snapshot_id=snapshot.id,
        instrument_id=row.instrument_id,
        input_hash=input_hash,
        observed_at=as_of + timedelta(seconds=3),
        decision_date=as_of.date(),
        strategy_version_id=pipeline.STRATEGY_ID,
        kind="formal",
        status="bullish",
        reason_code=None,
        ma5=None,
        ma20=None,
        run_id=str(uuid4()),
        attempt=1,
        revises_id=None,
    )
    price = valuation.PriceReceipt(
        source_id,
        snapshot.id,
        bar.id,
        input_hash,
        kernel.Price(row.instrument_id, row.currency, D("11"), as_of, as_of, "raw"),
        received,
    )
    rows = {
        (BarRevision, bar.id): bar,
        (DataSnapshot, snapshot.id): snapshot,
        (SnapshotBar, (snapshot.id, member.position)): member,
        (Observation, publication.id): publication,
    }
    return Row(
        price=price, bar=bar, snapshot=snapshot, member=member, publication=publication, rows=rows
    )


def fixture_case(*, cash=False, benchmark=False, older_prefix=False):
    """Build priced R2, cash R0, paired benchmark R2, or financial R0/H1.

    Optional modes are mutually exclusive. ``older_prefix`` keeps its original
    submit fact after the saved as-of and knowledge times, then captures H1.
    """
    if (
        any(type(value) is not bool for value in (cash, benchmark, older_prefix))
        or sum((cash, benchmark, older_prefix)) > 1
    ):
        raise ValueError("Choose one detached valuation fixture mode")
    base = fixture_benchmark() if benchmark else confirmation_case("new")
    values = dict(vars(base))
    initial = base.initial
    row, facts, commands = base.row, list(base.facts), list(base.commands)
    openings = list(base.openings)
    if cash:
        facts, openings = [], []
        commands = [command for command in commands if command.operation == "open"]
    elif older_prefix:
        facts, openings = facts[:1], []
        commands = [
            command
            for command in commands
            if command.operation == "open" or command.key == facts[0].command_key
        ]
    current = replay.replay(initial, [accounts.fact_dict(fact) for fact in facts])
    row = Row(
        **{
            **vars(row),
            "revision": len(facts),
            "state_hash": replay.account_hash(current),
            "projection": accounts._cache(current, False),
        }
    )
    if older_prefix:
        as_of = initial.created_at
        known_at = as_of + timedelta(seconds=10)
        calendar = kernel.Calendar(
            (
                kernel.Session(as_of - timedelta(hours=1), as_of),
                base.calendar.sessions[0],
            ),
            as_of - timedelta(days=2),
            base.calendar.covers_through,
            as_of - timedelta(days=3),
        )
    else:
        as_of = (
            current.orders[0].session.closes_at if facts else base.calendar.sessions[0].closes_at
        )
        known_at = as_of + timedelta(seconds=10)
        calendar = base.calendar
    recorded_at = known_at + timedelta(seconds=1)
    source_checked = (
        facts[0].processed_at + timedelta(seconds=10)
        if older_prefix
        else recorded_at + timedelta(seconds=1)
    )
    times = Row(
        created_at=initial.created_at,
        as_of=as_of,
        known_at=known_at,
        recorded_at=recorded_at,
        source_checked_at=source_checked,
        captured_at=source_checked + timedelta(seconds=1),
        checked_at=source_checked + timedelta(seconds=2),
    )
    identity = Row(
        id=row.instrument_id,
        symbol=row.instrument_id.partition(":")[2],
        venue="TEST",
        name="Detached valuation TEST identity",
        asset_type="stock",
        currency=row.currency,
        timezone="UTC",
        verification_status="fixture",
        capabilities={},
    )
    calendar_receipt = valuation_sources.CalendarReceipt(
        "fixture-valuation-source-calendar/v1",
        replay.digest(replay.encode(calendar)),
        calendar,
        calendar.available_at,
        identity.timezone,
    )
    selected, revision, last_fact_id, last_fact_at = valuation.select_state(
        initial,
        [{"id": fact.id, **accounts.fact_dict(fact)} for fact in facts],
        as_of=as_of,
        known_at=known_at,
    )
    market = None
    prices, actions = (), None
    if kernel.project(selected).position(row.instrument_id).quantity:
        market = _market(row, as_of, calendar_receipt)
        prices = (market.price,)
        actions = valuation.ActionCoverage(
            "fixture-valuation-source-actions/v1",
            replay.digest({"instrument": row.instrument_id, "events": []}),
            row.instrument_id,
            row.currency,
            initial.created_at,
            calendar.covers_through,
            as_of + timedelta(seconds=1),
            as_of + timedelta(seconds=2),
            True,
            (),
        )
    supplied = valuation_sources.ValuationInput(as_of, calendar_receipt, prices, actions)
    receipts = [("calendar", calendar_receipt)]
    receipts.extend(("market", price) for price in prices)
    if actions is not None:
        receipts.append(("actions", actions))
    registry = tuple(
        valuation_sources.Approval(
            category,
            receipt.source_id,
            valuation_sources.input_digest(receipt),
            row.instrument_id,
            row.currency,
            identity.timezone,
            "fixture",
            initial.created_at - timedelta(days=1),
            calendar.covers_from,
            calendar.covers_through,
            timedelta(days=30),
        )
        for category, receipt in receipts
    )
    assert all(
        valuation_sources._approved(registry, category, receipt, identity, as_of, known_at)
        for category, receipt in receipts
    )
    inputs = {
        "contract": "valuation-input/v1",
        "supplied": replay.encode(supplied),
        "registry": registry_payload(registry),
        "accepted_prices": replay.encode(prices),
        "accepted_actions": replay.encode(actions),
        "reasons": [],
    }
    state_hash, runtime = replay.account_hash(selected), valuation_service.manifest()
    input_hash, manifest_hash = replay.digest(inputs), replay.digest(runtime)
    identifier = replay.digest(
        valuation_service._identity(row, revision, state_hash, as_of, input_hash, manifest_hash)
    )
    payload = valuation.evaluate(
        selected,
        instrument_id=row.instrument_id,
        revision=revision,
        state_hash=state_hash,
        binding_hash=row.binding_hash,
        last_fact_at=last_fact_at,
        as_of=as_of,
        known_at=known_at,
        prices=prices,
        actions=actions,
    )
    payload = {
        **payload,
        "report_id": identifier,
        "data_mode": "fixture",
        "published_at": replay.encode(recorded_at),
    }
    report = Row(
        id=identifier,
        sequence=1,
        account_id=row.id,
        account_revision=revision,
        state_hash=state_hash,
        binding_hash=row.binding_hash,
        last_fact_id=last_fact_id,
        as_of=as_of,
        known_at=known_at,
        recorded_at=recorded_at,
        account_payload=replay.account_payload(selected),
        inputs=inputs,
        input_hash=input_hash,
        manifest=runtime,
        manifest_hash=manifest_hash,
        payload=payload,
        payload_hash=replay.digest(payload),
        status=payload["status"],
    )
    assert report.status == "complete"
    assert valuation_service.verify_report(row, report, facts=facts) == payload
    if older_prefix:
        assert revision == 0 < row.revision == 1
        assert known_at < facts[0].processed_at < source_checked
        assert kernel.project(current).frozen > 0 == kernel.project(selected).frozen
        checked_state = valuation.select_state(
            initial,
            [{"id": fact.id, **accounts.fact_dict(fact)} for fact in facts],
            as_of=as_of,
            known_at=source_checked,
        )
        assert checked_state[0] == selected and checked_state[1] == revision
    context = {
        "account_id": row.id,
        "visible_account_id": base.owner.id if benchmark else row.id,
        "account_role": row.role,
        "binding_hash": row.binding_hash,
        "pair_id": base.pair.id if benchmark else None,
        "instrument_id": row.instrument_id,
        "currency": row.currency,
        "data_mode": "fixture",
        "head_revision": row.revision,
        "head_state_hash": row.state_hash,
        "head_fact_id": facts[-1].id if facts else None,
    }
    job = {
        "account_id": row.id,
        "status": "ready",
        "reason_code": None,
        "last_seen_revision": row.revision,
        "last_input_hash": input_hash,
        "last_report_id": identifier,
        "last_checked_at": source_checked,
        "next_check_at": source_checked + timedelta(minutes=15),
    }
    source = {
        "id": 3,
        "contract": "platform-valuation-source/v1",
        "source_relation": "valuation_jobs",
        "run_id": row.id,
        "captured_at": times.captured_at,
        "operation": "insert",
        "before": None,
        "after": deepcopy(job),
        "context": deepcopy(context),
    }
    values.update(
        row=row,
        facts=facts,
        commands=commands,
        openings=openings,
        evidence=openings[0] if openings else None,
        opening=openings[0] if openings else None,
        command=commands[-1],
        submit_fact=facts[0] if facts else None,
        current=current,
        selected=selected,
        report=report,
        report_revision=revision,
        identity=identity,
        context=context,
        events=[source],
        source=source,
        job=job,
        run_id=row.id,
        source_times=times,
        source_checked=source_checked,
        source_checked_at=source_checked,
        checked_at=times.checked_at,
        calendar=calendar,
        execution_calendar=base.calendar,
        calendar_receipt=calendar_receipt,
        valuation_input=supplied,
        registry=registry,
        prices=prices,
        actions=actions,
        market_rows=market.rows if market else {},
        bar=market.bar if market else None,
        snapshot=market.snapshot if market else None,
        member=market.member if market else None,
        publication=market.publication if market else None,
    )
    return Row(**values)
