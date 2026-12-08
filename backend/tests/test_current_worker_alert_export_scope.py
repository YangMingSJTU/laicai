"""Export scope only; detached loaders/financial validators, real export code.

The existing hidden-benchmark submission provenance is copied unchanged. This
does not claim a new ledger replay or native Worker acceptance.
"""

import hashlib
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import current_worker_alert_checks as checks
import pytest
from test_account_exports import statement
from test_confirmation_source_results_fixtures import fixture_benchmark

from laicai.execution import account_exports, kernel, replay
from laicai.execution.corporate_models import SimulationActionEvidence
from laicai.execution.models import (
    SimulationAccount,
    SimulationCommand,
    SimulationConfirmationAttempt,
    SimulationConfirmationRun,
    SimulationFact,
)

START = datetime(2026, 10, 24, tzinfo=UTC)


@pytest.fixture
def export_scope(monkeypatch):
    original_document = account_exports.document
    hidden = deepcopy(fixture_benchmark().submit_fact.payload["provenance"])
    assert "snapshot_id" not in hidden
    descriptor = {
        "chain": {"prepared_accounts": {role: {"revision": 1} for role in checks.partial.ROLES}},
        "corporate": {
            "supplied": {"evidence": {"proof": {"id": "frozen-original"}}},
            "registry": {},
            "finalization_approvals": {},
        },
    }
    loaded, called, documents, names = {}, [], [], []
    stores = {
        model: []
        for model in (
            SimulationConfirmationRun,
            SimulationConfirmationAttempt,
            SimulationCommand,
            SimulationActionEvidence,
        )
    }
    for role in checks.partial.ROLES:
        summary, rebuilt, _ = statement()
        projection = kernel.project(rebuilt)
        summary.update(
            id=role,
            role=role,
            revision=6,
            cash=replay.encode(projection.cash),
            fees=replay.encode(projection.fees),
            frozen_cash=replay.encode(projection.frozen),
            available_cash=replay.encode(projection.available_cash),
            positions=[],
        )
        row = SimulationAccount(id=role, role=role, revision=6)
        receipt_id = replay.digest({"role": role, "receipt": "original"})
        receipt = SimulationActionEvidence(
            id=receipt_id,
            account_id=role,
            payload=deepcopy(descriptor["corporate"]),
            recorded_at=START,
        )
        stores[SimulationActionEvidence].append(receipt)
        reference = {
            "id": receipt_id,
            "source_id": "TEST:original-corporate",
            "input_hash": "a" * 64,
            "recorded_at": replay.encode(START),
        }
        provenance = (
            hidden
            if role == "benchmark"
            else {
                "snapshot_id": "b" * 64,
                "calendar_id": "c" * 64,
                "observation_id": "d" * 64,
            }
        )
        facts = []
        for sequence, operation in enumerate(
            ("submit", "confirm", "action", "action", "action", "action"), 1
        ):
            at = START + timedelta(seconds=sequence)
            payload = (
                {"provenance": deepcopy(provenance), "request": {"submitted_at": replay.encode(at)}}
                if operation == "submit"
                else {
                    "receipt": deepcopy(reference) if operation == "action" else None,
                }
            )
            facts.append(
                SimulationFact(
                    id=replay.digest({"role": role, "sequence": sequence}),
                    account_id=role,
                    sequence=sequence,
                    operation=operation,
                    processed_at=at,
                    recorded_at=at,
                    event_id=f"TEST:{role}:{sequence}",
                    payload=payload,
                    payload_hash=replay.digest(payload),
                    previous_hash="e" * 64,
                    result_hash="f" * 64,
                )
            )
        run_id = str(uuid4())
        order_id = replay.digest({"role": role, "order": "original"})
        descriptor["chain"][f"{role}_order_id"] = order_id
        stores[SimulationConfirmationRun].append(
            SimulationConfirmationRun(id=run_id, account_id=role)
        )
        stores[SimulationConfirmationAttempt].append(
            SimulationConfirmationAttempt(run_id=run_id, number=1)
        )
        stores[SimulationCommand].append(
            SimulationCommand(
                key=f"confirm:{run_id}:{2 if role == 'strategy' else 1}",
                operation="confirm",
                account_id=role,
                request_hash="a" * 64,
                response={},
                created_at=START,
            )
        )
        loaded[role] = row, rebuilt, facts, summary

    class Session:
        def get(self, model, identifier):
            return next((row for row in stores[model] if row.id == identifier), None)

        def scalars(self, query):
            model = query.column_descriptions[0]["entity"]
            expected = next(iter(query.compile().params.values()))
            field = "run_id" if model is SimulationConfirmationAttempt else "account_id"
            rows = [row for row in stores[model] if getattr(row, field) == expected]
            return SimpleNamespace(all=lambda: rows)

    session = Session()

    def read_verified(_session, chain, role):
        assert _session is session and chain is descriptor["chain"]
        called.append(("read_verified", role))
        return loaded[role]

    monkeypatch.setattr(checks.partial.common, "_read_verified", read_verified)
    for validator in (
        "validate_amounts",
        "validate_partial_events",
        "validate_dividend_events",
        "validate_split_event",
    ):

        def validate(_account, role, _context, validator=validator):
            called.append((validator, role))

        monkeypatch.setattr(checks.partial, validator, validate)

    def action_facts(facts, chain, **options):
        assert chain is descriptor["chain"]
        assert options["receipt_proof"] is descriptor["corporate"]["supplied"]["evidence"]["proof"]
        called.append(("validate_action_facts", facts[0].account_id))

    def confirmation(run, attempts, chain, role, **_options):
        assert len(attempts) == 1 and chain is descriptor["chain"]
        called.append(("confirmation", role))
        return f"confirm:{run['id']}:{2 if role == 'strategy' else 1}"

    def name(_session, row):
        names.append(row.role)
        return f"TEST {row.role}"

    def document(summary, rebuilt, facts):
        documents.append(summary["role"])
        return original_document(summary, rebuilt, facts)

    monkeypatch.setattr(checks.partial, "validate_action_facts", action_facts)
    monkeypatch.setattr(checks, "confirmation", confirmation)
    monkeypatch.setattr(checks.account_views, "_name", name)
    monkeypatch.setattr(checks.account_exports, "document", document)
    return SimpleNamespace(
        session=session,
        descriptor=descriptor,
        loaded=loaded,
        called=called,
        documents=documents,
        names=names,
        original_document=original_document,
        original_hidden=deepcopy(hidden),
    )


