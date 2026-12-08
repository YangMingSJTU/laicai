"""Current0045 partial TEST dividend/split terms and detached inputs, never financial execution.

Historical clocks label preparation, never Worker time. This module creates no
database/process and never confirms an order, applies an action or values it.
The caller owns the connection transaction and must commit before sealing.
"""

import re
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from types import MappingProxyType, SimpleNamespace
from unittest.mock import patch
from uuid import UUID

import current_worker_confirmation_fixture as confirmation
from account_matrix_fixtures import historical_clock, key, readiness_inputs
from process_database_support import NAME_PATTERN
from resume_account_fixtures import publish_registered
from resume_fixtures import approve_fixture
from sqlalchemy import func, select
from sqlalchemy import text as select_sql
from sqlalchemy.orm import Session

from laicai.execution import (
    account_views,
    accounts,
    benchmark_service,
    benchmark_sources,
    corporate_actions,
    corporate_sources,
    evidence,
    kernel,
    readiness,
    replay,
    resume_gate,
)
from laicai.execution.models import SimulationAccount, SimulationDecisionWindow
from laicai.market.models import Instrument
from laicai.platform.health import SCHEMA_REVISION
from laicai.research.pipeline import CalendarSession
from laicai.research.strategies import service as strategies
from laicai.research.strategies.schemas import (
    CreateDraft,
    InstanceCommand,
    RevisionCommand,
    StrategyConfig,
)

CONTRACT = "current-worker-partial-chain-fixture/v1"
HEAD = "0048_stock_share_evidence"
MARKER = "synthetic:current-worker-partial-chain/no-source-or-real-simulation"
EXPECTED = {
    "strategy": {"cash": "70240", "fees": "30", "quantity": "600", "cost": "30030"},
    "benchmark": {"cash": "50400", "fees": "50", "quantity": "1000", "cost": "50050"},
}
CONFIRMED_EXPECTED = {
    "strategy": {"cash": "69970", "fees": "30", "quantity": "300", "cost": "30030"},
    "benchmark": {"cash": "49950", "fees": "50", "quantity": "500", "cost": "50050"},
}
EXPECTED_ORDERS = {
    "strategy": {
        "quantity": "300",
        "filled": "300",
        "cancelled": "0",
        "status": "filled",
        "liquidity_cap": "500",
    },
    "benchmark": {
        "quantity": "900",
        "filled": "500",
        "cancelled": "400",
        "status": "partial_cancelled",
        "liquidity_cap": "500",
    },
}
EXPECTED_ACTIONS = {
    "strategy": {"gross": "300", "tax": "30", "net": "270", "phase_count": 4},
    "benchmark": {"gross": "500", "tax": "50", "net": "450", "phase_count": 4},
}
_HASH = re.compile(r"[0-9a-f]{64}\Z", re.ASCII)
_TOKEN = re.compile(r"[0-9A-F]{32}\Z", re.ASCII)
_KEYS = confirmation._DESCRIPTOR_KEYS | {
    "action_id",
    "action_terms",
    "action_terms_hash",
    "readiness_hashes",
    "expected_actions",
    "expected_orders",
    "split_id",
    "split_terms",
    "split_terms_hash",
}
_TARGET_FIELDS = {"database", "oid", "owner", "owner_oid", "marker", "system_identifier"}


def reject(code):
    raise RuntimeError("CURRENT_PARTIAL_CHAIN_" + code)


def utc_now():
    return datetime.now(UTC)


def _time(value):
    return confirmation._time(value)


def _stamp(value):
    return confirmation._stamp(value)


