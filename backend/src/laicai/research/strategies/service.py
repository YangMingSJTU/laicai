"""Strategy lifecycle transactions; saving or publishing never queues work or trades."""

from collections.abc import Callable
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from laicai.market import source_policy
from laicai.market.capabilities import research_disabled
from laicai.market.models import Instrument, StrategyVersion
from laicai.research.pipeline import digest, utc_string
from laicai.research.strategies.models import (
    StrategyCommand,
    StrategyDraft,
    StrategyInstance,
    StrategyRelease,
    StrategyReleaseVisibility,
)
from laicai.research.strategies.registry import (
    CODE_HASH,
    StrategyInputError,
    algorithm_manifest,
    minimum_history,
    validate_weights,
)
from laicai.research.strategies.schemas import (
    CopyRelease,
    CreateDraft,
    InstanceCommand,
    RevisionCommand,
    StrategyConfig,
    UpdateDraft,
    VisibilityCommand,
)


class StrategyConflict(ValueError):
    def __init__(self, code: str, *, revision: int | None = None, status: int = 409):
        self.code, self.revision, self.status = code, revision, status
        super().__init__(code)


def templates() -> list[dict]:
    definitions = (
        (
            "dual-ma",
            "双均线趋势",
            "短均线高于长均线时保持受限多头，其余持有现金。",
            {"fast_period": 5, "slow_period": 20},
            20,
            [
                {
                    "name": "fast_period",
                    "label": "短均线",
                    "type": "integer",
                    "min": 1,
                    "max": 251,
                    "default": 5,
                    "unit": "交易日",
                },
                {
                    "name": "slow_period",
                    "label": "长均线",
                    "type": "integer",
                    "min": 2,
                    "max": 252,
                    "default": 20,
                    "unit": "交易日",
                },
            ],
        ),
        (
            "price-momentum",
            "价格动量",
            "过去固定交易间隔的价格变化超过阈值时保持受限多头。",
            {"lookback": 20, "threshold_ratio": "0.01"},
            21,
            [
                {
                    "name": "lookback",
                    "label": "观察间隔",
                    "type": "integer",
                    "min": 1,
                    "max": 252,
                    "default": 20,
                    "unit": "交易间隔",
                },
                {
                    "name": "threshold_ratio",
                    "label": "动量阈值",
                    "type": "decimal",
                    "min": "0",
                    "max": "0.5",
                    "default": "0.01",
                    "unit": "比例小数",
                },
            ],
        ),
    )
    result = []
    for algorithm_id, name, description, parameters, required, parameter_definitions in definitions:
        config = StrategyConfig(
            name=name,
            hypothesis=description,
            algorithm_id=algorithm_id,
            instrument_ids=("XSHG:510300",),
            parameters=parameters,
            minimum_history=required,
        )
        result.append(
            {
                **algorithm_manifest(algorithm_id),
                "name": name,
                "description": description,
                "default_config": config.model_dump(mode="json"),
                "parameter_definitions": parameter_definitions,
            }
        )
    return result


def draft_dict(draft: StrategyDraft) -> dict:
    return {
        "id": draft.id,
        "revision": draft.revision,
        "status": draft.status,
        "config": draft.config,
        "validation": draft.validation,
        "origin_release_id": draft.origin_release_id,
        "created_at": utc_string(draft.created_at),
        "updated_at": utc_string(draft.updated_at),
    }


def instance_dict(instance: StrategyInstance) -> dict:
    if instance is None:
        raise StrategyConflict("STRATEGY_STORAGE_INVALID", status=503)
    actual, code, reason = instance.desired_state, None, "尚未启用调度。"
    if instance.desired_state == "running":
        actual = "blocked"
        if not source_policy.REAL_SOURCE_APPROVALS or not source_policy.REAL_CALENDAR_APPROVALS:
            code, reason = (
                "SOURCE_NOT_VERIFIED",
                "数据源与交易日历未核验；已保存运行意图，未启动调度。",
            )
        else:
            code, reason = (
                "DISPATCH_NOT_CONNECTED",
                "该发布版本的调度适配尚未验收，未启动后台运行。",
            )
    elif instance.desired_state == "paused":
        reason = "用户已暂停；不会自动恢复运行。"
    elif instance.desired_state == "stopped":
        reason = "用户已停止；保留版本和历史研究。"
    return {
        "release_id": instance.release_id,
        "revision": instance.revision,
        "desired_state": instance.desired_state,
        "actual_state": actual,
        "reason_code": code,
        "reason": reason,
        "updated_at": utc_string(instance.updated_at),
    }


