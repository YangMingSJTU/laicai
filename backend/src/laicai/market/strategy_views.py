"""Lock-free market projections for an explicitly selected registered release.

These reads neither choose a release nor evaluate, dispatch, or trade. History
contexts bind the committed cohort, not just its maximum sequence number.
"""

import base64
import json
import re
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from pydantic import ValidationError
from sqlalchemy import select, text

from laicai.market.capabilities import research_disabled
from laicai.market.models import Instrument, StrategyVersion
from laicai.research.pipeline import digest, utc_string
from laicai.research.strategies import observation_views, service
from laicai.research.strategies.models import (
    StrategyInstance,
    StrategyRelease,
    StrategyReleaseVisibility,
)
from laicai.research.strategies.observation_models import StrategyObservation
from laicai.research.strategies.schemas import StrategyConfig

CONTRACT = "market-strategies/v1"
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\Z")
HASH = re.compile(r"[0-9a-f]{64}\Z")
INSTRUMENT = re.compile(r"[A-Z][A-Z0-9_]{0,15}:[A-Za-z0-9._-]{1,47}\Z")
TOKEN = re.compile(r"[A-Za-z0-9_-]{1,2048}\Z")


def utc_now():
    return datetime.now(UTC)


def _reject(code, status=503):
    raise service.StrategyConflict(code, status=status)


def _matches(pattern, value):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def _instant(value):
    return isinstance(value, datetime) and value.utcoffset() is not None


def _encode(value):
    return (
        base64.urlsafe_b64encode(json.dumps(value, sort_keys=True, separators=(",", ":")).encode())
        .decode()
        .rstrip("=")
    )


def _decode(token, code):
    try:
        if not _matches(TOKEN, token):
            raise ValueError
        result = json.loads(
            base64.b64decode(token + "=" * (-len(token) % 4), altchars=b"-_", validate=True)
        )
        if not isinstance(result, dict) or _encode(result) != token:
            raise ValueError
        return result
    except (ValueError, UnicodeError):
        _reject(code, 422)


def storage_identity(session):
    engine = session.get_bind().engine
    actual = session.scalar(text("SELECT current_database()"))
    if not isinstance(actual, str) or actual != engine.url.database:
        _reject("DATABASE_IDENTITY_MISMATCH")
    oid = session.scalar(text("SELECT oid FROM pg_database WHERE datname = current_database()"))
    if type(oid) is not int or oid <= 0:
        _reject("DATABASE_IDENTITY_MISMATCH")
    return actual, digest(
        {"host": engine.url.host, "port": engine.url.port, "database": actual, "oid": oid}
    )


def _subject(session, instrument_id, scope, include_archived, now):
    if (
        not _matches(INSTRUMENT, instrument_id)
        or scope not in ("real", "fixture")
        or type(include_archived) is not bool
        or not _instant(now)
    ):
        _reject("INVALID_MARKET_STRATEGY_QUERY", 422)
    if scope == "fixture" and not instrument_id.startswith("TEST:"):
        _reject("FIXTURE_TEST_INSTRUMENT_REQUIRED", 403)
    if scope == "real" and instrument_id.startswith("TEST:"):
        _reject("STRATEGY_SCOPE_MISMATCH", 403)
    database, fingerprint = storage_identity(session)
    if scope == "fixture" and "test" not in database.lower().split("_"):
        _reject("FIXTURE_TEST_DATABASE_REQUIRED", 403)
    instrument = session.get(Instrument, instrument_id)
    if instrument is None:
        _reject("INSTRUMENT_NOT_FOUND", 404)
    try:
        if (
            instrument.id != instrument_id
            or not isinstance(instrument.name, str)
            or not instrument.name.strip()
            or not re.fullmatch(r"[A-Z]{3}", instrument.currency)
            or (
                scope == "fixture"
                and (
                    instrument.venue != "TEST"
                    or instrument.symbol != instrument_id.removeprefix("TEST:")
                    or instrument.verification_status != "fixture"
                )
            )
            or (scope == "real" and instrument.venue == "TEST")
        ):
            raise ValueError
        ZoneInfo(instrument.timezone)
    except (ValueError, TypeError, AttributeError, KeyError):
        _reject("CATALOG_UNAVAILABLE")
    return instrument, fingerprint


