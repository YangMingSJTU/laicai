"""Pure prerequisite checks for finite-window, free automatic simulation data.

Only the service's trusted registry grants source/adapter approval. No supplied
``verified`` flag, empty event list, fixture, or successful check starts an account.
"""

import hashlib
import json
import re
from dataclasses import asdict, dataclass, is_dataclass
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Context, Decimal, localcontext
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

from laicai.execution import kernel

Category = Literal["market", "calendar", "actions", "rules"]
CATEGORIES = ("market", "calendar", "actions", "rules")
SUPPORTED_RULE_FEATURES = frozenset(
    {
        "cash_long_only",
        "lot_tick",
        "fixed_bps_slippage",
        "commission_tax_minimum_fee",
        "historical_volume_cap",
        "next_open_eod_confirmation",
        "partial_fill_cancel_remainder",
        "cutoff_before_open",
    }
)
EXECUTION_CODE_HASH = hashlib.sha256(
    Path(kernel.__file__).read_text(encoding="utf-8").encode()
).hexdigest()


@dataclass(frozen=True)
class ReadinessRequest:
    instrument_id: str
    venue: str
    currency: str
    timezone: str
    data_mode: Literal["real", "fixture"]
    checked_at: datetime
    history_start: datetime
    history_end: datetime
    execution_end: datetime
    test_scope: bool = False


@dataclass(frozen=True)
class Evidence:
    evidence_id: str
    source_id: str
    evidence_hash: str
    adapter_hash: str
    instrument_id: str
    venue: str
    currency: str
    data_mode: Literal["real", "fixture"]
    covered_from: datetime
    covered_through: datetime
    as_of: datetime
    available_at: datetime
    recorded_at: datetime
    complete: bool
    access_mode: Literal["free_automatic", "paid", "manual"]


@dataclass(frozen=True)
class MarketSample:
    opens_at: datetime
    closes_at: datetime
    open: Decimal | None
    close: Decimal | None
    volume: Decimal | None
    available_at: datetime
    recorded_at: datetime
    state: Literal["tradable", "missing", "suspended", "zero_volume", "price_limit_blocked"]


@dataclass(frozen=True)
class MarketEvidence:
    proof: Evidence
    samples: tuple[MarketSample, ...]
    price_basis: str
    volume_unit: str


@dataclass(frozen=True)
class CalendarEvidence:
    proof: Evidence
    calendar: kernel.Calendar
    timezone: str


@dataclass(frozen=True)
class SplitEvent:
    action_id: str
    instrument_id: str
    currency: str
    effective_at: datetime
    available_at: datetime
    ratio: Decimal


@dataclass(frozen=True)
class UnsupportedAction:
    action_id: str
    instrument_id: str
    currency: str
    effective_at: datetime
    available_at: datetime
    kind: str


@dataclass(frozen=True)
class KnownCase:
    case_id: str
    source_id: str
    adapter_hash: str
    normalized_event: kernel.Dividend | SplitEvent
    available_at: datetime
    recorded_at: datetime


@dataclass(frozen=True)
class ActionEvidence:
    proof: Evidence
    events: tuple[kernel.Dividend | SplitEvent | UnsupportedAction, ...]
    known_cases: tuple[KnownCase, ...]


@dataclass(frozen=True)
class RuleEvidence:
    proof: Evidence
    rules: kernel.Rules
    required_features: tuple[str, ...]
    execution_code_hash: str


@dataclass(frozen=True)
class EvidenceBundle:
    market: MarketEvidence | None = None
    calendar: CalendarEvidence | None = None
    actions: ActionEvidence | None = None
    rules: RuleEvidence | None = None


@dataclass(frozen=True)
class Approval:
    """Trusted service policy, not a document or HTTP client's self-attestation."""

    category: Category
    source_id: str
    evidence_hash: str
    adapter_hash: str
    instrument_id: str
    venue: str
    currency: str
    timezone: str
    data_mode: Literal["real", "fixture"]
    approved_at: datetime
    valid_from: datetime
    valid_through: datetime
    max_age: timedelta
    access_mode: Literal["free_automatic", "paid", "manual"]
    normalized_payload_hash: str
    required_action_kinds: tuple[str, ...] = ()
    required_rule_features: tuple[str, ...] = ()