def release_dict(session: Session, release: StrategyRelease) -> dict:
    visibility = session.get(StrategyReleaseVisibility, release.id)
    if visibility is None:
        raise StrategyConflict("STRATEGY_STORAGE_INVALID", status=503)
    return {
        "id": release.id,
        "draft_id": release.draft_id,
        "draft_revision": release.draft_revision,
        "version": release.version,
        "strategy_version_id": release.strategy_version_id,
        "config": release.config,
        "code_hash": release.code_hash,
        "config_hash": release.config_hash,
        "published_at": utc_string(release.published_at),
        "instance": effective_instance_dict(session, release),
        "archived": visibility.archived,
        "lifecycle": visibility_dict(visibility),
    }


def effective_instance_dict(session: Session, release: StrategyRelease) -> dict:
    instance = session.get(StrategyInstance, release.id)
    if instance is None or instance.desired_state != "running":
        return instance_dict(instance)
    from laicai.research.strategies.observation_views import runtime_for_release

    return runtime_for_release(session, release)["instance"]


def get_draft(session: Session, draft_id: str, *, lock: bool = False) -> StrategyDraft:
    query = select(StrategyDraft).where(StrategyDraft.id == draft_id)
    if lock:
        query = query.with_for_update()
    result = session.scalar(query)
    if result is None:
        raise StrategyConflict("DRAFT_NOT_FOUND", status=404)
    return result


def get_release(session: Session, release_id: str) -> StrategyRelease:
    result = session.get(StrategyRelease, release_id)
    if result is None:
        raise StrategyConflict("RELEASE_NOT_FOUND", status=404)
    return result


def check_revision(actual: int, expected: int) -> None:
    if actual != expected:
        raise StrategyConflict("REVISION_CONFLICT", revision=actual)


def command(
    session: Session,
    key: str,
    operation: str,
    target: str | None,
    request: dict,
    action: Callable[[], dict],
) -> dict:
    request_hash = digest({"operation": operation, "target": target, "request": request})
    claimed = session.scalar(
        insert(StrategyCommand)
        .values(
            key=key,
            operation=operation,
            request_hash=request_hash,
            created_at=datetime.now(UTC),
            response=None,
        )
        .on_conflict_do_nothing()
        .returning(StrategyCommand.key)
    )
    receipt = session.get(StrategyCommand, key)
    if claimed is None:
        if receipt.request_hash != request_hash or receipt.response is None:
            raise StrategyConflict("IDEMPOTENCY_CONFLICT")
        return receipt.response
    response = action()
    receipt.response = response
    session.flush()
    return response


def new_draft(session: Session, config: StrategyConfig, origin: str | None = None) -> dict:
    now = datetime.now(UTC)
    draft = StrategyDraft(
        id=str(uuid4()),
        revision=1,
        status="draft",
        config=config.model_dump(mode="json"),
        validation=None,
        origin_release_id=origin,
        created_at=now,
        updated_at=now,
    )
    session.add(draft)
    session.flush()
    return draft_dict(draft)


def create_draft(session: Session, request: CreateDraft) -> dict:
    return command(
        session,
        request.idempotency_key,
        "create",
        None,
        request.model_dump(mode="json", exclude={"idempotency_key"}),
        lambda: new_draft(session, request.config),
    )


def update_draft(session: Session, draft_id: str, request: UpdateDraft) -> dict:
    def update():
        draft = get_draft(session, draft_id, lock=True)
        check_revision(draft.revision, request.expected_revision)
        draft.config = request.config.model_dump(mode="json")
        draft.revision += 1
        draft.status, draft.validation, draft.updated_at = "draft", None, datetime.now(UTC)
        session.flush()
        return draft_dict(draft)

    return command(
        session,
        request.idempotency_key,
        "update",
        draft_id,
        request.model_dump(mode="json", exclude={"idempotency_key"}),
        update,
    )