def test_hidden_benchmark_retains_its_own_provenance_without_strategy_export(export_scope):
    item = export_scope
    before = deepcopy(item.loaded["benchmark"][2][0].payload)
    result = checks.financial(item.session, item.descriptor, started_at=START)
    assert set(result) == {"strategy", "benchmark"}
    assert "export_hashes" not in result["benchmark"]
    assert item.documents == item.names == ["strategy"]
    assert item.loaded["benchmark"][2][0].payload == before
    assert before["provenance"] == item.original_hidden
    assert "snapshot_id" not in before["provenance"]
    assert result["benchmark"]["facts"] == replay.encode(
        [checks.partial._columns(fact) for fact in item.loaded["benchmark"][2]]
    )
    assert result["benchmark"]["commands"][0]["operation"] == "confirm"
    assert len(result["benchmark"]["fact_receipts"]) == 1


def test_strategy_keeps_actual_lossless_json_csv_render_and_hash(export_scope):
    item = export_scope
    result = checks.financial(item.session, item.descriptor, started_at=START)
    _, rebuilt, facts, summary = item.loaded["strategy"]
    document = item.original_document({**summary, "name": "TEST strategy"}, rebuilt, facts)
    expected = {
        kind: hashlib.sha256(account_exports.render(document, kind).content).hexdigest()
        for kind in ("json", "csv")
    }
    assert result["strategy"]["export_hashes"] == expected
    assert len(set(expected.values())) == 2


def test_export_scope_does_not_skip_either_ledger_or_financial_check(export_scope):
    item = export_scope
    checks.financial(item.session, item.descriptor, started_at=START)
    for role in checks.partial.ROLES:
        for operation in (
            "read_verified",
            "validate_amounts",
            "validate_partial_events",
            "validate_dividend_events",
            "validate_split_event",
            "validate_action_facts",
            "confirmation",
        ):
            assert item.called.count((operation, role)) == 1


def test_benchmark_financial_failure_remains_fatal(export_scope, monkeypatch):
    def amounts(_account, role, _order):
        if role == "benchmark":
            raise checks.CheckRejected()

    monkeypatch.setattr(checks.partial, "validate_amounts", amounts)
    with pytest.raises(checks.CheckRejected):
        checks.financial(export_scope.session, export_scope.descriptor, started_at=START)


@pytest.mark.parametrize("kind", ["json", "csv"])
def test_strategy_export_failure_is_not_replaced_by_a_fake_hash(export_scope, monkeypatch, kind):
    original = account_exports.render

    def render(document, format):
        if format == kind:
            raise ValueError("FIXED_EXPORT_FAILURE")
        return original(document, format)

    monkeypatch.setattr(account_exports, "render", render)
    with pytest.raises(ValueError, match="^FIXED_EXPORT_FAILURE$"):
        checks.financial(export_scope.session, export_scope.descriptor, started_at=START)
