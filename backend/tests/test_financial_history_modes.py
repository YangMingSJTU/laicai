"""Synthetic stored-notice and audit mode branches; never a real source approval."""

from contextlib import nullcontext
from copy import deepcopy
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from test_execution_resume_contract import NOW as RESUMED_AT
from test_execution_resume_contract import payload_for
from test_incident_financial_checks import legacy as financial_notice
from test_incident_store import NOW, command
from test_incident_timeline_store import TimelineSession, timeline
from test_incident_valuation_contract import legacy as valuation_notice

from laicai.execution import (
    accounts,
    kernel,
    replay,
    resume_contract,
    valuation,
    valuation_audit,
    valuation_service,
    valuation_sources,
)
from laicai.execution.valuation_models import SimulationValuationReport
from laicai.market.models import Instrument
from laicai.platform import incident_contract as contract
from laicai.platform import incident_store as store
from laicai.platform.incident_schemas import Finding


def notice(kind, mode):
    value = valuation_notice() if kind == "account_valuation" else financial_notice(kind)
    raw = value.model_dump(mode="json")
    instrument = "TEST:HISTORY_MODE" if mode == "fixture" else "XTEST:HISTORY_MODE"
    raw["binding"].update(source_scope=mode, instrument_id=instrument)
    raw["snapshot"]["task"]["instrument_id"] = instrument
    return Finding.model_validate(raw)


@pytest.mark.parametrize("kind", ["corporate_action", "account_valuation", "account_comparison"])
@pytest.mark.parametrize("mode", ["fixture", "real"])
def test_stored_financial_history_ack_and_timeline_remain_same_scope_without_new_sources(
    kind, mode
):
    session = TimelineSession()
    value = notice(kind, mode)
    event = store.append_finding(session, value, detected_at=NOW, recorded_at=NOW)
    original = deepcopy(event.snapshot)
    watermark, rows = store.read_rows(session, scope=mode, checked_at=NOW)
    assert watermark == 1 and len(rows) == 1
    assert rows[0].binding == value.binding and rows[0].snapshot.model_dump(mode="json") == original
    acknowledged = store.acknowledge(
        session, incident_id=event.incident_id, command=command(event, scope=mode), now=NOW
    )
    entries = timeline(session, session.events[-1], scope=mode)
    assert len(entries) == 2 and entries[0].event_type == "acknowledged"
    assert acknowledged.acknowledged_event_id == event.id
    assert contract.financial_context(rows[0], kind=kind)["currency"] == "CNY"
    other = "real" if mode == "fixture" else "fixture"
    assert store.read_rows(session, scope=other, checked_at=NOW)[1] == []
    with pytest.raises(contract.IncidentError):
        timeline(session, session.events[-1], scope=other)
    assert event.snapshot == original


@pytest.mark.parametrize("mode", ["fixture", "real"])
@pytest.mark.parametrize("change", ["missing", "venue", "currency", "verification_status"])
def test_actual_catalog_mismatch_rejects_history_append_before_any_event_or_binding_write(
    mode, change
):
    session = TimelineSession()
    original = session.execute

    def changed(statement, params=None):
        result = original(statement, params)
        if (
            getattr(statement, "column_descriptions", ())
            and statement.column_descriptions[0]["entity"] is Instrument
        ):
            rows = list(result.mappings())
            if change == "missing":
                rows.clear()
            else:
                rows[0][change] = "unverified"
            return SimpleNamespace(mappings=lambda: rows)
        return result

    session.execute = changed
    with pytest.raises(contract.IncidentError):
        store.append_finding(
            session, notice("account_valuation", mode), detected_at=NOW, recorded_at=NOW
        )
    assert session.bindings == {} and session.events == []
    assert not session.locked


