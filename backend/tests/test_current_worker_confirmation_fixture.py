"""Offline T18A fixture/authority checks; never create a database or Worker."""

import ast
import inspect
import json
from contextlib import nullcontext
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

import current_worker_confirmation_fixture as fixture
import pytest
from sqlalchemy import String

from laicai.execution import accounts, corporate_sources, evidence, kernel, readiness, replay
from laicai.market.models import BarRevision, CalendarSnapshot, Instrument
from laicai.research.pipeline import prepare_batch

ANCHOR = datetime(2026, 10, 20, 16, tzinfo=UTC)
TOKEN = "A" * 32
DATABASE = "laicai_test_process_" + "a" * 32


@pytest.fixture(autouse=True)
def frozen_unit_schema(monkeypatch):
    """Only this file's in-memory sessions simulate the frozen preparation head."""
    monkeypatch.setattr(fixture, "SCHEMA_REVISION", fixture.HEAD)


def hashed(number):
    return format(number, "064x")


def descriptor(anchor=ANCHOR):
    frame = fixture.scenario(anchor, TOKEN)
    value = {
        "contract": fixture.CONTRACT,
        "schema_revision": fixture.HEAD,
        "database": DATABASE,
        "data_mode": "fixture",
        "historical_fixture_clock": True,
        "system_clock_confirmation": False,
        "worker_started": False,
        "anchor_utc": replay.encode(anchor),
        "token": TOKEN,
        "instrument_id": frame.identity.id,
        "release_id": str(UUID(int=1)),
        "release_version": 1,
        "strategy_account_id": str(UUID(int=2)),
        "benchmark_account_id": str(UUID(int=3)),
        **{
            name: hashed(index + 10)
            for index, name in enumerate(
                (
                    "pair_id",
                    "strategy_order_id",
                    "benchmark_order_id",
                    "registered_observation_id",
                    "window_id",
                    "evidence_id",
                )
            )
        },
        "evidence_recorded_at": replay.encode(anchor + timedelta(seconds=1)),
        "synthetic_times": fixture.synthetic_times(frame),
        "expected": deepcopy(fixture.EXPECTED),
        "prepared_accounts": {
            role: {
                "revision": 4 if role == "strategy" else 1,
                "state_hash": hashed(30 + index),
                "binding_hash": hashed(40 + index),
                "frozen": "40000" if role == "strategy" else "100000",
            }
            for index, role in enumerate(("strategy", "benchmark"))
        },
    }
    return signed(value)


def signed(value):
    value["context_hash"] = replay.digest({k: v for k, v in value.items() if k != "context_hash"})
    return value


@pytest.mark.parametrize("anchor", [ANCHOR, ANCHOR.replace(hour=14), ANCHOR.replace(hour=15)])
def test_finite_scenario_has_twenty_warmups_original_cutoff_and_complete_calendar(anchor):
    frame = fixture.scenario(anchor, TOKEN)
    times = fixture.synthetic_times(frame)
    formal = fixture._stamp(times["formal"])
    execution = fixture._stamp(times["execution_close"])
    assert len(frame.initial_batch.bars) == 21
    assert frame.initial_batch.bars[-1].completed_at == formal
    assert frame.initial_batch.bars[-1].close == Decimal("100")
    assert frame.initial_batch.bars[-2].close == Decimal("99.95")
    assert execution == formal + timedelta(days=1)
    assert execution <= anchor < fixture._stamp(times["next_close"])
    assert kernel.next_legal_session(formal, frame.calendar).closes_at == execution
    assert fixture._stamp(times["cutoff_at"]) == fixture._stamp(times["opens_at"]) - timedelta(
        minutes=15
    )
    assert fixture._stamp(times["submitted_at"]) == formal + timedelta(minutes=35, seconds=2)
    assert frame.formal_batch.cutoff == formal + timedelta(minutes=35)
    assert all(
        second.closes_at - first.closes_at == timedelta(days=1)
        for first, second in zip(frame.calendar.sessions, frame.calendar.sessions[1:], strict=False)
    )
    assert frame.calendar.sessions[-1].closes_at == execution + timedelta(days=2)
    assert frame.identity.verification_status == "fixture"
    assert frame.identity.id.startswith("TEST:")
    assert frame.identity.capabilities["simulation"].status == "disabled"


