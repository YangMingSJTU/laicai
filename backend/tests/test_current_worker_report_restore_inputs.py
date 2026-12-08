"""Offline G restored-input checks; no database, source, socket or process."""

import ast
import inspect
from contextlib import nullcontext
from copy import deepcopy
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

import current_worker_report_restore_inputs as inputs
import current_worker_split_fixture as original_fixture
import pytest
import test_current_worker_split_fixture as source_fixture
from sqlalchemy.engine import make_url

from laicai.execution import (
    benchmark_sources,
    corporate_sources,
    readiness,
    registered_signal_contract,
    replay,
    resume_gate,
    valuation_sources,
)
from laicai.market.models import (
    BarRevision,
    CalendarSnapshot,
    DataSnapshot,
    Observation,
    StrategyVersion,
)
from laicai.research.strategies.models import StrategyRelease

NOW = source_fixture.NOW + timedelta(seconds=30)
TARGET = {
    "database": "laicai_test_restore_" + "c" * 32,
    "oid": 701234,
    "owner": "laicai",
    "owner_oid": 16384,
    "marker": "laicai-current-worker-restore-owner:" + "d" * 32,
}


def graph(monkeypatch):
    value = source_fixture.descriptor()
    session, frame, bundles = source_fixture.persisted(monkeypatch, value)
    session.no_autoflush = nullcontext()
    session.database = TARGET["database"]
    session.target_row = (
        TARGET["database"],
        TARGET["oid"],
        TARGET["owner_oid"],
        "laicai",
        "laicai",
        TARGET["marker"],
    )
    session.read_settings = ("on", "repeatable read")
    session.revisions = [inputs.HEAD]
    session.url = make_url(
        "postgresql+psycopg://laicai:synthetic-offline-password@127.0.0.1:15432/"
        + TARGET["database"]
    )
    session.get_bind = lambda: SimpleNamespace(engine=SimpleNamespace(url=session.url))
    old_scalar, old_execute = session.scalar, session.execute

    def execute(statement):
        assert not session.closed
        sql = str(statement)
        if "current_setting(" in sql:
            session.calls.append(sql)
            return SimpleNamespace(one=lambda: session.read_settings)
        if "FROM pg_database" in sql:
            session.calls.append(sql)
            return SimpleNamespace(one=lambda: session.target_row)
        return old_execute(statement)

    def scalar(statement):
        if str(statement) == "SELECT current_database()":
            assert not session.closed
            session.calls.append(str(statement))
            return session.database
        return old_scalar(statement)

    session.execute, session.scalar = execute, scalar
    session.scalars = lambda _statement: SimpleNamespace(all=lambda: session.revisions)
    registered_calls = []
    source = value["chain"]
    for role in original_fixture.chain.EXPECTED:
        row = session.rows[(inputs.SimulationAccount, source[f"{role}_account_id"])]
        rebuilt, facts, third = bundles[row.id]
        for phase in original_fixture.chain.ACTION_PHASES:
            split = phase == "split"
            facts.append(
                SimpleNamespace(
                    operation="action",
                    payload={
                        "phase": phase,
                        "action_key": source["split_id" if split else "action_id"],
                        "terms_hash": source["split_terms_hash" if split else "action_terms_hash"],
                        "action": deepcopy(source["split_terms" if split else "action_terms"]),
                    },
                )
            )
        for fact in facts:
            if fact.operation not in {"resume", "submit"}:
                continue
            stage = fact.operation
            at = original_fixture.chain._stamp(
                source["synthetic_times"]["resume_at" if stage == "resume" else "submitted_at"]
            )
            request, bundle, registry = original_fixture.chain.readiness_bundle(
                original_fixture.chain._early(frame) if stage == "resume" else frame, at
            )
            report = readiness.check_readiness(request, bundle, registry)
            proof = (
                fact.payload["proof"]
                if stage == "resume"
                else fact.payload["provenance"]["readiness_proof"]
            )
            proof.update(
                checked_at=replay.encode(at),
                valid_until=replay.encode(report.valid_until),
                evidence_hashes={
                    category: readiness.evidence_digest(getattr(bundle, category))
                    for category in readiness.CATEGORIES
                },
                registry_hash=replay.digest(resume_gate.registry_payload(registry)),
                execution_code_hash=readiness.EXECUTION_CODE_HASH,
            )
            fact.processed_at = at
        bundles[row.id] = rebuilt, facts, third
    benchmark_row = session.rows[(inputs.SimulationAccount, source["benchmark_account_id"])]
    plan = benchmark_row.binding["benchmark"]["plan"]
    session.rows[(StrategyRelease, source["release_id"])] = SimpleNamespace(id=source["release_id"])

    def original_snapshot(*args):
        assert args[0] is session
        assert args[5] == plan["proof"]["snapshot_id"]
        assert args[6] == original_fixture.chain._stamp(plan["proof"]["checked_at"])
        return (
            SimpleNamespace(input_hash=plan["proof"]["snapshot_hash"]),
            SimpleNamespace(id=plan["proof"]["observation_id"]),
            None,
        )

    monkeypatch.setattr(benchmark_sources, "_snapshot", original_snapshot)

    def registered(_session, **kwargs):
        assert _session is session and not session.closed
        registered_calls.append(kwargs)
        facts = bundles[source["strategy_account_id"]][1]
        submission = next(f for f in facts if f.operation == "submit")
        return SimpleNamespace(
            provenance={
                "registered_observation": deepcopy(
                    submission.payload["provenance"]["registered_observation"]
                )
            }
        )

    monkeypatch.setattr(registered_signal_contract, "load_registered_signal", registered)
    return value, session, frame, bundles, registered_calls


