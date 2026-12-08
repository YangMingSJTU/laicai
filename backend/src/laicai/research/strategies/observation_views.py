"""Read registered strategy facts and scanner evidence; never evaluate or enqueue."""

import base64
import json
import re
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from laicai.market import source_policy
from laicai.market.capabilities import research_disabled
from laicai.market.models import (
    BarRevision,
    CalendarSnapshot,
    DataSnapshot,
    Instrument,
    Observation,
    SnapshotBar,
)
from laicai.platform.models import PlatformMetadata, ResearchRun
from laicai.research.pipeline import STRATEGY_ID, SourceEvidence, digest, utc_string
from laicai.research.strategies import registry, service
from laicai.research.strategies.models import StrategyInstance, StrategyRelease
from laicai.research.strategies.observation_models import StrategyObservation
from laicai.research.strategies.schemas import StrategyConfig

JOB_TYPE = "registered_strategy_observation/v1"
HEARTBEAT_AGE = timedelta(minutes=3)
TOKEN_FIELDS = {
    "version",
    "release_id",
    "config_hash",
    "code_hash",
    "data_mode",
    "as_of",
    "sequence",
}


def utc_now() -> datetime:
    return datetime.now(UTC)


def metadata_keys(release_id: str) -> dict[str, str]:
    return {
        name: f"strategy-observe:{release_id}:{name}"
        for name in ("scan", "revision", "reason", "retry", "run")
    }


def moment(value) -> datetime | None:
    try:
        result = datetime.fromisoformat(value) if isinstance(value, str) else value
        return result if isinstance(result, datetime) and result.utcoffset() is not None else None
    except ValueError:
        return None


def fresh(value: datetime | None, now: datetime) -> bool:
    return value is not None and timedelta(0) <= now - value <= HEARTBEAT_AGE


def identity(release: StrategyRelease) -> dict:
    config = StrategyConfig.model_validate(release.config)
    instrument_id = config.instrument_ids[0]
    return {
        "release_id": release.id,
        "instrument_id": instrument_id,
        "strategy_version_id": release.strategy_version_id,
        "algorithm_id": config.algorithm_id,
        "config_hash": release.config_hash,
        "code_hash": release.code_hash,
        "data_mode": "fixture" if instrument_id.startswith("TEST:") else "real",
    }


def fixture_gate(session: Session, metadata: dict) -> None:
    if metadata["data_mode"] == "fixture":
        database = session.scalar(text("SELECT current_database()"))
        if not isinstance(database, str) or "test" not in database.lower().split("_"):
            raise service.StrategyConflict("FIXTURE_TEST_DATABASE_REQUIRED", status=403)