def audit_case(mode):
    instrument = "TEST:RESUME" if mode == "fixture" else "XTEST:RESUME"
    initial = kernel.Account(
        "synthetic-v8-audit",
        "CNY",
        Decimal("100000"),
        RESUMED_AT - timedelta(days=3),
        desired_state="created",
    )
    payload = payload_for(initial)
    payload["proof"].update(instrument_id=instrument, data_mode=mode, revision=0)
    payload["check_id"] = resume_contract.check_id(payload["proof"])
    current = replay.apply_operation(
        initial,
        "resume",
        payload,
        processed_at=RESUMED_AT,
        event_id="synthetic:resume",
        expected_mode=mode,
        expected_instrument_id=instrument,
    )
    wire = {
        "sequence": 1,
        "operation": "resume",
        "payload": payload,
        "payload_hash": replay.digest(payload),
        "processed_at": replay.encode(RESUMED_AT),
        "event_id": "synthetic:resume",
        "previous_hash": replay.account_hash(initial),
        "result_hash": replay.account_hash(current),
        "events": replay.encode(current.events),
    }
    fact = SimpleNamespace(
        **{**wire, "processed_at": RESUMED_AT},
        account_id=initial.account_id,
        id=replay.digest({"account_id": initial.account_id, **wire}),
    )
    row = SimpleNamespace(
        id=initial.account_id,
        instrument_id=instrument,
        currency="CNY",
        data_mode=mode,
        revision=1,
        initial_cash=initial.initial_cash,
        created_at=initial.created_at,
        binding={
            "initial_state": "created",
            "instrument_id": instrument,
            "currency": "CNY",
            "data_mode": mode,
        },
        binding_hash="a" * 64,
    )
    as_of, known = RESUMED_AT + timedelta(seconds=1), RESUMED_AT + timedelta(seconds=2)
    inputs = {
        "contract": "valuation-input/v1",
        "supplied": {},
        "registry": [],
        "accepted_prices": [],
        "accepted_actions": None,
        "reasons": [],
    }
    runtime = {"contract": "synthetic-pure-audit-runtime/v8"}
    report_value = valuation.evaluate(
        current,
        instrument_id=instrument,
        revision=1,
        state_hash=replay.account_hash(current),
        binding_hash=row.binding_hash,
        last_fact_at=RESUMED_AT,
        as_of=as_of,
        known_at=known,
        prices=(),
        actions=None,
    )
    input_hash, manifest_hash = replay.digest(inputs), replay.digest(runtime)
    identifier = replay.digest(
        valuation_service._identity(
            row, 1, replay.account_hash(current), as_of, input_hash, manifest_hash
        )
    )
    report_value.update(report_id=identifier, data_mode=mode, published_at=replay.encode(known))
    report = SimpleNamespace(
        id=identifier,
        account_id=row.id,
        account_revision=1,
        binding_hash=row.binding_hash,
        inputs=inputs,
        input_hash=input_hash,
        manifest=runtime,
        manifest_hash=manifest_hash,
        account_payload=replay.account_payload(current),
        state_hash=replay.account_hash(current),
        last_fact_id=fact.id,
        as_of=as_of,
        known_at=known,
        recorded_at=known,
        payload=report_value,
        payload_hash=replay.digest(report_value),
        status=report_value["status"],
    )
    identity = SimpleNamespace(
        id=instrument,
        venue=instrument.split(":", 1)[0],
        currency="CNY",
        verification_status="fixture" if mode == "fixture" else "verified",
        capabilities={"simulation": {"status": "disabled"}},
    )
    session = SimpleNamespace(
        no_autoflush=nullcontext(),
        get_bind=lambda: SimpleNamespace(
            engine=SimpleNamespace(url=SimpleNamespace(database="laicai_test_audit"))
        ),
        scalar=lambda *_: "laicai_test_audit",
    )
    session.get = lambda model, key: (
        identity if model is Instrument else report if model is SimulationValuationReport else None
    )
    return SimpleNamespace(row=row, fact=fact, current=current, report=report, session=session)


@pytest.mark.parametrize("mode", ["fixture", "real"])
def test_original_created_initial_state_and_explicit_mode_replay_real_resume_in_saved_audit(
    mode, monkeypatch
):
    value = audit_case(mode)
    monkeypatch.setattr(accounts, "_row", lambda *_: value.row)
    monkeypatch.setattr(accounts, "_reconstruct", lambda *_: (value.current, [value.fact], False))
    monkeypatch.setattr(valuation_service, "manifest", lambda: value.report.manifest)
    monkeypatch.setattr(
        valuation_sources,
        "load",
        lambda *_: pytest.fail("stored audit must not load current source"),
    )
    result = valuation_audit.verify(
        value.session, value.row.id, value.report.id, test_scope=mode == "fixture"
    )
    assert result["status"] == "verified" and result["state_hash"] == replay.account_hash(
        value.current
    )
    value.row.binding["initial_state"] = "running"
    with pytest.raises(accounts.AccountConflict):
        valuation_audit.verify(
            value.session, value.row.id, value.report.id, test_scope=mode == "fixture"
        )
