"""Offline exact-input, original publication and projection regressions."""

from contextlib import nullcontext
from copy import deepcopy
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from test_snapshot_pipeline import make_batch

from laicai.market import source_policy
from laicai.market.models import (
    CalendarSnapshot,
    DataSnapshot,
    Instrument,
    Observation,
    StrategyVersion,
)
from laicai.platform.models import ResearchAttempt, ResearchRun
from laicai.research.pipeline import (
    STRATEGY_CODE_HASH,
    STRATEGY_ID,
    digest,
    prepare_batch,
    utc_string,
)
from laicai.research.predictions import input_preview as preview
from laicai.research.predictions import input_preview_proof as proof
from laicai.research.strategies import observation_contract, registry
from laicai.research.strategies.models import StrategyInstance, StrategyRelease
from laicai.research.strategies.observation_models import StrategyObservation
from laicai.research.strategies.registered_observation_jobs import (
    RegisteredObservationRequest,
    _latest_window,
)
from laicai.research.strategies.schemas import StrategyConfig
from laicai.research.strategies.service import templates


def inputs(*, target=True, kind="formal", insufficient=False, horizon=1):
    batch = make_batch("TEST:INPUT_PREVIEW")
    prepared = prepare_batch(batch)
    config = StrategyConfig.model_validate(
        {
            **templates()[0]["default_config"],
            "instrument_ids": [batch.instrument_id],
            "parameters": {"fast_period": 5, "slow_period": 40 if insufficient else 20},
            "minimum_history": 40 if insufficient else 20,
            "prediction_target": {
                "horizon_sessions": horizon,
                "up_threshold": "0.01",
                "down_threshold": "-0.01",
            }
            if target
            else None,
        }
    )
    release = SimpleNamespace(
        id=str(uuid4()),
        strategy_version_id="strategy:input-preview:v1",
        version=1,
        config=config.model_dump(mode="json"),
        config_hash=digest(config.model_dump(mode="json")),
        code_hash=registry.CODE_HASH,
        published_at=batch.cutoff - timedelta(minutes=1),
    )
    bars = tuple(
        SimpleNamespace(
            **bar.model_dump(),
            id=digest({"instrument": batch.instrument_id, "bar": content}),
            content_hash=content,
            instrument_id=batch.instrument_id,
            data_mode="fixture",
            source_id=batch.source.source_id,
            source_evidence=batch.source.model_dump(mode="json"),
            normalization_version=batch.source.normalization_version,
            volume_unit="share",
            currency="CNY",
            price_basis="unadjusted",
        )
        for bar, content in zip(batch.bars, prepared.bar_hashes, strict=True)
    )
    calendar = SimpleNamespace(
        id=prepared.calendar_hash,
        data_mode="fixture",
        venue="TEST",
        timezone=batch.calendar.timezone,
        covered_start=batch.calendar.covered_start,
        covered_end=batch.calendar.covered_end,
        as_of=batch.calendar.as_of,
        verified=True,
        evidence=batch.calendar.model_dump(mode="json", exclude={"sessions"}),
        sessions=[s.model_dump(mode="json") for s in batch.calendar.sessions],
    )
    input_hash = digest(
        {
            "bars": [b.id for b in bars],
            "calendar": calendar.id,
            "strategy": STRATEGY_ID,
            "strategy_code": STRATEGY_CODE_HASH,
            "decision_date": batch.decision_date.isoformat(),
        }
    )
    snapshot = SimpleNamespace(
        id=digest({"input_hash": input_hash, "cutoff": utc_string(batch.cutoff)}),
        instrument_id=batch.instrument_id,
        data_mode="fixture",
        decision_date=batch.decision_date,
        cutoff=batch.cutoff,
        calendar_id=calendar.id,
        input_hash=input_hash,
        quality={"status": "valid", "sample_count": len(bars), "price_basis": "unadjusted"},
    )
    source = SimpleNamespace(
        id=digest({"input_hash": input_hash, "instrument": batch.instrument_id, "kind": kind}),
        kind=kind,
        instrument_id=batch.instrument_id,
        strategy_version_id=STRATEGY_ID,
        snapshot_id=snapshot.id,
        decision_date=snapshot.decision_date,
        input_hash=input_hash,
        status=prepared.result.status,
        observed_at=batch.cutoff + timedelta(seconds=1),
    )
    generated = (
        batch.cutoff + timedelta(seconds=2)
        if kind == "formal"
        else batch.cutoff + timedelta(hours=6)
    )
    result = observation_contract.prepare_observation(
        release, snapshot, source, calendar, bars, kind=kind, generated_at=generated
    ).values()
    run_id, token = str(uuid4()), str(uuid4())
    fact = SimpleNamespace(
        **result,
        id=digest({"run": run_id, "input": result["input_hash"]}),
        sequence=4,
        run_id=run_id,
        attempt=1,
        instance_revision=2,
        recorded_at=generated + timedelta(microseconds=1),
    )
    request = RegisteredObservationRequest(
        release_id=release.id,
        strategy_version_id=release.strategy_version_id,
        config_hash=release.config_hash,
        code_hash=release.code_hash,
        instance_revision=2,
        instrument_id=batch.instrument_id,
        data_mode="fixture",
        snapshot_id=snapshot.id,
        source_observation_id=source.id,
        calendar_snapshot_id=calendar.id,
        calendar_id=batch.calendar.calendar_id,
        calendar_evidence_hash=batch.calendar.evidence_hash,
        source_id=batch.source.source_id,
        source_evidence_hash=batch.source.evidence_hash,
        request_key="scheduled" if kind == "formal" else "latest-initialization",
        **_latest_window(config, batch.calendar, generated),
    )
    run = SimpleNamespace(
        id=run_id,
        request=request.model_dump(mode="json"),
        idempotency_key=request.identity(),
        instrument_id=batch.instrument_id,
        source_id=batch.source.source_id,
        decision_date=batch.decision_date,
        kind=kind,
        data_mode="fixture",
        created_at=generated,
        updated_at=fact.recorded_at,
        window_start=request.window_start,
        window_end=request.window_end,
        next_attempt_at=None,
        lease_until=None,
        status="succeeded",
        reason_code=fact.reason_code,
        attempt=1,
        attempt_token=token,
        observation_id=None,
        snapshot_id=snapshot.id,
    )
    attempt = SimpleNamespace(
        run_id=run_id,
        number=1,
        token=token,
        queue_job_id=8,
        queued_at=generated,
        started_at=generated,
        finished_at=fact.recorded_at,
        status="succeeded",
        reason_code=fact.reason_code,
    )
    identity = SimpleNamespace(
        id=batch.instrument_id,
        currency="CNY",
        venue="TEST",
        timezone=batch.calendar.timezone,
        verification_status="fixture",
        capabilities={"research": {"status": "available"}},
    )
    instance = SimpleNamespace(
        release_id=release.id, revision=2, desired_state="running", updated_at=generated
    )
    return preview.Inputs(
        release,
        config,
        identity,
        instance,
        fact,
        snapshot,
        source,
        calendar,
        tuple(enumerate(bars)),
        run,
        attempt,
    )