def _admit_database(session, descriptor, target_identity=None):
    """Recheck source or separately owned restored rows; never relabel provenance.

    The product-target helper/process owns creation and its native lifetime.
    This additional read-only check binds the exact supplied target to the
    current Session; it does not manufacture a lease or grant ownership.
    """
    if target_identity is None:
        confirmation._guard(session, descriptor["database"])
        return
    target = target_identity
    if (
        type(target) is not dict
        or set(target) != _TARGET_FIELDS
        or type(target["database"]) is not str
        or re.fullmatch(r"laicai_test_restore_[0-9a-f]{32}", target["database"]) is None
        or target["database"] == descriptor["database"]
        or any(
            type(target[field]) is not int or target[field] <= 0 for field in ("oid", "owner_oid")
        )
        or target["owner"] != "laicai"
        or target["marker"] != "laicai-local-backup-restore:" + target["database"].rsplit("_", 1)[1]
        or type(target["system_identifier"]) is not str
        or re.fullmatch(r"[1-9][0-9]{0,19}", target["system_identifier"]) is None
        or int(target["system_identifier"]) >= 2**64
        or session.get_bind().engine.url.database != target["database"]
    ):
        reject("RESTORE_TARGET_INVALID")
    settings = session.execute(
        select_sql(
            "SELECT current_setting('transaction_read_only'),"
            "current_setting('transaction_isolation')"
        )
    ).one()
    if tuple(settings) != ("on", "repeatable read"):
        reject("RESTORE_READ_ONLY_REQUIRED")
    actual = session.execute(
        select_sql(
            "SELECT current_database(),d.oid,pg_get_userbyid(d.datdba),d.datdba,"
            "shobj_description(d.oid,'pg_database'),"
            "(SELECT system_identifier::text FROM pg_control_system()),current_user "
            "FROM pg_database d WHERE d.datname=current_database()"
        )
    ).one()
    if tuple(actual) != tuple(
        target[field]
        for field in ("database", "oid", "owner", "owner_oid", "marker", "system_identifier")
    ) + (target["owner"],) or any(type(actual[index]) is not int for index in (1, 3)):
        reject("RESTORE_TARGET_MISMATCH")
    revisions = session.scalars(select_sql("SELECT version_num FROM public.alembic_version")).all()
    retired = session.scalar(select_sql("SELECT to_regclass('public.runtime_database_identity')"))
    if revisions != [HEAD] or retired is not None or SCHEMA_REVISION != HEAD:
        reject("RESTORE_CURRENT_SCHEMA_REQUIRED")


def _validate_order(order, role):
    wanted = EXPECTED_ORDERS[role]
    if (
        order.request.side != "buy"
        or order.request.quantity != Decimal(wanted["quantity"])
        or order.request.cash_budget != Decimal("40000" if role == "strategy" else "100000")
        or order.request.historical_volume != Decimal("5000")
        or order.liquidity_cap != Decimal(wanted["liquidity_cap"])
        or order.status not in ("accepted", "pending", wanted["status"])
        or (
            order.status in ("accepted", "pending")
            and (order.filled_quantity != 0 or order.cancelled_quantity != 0)
        )
        or (
            order.status == wanted["status"]
            and (
                order.filled_quantity != Decimal(wanted["filled"])
                or order.cancelled_quantity != Decimal(wanted["cancelled"])
            )
        )
    ):
        reject("PERSISTED_PARTIAL_ORDER_MISMATCH")