@dataclass(frozen=True)
class KnownCaseApproval:
    case_id: str
    source_id: str
    adapter_hash: str
    kind: Literal["cash_dividend", "split"]
    data_mode: Literal["real", "fixture"]
    expected_normalized_hash: str
    approved_at: datetime


@dataclass(frozen=True)
class TrustedRegistry:
    approvals: tuple[Approval, ...] = ()
    known_cases: tuple[KnownCaseApproval, ...] = ()


@dataclass(frozen=True)
class ReadinessReason:
    category: str
    code: str
    evidence_id: str | None = None


@dataclass(frozen=True)
class Capability:
    category: str
    status: Literal["ready", "blocked"]
    evidence_id: str | None
    valid_until: datetime | None


@dataclass(frozen=True)
class ReadinessReport:
    status: Literal["blocked", "data_ready", "fixture_ready"]
    data_mode: str
    formal_data_ready: bool
    fixture_data_ready: bool
    checked_at: datetime | None
    valid_until: datetime | None
    next_session: kernel.Session | None
    capabilities: tuple[Capability, ...]
    reasons: tuple[ReadinessReason, ...]
    limits: tuple[str, ...]
    execution_code_hash: str


def _json(value):
    if is_dataclass(value):
        return _json(asdict(value))
    if isinstance(value, dict):
        return {key: _json(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json(item) for item in value]
    if isinstance(value, datetime):
        _time(value)
        return value.astimezone(UTC).isoformat()
    if isinstance(value, Decimal):
        return format(value, "f")
    return value


def event_digest(event: kernel.Dividend | SplitEvent) -> str:
    """Hash actual normalized known-case fields, not a caller-provided pass flag."""
    return hashlib.sha256(
        json.dumps(_json(event), sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def evidence_digest(
    evidence: MarketEvidence | CalendarEvidence | ActionEvidence | RuleEvidence,
) -> str:
    """Fingerprint an actual category payload for a trusted, independently captured approval.

    This helper does not grant approval. A service must never populate its trusted
    registry with a digest supplied or automatically approved by an HTTP client.
    Proof metadata and every normalized field are bound, including collection order.
    """
    if not isinstance(evidence, (MarketEvidence, CalendarEvidence, ActionEvidence, RuleEvidence)):
        raise ValueError("category evidence required")
    return hashlib.sha256(
        json.dumps(_json(evidence), sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def _time(value):
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("aware time required")


def _id(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 128:
        raise ValueError("identifier required")


def _hash(value):
    if not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{64}", value) is None:
        raise ValueError("content hash required")


def _number(value, *, positive=False):
    if (
        not isinstance(value, Decimal)
        or not value.is_finite()
        or value < 0
        or value > Decimal("1e18")
        or value.as_tuple().exponent < -12
    ):
        raise ValueError("finite nonnegative Decimal required")
    if positive and value == 0:
        raise ValueError("positive Decimal required")


def _request_valid(request):
    if not isinstance(request, ReadinessRequest):
        raise ValueError("request required")
    for value in (request.instrument_id, request.venue, request.currency):
        _id(value)
    for value in (
        request.checked_at,
        request.history_start,
        request.history_end,
        request.execution_end,
    ):
        _time(value)
    if request.data_mode not in ("real", "fixture") or type(request.test_scope) is not bool:
        raise ValueError("scope invalid")
    if (
        request.instrument_id.partition(":")[0] != request.venue
        or re.fullmatch("[A-Z]{3}", request.currency) is None
    ):
        raise ValueError("identity invalid")
    if (request.data_mode == "fixture") != request.instrument_id.startswith("TEST:"):
        raise ValueError("identity invalid")
    ZoneInfo(request.timezone)
    if (
        not request.history_start
        < request.history_end
        <= request.checked_at
        < request.execution_end
    ):
        raise ValueError("window invalid")
    if request.execution_end - request.history_start > timedelta(days=3660):
        raise ValueError("unbounded window")


def _common(category, item, request, registry, add, *, coverage_window=None):
    proof = item.proof
    if not isinstance(proof, Evidence):
        raise ValueError("evidence required")
    for value in (
        proof.evidence_id,
        proof.source_id,
        proof.instrument_id,
        proof.venue,
        proof.currency,
    ):
        _id(value)
    for value in (proof.evidence_hash, proof.adapter_hash):
        _hash(value)
    for value in (
        proof.covered_from,
        proof.covered_through,
        proof.as_of,
        proof.available_at,
        proof.recorded_at,
    ):
        _time(value)
    if type(proof.complete) is not bool:
        raise ValueError("coverage flag invalid")
    if not proof.complete:
        add("COVERAGE_UNPROVEN")
    if (proof.instrument_id, proof.venue, proof.currency, proof.data_mode) != (
        request.instrument_id,
        request.venue,
        request.currency,
        request.data_mode,
    ):
        add("IDENTITY_CURRENCY_OR_MODE_MISMATCH")
    if not proof.as_of <= proof.available_at <= proof.recorded_at <= request.checked_at:
        add("EVIDENCE_TIME_ORDER_INVALID")
    start = request.history_start if category in ("market", "calendar") else request.checked_at
    end = request.history_end if category == "market" else request.execution_end
    if coverage_window is not None:
        # Settlement needs complete historical coverage, not just the next
        # execution window. The processing clock is never backdated for this.
        start, end = coverage_window
        _time(start)
        _time(end)
    if not proof.covered_from <= start < end <= proof.covered_through:
        add("COVERAGE_INCOMPLETE")
    source_candidates = [
        item
        for item in registry.approvals
        if item.category == category
        and item.source_id == proof.source_id
        and item.evidence_hash == proof.evidence_hash
        and item.adapter_hash == proof.adapter_hash
    ]
    candidates = [
        item
        for item in source_candidates
        if (item.instrument_id, item.venue, item.currency, item.timezone, item.data_mode)
        == (
            request.instrument_id,
            request.venue,
            request.currency,
            request.timezone,
            request.data_mode,
        )
    ]
    if len(candidates) != 1:
        add(
            "AMBIGUOUS_APPROVAL"
            if candidates
            else "APPROVAL_SCOPE_MISMATCH"
            if source_candidates
            else "SOURCE_NOT_APPROVED"
        )
        return None, None
    approval = candidates[0]
    _hash(approval.normalized_payload_hash)
    if evidence_digest(item) != approval.normalized_payload_hash:
        add("APPROVED_PAYLOAD_MISMATCH")
    for value in (approval.approved_at, approval.valid_from, approval.valid_through):
        _time(value)
    if not isinstance(approval.max_age, timedelta) or not timedelta(
        0
    ) < approval.max_age <= timedelta(days=366):
        raise ValueError("freshness policy invalid")
    if (approval.instrument_id, approval.venue, approval.currency, approval.data_mode) != (
        request.instrument_id,
        request.venue,
        request.currency,
        request.data_mode,
    ):
        add("APPROVAL_SCOPE_MISMATCH")
    if approval.approved_at > request.checked_at:
        add("APPROVAL_NOT_YET_AVAILABLE")
    if (
        not approval.valid_from <= start < end <= approval.valid_through
        or not approval.valid_from <= request.checked_at <= approval.valid_through
    ):
        add("APPROVAL_WINDOW_INCOMPLETE")
    if proof.access_mode != "free_automatic" or approval.access_mode != "free_automatic":
        add("FREE_AUTOMATIC_SOURCE_REQUIRED")
    if request.checked_at - proof.as_of > approval.max_age:
        add("EVIDENCE_STALE")
    expires = min(approval.valid_through, proof.as_of + approval.max_age)
    return approval, expires if category == "market" else min(proof.covered_through, expires)


def _calendar(item, request, add):
    calendar = item.calendar
    # Reconstruct the shared contract; copied/injected dataclass values cannot skip checks.
    calendar = kernel.Calendar(
        tuple(kernel.Session(s.opens_at, s.closes_at) for s in calendar.sessions),
        calendar.covers_from,
        calendar.covers_through,
        calendar.available_at,
    )
    if not 1 <= len(calendar.sessions) <= 10000:
        add("CALENDAR_SESSION_COUNT_INVALID")
    if calendar.available_at > request.checked_at or calendar.available_at > item.proof.recorded_at:
        add("CALENDAR_NOT_YET_AVAILABLE")
    if (
        not calendar.covers_from
        <= request.history_start
        < request.execution_end
        <= calendar.covers_through
    ):
        add("CALENDAR_COVERAGE_INCOMPLETE")
    zone = ZoneInfo(item.timezone)
    if item.timezone != request.timezone:
        add("CALENDAR_TIMEZONE_MISMATCH")
    for session in calendar.sessions:
        if session.opens_at.astimezone(zone).date() != session.closes_at.astimezone(zone).date():
            add("UNSUPPORTED_OVERNIGHT_SESSION")
    completed = [
        session for session in calendar.sessions if session.closes_at <= request.checked_at
    ]
    if not completed or completed[-1].closes_at != request.history_end:
        add("LATEST_COMPLETED_SESSION_MISMATCH")
    try:
        following = kernel.next_legal_session(request.checked_at, calendar)
    except ValueError:
        add("NEXT_EXECUTION_SESSION_MISSING")
        return None
    if following.closes_at > request.execution_end:
        add("NEXT_EXECUTION_OUTSIDE_COVERAGE")
    return following


def _market(item, request, calendar_item, approval, add):
    if item.price_basis != "unadjusted":
        add("RAW_PRICE_BASIS_REQUIRED")
    if item.volume_unit != "share":
        add("SHARE_VOLUME_UNIT_REQUIRED")
    if not isinstance(item.samples, tuple) or not 1 <= len(item.samples) <= 5000:
        add("MARKET_SAMPLES_REQUIRED")
        return
    closes = []
    for sample in item.samples:
        if not isinstance(sample, MarketSample):
            raise ValueError("sample invalid")
        for value in (sample.opens_at, sample.closes_at, sample.available_at, sample.recorded_at):
            _time(value)
        closes.append(sample.closes_at)
        if (
            not sample.opens_at
            < sample.closes_at
            <= sample.available_at
            <= sample.recorded_at
            <= request.checked_at
        ):
            add("MARKET_TIME_ORDER_INVALID")
        if (
            not request.history_start <= sample.closes_at <= request.history_end
            or sample.recorded_at > item.proof.recorded_at
        ):
            add("MARKET_SAMPLE_OUTSIDE_EVIDENCE")
        if sample.state not in (
            "tradable",
            "missing",
            "suspended",
            "zero_volume",
            "price_limit_blocked",
        ):
            add("MARKET_STATE_UNKNOWN")
        if sample.state == "missing" or sample.close is None or sample.volume is None:
            add("MARKET_DATA_MISSING")
        if sample.close is not None:
            _number(sample.close, positive=True)
        if sample.volume is not None:
            _number(sample.volume)
        if sample.state == "tradable" and sample.open is None:
            add("OPEN_PRICE_MISSING")
        if sample.open is not None:
            _number(sample.open, positive=True)
            if sample.state != "tradable":
                add("NONTRADABLE_OPEN_CONTRADICTION")
        if sample.state == "zero_volume" and sample.volume != Decimal(0):
            add("ZERO_VOLUME_CONTRADICTION")
    if closes != sorted(set(closes)) or closes[-1] != request.history_end:
        add("MARKET_HISTORY_ORDER_OR_END_MISMATCH")
    if approval is not None and request.checked_at - closes[-1] > approval.max_age:
        add("LATEST_MARKET_DATA_STALE")
    if calendar_item is None:
        add("CALENDAR_REQUIRED_FOR_MARKET")
    else:
        expected = [
            (session.opens_at, session.closes_at)
            for session in calendar_item.calendar.sessions
            if request.history_start <= session.closes_at <= request.history_end
        ]
        if [(sample.opens_at, sample.closes_at) for sample in item.samples] != expected:
            add("MARKET_CALENDAR_GAP_OR_MISMATCH")


def _event(event):
    if isinstance(event, kernel.Dividend):
        kernel.Dividend(**asdict(event))
        return "cash_dividend"
    if isinstance(event, (SplitEvent, UnsupportedAction)):
        for value in (event.action_id, event.instrument_id, event.currency):
            _id(value)
        _time(event.effective_at)
        _time(event.available_at)
        if isinstance(event, SplitEvent):
            _number(event.ratio, positive=True)
            return "split"
        return "unsupported"
    raise ValueError("unknown event contract")


def _actions(item, request, approval, registry, add):
    if (
        not isinstance(item.events, tuple)
        or len(item.events) > 1000
        or not isinstance(item.known_cases, tuple)
        or len(item.known_cases) > 100
    ):
        raise ValueError("event collections invalid")
    event_ids = []
    required = approval.required_action_kinds if approval is not None else ()
    if approval is not None and (not required or not isinstance(required, tuple)):
        add("ACTION_CAPABILITIES_UNPROVEN")
    for event in item.events:
        kind = _event(event)
        event_ids.append(event.action_id)
        if (event.instrument_id, event.currency) != (request.instrument_id, request.currency):
            add("ACTION_IDENTITY_MISMATCH")
        if event.available_at > request.checked_at or event.available_at > item.proof.recorded_at:
            add("ACTION_NOT_YET_AVAILABLE")
        if kind == "unsupported" or (approval is not None and kind not in required):
            add("ACTION_UNSUPPORTED")
    if len(event_ids) != len(set(event_ids)):
        add("DUPLICATE_ACTION_ID")
    validated, case_ids = set(), []
    for case in item.known_cases:
        if not isinstance(case, KnownCase):
            raise ValueError("known case invalid")
        _id(case.case_id)
        _time(case.available_at)
        _time(case.recorded_at)
        kind = _event(case.normalized_event)
        if (
            case.normalized_event.instrument_id.partition(":")[0],
            case.normalized_event.currency,
        ) != (request.venue, request.currency):
            add("KNOWN_CASE_MARKET_MISMATCH")
            continue
        case_ids.append(case.case_id)
        matching = [
            ref
            for ref in registry.known_cases
            if ref.case_id == case.case_id
            and ref.source_id == item.proof.source_id
            and ref.adapter_hash == item.proof.adapter_hash
            and ref.data_mode == request.data_mode
            and ref.kind == kind
        ]
        if case.source_id != item.proof.source_id or case.adapter_hash != item.proof.adapter_hash:
            add("KNOWN_CASE_ADAPTER_MISMATCH")
            continue
        if (
            not case.normalized_event.available_at
            <= case.available_at
            <= case.recorded_at
            <= request.checked_at
        ):
            add("KNOWN_CASE_NOT_YET_AVAILABLE")
            continue
        if case.recorded_at > item.proof.recorded_at:
            add("KNOWN_CASE_OUTSIDE_EVIDENCE")
            continue
        if len(matching) != 1:
            add("KNOWN_CASE_NOT_APPROVED")
            continue
        ref = matching[0]
        _hash(ref.expected_normalized_hash)
        _time(ref.approved_at)
        if ref.approved_at > request.checked_at:
            add("KNOWN_CASE_APPROVAL_NOT_YET_AVAILABLE")
        elif event_digest(case.normalized_event) != ref.expected_normalized_hash:
            add("KNOWN_CASE_NORMALIZATION_MISMATCH")
        else:
            validated.add(kind)
    if len(case_ids) != len(set(case_ids)):
        add("DUPLICATE_KNOWN_CASE")
    if any(kind not in validated for kind in required):
        add("KNOWN_EVENT_ADAPTATION_UNPROVEN")


def _rules(item, request, approval, next_session, add):
    rules = kernel.Rules(**asdict(item.rules))
    if rules.currency != request.currency:
        add("RULE_CURRENCY_MISMATCH")
    if item.execution_code_hash != EXECUTION_CODE_HASH:
        add("EXECUTION_VERSION_MISMATCH")
    if (
        not isinstance(item.required_features, tuple)
        or not item.required_features
        or len(item.required_features) != len(set(item.required_features))
    ):
        add("RULE_FEATURES_UNPROVEN")
    if set(item.required_features) - SUPPORTED_RULE_FEATURES:
        add("EXECUTION_FEATURE_UNSUPPORTED")
    if approval is not None and set(item.required_features) != set(approval.required_rule_features):
        add("APPROVED_RULE_FEATURES_MISMATCH")
    if next_session is not None and request.checked_at >= next_session.opens_at - timedelta(
        minutes=rules.cutoff_minutes
    ):
        add("NEXT_SUBMISSION_CUTOFF_MISSED")


def check_readiness(
    request: ReadinessRequest, bundle: EvidenceBundle, registry: TrustedRegistry
) -> ReadinessReport:
    """Return all missing categories and fail closed; this is not account activation."""
    with localcontext(Context(prec=40, rounding=ROUND_HALF_UP)):
        return _check(request, bundle, registry)


def _check(request, bundle, registry):
    reasons, capabilities = [], []
    limits = (
        "DATA_PREREQUISITES_ONLY_NOT_ACCOUNT_ACTIVATION",
        "RECHECK_BEFORE_EACH_ORDER",
        "FREE_AUTOMATIC_SOURCES_ONLY",
        "SINGLE_CURRENCY_CASH_LONG_ONLY",
    )
    valid_request = True
    try:
        _request_valid(request)
        if (
            not isinstance(bundle, EvidenceBundle)
            or not isinstance(registry, TrustedRegistry)
            or not isinstance(registry.approvals, tuple)
            or not isinstance(registry.known_cases, tuple)
            or len(registry.approvals) > 10000
            or len(registry.known_cases) > 10000
        ):
            raise ValueError("bundle or registry invalid")
        if any(not isinstance(item, Approval) for item in registry.approvals) or any(
            not isinstance(item, KnownCaseApproval) for item in registry.known_cases
        ):
            raise ValueError("registry entry invalid")
        if request.data_mode == "fixture" and not request.test_scope:
            reasons.append(ReadinessReason("scope", "FIXTURE_TEST_SCOPE_REQUIRED"))
    except (ValueError, TypeError, AttributeError, KeyError):
        valid_request = False
        reasons.append(ReadinessReason("request", "INVALID_READINESS_INPUT"))
    next_session = None
    # Validate calendar first so market completeness and submission cutoff share its exact sessions.
    for category, kind in (
        ("calendar", CalendarEvidence),
        ("market", MarketEvidence),
        ("actions", ActionEvidence),
        ("rules", RuleEvidence),
    ):
        item = getattr(bundle, category, None)
        evidence_id = getattr(getattr(item, "proof", None), "evidence_id", None)
        if not isinstance(evidence_id, str):
            evidence_id = None
        start_reasons = len(reasons)

        def add(code, category=category, evidence_id=evidence_id):
            reason = ReadinessReason(category, code, evidence_id)
            if reason not in reasons:
                reasons.append(reason)

        valid_until = None
        if item is None:
            add("EVIDENCE_MISSING")
        elif not valid_request or not isinstance(item, kind):
            add("INVALID_CATEGORY_INPUT")
        else:
            try:
                approval, valid_until = _common(category, item, request, registry, add)
                if category == "calendar":
                    next_session = _calendar(item, request, add)
                elif category == "market":
                    _market(item, request, bundle.calendar, approval, add)
                    if approval is not None and valid_until is not None and item.samples:
                        valid_until = min(
                            valid_until, item.samples[-1].closes_at + approval.max_age
                        )
                elif category == "actions":
                    _actions(item, request, approval, registry, add)
                else:
                    _rules(item, request, approval, next_session, add)
            except (ValueError, TypeError, AttributeError, KeyError, ArithmeticError):
                add("INVALID_CATEGORY_INPUT")
        ready = valid_request and len(reasons) == start_reasons
        capabilities.append(
            Capability(
                category,
                "ready" if ready else "blocked",
                evidence_id,
                valid_until if ready else None,
            )
        )
    good = not reasons and all(capability.status == "ready" for capability in capabilities)
    mode = getattr(request, "data_mode", "unknown")
    if mode not in ("real", "fixture"):
        mode = "unknown"
    formal, fixture = good and mode == "real", good and mode == "fixture"
    ordered = tuple(
        next(item for item in capabilities if item.category == category) for category in CATEGORIES
    )
    checked_at = request.checked_at if valid_request else None
    return ReadinessReport(
        "data_ready" if formal else "fixture_ready" if fixture else "blocked",
        mode,
        formal,
        fixture,
        checked_at,
        min(item.valid_until for item in capabilities) if good else None,
        next_session if good else None,
        ordered,
        tuple(reasons),
        (*limits, "FIXTURE_NEVER_AUTHORIZES_REAL_SIMULATION") if mode == "fixture" else limits,
        EXECUTION_CODE_HASH,
    )