def is_hash(value) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def row_dict(row: StrategyObservation, metadata: dict) -> dict:
    if (
        row.release_id != metadata["release_id"]
        or row.strategy_version_id != metadata["strategy_version_id"]
        or row.data_mode != metadata["data_mode"]
        or row.config_hash != metadata["config_hash"]
        or row.code_hash != metadata["code_hash"]
    ):
        raise service.StrategyConflict("STRATEGY_OBSERVATION_STORAGE_INVALID", status=503)
    refs = row.input_refs
    cutoff = moment(refs.get("cutoff")) if isinstance(refs, dict) else None
    count = refs.get("sample_count") if isinstance(refs, dict) else None
    sources = refs.get("sources") if isinstance(refs, dict) else None
    if (
        cutoff is None
        or type(count) is not int
        or count < 1
        or not isinstance(refs.get("calendar_id"), str)
        or not refs["calendar_id"]
        or refs.get("snapshot_id") != row.snapshot_id
        or refs.get("source_observation_id") != row.source_observation_id
        or not is_hash(refs.get("source_observation_id"))
        or not is_hash(refs.get("calendar_snapshot_id"))
        or not is_hash(refs.get("calendar_evidence_hash"))
        or not isinstance(sources, list)
        or not sources
        or any(
            not isinstance(source, dict)
            or set(source) != {"source_id", "evidence_hash", "evidence_refs"}
            or not isinstance(source["source_id"], str)
            or not 1 <= len(source["source_id"]) <= 128
            or not is_hash(source["evidence_hash"])
            or not isinstance(source["evidence_refs"], list)
            or not source["evidence_refs"]
            or any(not isinstance(ref, str) or not ref for ref in source["evidence_refs"])
            for source in sources
        )
    ):
        raise service.StrategyConflict("STRATEGY_OBSERVATION_STORAGE_INVALID", status=503)
    result = {
        "id": row.id,
        **metadata,
        "kind": row.kind,
        "status": row.status,
        "direction": row.direction,
        "target_weight": format(row.target_weight, "f") if row.target_weight is not None else None,
        "cash_weight": format(row.cash_weight, "f") if row.cash_weight is not None else None,
        "reason_code": row.reason_code,
        "decision_date": row.decision_date.isoformat(),
        "generated_at": utc_string(row.generated_at),
        "recorded_at": utc_string(row.recorded_at),
        "valid_until": utc_string(row.valid_until),
        "explanation": row.explanation,
        "metrics": row.metrics,
        "limitations": row.limitations,
        "inputs": {
            "snapshot_id": row.snapshot_id,
            "input_hash": row.input_hash,
            "source_observation_id": refs["source_observation_id"],
            "calendar_snapshot_id": refs["calendar_snapshot_id"],
            "calendar_id": refs.get("calendar_id"),
            "calendar_evidence_hash": refs["calendar_evidence_hash"],
            "cutoff": utc_string(cutoff),
            "sample_count": count,
            "sources": [
                {
                    "source_id": source["source_id"],
                    "evidence_hash": source["evidence_hash"],
                    "evidence_refs": list(source["evidence_refs"]),
                }
                for source in sources
            ],
        },
        "run_id": row.run_id,
        "attempt": row.attempt,
        "instance_revision": row.instance_revision,
        "contract_hash": row.contract_hash,
    }
    if (
        row.kind not in ("formal", "initialization")
        or row.status not in ("valid", "insufficient")
        or not cutoff <= row.generated_at <= row.recorded_at
        or row.recorded_at >= row.valid_until
        or (
            row.status == "insufficient"
            and any(
                value is not None for value in (row.direction, row.target_weight, row.cash_weight)
            )
        )
        or (
            row.status == "valid"
            and (
                row.direction not in ("bullish", "bearish", "neutral")
                or not isinstance(row.target_weight, Decimal)
                or not isinstance(row.cash_weight, Decimal)
                or not row.target_weight.is_finite()
                or not row.cash_weight.is_finite()
                or not Decimal(0) <= row.target_weight <= 1
                or row.target_weight + row.cash_weight != 1
                or (row.direction != "bullish" and row.target_weight != 0)
                or row.reason_code is not None
            )
        )
        or (row.status == "insufficient" and not row.reason_code)
        or (row.status == "insufficient" and row.metrics != [])
    ):
        raise service.StrategyConflict("STRATEGY_OBSERVATION_STORAGE_INVALID", status=503)
    if not isinstance(row.metrics, list) or any(
        not isinstance(metric, dict)
        or set(metric) != {"key", "label", "value", "unit"}
        or any(not isinstance(metric[key], str) or not metric[key] for key in metric)
        or metric["unit"] not in ("price", "ratio", "integer")
        for metric in row.metrics
    ):
        raise service.StrategyConflict("STRATEGY_OBSERVATION_STORAGE_INVALID", status=503)
    try:
        if any(not Decimal(metric["value"]).is_finite() for metric in row.metrics):
            raise ValueError
    except (ValueError, ArithmeticError):
        raise service.StrategyConflict("STRATEGY_OBSERVATION_STORAGE_INVALID", status=503) from None
    return result


def scoped_query(metadata: dict):
    return select(StrategyObservation).where(
        StrategyObservation.release_id == metadata["release_id"],
        StrategyObservation.data_mode == metadata["data_mode"],
    )


