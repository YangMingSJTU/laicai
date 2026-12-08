"""Exercise the normal factory and saved command with synthetic in-memory rows."""

from collections import defaultdict
from contextlib import contextmanager
from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy.engine import make_url
from sqlalchemy.sql.elements import TextClause
from test_simulation_creation_service import AT, inputs, prepared  # noqa: F401

from laicai.execution import accounts, benchmark_service, replay
from laicai.execution import creation_service as service
from laicai.execution.benchmark_models import SimulationBenchmarkPair
from laicai.execution.models import SimulationAccount, SimulationCommand, SimulationFact
from laicai.execution.subjects import require_subject as ordinary_subject


class Rows:
    """A query seam, not a database/trigger/transaction acceptance substitute."""

    def __init__(self, release, identity):
        self.rows = defaultdict(dict)
        self.add(release)
        self.add(identity)

    def get_bind(self):
        return SimpleNamespace(
            engine=SimpleNamespace(url=make_url("postgresql://localhost/laicai_test_creation"))
        )

    def add(self, row):
        self.rows[type(row)][getattr(row, "id", None) or row.key] = row

    def get(self, model, key, **kwargs):
        return self.rows[model].get(key)

    def flush(self):
        pass

    def execute(self, query, parameters=None):
        assert str(query) == "SELECT pg_advisory_xact_lock(hashtextextended(:key, 91816))"
        assert set(parameters) == {"key"}

    def _selected(self, query):
        model = query.column_descriptions[0]["entity"]
        rows = list(self.rows[model].values())
        params = query.compile().params
        for key, value in params.items():
            field = key.rsplit("_", 1)[0]
            if rows and hasattr(rows[0], field):
                rows = [
                    row
                    for row in rows
                    if (
                        getattr(row, field) in value
                        if isinstance(value, list)
                        else getattr(row, field) == value
                    )
                ]
        return sorted(rows, key=lambda row: getattr(row, "sequence", 0))

    def scalar(self, query):
        if isinstance(query, TextClause):
            return "laicai_test_creation" if str(query) == "SELECT current_database()" else None
        return next(iter(self._selected(query)), None)

    def scalars(self, query):
        return self._selected(query)

    @contextmanager
    def begin_nested(self):
        yield

    @property
    @contextmanager
    def no_autoflush(self):
        yield


@pytest.fixture
def normal(prepared, monkeypatch):  # noqa: F811
    prepared.session = Rows(prepared.release, prepared.identity)
    prepared.check = service.prepare(prepared.session, inputs(), now=AT)
    # Remove only the shared fixture's subject seam: exercise ordinary identity checks.
    monkeypatch.setattr(service.subjects, "require_subject", ordinary_subject)
    monkeypatch.setattr(service, "prepare", lambda *args, **kwargs: prepared.check)
    monkeypatch.setattr(accounts, "utc_now", lambda: AT + timedelta(seconds=1))
    monkeypatch.setattr(
        accounts, "environment_manifest", lambda: {"contract": "forward-account/v8"}
    )
    return prepared


def command(normal, **changes):
    return {
        **inputs().model_dump(),
        "check_id": normal.check.preview["check_id"],
        "idempotency_key": "normal:create-original",
        "confirmed": True,
        **changes,
    }


def test_normal_creation_makes_two_pending_ledgers_with_no_order_or_window(normal):
    result = service.create(normal.session, command(normal))
    assert set(result) == set(service.RESULT_FIELDS)
    assert result["state"] == "created" and result["revision"] == 0
    assert result["name"] == "独立实验" and result["initial_cash"] == "100000"
    assert len(normal.session.rows[SimulationAccount]) == 2
    assert len(normal.session.rows[SimulationBenchmarkPair]) == 1
    assert len(normal.session.rows[SimulationCommand]) == 2
    assert not normal.session.rows[SimulationFact]
    for row in normal.session.rows[SimulationAccount].values():
        account, facts, _ = accounts._reconstruct(normal.session, row)
        assert account.desired_state == "created" and account.orders == account.events == ()
        assert facts == [] and row.binding["initial_state"] == "created"
        assert row.binding["data_mode"] == row.data_mode == "fixture"
        assert row.binding["name"] == "独立实验"
    pair = next(iter(normal.session.rows[SimulationBenchmarkPair].values()))
    assert pair.policy["contract"] == "benchmark-pair/v2" and "plan" not in pair.policy


def test_retry_keeps_the_original_pair_and_never_creates_two_more_accounts(normal):
    first = service.create(normal.session, command(normal))
    second = service.create(normal.session, command(normal))
    assert second == first and len(normal.session.rows[SimulationAccount]) == 2
    with pytest.raises(accounts.AccountConflict, match="IDEMPOTENCY_CONFLICT"):
        service.create(normal.session, command(normal, name="不同请求"))
    assert len(normal.session.rows[SimulationAccount]) == 2


def test_original_key_lookup_survives_missing_new_sources(normal, monkeypatch):
    first = service.create(normal.session, command(normal))
    monkeypatch.setattr(service, "prepare", lambda *a, **k: pytest.fail("must not re-open sources"))
    result = service.lookup(
        normal.session,
        key=command(normal)["idempotency_key"],
        scope="fixture",
        release_id=normal.release.id,
    )
    assert result["status"] == "created" and result["result"] == first
    assert result["request"] == inputs().model_dump()
    missing = service.lookup(
        normal.session, key="not-found-original-key", scope="fixture", release_id=normal.release.id
    )
    assert missing["status"] == "not_found" and missing["result"] is missing["request"] is None


