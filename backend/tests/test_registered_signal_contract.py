"""Pure sealed decisions and frozen publication proofs; never starts a worker or DB."""

from contextlib import contextmanager
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from decimal import Decimal, Inexact, localcontext
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy.exc import OperationalError
from sqlalchemy.sql.elements import TextClause
from sqlalchemy.sql.selectable import Select
from test_registered_observation_contract import calculate, sealed_values

from laicai.execution import registered_signal_contract as contract
from laicai.market.models import CalendarSnapshot, DataSnapshot, Observation, StrategyVersion
from laicai.platform.models import ResearchAttempt, ResearchRun
from laicai.research.pipeline import digest
from laicai.research.strategies.observation_models import StrategyObservation
from laicai.research.strategies.registered_observation_jobs import RegisteredObservationRequest
from laicai.research.strategies.schemas import StrategyConfig


class ReadSession:
    def __init__(self, objects, bars):
        self.objects = objects
        self.members = list(enumerate(bars))
        self.database = self.connected = "laicai_test_registered_signal"
        self.gets = []
        self.autoflush_disabled = False

    @property
    @contextmanager
    def no_autoflush(self):
        previous = self.autoflush_disabled
        self.autoflush_disabled = True
        try:
            yield
        finally:
            self.autoflush_disabled = previous

    def get_bind(self):
        return SimpleNamespace(engine=SimpleNamespace(url=SimpleNamespace(database=self.database)))

    def scalar(self, statement):
        assert self.autoflush_disabled
        assert isinstance(statement, TextClause)
        assert str(statement) == "SELECT current_database()"
        return self.connected

    def get(self, model, key):
        assert self.autoflush_disabled
        self.gets.append((model, key))
        assert model in {
            StrategyObservation,
            StrategyVersion,
            DataSnapshot,
            Observation,
            CalendarSnapshot,
            ResearchRun,
            ResearchAttempt,
        }
        return self.objects.get((model, key))

    def execute(self, statement):
        assert self.autoflush_disabled
        assert isinstance(statement, Select)
        assert "snapshot_bars.position" in str(statement)
        assert "ORDER BY snapshot_bars.position" in str(statement)
        return self.members


