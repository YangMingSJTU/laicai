"""Offline Current0045 partial proof/fixture checks: no database, source IO or Worker."""

import ast
import inspect
import json
from contextlib import nullcontext
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID

import current_worker_partial_chain_fixture as fixture
import pytest
from sqlalchemy import String
from test_current_worker_confirmation_fixture import FakeSession as ConfirmationSession
from test_current_worker_confirmation_fixture import hashed, signed, summary

from laicai.execution import (
    accounts,
    benchmark_sources,
    corporate_actions,
    corporate_sources,
    evidence,
    kernel,
    readiness,
    replay,
    resume_gate,
)
from laicai.market.models import BarRevision, CalendarSnapshot, Instrument
from laicai.research.pipeline import prepare_batch

ANCHOR = datetime(2026, 10, 20, 16, tzinfo=UTC)
TOKEN = "B" * 32
DATABASE = "laicai_test_process_" + "b" * 32


@pytest.fixture(autouse=True)
def frozen_unit_schema(monkeypatch):
    monkeypatch.setattr(fixture, "SCHEMA_REVISION", fixture.HEAD)
    monkeypatch.setattr(fixture.confirmation, "SCHEMA_REVISION", fixture.HEAD)


def descriptor(anchor=ANCHOR):
    frame = fixture.scenario(anchor, TOKEN)
    event = fixture.dividend_for(frame)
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
        "expected_actions": deepcopy(fixture.EXPECTED_ACTIONS),
        "expected_orders": deepcopy(fixture.EXPECTED_ORDERS),
        "action_id": event.action_id,
        "action_terms": corporate_actions.action_payload(event),
        "action_terms_hash": corporate_actions.terms_hash(event),
        "split_id": fixture.split_for(frame).action_id,
        "split_terms": corporate_actions.action_payload(fixture.split_for(frame)),
        "split_terms_hash": corporate_actions.terms_hash(fixture.split_for(frame)),
        "readiness_hashes": fixture._readiness_hashes(frame),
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


class FakeSession(ConfirmationSession):
    def __init__(self, **kwargs):
        super().__init__(database=DATABASE, revision=fixture.HEAD, **kwargs)
        self.no_autoflush = nullcontext()


def prepared_proof(frame):
    """Build the normal pure benchmark proof, not a permissive verifier stub."""
    at = fixture._stamp(fixture.synthetic_times(frame)["benchmark_at"])
    request, bundle, registry = fixture.readiness_bundle(fixture._early(frame), at)
    report = readiness.check_readiness(request, bundle, registry)
    assert report.status == "fixture_ready" and not report.reasons
    sample = bundle.market.samples[-1]
    proof = {
        "contract": "benchmark-readiness/v1",
        "instrument_id": frame.identity.id,
        "currency": "CNY",
        "data_mode": "fixture",
        "checked_at": at,
        "valid_until": report.valid_until,
        "snapshot_id": hashed(501),
        "snapshot_hash": hashed(502),
        "observation_id": hashed(503),
        "calendar_id": hashed(504),
        "evidence_hashes": {
            category: readiness.evidence_digest(getattr(bundle, category))
            for category in readiness.CATEGORIES
        },
        "registry_hash": replay.digest(resume_gate.registry_payload(registry)),
        "execution_code_hash": readiness.EXECUTION_CODE_HASH,
        "inputs": benchmark_sources.evidence_payload(
            {"request": request, "bundle": bundle, "registry": registry}
        ),
    }
    reference = {
        "snapshot_id": hashed(501),
        "input_hash": hashed(502),
        "bar_id": hashed(505),
        "source_id": frame.initial_batch.source.source_id,
        "close": sample.close,
        "volume": sample.volume,
        "closes_at": sample.closes_at,
        "available_at": sample.available_at,
        "recorded_at": sample.recorded_at,
    }
    return replay.encode({"calendar": frame.calendar, "reference": reference, "proof": proof})


