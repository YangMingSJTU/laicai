"""Independent source approval, temporal integrity and read-only adapter regression."""

from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from corporate_fixtures import drain, install, seed
from sqlalchemy import event, text
from test_execution_accounts_postgres import counts, database, workspace

from laicai.execution import accounts, readiness
from laicai.execution import corporate_sources as sources
from laicai.execution.models import SimulationAccount
from laicai.execution.resume_gate import registry_payload
from laicai.market.models import Instrument

pytestmark = pytest.mark.integration
__all__ = ["database", "workspace"]


def load(session, item):
    return sources.load(
        session, session.get(SimulationAccount, item.account_id), now=item.clock.now
    )


def approve_changed_input(item, monkeypatch, *, evidence=None, finals=None):
    """Test-only explicit authorization isolates structural checks from hash checks."""
    item.corporate_input = replace(
        item.corporate_input,
        evidence=item.corporate_input.evidence if evidence is None else evidence,
        finalizations=item.corporate_input.finalizations if finals is None else finals,
    )
    item.corporate_registry = replace(
        item.corporate_registry,
        approvals=tuple(
            replace(
                entry,
                normalized_payload_hash=readiness.evidence_digest(item.corporate_input.evidence),
            )
            for entry in item.corporate_registry.approvals
        ),
    )
    item.corporate_final_approvals = tuple(
        replace(entry, input_hash=sources.input_digest(item.corporate_input))
        for entry in item.corporate_final_approvals
    )
    monkeypatch.setattr(sources, "TRUSTED_REGISTRY", item.corporate_registry)
    monkeypatch.setattr(sources, "FINALIZATION_APPROVALS", item.corporate_final_approvals)


def change_proof(item, monkeypatch, **changes):
    evidence = item.corporate_input.evidence
    approve_changed_input(
        item, monkeypatch, evidence=replace(evidence, proof=replace(evidence.proof, **changes))
    )


def test_approved_source_load_is_write_free_and_preserves_exact_captured_policies(
    workspace, monkeypatch
):
    item = seed(workspace, monkeypatch)
    sql = []

    def capture(_conn, _cursor, statement, _parameters, _context, _many):
        sql.append(statement.strip().split()[0].upper())

    connection = workspace.get_bind()
    event.listen(connection, "before_cursor_execute", capture)
    try:
        supplied, payload = load(workspace, item)
    finally:
        event.remove(connection, "before_cursor_execute", capture)
    assert supplied == item.corporate_input and supplied is not item.corporate_input
    assert payload["supplied"] == registry_payload(supplied)
    assert payload["registry"] == registry_payload(item.corporate_registry)
    assert payload["finalization_approvals"] == registry_payload(item.corporate_final_approvals)
    assert not set(sql) & {"INSERT", "UPDATE", "DELETE"}


@pytest.mark.parametrize(
    "missing,code",
    [
        ("provider", "CORPORATE_EVIDENCE_MISSING"),
        ("registry", "SOURCE_NOT_APPROVED"),
        ("final_policy", "ACTION_FINALIZATION_NOT_APPROVED"),
        ("proof", "CORPORATE_INPUT_INVALID"),
        ("input", "CORPORATE_INPUT_INVALID"),
    ],
)
def test_missing_input_or_either_independent_policy_fails_closed(
    workspace, monkeypatch, missing, code
):
    item = seed(workspace, monkeypatch)
    if missing == "provider":
        monkeypatch.setattr(sources, "PROVIDERS", {})
    elif missing == "registry":
        monkeypatch.setattr(sources, "TRUSTED_REGISTRY", readiness.TrustedRegistry())
    elif missing == "final_policy":
        monkeypatch.setattr(sources, "FINALIZATION_APPROVALS", ())
    else:
        supplied = (
            None
            if missing == "input"
            else replace(
                item.corporate_input, evidence=replace(item.corporate_input.evidence, proof=None)
            )
        )
        monkeypatch.setattr(sources, "PROVIDERS", {item.instrument_id: lambda *_: supplied})
    with pytest.raises(sources.SourceRejected, match=code):
        load(workspace, item)


@pytest.mark.parametrize(
    "field,value",
    [
        ("instrument_id", "TEST:another"),
        ("venue", "XSHG"),
        ("currency", "USD"),
        ("data_mode", "real"),
    ],
)
def test_receipt_identity_cannot_be_relabelled_even_with_new_content_approval(
    workspace, monkeypatch, field, value
):
    item = seed(workspace, monkeypatch)
    change_proof(item, monkeypatch, **{field: value})
    with pytest.raises(sources.SourceRejected, match="IDENTITY_CURRENCY_OR_MODE_MISMATCH"):
        load(workspace, item)