def _common(instrument_id, scope, include_archived, now):
    return {
        "contract": CONTRACT,
        "scope": scope,
        "instrument_id": instrument_id,
        "include_archived": include_archived,
        "as_of": utc_string(now),
    }


def _release(session, row, instrument_id, include_archived, now):
    """Validate immutable release anchors without executing the loaded algorithm."""
    if row is None:
        _reject("STRATEGY_RELEASE_NOT_FOUND", 404)
    try:
        config = StrategyConfig.model_validate(row.config)
        if config.instrument_ids != (instrument_id,):
            _reject("STRATEGY_RELEASE_IDENTITY_MISMATCH", 409)
        visibility = session.get(StrategyReleaseVisibility, row.id)
        instance = session.get(StrategyInstance, row.id)
        version = session.get(StrategyVersion, row.strategy_version_id)
        if (
            not _matches(UUID, row.id)
            or not _matches(UUID, row.draft_id)
            or type(row.version) is not int
            or row.version < 1
            or type(row.draft_revision) is not int
            or row.draft_revision < 1
            or row.strategy_version_id != f"strategy:{row.draft_id}:v{row.version}"
            or not _matches(HASH, row.config_hash)
            or not _matches(HASH, row.code_hash)
            or digest(row.config) != row.config_hash
            or not _instant(row.published_at)
            or row.published_at > now
            or visibility is None
            or visibility.release_id != row.id
            or type(visibility.archived) is not bool
            or type(visibility.revision) is not int
            or visibility.revision < 1
            or not _instant(visibility.updated_at)
            or visibility.updated_at < row.published_at
            or visibility.updated_at > now
            or instance is None
            or instance.release_id != row.id
            or type(instance.revision) is not int
            or instance.revision < 1
            or instance.desired_state not in ("disabled", "running", "paused", "stopped")
            or not _instant(instance.updated_at)
            or instance.updated_at < row.published_at
            or instance.updated_at > now
            or version is None
            or version.id != row.strategy_version_id
            or version.code_hash != row.code_hash
            or version.parameters != config.parameters
            or version.output_type != config.output_type
        ):
            raise ValueError
    except service.StrategyConflict:
        raise
    except (ValidationError, ValueError, TypeError, AttributeError):
        _reject("STRATEGY_STORAGE_INVALID")
    if visibility.archived and not include_archived:
        _reject("STRATEGY_RELEASE_ARCHIVED", 403)
    return config, visibility, instance


def _choice(row, config, visibility):
    return {
        "release_id": row.id,
        "draft_id": row.draft_id,
        "name": config.name,
        "version": row.version,
        "strategy_version_id": row.strategy_version_id,
        "algorithm_id": config.algorithm_id,
        "config_hash": row.config_hash,
        "code_hash": row.code_hash,
        "published_at": utc_string(row.published_at),
        "archived": visibility.archived,
    }


def _context(context, *, kind, database, identity, limit, now):
    if type(limit) is not int or not 1 <= limit <= 20:
        _reject("INVALID_MARKET_STRATEGY_QUERY", 422)
    if context is None:
        return None
    saved = _decode(context, "INVALID_MARKET_STRATEGY_CONTEXT")
    fields = {
        "version",
        "kind",
        "database",
        "identity",
        "limit",
        "as_of",
        "members_hash",
        "members_count",
    }
    if kind == "observations":
        fields.add("watermark")
    try:
        stamp = datetime.fromisoformat(saved["as_of"])
        if (
            set(saved) != fields
            or type(saved["version"]) is not int
            or saved["version"] != 1
            or saved["kind"] != kind
            or saved["database"] != database
            or type(saved["identity"]) is not dict
            or _encode(saved["identity"]) != _encode(identity)
            or type(saved["limit"]) is not int
            or saved["limit"] != limit
            or not _instant(stamp)
            or stamp.utcoffset().total_seconds() != 0
            or stamp > now
            or utc_string(stamp) != saved["as_of"]
            or not _matches(HASH, saved["members_hash"])
            or type(saved["members_count"]) is not int
            or saved["members_count"] < 0
            or (
                kind == "observations"
                and (
                    type(saved["watermark"]) is not int or not 0 <= saved["watermark"] <= 2**53 - 1
                )
            )
        ):
            raise ValueError
    except (ValueError, TypeError, KeyError, AttributeError):
        _reject("INVALID_MARKET_STRATEGY_CONTEXT", 422)
    return saved