def scenario(anchor, token):
    anchor = _time(anchor)
    if type(token) is not str or not _TOKEN.fullmatch(token):
        reject("TOKEN_INVALID")
    # The execution is older than A's, leaving all economic stages behind the
    # real clock. Its original delay/cutoff remain unchanged, not compressed.
    base = confirmation.scenario(anchor - timedelta(days=3), token)
    formal = base.formal_batch.bars[-1].completed_at
    completed = formal + timedelta(days=4)
    future = completed + timedelta(days=2)
    first = base.initial_batch.bars[0].completed_at
    closes = tuple(first + timedelta(days=index) for index in range(27))
    identity = base.identity.model_copy(
        update={
            "id": "TEST:WORKER_PARTIAL_" + token[:17],
            "symbol": "WORKER_PARTIAL_" + token[:17],
            "name": "当前 Worker 分红与整数拆股 · CNY 合成 ETF",
        }
    )
    raw = base.initial_batch.calendar.model_copy(
        update={
            "calendar_id": "worker-partial-chain-calendar-" + token,
            "evidence_hash": replay.digest([MARKER, "calendar", token]),
            "covered_end": future.date(),
            "sessions": tuple(
                CalendarSession(trading_date=at.date(), close_at=at) for at in closes
            ),
            "evidence_refs": (MARKER,),
        }
    )
    calendar = kernel.Calendar(
        tuple(kernel.Session(at - timedelta(hours=6), at) for at in closes),
        datetime.combine(first.date(), time.min, UTC),
        datetime.combine(future.date(), time.max, UTC),
        raw.as_of,
    )
    source = base.initial_batch.source.model_copy(
        update={
            "source_id": "worker-partial-chain-market-" + token,
            "evidence_hash": replay.digest([MARKER, "market", token]),
            "covered_end": future.date(),
            "evidence_refs": (MARKER,),
        }
    )
    bars = tuple(
        bar.model_copy(
            update={
                "volume": Decimal("5000"),
                "turnover": bar.close * Decimal("5000"),
                "raw_hash": replay.digest(
                    [MARKER, identity.id, bar.completed_at.isoformat(), str(bar.close), "5000"]
                ),
            }
        )
        for bar in base.initial_batch.bars
    )
    initial = base.initial_batch.model_copy(
        update={
            "instrument_id": identity.id,
            "calendar": raw,
            "source": source,
            "bars": bars,
        }
    )
    return replace(
        base,
        identity=identity,
        calendar=calendar,
        initial_batch=initial,
        formal_batch=initial.model_copy(
            update={"kind": "formal", "cutoff": formal + timedelta(minutes=35)}
        ),
        valuation_batch=initial,
    )


def dividend_for(frame):
    formal = frame.formal_batch.bars[-1].completed_at
    return kernel.Dividend(
        "worker-partial-chain-" + frame.identity.id.removeprefix("TEST:WORKER_PARTIAL_"),
        frame.identity.id,
        "CNY",
        formal + timedelta(days=2, hours=-1),
        formal + timedelta(days=3, hours=-1),
        formal + timedelta(days=4, hours=-1),
        formal - timedelta(days=2),
        Decimal("1"),
        Decimal("0.1"),
        Decimal("0.01"),
    )


ACTION_PHASES = ("record", "accrue", "pay", "split")


def split_for(frame):
    formal = frame.formal_batch.bars[-1].completed_at
    return readiness.SplitEvent(
        "worker-partial-chain-split-" + frame.identity.symbol,
        frame.identity.id,
        frame.identity.currency,
        formal + timedelta(days=4, minutes=-30),
        formal - timedelta(days=2),
        Decimal("2"),
    )


def actions_for(frame):
    return dividend_for(frame), split_for(frame)


def synthetic_times(frame):
    formal = frame.formal_batch.bars[-1].completed_at
    opening = next(item for item in frame.calendar.sessions if item.closes_at == frame.last_close)
    action = dividend_for(frame)
    return replay.encode(
        {
            "formal": formal,
            "execution_close": opening.closes_at,
            "opens_at": opening.opens_at,
            "cutoff_at": opening.opens_at - timedelta(minutes=frame.rules.cutoff_minutes),
            "submitted_at": frame.formal_batch.cutoff + timedelta(seconds=2),
            "last_completed_close": formal + timedelta(days=4),
            "next_close": formal + timedelta(days=5),
            "record_at": action.record_at,
            "ex_at": action.ex_at,
            "pay_at": action.pay_at,
            "terms_available_at": action.available_at,
            "split_at": split_for(frame).effective_at,
            "split_terms_available_at": split_for(frame).available_at,
            "benchmark_at": formal - timedelta(hours=3),
            "resume_at": formal - timedelta(hours=3) + timedelta(minutes=2),
        }
    )


def _early(frame):
    previous = frame.initial_batch.bars[-2]
    return replace(
        frame,
        initial_batch=frame.initial_batch.model_copy(
            update={
                "bars": frame.initial_batch.bars[:-1],
                "decision_date": previous.trading_date,
                "cutoff": previous.completed_at + timedelta(minutes=2),
            }
        ),
    )


def readiness_bundle(frame, at):
    request, bundle, registry = readiness_inputs(frame, at)
    bundle = replace(bundle, actions=replace(bundle.actions, events=actions_for(frame)))
    return request, bundle, approve_fixture(registry, bundle)