def validation_result(session: Session, config: StrategyConfig) -> dict:
    errors, warnings = [], []

    def error(field, code, message):
        errors.append({"field": field, "code": code, "message": message})

    try:
        required = minimum_history(config.algorithm_id, config.parameters)
        if config.minimum_history < required:
            error("minimum_history", "HISTORY_TOO_SHORT", f"当前规则至少需要 {required} 条日线。")
    except StrategyInputError as failure:
        error("parameters", failure.code, "参数不符合已登记算法的类型、范围或相互关系。")
    try:
        validate_weights(config.risk.max_position_weight, config.risk.min_cash_weight)
    except StrategyInputError:
        error("risk", "RISK_LIMITS_INVALID", "最大仓位与最低现金比例不能合计超过 1。")
    if config.timing.delay_minutes >= config.timing.deadline_minutes:
        error("timing", "SCHEDULE_WINDOW_INVALID", "触发等待时间必须早于当日运行截止时间。")
    if config.timing.required_fields != ("close",):
        error("timing.required_fields", "INPUT_FIELDS_INVALID", "该算法需要唯一的收盘价字段。")
    for instrument_id in config.instrument_ids:
        if instrument_id.startswith("TEST:"):
            database = session.scalar(text("SELECT current_database()"))
            if "test" not in database.lower().split("_"):
                error(
                    "instrument_ids",
                    "FIXTURE_TEST_DATABASE_REQUIRED",
                    "合成身份只能用于专用测试库。",
                )
        identity = session.get(
            Instrument, instrument_id, populate_existing=True, with_for_update={"read": True}
        )
        if identity is None:
            error("instrument_ids", "INSTRUMENT_NOT_FOUND", "配置包含未登记品种。")
        elif identity.asset_type not in algorithm_manifest(config.algorithm_id)["asset_types"]:
            error("instrument_ids", "ASSET_TYPE_UNSUPPORTED", "该算法尚未声明支持此资产类型。")
        if research_disabled(identity):
            error("instrument_ids", "RESEARCH_DISABLED", "该品种仅展示行情，已明确停用策略研究。")
    warnings.append(
        {
            "field": "source",
            "code": "SOURCE_NOT_VERIFIED",
            "message": "配置校验不代表数据核验、盈利认证或模拟交易可用；发布不会自动运行。",
        }
    )
    return {"passed": not errors, "errors": errors, "warnings": warnings, "code_hash": CODE_HASH}


def validate_draft(session: Session, draft_id: str, request: RevisionCommand) -> dict:
    def validate():
        draft = get_draft(session, draft_id, lock=True)
        check_revision(draft.revision, request.expected_revision)
        result = validation_result(session, StrategyConfig.model_validate(draft.config))
        now = datetime.now(UTC)
        draft.validation = {
            **result,
            "checked_revision": draft.revision,
            "checked_at": utc_string(now),
        }
        draft.status, draft.updated_at = "validated" if result["passed"] else "draft", now
        session.flush()
        return draft_dict(draft)

    return command(
        session,
        request.idempotency_key,
        "validate",
        draft_id,
        request.model_dump(mode="json", exclude={"idempotency_key"}),
        validate,
    )


