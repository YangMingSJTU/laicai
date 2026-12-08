"""Complete bounded strategy overview, projected in one read-only snapshot."""

import re
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import func, or_, select

from laicai.execution.models import SimulationAccount
from laicai.market import categories, strategy_views
from laicai.market.models import Instrument
from laicai.research.pipeline import digest, utc_string
from laicai.research.strategies import observation_views, service
from laicai.research.strategies.models import (
    StrategyInstance,
    StrategyRelease,
    StrategyReleaseVisibility,
)
from laicai.research.strategies.runtime_reads import MAX_RELEASES, load_runtime_reads
from laicai.research.strategies.schemas import StrategyConfig

CONTRACT = "strategy-overview/v1"
CAPACITY = MAX_RELEASES
QUERY_KEYS = {
    "scope",
    "q",
    "category_id",
    "asset_type",
    "algorithm_id",
    "desired_state",
    "actual_state",
    "include_archived",
    "sort",
}
# Only codes emitted by the registered job/evaluation path are public evidence.
# Arbitrary stored diagnostics are not an extension point for this DTO.
REASON_CODES = frozenset(
    """
OK WAITING_WINDOW ALREADY_OBSERVED OBSERVATION_ALREADY_EFFECTIVE DAY_ALREADY_EFFECTIVE
DISPATCH_NOT_REGISTERED INPUT_INSUFFICIENT INPUT_NOT_READY STRATEGY_RUN_FAILED
RESEARCH_DISABLED SCAN_FAILED WINDOW_EXPIRED REGISTERED_CLOCK_INVALID
REGISTERED_RELEASE_INVALID REGISTERED_CALENDAR_INVALID CALENDAR_COVERAGE_EXPIRED
REGISTERED_CONFIG_INVALID REGISTERED_WINDOW_INVALID REGISTERED_MODE_INVALID
FIXTURE_TEST_DATABASE_REQUIRED STRATEGY_STORAGE_INVALID STRATEGY_NOT_RUNNING
INSTANCE_REVISION_CHANGED FUTURE_INPUT FROZEN_STRATEGY_MISMATCH SNAPSHOT_NOT_SEALED
SNAPSHOT_MEMBERSHIP_MISMATCH SOURCE_NOT_VERIFIED CALENDAR_NOT_APPROVED
REGISTERED_WINDOW_MISMATCH IDEMPOTENCY_CONFLICT REGISTERED_CONTEXT_MISMATCH
REGISTERED_VALIDITY_EXPIRED REGISTERED_REQUEST_INVALID FORMAL_SNAPSHOT_REQUIRED
DELIVERY_LEASE_EXPIRED PROCESSING_LEASE_EXPIRED WORKER_LEASE_EXPIRED PROCESSING_FAILED
ATTEMPTS_EXHAUSTED SOURCE_TEMPORARILY_UNAVAILABLE PROVIDER_NOT_REGISTERED INCOMPLETE_BAR
TRADING_DAY_GAP BATCH_RUN_CONTEXT_MISMATCH FIXTURE_DATABASE_REQUIRED
NAIVE_TIME CALENDAR_INVALID CALENDAR_BINDING_MISMATCH EVIDENCE_NOT_YET_AVAILABLE
FIXTURE_IDENTITY_REQUIRED SOURCE_EVIDENCE_INVALID SOURCE_BINDING_MISMATCH
SOURCE_COVERAGE_INCOMPLETE OBSERVATION_KIND_INVALID RELEASE_CONFIG_INVALID
RELEASE_CONFIG_HASH_MISMATCH RELEASE_CODE_HASH_MISMATCH RELEASE_TIMING_INVALID
INPUT_MODE_MISMATCH INSTRUMENT_MISMATCH SEALED_INPUT_MISMATCH
CALENDAR_COVERAGE_INCOMPLETE HISTORICAL_INPUT_NOT_CURRENT OUTSIDE_FORMAL_WINDOW
FORMAL_WINDOW_REQUIRES_FORMAL CALENDAR_FUTURE_COVERAGE_REQUIRED SNAPSHOT_MEMBERSHIP_INVALID
BAR_INVALID FUTURE_OR_INCOMPLETE_INPUT PUBLICATION_TIME_INVALID BAR_HASH_MISMATCH
SNAPSHOT_HASH_MISMATCH ALGORITHM_NOT_REGISTERED HISTORICAL_AVAILABILITY_UNKNOWN
INSTRUMENT_OR_SNAPSHOT_MISMATCH INSUFFICIENT_SAMPLES INVALID_AVAILABILITY_TIME
INVALID_CONFIG INVALID_DATE_ORDER INVALID_PRICE INVALID_VALIDITY_WINDOW LOOKBACK_INVALID
OUTPUT_WEIGHT_INVALID PARAMETERS_INVALID PERIODS_INVALID RISK_LIMITS_INVALID THRESHOLD_INVALID
""".split()
)