def published_values(*, algorithm="dual-ma", decreasing=False):
    release, snapshot, source, calendar, bars = sealed_values(
        algorithm=algorithm, decreasing=decreasing
    )
    prepared = calculate((release, snapshot, source, calendar, bars))
    generated = prepared["generated_at"]
    recorded = generated + timedelta(seconds=1)
    run_id, token = str(uuid4()), str(uuid4())
    fact = StrategyObservation(
        id=digest({"run": run_id, "input": prepared["input_hash"]}),
        sequence=1,
        run_id=run_id,
        attempt=1,
        instance_revision=7,
        recorded_at=recorded,
        **prepared,
    )
    config = StrategyConfig.model_validate(release.config)
    close = datetime.fromisoformat(
        next(
            item["close_at"]
            for item in calendar.sessions
            if item["trading_date"] == snapshot.decision_date.isoformat()
        )
    )
    request = RegisteredObservationRequest(
        release_id=release.id,
        strategy_version_id=release.strategy_version_id,
        config_hash=release.config_hash,
        code_hash=release.code_hash,
        instance_revision=fact.instance_revision,
        instrument_id=snapshot.instrument_id,
        data_mode="fixture",
        snapshot_id=snapshot.id,
        source_observation_id=source.id,
        calendar_snapshot_id=calendar.id,
        calendar_id=calendar.evidence["calendar_id"],
        calendar_evidence_hash=calendar.evidence["evidence_hash"],
        source_id=bars[0].source_id,
        source_evidence_hash=bars[0].source_evidence["evidence_hash"],
        decision_date=snapshot.decision_date,
        session_close=close,
        window_start=close + timedelta(minutes=config.timing.delay_minutes),
        window_end=close + timedelta(minutes=config.timing.deadline_minutes),
        kind="formal",
        request_key="scheduled",
    )
    run = ResearchRun(
        id=run_id,
        idempotency_key=request.identity(),
        instrument_id=snapshot.instrument_id,
        source_id=bars[0].source_id,
        decision_date=fact.decision_date,
        kind="formal",
        data_mode="fixture",
        request=request.model_dump(mode="json"),
        window_start=request.window_start,
        window_end=request.window_end,
        created_at=source.observed_at,
        updated_at=recorded,
        status="succeeded",
        reason_code=None,
        attempt=1,
        attempt_token=token,
        snapshot_id=snapshot.id,
    )
    receipt = ResearchAttempt(
        run_id=run_id,
        number=1,
        token=token,
        queue_job_id=1,
        queued_at=source.observed_at + timedelta(microseconds=100),
        started_at=source.observed_at + timedelta(microseconds=200),
        finished_at=recorded,
        status="succeeded",
        reason_code=None,
    )
    version = StrategyVersion(
        id=release.strategy_version_id,
        code_hash=release.code_hash,
        parameters=config.parameters,
        output_type=config.output_type,
    )
    objects = {
        (StrategyObservation, fact.id): fact,
        (StrategyVersion, version.id): version,
        (DataSnapshot, snapshot.id): snapshot,
        (Observation, source.id): source,
        (CalendarSnapshot, calendar.id): calendar,
        (ResearchRun, run_id): run,
        (ResearchAttempt, (run_id, 1)): receipt,
    }
    return SimpleNamespace(
        session=ReadSession(objects, bars),
        release=release,
        fact=fact,
        snapshot=snapshot,
        source=source,
        calendar=calendar,
        bars=bars,
        run=run,
        receipt=receipt,
        version=version,
        created=release.published_at + timedelta(minutes=1),
        resumed=None,
        submitted=recorded + timedelta(seconds=1),
        close=close,
    )


def load(env, **overrides):
    args = {
        "release": env.release,
        "observation_id": env.fact.id,
        "account_created_at": env.created,
        "resumed_at": env.resumed,
        "submitted_at": env.submitted,
    }
    return contract.load_registered_signal(env.session, **{**args, **overrides})


def validate(env, proof, **overrides):
    args = {
        "release_id": env.release.id,
        "snapshot_id": env.snapshot.id,
        "source_observation_id": env.source.id,
        "decision_close_at": env.close,
        "submitted_at": env.submitted,
    }
    return contract.validate_frozen_registered_signal(proof, **{**args, **overrides})


def sealed(env):
    return load(env).provenance["registered_observation"]


@pytest.mark.parametrize(
    "algorithm,decreasing,direction",
    [
        ("dual-ma", False, "bullish"),
        ("dual-ma", True, "neutral"),
        ("price-momentum", False, "bullish"),
        ("price-momentum", True, "bearish"),
    ],
)
def test_exact_registered_fact_and_both_algorithms_are_rebuilt_without_writes(
    algorithm,
    decreasing,
    direction,
):
    env = published_values(algorithm=algorithm, decreasing=decreasing)
    result = load(env)
    assert result.fact is env.fact and result.snapshot is env.snapshot
    assert result.source is env.source and result.calendar is env.calendar
    assert result.bars == tuple(env.bars) and result.direction == direction
    assert result.target_weight + result.cash_weight == 1
    proof = result.provenance["registered_observation"]
    assert validate(env, proof) is None
    assert proof["publication"]["idempotency_key"] == env.run.idempotency_key
    assert proof["recorded_at"].endswith(".000000+00:00")
    assert proof["input_refs"] == env.fact.input_refs
    assert env.session.gets[0] == (StrategyObservation, env.fact.id)


def test_frozen_copy_survives_later_research_projection_and_orm_mutations():
    env = published_values()
    proof = sealed(env)
    original = deepcopy(proof)
    env.run.status = "blocked"
    env.run.request["instance_revision"] = 999
    env.receipt.status = "failed"
    env.fact.metrics.clear()
    env.fact.input_refs["sources"].clear()
    assert validate(env, proof) is None and proof == original