def _readiness_hashes(frame):
    times = synthetic_times(frame)
    return {
        stage: readiness.evidence_digest(readiness_bundle(current, _stamp(times[at]))[1].actions)
        for stage, current, at in (
            ("benchmark", _early(frame), "benchmark_at"),
            ("resume", _early(frame), "resume_at"),
            ("submit", frame, "submitted_at"),
        )
    }


@contextmanager
def _benchmark_inputs(frame, at, snapshot_id):
    request, bundle, registry = readiness_bundle(frame, at)
    with (
        patch.object(benchmark_sources, "TRUSTED_REGISTRY", registry),
        patch.object(
            benchmark_sources,
            "PROVIDERS",
            MappingProxyType({frame.identity.id: lambda *_: (request, bundle, snapshot_id)}),
        ),
    ):
        yield


@contextmanager
def _resume_inputs(frame, at):
    request, bundle, registry = readiness_bundle(frame, at)
    with (
        patch.object(resume_gate, "TRUSTED_REGISTRY", registry),
        patch.object(
            resume_gate,
            "PROVIDERS",
            MappingProxyType({frame.identity.id: lambda *_: (request, bundle)}),
        ),
    ):
        yield


def _release(session, frame):
    template = next(item for item in strategies.templates() if item["id"] == "dual-ma")
    config = StrategyConfig.model_validate(
        {
            **template["default_config"],
            "name": "当前 Worker 分红与整数拆股 · TEST",
            "hypothesis": MARKER,
            "instrument_ids": [frame.identity.id],
            "risk": {"max_position_weight": "0.4", "min_cash_weight": "0.6"},
        }
    )
    draft = strategies.create_draft(
        session, CreateDraft(config=config, idempotency_key=key("draft"))
    )
    checked = strategies.validate_draft(
        session, draft["id"], RevisionCommand(expected_revision=1, idempotency_key=key("validate"))
    )
    if checked["status"] != "validated":
        reject("DRAFT_NOT_VALIDATED")
    return strategies.publish_draft(
        session, draft["id"], RevisionCommand(expected_revision=1, idempotency_key=key("publish"))
    )


