"""Exact-release registration/history directories, never financial or execution work.

Directory reads hash the complete matching thin membership. Only selected account
bindings are admitted; this is not a reconstruction of every account's finances.
Run status and report pointers are current metadata, not frozen report results.
"""

import base64
import hashlib
import json
import re
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import Text, case, func, select
from sqlalchemy.orm import load_only

from laicai.execution import accounts, replay
from laicai.execution.models import SimulationAccount
from laicai.market import experiment_views
from laicai.research.backtests.models import BacktestRun
from laicai.research.strategies import service
from laicai.research.strategies.models import StrategyRelease, StrategyReleaseVisibility
from laicai.research.strategies.schemas import StrategyConfig

MAX_METADATA_BYTES = 8 * 1024 * 1024
MAX_SAFE_INTEGER = 9_007_199_254_740_991
HASH = re.compile(r"[0-9a-f]{64}\Z")
TOKEN = re.compile(r"[A-Za-z0-9_-]{1,2048}\Z")
STATUSES = frozenset({"queued", "running", "retry_wait", "succeeded", "failed", "cancelled"})


class ResultsRejected(ValueError):
    def __init__(self, code="RELEASE_RESULTS_STORAGE_INVALID", status=503):
        self.code, self.status = code, status
        super().__init__(code)


def _require(condition):
    if not condition:
        raise ResultsRejected()


def utc_now():
    return datetime.now(UTC)


def _json(value):
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def encode(value):
    return base64.urlsafe_b64encode(_json(value).encode()).decode().rstrip("=")


def context_id(context):
    return hashlib.sha256(context.encode()).hexdigest()


def decode(value, code):
    try:
        if not isinstance(value, str) or not TOKEN.fullmatch(value):
            raise ValueError
        parsed = json.loads(
            base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)
        )
        if not isinstance(parsed, dict) or encode(parsed) != value:
            raise ValueError
        return parsed
    except (ValueError, TypeError, UnicodeError, OverflowError):
        raise ResultsRejected(code, 422) from None


def _uuid(value):
    try:
        return type(value) is str and str(UUID(value)) == value
    except (ValueError, TypeError, AttributeError):
        return False


def _hash(value):
    return type(value) is str and HASH.fullmatch(value) is not None


def _stamp(value):
    _require(isinstance(value, datetime) and value.utcoffset() is not None)
    return value.astimezone(UTC).isoformat()


def _cash(value):
    _require(isinstance(value, Decimal) and value.is_finite() and 0 < value <= Decimal("1e12"))
    return format(value, "f")


def _subject(session, release_id, instrument_id, scope):
    if not _uuid(release_id) or scope not in {"real", "fixture"}:
        raise ResultsRejected("RELEASE_RESULTS_INVALID_QUERY", 422)
    release = session.get(StrategyRelease, release_id)
    if release is None:
        raise ResultsRejected("RELEASE_NOT_FOUND", 404)
    config = StrategyConfig.model_validate(release.config)
    _require(
        release.id == release_id
        and config.model_dump(mode="json") == release.config
        and service.digest(release.config) == release.config_hash
        and _hash(release.config_hash)
        and _hash(release.code_hash)
        and type(release.version) is int
        and release.version >= 1
        and _uuid(release.draft_id)
        and release.strategy_version_id == f"strategy:{release.draft_id}:v{release.version}"
    )
    _stamp(release.published_at)
    actual_instrument = config.instrument_ids[0]
    if (scope == "fixture") != actual_instrument.startswith("TEST:"):
        raise ResultsRejected("RELEASE_RESULTS_SCOPE_MISMATCH", 403)
    if actual_instrument != instrument_id:
        raise ResultsRejected("RELEASE_RESULTS_SELECTION_MISMATCH", 403)
    experiment_views.require_subject(session, instrument_id, scope)
    visibility = session.get(StrategyReleaseVisibility, release_id)
    _require(visibility is not None and type(visibility.archived) is bool)
    identity = {
        "release_id": release_id,
        "instrument_id": instrument_id,
        "scope": scope,
        "config_hash": release.config_hash,
        "code_hash": release.code_hash,
    }
    return release, visibility, identity, experiment_views.storage_identity(session)