@pytest.mark.parametrize("empty", [False, True])
def test_unproven_coverage_is_not_proven_absence_of_actions(workspace, monkeypatch, empty):
    item = seed(workspace, monkeypatch)
    if empty:
        item.actions = ()
        install(item, monkeypatch)
    change_proof(item, monkeypatch, complete=False)
    with pytest.raises(sources.SourceRejected, match="COVERAGE_UNPROVEN"):
        load(workspace, item)


def test_explicitly_approved_complete_empty_coverage_is_valid(workspace, monkeypatch):
    item = seed(workspace, monkeypatch)
    item.actions = ()
    install(item, monkeypatch)
    supplied, payload = load(workspace, item)
    assert supplied.evidence.events == () and supplied.finalizations == ()
    assert payload["actions"] == [] and payload["supplied"]["evidence"]["proof"]["complete"] is True


@pytest.mark.parametrize(
    "case,code",
    [
        ("future_recorded", "EVIDENCE_TIME_ORDER_INVALID"),
        ("publication_after_receipt", "EVIDENCE_TIME_ORDER_INVALID"),
        ("future_asof", "EVIDENCE_TIME_ORDER_INVALID"),
        ("missing_beginning", "COVERAGE_INCOMPLETE"),
        ("missing_end", "COVERAGE_INCOMPLETE"),
        ("stale", "EVIDENCE_STALE"),
        ("paid_access", "FREE_AUTOMATIC_SOURCE_REQUIRED"),
        ("integer_complete", "CORPORATE_INPUT_INVALID"),
    ],
)
def test_coverage_and_time_boundaries_are_checked_after_explicit_approval(
    workspace, monkeypatch, case, code
):
    item = seed(workspace, monkeypatch)
    row = workspace.get(SimulationAccount, item.account_id)
    now = item.clock.now
    changes = {
        "future_recorded": {"recorded_at": now + timedelta(seconds=1)},
        "publication_after_receipt": {"available_at": now},
        "future_asof": {"as_of": now},
        "missing_beginning": {"covered_from": row.created_at + timedelta(microseconds=1)},
        "missing_end": {"covered_through": now - timedelta(microseconds=1)},
        "stale": {"as_of": now - timedelta(days=31)},
        "paid_access": {"access_mode": "paid"},
        "integer_complete": {"complete": 1},
    }[case]
    change_proof(item, monkeypatch, **changes)
    with pytest.raises(sources.SourceRejected, match=code):
        load(workspace, item)


@pytest.mark.parametrize(
    "case,code",
    [
        ("missing", "KNOWN_EVENT_ADAPTATION_UNPROVEN"),
        ("wrong_hash", "KNOWN_CASE_NORMALIZATION_MISMATCH"),
        ("unapproved", "KNOWN_CASE_NOT_APPROVED"),
        ("future", "KNOWN_CASE_APPROVAL_NOT_YET_AVAILABLE"),
    ],
)
def test_actual_known_case_adaptation_is_required(workspace, monkeypatch, case, code):
    item = seed(workspace, monkeypatch)
    registry = item.corporate_registry
    if case == "missing":
        approve_changed_input(
            item, monkeypatch, evidence=replace(item.corporate_input.evidence, known_cases=())
        )
    else:
        cases = registry.known_cases
        if case == "unapproved":
            cases = ()
        elif case == "wrong_hash":
            cases = (replace(cases[0], expected_normalized_hash="f" * 64), *cases[1:])
        else:
            cases = (
                replace(cases[0], approved_at=item.clock.now + timedelta(seconds=1)),
                *cases[1:],
            )
        monkeypatch.setattr(sources, "TRUSTED_REGISTRY", replace(registry, known_cases=cases))
    with pytest.raises(sources.SourceRejected, match=code):
        load(workspace, item)