def prepare_submitted(connection, anchor, token):
    """Normal append-only preparation only; outer connection owner must commit."""
    anchor = _time(anchor)
    if not anchor <= _time(utc_now()) <= anchor + timedelta(minutes=5):
        reject("PREPARATION_ANCHOR_EXPIRED")
    frame = scenario(anchor, token)
    times, action = synthetic_times(frame), dividend_for(frame)
    formal = frame.formal_batch.bars[-1].completed_at
    with Session(connection) as session, session.begin():
        database = confirmation._guard(session)
        if session.scalar(select(func.count()).select_from(SimulationAccount)) != 0:
            reject("EMPTY_ACCOUNT_DATABASE_REQUIRED")
        if session.get(Instrument, frame.identity.id) is not None:
            reject("PRIOR_FIXTURE_REFUSED")
        with historical_clock(formal - timedelta(hours=4)) as clock:
            session.add(Instrument(**frame.identity.model_dump(mode="json")))
            session.flush()
            early = _early(frame)
            source = confirmation._publish(session, early.initial_batch)
            release = _release(session, frame)
            strategies.change_instance(
                session,
                release["id"],
                InstanceCommand(
                    expected_revision=1, desired_state="running", idempotency_key=key("enable")
                ),
            )
            clock["now"] = _stamp(times["benchmark_at"])
            with _benchmark_inputs(early, clock["now"], source.snapshot_id):
                pair = benchmark_service.open_experiment(
                    session,
                    release_id=release["id"],
                    initial_cash=frame.initial_cash,
                    rules=frame.rules,
                    key=key("open"),
                    test_scope=True,
                )
            strategy_id = pair["strategy_account"]["id"]
            clock["now"] += timedelta(minutes=1)
            paused = accounts.set_state(
                session,
                strategy_id,
                state="paused",
                expected_revision=0,
                key=key("pause"),
                test_scope=True,
            )
            clock["now"] = _stamp(times["resume_at"])
            with _resume_inputs(early, clock["now"]):
                checked = account_views.resume_check(session, strategy_id, scope="fixture")
                if checked["status"] != "ready":
                    reject("RESUME_NOT_READY")
                accounts.resume_account(
                    session,
                    strategy_id,
                    expected_revision=paused["revision"],
                    check_id=checked["check_id"],
                    key=key("resume"),
                    test_scope=True,
                )
            source = confirmation._publish(session, frame.formal_batch)
            observed = publish_registered(
                session, SimpleNamespace(release_id=release["id"], batch=frame.formal_batch), source
            )
            clock["now"] = _stamp(times["submitted_at"])
            window = session.scalars(
                select(SimulationDecisionWindow).where(
                    SimulationDecisionWindow.account_id == strategy_id
                )
            ).one()
            with _resume_inputs(frame, clock["now"]):
                submitted = accounts.submit_scheduled(
                    session, strategy_id, window_id=window.id, key=key("dispatch"), test_scope=True
                )
            if window.status != "submitted" or len(submitted["orders"]) != 1:
                reject("ORIGINAL_SUBMISSION_REQUIRED")
        if _time(utc_now()) < max(action.pay_at, split_for(frame).effective_at):
            reject("ECONOMIC_STAGES_NOT_PAST")
        receipt = evidence.register_evidence(
            session,
            kernel.OpenEvidence(
                "worker-partial-chain-opening-" + token,
                frame.identity.id,
                _stamp(times["opens_at"]),
                _stamp(times["execution_close"]),
                "tradable",
                Decimal("100"),
            ),
            test_scope=True,
        )
        accounts.set_state(
            session,
            strategy_id,
            state="paused",
            expected_revision=submitted["revision"],
            key=key("locked-pause"),
            test_scope=True,
        )
        value = {
            "contract": CONTRACT,
            "schema_revision": HEAD,
            "database": database,
            "data_mode": "fixture",
            "historical_fixture_clock": True,
            "system_clock_confirmation": False,
            "worker_started": False,
            "anchor_utc": replay.encode(anchor),
            "token": token,
            "instrument_id": frame.identity.id,
            "release_id": release["id"],
            "release_version": release["version"],
            "pair_id": pair["pair_id"],
            "strategy_account_id": strategy_id,
            "benchmark_account_id": pair["benchmark_account"]["id"],
            "strategy_order_id": submitted["orders"][0]["id"],
            "benchmark_order_id": pair["benchmark_account"]["orders"][0]["id"],
            "registered_observation_id": observed.id,
            "window_id": window.id,
            "evidence_id": receipt.id,
            "evidence_recorded_at": replay.encode(receipt.recorded_at),
            "synthetic_times": times,
            "expected": {role: dict(item) for role, item in EXPECTED.items()},
            "expected_actions": {role: dict(item) for role, item in EXPECTED_ACTIONS.items()},
            "expected_orders": {role: dict(item) for role, item in EXPECTED_ORDERS.items()},
            "action_id": action.action_id,
            "action_terms": corporate_actions.action_payload(action),
            "action_terms_hash": corporate_actions.terms_hash(action),
            "split_id": split_for(frame).action_id,
            "split_terms": corporate_actions.action_payload(split_for(frame)),
            "split_terms_hash": corporate_actions.terms_hash(split_for(frame)),
            "readiness_hashes": _readiness_hashes(frame),
            "prepared_accounts": {},
        }
        for role in EXPECTED:
            account = accounts.read_account(session, value[f"{role}_account_id"], test_scope=True)
            if (
                len(account["orders"]) != 1
                or account["orders"][0]["status"] != "accepted"
                or Decimal(account["cash"]) != 100000
                or Decimal(account["fees"]) != 0
                or account["frozen_cash"] != ("40000" if role == "strategy" else "100000")
            ):
                reject("PREPARATION_ALREADY_EXECUTED")
            value["prepared_accounts"][role] = {
                **{name: account[name] for name in ("revision", "state_hash", "binding_hash")},
                "frozen": account["frozen_cash"],
            }
        value["context_hash"] = replay.digest(value)
        return validate_descriptor(value)