def _bounded_members(rows):
    members, size, previous, seen = [], 2, None, set()
    for member in rows:
        at = datetime.fromisoformat(member["created_at"])
        position = (at, member["id"])
        _require(_uuid(member["id"]) and member["id"] not in seen)
        _require(previous is None or position < previous)
        previous = position
        seen.add(member["id"])
        size += len(_json(member).encode()) + bool(members)
        if size > MAX_METADATA_BYTES:
            raise ResultsRejected("RELEASE_RESULTS_CAPACITY_EXCEEDED")
        members.append(member)
    return members


def _page(members, *, database, kind, identity, limit, context, cursor):
    if type(limit) is not int or not 1 <= limit <= 20:
        raise ResultsRejected("RELEASE_RESULTS_INVALID_QUERY", 422)
    if cursor is not None and context is None:
        raise ResultsRejected("RELEASE_RESULTS_INVALID_CURSOR", 422)
    expected = {
        "version": 1,
        "kind": kind,
        "database": database,
        "identity": identity,
        "limit": limit,
        "members_hash": replay.digest(members),
        "members_count": len(members),
    }
    if context is None:
        context = encode(expected)
    else:
        saved = decode(context, "RELEASE_RESULTS_INVALID_CONTEXT")
        if set(saved) != set(expected) or any(
            _json(saved.get(key)) != _json(expected[key])
            for key in ("version", "kind", "database", "identity", "limit")
        ):
            raise ResultsRejected("RELEASE_RESULTS_INVALID_CONTEXT", 422)
        if (
            type(saved["members_count"]) is not int
            or not 0 <= saved["members_count"] <= MAX_SAFE_INTEGER
            or not _hash(saved["members_hash"])
        ):
            raise ResultsRejected("RELEASE_RESULTS_INVALID_CONTEXT", 422)
        if saved != expected:
            raise ResultsRejected("RELEASE_RESULTS_CONTEXT_CHANGED", 409)
    offset = 0
    if cursor is not None:
        saved = decode(cursor, "RELEASE_RESULTS_INVALID_CURSOR")
        if (
            set(saved) != {"context_id", "offset"}
            or saved.get("context_id") != context_id(context)
            or type(saved.get("offset")) is not int
            or not 0 < saved["offset"] < len(members)
            or saved["offset"] % limit
        ):
            raise ResultsRejected("RELEASE_RESULTS_INVALID_CURSOR", 422)
        offset = saved["offset"]
    stop = offset + limit
    return {
        "context": context,
        "total_count": len(members),
        "next_cursor": encode({"context_id": context_id(context), "offset": stop})
        if stop < len(members)
        else None,
    }, members[offset:stop]


def _account_members(session, identity, include_archived):
    query = select(
        SimulationAccount.id,
        SimulationAccount.release_id,
        SimulationAccount.instrument_id,
        SimulationAccount.data_mode,
        SimulationAccount.role,
        SimulationAccount.currency,
        SimulationAccount.initial_cash,
        SimulationAccount.created_at,
        SimulationAccount.binding_hash,
    ).where(
        SimulationAccount.release_id == identity["release_id"],
        SimulationAccount.instrument_id == identity["instrument_id"],
        SimulationAccount.data_mode == identity["scope"],
        SimulationAccount.role == "strategy",
    )
    if not include_archived:
        query = query.where(SimulationAccount.archived.is_(False))
    query = query.order_by(SimulationAccount.created_at.desc(), SimulationAccount.id.desc())
    for row in session.execute(query.execution_options(yield_per=128)).mappings():
        item = dict(row)
        _require(
            item["release_id"] == identity["release_id"]
            and item["instrument_id"] == identity["instrument_id"]
            and item["data_mode"] == identity["scope"]
            and item["role"] == "strategy"
            and type(item["currency"]) is str
            and re.fullmatch(r"[A-Z]{3}", item["currency"])
            and _hash(item["binding_hash"])
        )
        item["initial_cash"] = _cash(item["initial_cash"])
        item["created_at"] = _stamp(item["created_at"])
        yield item


