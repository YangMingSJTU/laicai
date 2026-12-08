"""Explicit two-currency TEST inputs; never imported by the application.

Only ``historical_clock`` changes a clock, and only while preparing retained
synthetic history. Confirmation, valuation, reporting and HTTP reads use UTC.
There is no Worker, external data, real-market rule or approval in this helper.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime, time, timedelta
from decimal import ROUND_FLOOR, Decimal
from types import MappingProxyType
from unittest.mock import patch
from uuid import uuid4

from resume_fixtures import approve_fixture, fixture_inputs, fixture_rules
from sqlalchemy import text

from laicai.execution import (
    accounts,
    benchmark_sources,
    corporate_sources,
    kernel,
    readiness,
    replay,
    valuation,
    valuation_sources,
)
from laicai.market.schemas import Capability, InstrumentSummary
from laicai.research.pipeline import (
    BarInput,
    CalendarInput,
    CalendarSession,
    ObservationBatch,
    SourceEvidence,
    digest,
)
from laicai.research.strategies import service as strategies
from laicai.research.strategies.schemas import CreateDraft, RevisionCommand, StrategyConfig

MARKER = "synthetic:account-matrix/no-external-data-or-real-trading-rules"
CURRENCIES = ("CNY", "USD")
ALGORITHMS = ("dual-ma", "price-momentum")
MATRIX_KEYS = tuple(
    f"{currency}-{algorithm}" for algorithm in ALGORITHMS for currency in CURRENCIES
)


@dataclass(frozen=True)
class CurrencyFrame:
    identity: InstrumentSummary
    rules: kernel.Rules
    calendar: kernel.Calendar
    initial_batch: ObservationBatch
    formal_batch: ObservationBatch
    valuation_batch: ObservationBatch
    initial_cash: Decimal
    execution_price: Decimal
    final_price: Decimal
    last_close: datetime


def frames(now: datetime, *, token: str | None = None) -> tuple[CurrencyFrame, ...]:
    """One future opportunity and one completed post-opening session per pair.

    The initial publication is backfill, not an effective formal observation.
    Consequently the later same-day formal seal is genuinely after account
    creation, rather than being deduplicated to an older, ineligible snapshot.
    """
    if not isinstance(now, datetime) or now.utcoffset() is None:
        raise ValueError("MATRIX_CLOCK_INVALID")
    now = now.astimezone(UTC)
    token = token or uuid4().hex.upper()
    if len(token) != 32 or any(char not in "0123456789ABCDEF" for char in token):
        raise ValueError("MATRIX_TOKEN_INVALID")
    last = (now - timedelta(days=1)).replace(hour=15, minute=0, second=0, microsecond=0)
    decision = last - timedelta(days=1)
    first = decision - timedelta(days=20)
    future = (now + timedelta(days=2)).replace(hour=15, minute=0, second=0, microsecond=0)
    sessions = tuple(
        CalendarSession(trading_date=close.date(), close_at=close)
        for close in (*(first + timedelta(days=index) for index in range(22)), future)
    )
    result = []
    for currency in CURRENCIES:
        identifier = f"TEST:MATRIX_{currency}_{token[:20]}"
        identity = InstrumentSummary(
            id=identifier,
            symbol=identifier.removeprefix("TEST:"),
            venue="TEST",
            name=f"{currency} 独立账户验收 ETF（合成）",
            asset_type="etf",
            currency=currency,
            timezone="UTC",
            verification_status="fixture",
            capabilities={
                category: Capability(
                    status="available" if category == "research" else "disabled",
                    reason_code="SYNTHETIC_ACCOUNT_MATRIX",
                    reason="独立测试币种与合成日历，不代表真实证券、交易规则或收益。",
                )
                for category in ("daily_bars", "profile", "distributions", "research", "simulation")
            },
        )
        calendar_input = CalendarInput(
            calendar_id=f"matrix-calendar-{currency}-{token}",
            evidence_hash=digest([MARKER, "calendar", identifier]),
            venue="TEST",
            timezone="UTC",
            covered_start=first.date(),
            covered_end=future.date(),
            as_of=first - timedelta(days=1),
            verified=True,
            sessions=sessions,
            evidence_refs=(MARKER, "synthetic:explicit-daily-sessions-not-exchange-days"),
        )
        calendar = kernel.Calendar(
            tuple(
                kernel.Session(item.close_at - timedelta(hours=6), item.close_at)
                for item in sessions
            ),
            datetime.combine(first.date(), time.min, UTC),
            datetime.combine(future.date(), time.max, UTC),
            calendar_input.as_of,
        )
        source = SourceEvidence(
            source_id=f"matrix-market-{currency}-{token}",
            evidence_hash=digest([MARKER, "market", identifier]),
            reviewed_at=calendar_input.as_of,
            covered_start=calendar_input.covered_start,
            covered_end=calendar_input.covered_end,
            normalization_version="synthetic-account-matrix/v1",
            currency=currency,
            evidence_refs=(MARKER,),
        )
        base = Decimal("100") if currency == "CNY" else Decimal("10")
        bars = tuple(
            BarInput(
                trading_date=item.trading_date,
                open=base + index,
                high=base + index + 1,
                low=base + index - 1,
                close=base + index,
                volume=Decimal("100000"),
                turnover=(base + index) * 100000,
                completed_at=item.close_at,
                received_at=item.close_at + timedelta(minutes=1),
                raw_hash=digest([MARKER, identifier, index, str(base + index)]),
            )
            for index, item in enumerate(sessions[:21])
        )
        initial = ObservationBatch(
            instrument_id=identifier,
            data_mode="fixture",
            kind="backfill",
            decision_date=decision.date(),
            cutoff=decision + timedelta(minutes=2),
            source=source,
            calendar=calendar_input,
            bars=bars,
        )
        final_price = Decimal("125") if currency == "CNY" else Decimal("32")
        last_bar = bars[-1].model_copy(
            update={
                "trading_date": last.date(),
                "open": final_price,
                "high": final_price + 1,
                "low": final_price - 1,
                "close": final_price,
                "turnover": final_price * 100000,
                "completed_at": last,
                "received_at": last + timedelta(minutes=1),
                "raw_hash": digest([MARKER, identifier, "valuation", str(final_price)]),
            }
        )
        result.append(
            CurrencyFrame(
                identity,
                replace(fixture_rules(), currency=currency),
                calendar,
                initial,
                initial.model_copy(
                    update={"kind": "formal", "cutoff": decision + timedelta(minutes=35)}
                ),
                initial.model_copy(
                    update={
                        "decision_date": last.date(),
                        "cutoff": last + timedelta(minutes=5),
                        "bars": (*bars, last_bar),
                    }
                ),
                Decimal("100000") if currency == "CNY" else Decimal("20000"),
                Decimal("100") if currency == "CNY" else Decimal("29"),
                final_price,
                last,
            )
        )
    return tuple(result)


def config_for(frame: CurrencyFrame, algorithm: str) -> StrategyConfig:
    if algorithm not in ALGORITHMS:
        raise ValueError("MATRIX_ALGORITHM_INVALID")
    template = next(item for item in strategies.templates() if item["id"] == algorithm)
    return StrategyConfig.model_validate(
        {
            **template["default_config"],
            "name": f"矩阵 {frame.identity.currency} · {template['name']}",
            "hypothesis": "TEST 专库独立发布与账本隔离，不代表真实市场收益或自动账户接线。",
            "instrument_ids": [frame.identity.id],
            "risk": {
                "max_position_weight": "0.9" if algorithm == "dual-ma" else "0.4",
                "min_cash_weight": "0.1" if algorithm == "dual-ma" else "0.6",
            },
        }
    )


def publish(session, frame: CurrencyFrame, algorithm: str) -> dict:
    config = config_for(frame, algorithm)
    draft = strategies.create_draft(
        session, CreateDraft(config=config, idempotency_key=key("draft"))
    )
    checked = strategies.validate_draft(
        session, draft["id"], RevisionCommand(expected_revision=1, idempotency_key=key("validate"))
    )
    if checked["status"] != "validated":
        raise RuntimeError("MATRIX_DRAFT_REJECTED")
    return strategies.publish_draft(
        session, draft["id"], RevisionCommand(expected_revision=1, idempotency_key=key("publish"))
    )


def key(stage: str) -> str:
    return f"matrix-{stage}-{uuid4().hex}"


@contextmanager
def historical_clock(at: datetime) -> Iterator[dict]:
    if at.utcoffset() is None:
        raise ValueError("MATRIX_CLOCK_INVALID")
    controlled = {"now": at}

    class HistoricalDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            current = controlled["now"]
            return current.replace(tzinfo=None) if tz is None else current.astimezone(tz)

    with (
        patch.object(strategies, "datetime", HistoricalDateTime),
        patch.object(accounts, "utc_now", lambda: controlled["now"]),
    ):
        yield controlled


def readiness_inputs(frame: CurrencyFrame, now: datetime):
    request, bundle, registry = fixture_inputs(
        frame.identity.id, now=now, rules=frame.rules, calendar=frame.calendar, timezone="UTC"
    )
    proofs = {
        category: replace(
            getattr(bundle, category).proof,
            evidence_id=f"matrix-{category}-{frame.identity.symbol}",
            source_id=f"matrix-{category}-{frame.identity.symbol}",
            evidence_hash=digest([MARKER, frame.identity.id, category]),
            adapter_hash=digest([MARKER, "adapter", category]),
        )
        for category in readiness.CATEGORIES
    }
    openings = {item.closes_at: item.opens_at for item in frame.calendar.sessions}
    market = replace(
        bundle.market,
        proof=proofs["market"],
        samples=tuple(
            readiness.MarketSample(
                openings[bar.completed_at],
                bar.completed_at,
                bar.open,
                bar.close,
                bar.volume,
                bar.received_at,
                bar.received_at,
                "tradable",
            )
            for bar in frame.initial_batch.bars
        ),
    )
    cases = tuple(
        replace(
            case,
            case_id=f"matrix-case-{frame.identity.symbol}-{index}",
            source_id=proofs["actions"].source_id,
            adapter_hash=proofs["actions"].adapter_hash,
        )
        for index, case in enumerate(bundle.actions.known_cases)
    )
    bundle = replace(
        bundle,
        market=market,
        calendar=replace(bundle.calendar, proof=proofs["calendar"]),
        actions=replace(bundle.actions, proof=proofs["actions"], known_cases=cases),
        rules=replace(bundle.rules, proof=proofs["rules"]),
    )
    registry = replace(
        registry,
        approvals=tuple(
            replace(
                approval,
                source_id=proofs[approval.category].source_id,
                evidence_hash=proofs[approval.category].evidence_hash,
                adapter_hash=proofs[approval.category].adapter_hash,
            )
            for approval in registry.approvals
        ),
        known_cases=tuple(
            replace(
                approval,
                case_id=case.case_id,
                source_id=case.source_id,
                adapter_hash=case.adapter_hash,
            )
            for approval, case in zip(registry.known_cases, cases, strict=True)
        ),
    )
    return request, bundle, approve_fixture(registry, bundle)


@contextmanager
def benchmark_inputs(frame: CurrencyFrame, at: datetime, snapshot_id: str):
    request, bundle, registry = readiness_inputs(frame, at)
    with (
        patch.object(
            benchmark_sources,
            "PROVIDERS",
            MappingProxyType({frame.identity.id: lambda *_: (request, bundle, snapshot_id)}),
        ),
        patch.object(benchmark_sources, "TRUSTED_REGISTRY", registry),
    ):
        yield


def corporate_input(frame: CurrencyFrame, now: datetime):
    _, bundle, registry = readiness_inputs(frame, now)
    actions = bundle.actions
    supplied = corporate_sources.CorporateInput(actions, ())
    approval = next(item for item in registry.approvals if item.category == "actions")
    final = corporate_sources.FinalizationApproval(
        corporate_sources.input_digest(supplied),
        actions.proof.source_id,
        frame.identity.id,
        frame.identity.currency,
        now - timedelta(seconds=1),
        frame.calendar.covers_from,
        frame.calendar.covers_through,
    )
    return supplied, readiness.TrustedRegistry((approval,), registry.known_cases), final


@contextmanager
def corporate_inputs(currency_frames, now: datetime):
    prepared = [corporate_input(frame, now) for frame in currency_frames]
    providers = {
        frame.identity.id: (lambda *_args, supplied=entry[0]: supplied)
        for frame, entry in zip(currency_frames, prepared, strict=True)
    }
    registry = readiness.TrustedRegistry(
        tuple(approval for _, registry, _ in prepared for approval in registry.approvals),
        tuple(case for _, registry, _ in prepared for case in registry.known_cases),
    )
    with (
        patch.object(corporate_sources, "PROVIDERS", MappingProxyType(providers)),
        patch.object(corporate_sources, "TRUSTED_REGISTRY", registry),
        patch.object(
            corporate_sources, "FINALIZATION_APPROVALS", tuple(entry[2] for entry in prepared)
        ),
    ):
        yield


def valuation_input(frame: CurrencyFrame, snapshot, bar, now: datetime):
    calendar = valuation_sources.CalendarReceipt(
        f"matrix-value-calendar-{frame.identity.symbol}",
        digest([MARKER, frame.identity.id, "value-calendar"]),
        frame.calendar,
        frame.calendar.available_at,
        "UTC",
    )
    price = valuation.PriceReceipt(
        bar.source_id,
        snapshot.id,
        bar.id,
        snapshot.input_hash,
        kernel.Price(
            frame.identity.id,
            frame.identity.currency,
            bar.close,
            frame.last_close,
            bar.received_at,
            "raw",
        ),
        bar.received_at,
    )
    actions = valuation.ActionCoverage(
        f"matrix-value-actions-{frame.identity.symbol}",
        digest([MARKER, frame.identity.id, "complete-no-actions"]),
        frame.identity.id,
        frame.identity.currency,
        frame.calendar.covers_from,
        frame.calendar.covers_through,
        now - timedelta(seconds=2),
        now - timedelta(seconds=1),
        True,
        (),
    )
    supplied = valuation_sources.ValuationInput(frame.last_close, calendar, (price,), actions)
    approvals = tuple(
        valuation_sources.Approval(
            category,
            item.source_id,
            valuation_sources.input_digest(item),
            frame.identity.id,
            frame.identity.currency,
            "UTC",
            "fixture",
            now - timedelta(seconds=1),
            frame.calendar.covers_from,
            frame.calendar.covers_through,
            timedelta(days=30),
        )
        for category, item in (("calendar", calendar), ("market", price), ("actions", actions))
    )
    return supplied, approvals


@contextmanager
def valuation_inputs(prepared):
    providers = {
        identifier: (lambda *_args, supplied=value[0]: supplied)
        for identifier, value in prepared.items()
    }
    with (
        patch.object(valuation_sources, "PROVIDERS", MappingProxyType(providers)),
        patch.object(
            valuation_sources,
            "TRUSTED_REGISTRY",
            tuple(a for _, approvals in prepared.values() for a in approvals),
        ),
    ):
        yield


def expected_balances(frame: CurrencyFrame, algorithm: str | None) -> dict:
    """Independent exact arithmetic oracle for this one all-buy synthetic case."""
    if algorithm is not None and algorithm not in ALGORITHMS:
        raise ValueError("MATRIX_ALGORITHM_INVALID")
    weight = (
        Decimal("1") if algorithm is None else Decimal("0.9" if algorithm == "dual-ma" else "0.4")
    )
    budget = frame.initial_cash * weight
    close = frame.initial_batch.bars[-1].close
    quantity = (
        budget / (close * (1 + frame.rules.buy_fee_rate)) / frame.rules.lot_size
    ).to_integral_value(rounding=ROUND_FLOOR) * frame.rules.lot_size
    commission = (quantity * frame.execution_price * frame.rules.buy_fee_rate).quantize(
        frame.rules.money_quantum
    )
    cash = frame.initial_cash - quantity * frame.execution_price - commission
    return replay.encode(
        {
            "quantity": quantity,
            "cash": cash,
            "fees": commission,
            "equity": cash + quantity * frame.final_price,
        }
    )


def market_digest(session) -> str:
    tables = (
        "instruments",
        "calendar_snapshots",
        "bar_revisions",
        "data_snapshots",
        "snapshot_bars",
        "observations",
    )
    return replay.digest(
        {
            name: list(
                session.scalars(
                    text(f"SELECT to_jsonb(t)::text FROM {name} t ORDER BY to_jsonb(t)::text")
                )
            )
            for name in tables
        }
    )


def account_digest(session, identifiers) -> str:
    # Names are constants; IDs are bound parameters. Exact JSON text retains
    # PostgreSQL numeric precision and includes projections as well as facts.
    names = {
        "simulation_accounts": "id",
        "simulation_facts": "account_id",
        "simulation_commands": "account_id",
        "confirmation_runs": "account_id",
        "simulation_benchmark_pairs": "strategy_account_id",
    }
    return replay.digest(
        {
            name: list(
                session.scalars(
                    text(
                        f"SELECT to_jsonb(t)::text FROM {name} t "
                        f"WHERE {column} = ANY(:ids) ORDER BY to_jsonb(t)::text"
                    ),
                    {"ids": list(identifiers)},
                )
            )
            for name, column in names.items()
        }
    )