@pytest.mark.parametrize("token", ["0" * 32, "F" * 32, "0123456789ABCDEF" * 2])
def test_scenario_strings_fit_current_mapped_database_columns_without_a_database(token):
    frame = fixture.scenario(ANCHOR, token)
    values = frame.identity.model_dump(mode="json")
    for column in Instrument.__table__.columns:
        if isinstance(column.type, String):
            assert 0 < len(values[column.name]) <= column.type.length, column.name
    assert frame.identity.id == "TEST:WORKER_CONFIRM_" + token[:17]
    assert frame.identity.symbol == frame.identity.id.removeprefix("TEST:")
    assert len(frame.identity.symbol) == Instrument.__table__.c.symbol.type.length == 32

    # Source references remain bounded input identifiers; persisted calendar
    # and bar identities are the normal, fixed-width preparation digests.
    prepared = prepare_batch(frame.initial_batch)
    assert (
        len(frame.initial_batch.source.source_id) <= BarRevision.__table__.c.source_id.type.length
    )
    assert len(frame.initial_batch.source.normalization_version) <= (
        BarRevision.__table__.c.normalization_version.type.length
    )
    assert len(prepared.calendar_hash) == CalendarSnapshot.__table__.c.id.type.length == 64
    assert all(
        len(value) == BarRevision.__table__.c.id.type.length for value in prepared.bar_hashes
    )


@pytest.mark.parametrize("token", ["a" * 32, "A" * 31, "G" * 32, None, 32, "A" * 33])
def test_token_is_closed_nonexecutable_identity(token):
    with pytest.raises(RuntimeError, match="TOKEN_INVALID"):
        fixture.scenario(ANCHOR, token)


@pytest.mark.parametrize("anchor", [None, "2026-10-20", ANCHOR.replace(tzinfo=None)])
def test_naive_or_non_time_anchor_refused(anchor):
    with pytest.raises(RuntimeError, match="TIME_INVALID"):
        fixture.scenario(anchor, TOKEN)


def test_normal_seals_and_readiness_accept_both_twenty_sample_early_and_formal_frames():
    frame = fixture.scenario(ANCHOR, TOKEN)
    previous = frame.initial_batch.bars[-2]
    early = fixture.replace(
        frame,
        initial_batch=frame.initial_batch.model_copy(
            update={
                "bars": frame.initial_batch.bars[:-1],
                "decision_date": previous.trading_date,
                "cutoff": previous.completed_at + timedelta(minutes=2),
            }
        ),
    )
    formal = frame.formal_batch.bars[-1].completed_at
    for current, at in (
        (early, formal - timedelta(hours=3)),
        (frame, formal + timedelta(minutes=35, seconds=2)),
    ):
        prepared = prepare_batch(current.initial_batch)
        assert prepared.batch == current.initial_batch
        request, bundle, registry = fixture.readiness_inputs(current, at)
        result = readiness.check_readiness(request, bundle, registry)
        assert result.status == "fixture_ready" and result.reasons == ()
        assert not result.formal_data_ready
    assert len(early.initial_batch.bars) == 20