def account_directory(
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
    release, visibility, identity, database = _subject(session, release_id, instrument_id, scope)
    if type(include_archived) is not bool:
        raise ResultsRejected("RELEASE_RESULTS_INVALID_QUERY", 422)
    members = _bounded_members(
        _account_members(session, identity, include_archived)
        if include_archived or not visibility.archived
        else []
    )
    page, selected = _page(
        members,
        database=database,
        kind="release_accounts",
        identity={**identity, "include_archived": include_archived},
        limit=limit,
        context=context,
        cursor=cursor,
    )
    ids = [member["id"] for member in selected]
    items = []
    if ids:
        sizes = list(
            session.execute(
                select(
                    SimulationAccount.id, func.octet_length(SimulationAccount.binding.cast(Text))
                ).where(SimulationAccount.id.in_(ids))
            )
        )
        _require({row[0] for row in sizes} == set(ids))
        _require(all(type(row[1]) is int and row[1] > 0 for row in sizes))
        if sum(row[1] for row in sizes) > MAX_METADATA_BYTES:
            raise ResultsRejected("RELEASE_RESULTS_CAPACITY_EXCEEDED")
        rows = list(
            session.scalars(
                select(SimulationAccount)
                .where(SimulationAccount.id.in_(ids))
                .options(
                    load_only(
                        SimulationAccount.id,
                        SimulationAccount.release_id,
                        SimulationAccount.instrument_id,
                        SimulationAccount.role,
                        SimulationAccount.data_mode,
                        SimulationAccount.currency,
                        SimulationAccount.initial_cash,
                        SimulationAccount.created_at,
                        SimulationAccount.binding_hash,
                        SimulationAccount.binding,
                        SimulationAccount.archived,
                        raiseload=True,
                    )
                )
                .order_by(SimulationAccount.created_at.desc(), SimulationAccount.id.desc())
            )
        )
        _require([row.id for row in rows] == ids)
        for row, member in zip(rows, selected, strict=True):
            _require(row.binding_hash == member["binding_hash"] and row.data_mode == scope)
            try:
                items.append(experiment_views._choice(session, row))
            except accounts.AccountConflict:
                raise ResultsRejected() from None
    checked = utc_now()
    _require(
        release.published_at <= checked
        and all(
            release.published_at <= datetime.fromisoformat(m["created_at"]) <= checked
            for m in members
        )
    )
    return {
        "contract": "strategy-release-accounts/v1",
        **identity,
        "checked_at": _stamp(checked),
        "include_archived": include_archived,
        "simulation_enabled": False,
        "items": items,
        **page,
    }


def _run_select():
    source = BacktestRun.request
    return select(
        BacktestRun.id,
        BacktestRun.release_id,
        BacktestRun.dataset_id,
        BacktestRun.request_hash,
        BacktestRun.created_at,
        BacktestRun.updated_at,
        BacktestRun.status,
        BacktestRun.reason_code,
        BacktestRun.attempt,
        BacktestRun.report_id,
        source["data_mode"].label("data_mode"),
        source["input"]["instrument_id"].label("instrument_id"),
        source["input"]["currency"].label("currency"),
        source["input"]["start_at"].label("start_at"),
        source["input"]["end_at"].label("end_at"),
        source["input"]["initial_cash"].label("initial_cash"),
        source["input"]["strategy"]["release_id"].label("frozen_release_id"),
        source["input"]["strategy"]["code_hash"].label("frozen_code_hash"),
    )


def _admit_run(row, identity):
    item = dict(row)
    _require(
        _uuid(item["id"])
        and item["release_id"] == identity["release_id"] == item.pop("frozen_release_id")
        and item.pop("frozen_code_hash") == identity["code_hash"]
        and item["instrument_id"] == identity["instrument_id"]
        and item["data_mode"] == identity["scope"]
        and _hash(item["request_hash"])
        and _hash(item["dataset_id"])
        and item["status"] in STATUSES
        and type(item["attempt"]) is int
        and 0 <= item["attempt"] <= MAX_SAFE_INTEGER
        and (item["report_id"] is None or _hash(item["report_id"]))
        and (item["status"] == "succeeded") == (item["report_id"] is not None)
        and (
            item["reason_code"] is None
            or (
                type(item["reason_code"]) is str
                and re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}", item["reason_code"])
            )
        )
        and type(item["currency"]) is str
        and re.fullmatch(r"[A-Z]{3}", item["currency"])
    )
    _require(
        type(item["initial_cash"]) is str
        and re.fullmatch(r"(?:0|[1-9][0-9]*)(?:\.[0-9]{1,2})?", item["initial_cash"])
    )
    _cash(Decimal(item["initial_cash"]))
    for field in ("start_at", "end_at"):
        _require(type(item[field]) is str)
        _require(_stamp(datetime.fromisoformat(item[field])) == item[field])
    _require(datetime.fromisoformat(item["start_at"]) <= datetime.fromisoformat(item["end_at"]))
    _require(item["created_at"] <= item["updated_at"])
    item["created_at"], item["updated_at"] = (
        _stamp(item["created_at"]),
        _stamp(item["updated_at"]),
    )
    item["kind"] = "historical_backtest"
    return item