@pytest.mark.parametrize("policy", ["source", "finalization"])
@pytest.mark.parametrize(
    "change", ["scope", "future_approval", "expired", "duplicate", "full_hash"]
)
def test_both_policies_require_exact_identity_content_and_current_unique_approval(
    workspace, monkeypatch, policy, change
):
    item = seed(workspace, monkeypatch)
    source = policy == "source"
    entries = item.corporate_registry.approvals if source else item.corporate_final_approvals
    entry = entries[0]
    if change == "duplicate":
        entries = (entry, entry)
    else:
        changes = {
            "scope": {"currency": "USD"},
            "future_approval": {"approved_at": item.clock.now + timedelta(seconds=1)},
            "expired": {"valid_through": item.clock.now},
            "full_hash": {"normalized_payload_hash" if source else "input_hash": "f" * 64},
        }[change]
        entries = (replace(entry, **changes),)
    if source:
        monkeypatch.setattr(
            sources, "TRUSTED_REGISTRY", replace(item.corporate_registry, approvals=entries)
        )
    else:
        monkeypatch.setattr(sources, "FINALIZATION_APPROVALS", entries)
    with pytest.raises(sources.SourceRejected):
        load(workspace, item)


@pytest.mark.parametrize(
    "case,code",
    [
        ("missing", "ACTION_FINALIZATIONS_INCOMPLETE"),
        ("duplicate", "ACTION_FINALIZATION_INVALID"),
        ("terms", "ACTION_FINALIZATION_TERMS_MISMATCH"),
        ("not_final", "ACTION_TERMS_NOT_FINAL"),
        ("future_payment", "ACTION_PAYMENT_CONFIRMATION_INVALID"),
        ("premature_payment", "ACTION_PAYMENT_CONFIRMATION_INVALID"),
        ("split_payment", "ACTION_PAYMENT_CONFIRMATION_INVALID"),
    ],
)
def test_finalized_terms_and_payment_receipts_have_separate_strict_time_semantics(
    workspace, monkeypatch, case, code
):
    item = seed(workspace, monkeypatch, split=True)
    first, split = item.corporate_input.finalizations
    finals = (first, split)
    if case == "missing":
        finals = ()
    elif case == "duplicate":
        finals = (first, first)
    elif case == "terms":
        finals = (replace(first, terms_hash="f" * 64), split)
    elif case == "not_final":
        finals = (replace(first, finalized_at=item.clock.now), split)
    elif case == "future_payment":
        finals = (replace(first, payment_confirmed_at=item.clock.now + timedelta(seconds=1)), split)
    elif case == "premature_payment":
        finals = (
            replace(first, payment_confirmed_at=item.actions[0].pay_at - timedelta(seconds=1)),
            split,
        )
    else:
        finals = (first, replace(split, payment_confirmed_at=item.clock.now - timedelta(seconds=1)))
    approve_changed_input(item, monkeypatch, finals=finals)
    with pytest.raises(sources.SourceRejected, match=code):
        load(workspace, item)


def test_elapsed_planned_payment_date_cannot_become_spendable_cash(workspace, monkeypatch):
    item = seed(workspace, monkeypatch, paid=False)
    before = accounts.read_account(workspace, item.account_id, test_scope=True)
    supplied, payload = load(workspace, item)
    assert supplied.evidence.events[0].pay_at < item.clock.now
    assert payload["supplied"]["finalizations"][0]["payment_confirmed_at"] is None
    assert drain(workspace, item)["reason_code"] == "ACTION_PAYMENT_UNCONFIRMED"
    after = accounts.read_account(workspace, item.account_id, test_scope=True)
    assert after["cash"] == before["cash"] and after["available_cash"] == before["available_cash"]


@pytest.mark.parametrize("transaction_action", ["none", "commit", "rollback"])
def test_adapter_cannot_write_or_escape_readonly_transaction(
    workspace, monkeypatch, transaction_action
):
    item = seed(workspace, monkeypatch)
    identity = workspace.get(Instrument, item.instrument_id)
    original = identity.name
    before = counts(workspace, item.account_id)

    def provider(loader, context, now):
        if transaction_action != "none":
            getattr(loader, transaction_action)()
        loader.execute(
            text("UPDATE instruments SET name = :name WHERE id = :id"),
            {"name": "forbidden", "id": item.instrument_id},
        )
        return item.corporate_input

    monkeypatch.setattr(sources, "PROVIDERS", {item.instrument_id: provider})
    with pytest.raises(sources.SourceRejected, match="RESUME_PROVIDER_STORAGE_UNAVAILABLE"):
        load(workspace, item)
    workspace.refresh(identity)
    assert identity.name == original and workspace.scalar(text("SELECT 1")) == 1
    assert counts(workspace, item.account_id) == before


