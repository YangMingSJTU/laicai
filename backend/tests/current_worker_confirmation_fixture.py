"""Current-version, TEST-only submitted orders; no Worker, network or DB creation.

Only preparation uses an explicitly labelled historical fixture clock. Opening
receipt registration and the final, post-cutoff pause use the unchanged UTC
clock. The caller owns the connection transaction and must commit before a
separate Worker starts. Nothing here confirms an order or values an account.
"""

import re
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from types import MappingProxyType, SimpleNamespace
from unittest.mock import patch
from uuid import UUID

from account_matrix_fixtures import (
    CurrencyFrame,
    benchmark_inputs,
    historical_clock,
    key,
    readiness_inputs,
)
from process_database_support import NAME_PATTERN
from resume_account_fixtures import publish_registered
from resume_fixtures import fixture_inputs, fixture_rules
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from laicai.execution import (
    account_views,
    accounts,
    benchmark_service,
    corporate_sources,
    evidence,
    kernel,
    readiness,
    replay,
    resume_gate,
)
from laicai.execution.models import SimulationAccount, SimulationDecisionWindow
from laicai.market.models import Instrument
from laicai.market.schemas import Capability, InstrumentSummary
from laicai.platform.health import SCHEMA_REVISION
from laicai.research.pipeline import (
    BarInput,
    CalendarInput,
    CalendarSession,
    ObservationBatch,
    SourceEvidence,
    commit_observation,
    prepare_batch,
)
from laicai.research.strategies import service as strategies
from laicai.research.strategies.schemas import (
    CreateDraft,
    InstanceCommand,
    RevisionCommand,
    StrategyConfig,
)

CONTRACT = "current-worker-confirmation-fixture/v1"
HEAD = "0048_stock_share_evidence"
MARKER = "synthetic:current-worker-confirmation/no-source-or-real-simulation"
EXPECTED = {
    "strategy": {"cash": "69970", "fees": "30", "quantity": "300", "cost": "30030"},
    "benchmark": {"cash": "9910", "fees": "90", "quantity": "900", "cost": "90090"},
}
_TOKEN = re.compile(r"[0-9A-F]{32}\Z", re.ASCII)
_HASH = re.compile(r"[0-9a-f]{64}\Z", re.ASCII)
_DESCRIPTOR_KEYS = {
    "contract",
    "schema_revision",
    "database",
    "data_mode",
    "historical_fixture_clock",
    "system_clock_confirmation",
    "worker_started",
    "anchor_utc",
    "token",
    "instrument_id",
    "release_id",
    "release_version",
    "pair_id",
    "strategy_account_id",
    "benchmark_account_id",
    "strategy_order_id",
    "benchmark_order_id",
    "registered_observation_id",
    "window_id",
    "evidence_id",
    "evidence_recorded_at",
    "synthetic_times",
    "expected",
    "prepared_accounts",
    "context_hash",
}


def reject(code):
    raise RuntimeError("CURRENT_CONFIRMATION_" + code)


def utc_now():
    return datetime.now(UTC)


def _time(value):
    if not isinstance(value, datetime) or value.utcoffset() is None:
        reject("TIME_INVALID")
    return value.astimezone(UTC)


def _stamp(value):
    try:
        parsed = replay._timestamp(value)
        if replay.encode(parsed) != value:
            reject("TIME_INVALID")
        return parsed
    except (TypeError, ValueError):
        reject("TIME_INVALID")


