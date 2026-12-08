"""Explicit quote-only capability gates; no database or market network access."""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sqlalchemy.orm import Session
from test_registered_observation_contract import sealed_values
from test_registered_observation_jobs import request_for
from test_strategy_observation_views import (
    fact,
    page_session,
    runtime_session,
    scanner_metadata,
)
from test_strategy_observation_views import (
    release as release,
)

from laicai.market.models import Instrument, StrategyVersion
from laicai.platform.models import PlatformMetadata, ResearchAttempt, ResearchRun
from laicai.research.strategies import observation_views, service
from laicai.research.strategies import registered_observation_jobs as jobs
from laicai.research.strategies.models import StrategyDraft, StrategyInstance, StrategyRelease
from laicai.research.strategies.observation_contract import prepare_observation
from laicai.research.strategies.schemas import InstanceCommand, RevisionCommand, StrategyConfig

DISABLED = {"research": {"status": "disabled"}}


@pytest.mark.parametrize(
    "capabilities,allowed",
    [({}, True), ({"research": {"status": "not_connected"}}, True), (DISABLED, False)],
)
def test_validation_only_blocks_an_explicitly_disabled_research_capability(capabilities, allowed):
    session = MagicMock(spec=Session)
    session.get.return_value = SimpleNamespace(asset_type="etf", capabilities=capabilities)
    config = StrategyConfig.model_validate(service.templates()[0]["default_config"])
    result = service.validation_result(session, config)
    assert result["passed"] is allowed
    assert [error["code"] for error in result["errors"]] == (
        [] if allowed else ["RESEARCH_DISABLED"]
    )
    assert session.get.call_args.kwargs == {
        "populate_existing": True,
        "with_for_update": {"read": True},
    }


def test_publication_revalidates_capability_instead_of_trusting_saved_validation(monkeypatch):
    release, *_ = sealed_values()
    draft = StrategyDraft(
        id=release.draft_id,
        revision=1,
        status="validated",
        config=release.config,
        validation={"passed": True, "checked_revision": 1, "code_hash": release.code_hash},
    )
    session = MagicMock(spec=Session)
    session.get.return_value = SimpleNamespace(asset_type="etf", capabilities=DISABLED)
    # validation_result also reads the TEST database identity after these two queries.
    session.scalar.side_effect = [draft, None, "laicai_test_gate"]
    monkeypatch.setattr(service, "command", lambda _s, _k, _o, _t, _r, action: action())
    with pytest.raises(service.StrategyConflict, match="DRAFT_INVALID"):
        service.publish_draft(
            session,
            draft.id,
            RevisionCommand(expected_revision=1, idempotency_key="disabled-publish"),
        )
    session.add.assert_not_called()


def test_disabled_start_rejects_before_an_idempotent_receipt_can_be_replayed(monkeypatch):
    release, *_ = sealed_values()
    session = MagicMock(spec=Session)
    session.get.side_effect = lambda model, _id, **_kwargs: (
        release if model is StrategyRelease else SimpleNamespace(capabilities=DISABLED)
    )
    command = MagicMock()
    monkeypatch.setattr(service, "command", command)
    with pytest.raises(service.StrategyConflict, match="RESEARCH_DISABLED") as rejected:
        service.change_instance(
            session,
            release.id,
            InstanceCommand(
                expected_revision=1, desired_state="running", idempotency_key="disabled-start"
            ),
        )
    assert rejected.value.status == 403
    command.assert_not_called()


@pytest.mark.parametrize("state", ["paused", "stopped"])
def test_disabled_instrument_does_not_prevent_pause_or_stop(monkeypatch, state):
    release, *_ = sealed_values()
    instance = StrategyInstance(
        release_id=release.id, revision=1, desired_state="running", updated_at=release.published_at
    )
    session = MagicMock(spec=Session)
    session.scalar.return_value = instance
    session.get.side_effect = lambda model, _id, **_kwargs: {
        StrategyRelease: release,
        StrategyInstance: instance,
    }[model]
    monkeypatch.setattr(service, "command", lambda _s, _k, _o, _t, _r, action: action())
    result = service.change_instance(
        session,
        release.id,
        InstanceCommand(expected_revision=1, desired_state=state, idempotency_key="disabled-stop"),
    )
    assert result["desired_state"] == result["actual_state"] == state