def test_release_uses_normal_twenty_sample_dual_ma_and_explicit_test_weights(monkeypatch):
    received = []

    def draft(_session, command):
        received.append(command.config)
        return {"id": str(UUID(int=1))}

    monkeypatch.setattr(fixture.strategies, "create_draft", draft)
    monkeypatch.setattr(fixture.strategies, "validate_draft", lambda *_: {"status": "validated"})
    monkeypatch.setattr(fixture.strategies, "publish_draft", lambda *_: {"id": str(UUID(int=1))})
    fixture._release(object(), fixture.scenario(ANCHOR, TOKEN))
    config = received[0]
    assert config.algorithm_id == "dual-ma" and config.minimum_history == 20
    assert config.parameters == {"fast_period": 5, "slow_period": 20}
    assert config.risk.max_position_weight == Decimal("0.4")
    assert config.risk.min_cash_weight == Decimal("0.6")
    assert config.timing.delay_minutes == 30 and config.timing.deadline_minutes == 360


def test_descriptor_is_json_only_and_preserves_independent_expected_money():
    value = descriptor()
    copy = json.loads(json.dumps(value))
    assert fixture.validate_descriptor(copy) == value
    assert "postgresql" not in json.dumps(value).lower()
    assert copy["expected"] == {
        "strategy": {"cash": "69970", "fees": "30", "quantity": "300", "cost": "30030"},
        "benchmark": {"cash": "9910", "fees": "90", "quantity": "900", "cost": "90090"},
    }
    for role, quantity in (("strategy", Decimal("300")), ("benchmark", Decimal("900"))):
        saved = copy["expected"][role]
        assert Decimal(saved["cost"]) == quantity * 100 + Decimal(saved["fees"])
        assert Decimal(saved["cash"]) + Decimal(saved["cost"]) == 100000
        assert Decimal(saved["fees"]) == quantity * Decimal("0.1")


@pytest.mark.parametrize(
    "change",
    [
        lambda v: v.update(contract="other"),
        lambda v: v.update(data_mode="real"),
        lambda v: v.update(schema_revision="0032_fund_profiles"),
        lambda v: v.update(database="laicai_local_20261020"),
        lambda v: v.update(database="laicai_test_other"),
        lambda v: v.update(historical_fixture_clock=1),
        lambda v: v.update(system_clock_confirmation=True),
        lambda v: v.update(worker_started=True),
        lambda v: v.update(release_version=True),
        lambda v: v.update(instrument_id="XSHG:510300"),
        lambda v: v.update(strategy_account_id=v["benchmark_account_id"]),
        lambda v: v.update(release_id="broken"),
        lambda v: v.update(evidence_id="untrusted"),
        lambda v: v.update(token="G" * 32),
        lambda v: v["synthetic_times"].update(opens_at=v["synthetic_times"]["formal"]),
        lambda v: v["expected"]["strategy"].update(cash="100000"),
        lambda v: v["expected"]["benchmark"].update(fees=90),
        lambda v: v["prepared_accounts"]["strategy"].update(frozen="0"),
        lambda v: v["prepared_accounts"]["benchmark"].update(revision=True),
        lambda v: v.update(evidence_recorded_at=v["synthetic_times"]["formal"]),
        lambda v: v.update(extra="not allowed"),
    ],
)
def test_signed_descriptor_cannot_grant_authority_or_change_plan(change):
    value = descriptor()
    change(value)
    signed(value)
    with pytest.raises(RuntimeError, match="CURRENT_CONFIRMATION_"):
        fixture.validate_descriptor(value)


def test_descriptor_hash_is_not_replaceable_with_arbitrary_valid_hash():
    value = descriptor()
    value["context_hash"] = "f" * 64
    with pytest.raises(RuntimeError, match="DESCRIPTOR_HASH_INVALID"):
        fixture.validate_descriptor(value)