def publish_draft(session: Session, draft_id: str, request: RevisionCommand) -> dict:
    def publish():
        draft = get_draft(session, draft_id, lock=True)
        check_revision(draft.revision, request.expected_revision)
        existing = session.scalar(
            select(StrategyRelease).where(
                StrategyRelease.draft_id == draft_id,
                StrategyRelease.draft_revision == draft.revision,
            )
        )
        if existing is not None:
            return release_dict(session, existing)
        if (
            draft.status != "validated"
            or not draft.validation
            or not draft.validation["passed"]
            or draft.validation["checked_revision"] != draft.revision
            or draft.validation["code_hash"] != CODE_HASH
        ):
            raise StrategyConflict("VALIDATION_REQUIRED")
        if not validation_result(session, StrategyConfig.model_validate(draft.config))["passed"]:
            raise StrategyConflict("DRAFT_INVALID")
        version = (
            session.scalar(
                select(func.max(StrategyRelease.version)).where(
                    StrategyRelease.draft_id == draft_id
                )
            )
            or 0
        ) + 1
        version_id = f"strategy:{draft.id}:v{version}"
        session.add(
            StrategyVersion(
                id=version_id,
                code_hash=CODE_HASH,
                parameters=draft.config["parameters"],
                output_type="direction_and_target_weight",
            )
        )
        session.flush()
        now = datetime.now(UTC)
        release = StrategyRelease(
            id=str(uuid4()),
            draft_id=draft.id,
            draft_revision=draft.revision,
            version=version,
            strategy_version_id=version_id,
            config=draft.config,
            code_hash=CODE_HASH,
            config_hash=digest(draft.config),
            published_at=now,
        )
        session.add(release)
        session.flush()
        session.add(
            StrategyInstance(
                release_id=release.id, revision=1, desired_state="disabled", updated_at=now
            )
        )
        session.add(
            StrategyReleaseVisibility(
                release_id=release.id,
                archived=False,
                revision=1,
                updated_at=now,
            )
        )
        session.flush()
        return release_dict(session, release)

    return command(
        session,
        request.idempotency_key,
        "publish",
        draft_id,
        request.model_dump(mode="json", exclude={"idempotency_key"}),
        publish,
    )


def copy_release(session: Session, release_id: str, request: CopyRelease) -> dict:
    def copy():
        release = get_release(session, release_id)
        config = StrategyConfig.model_validate(
            {
                **release.config,
                "name": request.name or release.config["name"][:74] + " · 副本",
            }
        )
        return new_draft(session, config, release_id)

    return command(
        session,
        request.idempotency_key,
        "copy",
        release_id,
        request.model_dump(mode="json", exclude={"idempotency_key"}),
        copy,
    )


def change_instance(session: Session, release_id: str, request: InstanceCommand) -> dict:
    def research_gate(release: StrategyRelease, *, lock: bool = False) -> None:
        config = StrategyConfig.model_validate(release.config)
        for instrument_id in config.instrument_ids:
            instrument = session.get(
                Instrument,
                instrument_id,
                populate_existing=True,
                with_for_update={"read": True} if lock else None,
            )
            if research_disabled(instrument):
                raise StrategyConflict("RESEARCH_DISABLED", status=403)

    # Even a replayed start receipt must not claim a now-disabled capability.
    # This read is deliberately unlocked; writers lock instance before instrument.
    if request.desired_state == "running":
        research_gate(get_release(session, release_id))

    def change():
        release = get_release(session, release_id)
        instance = session.scalar(
            select(StrategyInstance)
            .where(StrategyInstance.release_id == release_id)
            .with_for_update()
        )
        check_revision(instance.revision, request.expected_revision)
        if request.desired_state == "running":
            research_gate(release, lock=True)
        if instance.desired_state != request.desired_state:
            instance.desired_state = request.desired_state
            instance.revision += 1
            instance.updated_at = datetime.now(UTC)
            session.flush()
        return effective_instance_dict(session, release)

    return command(
        session,
        request.idempotency_key,
        "instance",
        release_id,
        request.model_dump(mode="json", exclude={"idempotency_key"}),
        change,
    )


def visibility_dict(visibility: StrategyReleaseVisibility) -> dict:
    return {
        "release_id": visibility.release_id,
        "revision": visibility.revision,
        "archived": visibility.archived,
        "updated_at": utc_string(visibility.updated_at),
    }


def change_visibility(session: Session, release_id: str, request: VisibilityCommand) -> dict:
    def change():
        get_release(session, release_id)
        visibility = session.scalar(
            select(StrategyReleaseVisibility)
            .where(StrategyReleaseVisibility.release_id == release_id)
            .with_for_update()
        )
        if visibility is None:
            raise StrategyConflict("STRATEGY_STORAGE_INVALID", status=503)
        check_revision(visibility.revision, request.expected_revision)
        if visibility.archived != request.archived:
            visibility.archived = request.archived
            visibility.revision += 1
            visibility.updated_at = datetime.now(UTC)
            session.flush()
        return visibility_dict(visibility)

    return command(
        session,
        request.idempotency_key,
        "visibility",
        release_id,
        request.model_dump(mode="json", exclude={"idempotency_key"}),
        change,
    )