def _page(members, *, saved, kind, database, identity, limit, now, context, cursor, watermark=None):
    if cursor is not None and context is None:
        _reject("INVALID_MARKET_STRATEGY_CURSOR", 422)
    expected = {
        "version": 1,
        "kind": kind,
        "database": database,
        "identity": identity,
        "limit": limit,
        "as_of": saved["as_of"] if saved else utc_string(now),
        "members_hash": digest(members),
        "members_count": len(members),
    }
    if kind == "observations":
        expected["watermark"] = watermark
    if saved is not None and saved != expected:
        _reject("MARKET_STRATEGY_CONTEXT_CHANGED", 409)
    context = context or _encode(expected)
    offset = 0
    if cursor is not None:
        value = _decode(cursor, "INVALID_MARKET_STRATEGY_CURSOR")
        if (
            set(value) != {"context_hash", "offset"}
            or value["context_hash"] != digest(context)
            or type(value["offset"]) is not int
            or not 0 < value["offset"] < len(members)
            or value["offset"] % limit
        ):
            _reject("INVALID_MARKET_STRATEGY_CURSOR", 422)
        offset = value["offset"]
    stop = offset + limit
    return {
        "as_of": expected["as_of"],
        "context": context,
        "total_count": len(members),
        "next_cursor": _encode({"context_hash": digest(context), "offset": stop})
        if stop < len(members)
        else None,
    }, slice(offset, stop)


def directory(
    session, *, instrument_id, scope, include_archived=False, limit=20, context=None, cursor=None
):
    now = utc_now()
    _, database = _subject(session, instrument_id, scope, include_archived, now)
    common = _common(instrument_id, scope, include_archived, now)
    saved = _context(
        context,
        kind="directory",
        database=database,
        identity={key: common[key] for key in common if key != "as_of"},
        limit=limit,
        now=now,
    )
    # Missing visibility/instance metadata is corruption, not an empty directory.
    query = select(StrategyRelease).where(
        StrategyRelease.config["instrument_ids"] == [instrument_id]
    )
    rows = list(
        session.scalars(
            query.order_by(StrategyRelease.published_at.desc(), StrategyRelease.id.desc())
        )
    )
    choices = []
    for row in rows:
        config, visibility, _ = _release(session, row, instrument_id, True, now)
        if include_archived or not visibility.archived:
            choices.append(_choice(row, config, visibility))
    page, selected = _page(
        choices,
        saved=saved,
        kind="directory",
        database=database,
        identity={key: common[key] for key in common if key != "as_of"},
        limit=limit,
        now=now,
        context=context,
        cursor=cursor,
    )
    return {**common, **page, "items": choices[selected]}