def checked(data):
    return data.fact.recorded_at + timedelta(seconds=1)


def check_map(body):
    return {entry["category"]: entry for entry in body["checks"]}


def verify_proof(data):
    return proof.validate(
        data.fact,
        data.release,
        data.snapshot,
        data.source,
        data.calendar,
        tuple(b for _, b in data.members),
        data.run,
        data.attempt,
        checked_at=checked(data),
    )


def test_normal_fixture_seals_and_original_publication_replay_but_never_authorize():
    data = inputs()
    before = deepcopy(data)
    assert verify_proof(data)
    body = preview.project(data, checked_at=checked(data))
    assert body["status"] == "not_checked" and body["reason_code"] == "ISSUANCE_TRANSACTION_NOT_RUN"
    assert tuple(item["category"] for item in body["checks"]) == preview.CATEGORIES
    assert check_map(body)["prediction_use"] == {
        "category": "prediction_use",
        "status": "not_checked",
        "reason_code": "FIXTURE_PREVIEW_ONLY",
    }
    assert all(
        c["status"] == "verified" for c in body["checks"] if c["category"] != "prediction_use"
    )
    assert body["market"]["sample_count"] == 30 and body["market"]["received_at"] == utc_string(
        data.snapshot.cutoff
    )
    assert body["target"]["status"] == "resolved"
    assert datetime.fromisoformat(body["expires_at"]) - datetime.fromisoformat(
        body["checked_at"]
    ) == timedelta(seconds=60)
    assert data == before


@pytest.mark.parametrize(
    "kind,insufficient,reason",
    [
        ("initialization", False, "FORMAL_OBSERVATION_REQUIRED"),
        ("formal", True, "OBSERVATION_INSUFFICIENT"),
    ],
)
def test_nonformal_and_insufficient_keep_authentic_proofs_without_old_formal_fallback(
    kind, insufficient, reason
):
    data = inputs(kind=kind, insufficient=insufficient)
    assert verify_proof(data)
    body = preview.project(data, checked_at=checked(data))
    assert check_map(body)["registered_observation"]["reason_code"] == reason
    assert body["market"]["record_status"] == "verified"
    assert body["observation"]["kind"] == kind