def runtime(session: Session, release_id: str, *, now: datetime | None = None) -> dict:
    release = service.get_release(session, release_id)
    return runtime_for_release(session, release, now=now)


def evidence_reason(session, metadata, run, latest, now, *, read_set=None) -> str | None:
    """Current approval/coverage controls execution, never erases readable history."""
    if metadata["data_mode"] != "real":
        return None
    refs = run.request if run is not None else (latest.input_refs if latest is not None else {})
    calendar_id, calendar_hash = refs.get("calendar_id"), refs.get("calendar_evidence_hash")
    if not calendar_id or source_policy.REAL_CALENDAR_APPROVALS.get(calendar_id) != calendar_hash:
        return "CALENDAR_NOT_APPROVED"
    sources = (
        refs.get("sources")
        if run is None
        else [
            {"source_id": refs.get("source_id"), "evidence_hash": refs.get("source_evidence_hash")}
        ]
    )
    if (
        not isinstance(sources, list)
        or not sources
        or any(
            not isinstance(item, dict)
            or not item.get("source_id")
            or not item.get("evidence_hash")
            or source_policy.REAL_SOURCE_APPROVALS.get(item["source_id"]) != item["evidence_hash"]
            for item in sources
        )
    ):
        return "SOURCE_NOT_VERIFIED"
    snapshot = (
        read_set.snapshots.get(refs.get("snapshot_id"))
        if read_set is not None
        else session.get(DataSnapshot, refs.get("snapshot_id"))
    )
    if snapshot is None:
        return "INPUT_NOT_READY"
    if (
        snapshot.data_mode != "real"
        or snapshot.instrument_id != metadata["instrument_id"]
        or moment(snapshot.cutoff) is None
        or moment(now) is None
        or snapshot.cutoff > now
    ):
        return "SNAPSHOT_MEMBERSHIP_MISMATCH"
    calendar = (
        read_set.calendars.get(snapshot.calendar_id)
        if read_set is not None
        else session.get(CalendarSnapshot, snapshot.calendar_id)
    )
    if calendar is None:
        return "CALENDAR_NOT_READY"
    if calendar.id != refs.get("calendar_snapshot_id"):
        return "CALENDAR_BINDING_MISMATCH"
    from laicai.research.strategies.observation_contract import ObservationRejected, _calendar

    try:
        verified = _calendar(calendar, "real", snapshot.cutoff)
        if verified.calendar_id != calendar_id or verified.evidence_hash != calendar_hash:
            return "CALENDAR_BINDING_MISMATCH"
        local_day = now.astimezone(ZoneInfo(verified.timezone)).date()
    except ObservationRejected as error:
        return error.code
    except (ZoneInfoNotFoundError, ValueError, TypeError):
        return "CALENDAR_INVALID"
    evidence = (
        read_set.evidence.get(refs.get("snapshot_id"), [])
        if read_set is not None
        else list(
            session.scalars(
                select(BarRevision.source_evidence)
                .join(SnapshotBar, SnapshotBar.bar_id == BarRevision.id)
                .where(
                    SnapshotBar.snapshot_id == refs.get("snapshot_id"),
                    BarRevision.data_mode == "real",
                )
            )
        )
    )
    if not evidence:
        return "INPUT_NOT_READY"
    for item in evidence:
        source = SourceEvidence.model_validate(item)
        if source_policy.REAL_SOURCE_APPROVALS.get(source.source_id) != source.evidence_hash:
            return "SOURCE_NOT_VERIFIED"
        if source.covered_end < local_day or source.reviewed_at > now:
            return "SOURCE_COVERAGE_INCOMPLETE"
    return None