def validate_descriptor(value):
    if type(value) is not dict or set(value) != _KEYS:
        reject("DESCRIPTOR_INVALID")
    for name, expected in {
        "contract": CONTRACT,
        "schema_revision": HEAD,
        "data_mode": "fixture",
        "historical_fixture_clock": True,
        "system_clock_confirmation": False,
        "worker_started": False,
        "release_version": 1,
    }.items():
        if type(value[name]) is not type(expected) or value[name] != expected:
            reject("DESCRIPTOR_INVALID")
    if type(value["database"]) is not str or not NAME_PATTERN.fullmatch(value["database"]):
        reject("OWNED_TEST_DATABASE_REQUIRED")
    frame = scenario(_stamp(value["anchor_utc"]), value["token"])
    event = dividend_for(frame)
    if (
        value["instrument_id"] != frame.identity.id
        or value["synthetic_times"] != synthetic_times(frame)
        or value["expected"] != EXPECTED
        or value["expected_actions"] != EXPECTED_ACTIONS
        or value["expected_orders"] != EXPECTED_ORDERS
        or any(
            type(item.get("phase_count")) is not int for item in value["expected_actions"].values()
        )
        or value["action_id"] != event.action_id
        or value["action_terms"] != corporate_actions.action_payload(event)
        or value["action_terms_hash"] != corporate_actions.terms_hash(event)
        or value["split_id"] != split_for(frame).action_id
        or value["split_terms"] != corporate_actions.action_payload(split_for(frame))
        or value["split_terms_hash"] != corporate_actions.terms_hash(split_for(frame))
        or value["readiness_hashes"] != _readiness_hashes(frame)
    ):
        reject("DESCRIPTOR_SCENARIO_MISMATCH")
    if (
        not _stamp(value["anchor_utc"])
        <= _stamp(value["evidence_recorded_at"])
        < _stamp(value["synthetic_times"]["next_close"])
    ):
        reject("RECEIPT_TIME_INVALID")
    for name in ("release_id", "strategy_account_id", "benchmark_account_id"):
        try:
            if type(value[name]) is not str or str(UUID(value[name])) != value[name]:
                reject("DESCRIPTOR_IDENTIFIER_INVALID")
        except ValueError:
            reject("DESCRIPTOR_IDENTIFIER_INVALID")
    if value["strategy_account_id"] == value["benchmark_account_id"]:
        reject("DESCRIPTOR_IDENTIFIER_INVALID")
    for name in (
        "pair_id",
        "strategy_order_id",
        "benchmark_order_id",
        "registered_observation_id",
        "window_id",
        "evidence_id",
        "context_hash",
    ):
        if type(value[name]) is not str or not _HASH.fullmatch(value[name]):
            reject("DESCRIPTOR_IDENTIFIER_INVALID")
    if type(value["prepared_accounts"]) is not dict or set(value["prepared_accounts"]) != set(
        EXPECTED
    ):
        reject("DESCRIPTOR_ACCOUNT_INVALID")
    for role, item in value["prepared_accounts"].items():
        if (
            type(item) is not dict
            or set(item) != {"revision", "state_hash", "binding_hash", "frozen"}
            or type(item["revision"]) is not int
            or item["revision"] < 1
            or any(
                type(item[name]) is not str or not _HASH.fullmatch(item[name])
                for name in ("state_hash", "binding_hash")
            )
            or item["frozen"] != ("40000" if role == "strategy" else "100000")
        ):
            reject("DESCRIPTOR_ACCOUNT_INVALID")
    if value["context_hash"] != replay.digest(
        {key: item for key, item in value.items() if key != "context_hash"}
    ):
        reject("DESCRIPTOR_HASH_INVALID")
    return value