def test_context_and_returned_payload_do_not_share_mutable_state_with_adapter(
    workspace, monkeypatch
):
    item = seed(workspace, monkeypatch)
    row = workspace.get(SimulationAccount, item.account_id)
    before = deepcopy((row.binding, row.projection))
    seen = []

    def provider(loader, context, now):
        seen.append(loader.scalar(text("SHOW transaction_read_only")))
        loader.commit()
        seen.append(loader.scalar(text("SHOW transaction_read_only")))
        context.binding.clear()
        context.projection.clear()
        return item.corporate_input

    monkeypatch.setattr(sources, "PROVIDERS", {item.instrument_id: provider})
    supplied, payload = load(workspace, item)
    assert seen == ["on", "on"]
    assert (row.binding, row.projection) == before
    original_source = supplied.evidence.proof.source_id
    object.__setattr__(item.corporate_input.evidence.proof, "source_id", "mutated-after-return")
    assert supplied.evidence.proof.source_id == original_source
    assert payload["supplied"]["evidence"]["proof"]["source_id"] == original_source


@pytest.mark.parametrize("missing", ["source", "finalization", "both"])
def test_adapter_cannot_replace_global_registries_to_approve_its_current_response(
    workspace, monkeypatch, missing
):
    item = seed(workspace, monkeypatch)
    if missing in ("source", "both"):
        monkeypatch.setattr(sources, "TRUSTED_REGISTRY", readiness.TrustedRegistry())
    if missing in ("finalization", "both"):
        monkeypatch.setattr(sources, "FINALIZATION_APPROVALS", ())

    def provider(*_):
        monkeypatch.setattr(sources, "TRUSTED_REGISTRY", item.corporate_registry)
        monkeypatch.setattr(sources, "FINALIZATION_APPROVALS", item.corporate_final_approvals)
        return item.corporate_input

    monkeypatch.setattr(sources, "PROVIDERS", {item.instrument_id: provider})
    with pytest.raises(sources.SourceRejected):
        load(workspace, item)


def test_policy_capture_precedes_adapter_mutation_and_saved_policy_remains_original(
    workspace, monkeypatch
):
    item = seed(workspace, monkeypatch)
    expected = registry_payload(item.corporate_registry)
    expected_final = registry_payload(item.corporate_final_approvals)

    def provider(*_):
        object.__setattr__(item.corporate_registry, "approvals", ())
        object.__setattr__(item.corporate_final_approvals[0], "input_hash", "f" * 64)
        return item.corporate_input

    monkeypatch.setattr(sources, "PROVIDERS", {item.instrument_id: provider})
    _, payload = load(workspace, item)
    assert payload["registry"] == expected and payload["finalization_approvals"] == expected_final


def test_adapter_cannot_change_financial_terms_without_reapproval(workspace, monkeypatch):
    item = seed(workspace, monkeypatch)

    def provider(*_):
        action = replace(item.corporate_input.evidence.events[0], gross_per_share=Decimal("999"))
        return replace(
            item.corporate_input, evidence=replace(item.corporate_input.evidence, events=(action,))
        )

    monkeypatch.setattr(sources, "PROVIDERS", {item.instrument_id: provider})
    with pytest.raises(sources.SourceRejected, match="APPROVED_PAYLOAD_MISMATCH"):
        load(workspace, item)


@pytest.mark.parametrize("registry", [None, (), readiness.TrustedRegistry(approvals=(None,))])
def test_malformed_registry_fails_with_sanitized_code(workspace, monkeypatch, registry):
    item = seed(workspace, monkeypatch)
    monkeypatch.setattr(sources, "TRUSTED_REGISTRY", registry)
    with pytest.raises(sources.SourceRejected) as error:
        load(workspace, item)
    assert error.value.code == "CORPORATE_INPUT_INVALID"


@pytest.mark.parametrize("coded", [False, True])
def test_provider_exceptions_do_not_expose_sql_or_credentials(workspace, monkeypatch, coded):
    item = seed(workspace, monkeypatch)

    class PrivateError(RuntimeError):
        code = "postgresql://private:secret@host/db" if coded else None

    def provider(*_):
        raise PrivateError("SQL password=private-secret")

    monkeypatch.setattr(sources, "PROVIDERS", {item.instrument_id: provider})
    with pytest.raises(sources.SourceRejected) as error:
        load(workspace, item)
    assert error.value.code == "RESUME_PROVIDER_UNAVAILABLE"
    assert "private" not in str(error.value) and "secret" not in str(error.value)