def runtime_for_release(
    session: Session, release: StrategyRelease, *, now=None, read_set=None
) -> dict:
    now = now or utc_now()
    metadata = identity(release)
    if read_set is not None:
        read_set.check(release.id, now)
        if metadata["data_mode"] != read_set.scope:
            raise service.StrategyConflict("STRATEGY_STORAGE_INVALID", status=503)
        instance = read_set.instances.get(release.id)
        instrument = read_set.instruments.get(metadata["instrument_id"])
    else:
        fixture_gate(session, metadata)
        instance = session.get(StrategyInstance, release.id)
        instrument = session.get(Instrument, metadata["instrument_id"], populate_existing=True)
    instance_view = service.instance_dict(instance)
    keys = metadata_keys(release.id)
    heartbeat_key = f"registered_observation_scan.{metadata['data_mode']}"
    values = (
        read_set.values
        if read_set is not None
        else dict(
            session.execute(
                select(PlatformMetadata.key, PlatformMetadata.value).where(
                    PlatformMetadata.key.in_((*keys.values(), heartbeat_key))
                )
            ).all()
        )
    )
    heartbeat = moment(values.get(heartbeat_key))
    last_scan = moment(values.get(keys["scan"]))
    worker_status = (
        "online"
        if fresh(heartbeat, now)
        else ("late" if heartbeat is not None and heartbeat < now else "unknown")
    )
    latest = (
        read_set.latest.get(release.id)
        if read_set is not None
        else session.scalar(
            scoped_query(metadata)
            .where(StrategyObservation.recorded_at <= now)
            .order_by(StrategyObservation.decision_date.desc(), StrategyObservation.sequence.desc())
            .limit(1)
        )
    )
    run = (
        (
            read_set.runs.get(values[keys["run"]])
            if read_set is not None
            else session.get(ResearchRun, values[keys["run"]])
        )
        if values.get(keys["run"])
        else None
    )
    if run is not None and (
        run.data_mode != metadata["data_mode"]
        or not isinstance(run.request, dict)
        or run.request.get("job_type") != JOB_TYPE
        or run.request.get("release_id") != release.id
        or run.request.get("instance_revision") != instance.revision
        or run.instrument_id != metadata["instrument_id"]
        or run.kind not in ("formal", "initialization")
    ):
        run = None
    registered = bool(
        fresh(last_scan, now)
        and values.get(keys["revision"]) == str(instance.revision)
        and (
            run is not None
            or (latest is not None and latest.instance_revision == instance.revision)
        )
    )
    reason = values.get(keys["reason"]) or "DISPATCH_NOT_REGISTERED"
    if run is not None and run.status in ("failed", "missed", "blocked"):
        reason = run.reason_code or "STRATEGY_RUN_FAILED"
    if (
        latest is not None
        and latest.instance_revision == instance.revision
        and latest.status == "insufficient"
    ):
        reason = "INPUT_INSUFFICIENT"
    if instance.desired_state == "running":
        if research_disabled(instrument):
            reason = "RESEARCH_DISABLED"
        elif release.config_hash != digest(release.config):
            reason = "FROZEN_CONFIG_MISMATCH"
        elif release.code_hash != registry.CODE_HASH:
            reason = "FROZEN_STRATEGY_UNAVAILABLE"
        elif metadata["data_mode"] == "real" and (
            not source_policy.REAL_SOURCE_APPROVALS or not source_policy.REAL_CALENDAR_APPROVALS
        ):
            reason = "SOURCE_NOT_VERIFIED"
        elif worker_status != "online":
            reason = "STRATEGY_WORKER_NOT_ONLINE"
        elif not registered:
            reason = "DISPATCH_NOT_REGISTERED"
        elif source_reason := evidence_reason(
            session, metadata, run, latest, now, read_set=read_set
        ):
            reason = source_reason
        elif reason in (
            "OK",
            "WAITING_WINDOW",
            "ALREADY_OBSERVED",
            "OBSERVATION_ALREADY_EFFECTIVE",
        ):
            instance_view.update(
                actual_state="running",
                reason_code=None,
                reason="专用后台扫描在线，本轮观察任务已登记；结果以实际记录为准。",
            )
        if instance_view["actual_state"] != "running":
            instance_view.update(
                actual_state="blocked",
                reason_code=reason,
                reason={
                    "RESEARCH_DISABLED": "该品种仅展示行情，已停用策略研究；既有观察保留为历史。",
                    "FROZEN_CONFIG_MISMATCH": "冻结配置不一致，当前版本不能继续执行。",
                    "FROZEN_STRATEGY_UNAVAILABLE": (
                        "当前源码与发布版本不一致，旧结果保留但不替换算法。"
                    ),
                    "SOURCE_NOT_VERIFIED": "数据源或交易日历未获批准，观察被阻断。",
                    "SOURCE_COVERAGE_INCOMPLETE": "来源审核有效期已过或证据尚未生效，观察被阻断。",
                    "CALENDAR_NOT_APPROVED": "封存交易日历未获当前审批，观察被阻断。",
                    "CALENDAR_NOT_READY": "封存行情关联的交易日历尚未就绪，不能推断本地日期。",
                    "CALENDAR_BINDING_MISMATCH": "封存行情与交易日历绑定不一致，观察被阻断。",
                    "CALENDAR_INVALID": "封存交易日历或时区无效，不能推断本地日期。",
                    "SNAPSHOT_MEMBERSHIP_MISMATCH": "冻结输入绑定不一致，观察被阻断。",
                    "STRATEGY_WORKER_NOT_ONLINE": "尚无近期专用后台扫描，运行意图不代表后台在线。",
                    "DISPATCH_NOT_REGISTERED": "本轮运行尚无可核对的任务登记或成功观察。",
                    "INPUT_NOT_READY": "封存行情尚未就绪，后台等待重试。",
                    "INPUT_INSUFFICIENT": "完整样本不足，不生成中性判断或零权重。",
                }.get(reason, "后台暂未完成本轮观察，请以任务原因和实际结果为准。"),
            )
    last_run = (
        {
            name: getattr(run, name)
            for name in (
                "id",
                "status",
                "decision_date",
                "kind",
                "attempt",
                "updated_at",
                "reason_code",
            )
        }
        if run is not None
        else None
    )
    if last_run:
        last_run["decision_date"] = run.decision_date.isoformat()
        last_run["updated_at"] = utc_string(run.updated_at)
    next_window = None
    if instrument is not None and not research_disabled(instrument):
        calendar = (
            read_set.next_calendar(metadata["instrument_id"])
            if read_set is not None
            else session.scalar(
                select(CalendarSnapshot)
                .join(DataSnapshot, DataSnapshot.calendar_id == CalendarSnapshot.id)
                .join(Observation, Observation.snapshot_id == DataSnapshot.id)
                .where(
                    DataSnapshot.instrument_id == metadata["instrument_id"],
                    DataSnapshot.data_mode == metadata["data_mode"],
                    Observation.strategy_version_id == STRATEGY_ID,
                    Observation.kind.in_(("formal", "initialization")),
                    CalendarSnapshot.venue == instrument.venue,
                    CalendarSnapshot.timezone == instrument.timezone,
                    CalendarSnapshot.data_mode == metadata["data_mode"],
                    CalendarSnapshot.verified.is_(True),
                    CalendarSnapshot.as_of <= now,
                )
                .order_by(Observation.decision_date.desc(), Observation.sequence.desc())
                .limit(1)
            )
        )
        if calendar is not None:
            from laicai.research.strategies.observation_contract import (
                ObservationRejected,
                _calendar,
            )
            from laicai.research.strategies.registered_observation_jobs import (
                RegisteredObservationRejected,
            )
            from laicai.research.strategies.registered_observation_jobs import (
                next_window as find_window,
            )

            try:
                window = find_window(
                    StrategyConfig.model_validate(release.config),
                    _calendar(calendar, metadata["data_mode"], now),
                    now=now,
                )
                next_window = (
                    {key: window[key] for key in ("decision_date", "window_start", "window_end")}
                    if window
                    else None
                )
            except (RegisteredObservationRejected, ObservationRejected):
                pass
    retry = moment(values.get(keys["retry"]))
    return {
        **metadata,
        "checked_at": utc_string(now),
        "instance": instance_view,
        "worker_status": worker_status,
        "worker_last_scan": utc_string(heartbeat) if heartbeat else None,
        "registered": registered,
        "next_retry_at": utc_string(retry) if retry and not research_disabled(instrument) else None,
        "last_run": last_run,
        "next_window": next_window,
        "latest_observation": row_dict(latest, metadata) if latest is not None else None,
    }