def retained(session, descriptor, now, *, target_identity=None):
    """Read and detach original binding, terms and exact source hashes; no locks."""
    value = validate_descriptor(descriptor)
    now = _time(now)
    _admit_database(session, value, target_identity)
    if (
        not _stamp(value["evidence_recorded_at"])
        <= now
        < _stamp(value["synthetic_times"]["next_close"])
    ):
        reject("INPUT_WINDOW_EXPIRED")
    frame = scenario(_stamp(value["anchor_utc"]), value["token"])
    expected = actions_for(frame)
    loaded, strategy_facts = {}, None
    with session.no_autoflush:
        for role in EXPECTED:
            row = session.get(SimulationAccount, value[f"{role}_account_id"])
            if (
                row is None
                or row.role != role
                or row.instrument_id != value["instrument_id"]
                or row.release_id != value["release_id"]
                or row.data_mode != "fixture"
                or row.binding.get("pair_id") != value["pair_id"]
                or row.binding_hash != value["prepared_accounts"][role]["binding_hash"]
            ):
                reject("PERSISTED_ACCOUNT_MISMATCH")
            account, facts, _ = accounts._reconstruct(session, row)
            if (
                len(account.orders) != 1
                or account.orders[0].request.order_id != value[f"{role}_order_id"]
                or replay.encode(account.orders[0].session.opens_at)
                != value["synthetic_times"]["opens_at"]
                or replay.encode(account.orders[0].session.closes_at)
                != value["synthetic_times"]["execution_close"]
            ):
                reject("PERSISTED_ORDER_MISMATCH")
            _validate_order(account.orders[0], role)
            actions = [fact for fact in facts if fact.operation == "action"]
            if (
                [fact.payload["phase"] for fact in actions] != list(ACTION_PHASES[: len(actions)])
                or len(actions) > 4
                or any(
                    fact.payload["action_key"]
                    != value["split_id" if fact.payload["phase"] == "split" else "action_id"]
                    or fact.payload["terms_hash"]
                    != value[
                        "split_terms_hash"
                        if fact.payload["phase"] == "split"
                        else "action_terms_hash"
                    ]
                    or fact.payload["action"]
                    != value["split_terms" if fact.payload["phase"] == "split" else "action_terms"]
                    for fact in actions
                )
            ):
                reject("PERSISTED_ACTION_MISMATCH")
            if replay.encode(replay.decode_rules(row.binding["rules"])) != replay.encode(
                frame.rules
            ):
                reject("PERSISTED_RULES_MISMATCH")
            loaded[role] = (row, account, facts)
            if role == "strategy":
                strategy_facts = facts
        plan = loaded["benchmark"][0].binding["benchmark"]["plan"]
        try:
            _, bundle, registry = benchmark_sources.verify_prepared(
                {name: plan[name] for name in ("calendar", "reference", "proof")}
            )
        except (ValueError, TypeError, KeyError, AttributeError):
            reject("PERSISTED_BENCHMARK_PROOF_INVALID")
        if (
            bundle.actions.events != expected
            or plan["calendar"] != replay.encode(frame.calendar)
            or plan["proof"]["evidence_hashes"]["actions"] != value["readiness_hashes"]["benchmark"]
        ):
            reject("PERSISTED_ACTION_MISMATCH")
        resumes = [fact for fact in strategy_facts if fact.operation == "resume"]
        submissions = [fact for fact in strategy_facts if fact.operation == "submit"]
        if len(resumes) != 1 or len(submissions) != 1:
            reject("PERSISTED_REGISTERED_PROVENANCE_MISMATCH")
        for stage, proof in (
            ("resume", resumes[0].payload["proof"]),
            ("submit", submissions[0].payload["provenance"]["readiness_proof"]),
        ):
            if (
                proof["calendar"] != replay.encode(frame.calendar)
                or proof["evidence_hashes"]["actions"] != value["readiness_hashes"][stage]
            ):
                reject("PERSISTED_ACTION_MISMATCH")
        provenance = submissions[0].payload["provenance"]
        if (
            provenance["registered_observation"]["id"] != value["registered_observation_id"]
            or provenance["decision_window_id"] != value["window_id"]
        ):
            reject("PERSISTED_REGISTERED_PROVENANCE_MISMATCH")
        receipt = evidence.latest_evidence(
            session,
            instrument_id=value["instrument_id"],
            opens_at=_stamp(value["synthetic_times"]["opens_at"]),
            now=now,
        )
        if (
            receipt is None
            or receipt.id != value["evidence_id"]
            or replay.encode(receipt.recorded_at) != value["evidence_recorded_at"]
        ):
            reject("PERSISTED_OPENING_MISMATCH")
        opening = evidence.payload_for(receipt)["evidence"]
        if (
            opening["open_price"] != "100"
            or opening["state"] != "tradable"
            or opening["available_at"] != value["synthetic_times"]["execution_close"]
        ):
            reject("PERSISTED_OPENING_MISMATCH")
    return {
        "frame": frame,
        "dividend": bundle.actions.events[0],
        "split": bundle.actions.events[1],
        "actions": bundle.actions.events,
        "action_evidence": bundle.actions,
        "registry": registry,
        "calendar": bundle.calendar.calendar,
        "rules": bundle.rules.rules,
        "accounts": loaded,
    }