def test_job_gate_refreshes_cached_instrument_and_locks_against_concurrent_disable():
    session = MagicMock(spec=Session)
    session.get.side_effect = lambda _model, _id, **kwargs: SimpleNamespace(
        capabilities=DISABLED if kwargs.get("populate_existing") else {}
    )
    with pytest.raises(jobs.RegisteredObservationRejected, match="RESEARCH_DISABLED"):
        jobs._research_gate(session, "TEST:CAPABILITY")
    assert session.get.call_args.kwargs["with_for_update"] == {"read": True}


def test_scanner_reports_disabled_before_loading_or_registering_inputs(monkeypatch):
    release, snapshot, *_ = sealed_values()
    instance = StrategyInstance(release_id=release.id, revision=1, desired_state="running")
    session = MagicMock(spec=Session)
    session.__enter__.return_value = session
    session.scalar.side_effect = [PlatformMetadata(key="cursor", value=""), release, instance]
    session.scalars.return_value = [release.id]
    session.get.side_effect = lambda model, _id, **_kwargs: (
        instance if model is StrategyInstance else SimpleNamespace(capabilities=DISABLED)
    )
    monkeypatch.setattr(jobs, "Session", lambda _: session)
    monkeypatch.setattr(jobs, "_mode_gate", lambda *_: None)
    monkeypatch.setattr(jobs, "_recover", lambda *_, **__: 0)
    inputs, metadata = MagicMock(), MagicMock()
    monkeypatch.setattr(jobs, "_request_for", inputs)
    monkeypatch.setattr(jobs, "_metadata", metadata)
    result = jobs.scan(object(), object(), mode="fixture", now=snapshot.cutoff, limit=1)
    assert result["blocked"] == result["visited"] == 1 and result["registered"] == 0
    assert metadata.call_args.kwargs["reason"] == "RESEARCH_DISABLED"
    inputs.assert_not_called()


def test_disable_after_claim_is_refreshed_before_publication_and_never_adds_a_fact(monkeypatch):
    values = sealed_values()
    release, snapshot, *_ = values
    now = snapshot.cutoff + timedelta(seconds=2)
    request = request_for(values)
    ticket = jobs.Ticket("unit-run", 1, "unit-token", request, now)
    prepared = prepare_observation(*values, kind="formal", generated_at=now)
    run = ResearchRun(id=ticket.run_id, status="running", attempt=1, attempt_token=ticket.token)
    receipt = SimpleNamespace(status="running")
    instance = StrategyInstance(
        release_id=release.id, revision=1, desired_state="running", updated_at=release.published_at
    )
    version = SimpleNamespace(
        code_hash=release.code_hash,
        parameters=release.config["parameters"],
        output_type=release.config["output_type"],
    )
    session = MagicMock(spec=Session)
    session.__enter__.return_value = session
    session.scalar.side_effect = [release, instance, run]
    session.get.side_effect = lambda model, _id, **_kwargs: {
        StrategyVersion: version,
        Instrument: SimpleNamespace(capabilities=DISABLED),
        ResearchAttempt: receipt,
    }[model]
    monkeypatch.setattr(jobs, "Session", lambda _: session)
    assert not jobs.publish(object(), ticket, prepared, now=now)
    assert run.status == "blocked" and run.reason_code == "RESEARCH_DISABLED"
    session.add.assert_not_called()
    session.flush.assert_not_called()


def test_disabled_runtime_blocks_even_with_worker_proof_and_preserves_historical_facts(release):
    row = fact(release)
    session, _ = runtime_session(release, latest=row, metadata=scanner_metadata(release))
    previous = session.get.side_effect
    session.get.side_effect = lambda model, identifier, **kwargs: (
        SimpleNamespace(capabilities=DISABLED)
        if model is Instrument
        else previous(model, identifier, **kwargs)
    )
    runtime = observation_views.runtime_for_release(session, release)
    assert runtime["instance"]["actual_state"] == "blocked"
    assert runtime["instance"]["reason_code"] == "RESEARCH_DISABLED"
    assert runtime["latest_observation"]["id"] == row.id
    assert runtime["next_window"] is None and runtime["next_retry_at"] is None
    assert (
        observation_views.page(page_session(release, [row]), release.id)["items"][0]["id"] == row.id
    )