class FakeSession:
    def __init__(self, database=DATABASE, connected=None, revision=fixture.HEAD, retired=None):
        self.database, self.connected, self.revision, self.retired = (
            database,
            database if connected is None else connected,
            revision,
            retired,
        )
        self.rows, self.calls, self.closed = {}, [], False

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.closed = True

    def begin(self):
        return nullcontext()

    def get_bind(self):
        return SimpleNamespace(engine=SimpleNamespace(url=SimpleNamespace(database=self.database)))

    def scalar(self, statement):
        assert not self.closed
        source = str(statement)
        self.calls.append(source)
        if "current_database()" in source:
            return self.connected
        if "to_regclass" in source:
            return self.retired
        if "count(" in source:
            return 0
        raise AssertionError("unexpected offline statement")

    def scalars(self, statement):
        assert not self.closed
        self.calls.append(str(statement))
        if "alembic_version" in str(statement):
            return SimpleNamespace(all=lambda: [self.revision])
        return SimpleNamespace(one=lambda: self.window)

    def get(self, kind, identifier):
        assert not self.closed
        return self.rows.get((kind, identifier))

    def add(self, item):
        self.calls.append(("add", type(item).__name__))

    def flush(self):
        self.calls.append("flush")


@pytest.mark.parametrize(
    "kwargs,code",
    [
        ({"database": "laicai_local_20261020"}, "OWNED_TEST_DATABASE_REQUIRED"),
        ({"connected": "other"}, "DATABASE_MISMATCH"),
        ({"revision": "0032_fund_profiles"}, "CURRENT_SCHEMA_REQUIRED"),
        ({"retired": "runtime_database_identity"}, "RETIRED_RUNTIME_REFUSED"),
    ],
)
def test_current_owned_guard_refuses_before_business_reads(kwargs, code):
    with pytest.raises(RuntimeError, match=code):
        fixture._guard(FakeSession(**kwargs))


@pytest.mark.parametrize(
    "revision", ["0034_stock_distribution_queries", "0035_unknown", "0036_future"]
)
def test_guard_uses_exact_head_not_prefix_or_future_head(revision):
    assert fixture._guard(FakeSession()) == DATABASE
    with pytest.raises(RuntimeError, match="CURRENT_SCHEMA_REQUIRED"):
        fixture._guard(FakeSession(revision=revision))
    with pytest.raises(RuntimeError, match="DATABASE_MISMATCH"):
        fixture._guard(FakeSession(), "other")


def test_future_or_expired_prepare_anchor_refuses_before_session_creation(monkeypatch):
    monkeypatch.setattr(fixture, "utc_now", lambda: ANCHOR)
    monkeypatch.setattr(fixture, "Session", lambda *_: pytest.fail("session created"))
    for at in (ANCHOR + timedelta(seconds=1), ANCHOR - timedelta(minutes=6)):
        with pytest.raises(RuntimeError, match="PREPARATION_ANCHOR_EXPIRED"):
            fixture.prepare_submitted(object(), at, TOKEN)


def summary(value, role, revision):
    return {
        "id": value[f"{role}_account_id"],
        "revision": revision,
        "state_hash": value["prepared_accounts"][role]["state_hash"],
        "binding_hash": value["prepared_accounts"][role]["binding_hash"],
        "cash": "100000",
        "fees": "0",
        "frozen_cash": "40000" if role == "strategy" else "100000",
        "orders": [{"id": value[f"{role}_order_id"], "status": "accepted"}],
    }