def scenario(anchor, token):
    """Twenty warm-up sessions, yesterday's formal close and a completed opening.

    All sessions, prices and trading rules are synthetic, including weekends.
    The latest completed 15:00 UTC fixture close is selected without changing
    any strategy delay, cutoff or production clock.
    """
    anchor = _time(anchor)
    if type(token) is not str or not _TOKEN.fullmatch(token):
        reject("TOKEN_INVALID")
    execution = anchor.replace(hour=15, minute=0, second=0, microsecond=0)
    if execution > anchor:
        execution -= timedelta(days=1)
    formal, future = execution - timedelta(days=1), execution + timedelta(days=2)
    first = formal - timedelta(days=20)
    closes = tuple(first + timedelta(days=index) for index in range(24))
    # Instrument.symbol is varchar(32); retain the explicit TEST identity while
    # keeping its 15-character symbol prefix plus token within that real limit.
    identifier = "TEST:WORKER_CONFIRM_" + token[:17]
    identity = InstrumentSummary(
        id=identifier,
        symbol=identifier.removeprefix("TEST:"),
        venue="TEST",
        name="当前 Worker 确认验收 · CNY 合成 ETF",
        asset_type="etf",
        currency="CNY",
        timezone="UTC",
        verification_status="fixture",
        capabilities={
            category: Capability(
                status="available" if category == "research" else "disabled",
                reason_code="SYNTHETIC_WORKER_CONFIRMATION",
                reason="仅隔离 TEST 原订单确认验收，不是行情或真实模拟许可。",
            )
            for category in ("daily_bars", "profile", "distributions", "research", "simulation")
        },
    )
    raw = CalendarInput(
        calendar_id="worker-confirm-calendar-" + token,
        evidence_hash=replay.digest([MARKER, "calendar", token]),
        venue="TEST",
        timezone="UTC",
        covered_start=first.date(),
        covered_end=future.date(),
        as_of=first - timedelta(days=1),
        verified=True,
        sessions=tuple(CalendarSession(trading_date=at.date(), close_at=at) for at in closes),
        evidence_refs=(MARKER,),
    )
    calendar = kernel.Calendar(
        tuple(kernel.Session(at - timedelta(hours=6), at) for at in closes),
        datetime.combine(first.date(), time.min, UTC),
        datetime.combine(future.date(), time.max, UTC),
        raw.as_of,
    )
    bars = tuple(
        BarInput(
            trading_date=at.date(),
            open=price,
            high=price + 1,
            low=price - 1,
            close=price,
            volume=Decimal("100000"),
            turnover=price * 100000,
            completed_at=at,
            received_at=at + timedelta(minutes=1),
            raw_hash=replay.digest([MARKER, identifier, at.isoformat(), str(price)]),
        )
        for index, at in enumerate(closes[:21])
        for price in (Decimal("99") + Decimal("0.05") * index,)
    )
    source = SourceEvidence(
        source_id="worker-confirm-market-" + token,
        evidence_hash=replay.digest([MARKER, "market", token]),
        reviewed_at=raw.as_of,
        covered_start=first.date(),
        covered_end=future.date(),
        normalization_version="synthetic-worker-confirmation/v1",
        currency="CNY",
        evidence_refs=(MARKER,),
    )
    initial = ObservationBatch(
        instrument_id=identifier,
        data_mode="fixture",
        kind="backfill",
        decision_date=formal.date(),
        cutoff=formal + timedelta(minutes=2),
        source=source,
        calendar=raw,
        bars=bars,
    )
    return CurrencyFrame(
        identity,
        fixture_rules(),
        calendar,
        initial,
        initial.model_copy(update={"kind": "formal", "cutoff": formal + timedelta(minutes=35)}),
        initial,
        Decimal("100000"),
        Decimal("100"),
        Decimal("100"),
        execution,
    )


def synthetic_times(frame):
    formal = frame.formal_batch.bars[-1].completed_at
    opening = next(item for item in frame.calendar.sessions if item.closes_at == frame.last_close)
    return replay.encode(
        {
            "formal": formal,
            "execution_close": opening.closes_at,
            "opens_at": opening.opens_at,
            "cutoff_at": opening.opens_at - timedelta(minutes=frame.rules.cutoff_minutes),
            "next_close": frame.last_close + timedelta(days=1),
            "submitted_at": frame.formal_batch.cutoff + timedelta(seconds=2),
        }
    )


