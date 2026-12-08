"""Frozen temporal policies; a new cadence never rewrites old observation semantics."""

from datetime import timedelta

LEGACY_POLICY = "minute-monitor/v1"
SNAPSHOT_POLICY = "five-minute-snapshot/v1"
SKEW_POLICY = "five-minute-snapshot-skew60/v1"
STRICT_CLOCK_LABEL = "strict-source-clock/v1"
SKEW_CLOCK_POLICY = "source-clock-skew-60s/v1"
MAX_FUTURE_SKEW = timedelta(seconds=60)
COLLECTION_INTERVAL_SECONDS = 300
POLL_INTERVAL_SECONDS = 60
SOURCE_MAX_DELAY = timedelta(seconds=180)
COMPARISON_MAX_GAP = timedelta(seconds=330)
MISSED_CHECK_GRACE = timedelta(seconds=30)
ALERT_VALIDITY = timedelta(seconds=180)


def clock_admitted(quote_at, received_at, clock_policy=None):
    if clock_policy is None:
        return quote_at <= received_at
    if clock_policy != SKEW_CLOCK_POLICY:
        raise ValueError("INTRADAY_CLOCK_POLICY_INVALID")
    return quote_at <= received_at + MAX_FUTURE_SKEW


def source_deadline(quote_at, received_at, clock_policy=None):
    anchor = min(quote_at, received_at) if clock_policy == SKEW_CLOCK_POLICY else quote_at
    return anchor + ALERT_VALIDITY


def admitted_at_receipt(quote_at, received_at, clock_policy=None):
    return clock_admitted(quote_at, received_at, clock_policy) and received_at < source_deadline(
        quote_at, received_at, clock_policy
    )


def comparable(
    previous_quote_at,
    previous_received_at,
    quote_at,
    received_at,
    policy,
    *,
    previous_clock_policy=None,
    clock_policy=None,
):
    if policy == LEGACY_POLICY:
        # The original immutable event policy required the previous SOURCE
        # quote still to be fresh at the later receipt. Preserve it exactly.
        return (
            previous_clock_policy is None
            and clock_policy is None
            and previous_quote_at
            <= previous_received_at
            <= received_at
            < (previous_quote_at + timedelta(seconds=180))
        )
    if policy not in {SNAPSHOT_POLICY, SKEW_POLICY}:
        raise ValueError("INTRADAY_TIME_POLICY_INVALID")
    if policy == SNAPSHOT_POLICY and (
        previous_clock_policy is not None or clock_policy is not None
    ):
        return False  # Old events cannot silently acquire new clock authority.
    return (
        admitted_at_receipt(previous_quote_at, previous_received_at, previous_clock_policy)
        and admitted_at_receipt(quote_at, received_at, clock_policy)
        and timedelta(0) < received_at - previous_received_at <= COMPARISON_MAX_GAP
    )