@pytest.mark.parametrize(
    "role,quantity,frozen", [("strategy", "300", "40000"), ("benchmark", "900", "100000")]
)
def test_production_summary_exposes_accepted_order_and_frozen_cash_not_frozen(
    role, quantity, frozen
):
    value = descriptor()
    frame = fixture.scenario(ANCHOR, TOKEN)
    formal = fixture._stamp(value["synthetic_times"]["formal"])
    at = fixture._stamp(value["synthetic_times"]["submitted_at"])
    account = kernel.Account(
        value[f"{role}_account_id"], "CNY", Decimal("100000"), formal - timedelta(hours=3)
    )
    request = kernel.Request(
        value[f"{role}_order_id"],
        hashed(901),
        frame.identity.id,
        "buy",
        Decimal(quantity),
        Decimal(frozen),
        formal + timedelta(minutes=1),
        formal + timedelta(minutes=1),
        at,
        Decimal("100000"),
        formal,
        formal + timedelta(minutes=1),
    )
    account = kernel.submit_order(account, request, frame.rules, frame.calendar)
    row = SimpleNamespace(
        id=account.account_id,
        role=role,
        release_id=value["release_id"],
        instrument_id=frame.identity.id,
        currency="CNY",
        data_mode="fixture",
        revision=1,
        archived=False,
        created_at=account.created_at,
        state_hash=replay.account_hash(account),
        binding_hash=hashed(902),
    )
    actual = accounts._summary(row, account, at)
    assert actual["orders"][0]["status"] == "accepted"
    assert actual["frozen_cash"] == frozen and "frozen" not in actual
    assert actual["cash"] == "100000" and actual["fees"] == "0"


def test_preparation_stops_before_confirmation_and_restores_clock_before_receipt(monkeypatch):
    value, session, events = descriptor(), FakeSession(), []
    session.window = SimpleNamespace(id=value["window_id"], status="submitted")
    original_account_clock, original_evidence_clock = accounts.utc_now, evidence.utc_now
    monkeypatch.setattr(fixture, "utc_now", lambda: ANCHOR)
    monkeypatch.setattr(fixture, "Session", lambda *_: session)
    monkeypatch.setattr(fixture, "_publish", lambda *_: SimpleNamespace(snapshot_id=hashed(95)))
    monkeypatch.setattr(fixture, "_release", lambda *_: {"id": value["release_id"], "version": 1})
    monkeypatch.setattr(fixture.strategies, "change_instance", lambda *_: None)
    monkeypatch.setattr(
        fixture.benchmark_service,
        "open_experiment",
        lambda *_args, **_kw: {
            "strategy_account": summary(value, "strategy", 0),
            "benchmark_account": summary(value, "benchmark", 1),
            "pair_id": value["pair_id"],
        },
    )

    def set_state(*_args, **_kwargs):
        historical = accounts.utc_now is not original_account_clock
        events.append(("pause", historical))
        return summary(value, "strategy", 1 if historical else 4)

    monkeypatch.setattr(accounts, "set_state", set_state)
    monkeypatch.setattr(
        fixture.account_views,
        "resume_check",
        lambda *_a, **_k: {
            "status": "ready",
            "check_id": hashed(88),
        },
    )
    monkeypatch.setattr(accounts, "resume_account", lambda *_a, **_k: None)
    monkeypatch.setattr(
        fixture,
        "publish_registered",
        lambda *_a, **_k: SimpleNamespace(
            id=value["registered_observation_id"],
        ),
    )

    def submit(*_args, **_kwargs):
        events.append(("submit", accounts.utc_now()))
        return summary(value, "strategy", 3)

    monkeypatch.setattr(accounts, "submit_scheduled", submit)
    monkeypatch.setattr(
        accounts,
        "read_account",
        lambda _s, account_id, **_k: summary(
            value,
            "strategy" if account_id == value["strategy_account_id"] else "benchmark",
            4 if account_id == value["strategy_account_id"] else 1,
        ),
    )

    def register(_session, proof, **kwargs):
        assert accounts.utc_now is original_account_clock
        assert evidence.utc_now is original_evidence_clock
        assert proof.available_at == fixture._stamp(value["synthetic_times"]["execution_close"])
        assert proof.open_price == Decimal("100") and kwargs == {"test_scope": True}
        events.append(("receipt", "real clock restored"))
        return SimpleNamespace(id=value["evidence_id"], recorded_at=ANCHOR + timedelta(seconds=1))

    monkeypatch.setattr(evidence, "register_evidence", register)
    monkeypatch.setattr(accounts, "confirm_order", lambda *_a, **_k: pytest.fail("confirmed"))
    actual = fixture.prepare_submitted(object(), ANCHOR, TOKEN)
    assert fixture.validate_descriptor(actual) is actual
    assert events == [
        ("pause", True),
        ("submit", fixture._stamp(value["synthetic_times"]["submitted_at"])),
        ("receipt", "real clock restored"),
        ("pause", False),
    ]
    assert accounts.utc_now is original_account_clock


