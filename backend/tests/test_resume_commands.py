"""Detached receipt-boundary tests; full PostgreSQL replay has separate opt-in cases."""

from copy import deepcopy
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from laicai.execution import accounts, replay, resume_commands, resume_gate, subjects
from laicai.execution.models import SimulationAccount, SimulationCommand
from laicai.market.models import Instrument

ACCOUNT = "b672e873-a1e1-47b3-85bc-82e4ba664373"
RELEASE = "35275009-6126-4faf-81ef-f9093bf716ca"
KEY = "resume:original-key"
CHECK = "a" * 64
AT = datetime(2026, 10, 27, 8, tzinfo=UTC)


@pytest.fixture
def original(monkeypatch):
    row = SimpleNamespace(
        id=ACCOUNT,
        role="strategy",
        data_mode="fixture",
        instrument_id="TEST:RESUME_RECEIPT",
        currency="CNY",
        release_id=RELEASE,
        created_at=AT - timedelta(hours=1),
        initial_cash=Decimal("100000.00"),
        binding_hash="b" * 64,
        revision=3,
        projection={"account": {"desired_state": "paused"}},
        binding={
            "data_mode": "fixture",
            "instrument_id": "TEST:RESUME_RECEIPT",
            "currency": "CNY",
        },
    )
    identity = SimpleNamespace(
        id=row.instrument_id,
        venue="TEST",
        currency="CNY",
        verification_status="fixture",
        capabilities={},
    )
    fact = SimpleNamespace(
        id="c" * 64,
        account_id=ACCOUNT,
        command_key=KEY,
        operation="resume",
        sequence=1,
        result_hash="d" * 64,
        processed_at=AT,
        payload={"check_id": CHECK, "proof": {"revision": 0}},
    )
    response = {
        "id": ACCOUNT,
        "role": "strategy",
        "release_id": RELEASE,
        "instrument_id": row.instrument_id,
        "currency": "CNY",
        "data_mode": "fixture",
        "revision": 1,
        "desired_state": "running",
        "archived": False,
        "created_at": replay.encode(row.created_at),
        "processed_at": replay.encode(AT),
        "initial_cash": "100000",
        "state_hash": fact.result_hash,
        "binding_hash": row.binding_hash,
        "cash": "99999.123456789012",
        "private_proof": {"secret": "never projected"},
    }
    command = SimpleNamespace(
        key=KEY,
        operation="resume",
        account_id=ACCOUNT,
        created_at=AT,
        response=response,
        request_hash=replay.digest(
            {
                "operation": "resume",
                "request": {
                    "account_id": ACCOUNT,
                    "expected_revision": 0,
                    "check_id": CHECK,
                    "test_scope": True,
                },
            }
        ),
    )
    state = SimpleNamespace(
        row=row, fact=fact, command=command, facts=[fact], identity=identity, reads=[]
    )

    class ReadSession:
        new, dirty, deleted = set(), set(), set()

        def get_bind(self):
            return SimpleNamespace(
                engine=SimpleNamespace(url=SimpleNamespace(database="owned_test_receipt"))
            )

        def scalar(self, statement):
            assert str(statement) == "SELECT current_database()"
            return "owned_test_receipt"

        def get(self, model, identifier):
            state.reads.append((model, identifier))
            if model is SimulationAccount:
                return state.row if identifier == ACCOUNT else None
            if model is Instrument:
                return state.identity
            assert model is SimulationCommand
            return state.command if identifier == KEY else None

    state.session = ReadSession()

    def reconstruct(session, target):
        assert session is state.session and target is state.row
        state.reads.append("full-original-reconstruct")
        if getattr(state, "bad_tail", False):
            raise accounts.AccountConflict("ACCOUNT_HISTORY_INVALID")
        return object(), state.facts, False

    monkeypatch.setattr(accounts, "_reconstruct", reconstruct)
    for module, name in (
        (accounts, "_row"),
        (accounts, "_command"),
        (resume_gate, "evaluate"),
        (subjects, "require_execution"),
    ):
        monkeypatch.setattr(module, name, lambda *a, **k: pytest.fail("read must not execute"))
    return state


def load(original, **changes):
    values = {"key": KEY, "scope": "fixture", "expected_revision": 0, "check_id": CHECK}
    values.update(changes)
    return resume_commands.load(original.session, ACCOUNT, **values)


def test_original_receipt_survives_later_state_and_does_not_project_money_or_private_data(original):
    result = load(original)
    assert original.row.revision == 3
    assert original.row.projection["account"]["desired_state"] == "paused"
    assert result == {
        "contract": "simulation-resume-command/v1",
        "account_id": ACCOUNT,
        "instrument_id": original.row.instrument_id,
        "data_mode": "fixture",
        "expected_revision": 0,
        "check_id": CHECK,
        "idempotency_key": KEY,
        "status": "found",
        "result": {
            "fact_id": "c" * 64,
            "revision": 1,
            "state_hash": "d" * 64,
            "binding_hash": "b" * 64,
            "processed_at": replay.encode(AT),
        },
    }
    assert original.reads.index("full-original-reconstruct") < original.reads.index(
        (SimulationCommand, KEY)
    )
    assert "cash" not in str(result) and "secret" not in str(result)