def _guard(session, expected_database=None):
    configured = session.get_bind().engine.url.database
    if type(configured) is not str or not NAME_PATTERN.fullmatch(configured):
        reject("OWNED_TEST_DATABASE_REQUIRED")
    if expected_database is not None and configured != expected_database:
        reject("DATABASE_MISMATCH")
    if session.scalar(text("SELECT current_database()")) != configured:
        reject("DATABASE_MISMATCH")
    if SCHEMA_REVISION != HEAD or session.scalars(
        text("SELECT version_num FROM public.alembic_version")
    ).all() != [HEAD]:
        reject("CURRENT_SCHEMA_REQUIRED")
    if session.scalar(text("SELECT to_regclass('public.runtime_database_identity')")) is not None:
        reject("RETIRED_RUNTIME_REFUSED")
    return configured


def _publish(session, batch):
    return commit_observation(
        session,
        prepare_batch(batch),
        run_id=key("publication"),
        attempt=1,
        observed_at=batch.cutoff + timedelta(seconds=1),
    )


def _release(session, frame):
    template = next(item for item in strategies.templates() if item["id"] == "dual-ma")
    config = StrategyConfig.model_validate(
        {
            **template["default_config"],
            "name": "当前 Worker 原订单确认 · TEST",
            "hypothesis": MARKER,
            "instrument_ids": [frame.identity.id],
            "risk": {"max_position_weight": "0.4", "min_cash_weight": "0.6"},
        }
    )
    draft = strategies.create_draft(
        session, CreateDraft(config=config, idempotency_key=key("draft"))
    )

    def command(stage):
        return RevisionCommand(expected_revision=1, idempotency_key=key(stage))

    checked = strategies.validate_draft(session, draft["id"], command("validate"))
    if checked["status"] != "validated":
        reject("DRAFT_NOT_VALIDATED")
    return strategies.publish_draft(session, draft["id"], command("publish"))


@contextmanager
def _resume_inputs(frame, at):
    request, bundle, registry = readiness_inputs(frame, at)
    with (
        patch.object(resume_gate, "TRUSTED_REGISTRY", registry),
        patch.object(resume_gate, "PROVIDERS", {frame.identity.id: lambda *_: (request, bundle)}),
    ):
        yield