def enter(session, value, now=NOW, target=None):
    return inputs.provide_inputs(
        session, value, now, target_identity=TARGET if target is None else target
    )


def test_target_identity_is_exact_separate_restore_lease_not_original_source():
    result = inputs.validate_target_identity(TARGET)
    assert result == TARGET and result is not TARGET
    assert result["database"] != source_fixture.descriptor()["database"]


@pytest.mark.parametrize(
    "field,bad",
    [
        ("database", "laicai_local_20261020"),
        ("database", "laicai_test_process_" + "c" * 32),
        ("database", "laicai_test_restore_" + "C" * 32),
        ("database", TARGET["database"] + "\n"),
        ("oid", True),
        ("oid", 0),
        ("oid", "701234"),
        ("owner_oid", False),
        ("owner_oid", -1),
        ("owner_oid", "16384"),
        ("owner", "postgres"),
        ("owner", None),
        ("marker", "laicai-process-smoke-owner:" + "d" * 32),
        ("marker", TARGET["marker"] + "\n"),
        ("marker", ""),
    ],
)
def test_invalid_target_shape_is_rejected_purely(field, bad):
    target = {**TARGET, field: bad}
    with pytest.raises(inputs.InputRejected, match="TARGET_IDENTITY_INVALID"):
        inputs.validate_target_identity(target)


@pytest.mark.parametrize(
    "value",
    [
        None,
        [],
        True,
        {**TARGET, "schema_revision": inputs.HEAD},
        {k: v for k, v in TARGET.items() if k != "oid"},
    ],
)
def test_target_identity_rejects_extra_or_missing_fields(value):
    with pytest.raises(inputs.InputRejected, match="TARGET_IDENTITY_INVALID"):
        inputs.validate_target_identity(value)


