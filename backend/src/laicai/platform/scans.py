"""Scoped readonly projection of all scanner calls, never business success."""

from datetime import datetime, timedelta

from sqlalchemy import select, text

from laicai.execution.accounts import AccountConflict, fixture_gate
from laicai.platform.models import PlatformMetadata
from laicai.platform.scan_records import (
    COMPONENT_SCOPES,
    COVERAGE,
    DISPATCH_ERROR_COMPONENTS,
    FINANCIAL,
    PROFILE_KEY,
    ScanRecordInvalid,
    decode_profile,
    decode_record,
    metadata_key,
)
from laicai.platform.scan_schemas import REASONS, ScanStatus

METADATA_KEYS = {key: metadata_key(key) for key in COVERAGE}
THRESHOLD_SECONDS = 180


class ScanInvalid(ValueError):
    def __init__(self):
        super().__init__("SCANS_SOURCE_INVALID")


class ScanScopeRejected(ValueError):
    def __init__(self):
        super().__init__("SCANS_FIXTURE_ISOLATION_REQUIRED")


def _skip(key, scope, profile):
    actual = COMPONENT_SCOPES[key]
    if actual not in {scope, "shared"}:
        return "COMPONENT_OTHER_SCOPE" if scope == "fixture" else "REAL_SIMULATION_NOT_SCHEDULED"
    if key in FINANCIAL and profile is not None and profile.mode == "research_only":
        return "RESEARCH_ONLY_NOT_SCHEDULED"
    return None


def _project_item(
    key,
    values,
    *,
    scope,
    profile,
    invalid_profile,
    checked_at,
    market_enabled,
    distributions_enabled,
    profiles_enabled,
    fund_cash_sources_enabled,
    stock_profiles_enabled,
    stock_daily_enabled,
):
    item = {
        "key": key,
        "execution_scope": COMPONENT_SCOPES[key],
        "state": "missing",
        "reason_code": "SCAN_NOT_RECORDED",
        "started_at": None,
        "last_scan": None,
        "outcome": None,
    }
    skipped = _skip(key, scope, profile)
    if skipped is not None:
        return {**item, "state": "not_scheduled", "reason_code": skipped}
    stored = values.get(METADATA_KEYS[key])
    if profile is None:
        return (
            {**item, "state": "invalid", "reason_code": "SCAN_RECORD_INVALID"}
            if invalid_profile or METADATA_KEYS[key] in values
            else item
        )
    configured = {
        "market_collection": market_enabled,
        "fund_distributions": distributions_enabled,
        "fund_profiles": profiles_enabled,
        "fund_cash_sources": fund_cash_sources_enabled,
        "stock_profiles": stock_profiles_enabled,
        "stock_daily": stock_daily_enabled,
    }
    actual_flags = {
        "market_collection": profile.market_enabled,
        "fund_distributions": profile.disclosures_enabled,
        "fund_profiles": profile.profiles_enabled,
        "fund_cash_sources": profile.fund_cash_sources_enabled,
        "stock_profiles": profile.stock_profiles_enabled,
        "stock_daily": profile.stock_daily_enabled,
    }
    if scope == "real" and key in configured and configured[key] != actual_flags[key]:
        return {**item, "state": "invalid", "reason_code": "SCAN_CONFIGURATION_MISMATCH"}
    if stored is None and METADATA_KEYS[key] not in values:
        return item
    try:
        record = decode_record(stored)
        if (record.run_id, record.cycle) != (profile.run_id, profile.cycle):
            raise ScanRecordInvalid()
        if record.phase == "dispatch_errors" and key not in DISPATCH_ERROR_COMPONENTS:
            raise ScanRecordInvalid()
        if any(
            moment is not None and not profile.started_at <= moment <= checked_at
            for moment in (record.started_at, record.finished_at)
        ):
            raise ScanRecordInvalid()
        disabled = key in actual_flags and not actual_flags[key]
        if disabled != (record.phase == "disabled") or record.phase == "skipped":
            raise ScanRecordInvalid()
        if disabled:
            return {**item, "state": "disabled", "reason_code": "COMPONENT_DISABLED"}
        item.update(started_at=record.started_at, last_scan=record.finished_at)
        if record.phase == "raised":
            return {**item, "state": "failed", "reason_code": "SCAN_RAISED", "outcome": "raised"}
        anchor = record.finished_at or record.started_at or profile.started_at
        recent = checked_at - anchor <= timedelta(seconds=THRESHOLD_SECONDS)
        state = ("fresh" if record.finished_at is not None else record.phase) if recent else "late"
        return {
            **item,
            "state": state,
            "reason_code": REASONS[state],
            "outcome": record.phase if record.finished_at is not None else None,
        }
    except ScanRecordInvalid:
        return {
            **item,
            "state": "invalid",
            "reason_code": "SCAN_RECORD_INVALID",
            "started_at": None,
            "last_scan": None,
            "outcome": None,
        }