def test_saved_command_hash_corruption_is_not_treated_as_known_creation(normal):
    service.create(normal.session, command(normal))
    row = normal.session.get(SimulationCommand, command(normal)["idempotency_key"])
    row.request_hash = "f" * 64
    with pytest.raises(accounts.AccountConflict, match="CREATION_COMMAND_SCOPE_MISMATCH"):
        service.lookup(normal.session, key=row.key, scope="fixture", release_id=normal.release.id)


def test_pending_account_can_be_stopped_without_any_new_source(normal, monkeypatch):
    result = service.create(normal.session, command(normal))
    monkeypatch.setattr(
        service, "prepare", lambda *a, **k: pytest.fail("stop must not need sources")
    )
    stopped = accounts.set_state(
        normal.session,
        result["id"],
        state="stopped",
        expected_revision=0,
        key="stop:pending-original",
        test_scope=True,
    )
    assert stopped["desired_state"] == "stopped"
    assert len(normal.session.rows[SimulationFact]) == 1
    assert not stopped["orders"]


def test_v8_initial_mode_and_name_cannot_be_removed_even_when_resealed(normal):
    result = service.create(normal.session, command(normal))
    row = normal.session.get(SimulationAccount, result["id"])
    original = deepcopy(row.binding)
    for field in ("name", "data_mode", "initial_state"):
        row.binding = {key: value for key, value in original.items() if key != field}
        row.binding_hash = replay.digest(row.binding)
        with pytest.raises(accounts.AccountConflict):
            accounts._reconstruct(normal.session, row)
    row.binding = original


def test_paired_account_locks_use_sorted_ids_before_activation(normal, monkeypatch):
    result = service.create(normal.session, command(normal))
    observed = []
    original = accounts._row

    def lock(session, identifier):
        observed.append(identifier)
        return original(session, identifier)

    monkeypatch.setattr(accounts, "_row", lock)
    strategy, baseline = benchmark_service.lock_experiment_accounts(normal.session, result["id"])
    assert observed == sorted((result["id"], result["benchmark_account_id"]))
    assert strategy.id == result["id"] and baseline.id == result["benchmark_account_id"]


def test_strategy_resume_without_original_baseline_submit_is_rejected(normal):
    result = service.create(normal.session, command(normal))
    row = normal.session.get(SimulationAccount, result["id"])
    normal.session.add(
        SimulationFact(
            id="a" * 64,
            account_id=row.id,
            sequence=1,
            operation="resume",
        )
    )
    with pytest.raises(accounts.AccountConflict, match="BENCHMARK_ACTIVATION_MISMATCH"):
        benchmark_service.validate_account_pair(normal.session, row, [])


def test_definition_boolean_cannot_be_resigned_as_integer(normal):
    result = service.create(normal.session, command(normal))
    row = normal.session.get(SimulationAccount, result["id"])
    pair = normal.session.get(SimulationBenchmarkPair, result["pair_id"])
    pair.policy = deepcopy(pair.policy)
    pair.policy["definition"]["same_initial_cash"] = 1
    pair.policy_hash = replay.digest(pair.policy)
    with pytest.raises(accounts.AccountConflict, match="BENCHMARK_PAIR_INVALID"):
        benchmark_service.validate_account_pair(normal.session, row, [])


def test_mutating_a_dirty_pair_never_changes_the_server_definition(normal):
    result = service.create(normal.session, command(normal))
    pair = normal.session.get(SimulationBenchmarkPair, result["pair_id"])
    original = deepcopy(benchmark_service.PENDING_DEFINITION)
    try:
        pair.policy["definition"]["same_initial_cash"] = False
        assert benchmark_service.PENDING_DEFINITION == original
    finally:
        benchmark_service.PENDING_DEFINITION.clear()
        benchmark_service.PENDING_DEFINITION.update(original)


def test_saved_creation_revision_boolean_is_not_integer_zero(normal):
    service.create(normal.session, command(normal))
    row = normal.session.get(SimulationCommand, command(normal)["idempotency_key"])
    row.response["revision"] = False
    with pytest.raises(accounts.AccountConflict, match="CREATION_COMMAND_INTEGRITY_INVALID"):
        service.lookup(normal.session, key=row.key, scope="fixture", release_id=normal.release.id)


def test_original_plan_subject_never_follows_a_changed_catalog_timezone(normal):
    result = service.create(normal.session, command(normal))
    row = normal.session.get(SimulationAccount, result["benchmark_account_id"])
    request = {
        "instrument_id": row.instrument_id,
        "venue": "TEST",
        "currency": "CNY",
        "timezone": "UTC",
        "data_mode": "fixture",
    }
    benchmark_service._plan_subject(row, {"proof": {"inputs": {"request": request}}})
    normal.identity.timezone = "Asia/Shanghai"
    with pytest.raises(ValueError):
        benchmark_service._plan_subject(
            row,
            {
                "proof": {
                    "inputs": {
                        "request": {
                            **request,
                            "timezone": "Asia/Shanghai",
                        }
                    }
                }
            },
        )


@pytest.mark.parametrize(
    "changed",
    [
        {"release_id": "196e6a71-3750-4ab0-97e5-37b14131d95e"},
        {"scope": "real"},
    ],
)
def test_saved_pair_cannot_be_relabelled_as_another_release_or_mode(normal, changed):
    service.create(normal.session, command(normal))
    saved = normal.session.get(SimulationCommand, command(normal)["idempotency_key"])
    counterfeit = inputs(**changed)
    response = deepcopy(saved.response)
    response["creation_request"] = counterfeit.model_dump()
    response["release_id"] = counterfeit.release_id
    response["data_mode"] = counterfeit.scope
    with pytest.raises(accounts.AccountConflict, match="CREATION_COMMAND_INTEGRITY_INVALID"):
        service.public_result(normal.session, response, counterfeit)