@pytest.mark.parametrize("source_rejected", [False, True])
def test_invalid_policy_copy_failure_does_not_expose_foreign_exception_code(
    workspace, monkeypatch, source_rejected
):
    item = seed(workspace, monkeypatch)

    class PolicyFailure(RuntimeError):
        code = "postgresql://private:secret@host/db"

    class InvalidPolicy:
        def __deepcopy__(self, memo):
            if source_rejected:
                raise sources.SourceRejected("postgresql://private:secret@host/db")
            raise PolicyFailure("private registry details")

    monkeypatch.setattr(sources, "TRUSTED_REGISTRY", InvalidPolicy())
    with pytest.raises(sources.SourceRejected) as error:
        load(workspace, item)
    assert error.value.code == "CORPORATE_PROVIDER_UNAVAILABLE"
    assert "private" not in str(error.value) and "secret" not in str(error.value)


@pytest.mark.parametrize("value", [None, "2026-09-21", 1])
def test_proof_timestamp_requires_an_actual_aware_datetime(workspace, monkeypatch, value):
    item = seed(workspace, monkeypatch)
    supplied = replace(
        item.corporate_input,
        evidence=replace(
            item.corporate_input.evidence,
            proof=replace(item.corporate_input.evidence.proof, recorded_at=value),
        ),
    )
    monkeypatch.setattr(sources, "PROVIDERS", {item.instrument_id: lambda *_: supplied})
    with pytest.raises(sources.SourceRejected, match="CORPORATE_INPUT_INVALID"):
        load(workspace, item)


def test_naive_processing_clock_is_rejected_without_a_receipt(workspace, monkeypatch):
    item = seed(workspace, monkeypatch)
    with pytest.raises(sources.SourceRejected, match="CORPORATE_TIME_INVALID"):
        sources.load(
            workspace,
            workspace.get(SimulationAccount, item.account_id),
            now=item.clock.now.replace(tzinfo=None),
        )


@pytest.mark.parametrize(
    "case,code",
    [
        ("duplicate", "DUPLICATE_ACTION_ID"),
        ("unsupported", "ACTION_UNSUPPORTED"),
        ("capability_unproven", "ACTION_CAPABILITIES_UNPROVEN"),
    ],
)
def test_action_set_cannot_exceed_or_omit_approved_adapter_capabilities(
    workspace, monkeypatch, case, code
):
    item = seed(workspace, monkeypatch)
    if case == "capability_unproven":
        registry = item.corporate_registry
        monkeypatch.setattr(
            sources,
            "TRUSTED_REGISTRY",
            replace(
                registry, approvals=(replace(registry.approvals[0], required_action_kinds=()),)
            ),
        )
    else:
        original = item.corporate_input.evidence.events[0]
        events = (
            (original, original)
            if case == "duplicate"
            else (
                readiness.UnsupportedAction(
                    original.action_id,
                    original.instrument_id,
                    original.currency,
                    original.record_at,
                    original.available_at,
                    "merger",
                ),
            )
        )
        approve_changed_input(
            item,
            monkeypatch,
            evidence=replace(item.corporate_input.evidence, events=events),
        )
    with pytest.raises(sources.SourceRejected, match=code):
        load(workspace, item)


@pytest.mark.parametrize(
    "changes,code",
    [
        ({"data_mode": "real"}, "FIXTURE_TEST_DATABASE_REQUIRED"),
        ({"instrument_id": "REAL:identity"}, "FIXTURE_TEST_DATABASE_REQUIRED"),
        ({"currency": "USD"}, "FIXTURE_IDENTITY_REQUIRED"),
    ],
)
def test_account_identity_gate_runs_before_adapter(workspace, monkeypatch, changes, code):
    item = seed(workspace, monkeypatch)
    row = workspace.get(SimulationAccount, item.account_id)
    detached = SimpleNamespace(
        **{key: getattr(row, key) for key in ("instrument_id", "data_mode", "currency")}
    )
    for name, value in changes.items():
        setattr(detached, name, value)

    def forbidden(*_):
        pytest.fail("identity-invalid accounts must never invoke provider")

    monkeypatch.setattr(sources, "PROVIDERS", {item.instrument_id: forbidden})
    with pytest.raises(sources.SourceRejected, match=code):
        sources.load(workspace, detached, now=item.clock.now)