def test_no_target_still_checks_actual_facts_and_clears_all_target_fields():
    body = preview.project(inputs(target=False), checked_at=checked(inputs()))
    assert check_map(body)["target"]["reason_code"] == "PREDICTION_TARGET_REQUIRED"
    assert body["market"]["sample_count"] == 30
    assert body["target"] == {
        "status": "unavailable",
        "horizon_sessions": None,
        "start_date": None,
        "end_date": None,
        "start_close_at": None,
        "end_close_at": None,
    }


def test_target_short_calendar_never_guesses_sessions():
    data = inputs(horizon=2)
    body = preview.project(data, checked_at=checked(data))
    assert body["target"]["horizon_sessions"] == 2 and body["target"]["end_date"] is None
    assert check_map(body)["calendar_target"]["reason_code"] == "FUTURE_CALENDAR_INCOMPLETE"


@pytest.mark.parametrize(
    "delta,reason",
    [(timedelta(hours=6), "OUTSIDE_FORMAL_WINDOW"), (timedelta(days=1), "OBSERVATION_EXPIRED")],
)
def test_current_window_and_expiry_do_not_rewrite_original_authentic_fact(delta, reason):
    data = inputs()
    body = preview.project(data, checked_at=checked(data) + delta)
    assert check_map(body)["formal_window"]["reason_code"] == reason
    assert body["market"]["record_status"] == "verified"
    assert body["observation"]["generated_at"] == utc_string(data.fact.generated_at)
    assert datetime.fromisoformat(body["expires_at"]) > datetime.fromisoformat(body["checked_at"])


def test_changed_revision_and_paused_intent_are_independent_checks():
    data = inputs()
    data.instance.revision = 3
    data.instance.desired_state = "paused"
    body = preview.project(data, checked_at=checked(data))
    assert check_map(body)["registered_observation"]["reason_code"] == "INSTANCE_REVISION_MISMATCH"
    assert check_map(body)["strategy_intent"]["reason_code"] == "STRATEGY_NOT_RUNNING"


@pytest.mark.parametrize(
    "mutation", ["position", "member", "missing", "source", "published", "snapshot", "calendar"]
)
def test_bad_new_seals_do_not_return_old_success_or_raw_data(mutation):
    data = inputs()
    if mutation == "position":
        data = preview.Inputs(*[getattr(data, f) for f in data.__dataclass_fields__])
        object.__setattr__(data, "members", ((8, data.members[0][1]), *data.members[1:]))
    elif mutation == "member":
        data.members[0][1].id = "f" * 64
    elif mutation == "missing":
        object.__setattr__(data, "members", data.members[1:])
    elif mutation == "source":
        data.members[0][1].source_id = "new-unreviewed-source"
    elif mutation == "published":
        data.source.observed_at = data.fact.generated_at + timedelta(seconds=1)
    elif mutation == "snapshot":
        data.snapshot.input_hash = "f" * 64
    else:
        data.calendar.sessions.reverse()
    body = preview.project(data, checked_at=checked(data))
    assert body["status"] == "blocked" and body["market"]["record_status"] == "invalid"
    assert all(v is None for k, v in body["market"].items() if k != "record_status")


def test_future_calendar_is_never_projected_as_verified_or_used_for_target(monkeypatch):
    data = inputs()
    future = data.snapshot.cutoff + timedelta(days=1)
    data.calendar.as_of = future
    data.calendar.evidence["as_of"] = future.isoformat()
    data.snapshot.cutoff = future + timedelta(seconds=1)
    monkeypatch.setattr(
        preview.input_contract,
        "validate_calendar_seal",
        lambda *_a, **_k: SimpleNamespace(as_of=future),
    )
    body = preview.project(data, checked_at=checked(data))
    assert body["calendar"]["record_status"] == "invalid"
    assert all(v is None for k, v in body["calendar"].items() if k != "record_status")
    assert body["target"]["status"] == "unavailable"