def test_consumption_does_not_read_the_current_research_instance():
    env = published_values()
    assert load(env).fact.instance_revision == 7
    assert all(model.__name__ != "StrategyInstance" for model, _ in env.session.gets)


@pytest.mark.parametrize(
    "missing",
    [
        StrategyObservation,
        StrategyVersion,
        DataSnapshot,
        Observation,
        CalendarSnapshot,
        ResearchRun,
        ResearchAttempt,
    ],
)
def test_missing_exact_fact_or_publication_and_sealed_evidence_never_falls_back(missing):
    env = published_values()
    env.session.objects = {
        key: row for key, row in env.session.objects.items() if key[0] is not missing
    }
    with pytest.raises(contract.SignalContractRejected):
        load(env)


def test_arbitrary_other_observation_id_cannot_select_latest_fact():
    env = published_values()
    with pytest.raises(
        contract.SignalContractRejected, match="REGISTERED_FORMAL_OBSERVATION_REQUIRED"
    ):
        load(env, observation_id="f" * 64)
    assert env.session.gets == [(StrategyObservation, "f" * 64)]


@pytest.mark.parametrize(
    "database,connected",
    [
        ("laicai", "laicai"),
        ("laicai_contest", "laicai_contest"),
        ("laicai_test_one", "laicai_test_two"),
        (None, "laicai_test_one"),
    ],
)
def test_database_identity_is_not_inferred_from_similar_names(database, connected):
    env = published_values()
    env.session.database, env.session.connected = database, connected
    with pytest.raises(contract.SignalContractRejected, match="FIXTURE_TEST_DATABASE_REQUIRED"):
        load(env)
    assert env.session.gets == []


@pytest.mark.parametrize(
    "target,key,value",
    [
        ("fact", "kind", "initialization"),
        ("fact", "status", "insufficient"),
        ("fact", "release_id", str(uuid4())),
        ("fact", "strategy_version_id", "other"),
        ("fact", "config_hash", "f" * 64),
        ("fact", "code_hash", "f" * 64),
        ("fact", "direction", "neutral"),
        ("fact", "target_weight", Decimal("0.8")),
        ("fact", "cash_weight", Decimal("0.2")),
        ("fact", "explanation", "changed"),
        ("fact", "metrics", []),
        ("fact", "limitations", []),
        ("fact", "input_hash", "f" * 64),
        ("fact", "contract_hash", "f" * 64),
        ("fact", "data_mode", "real"),
        ("fact", "instance_revision", True),
        ("fact", "attempt", True),
        ("release", "version", True),
        ("version", "parameters", {}),
        ("version", "code_hash", "f" * 64),
        ("version", "output_type", "other"),
        ("source", "kind", "initialization"),
        ("source", "id", "f" * 64),
        ("source", "input_hash", "f" * 64),
        ("run", "status", "running"),
        ("run", "reason_code", "FAILED"),
        ("run", "attempt", 2),
        ("run", "attempt_token", str(uuid4())),
        ("run", "idempotency_key", "f" * 64),
        ("run", "instrument_id", "TEST:OTHER"),
        ("run", "snapshot_id", "f" * 64),
        ("receipt", "status", "running"),
        ("receipt", "reason_code", "FAILED"),
        ("receipt", "queue_job_id", True),
        ("receipt", "number", True),
    ],
)
def test_frozen_result_release_and_successful_publication_are_not_self_approving(
    target, key, value
):
    env = published_values()
    setattr(getattr(env, target), key, value)
    with pytest.raises(contract.SignalContractRejected):
        load(env)


