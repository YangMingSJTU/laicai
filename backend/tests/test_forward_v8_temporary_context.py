"""Detached constructor seams; no database and no replayable financial claims."""

from decimal import Decimal

import pytest
from test_simulation_creation_service import AT, prepared  # noqa: F401
from test_simulation_pending_factory import normal  # noqa: F401

from laicai.execution import accounts, benchmark_service, replay, subjects
from laicai.execution.models import SimulationAccount, SimulationFact
from laicai.market.models import Instrument


class StopBeforePlanning(RuntimeError):
    pass


def test_internal_experiment_loader_receives_full_actual_subject(normal, monkeypatch):  # noqa: F811
    calls = []

    def load(session, context, *, now, rules):
        identity = subjects.source_subject(session, context)
        assert identity is normal.identity
        assert subjects.frozen_subject(context) == {
            "id": identity.id,
            "venue": identity.venue,
            "currency": identity.currency,
            "timezone": identity.timezone,
            "data_mode": "fixture",
        }
        calls.append(context.binding)
        raise StopBeforePlanning

    monkeypatch.setattr(benchmark_service.benchmark_sources, "load", load)
    with pytest.raises(StopBeforePlanning):
        benchmark_service.open_experiment(
            normal.session,
            release_id=normal.release.id,
            initial_cash=Decimal("100000"),
            rules=normal.bundle.rules.rules,
            key="internal:source-context",
            test_scope=True,
        )
    assert len(calls) == 1
    assert normal.session.rows[SimulationAccount] == {}


@pytest.mark.parametrize("field,value", [("timezone", "Asia/Shanghai"), ("data_mode", "real")])
def test_temporary_context_cannot_replace_its_admitted_subject(
    normal,  # noqa: F811
    monkeypatch,
    field,
    value,  # noqa: F811
):
    def load(session, context, *, now, rules):
        context.binding["subject"][field] = value
        with pytest.raises(subjects.SubjectRejected, match="SIMULATION_SOURCE_SUBJECT_MISMATCH"):
            subjects.source_subject(session, context)
        raise StopBeforePlanning

    monkeypatch.setattr(benchmark_service.benchmark_sources, "load", load)
    with pytest.raises(StopBeforePlanning):
        benchmark_service.open_experiment(
            normal.session,
            release_id=normal.release.id,
            initial_cash=Decimal("100000"),
            rules=normal.bundle.rules.rules,
            key="internal:wrong-context",
            test_scope=True,
        )


def test_dispatch_storage_fixture_has_v8_subject_but_is_still_not_financial_replay(monkeypatch):
    import test_decision_jobs_postgres as fixture

    identity = Instrument(
        id="TEST:DDL",
        symbol="DDL",
        venue="XTEST",
        name="DDL only",
        currency="CNY",
        timezone="Asia/Shanghai",
        verification_status="fixture",
        asset_type="etf",
        capabilities={},
    )
    values = {
        "id": "6346673b-6331-46dc-8bfd-94bb1dacd528",
        "instrument_id": identity.id,
        "release_id": "77768dc8-e0f2-4516-bb75-ce5d10f8b450",
        "currency": "CNY",
        "data_mode": "fixture",
        "initial_cash": Decimal("10000"),
        "created_at": AT,
        "binding": {},
        "binding_hash": "0" * 64,
        "revision": 0,
        "state_hash": "0" * 64,
        "projection": {"cash": "10000"},
    }
    monkeypatch.setattr(fixture, "opening_values", lambda session: dict(values))
    monkeypatch.setattr(
        accounts, "environment_manifest", lambda: {"contract": "forward-account/v8"}
    )
    rows, writes = {}, []

    class Session:
        def get(self, model, identifier):
            if model is Instrument:
                return identity
            return rows[(model, identifier)]

        def flush(self):
            pass

        def execute(self, statement):
            parameters = statement.compile().params
            name = statement.table.name
            assert name in {"simulation_accounts", "simulation_facts"}
            model = SimulationAccount if name == "simulation_accounts" else SimulationFact
            rows[(model, parameters["id"])] = model(**parameters)
            writes.append(name)

    item = fixture.registered(Session())
    assert subjects.frozen_subject(item.row) == {
        "id": identity.id,
        "venue": "TEST",
        "currency": "CNY",
        "timezone": "Asia/Shanghai",
        "data_mode": "fixture",
    }
    assert item.row.binding["initial_state"] == "running"
    assert item.row.binding["environment"]["contract"] == "forward-account/v8"
    assert item.proof["data_mode"] == "fixture" and item.proof["instrument_id"] == identity.id
    assert item.row.binding_hash == "0" * 64 != replay.digest(item.row.binding)
    assert item.row.projection == {"cash": "10000"}
    assert writes == ["simulation_accounts", "simulation_facts"]