def prepare_submitted(connection, anchor, token):
    """Append just the submitted pair; caller commits, creates no DB/process here."""
    anchor = _time(anchor)
    if not anchor <= _time(utc_now()) <= anchor + timedelta(minutes=5):
        reject("PREPARATION_ANCHOR_EXPIRED")
    frame = scenario(anchor, token)
    times = synthetic_times(frame)
    formal = frame.formal_batch.bars[-1].completed_at
    with Session(connection) as session, session.begin():
        database = _guard(session)
        if session.scalar(select(func.count()).select_from(SimulationAccount)) != 0:
            reject("EMPTY_ACCOUNT_DATABASE_REQUIRED")
        if session.get(Instrument, frame.identity.id) is not None:
            reject("PRIOR_FIXTURE_REFUSED")
        with historical_clock(formal - timedelta(hours=4)) as clock:
            session.add(Instrument(**frame.identity.model_dump(mode="json")))
            session.flush()
            previous = frame.initial_batch.bars[-2]
            early = replace(
                frame,
                initial_batch=frame.initial_batch.model_copy(
                    update={
                        "bars": frame.initial_batch.bars[:-1],
                        "decision_date": previous.trading_date,
                        "cutoff": previous.completed_at + timedelta(minutes=2),
                    }
                ),
            )
            source = _publish(session, early.initial_batch)
            release = _release(session, frame)
            strategies.change_instance(
                session,
                release["id"],
                InstanceCommand(
                    expected_revision=1,
                    desired_state="running",
                    idempotency_key=key("enable"),
                ),
            )
            clock["now"] = formal - timedelta(hours=3)
            with benchmark_inputs(early, clock["now"], source.snapshot_id):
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
            clock["now"] += timedelta(minutes=1)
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
            source = _publish(session, frame.formal_batch)
            observed = publish_registered(
                session,
                SimpleNamespace(release_id=release["id"], batch=frame.formal_batch),
                source,
            )
            clock["now"] = _stamp(times["submitted_at"])
            window = session.scalars(
                select(SimulationDecisionWindow).where(
                    SimulationDecisionWindow.account_id == strategy_id,
                )
            ).one()
            with _resume_inputs(frame, clock["now"]):
                submitted = accounts.submit_scheduled(
                    session,
                    strategy_id,
                    window_id=window.id,
                    key=key("dispatch"),
                    test_scope=True,
                )
            if window.status != "submitted" or len(submitted["orders"]) != 1:
                reject("ORIGINAL_SUBMISSION_REQUIRED")
        # Production clocks have been restored before either of these calls.
        if _time(utc_now()) < frame.last_close:
            reject("EXECUTION_NOT_CLOSED")
        receipt = evidence.register_evidence(
            session,
            kernel.OpenEvidence(
                "worker-confirm-opening-" + token,
                frame.identity.id,
                _stamp(times["opens_at"]),
                _stamp(times["execution_close"]),
                "tradable",
                Decimal("100"),
            ),
            test_scope=True,
        )
        paused = accounts.set_state(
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
            "expected": {role: dict(v) for role, v in EXPECTED.items()},
            "prepared_accounts": {},
        }
        for role in ("strategy", "benchmark"):
            account = accounts.read_account(
                session,
                value[f"{role}_account_id"],
                test_scope=True,
            )
            frozen = Decimal("40000") if role == "strategy" else Decimal("100000")
            if (
                len(account["orders"]) != 1
                or account["orders"][0]["status"] != "accepted"
                or Decimal(account["cash"]) != 100000
                or Decimal(account["fees"]) != 0
                or Decimal(account["frozen_cash"]) != frozen
            ):
                reject("PREPARATION_ALREADY_EXECUTED")
            value["prepared_accounts"][role] = {
                **{name: account[name] for name in ("revision", "state_hash", "binding_hash")},
                "frozen": account["frozen_cash"],
            }
        value["context_hash"] = replay.digest(value)
        return validate_descriptor(value)


def validate_descriptor(value):
    """Strict public fixture descriptor, never a connection URL or executable input."""
    if type(value) is not dict or set(value) != _DESCRIPTOR_KEYS:
        reject("DESCRIPTOR_INVALID")
    if any(
        type(value.get(name)) is not type(expected) or value[name] != expected
        for name, expected in {
            "contract": CONTRACT,
            "schema_revision": HEAD,
            "data_mode": "fixture",
            "historical_fixture_clock": True,
            "system_clock_confirmation": False,
            "worker_started": False,
            "release_version": 1,
        }.items()
    ):
        reject("DESCRIPTOR_INVALID")
    if type(value["database"]) is not str or not NAME_PATTERN.fullmatch(value["database"]):
        reject("OWNED_TEST_DATABASE_REQUIRED")
    frame = scenario(_stamp(value["anchor_utc"]), value["token"])
    if (
        value["instrument_id"] != frame.identity.id
        or value["synthetic_times"] != synthetic_times(frame)
        or value["expected"] != EXPECTED
    ):
        reject("DESCRIPTOR_SCENARIO_MISMATCH")
    if not _stamp(value["anchor_utc"]) <= _stamp(value["evidence_recorded_at"]):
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
    if (
        replay.digest({k: v for k, v in value.items() if k != "context_hash"})
        != value["context_hash"]
    ):
        reject("DESCRIPTOR_HASH_INVALID")
    return value