def persisted(monkeypatch, value):
    session = FakeSession()
    frame = fixture.scenario(fixture._stamp(value["anchor_utc"]), value["token"])
    bundles = {}
    for role in ("strategy", "benchmark"):
        row = SimpleNamespace(
            id=value[f"{role}_account_id"],
            role=role,
            instrument_id=value["instrument_id"],
            release_id=value["release_id"],
            data_mode="fixture",
            binding_hash=value["prepared_accounts"][role]["binding_hash"],
            binding={
                "pair_id": value["pair_id"],
                "rules": replay.encode(frame.rules),
                "benchmark": {
                    "plan": {
                        "calendar": replay.encode(frame.calendar),
                        "proof": {
                            "inputs": {
                                "bundle": {
                                    "actions": {
                                        "events": [],
                                        "proof": {
                                            "complete": True,
                                            "data_mode": "fixture",
                                            "instrument_id": value["instrument_id"],
                                        },
                                    }
                                }
                            }
                        },
                    }
                },
            },
        )
        order = SimpleNamespace(
            request=SimpleNamespace(order_id=value[f"{role}_order_id"]),
            session=next(s for s in frame.calendar.sessions if s.closes_at == frame.last_close),
        )
        facts = (
            []
            if role == "benchmark"
            else [
                SimpleNamespace(
                    operation="resume",
                    payload={"proof": {"calendar": replay.encode(frame.calendar)}},
                ),
                SimpleNamespace(
                    operation="submit",
                    payload={
                        "provenance": {
                            "registered_observation": {"id": value["registered_observation_id"]},
                            "decision_window_id": value["window_id"],
                        }
                    },
                ),
            ]
        )
        session.rows[(fixture.SimulationAccount, row.id)] = row
        bundles[row.id] = SimpleNamespace(orders=(order,)), facts, None
    monkeypatch.setattr(accounts, "_reconstruct", lambda _session, row: bundles[row.id])
    record = SimpleNamespace(
        id=value["evidence_id"], recorded_at=fixture._stamp(value["evidence_recorded_at"])
    )
    monkeypatch.setattr(evidence, "latest_evidence", lambda *_a, **_k: record)
    monkeypatch.setattr(
        evidence,
        "payload_for",
        lambda *_: {
            "evidence": {
                "open_price": "100",
                "state": "tradable",
                "available_at": value["synthetic_times"]["execution_close"],
            }
        },
    )
    return session, frame, record, bundles


def test_inputs_are_detached_empty_fixture_coverage_restore_globals_and_never_change_clock(
    monkeypatch,
):
    value = descriptor()
    session, frame, _, _ = persisted(monkeypatch, value)
    original = (
        corporate_sources.PROVIDERS,
        corporate_sources.TRUSTED_REGISTRY,
        corporate_sources.FINALIZATION_APPROVALS,
        accounts.utc_now,
        evidence.utc_now,
    )
    with fixture.provide_inputs(session, value, ANCHOR + timedelta(seconds=2)):
        provider = corporate_sources.PROVIDERS[value["instrument_id"]]
        session.closed = (
            True  # Root may release its database connection before starting the Worker.
        )
        supplied = provider(None, None, ANCHOR)
        assert supplied.evidence.events == supplied.finalizations == ()
        assert supplied.evidence.proof.data_mode == "fixture"
        assert supplied.evidence.proof.instrument_id == frame.identity.id
        assert supplied.evidence.proof.complete is True
        assert len(corporate_sources.TRUSTED_REGISTRY.approvals) == 1
        assert corporate_sources.TRUSTED_REGISTRY.approvals[0].category == "actions"
        assert accounts.utc_now is original[3] and evidence.utc_now is original[4]
    assert (
        corporate_sources.PROVIDERS,
        corporate_sources.TRUSTED_REGISTRY,
        corporate_sources.FINALIZATION_APPROVALS,
        accounts.utc_now,
        evidence.utc_now,
    ) == original