@pytest.mark.parametrize(
    "mutation", ["gap", "duplicate", "bool", "reversed", "count", "count_bool"]
)
def test_membership_requires_exact_contiguous_positions_unique_bars_and_strict_count(mutation):
    env = published_values()
    if mutation == "gap":
        env.session.members[0] = (1, env.bars[0])
    elif mutation == "duplicate":
        env.session.members[1] = (1, env.bars[0])
    elif mutation == "bool":
        env.session.members[0] = (False, env.bars[0])
    elif mutation == "reversed":
        env.session.members.reverse()
    else:
        env.snapshot.quality["sample_count"] = True if mutation == "count_bool" else 1
    with pytest.raises(
        contract.SignalContractRejected, match="REGISTERED_SNAPSHOT_MEMBERSHIP_MISMATCH"
    ):
        load(env)


@pytest.mark.parametrize(
    "field",
    [
        "generated_at",
        "recorded_at",
        "valid_until",
        "created_at",
        "updated_at",
        "queued_at",
        "started_at",
        "finished_at",
        "window_start",
        "window_end",
    ],
)
def test_naive_publication_times_cannot_be_consumed(field):
    env = published_values()
    target = (
        env.fact
        if hasattr(env.fact, field)
        else env.run
        if hasattr(env.run, field)
        else env.receipt
    )
    setattr(target, field, getattr(target, field).replace(tzinfo=None))
    with pytest.raises(contract.SignalContractRejected):
        load(env)


@pytest.mark.parametrize(
    "which", ["generated", "recorded", "expiry", "creation", "resume", "close_resume"]
)
def test_future_expired_and_before_account_or_resume_facts_are_blocked(which):
    env = published_values()
    args = {}
    if which == "generated":
        args["submitted_at"] = env.fact.generated_at - timedelta(microseconds=1)
    elif which == "recorded":
        args["submitted_at"] = env.fact.recorded_at - timedelta(microseconds=1)
    elif which == "expiry":
        args["submitted_at"] = env.fact.valid_until
    elif which == "creation":
        args["account_created_at"] = env.fact.generated_at
    elif which == "resume":
        args["resumed_at"] = env.fact.recorded_at
    else:
        args["resumed_at"] = env.close
    with pytest.raises(contract.SignalContractRejected):
        load(env, **args)


def test_fresh_fact_after_an_earlier_account_resume_is_consumable():
    env = published_values()
    env.resumed = env.created + timedelta(minutes=1)
    assert load(env).fact.id == env.fact.id


@pytest.mark.parametrize(
    "path",
    [
        (),
        ("publication",),
        ("publication", "receipt"),
        ("publication", "request"),
        ("input_refs",),
        ("input_refs", "sources", 0),
        ("metrics", 0),
    ],
)
@pytest.mark.parametrize("mutation", ["extra", "missing"])
def test_frozen_replay_nested_contracts_use_exact_allowlists(path, mutation):
    env = published_values()
    proof = sealed(env)
    node = proof
    for key in path:
        node = node[key]
    if mutation == "extra":
        node["unapproved"] = "value"
    else:
        node.pop(next(iter(node)))
    proof["result_hash"] = digest(
        {key: value for key, value in proof.items() if key != "result_hash"}
    )
    with pytest.raises(contract.SignalContractRejected, match="FROZEN_REGISTERED_SIGNAL_INVALID"):
        validate(env, proof)


@pytest.mark.parametrize(
    "field,value",
    [
        ("id", "f" * 64),
        ("input_hash", "f" * 64),
        ("result_hash", "f" * 64),
        ("contract_hash", "f" * 64),
        ("generated_at", "2026-09-18T08:00:00Z"),
        ("target_weight", "NaN"),
        ("target_weight", True),
        ("target_weight", ".9"),
        ("target_weight", "0.90000000001"),
        ("cash_weight", "0.2"),
        ("direction", "bearish"),
        ("instance_revision", True),
        ("attempt", True),
        ("decision_date", "2026-02-30"),
        ("data_mode", "real"),
        ("kind", "initialization"),
    ],
)
def test_recomputed_outer_hash_does_not_authorize_bad_frozen_semantics(field, value):
    env = published_values()
    proof = sealed(env)
    proof[field] = value
    if field != "result_hash":
        proof["result_hash"] = digest(
            {key: item for key, item in proof.items() if key != "result_hash"}
        )
    with pytest.raises(contract.SignalContractRejected, match="FROZEN_REGISTERED_SIGNAL_INVALID"):
        validate(env, proof)