@pytest.mark.parametrize(
    "target,field,value",
    [
        ("fact", "id", "f" * 64),
        ("fact", "input_hash", "f" * 64),
        ("fact", "direction", "neutral"),
        ("fact", "metrics", []),
        ("fact", "explanation", "forged"),
        ("fact", "attempt", True),
        ("fact", "instance_revision", True),
        ("run", "attempt", True),
        ("attempt", "number", True),
        ("run", "idempotency_key", "f" * 64),
        ("run", "snapshot_id", "f" * 64),
        ("run", "status", "failed"),
        ("run", "reason_code", "unexpected"),
        ("run", "attempt_token", str(uuid4())),
        ("run", "lease_until", datetime(2026, 9, 1, tzinfo=UTC)),
        ("run", "next_attempt_at", datetime(2026, 9, 1, tzinfo=UTC)),
        ("attempt", "queue_job_id", True),
        ("attempt", "queue_job_id", 0),
        ("attempt", "status", "running"),
        ("attempt", "finished_at", datetime(2026, 9, 1, tzinfo=UTC)),
        ("run", "request", {"unexpected": "private"}),
    ],
)
def test_complete_original_run_receipt_and_replayed_result_reject_individual_tampering(
    target, field, value
):
    data = inputs()
    setattr(getattr(data, target), field, value)
    with pytest.raises(proof.ProofRejected):
        verify_proof(data)
    body = preview.project(data, checked_at=checked(data))
    assert check_map(body)["registered_observation"]["reason_code"] == "REGISTERED_PROOF_INVALID"


@pytest.mark.parametrize(
    "field",
    [
        "source_evidence_hash",
        "source_id",
        "window_start",
        "instance_revision",
        "calendar_snapshot_id",
    ],
)
def test_request_is_closed_exactly_bound_and_not_accepted_by_only_identity_hash(field):
    data = inputs()
    request = deepcopy(data.run.request)
    request[field] = (
        9
        if field == "instance_revision"
        else ("2026-08-30T07:00:01Z" if field == "window_start" else "f" * 64)
    )
    data.run.request = request
    parsed = RegisteredObservationRequest.model_validate(request)
    data.run.idempotency_key = parsed.identity()
    with pytest.raises(proof.ProofRejected):
        verify_proof(data)


def test_real_usage_requires_every_exact_source_pair_not_nonempty_registry(monkeypatch):
    from laicai.market import baostock_prediction_review as review

    data = inputs()
    data.fact.data_mode = "real"
    data.identity.id = review.INSTRUMENT_ID
    calendar = SimpleNamespace(covered_start=date(2026, 1, 1), covered_end=date(2026, 12, 31))
    checked = datetime.fromisoformat(review.REVIEWED_AT) + timedelta(seconds=1)
    bars = [
        SimpleNamespace(
            source_id=source,
            source_evidence={"evidence_hash": evidence},
            instrument_id=review.INSTRUMENT_ID,
            data_mode="real",
            trading_date=date(2026, 8, 30),
        )
        for source, evidence in (("reviewed", "a" * 64), ("other", "b" * 64))
    ]
    for allowed in (
        {},
        {"wrong": "a" * 64},
        {"reviewed": "a" * 64},
        {"reviewed": "wrong", "other": "b" * 64},
    ):
        monkeypatch.setattr(source_policy, "REAL_PREDICTION_APPROVALS", allowed)
        assert (
            preview._usage(data, bars, calendar=calendar, checked_at=checked)["reason_code"]
            == "REAL_PREDICTION_NOT_APPROVED"
        )
    monkeypatch.setattr(
        source_policy, "REAL_PREDICTION_APPROVALS", {"reviewed": "a" * 64, "other": "b" * 64}
    )
    # General map entries are not a new independent review for arbitrary sources.
    assert (
        preview._usage(data, bars, calendar=calendar, checked_at=checked)["reason_code"]
        == "REAL_PREDICTION_NOT_APPROVED"
    )
    bars[0].source_id = review.SOURCE_ID
    bars[0].source_evidence = {"evidence_hash": review.SOURCE_EVIDENCE_HASH}
    monkeypatch.setattr(
        source_policy, "REAL_PREDICTION_APPROVALS", {review.SOURCE_ID: review.SOURCE_EVIDENCE_HASH}
    )
    assert (
        preview._usage(data, bars[:1], calendar=calendar, checked_at=checked)["status"]
        == "verified"
    )


class MemorySession:
    def __init__(self, data, database="laicai_test_preview"):
        self.data, self.database, self.head, self.calls = data, database, data.fact.id, []
        version = SimpleNamespace(
            id=data.release.strategy_version_id,
            parameters=data.config.model_dump(mode="json")["parameters"],
            code_hash=data.release.code_hash,
            output_type=data.config.output_type,
        )
        self.rows = {
            (StrategyRelease, data.release.id): data.release,
            (StrategyObservation, data.fact.id): data.fact,
            (Instrument, data.identity.id): data.identity,
            (StrategyVersion, data.release.strategy_version_id): version,
            (StrategyInstance, data.release.id): data.instance,
            (DataSnapshot, data.snapshot.id): data.snapshot,
            (Observation, data.source.id): data.source,
            (CalendarSnapshot, data.calendar.id): data.calendar,
            (ResearchRun, data.run.id): data.run,
            (ResearchAttempt, (data.run.id, data.fact.attempt)): data.attempt,
        }
        self.no_autoflush = nullcontext()

    def get(self, kind, identifier):
        self.calls.append(("get", kind, identifier))
        return self.rows.get((kind, identifier))

    def scalar(self, statement):
        self.calls.append(str(statement))
        return self.database if str(statement) == "SELECT current_database()" else self.head

    def execute(self, statement):
        self.calls.append(str(statement))
        return None if str(statement).startswith("SET TRANSACTION") else self.data.members

    def get_bind(self):
        return SimpleNamespace(engine=SimpleNamespace(url=SimpleNamespace(database=self.database)))