@pytest.mark.parametrize("at", [ANCHOR, ANCHOR + timedelta(days=1)])
def test_inputs_reject_receipt_from_future_and_crossed_next_close(monkeypatch, at):
    value = descriptor()
    session, _, _, _ = persisted(monkeypatch, value)
    with pytest.raises(RuntimeError, match="INPUT_WINDOW_EXPIRED"):
        with fixture.provide_inputs(session, value, at):
            pytest.fail("yielded")


@pytest.mark.parametrize(
    "mutation",
    ["binding", "pair", "order", "observation", "calendar", "actions", "receipt", "price"],
)
def test_original_persistence_is_rechecked_before_installing_provider(monkeypatch, mutation):
    value = descriptor()
    session, frame, record, bundles = persisted(monkeypatch, value)
    row = session.rows[(fixture.SimulationAccount, value["strategy_account_id"])]
    if mutation == "binding":
        row.binding_hash = "f" * 64
    elif mutation == "pair":
        row.binding["pair_id"] = "f" * 64
    elif mutation == "order":
        bundles[row.id][0].orders[0].request.order_id = "f" * 64
    elif mutation == "observation":
        bundles[row.id][1][1].payload["provenance"]["registered_observation"]["id"] = "f" * 64
    elif mutation == "calendar":
        changed = replace_calendar = fixture.replace(
            frame.calendar, covers_through=frame.calendar.covers_through + timedelta(days=1)
        )
        bundles[row.id][1][0].payload["proof"]["calendar"] = replay.encode(changed)
        assert replace_calendar != frame.calendar
    elif mutation == "actions":
        benchmark_row = session.rows[(fixture.SimulationAccount, value["benchmark_account_id"])]
        benchmark_row.binding["benchmark"]["plan"]["proof"]["inputs"]["bundle"]["actions"][
            "events"
        ] = ["not empty"]
    elif mutation == "receipt":
        record.id = "f" * 64
    else:
        monkeypatch.setattr(evidence, "payload_for", lambda *_: {"evidence": {"open_price": "999"}})
    original = corporate_sources.PROVIDERS
    with pytest.raises(RuntimeError, match="PERSISTED_"):
        with fixture.provide_inputs(session, value, ANCHOR + timedelta(seconds=2)):
            pytest.fail("yielded")
    assert corporate_sources.PROVIDERS is original


def test_provider_globals_restore_after_worker_scope_error(monkeypatch):
    value = descriptor()
    session, _, _, _ = persisted(monkeypatch, value)
    original = corporate_sources.PROVIDERS
    with pytest.raises(RuntimeError, match="offline fault"):
        with fixture.provide_inputs(session, value, ANCHOR + timedelta(seconds=2)):
            raise RuntimeError("offline fault")
    assert corporate_sources.PROVIDERS is original


def test_helper_has_no_worker_process_database_creation_or_confirmation_call():
    source = Path(fixture.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported = {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)} | {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    }
    assert not imported & {"subprocess", "socket", "httpx", "psycopg", "laicai.worker"}
    forbidden = {
        "confirm_order",
        "prepare_history",
        "check_target",
        "assert_fresh",
        "refresh",
        "Popen",
        "create_engine",
    }
    assert (
        not {
            node.func.attr
            for node in ast.walk(tree)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
        }
        & forbidden
    )
    assert "CREATE DATABASE" not in source and "DROP DATABASE" not in source
    assert "historical_clock" not in inspect.getsource(fixture.provide_inputs)