def test_absence_is_a_snapshot_observation_even_when_current_state_is_running(original):
    original.command, original.facts = None, []
    original.row.projection["account"]["desired_state"] = "running"
    assert load(original)["status"] == "not_found"
    assert load(original)["result"] is None
    assert "full-original-reconstruct" in original.reads


def test_missing_command_cannot_hide_a_fact_with_the_original_key(original):
    original.command = None
    with pytest.raises(accounts.AccountConflict, match="RESUME_COMMAND_INTEGRITY_INVALID"):
        load(original)


@pytest.mark.parametrize("missing", [False, True])
def test_bad_tail_rejects_every_lookup_before_command_projection(original, missing):
    original.bad_tail = True
    if missing:
        original.command, original.facts = None, []
    with pytest.raises(accounts.AccountConflict, match="ACCOUNT_HISTORY_INVALID"):
        load(original)
    assert (SimulationCommand, KEY) not in original.reads


@pytest.mark.parametrize(
    "name,value",
    [
        ("key", "resume:another-key"),
        ("operation", "state"),
        ("account_id", RELEASE),
        ("request_hash", "f" * 64),
    ],
)
def test_existing_wrong_command_never_becomes_absence_or_a_foreign_result(original, name, value):
    setattr(original.command, name, value)
    with pytest.raises(accounts.AccountConflict, match="RESUME_COMMAND_BINDING_MISMATCH"):
        load(original)


@pytest.mark.parametrize("changes", [{"expected_revision": 1}, {"check_id": "f" * 64}])
def test_original_revision_and_check_are_part_of_the_command_hash(original, changes):
    with pytest.raises(accounts.AccountConflict, match="RESUME_COMMAND_BINDING_MISMATCH"):
        load(original, **changes)


@pytest.mark.parametrize(
    "field,value",
    [
        ("id", RELEASE),
        ("operation", "state"),
        ("account_id", RELEASE),
        ("sequence", True),
        ("sequence", 2),
        ("result_hash", "x" * 64),
        ("processed_at", AT.replace(tzinfo=None)),
    ],
)
def test_original_fact_identity_revision_hash_and_clock_are_exact(original, field, value):
    setattr(original.fact, field, value)
    with pytest.raises(accounts.AccountConflict, match="RESUME_COMMAND_INTEGRITY_INVALID"):
        load(original)


@pytest.mark.parametrize("kind", ["missing", "duplicate", "check", "proof_revision"])
def test_fact_requires_one_original_key_and_original_check_revision(original, kind):
    if kind == "missing":
        original.facts = []
    elif kind == "duplicate":
        original.facts.append(deepcopy(original.fact))
    elif kind == "check":
        original.fact.payload["check_id"] = "e" * 64
    else:
        original.fact.payload["proof"]["revision"] = False
    with pytest.raises(accounts.AccountConflict, match="RESUME_COMMAND_INTEGRITY_INVALID"):
        load(original)


@pytest.mark.parametrize(
    "field,value",
    [
        ("revision", True),
        ("revision", 3),
        ("state_hash", "e" * 64),
        ("binding_hash", "e" * 64),
        ("desired_state", "paused"),
        ("archived", 0),
        ("data_mode", "real"),
        ("id", RELEASE),
        ("processed_at", replay.encode(AT + timedelta(seconds=1))),
        ("initial_cash", "100001"),
    ],
)
def test_saved_response_must_bind_the_original_fact_and_account(original, field, value):
    original.command.response[field] = value
    with pytest.raises(accounts.AccountConflict, match="RESUME_COMMAND_INTEGRITY_INVALID"):
        load(original)


def test_command_registration_clock_is_not_replaced_with_a_current_clock(original):
    original.command.created_at += timedelta(microseconds=1)
    with pytest.raises(accounts.AccountConflict, match="RESUME_COMMAND_INTEGRITY_INVALID"):
        load(original)


@pytest.mark.parametrize("kind", ["scope", "catalog", "benchmark"])
def test_current_read_admission_runs_before_key_lookup_even_for_saved_receipts(original, kind):
    if kind == "catalog":
        original.identity.verification_status = "unverified"
    elif kind == "benchmark":
        original.row.role = "benchmark"
    with pytest.raises(accounts.AccountConflict):
        load(original, **({"scope": "real"} if kind == "scope" else {}))
    assert (SimulationCommand, KEY) not in original.reads


@pytest.mark.parametrize("collection", ["new", "dirty", "deleted"])
def test_dirty_callers_are_rejected_without_refreshing_expiring_or_flushing(original, collection):
    setattr(original.session, collection, {object()})
    with pytest.raises(accounts.AccountConflict, match="RESUME_COMMAND_UNAVAILABLE"):
        load(original)
    assert original.reads == []


@pytest.mark.parametrize(
    "changes",
    [
        {"expected_revision": True},
        {"expected_revision": -1},
        {"expected_revision": "0"},
        {"expected_revision": 2_147_483_647},
        {"check_id": "A" * 64},
        {"key": "short"},
        {"scope": "unknown"},
    ],
)
def test_input_admission_never_coerces_or_reads_invalid_originals(original, changes):
    with pytest.raises(accounts.AccountConflict, match="INVALID_RESUME_COMMAND_QUERY"):
        load(original, **changes)
    assert original.reads == []
