"""Explicit synthetic resume approvals for tests only; never production providers."""

from dataclasses import replace
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal

from laicai.execution import kernel, readiness


def fixture_rules():
    return kernel.Rules(
        currency="CNY",
        lot_size=Decimal("100"),
        tick_size=Decimal("0.01"),
        buy_fee_rate=Decimal("0.001"),
        sell_fee_rate=Decimal("0.001"),
        minimum_fee=Decimal("0"),
        buy_tax_rate=Decimal("0"),
        sell_tax_rate=Decimal("0"),
        slippage_bps=Decimal("0"),
        money_quantum=Decimal("0.01"),
        participation=Decimal("0.1"),
        cash_buffer=Decimal("0"),
    )


def approve_fixture(registry, bundle):
    """An explicit test policy update, not implicit approval inside a provider."""
    return replace(
        registry,
        approvals=tuple(
            replace(
                item,
                normalized_payload_hash=readiness.evidence_digest(getattr(bundle, item.category)),
            )
            for item in registry.approvals
        ),
    )


def fixture_inputs(
    instrument_id="TEST:RESUME", *, now=None, rules=None, calendar=None, timezone="UTC"
):
    now = now or datetime(2026, 1, 10, 16, tzinfo=UTC)
    rules = rules or fixture_rules()
    if calendar is None:
        sessions = tuple(
            kernel.Session(
                datetime.combine(now.date() + timedelta(days=offset), time(9), UTC),
                datetime.combine(now.date() + timedelta(days=offset), time(15), UTC),
            )
            for offset in (-3, -2, -1, 0, 1, 2)
        )
        calendar = kernel.Calendar(
            sessions,
            sessions[0].opens_at,
            sessions[-1].closes_at,
            sessions[0].opens_at - timedelta(days=1),
        )
    completed = tuple(item for item in calendar.sessions if item.closes_at <= now)
    request = readiness.ReadinessRequest(
        instrument_id,
        "TEST",
        rules.currency,
        timezone,
        "fixture",
        now,
        calendar.covers_from,
        completed[-1].closes_at,
        calendar.covers_through,
        True,
    )
    proofs = {
        category: readiness.Evidence(
            category + "-resume-evidence",
            category + "-fixture-resume",
            "a" * 64,
            "b" * 64,
            instrument_id,
            "TEST",
            rules.currency,
            "fixture",
            calendar.covers_from,
            calendar.covers_through,
            now - timedelta(minutes=5),
            now - timedelta(minutes=4),
            now - timedelta(minutes=3),
            True,
            "free_automatic",
        )
        for category in readiness.CATEGORIES
    }
    dividend = kernel.Dividend(
        "known-dividend",
        instrument_id,
        rules.currency,
        now - timedelta(days=9),
        now - timedelta(days=8),
        now - timedelta(days=7),
        now - timedelta(days=10),
        Decimal("1"),
        Decimal("0.1"),
        Decimal("0.01"),
    )
    split = readiness.SplitEvent(
        "known-split",
        instrument_id,
        rules.currency,
        now - timedelta(days=8),
        now - timedelta(days=10),
        Decimal("2"),
    )
    cases = tuple(
        readiness.KnownCase(
            kind + "-case",
            proofs["actions"].source_id,
            proofs["actions"].adapter_hash,
            event,
            now - timedelta(days=6),
            now - timedelta(days=5),
        )
        for kind, event in (("cash_dividend", dividend), ("split", split))
    )
    features = tuple(sorted(readiness.SUPPORTED_RULE_FEATURES))
    bundle = readiness.EvidenceBundle(
        readiness.MarketEvidence(
            proofs["market"],
            tuple(
                readiness.MarketSample(
                    item.opens_at,
                    item.closes_at,
                    Decimal("10"),
                    Decimal("10"),
                    Decimal("100000"),
                    item.closes_at + timedelta(minutes=1),
                    item.closes_at + timedelta(minutes=2),
                    "tradable",
                )
                for item in completed
            ),
            "unadjusted",
            "share",
        ),
        readiness.CalendarEvidence(proofs["calendar"], calendar, timezone),
        readiness.ActionEvidence(proofs["actions"], (), cases),
        readiness.RuleEvidence(proofs["rules"], rules, features, readiness.EXECUTION_CODE_HASH),
    )
    registry = readiness.TrustedRegistry(
        tuple(
            readiness.Approval(
                category,
                proof.source_id,
                proof.evidence_hash,
                proof.adapter_hash,
                instrument_id,
                "TEST",
                rules.currency,
                timezone,
                "fixture",
                now - timedelta(days=5),
                calendar.covers_from,
                calendar.covers_through + timedelta(days=5),
                timedelta(days=30),
                "free_automatic",
                readiness.evidence_digest(getattr(bundle, category)),
                ("cash_dividend", "split") if category == "actions" else (),
                features if category == "rules" else (),
            )
            for category, proof in proofs.items()
        ),
        tuple(
            readiness.KnownCaseApproval(
                case.case_id,
                case.source_id,
                case.adapter_hash,
                kind,
                "fixture",
                readiness.event_digest(case.normalized_event),
                now - timedelta(days=4),
            )
            for kind, case in zip(("cash_dividend", "split"), cases, strict=True)
        ),
    )
    return request, bundle, registry