def seal_after_commit(session, descriptor, now=None, *, target_identity=None):
    """Read-only post-commit preparation check; no new descriptor or receipt time."""
    value = validate_descriptor(descriptor)
    source = retained(
        session, value, utc_now() if now is None else now, target_identity=target_identity
    )
    for role, (row, account, facts) in source["accounts"].items():
        summary = accounts._summary(row, account, _time(utc_now() if now is None else now))
        saved = value["prepared_accounts"][role]
        if (
            any(fact.operation in {"confirm", "action"} for fact in facts)
            or summary["orders"][0]["status"] != "accepted"
            or any(
                summary[name] != saved[name] for name in ("revision", "state_hash", "binding_hash")
            )
            or Decimal(summary["cash"]) != 100000
            or Decimal(summary["fees"]) != 0
            or summary["frozen_cash"] != saved["frozen"]
        ):
            reject("PREPARATION_ALREADY_EXECUTED")
    return value


def corporate_inputs(frame, original, original_registry, sealed_at):
    """Pure deterministic corporate envelope at one original actual receipt clock."""
    now = _time(sealed_at)
    events = original.events
    proof = replace(
        original.proof,
        evidence_id="runtime-" + original.proof.evidence_id,
        as_of=now,
        available_at=now,
        recorded_at=now,
    )
    current = replace(original, proof=proof)
    approvals = tuple(
        replace(approval, normalized_payload_hash=readiness.evidence_digest(current))
        for approval in original_registry.approvals
        if approval.category == "actions"
    )
    registry = readiness.TrustedRegistry(approvals, original_registry.known_cases)
    supplied = corporate_sources.CorporateInput(
        current,
        tuple(
            corporate_sources.Finalization(
                event.action_id,
                corporate_actions.terms_hash(event),
                event.available_at,
                event.pay_at if isinstance(event, kernel.Dividend) else None,
            )
            for event in events
        ),
    )
    final = corporate_sources.FinalizationApproval(
        corporate_sources.input_digest(supplied),
        current.proof.source_id,
        frame.identity.id,
        frame.identity.currency,
        now,
        frame.calendar.covers_from,
        frame.calendar.covers_through,
    )
    return supplied, registry, (final,)


@contextmanager
def provide_inputs(session, descriptor, now, *, target_identity=None):
    """Original deterministic TEST envelope, not a restart/target receipt rebase.

    Workers use the terminal manifest's independently sealed corporate envelope;
    this narrower original-order helper retains its original receipt clock.
    """
    source = retained(session, descriptor, now, target_identity=target_identity)
    supplied, registry, finals = corporate_inputs(
        source["frame"],
        source["action_evidence"],
        source["registry"],
        _stamp(descriptor["evidence_recorded_at"]),
    )
    providers = MappingProxyType({source["frame"].identity.id: lambda *_: supplied})
    session = None
    del source, descriptor, target_identity
    # Nothing retained by the provider closes over a Session, mutable account,
    # clock hook, Worker runtime or financial writer.
    with (
        patch.object(corporate_sources, "PROVIDERS", providers),
        patch.object(corporate_sources, "TRUSTED_REGISTRY", registry),
        patch.object(corporate_sources, "FINALIZATION_APPROVALS", finals),
    ):
        yield