def project_scans(
    values,
    *,
    scope,
    checked_at,
    market_enabled,
    distributions_enabled,
    profiles_enabled,
    fund_cash_sources_enabled,
    stock_profiles_enabled,
    stock_daily_enabled,
    fixture_database,
):
    if (
        type(values) is not dict
        or scope not in ("real", "fixture")
        or any(
            type(value) is not bool
            for value in (
                market_enabled,
                distributions_enabled,
                profiles_enabled,
                fund_cash_sources_enabled,
                stock_profiles_enabled,
                stock_daily_enabled,
                fixture_database,
            )
        )
        or not isinstance(checked_at, datetime)
        or checked_at.utcoffset() != timedelta(0)
    ):
        raise ScanInvalid()
    if scope == "fixture" and not fixture_database:
        raise ScanScopeRejected()
    profile, invalid_profile = None, False
    if PROFILE_KEY in values:
        try:
            profile = decode_profile(values[PROFILE_KEY])
            if profile.started_at > checked_at or profile.fixture_database != fixture_database:
                raise ScanRecordInvalid()
        except ScanRecordInvalid:
            profile, invalid_profile = None, True
    items = [
        _project_item(
            key,
            values,
            scope=scope,
            profile=profile,
            invalid_profile=invalid_profile,
            checked_at=checked_at,
            market_enabled=market_enabled,
            distributions_enabled=distributions_enabled,
            profiles_enabled=profiles_enabled,
            fund_cash_sources_enabled=fund_cash_sources_enabled,
            stock_profiles_enabled=stock_profiles_enabled,
            stock_daily_enabled=stock_daily_enabled,
        )
        for key in COVERAGE
    ]
    expires_at = checked_at + timedelta(seconds=60)
    for item in items:
        if item["state"] in {"fresh", "running", "pending"}:
            anchor = item["last_scan"] or item["started_at"] or profile.started_at
            expires_at = min(expires_at, anchor + timedelta(seconds=THRESHOLD_SECONDS))
    return ScanStatus.model_validate(
        {
            "scope": scope,
            "checked_at": checked_at,
            "expires_at": expires_at,
            "threshold_seconds": THRESHOLD_SECONDS,
            "coverage": COVERAGE,
            "worker_mode": profile.mode if profile is not None else None,
            "cycle_started_at": profile.started_at if profile is not None else None,
            "configuration_match": "unrecorded"
            if profile is None
            else "mismatch"
            if any(item["reason_code"] == "SCAN_CONFIGURATION_MISMATCH" for item in items)
            else "matched",
            "items": items,
        }
    )


def load_scans(
    session,
    *,
    scope,
    checked_at,
    market_enabled,
    distributions_enabled,
    profiles_enabled,
    fund_cash_sources_enabled,
    stock_profiles_enabled,
    stock_daily_enabled,
    record_sink=None,
):
    if scope not in {"real", "fixture"}:
        raise ScanInvalid()
    with session.no_autoflush:
        if scope == "fixture":
            try:
                fixture_gate(session, "TEST:scans", test_scope=True)
            except AccountConflict:
                raise ScanScopeRejected() from None
        configured = session.get_bind().engine.url.database
        connected = session.scalar(text("SELECT current_database()"))
        if type(configured) is not str or configured != connected:
            raise ScanInvalid()
        fixture_database = "test" in configured.lower().split("_")
        wanted = {
            PROFILE_KEY,
            *(METADATA_KEYS[key] for key in COVERAGE if COMPONENT_SCOPES[key] in {scope, "shared"}),
        }
        rows = session.execute(
            select(PlatformMetadata.key, PlatformMetadata.value).where(
                PlatformMetadata.key.in_(tuple(sorted(wanted)))
            )
        ).all()
    values = {}
    for key, value in rows:
        if key not in wanted or key in values:
            raise ScanInvalid()
        values[key] = value
    result = project_scans(
        values,
        scope=scope,
        checked_at=checked_at,
        market_enabled=market_enabled,
        distributions_enabled=distributions_enabled,
        profiles_enabled=profiles_enabled,
        fund_cash_sources_enabled=fund_cash_sources_enabled,
        stock_profiles_enabled=stock_profiles_enabled,
        stock_daily_enabled=stock_daily_enabled,
        fixture_database=fixture_database,
    )
    if record_sink is not None:
        record_sink(values)
    return result
