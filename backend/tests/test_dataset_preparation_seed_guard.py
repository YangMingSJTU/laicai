"""Pure empty-seed ownership guards, never a verified-source or PG claim."""

import copy
from contextlib import nullcontext
from types import SimpleNamespace

import pytest
import test_dataset_preparation_pg as empty


def candidate():
    return SimpleNamespace(
        id="XSHG:510300",
        venue="XSHG",
        symbol="510300",
        asset_type="etf",
        currency="CNY",
        timezone="Asia/Shanghai",
        verification_status="unverified",
        capabilities={
            "daily_bars": {"status": "not_connected", "reason_code": "SOURCE_NOT_VERIFIED"},
            "research": {"status": "not_connected", "reason_code": "SOURCE_NOT_VERIFIED"},
            "simulation": {"status": "disabled", "reason_code": "SIMULATION_NOT_IMPLEMENTED"},
        },
    )


def test_empty_seed_reuses_bootstrap_row_without_insert_or_permission_relabel(monkeypatch):
    original = candidate()
    before = copy.deepcopy(vars(original))
    events = []

    class Session:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def begin(self):
            return nullcontext()

        def get(self, model, identifier, **options):
            assert model is empty.Instrument and identifier == original.id
            assert options == {"populate_existing": True}
            events.append("read-original-candidate")
            return original

        def add(self, _row):
            pytest.fail("Bootstrap candidate must never be inserted again")

        def flush(self):
            pytest.fail("Empty seed must not stage an instrument write")

    monkeypatch.setattr(empty, "Session", lambda _engine: Session())

    def create(_session, body):
        assert body.config.instrument_ids == (original.id,)
        assert body.config.timing.delay_minutes == 180
        events.append("create-normal-draft")
        return {"id": "synthetic-draft"}

    monkeypatch.setattr(empty.service, "create_draft", create)
    monkeypatch.setattr(
        empty.service, "validate_draft", lambda *_args: events.append("normal-validate")
    )
    monkeypatch.setattr(empty.service, "publish_draft", lambda *_args: {"id": "synthetic-release"})
    assert empty.seed_empty_preparation(SimpleNamespace(engine=object())) == {
        "id": "synthetic-release"
    }
    assert vars(original) == before
    assert events == ["read-original-candidate", "create-normal-draft", "normal-validate"]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("id", "XSHG:600519"),
        ("venue", "XSHE"),
        ("symbol", "600519"),
        ("asset_type", "stock"),
        ("currency", "USD"),
        ("timezone", "UTC"),
        ("verification_status", "verified"),
    ],
)
def test_foreign_or_relabelled_candidate_is_rejected_without_repair(field, value):
    row = candidate()
    setattr(row, field, value)
    before = copy.deepcopy(vars(row))
    session = SimpleNamespace(get=lambda *_args, **_kwargs: row)
    with pytest.raises(AssertionError):
        empty._bootstrap_candidate(session)
    assert vars(row) == before


@pytest.mark.parametrize("family", ["research", "simulation"])
def test_changed_capabilities_are_not_replaced_with_an_empty_permission_object(family):
    row = candidate()
    row.capabilities[family]["status"] = "ready"
    before = copy.deepcopy(vars(row))
    with pytest.raises(AssertionError):
        empty._bootstrap_candidate(SimpleNamespace(get=lambda *_args, **_kwargs: row))
    assert vars(row) == before


def test_absent_bootstrap_candidate_is_not_inserted_or_adopted():
    with pytest.raises(AssertionError):
        empty._bootstrap_candidate(SimpleNamespace(get=lambda *_args, **_kwargs: None))