def test_original_f_provenance_retained_and_both_providers_survive_closed_session(monkeypatch):
    value, session, frame, bundles, calls = graph(monkeypatch)
    before = deepcopy(value)
    original_corporate = corporate_sources.PROVIDERS
    original_valuation = valuation_sources.PROVIDERS
    for name in ("retained", "provide_inputs", "seal_after_commit"):
        monkeypatch.setattr(
            original_fixture, name, lambda *_a, **_k: pytest.fail("old F source guard called")
        )
        monkeypatch.setattr(
            original_fixture.chain, name, lambda *_a, **_k: pytest.fail("old chain guard called")
        )
    monkeypatch.setattr(
        original_fixture.chain.confirmation,
        "_guard",
        lambda *_a: pytest.fail("source guard replaced"),
    )
    with enter(session, value):
        session.closed = True
        corporate = corporate_sources.PROVIDERS[frame.identity.id](object(), object(), NOW)
        valuation = valuation_sources.PROVIDERS[frame.identity.id](object(), object(), NOW)
        supplied, approvals = original_fixture.frozen_inputs(value)
        assert valuation == supplied
        assert valuation_sources.TRUSTED_REGISTRY == approvals
        assert valuation.calendar.recorded_at == source_fixture.SEALED
        assert corporate.evidence.events == original_fixture.chain.actions_for(frame)
        assert corporate.evidence.proof.evidence_id.startswith("restore-runtime-701234-")
        assert (
            corporate.evidence.proof.recorded_at
            == corporate.evidence.proof.available_at
            == corporate.evidence.proof.as_of
            == NOW
        )
        assert (
            corporate.evidence.proof
            != original_fixture.chain.readiness_bundle(
                original_fixture.chain._early(frame),
                original_fixture.chain._stamp(value["chain"]["synthetic_times"]["benchmark_at"]),
            )[1].actions.proof
        )
        assert (
            corporate.finalizations[0].payment_confirmed_at
            == original_fixture.chain.dividend_for(frame).pay_at
        )
        assert corporate.finalizations[1].payment_confirmed_at is None
        row = session.rows[(inputs.SimulationAccount, value["chain"]["strategy_account_id"])]
        accepted, payload = corporate_sources.validate(
            corporate,
            row=row,
            identity=frame.identity,
            now=NOW,
            registry=corporate_sources.TRUSTED_REGISTRY,
            finalization_approvals=corporate_sources.FINALIZATION_APPROVALS,
        )
        assert accepted == corporate and len(payload["actions"]) == 2
        assert payload["supplied"]["evidence"]["proof"]["recorded_at"] == replay.encode(NOW)
        assert value == before
        assert (
            set(corporate_sources.PROVIDERS)
            == set(valuation_sources.PROVIDERS)
            == {frame.identity.id}
        )
    assert corporate_sources.PROVIDERS is original_corporate
    assert valuation_sources.PROVIDERS is original_valuation
    assert (
        len(calls) == 1
        and calls[0]["observation_id"] == value["chain"]["registered_observation_id"]
    )
    assert calls[0]["submitted_at"] == original_fixture.chain._stamp(
        value["chain"]["synthetic_times"]["submitted_at"]
    )
    assert calls[0]["resumed_at"] == original_fixture.chain._stamp(
        value["chain"]["synthetic_times"]["resume_at"]
    )
    assert all(
        sql.lstrip().upper().startswith("SELECT") and "FOR UPDATE" not in sql.upper()
        for sql in session.calls
    )


@pytest.mark.parametrize(
    "index,bad",
    [
        (0, "other_test_db"),
        (1, 1),
        (1, True),
        (2, 1),
        (2, True),
        (3, "postgres"),
        (4, "postgres"),
        (5, "wrong-marker"),
    ],
)
def test_actual_target_metadata_cannot_be_adopted_or_relabelled(monkeypatch, index, bad):
    value, session, *_ = graph(monkeypatch)
    changed = list(session.target_row)
    changed[index] = bad
    session.target_row = tuple(changed)
    with pytest.raises(inputs.InputRejected, match="TARGET_IDENTITY_MISMATCH"):
        with enter(session, value):
            pytest.fail("provider installed")


@pytest.mark.parametrize(
    "settings", [("off", "repeatable read"), ("on", "read committed"), ("on", "serializable")]
)
def test_one_read_only_repeatable_read_transaction_is_required(monkeypatch, settings):
    value, session, *_ = graph(monkeypatch)
    session.read_settings = settings
    with pytest.raises(inputs.InputRejected, match="READ_ONLY_REQUIRED"):
        with enter(session, value):
            pytest.fail("provider installed")


@pytest.mark.parametrize(
    "field,bad",
    [
        ("drivername", "postgresql"),
        ("host", "localhost"),
        ("port", 5432),
        ("username", "postgres"),
        ("database", "laicai_local_20261020"),
        ("query", {"options": "-c search_path=bad"}),
    ],
)
def test_configured_endpoint_must_match_exact_owned_target(monkeypatch, field, bad):
    value, session, *_ = graph(monkeypatch)
    session.url = session.url.set(**{field: bad})
    with pytest.raises(inputs.InputRejected, match="TARGET_IDENTITY_MISMATCH"):
        with enter(session, value):
            pytest.fail("provider installed")