def encode(value: dict) -> str:
    return (
        base64.urlsafe_b64encode(json.dumps(value, sort_keys=True, separators=(",", ":")).encode())
        .decode()
        .rstrip("=")
    )


def decode(token: str) -> dict:
    try:
        if not isinstance(token, str) or not 1 <= len(token) <= 2048:
            raise ValueError
        value = json.loads(
            base64.b64decode(token + "=" * (-len(token) % 4), altchars=b"-_", validate=True)
        )
        if not isinstance(value, dict):
            raise ValueError
        return value
    except (ValueError, UnicodeError):
        raise service.StrategyConflict("INVALID_OBSERVATION_CONTEXT", status=422) from None


def page(session: Session, release_id: str, *, context=None, cursor=None, limit=20) -> dict:
    if type(limit) is not int or not 1 <= limit <= 100:
        raise service.StrategyConflict("INVALID_LIMIT", status=422)
    if cursor and not context:
        raise service.StrategyConflict("CURSOR_CONTEXT_MISMATCH", status=422)
    # Writers use this same first lock; a context cannot admit a transaction that
    # started earlier but committed after its watermark was captured.
    release = session.scalar(
        select(StrategyRelease).where(StrategyRelease.id == release_id).with_for_update()
    )
    if release is None:
        raise service.StrategyConflict("RELEASE_NOT_FOUND", status=404)
    metadata = identity(release)
    fixture_gate(session, metadata)
    now = utc_now()
    maximum = (
        session.scalar(
            select(func.max(StrategyObservation.sequence)).where(
                StrategyObservation.release_id == release_id,
                StrategyObservation.data_mode == metadata["data_mode"],
            )
        )
        or 0
    )
    if context:
        data = decode(context)
        at = moment(data.get("as_of"))
        if (
            set(data) != TOKEN_FIELDS
            or type(data["version"]) is not int
            or data["version"] != 1
            or at is None
            or at > now
            or type(data["sequence"]) is not int
            or not 0 <= data["sequence"] <= maximum
            or any(
                data[key] != metadata[key]
                for key in ("release_id", "config_hash", "code_hash", "data_mode")
            )
        ):
            raise service.StrategyConflict("OBSERVATION_CONTEXT_MISMATCH", status=422)
    else:
        data = {
            "version": 1,
            **{
                key: metadata[key]
                for key in ("release_id", "config_hash", "code_hash", "data_mode")
            },
            "as_of": utc_string(now),
            "sequence": maximum,
        }
        context = encode(data)
    query = scoped_query(metadata).where(
        StrategyObservation.sequence <= data["sequence"],
        StrategyObservation.recorded_at <= moment(data["as_of"]),
    )
    if cursor:
        position = decode(cursor)
        if (
            set(position) != {"context_hash", "before"}
            or position["context_hash"] != digest(context)
            or type(position["before"]) is not int
            or not 0 < position["before"] <= data["sequence"]
        ):
            raise service.StrategyConflict("CURSOR_CONTEXT_MISMATCH", status=422)
        query = query.where(StrategyObservation.sequence < position["before"])
    rows = list(
        session.scalars(query.order_by(StrategyObservation.sequence.desc()).limit(limit + 1))
    )
    return {
        **metadata,
        "context": context,
        "as_of": data["as_of"],
        "items": [row_dict(row, metadata) for row in rows[:limit]],
        "next_cursor": encode({"context_hash": digest(context), "before": rows[limit - 1].sequence})
        if len(rows) > limit
        else None,
    }