def summary(session, release_id, *, instrument_id, scope, include_archived=False):
    now = utc_now()
    instrument, _ = _subject(session, instrument_id, scope, include_archived, now)
    if not _matches(UUID, release_id):
        _reject("INVALID_MARKET_STRATEGY_QUERY", 422)
    row = session.get(StrategyRelease, release_id)
    config, visibility, _ = _release(session, row, instrument_id, include_archived, now)
    # Read the original candidate before the legacy runtime's mode filter. A
    # malformed newest binding must fail closed, not reveal an older good row.
    latest_row = session.scalar(
        select(StrategyObservation)
        .where(StrategyObservation.release_id == release_id, StrategyObservation.recorded_at <= now)
        .order_by(StrategyObservation.decision_date.desc(), StrategyObservation.sequence.desc())
        .limit(1)
    )
    latest = None
    if latest_row is not None:
        latest = observation_views.row_dict(latest_row, observation_views.identity(row))
        _validate_observation(latest, config)
    runtime = observation_views.runtime_for_release(session, row, now=now)
    if runtime["latest_observation"] != latest:
        _reject("STRATEGY_OBSERVATION_STORAGE_INVALID")
    release = {
        "id": row.id,
        "draft_id": row.draft_id,
        "draft_revision": row.draft_revision,
        "version": row.version,
        "strategy_version_id": row.strategy_version_id,
        "config": row.config,
        "code_hash": row.code_hash,
        "config_hash": row.config_hash,
        "published_at": utc_string(row.published_at),
        "instance": runtime["instance"],
        "archived": visibility.archived,
        "lifecycle": service.visibility_dict(visibility),
    }
    return {
        **_common(instrument_id, scope, include_archived, now),
        "release": release,
        "runtime": runtime,
        "instrument_research_enabled": not research_disabled(instrument),
    }


def _validate_observation(value, config: StrategyConfig):
    if (
        any(not _matches(HASH, value[key]) for key in ("id", "contract_hash"))
        or not _matches(UUID, value["run_id"])
        or any(
            not _matches(HASH, value["inputs"][key])
            for key in ("snapshot_id", "input_hash", "source_observation_id")
        )
        or any(
            type(value[key]) is not int or value[key] < 1
            for key in ("attempt", "instance_revision")
        )
        or not isinstance(value["explanation"], str)
        or not value["explanation"].strip()
        or not isinstance(value["limitations"], list)
        or any(not isinstance(item, str) or not item for item in value["limitations"])
        or (value["status"] == "valid" and value["inputs"]["sample_count"] < config.minimum_history)
    ):
        _reject("STRATEGY_OBSERVATION_STORAGE_INVALID")


def history(
    session,
    release_id,
    *,
    instrument_id,
    scope,
    include_archived=False,
    limit=20,
    context=None,
    cursor=None,
):
    now = utc_now()
    _, database = _subject(session, instrument_id, scope, include_archived, now)
    if not _matches(UUID, release_id):
        _reject("INVALID_MARKET_STRATEGY_QUERY", 422)
    row = session.get(StrategyRelease, release_id)
    config, _, _ = _release(session, row, instrument_id, include_archived, now)
    common = _common(instrument_id, scope, include_archived, now)
    anchors = {
        key: getattr(row, key) for key in ("strategy_version_id", "config_hash", "code_hash")
    }
    anchors["release_id"] = row.id
    identity = {key: common[key] for key in common if key != "as_of"} | anchors
    saved = _context(
        context, kind="observations", database=database, identity=identity, limit=limit, now=now
    )
    cutoff = datetime.fromisoformat(saved["as_of"]) if saved else now
    query = select(StrategyObservation).where(
        StrategyObservation.release_id == release_id, StrategyObservation.recorded_at <= cutoff
    )
    if saved:
        query = query.where(StrategyObservation.sequence <= saved["watermark"])
    rows = list(session.scalars(query.order_by(StrategyObservation.sequence.desc())))
    if any(type(item.sequence) is not int or not 1 <= item.sequence <= 2**53 - 1 for item in rows):
        _reject("STRATEGY_OBSERVATION_STORAGE_INVALID")
    watermark = saved["watermark"] if saved else max((item.sequence for item in rows), default=0)
    items, members = [], []
    metadata = observation_views.identity(row)
    for item in rows:
        value = observation_views.row_dict(item, metadata)
        _validate_observation(value, config)
        items.append(value)
        members.append({"sequence": item.sequence, "observation": value})
    page, selected = _page(
        members,
        saved=saved,
        kind="observations",
        database=database,
        identity=identity,
        limit=limit,
        now=now,
        context=context,
        cursor=cursor,
        watermark=watermark,
    )
    return {**common, **anchors, **page, "items": items[selected]}