@pytest.mark.parametrize("revision", [[], ["0033_stock_profiles"], [inputs.HEAD, inputs.HEAD]])
def test_current_schema_head_is_required(monkeypatch, revision):
    value, session, *_ = graph(monkeypatch)
    session.revisions = revision
    with pytest.raises(inputs.InputRejected, match="CURRENT_VERSION_REQUIRED"):
        with enter(session, value):
            pytest.fail("provider installed")


def test_retired_identity_is_not_accepted_at_current_label(monkeypatch):
    value, session, *_ = graph(monkeypatch)
    old = session.scalar
    session.scalar = lambda statement: (
        "runtime_database_identity" if "to_regclass" in str(statement) else old(statement)
    )
    with pytest.raises(inputs.InputRejected, match="CURRENT_VERSION_REQUIRED"):
        with enter(session, value):
            pytest.fail("provider installed")


@pytest.mark.parametrize("role", ["strategy", "benchmark"])
@pytest.mark.parametrize(
    "change", ["binding", "order", "opening", "action_terms", "action_missing", "action_reordered"]
)
def test_original_chain_has_no_silent_missing_or_relabelled_proof(monkeypatch, role, change):
    value, session, frame, bundles, _ = graph(monkeypatch)
    row = session.rows[(inputs.SimulationAccount, value["chain"][f"{role}_account_id"])]
    account, facts, _ = bundles[row.id]
    if change == "binding":
        row.binding_hash = "f" * 64
    elif change == "order":
        account.orders[0].request.order_id = "f" * 64
    elif change == "opening":
        account.orders[0].session = SimpleNamespace(
            opens_at=frame.calendar.sessions[-1].opens_at, closes_at=frame.last_close
        )
    elif change == "action_terms":
        facts[-1].payload["terms_hash"] = "f" * 64
    elif change == "action_missing":
        facts.pop()
    else:
        facts[-1], facts[-2] = facts[-2], facts[-1]
    with pytest.raises(inputs.InputRejected):
        with enter(session, value):
            pytest.fail("provider installed")


@pytest.mark.parametrize("stage", ["resume", "submit"])
@pytest.mark.parametrize(
    "field",
    [
        "calendar",
        "market",
        "actions",
        "rules",
        "registry_hash",
        "checked_at",
        "valid_until",
        "execution_code_hash",
    ],
)
def test_every_original_readiness_category_policy_and_time_is_pinned(monkeypatch, stage, field):
    value, session, _, bundles, _ = graph(monkeypatch)
    fact = next(
        f for f in bundles[value["chain"]["strategy_account_id"]][1] if f.operation == stage
    )
    proof = (
        fact.payload["proof"]
        if stage == "resume"
        else fact.payload["provenance"]["readiness_proof"]
    )
    if field in {"market", "actions", "rules"}:
        proof["evidence_hashes"][field] = "f" * 64
    else:
        proof[field] = "f" * 64
    with pytest.raises(inputs.InputRejected, match="READINESS_PROOF_INVALID"):
        with enter(session, value):
            pytest.fail("provider installed")


def test_normal_registered_reader_rebuild_must_equal_original_frozen_copy(monkeypatch):
    value, session, *_ = graph(monkeypatch)
    monkeypatch.setattr(
        registered_signal_contract,
        "load_registered_signal",
        lambda *_a, **_k: SimpleNamespace(provenance={"registered_observation": {"id": "f" * 64}}),
    )
    with pytest.raises(inputs.InputRejected, match="REGISTERED_PROVENANCE_INVALID"):
        with enter(session, value):
            pytest.fail("provider installed")