def _run_rows(session, identity):
    query = (
        _run_select()
        .where(BacktestRun.release_id == identity["release_id"])
        .order_by(BacktestRun.created_at.desc(), BacktestRun.id.desc())
    )
    for row in session.execute(query.execution_options(yield_per=128)).mappings():
        yield _admit_run(row, identity)


def backtest_target(session, release_id, run_id, *, instrument_id, scope, report_id):
    """Admit one explicit report target without enumerating its directory."""
    if not _uuid(run_id) or not _hash(report_id):
        raise ResultsRejected("RELEASE_RESULTS_INVALID_QUERY", 422)
    release, _, identity, _ = _subject(session, release_id, instrument_id, scope)
    frozen = BacktestRun.request["strategy_config"]
    size = func.octet_length(frozen.cast(Text))
    query = (
        _run_select()
        .add_columns(
            size.label("frozen_config_bytes"),
            case((size <= MAX_METADATA_BYTES, frozen), else_=None).label("frozen_config"),
        )
        .where(BacktestRun.release_id == release_id, BacktestRun.id == run_id)
    )
    row = session.execute(query).mappings().one_or_none()
    if row is None:
        raise ResultsRejected("BACKTEST_RUN_NOT_FOUND", 404)
    value = dict(row)
    config_bytes, config = value.pop("frozen_config_bytes"), value.pop("frozen_config")
    _require(type(config_bytes) is int and config_bytes > 0)
    if config_bytes > MAX_METADATA_BYTES:
        raise ResultsRejected("RELEASE_RESULTS_CAPACITY_EXCEEDED")
    _require(type(config) is dict)
    original = StrategyConfig.model_validate(config)
    _require(
        original.model_dump(mode="json") == config == release.config
        and service.digest(config) == identity["config_hash"]
    )
    item = _admit_run(value, identity)
    _require(item["id"] == run_id)
    if len(_json({"item": item, "strategy_config": config}).encode()) > MAX_METADATA_BYTES:
        raise ResultsRejected("RELEASE_RESULTS_CAPACITY_EXCEEDED")
    checked = utc_now()
    _require(
        release.published_at
        <= datetime.fromisoformat(item["created_at"])
        <= datetime.fromisoformat(item["updated_at"])
        <= checked
    )
    if item["status"] != "succeeded" or item["report_id"] != report_id:
        raise ResultsRejected("RELEASE_RESULTS_REPORT_CHANGED", 409)
    return {
        "contract": "strategy-release-backtest/v1",
        **identity,
        "checked_at": _stamp(checked),
        "item": {key: value for key, value in item.items() if key != "request_hash"},
    }


def backtest_directory(
    session, release_id, *, instrument_id, scope, limit=20, context=None, cursor=None
):
    release, _, identity, database = _subject(session, release_id, instrument_id, scope)
    current = {}

    def originals():
        for row in _run_rows(session, identity):
            current[row["id"]] = {key: value for key, value in row.items() if key != "request_hash"}
            yield {
                key: value
                for key, value in row.items()
                if key not in {"status", "reason_code", "attempt", "report_id", "updated_at"}
            }

    members = _bounded_members(originals())
    page, selected = _page(
        members,
        database=database,
        kind="release_backtests",
        identity=identity,
        limit=limit,
        context=context,
        cursor=cursor,
    )
    checked = utc_now()
    _require(
        release.published_at <= checked
        and all(
            release.published_at
            <= datetime.fromisoformat(row["created_at"])
            <= datetime.fromisoformat(row["updated_at"])
            <= checked
            for row in current.values()
        )
    )
    return {
        "contract": "strategy-release-backtests/v1",
        **identity,
        "checked_at": _stamp(checked),
        "items": [current[m["id"]] for m in selected],
        **page,
    }