def persisted(monkeypatch, value):
    session = FakeSession()
    frame = fixture.scenario(fixture._stamp(value["anchor_utc"]), value["token"])
    plan, bundles = prepared_proof(frame), {}
    for role in fixture.EXPECTED:
        row = SimpleNamespace(
            id=value[f"{role}_account_id"],
            role=role,
            instrument_id=value["instrument_id"],
            release_id=value["release_id"],
            currency="CNY",
            created_at=fixture._stamp(value["synthetic_times"]["benchmark_at"]),
            data_mode="fixture",
            binding_hash=value["prepared_accounts"][role]["binding_hash"],
            binding={
                "pair_id": value["pair_id"],
                "rules": replay.encode(frame.rules),
                "benchmark": {"plan": deepcopy(plan)},
            },
        )
        order = SimpleNamespace(
            request=SimpleNamespace(
                order_id=value[f"{role}_order_id"],
                side="buy",
                quantity=Decimal(fixture.EXPECTED_ORDERS[role]["quantity"]),
                cash_budget=Decimal("40000" if role == "strategy" else "100000"),
                historical_volume=Decimal("5000"),
            ),
            liquidity_cap=Decimal("500"),
            status="accepted",
            filled_quantity=Decimal("0"),
            cancelled_quantity=Decimal("0"),
            session=next(s for s in frame.calendar.sessions if s.closes_at == frame.last_close),
        )
        proofs = {
            stage: {
                "calendar": replay.encode(frame.calendar),
                "evidence_hashes": {"actions": value["readiness_hashes"][stage]},
            }
            for stage in ("resume", "submit")
        }
        facts = (
            []
            if role == "benchmark"
            else [
                SimpleNamespace(operation="resume", payload={"proof": proofs["resume"]}),
                SimpleNamespace(
                    operation="submit",
                    payload={
                        "provenance": {
                            "readiness_proof": proofs["submit"],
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


@pytest.mark.parametrize("hour", [0, 14, 15, 16, 23])
def test_dates_keep_original_execution_and_all_economic_stages_past_actual_anchor(hour):
    anchor = ANCHOR.replace(hour=hour)
    frame = fixture.scenario(anchor, TOKEN)
    times = fixture.synthetic_times(frame)
    stamps = {key: fixture._stamp(value) for key, value in times.items()}
    formal, close = stamps["formal"], stamps["execution_close"]
    assert len(frame.initial_batch.bars) == 21
    assert len(fixture._early(frame).initial_batch.bars) == 20
    assert close == formal + timedelta(days=1) == frame.last_close
    assert stamps["record_at"] == formal + timedelta(days=2, hours=-1)
    assert stamps["ex_at"] == formal + timedelta(days=3, hours=-1)
    assert stamps["pay_at"] == formal + timedelta(days=4, hours=-1)
    assert stamps["split_at"] == formal + timedelta(days=4, minutes=-30)
    assert close < stamps["record_at"] < stamps["ex_at"] < stamps["pay_at"] <= anchor
    assert stamps["pay_at"] < stamps["split_at"] < stamps["last_completed_close"] <= anchor
    assert stamps["last_completed_close"] <= anchor < stamps["next_close"]
    assert stamps["next_close"] == formal + timedelta(days=5)
    assert stamps["submitted_at"] == formal + timedelta(minutes=35, seconds=2)
    assert stamps["cutoff_at"] == stamps["opens_at"] - timedelta(minutes=15)
    assert kernel.next_legal_session(formal, frame.calendar).closes_at == close
    for key in ("record_at", "ex_at", "pay_at", "split_at"):
        assert any(s.opens_at < stamps[key] < s.closes_at for s in frame.calendar.sessions)
    assert frame.calendar.sessions[-1].closes_at == formal + timedelta(days=6)
    assert all(
        second.closes_at - first.closes_at == timedelta(days=1)
        for first, second in zip(frame.calendar.sessions, frame.calendar.sessions[1:], strict=False)
    )
    assert frame.identity.id.startswith("TEST:")
    assert frame.identity.capabilities["simulation"].status == "disabled"


@pytest.mark.parametrize("token", ["0" * 32, "F" * 32, "0123456789ABCDEF" * 2])
def test_all_mapped_identity_source_and_digest_lengths_fit_without_a_database(token):
    frame = fixture.scenario(ANCHOR, token)
    values = frame.identity.model_dump(mode="json")
    for column in Instrument.__table__.columns:
        if isinstance(column.type, String):
            assert 0 < len(values[column.name]) <= column.type.length, column.name
    assert len(frame.identity.symbol) == 32
    assert frame.identity.id == "TEST:WORKER_PARTIAL_" + token[:17]
    batch = prepare_batch(frame.initial_batch)
    assert (
        len(frame.initial_batch.source.source_id) <= BarRevision.__table__.c.source_id.type.length
    )
    assert len(batch.calendar_hash) == CalendarSnapshot.__table__.c.id.type.length == 64
    assert all(len(value) == BarRevision.__table__.c.id.type.length for value in batch.bar_hashes)


@pytest.mark.parametrize("token", ["a" * 32, "B" * 31, "G" * 32, None, 32, "B" * 33])
def test_invalid_tokens_never_become_synthetic_identities(token):
    with pytest.raises(RuntimeError, match="TOKEN_INVALID"):
        fixture.scenario(ANCHOR, token)


def test_three_initial_readiness_stages_each_freeze_the_same_nonempty_terms():
    frame = fixture.scenario(ANCHOR, TOKEN)
    times = fixture.synthetic_times(frame)
    terms = fixture.actions_for(frame)
    hashes = []
    for current, stage, name in (
        (fixture._early(frame), "benchmark", "benchmark_at"),
        (fixture._early(frame), "resume", "resume_at"),
        (frame, "submit", "submitted_at"),
    ):
        request, bundle, registry = fixture.readiness_bundle(current, fixture._stamp(times[name]))
        report = readiness.check_readiness(request, bundle, registry)
        assert report.status == "fixture_ready" and not report.reasons
        assert not report.formal_data_ready
        assert bundle.actions.events == terms
        assert readiness.evidence_digest(bundle.actions) == fixture._readiness_hashes(frame)[stage]
        hashes.append(readiness.evidence_digest(bundle.actions))
    assert len(set(hashes)) == 3  # Receipt times differ; terms do not.
    _, frozen, _ = benchmark_sources.verify_prepared(prepared_proof(frame))
    assert frozen.actions.events == terms


def test_descriptor_is_json_only_and_uses_independent_money_and_tagged_terms():
    value = descriptor()
    assert fixture.validate_descriptor(json.loads(json.dumps(value))) == value
    assert "postgresql" not in json.dumps(value).lower()
    assert value["action_terms"]["kind"] == "cash_dividend"
    assert value["action_terms_hash"] == replay.digest(value["action_terms"])
    assert value["expected"] == {
        "strategy": {"cash": "70240", "fees": "30", "quantity": "600", "cost": "30030"},
        "benchmark": {"cash": "50400", "fees": "50", "quantity": "1000", "cost": "50050"},
    }
    for role in fixture.EXPECTED:
        trade, action = value["expected"][role], value["expected_actions"][role]
        quantity = Decimal(fixture.CONFIRMED_EXPECTED[role]["quantity"])
        assert Decimal(trade["quantity"]) == quantity * 2
        assert Decimal(trade["cost"]) == quantity * 100 + Decimal(trade["fees"])
        assert Decimal(action["gross"]) == quantity
        assert Decimal(action["tax"]) == quantity / 10
        assert Decimal(action["net"]) == quantity * Decimal("0.9")
        assert Decimal(trade["cash"]) + Decimal(trade["cost"]) - Decimal(action["net"]) == 100000


@pytest.mark.parametrize(
    "change",
    [
        lambda v: v.update(contract="other"),
        lambda v: v.update(schema_revision="0033_stock_profiles"),
        lambda v: v.update(database="laicai_local_20261020"),
        lambda v: v.update(database="laicai_test_other"),
        lambda v: v.update(data_mode="real"),
        lambda v: v.update(historical_fixture_clock=1),
        lambda v: v.update(system_clock_confirmation=True),
        lambda v: v.update(worker_started=True),
        lambda v: v.update(release_version=True),
        lambda v: v.update(strategy_account_id=v["benchmark_account_id"]),
        lambda v: v.update(release_id="broken"),
        lambda v: v.update(action_id="other"),
        lambda v: v.update(split_id="different"),
        lambda v: v["split_terms"].update(ratio="3"),
        lambda v: v["split_terms"].update(effective_at=v["synthetic_times"]["pay_at"]),
        lambda v: v.update(split_terms_hash="f" * 64),
        lambda v: v["action_terms"].update(gross_per_share="2"),
        lambda v: v["action_terms"].pop("kind"),
        lambda v: v.update(action_terms_hash="f" * 64),
        lambda v: v["expected"]["strategy"].update(cash="69970"),
        lambda v: v["expected_actions"]["benchmark"].update(phase_count=True),
        lambda v: v["readiness_hashes"].update(benchmark="f" * 64),
        lambda v: v["synthetic_times"].update(next_close=v["synthetic_times"]["execution_close"]),
        lambda v: v.update(evidence_recorded_at=v["synthetic_times"]["pay_at"]),
        lambda v: v["prepared_accounts"]["strategy"].update(revision=True),
        lambda v: v["prepared_accounts"]["benchmark"].update(frozen="0"),
        lambda v: v.update(extra="not allowed"),
    ],
)
def test_even_resigned_descriptor_cannot_change_authority_terms_dates_or_oracles(change):
    value = descriptor()
    change(value)
    with pytest.raises(RuntimeError, match="CURRENT_(PARTIAL_CHAIN|CONFIRMATION)_"):
        fixture.validate_descriptor(signed(value))


def test_unsigned_descriptor_change_is_rejected():
    value = descriptor()
    value["context_hash"] = "f" * 64
    with pytest.raises(RuntimeError, match="DESCRIPTOR_HASH_INVALID"):
        fixture.validate_descriptor(value)


def test_preparation_tail_keeps_both_original_accepted_orders_and_actual_receipt_clock(monkeypatch):
    value, session, stages = descriptor(), FakeSession(), []
    frame = fixture.scenario(ANCHOR, TOKEN)
    session.window = SimpleNamespace(id=value["window_id"], status="submitted")
    original_clock, original_evidence_clock = accounts.utc_now, evidence.utc_now
    monkeypatch.setattr(fixture, "utc_now", lambda: ANCHOR)
    monkeypatch.setattr(fixture, "Session", lambda *_: session)
    monkeypatch.setattr(
        fixture.confirmation, "_publish", lambda *_: SimpleNamespace(snapshot_id=hashed(95))
    )
    monkeypatch.setattr(fixture, "_release", lambda *_: {"id": value["release_id"], "version": 1})
    monkeypatch.setattr(fixture.strategies, "change_instance", lambda *_: None)

    def open_pair(*_args, **_kwargs):
        request, bundle, _ = benchmark_sources.PROVIDERS[frame.identity.id]()
        assert bundle.actions.events == fixture.actions_for(frame)
        assert request.checked_at == accounts.utc_now()
        stages.append("benchmark")
        return {
            "strategy_account": summary(value, "strategy", 0),
            "benchmark_account": summary(value, "benchmark", 1),
            "pair_id": value["pair_id"],
        }

    monkeypatch.setattr(fixture.benchmark_service, "open_experiment", open_pair)

    def set_state(*_args, **_kwargs):
        historical = accounts.utc_now is not original_clock
        stages.append("synthetic_pause" if historical else "actual_pause")
        return summary(value, "strategy", 1 if historical else 4)

    monkeypatch.setattr(accounts, "set_state", set_state)

    def resume_check(*_args, **_kwargs):
        request, bundle = resume_gate.PROVIDERS[frame.identity.id]()
        assert bundle.actions.events == fixture.actions_for(frame)
        assert request.checked_at == accounts.utc_now()
        stages.append("resume")
        return {"status": "ready", "check_id": hashed(88)}

    monkeypatch.setattr(fixture.account_views, "resume_check", resume_check)
    monkeypatch.setattr(accounts, "resume_account", lambda *_a, **_k: None)
    monkeypatch.setattr(
        fixture,
        "publish_registered",
        lambda *_a, **_k: SimpleNamespace(id=value["registered_observation_id"]),
    )

    def submit(*_args, **_kwargs):
        request, bundle = resume_gate.PROVIDERS[frame.identity.id]()
        assert bundle.actions.events == fixture.actions_for(frame)
        assert request.checked_at == accounts.utc_now()
        stages.append("submit")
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
        assert accounts.utc_now is original_clock and evidence.utc_now is original_evidence_clock
        assert proof.available_at == fixture._stamp(value["synthetic_times"]["execution_close"])
        assert proof.open_price == Decimal("100") and kwargs == {"test_scope": True}
        stages.append("actual_receipt")
        return SimpleNamespace(id=value["evidence_id"], recorded_at=ANCHOR + timedelta(seconds=1))

    monkeypatch.setattr(evidence, "register_evidence", register)
    monkeypatch.setattr(accounts, "confirm_order", lambda *_a, **_k: pytest.fail("confirmed"))
    actual = fixture.prepare_submitted(object(), ANCHOR, TOKEN)
    assert actual == value
    assert stages == [
        "benchmark",
        "synthetic_pause",
        "resume",
        "submit",
        "actual_receipt",
        "actual_pause",
    ]
    assert session.closed and accounts.utc_now is original_clock


def test_future_or_expired_anchor_never_opens_a_session(monkeypatch):
    monkeypatch.setattr(fixture, "utc_now", lambda: ANCHOR)
    monkeypatch.setattr(fixture, "Session", lambda *_: pytest.fail("session created"))
    for at in (ANCHOR + timedelta(seconds=1), ANCHOR - timedelta(minutes=6)):
        with pytest.raises(RuntimeError, match="PREPARATION_ANCHOR_EXPIRED"):
            fixture.prepare_submitted(object(), at, TOKEN)


def test_detached_provider_uses_original_terms_new_actual_envelope_and_no_open_session(monkeypatch):
    value = descriptor()
    session, frame, _, _ = persisted(monkeypatch, value)
    now = ANCHOR + timedelta(seconds=2)
    original = (
        corporate_sources.PROVIDERS,
        corporate_sources.TRUSTED_REGISTRY,
        corporate_sources.FINALIZATION_APPROVALS,
        accounts.utc_now,
        evidence.utc_now,
    )
    old = deepcopy(session.rows[(fixture.SimulationAccount, value["benchmark_account_id"])].binding)
    with fixture.provide_inputs(session, value, now):
        session.closed = True  # Child releases the read connection before main().
        supplied = corporate_sources.PROVIDERS[value["instrument_id"]](None, None, now)
        assert supplied.evidence.events == fixture.actions_for(frame)
        assert supplied.evidence.proof.recorded_at == fixture._stamp(value["evidence_recorded_at"])
        assert (
            supplied.evidence.proof.as_of
            == supplied.evidence.proof.available_at
            == fixture._stamp(value["evidence_recorded_at"])
        )
        assert supplied.evidence.proof.evidence_id.startswith("runtime-")
        assert supplied.evidence.proof.data_mode == "fixture"
        assert supplied.evidence.proof.complete is True
        assert len(corporate_sources.TRUSTED_REGISTRY.approvals) == 1
        assert corporate_sources.TRUSTED_REGISTRY.approvals[0].category == "actions"
        for role in fixture.EXPECTED:
            row = session.rows[(fixture.SimulationAccount, value[f"{role}_account_id"])]
            accepted, payload = corporate_sources.validate(
                supplied,
                row=row,
                identity=frame.identity,
                now=now,
                registry=corporate_sources.TRUSTED_REGISTRY,
                finalization_approvals=corporate_sources.FINALIZATION_APPROVALS,
            )
            assert accepted is supplied and payload["actions"] == [
                value["action_terms"],
                value["split_terms"],
            ]
            assert len(supplied.finalizations) == 2
            assert (
                supplied.finalizations[0].payment_confirmed_at == fixture.dividend_for(frame).pay_at
            )
            assert supplied.finalizations[1].payment_confirmed_at is None
        assert accounts.utc_now is original[3] and evidence.utc_now is original[4]
        assert (
            session.rows[(fixture.SimulationAccount, value["benchmark_account_id"])].binding == old
        )
    assert (
        corporate_sources.PROVIDERS,
        corporate_sources.TRUSTED_REGISTRY,
        corporate_sources.FINALIZATION_APPROVALS,
        accounts.utc_now,
        evidence.utc_now,
    ) == original


@pytest.mark.parametrize("count", range(5))
def test_retained_allows_restart_only_with_exact_original_phase_prefix(monkeypatch, count):
    value = descriptor()
    session, frame, _, bundles = persisted(monkeypatch, value)
    for role in fixture.EXPECTED:
        facts = bundles[value[f"{role}_account_id"]][1]
        for phase in fixture.ACTION_PHASES[:count]:
            facts.append(
                SimpleNamespace(
                    operation="action",
                    payload={
                        "phase": phase,
                        "action_key": value["split_id" if phase == "split" else "action_id"],
                        "terms_hash": value[
                            "split_terms_hash" if phase == "split" else "action_terms_hash"
                        ],
                        "action": value["split_terms" if phase == "split" else "action_terms"],
                    },
                )
            )
    loaded = fixture.retained(session, value, ANCHOR + timedelta(seconds=2))
    assert loaded["dividend"] == fixture.dividend_for(frame)


@pytest.mark.parametrize(
    "change,code",
    [
        (
            lambda row, facts: row.binding["benchmark"]["plan"]["proof"]["inputs"]["bundle"][
                "actions"
            ].update(events=[]),
            "BENCHMARK_PROOF_INVALID",
        ),
        (
            lambda row, facts: row.binding["benchmark"]["plan"]["proof"]["evidence_hashes"].update(
                actions="f" * 64
            ),
            "BENCHMARK_PROOF_INVALID",
        ),
        (
            lambda row, facts: facts.append(
                SimpleNamespace(
                    operation="action",
                    payload={
                        "phase": "pay",
                        "action_key": "bad",
                        "terms_hash": "f" * 64,
                        "action": {},
                    },
                )
            ),
            "ACTION_MISMATCH",
        ),
        (lambda row, facts: row.binding.update(rules={}), None),
    ],
)
def test_retained_refuses_changed_frozen_source_or_action_history(monkeypatch, change, code):
    value = descriptor()
    session, _, _, bundles = persisted(monkeypatch, value)
    row = session.rows[(fixture.SimulationAccount, value["benchmark_account_id"])]
    change(row, bundles[row.id][1])
    with pytest.raises((RuntimeError, ValueError), match=code):
        fixture.retained(session, value, ANCHOR + timedelta(seconds=2))


def test_seal_after_commit_does_not_change_descriptor_or_original_receipt(monkeypatch):
    value = descriptor()
    session, _, _, _ = persisted(monkeypatch, value)
    monkeypatch.setattr(
        accounts,
        "_summary",
        lambda row, _account, _now: summary(
            value, row.role, value["prepared_accounts"][row.role]["revision"]
        ),
    )
    before = deepcopy(value)
    assert fixture.seal_after_commit(session, value, ANCHOR + timedelta(seconds=2)) is value
    assert value == before
    assert not any(isinstance(item, tuple) or item == "flush" for item in session.calls)


def test_seal_refuses_already_confirmed_or_actioned_preparation(monkeypatch):
    value = descriptor()
    session, _, _, bundles = persisted(monkeypatch, value)
    bundles[value["strategy_account_id"]][1].append(
        SimpleNamespace(operation="confirm", payload={})
    )
    monkeypatch.setattr(
        accounts,
        "_summary",
        lambda row, _account, _now: summary(
            value, row.role, value["prepared_accounts"][row.role]["revision"]
        ),
    )
    with pytest.raises(RuntimeError, match="PREPARATION_ALREADY_EXECUTED"):
        fixture.seal_after_commit(session, value, ANCHOR + timedelta(seconds=2))


@pytest.mark.parametrize(
    "role,quantity,budget", [("strategy", "300", "40000"), ("benchmark", "900", "100000")]
)
def test_pure_financial_replay_matches_independent_oracle_and_phase_retry_is_idempotent(
    role, quantity, budget
):
    value = descriptor()
    frame = fixture.scenario(ANCHOR, TOKEN)
    times = value["synthetic_times"]
    formal = fixture._stamp(times["formal"])
    submitted = fixture._stamp(times["submitted_at"])
    account = kernel.Account(
        value[f"{role}_account_id"], "CNY", Decimal("100000"), formal - timedelta(hours=3)
    )
    request = kernel.Request(
        value[f"{role}_order_id"],
        hashed(901),
        frame.identity.id,
        "buy",
        Decimal(quantity),
        Decimal(budget),
        formal + timedelta(minutes=1),
        formal + timedelta(minutes=1),
        submitted,
        Decimal("5000"),
        formal,
        formal + timedelta(minutes=1),
    )
    account = kernel.submit_order(account, request, frame.rules, frame.calendar)
    opening = kernel.OpenEvidence(
        "synthetic-opening",
        frame.identity.id,
        fixture._stamp(times["opens_at"]),
        fixture._stamp(times["execution_close"]),
        "tradable",
        Decimal("100"),
    )
    event = fixture.dividend_for(frame)
    receipt = replay.encode(
        {
            "id": hashed(910),
            "input_hash": hashed(911),
            "source_id": "synthetic-test-only",
            "available_at": ANCHOR,
            "recorded_at": ANCHOR,
            "finalized_at": event.available_at,
            "payment_confirmed_at": event.pay_at,
        }
    )
    payload = {
        "action_key": event.action_id,
        "phase": "record",
        "terms_hash": value["action_terms_hash"],
        "action": value["action_terms"],
        "receipt": receipt,
    }
    with pytest.raises(corporate_actions.ActionRejected, match="ACTION_EXECUTION_UNRESOLVED"):
        corporate_actions.apply(account, payload, ANCHOR)
    account = kernel.confirm_open(account, request.order_id, opening, ANCHOR)
    frozen = value["expected_orders"][role]
    order = account.orders[0]
    assert order.request.quantity == Decimal(frozen["quantity"])
    assert order.liquidity_cap == Decimal("500")
    assert order.status == frozen["status"]
    assert order.filled_quantity == Decimal(frozen["filled"])
    assert order.cancelled_quantity == Decimal(frozen["cancelled"])
    assert kernel.project(account).frozen == 0
    confirmed = fixture.CONFIRMED_EXPECTED[role]
    assert kernel.project(account).cash == Decimal(confirmed["cash"])
    assert kernel.project(account).fees == Decimal(confirmed["fees"])
    remainders = [item for item in account.events if item.kind == "remainder_cancelled"]
    assert len(remainders) == (1 if role == "benchmark" else 0)
    for remainder in remainders:
        assert all(
            getattr(remainder, field) == 0
            for field in ("cash", "frozen", "quantity", "cost", "commission", "tax")
        )
    for phase in ("record", "accrue", "pay"):
        payload = {**payload, "phase": phase}
        account = corporate_actions.apply(account, payload, ANCHOR)
        assert corporate_actions.apply(account, payload, ANCHOR) == account
    split = fixture.split_for(frame)
    split_payload = {
        "action_key": split.action_id,
        "phase": "split",
        "terms_hash": value["split_terms_hash"],
        "action": value["split_terms"],
        "receipt": {
            **receipt,
            "finalized_at": replay.encode(split.available_at),
            "payment_confirmed_at": None,
        },
    }
    account = corporate_actions.apply(account, split_payload, ANCHOR)
    assert corporate_actions.apply(account, split_payload, ANCHOR) == account
    projection = kernel.project(account)
    position = projection.position(frame.identity.id)
    assert {
        "cash": replay.encode(projection.cash),
        "fees": replay.encode(projection.fees),
        "quantity": replay.encode(position.quantity),
        "cost": replay.encode(position.cost),
    } == value["expected"][role]
    assert len(account.entitlements) == 1
    assert account.entitlements[0].quantity == Decimal(fixture.CONFIRMED_EXPECTED[role]["quantity"])
    assert [item.kind for item in account.events if item.kind.startswith("dividend")] == [
        "dividend_record",
        "dividend_receivable",
        "dividend_payment",
    ]


def test_module_has_no_resource_or_financial_execution_entry_point():
    source = inspect.getsource(fixture)
    tree = ast.parse(source)
    imported = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    }
    assert not imported & {"subprocess", "socket", "httpx", "psycopg", "laicai.worker"}
    called = {
        node.func.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
    }
    assert not called & {
        "confirm_order",
        "confirm_open",
        "apply",
        "refresh",
        "Popen",
        "create_engine",
        "prepare_submitted",
    }
    assert "CREATE DATABASE" not in source and "DROP DATABASE" not in source
    assert "historical_clock" not in inspect.getsource(fixture.provide_inputs)


def target_identity():
    token = "c" * 32
    return {
        "database": "laicai_test_restore_" + token,
        "oid": 12345,
        "owner": "laicai",
        "owner_oid": 10,
        "marker": "laicai-local-backup-restore:" + token,
        "system_identifier": "1234567890123456789",
    }


def target_session(session, target):
    """Only a SQL test boundary; it never opens or adopts a database."""
    session.database = session.connected = target["database"]
    session.transaction = ("on", "repeatable read")
    session.actual_target = tuple(
        target[field]
        for field in ("database", "oid", "owner", "owner_oid", "marker", "system_identifier")
    ) + (target["owner"],)
    prior_execute = getattr(session, "execute", None)

    def execute(statement):
        sql = str(statement)
        if "current_setting('transaction_read_only')" in sql:
            return SimpleNamespace(one=lambda: session.transaction)
        if "FROM pg_database" in sql:
            return SimpleNamespace(one=lambda: session.actual_target)
        if prior_execute is None:
            pytest.fail("unexpected offline SQL")
        return prior_execute(statement)

    session.execute = execute
    return session


def test_source_and_product_target_revalidate_same_original_chain_without_relabel(monkeypatch):
    value = descriptor()
    original = deepcopy(value)
    session, _, _, _ = persisted(monkeypatch, value)
    fixture.retained(session, value, ANCHOR + timedelta(seconds=3))
    target = target_identity()
    target_session(session, target)
    fixture.retained(session, value, ANCHOR + timedelta(seconds=3), target_identity=target)
    assert value == original and value["database"] != target["database"]
    with pytest.raises(RuntimeError, match="OWNED_TEST_DATABASE_REQUIRED"):
        fixture.retained(session, value, ANCHOR + timedelta(seconds=3))


@pytest.mark.parametrize(
    "change",
    [
        lambda v: v.update(extra="not admitted"),
        lambda v: v.pop("system_identifier"),
        lambda v: v.update(database=DATABASE),
        lambda v: v.update(oid=True),
        lambda v: v.update(owner_oid=0),
        lambda v: v.update(owner="other"),
        lambda v: v.update(marker="laicai-current-worker-restore-owner:" + "c" * 32),
        lambda v: v.update(system_identifier=123),
        lambda v: v.update(system_identifier="0"),
        lambda v: v.update(system_identifier=str(2**64)),
    ],
)
def test_target_invalid_envelope_rejects_before_any_statement(change):
    value, target, session = descriptor(), target_identity(), FakeSession()
    target_session(session, target)
    change(target)
    with pytest.raises(RuntimeError, match="RESTORE_TARGET_INVALID"):
        fixture._admit_database(session, value, target)
    assert not session.calls


@pytest.mark.parametrize("index", range(7))
def test_target_actual_identity_including_current_user_never_falls_back_to_source(index):
    value, target, session = descriptor(), target_identity(), FakeSession()
    target_session(session, target)
    actual = list(session.actual_target)
    actual[index] = actual[index] + 1 if type(actual[index]) is int else "different"
    session.actual_target = tuple(actual)
    with pytest.raises(RuntimeError, match="RESTORE_TARGET_MISMATCH"):
        fixture._admit_database(session, value, target)


@pytest.mark.parametrize("transaction", [("off", "repeatable read"), ("on", "read committed")])
def test_target_requires_its_own_repeatable_read_read_only_session(transaction):
    target, session = target_identity(), FakeSession()
    target_session(session, target)
    session.transaction = transaction
    with pytest.raises(RuntimeError, match="RESTORE_READ_ONLY_REQUIRED"):
        fixture._admit_database(session, descriptor(), target)


@pytest.mark.parametrize("change", ["head", "retired"])
def test_target_requires_current_0044_and_no_retired_runtime(change):
    target, session = target_identity(), FakeSession()
    target_session(session, target)
    if change == "head":
        session.revision = "0043_security_audit"
    else:
        session.retired = "runtime_database_identity"
    with pytest.raises(RuntimeError, match="RESTORE_CURRENT_SCHEMA_REQUIRED"):
        fixture._admit_database(session, descriptor(), target)


@pytest.mark.parametrize("role", ["strategy", "benchmark"])
def test_original_5000_volume_cap_and_partial_order_state_are_frozen(monkeypatch, role):
    value = descriptor()
    session, frame, _, bundles = persisted(monkeypatch, value)
    assert all(
        bar.volume == 5000 and bar.turnover == bar.close * 5000 for bar in frame.initial_batch.bars
    )
    raw = bundles[value[f"{role}_account_id"]][0].orders[0]
    wanted = fixture.EXPECTED_ORDERS[role]
    raw.status = wanted["status"]
    raw.filled_quantity = Decimal(wanted["filled"])
    raw.cancelled_quantity = Decimal(wanted["cancelled"])
    fixture.retained(session, value, ANCHOR + timedelta(seconds=3))
    raw.cancelled_quantity += 100
    with pytest.raises(RuntimeError, match="PERSISTED_PARTIAL_ORDER_MISMATCH"):
        fixture.retained(session, value, ANCHOR + timedelta(seconds=3))


def test_partial_contract_is_not_an_expanded_old_f_contract():
    import current_worker_split_chain_fixture as old
    import test_current_worker_split_chain_fixture as old_tests

    assert old.EXPECTED["benchmark"] == {
        "cash": "10720",
        "fees": "90",
        "quantity": "1800",
        "cost": "90090",
    }
    with pytest.raises(RuntimeError):
        old.validate_descriptor(descriptor())
    with pytest.raises(RuntimeError):
        fixture.validate_descriptor(old_tests.descriptor())