def utc_now():
    return observation_views.utc_now()


def _reject(code="STRATEGY_STORAGE_INVALID", status=503):
    raise service.StrategyConflict(code, status=status)


def parse_filters(params):
    pairs = list(params.multi_items())
    values = dict(pairs)
    if len(values) != len(pairs) or not set(values) <= QUERY_KEYS:
        _reject("INVALID_OVERVIEW_QUERY", 422)
    result = {
        "scope": values.get("scope", "real"),
        "q": values.get("q", "").strip(),
        **{
            key: values.get(key) or None
            for key in (
                "category_id",
                "asset_type",
                "algorithm_id",
                "desired_state",
                "actual_state",
            )
        },
        "include_archived": values.get("include_archived", "false"),
        "sort": values.get("sort", "published"),
    }
    if (
        result["scope"] not in ("real", "fixture")
        or len(result["q"]) > 80
        or any(ord(char) < 32 for char in result["q"])
        or result["asset_type"] not in (None, "etf", "stock")
        or result["algorithm_id"] not in (None, "dual-ma", "price-momentum")
        or result["desired_state"] not in (None, "disabled", "running", "paused", "stopped")
        or result["actual_state"]
        not in (None, "disabled", "running", "paused", "stopped", "blocked")
        or result["include_archived"] not in ("true", "false")
        or result["sort"] not in ("published", "name")
        or (
            result["category_id"] is not None
            and re.fullmatch(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*", result["category_id"]) is None
        )
    ):
        _reject("INVALID_OVERVIEW_QUERY", 422)
    result["include_archived"] = result["include_archived"] == "true"
    return result


def _categories():
    try:
        return categories.visible_categories()
    except categories.CategoryConfigurationUnavailable:
        _reject("CATEGORY_CONFIGURATION_INVALID")


def _scope(session, scope):
    actual, _ = strategy_views.storage_identity(session)
    if scope == "fixture":
        if "test" not in actual.lower().split("_"):
            _reject("FIXTURE_TEST_DATABASE_REQUIRED", 403)


def _candidates(session, filters, category_rows):
    identity = StrategyRelease.config["instrument_ids"][0].astext
    query = (
        select(StrategyRelease)
        .outerjoin(
            StrategyReleaseVisibility, StrategyReleaseVisibility.release_id == StrategyRelease.id
        )
        .outerjoin(StrategyInstance, StrategyInstance.release_id == StrategyRelease.id)
        .outerjoin(Instrument, Instrument.id == identity)
    )
    scope = identity.startswith("TEST:")
    query = query.where(or_(scope if filters["scope"] == "fixture" else ~scope, identity.is_(None)))
    if not filters["include_archived"]:
        query = query.where(
            or_(
                StrategyReleaseVisibility.archived.is_(False),
                StrategyReleaseVisibility.release_id.is_(None),
            )
        )
    for key, column in (
        ("asset_type", Instrument.asset_type),
        ("algorithm_id", StrategyRelease.config["algorithm_id"].astext),
        ("desired_state", StrategyInstance.desired_state),
    ):
        if filters[key] is not None:
            query = query.where(column == filters[key])
    if filters["category_id"]:
        members = next(
            row.instrument_ids for row in category_rows if row.id == filters["category_id"]
        )
        query = query.where(identity.in_(members if filters["scope"] == "real" else []))
    if filters["q"]:
        query = query.where(
            or_(
                StrategyRelease.config["name"].astext.icontains(filters["q"], autoescape=True),
                StrategyRelease.config["hypothesis"].astext.icontains(
                    filters["q"], autoescape=True
                ),
                Instrument.name.icontains(filters["q"], autoescape=True),
                Instrument.id.icontains(filters["q"], autoescape=True),
            )
        )
    rows = list(
        session.scalars(
            query.order_by(StrategyRelease.published_at.desc(), StrategyRelease.id).limit(
                CAPACITY + 1
            )
        )
    )
    if len(rows) > CAPACITY:
        _reject("OVERVIEW_CAPACITY_EXCEEDED", 422)
    return rows


def _validate_release(row, reads, now):
    config = StrategyConfig.model_validate(row.config)
    instrument_id = config.instrument_ids[0]
    visibility = reads.visibility.get(row.id)
    instance = reads.instances.get(row.id)
    version = reads.versions.get(row.strategy_version_id)
    if (
        not strategy_views._matches(strategy_views.UUID, row.id)
        or not strategy_views._matches(strategy_views.UUID, row.draft_id)
        or type(row.version) is not int
        or row.version < 1
        or type(row.draft_revision) is not int
        or row.draft_revision < 1
        or row.strategy_version_id != f"strategy:{row.draft_id}:v{row.version}"
        or not strategy_views._matches(strategy_views.HASH, row.config_hash)
        or not strategy_views._matches(strategy_views.HASH, row.code_hash)
        or digest(row.config) != row.config_hash
        or digest(config.model_dump(mode="json")) != row.config_hash
        or not strategy_views._instant(row.published_at)
        or row.published_at > now
        or visibility is None
        or visibility.release_id != row.id
        or type(visibility.archived) is not bool
        or type(visibility.revision) is not int
        or visibility.revision < 1
        or not strategy_views._instant(visibility.updated_at)
        or not row.published_at <= visibility.updated_at <= now
        or instance is None
        or instance.release_id != row.id
        or type(instance.revision) is not int
        or instance.revision < 1
        or instance.desired_state not in ("disabled", "running", "paused", "stopped")
        or not strategy_views._instant(instance.updated_at)
        or not row.published_at <= instance.updated_at <= now
        or version is None
        or version.id != row.strategy_version_id
        or version.code_hash != row.code_hash
        or digest(version.parameters) != digest(config.parameters)
        or version.output_type != config.output_type
    ):
        _reject()
    instrument = reads.instruments.get(instrument_id)
    try:
        if (
            instrument is None
            or instrument.id != instrument_id
            or not strategy_views._matches(strategy_views.INSTRUMENT, instrument_id)
            or not isinstance(instrument.name, str)
            or not instrument.name.strip()
            or not isinstance(instrument.symbol, str)
            or not instrument.symbol
            or instrument.asset_type not in ("etf", "stock")
            or not isinstance(instrument.currency, str)
            or re.fullmatch("[A-Z]{3}", instrument.currency) is None
            or (
                reads.scope == "fixture"
                and (
                    not instrument_id.startswith("TEST:")
                    or instrument.venue != "TEST"
                    or instrument.symbol != instrument_id.removeprefix("TEST:")
                    or instrument.verification_status != "fixture"
                )
            )
            or (
                reads.scope == "real"
                and (
                    instrument_id.startswith("TEST:")
                    or instrument.venue == "TEST"
                    or instrument.id != f"{instrument.venue}:{instrument.symbol}"
                )
            )
        ):
            raise ValueError
        ZoneInfo(instrument.timezone)
    except (ValueError, TypeError, AttributeError, ZoneInfoNotFoundError):
        _reject()
    return config, visibility, instrument


def _accounts(session, ids, scope):
    if not ids:
        return {}
    rows = list(
        session.execute(
            select(SimulationAccount.release_id, func.count(SimulationAccount.id))
            .where(
                SimulationAccount.release_id.in_(ids),
                SimulationAccount.data_mode == scope,
                SimulationAccount.role == "strategy",
                SimulationAccount.archived.is_(False),
            )
            .group_by(SimulationAccount.release_id)
        ).all()
    )
    result = dict(rows)
    if (
        len(rows) > CAPACITY
        or len(result) != len(rows)
        or any(key not in ids or type(value) is not int or value < 1 for key, value in rows)
    ):
        _reject()
    return result


def _runtime_anchors(row, reads, now):
    metadata = observation_views.identity(row)
    instance = reads.instances[row.id]
    keys = observation_views.metadata_keys(row.id)
    reason = reads.values.get(keys["reason"])
    if reason is not None and reason not in REASON_CODES:
        _reject()
    run = reads.runs.get(reads.values.get(keys["run"]))
    # Preserve the old pointer-admissibility rule: a run for another release is
    # not this release's last task, and its fields must never be projected.
    if run is None or (
        run.data_mode != metadata["data_mode"]
        or not isinstance(run.request, dict)
        or run.request.get("job_type") != observation_views.JOB_TYPE
        or run.request.get("release_id") != row.id
        or run.request.get("instance_revision") != instance.revision
        or run.instrument_id != metadata["instrument_id"]
        or run.kind not in ("formal", "initialization")
    ):
        return
    if (
        not strategy_views._matches(strategy_views.UUID, run.id)
        or type(run.request["instance_revision"]) is not int
        or type(run.attempt) is not int
        or not 0 <= run.attempt <= 2**53 - 1
        or type(run.decision_date) is not date
        or run.status
        not in ("queued", "running", "retry_wait", "succeeded", "failed", "missed", "blocked")
        or not strategy_views._instant(run.created_at)
        or not strategy_views._instant(run.updated_at)
        or not row.published_at <= run.created_at <= run.updated_at <= now
        or (run.reason_code is not None and run.reason_code not in REASON_CODES)
    ):
        _reject()


def _expires(runtime, reads, now):
    result = now + timedelta(seconds=60)
    # Do not cache a positive online/registered badge across its own boundary.
    moments = []
    if runtime["worker_status"] == "online":
        moments.append(
            observation_views.moment(runtime["worker_last_scan"]) + observation_views.HEARTBEAT_AGE
        )
    if runtime["registered"]:
        scan = reads.values.get(observation_views.metadata_keys(runtime["release_id"])["scan"])
        moments.append(observation_views.moment(scan) + observation_views.HEARTBEAT_AGE)
    if runtime["latest_observation"] is not None:
        expiry = observation_views.moment(runtime["latest_observation"]["valid_until"])
        if expiry >= now:
            moments.append(expiry)
    if runtime.get("data_mode") == "real" and runtime["instance"]["actual_state"] == "running":
        # Source coverage is tested against the verified calendar's local day.
        # A new local day requires a new read, even with unchanged SQL rows.
        current = runtime["last_run"]
        if current is not None:
            refs = reads.runs[current["id"]].request
        else:
            refs = reads.latest[runtime["release_id"]].input_refs
        snapshot = reads.snapshots.get(refs.get("snapshot_id"))
        calendar = reads.calendars.get(snapshot.calendar_id) if snapshot is not None else None
        if calendar is None:
            _reject()
        zone = ZoneInfo(calendar.timezone)
        next_day = now.astimezone(zone).date() + timedelta(days=1)
        moments.append(datetime.combine(next_day, time.min, tzinfo=zone))
    return min(result, *moments) if moments else result


def overview(session, filters):
    now = utc_now()
    _scope(session, filters["scope"])
    category_rows = _categories()
    if filters["category_id"] not in (None, *(row.id for row in category_rows)):
        _reject("INVALID_OVERVIEW_QUERY", 422)
    rows = _candidates(session, filters, category_rows)
    reads = load_runtime_reads(session, rows, scope=filters["scope"], checked_at=now)
    counts = _accounts(session, reads.release_ids, filters["scope"])
    items, expires = [], now + timedelta(seconds=60)
    for row in rows:
        config, visibility, instrument = _validate_release(row, reads, now)
        _runtime_anchors(row, reads, now)
        latest = reads.latest.get(row.id)
        if latest is not None:
            if (
                not strategy_views._instant(latest.recorded_at)
                or latest.recorded_at > now
                or type(latest.sequence) is not int
                or not 1 <= latest.sequence <= 2**53 - 1
                or type(latest.instance_revision) is not int
                or not 1 <= latest.instance_revision <= reads.instances[row.id].revision
                or (latest.reason_code is not None and latest.reason_code not in REASON_CODES)
            ):
                _reject("STRATEGY_OBSERVATION_STORAGE_INVALID")
            value = observation_views.row_dict(latest, observation_views.identity(row))
            strategy_views._validate_observation(value, config)
        runtime = observation_views.runtime_for_release(session, row, now=now, read_set=reads)
        # Omitted rows can enter an actual-state filter when their positive
        # evidence expires, so their boundary still bounds this whole result.
        expires = min(expires, _expires(runtime, reads, now))
        if (
            filters["actual_state"] is not None
            and runtime["instance"]["actual_state"] != filters["actual_state"]
        ):
            continue
        release = {
            **{
                key: getattr(row, key)
                for key in (
                    "id",
                    "draft_id",
                    "draft_revision",
                    "version",
                    "strategy_version_id",
                    "config",
                    "code_hash",
                    "config_hash",
                )
            },
            "published_at": utc_string(row.published_at),
            "instance": runtime["instance"],
            "archived": visibility.archived,
            "lifecycle": service.visibility_dict(visibility),
        }
        items.append(
            {
                "release": release,
                "instrument": {
                    key: getattr(instrument, key)
                    for key in (
                        "id",
                        "name",
                        "symbol",
                        "venue",
                        "asset_type",
                        "currency",
                        "timezone",
                    )
                },
                "category_ids": [
                    category.id
                    for category in category_rows
                    if filters["scope"] == "real" and instrument.id in category.instrument_ids
                ],
                "runtime": runtime,
                "visible_account_count": counts.get(row.id, 0),
            }
        )
    items.sort(
        key=lambda item: (
            -observation_views.moment(item["release"]["published_at"]).timestamp(),
            item["release"]["id"],
        )
    )
    if filters["sort"] == "name":
        items.sort(key=lambda item: item["release"]["config"]["name"].strip().casefold())
    return {
        "contract": CONTRACT,
        "scope": filters["scope"],
        "checked_at": utc_string(now),
        "expires_at": utc_string(expires),
        "filters": {key: value for key, value in filters.items() if key != "scope"},
        "categories": [{"id": row.id, "label": row.label} for row in category_rows],
        "capacity": CAPACITY,
        "total": len(items),
        "items": items,
    }