@pytest.mark.parametrize(
    "model,key,bad",
    [
        (BarRevision, "close", Decimal("101")),
        (BarRevision, "price_basis", "adjusted"),
        (BarRevision, "volume", Decimal("1")),
        (BarRevision, "turnover", Decimal("1")),
        (BarRevision, "raw_hash", "f" * 64),
        (BarRevision, "content_hash", "f" * 64),
        (BarRevision, "source_id", "old-D-source"),
        (DataSnapshot, "input_hash", "f" * 64),
        (DataSnapshot, "quality", {"status": "valid", "sample_count": 2}),
        (Observation, "kind", "formal"),
        (Observation, "status", "valid"),
        (Observation, "observed_at", NOW + timedelta(seconds=1)),
        (CalendarSnapshot, "verified", 1),
        (CalendarSnapshot, "sessions", []),
        (StrategyVersion, "code_hash", "f" * 64),
    ],
)
def test_exact_original_c_raw_publication_is_required(monkeypatch, model, key, bad):
    value, session, *_ = graph(monkeypatch)
    publication = value["valuation"]["price_publication"]
    identifier = {
        BarRevision: publication["bar_id"],
        DataSnapshot: publication["snapshot_id"],
        Observation: publication["observation_id"],
        StrategyVersion: original_fixture.pipeline.STRATEGY_ID,
        CalendarSnapshot: session.rows[(DataSnapshot, publication["snapshot_id"])].calendar_id,
    }[model]
    setattr(session.rows[(model, identifier)], key, bad)
    with pytest.raises(inputs.InputRejected):
        with enter(session, value):
            pytest.fail("provider installed")


def test_exact_raw_snapshot_membership_and_receipt_time_are_not_rebuilt(monkeypatch):
    value, session, *_ = graph(monkeypatch)
    session.members = [(0, "f" * 64)]
    with pytest.raises(inputs.InputRejected, match="PRICE_PUBLICATION_INVALID"):
        with enter(session, value):
            pytest.fail("provider installed")


@pytest.mark.parametrize("time_name", ["next_close", "formal"])
def test_original_window_expiry_or_pre_receipt_time_does_not_retime_inputs(monkeypatch, time_name):
    value, session, *_ = graph(monkeypatch)
    when = original_fixture.chain._stamp(value["chain"]["synthetic_times"][time_name])
    with pytest.raises(inputs.InputRejected, match="WINDOW_EXPIRED"):
        with enter(session, value, when):
            pytest.fail("provider installed")


def test_unknown_validation_error_is_closed_and_does_not_leak_raw_details(monkeypatch):
    value, session, *_ = graph(monkeypatch)
    raw = "postgresql://private-password@host/db SELECT secret"
    session.execute = lambda *_a: (_ for _ in ()).throw(RuntimeError(raw))
    with pytest.raises(inputs.InputRejected) as error:
        with enter(session, value):
            pytest.fail("provider installed")
    assert str(error.value) == "CURRENT_REPORT_RESTORE_INPUT_VALIDATION_FAILED"
    assert raw not in repr(error.value) and raw not in vars(error.value).values()


def test_worker_error_is_not_relabelled_as_input_error_and_providers_restore(monkeypatch):
    value, session, *_ = graph(monkeypatch)
    original = corporate_sources.PROVIDERS
    marker = RuntimeError("test-owned unknown exit")
    with pytest.raises(RuntimeError) as error:
        with enter(session, value):
            raise marker
    assert error.value is marker and corporate_sources.PROVIDERS is original


def test_import_and_runtime_patch_scope_have_no_writer_clock_or_process_entry():
    tree = ast.parse(inspect.getsource(inputs))
    forbidden = {
        "create_engine",
        "create_database_engine",
        "Popen",
        "connect",
        "commit",
        "flush",
        "execute_run",
        "prepare_submitted",
        "refresh",
        "main",
        "historical_clock",
        "_guard",
        "retained",
    }
    calls = {
        node.func.attr if isinstance(node.func, ast.Attribute) else node.func.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, (ast.Attribute, ast.Name))
    }
    assert not calls & forbidden
    patched = [
        node.args[1].value
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "object"
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "patch"
    ]
    assert patched == [
        "PROVIDERS",
        "TRUSTED_REGISTRY",
        "FINALIZATION_APPROVALS",
        "PROVIDERS",
        "TRUSTED_REGISTRY",
    ]