def test_loader_selects_exact_head_without_filtering_future_init_bad_status_or_revision():
    data = inputs()
    session = MemorySession(data)
    loaded = preview.load(session, data.release.id, data.fact.id, checked_at=checked(data))
    assert loaded.fact is data.fact
    query = next(q for q in session.calls if isinstance(q, str) and "ORDER BY" in q)
    where = query.split("WHERE")[1].split("ORDER BY")[0]
    assert "release_id" in where and all(
        word not in where for word in ("kind", "status", "instance_revision", "recorded_at")
    )
    assert "decision_date DESC" in query and "sequence DESC" in query
    assert all("FOR UPDATE" not in str(q) and "FOR SHARE" not in str(q) for q in session.calls)


@pytest.mark.parametrize(
    "mode", ["head_changed", "unknown", "cross_release", "daily", "version", "future"]
)
def test_loader_refuses_wrong_subject_or_future_head_before_borrowing_old_input(mode):
    data = inputs()
    session = MemorySession(data)
    status = 503
    if mode == "head_changed":
        session.head, status = "f" * 64, 409
    elif mode == "unknown":
        session.rows.pop((StrategyObservation, data.fact.id))
        status = 404
    elif mode == "cross_release":
        data.fact.release_id = str(uuid4())
        status = 404
    elif mode == "daily":
        session.database = "laicai_local_20261020"
        status = 403
    elif mode == "version":
        session.rows[(StrategyVersion, data.release.strategy_version_id)].parameters = {}
    else:
        data.fact.recorded_at += timedelta(days=1)
    with pytest.raises(preview.PreviewRejected) as caught:
        preview.load(
            session,
            data.release.id,
            data.fact.id,
            checked_at=checked(data) - (timedelta(days=1) if mode == "future" else timedelta(0)),
        )
    assert caught.value.status == status


@pytest.mark.parametrize("mutation", ["release", "revision", "future", "naive"])
def test_loader_does_not_verify_current_intent_from_an_invalid_or_future_instance(mutation):
    data = inputs()
    if mutation == "release":
        data.instance.release_id = str(uuid4())
    elif mutation == "revision":
        data.instance.revision = True
    elif mutation == "future":
        data.instance.updated_at = checked(data) + timedelta(seconds=1)
    else:
        data.instance.updated_at = data.instance.updated_at.replace(tzinfo=None)
    with pytest.raises(preview.PreviewRejected) as caught:
        preview.load(MemorySession(data), data.release.id, data.fact.id, checked_at=checked(data))
    assert caught.value.status == 503
    assert caught.value.code == "INPUT_PREVIEW_STORAGE_INVALID"


def test_dto_is_a_closed_projection_with_no_sample_output_or_original_private_receipts():
    data = inputs()
    body = preview.project(data, checked_at=checked(data))
    assert set(body) == {
        "contract",
        "release_id",
        "strategy_observation_id",
        "instrument_id",
        "config_hash",
        "code_hash",
        "data_mode",
        "checked_at",
        "expires_at",
        "status",
        "reason_code",
        "snapshot_id",
        "source_observation_id",
        "calendar_snapshot_id",
        "instance_revision",
        "observation_instance_revision",
        "input_context_hash",
        "observation",
        "market",
        "calendar",
        "target",
        "checks",
        "limitations",
    }
    assert set(body["observation"]) == {
        "kind",
        "status",
        "decision_date",
        "generated_at",
        "recorded_at",
        "valid_until",
    }
    assert len(body["input_context_hash"]) == 64
    for entry in body["checks"]:
        assert set(entry) == {"category", "status", "reason_code"}
        assert (
            entry["reason_code"] is None
            if entry["status"] == "verified"
            else entry["reason_code"] in preview.REASONS[entry["category"]]
        )
    assert data.run.attempt_token not in str(body)
    assert data.run.request not in list(body.values())