@contextmanager
def provide_inputs(session, descriptor, now):
    """Enter once, then close the read Session before running a separate Worker.

    Everything retained by the provider is detached immutable fixture data. No
    Session/connection, clock override, source IO or Worker override is installed.
    """
    value = validate_descriptor(descriptor)
    now = _time(now)
    _guard(session, value["database"])
    if (
        not _stamp(value["evidence_recorded_at"])
        <= now
        < _stamp(value["synthetic_times"]["next_close"])
    ):
        reject("INPUT_WINDOW_EXPIRED")
    calendars = []
    for role in ("strategy", "benchmark"):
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
        if any(fact.operation == "action" for fact in facts):
            reject("PERSISTED_ACTIONS_NOT_EMPTY")
        orders = account.orders
        if (
            len(orders) != 1
            or orders[0].request.order_id != value[f"{role}_order_id"]
            or replay.encode(orders[0].session.opens_at) != value["synthetic_times"]["opens_at"]
            or replay.encode(orders[0].session.closes_at)
            != value["synthetic_times"]["execution_close"]
        ):
            reject("PERSISTED_ORDER_MISMATCH")
        if role == "strategy":
            resumes = [fact for fact in facts if fact.operation == "resume"]
            submissions = [fact for fact in facts if fact.operation == "submit"]
            if (
                len(resumes) != 1
                or len(submissions) != 1
                or submissions[0].payload["provenance"]["registered_observation"]["id"]
                != value["registered_observation_id"]
                or submissions[0].payload["provenance"]["decision_window_id"] != value["window_id"]
            ):
                reject("PERSISTED_REGISTERED_PROVENANCE_MISMATCH")
            calendar = replay.decode_calendar(resumes[0].payload["proof"]["calendar"])
        else:
            plan = row.binding["benchmark"]["plan"]
            original_actions = plan["proof"]["inputs"]["bundle"]["actions"]
            if (
                original_actions["events"] != []
                or original_actions["proof"]["complete"] is not True
                or original_actions["proof"]["data_mode"] != "fixture"
                or original_actions["proof"]["instrument_id"] != value["instrument_id"]
            ):
                reject("PERSISTED_ACTIONS_NOT_EMPTY")
            calendar = replay.decode_calendar(plan["calendar"])
        calendars.append(calendar)
        rules = replay.decode_rules(row.binding["rules"])
        if replay.encode(rules) != replay.encode(fixture_rules()):
            reject("PERSISTED_RULES_MISMATCH")
    if calendars[0] != calendars[1]:
        reject("PERSISTED_CALENDAR_MISMATCH")
    record = evidence.latest_evidence(
        session,
        instrument_id=value["instrument_id"],
        opens_at=_stamp(value["synthetic_times"]["opens_at"]),
        now=now,
    )
    opening_payload = evidence.payload_for(record)["evidence"] if record is not None else None
    if (
        record is None
        or record.id != value["evidence_id"]
        or replay.encode(record.recorded_at) != value["evidence_recorded_at"]
        or opening_payload["open_price"] != "100"
        or opening_payload["state"] != "tradable"
        or opening_payload["available_at"] != value["synthetic_times"]["execution_close"]
    ):
        reject("PERSISTED_OPENING_MISMATCH")
    _, bundle, registry = fixture_inputs(
        value["instrument_id"], now=now, rules=rules, calendar=calendars[0], timezone="UTC"
    )
    supplied = corporate_sources.CorporateInput(bundle.actions, ())
    registry = readiness.TrustedRegistry(
        tuple(a for a in registry.approvals if a.category == "actions"), registry.known_cases
    )
    final = corporate_sources.FinalizationApproval(
        corporate_sources.input_digest(supplied),
        bundle.actions.proof.source_id,
        value["instrument_id"],
        "CNY",
        now - timedelta(seconds=1),
        calendars[0].covers_from,
        calendars[0].covers_through,
    )
    providers = MappingProxyType({value["instrument_id"]: lambda *_: supplied})
    with (
        patch.object(corporate_sources, "PROVIDERS", providers),
        patch.object(corporate_sources, "TRUSTED_REGISTRY", registry),
        patch.object(corporate_sources, "FINALIZATION_APPROVALS", (final,)),
    ):
        yield