@pytest.mark.parametrize(
    "argument,value",
    [
        ("release_id", str(uuid4())),
        ("snapshot_id", "f" * 64),
        ("source_observation_id", "f" * 64),
        ("decision_close_at", datetime(2026, 1, 1, tzinfo=UTC)),
        ("submitted_at", datetime(2026, 1, 1, tzinfo=UTC)),
    ],
)
def test_frozen_proof_is_bound_to_the_actual_trade_context(argument, value):
    env = published_values()
    proof = sealed(env)
    with pytest.raises(contract.SignalContractRejected, match="FROZEN_REGISTERED_SIGNAL_INVALID"):
        validate(env, proof, **{argument: value})


def test_outer_hash_detects_frozen_receipt_mutation():
    env = published_values()
    proof = sealed(env)
    proof["publication"]["receipt"]["queue_job_id"] += 1
    with pytest.raises(contract.SignalContractRejected, match="FROZEN_REGISTERED_SIGNAL_INVALID"):
        validate(env, proof)


def test_ambient_decimal_precision_and_traps_do_not_change_registered_consumption():
    env = published_values(algorithm="price-momentum")
    ordinary = sealed(env)
    with localcontext() as context:
        context.prec = 3
        context.traps[Inexact] = True
        other = sealed(env)
        assert validate(env, other) is None
    assert ordinary == other


@pytest.mark.parametrize("delta", [timedelta(), timedelta(microseconds=1)])
def test_account_opened_at_or_after_decision_close_cannot_consume_that_decision(delta):
    env = published_values()
    with pytest.raises(contract.SignalContractRejected):
        load(env, account_created_at=env.close + delta)
    proof = sealed(env)
    proof["account_created_at"] = contract._stamp(env.close + delta)
    proof["result_hash"] = digest(
        {key: value for key, value in proof.items() if key != "result_hash"}
    )
    with pytest.raises(contract.SignalContractRejected, match="FROZEN_REGISTERED_SIGNAL_INVALID"):
        validate(env, proof)


def test_consumption_at_formal_end_is_rejected_but_one_microsecond_before_is_valid():
    env = published_values()
    before = env.run.window_end - timedelta(microseconds=1)
    proof = load(env, submitted_at=before).provenance["registered_observation"]
    assert validate(env, proof, submitted_at=before) is None
    with pytest.raises(contract.SignalContractRejected):
        load(env, submitted_at=env.run.window_end)
    with pytest.raises(contract.SignalContractRejected, match="FROZEN_REGISTERED_SIGNAL_INVALID"):
        validate(env, proof, submitted_at=env.run.window_end)


@pytest.mark.parametrize("method", ["scalar", "get", "execute"])
def test_database_operational_failures_propagate_instead_of_becoming_business_deferrals(
    monkeypatch, method
):
    env = published_values()
    error = OperationalError("SELECT redacted", None, RuntimeError("database unavailable"))

    def fail(*args, **kwargs):
        raise error

    monkeypatch.setattr(env.session, method, fail)
    with pytest.raises(OperationalError) as raised:
        load(env)
    assert raised.value is error


def test_unexpected_runtime_fault_is_not_masked_as_invalid_evidence(monkeypatch):
    env = published_values()

    def fail(*args, **kwargs):
        raise RuntimeError("unexpected implementation fault")

    monkeypatch.setattr(contract.observation_contract, "prepare_observation", fail)
    with pytest.raises(RuntimeError, match="unexpected implementation fault"):
        load(env)
