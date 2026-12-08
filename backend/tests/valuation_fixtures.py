"""Explicit synthetic sources for T17A tests; no HTTP/provider auto-approval path."""

from dataclasses import replace
from datetime import timedelta

from sqlalchemy import select
from test_confirmation_accounts_postgres import confirm, mature, receipt
from test_execution_accounts_postgres import key, submit
from test_execution_accounts_postgres import seed as seed_account
from test_snapshot_pipeline import make_batch

from laicai.execution import kernel, valuation, valuation_jobs, valuation_service, valuation_sources
from laicai.market.models import BarRevision, DataSnapshot, SnapshotBar
from laicai.research.pipeline import commit_observation, prepare_batch


def seed(session, monkeypatch, *, mode="complete"):
    item = seed_account(session, monkeypatch)
    item.batch = make_batch(item.instrument_id)
    accepted = submit(session, item) if mode != "cash" else None
    opening = mature(item, monkeypatch)
    if accepted is not None:
        confirm(
            session,
            item,
            accepted,
            None if mode == "pending" else receipt(session, item, opening, price="100"),
        )
    delta = opening.closes_at - item.batch.bars[-1].completed_at
    days = opening.closes_at.date() - item.batch.decision_date
    calendar = item.batch.calendar.model_copy(
        update={
            "timezone": "UTC",
            "covered_start": item.batch.calendar.covered_start + days,
            "covered_end": item.batch.calendar.covered_end + days,
            "as_of": item.batch.calendar.as_of + delta,
            "sessions": tuple(
                s.model_copy(
                    update={
                        "trading_date": s.trading_date + days,
                        "close_at": s.close_at + delta,
                    }
                )
                for s in item.batch.calendar.sessions
            ),
        }
    )
    item.valuation_batch = item.batch.model_copy(
        update={
            "decision_date": opening.closes_at.date(),
            "cutoff": opening.closes_at + timedelta(hours=1),
            "calendar": calendar,
            "source": item.batch.source.model_copy(
                update={
                    "reviewed_at": item.batch.source.reviewed_at + delta,
                    "covered_start": item.batch.source.covered_start + days,
                    "covered_end": item.batch.source.covered_end + days,
                }
            ),
            "bars": tuple(
                b.model_copy(
                    update={
                        "trading_date": b.trading_date + days,
                        "completed_at": b.completed_at + delta,
                        "received_at": b.completed_at + delta + timedelta(minutes=2),
                    }
                )
                for b in item.batch.bars
            ),
        }
    )
    observation = commit_observation(
        session,
        prepare_batch(item.valuation_batch),
        run_id=key(),
        attempt=1,
        observed_at=item.valuation_batch.cutoff + timedelta(seconds=1),
    )
    snapshot = session.get(DataSnapshot, observation.snapshot_id)
    bar = session.scalar(
        select(BarRevision)
        .join(SnapshotBar, SnapshotBar.bar_id == BarRevision.id)
        .where(SnapshotBar.snapshot_id == snapshot.id)
        .order_by(SnapshotBar.position.desc())
        .limit(1)
    )
    item.clock.now = item.valuation_batch.cutoff + timedelta(seconds=2)
    monkeypatch.setattr(valuation_service, "utc_now", lambda: item.clock.now)
    monkeypatch.setattr(valuation_jobs, "utc_now", lambda: item.clock.now)
    calendar_receipt = valuation_sources.CalendarReceipt(
        "fixture-valuation-calendar", "c" * 64, item.calendar, item.calendar.available_at, "UTC"
    )
    price = valuation.PriceReceipt(
        bar.source_id,
        snapshot.id,
        bar.id,
        snapshot.input_hash,
        kernel.Price(
            item.instrument_id,
            bar.currency,
            bar.close,
            bar.completed_at,
            bar.source_published_at or bar.received_at,
            "raw",
        ),
        bar.received_at,
    )
    actions = valuation.ActionCoverage(
        "fixture-valuation-actions",
        "d" * 64,
        item.instrument_id,
        bar.currency,
        item.calendar.covers_from,
        item.calendar.covers_through,
        item.clock.now - timedelta(seconds=1),
        item.clock.now - timedelta(seconds=1),
        True,
        (),
    )
    item.valuation_input = valuation_sources.ValuationInput(
        opening.closes_at,
        calendar_receipt,
        () if mode in ("missing", "cash") else (price,),
        actions,
    )
    item.price = price
    approve(item, monkeypatch)
    return item


def approve(item, monkeypatch):
    supplied = item.valuation_input
    entries = [("calendar", supplied.calendar), *[("market", p) for p in supplied.prices]]
    if supplied.actions is not None:
        entries.append(("actions", supplied.actions))
    policy = tuple(
        valuation_sources.Approval(
            category,
            value.source_id,
            valuation_sources.input_digest(value),
            item.instrument_id,
            "CNY",
            "UTC",
            "fixture",
            item.clock.now - timedelta(seconds=1),
            item.calendar.covers_from,
            item.calendar.covers_through + timedelta(days=10),
            timedelta(days=365),
        )
        for category, value in entries
    )
    monkeypatch.setattr(valuation_sources, "TRUSTED_REGISTRY", policy)
    monkeypatch.setattr(valuation_sources, "PROVIDERS", {item.instrument_id: lambda *_: supplied})
    return policy


def change_input(item, monkeypatch, **changes):
    item.valuation_input = replace(item.valuation_input, **changes)
    return approve(item, monkeypatch)
