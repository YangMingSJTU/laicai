"""Independent source projection regressions; synthetic rows, no persistence."""

from contextlib import nullcontext
from copy import deepcopy
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace as NS

import pytest
from test_operation_audit_contract import ID, RELEASE, payload

from laicai.execution import kernel
from laicai.execution.models import SimulationAccount, SimulationCommand, SimulationFact
from laicai.platform import operation_audit_contract as contract
from laicai.platform import operation_audit_sources as sources
from laicai.research.strategies.models import StrategyCommand, StrategyRelease

NOW = datetime(2026, 10, 27, 1, 2, 3, 123456, tzinfo=UTC)
HIDDEN = "00000000-0000-0000-0000-000000000003"


def test_pg_case_uses_a_legal_transition_from_the_actual_created_kernel_state():
    from test_operation_audit_pg import POST_CREATE_STATE

    account = kernel.Account(ID, "CNY", Decimal("100000"), NOW, desired_state="created")
    with pytest.raises(ValueError, match="must be activated"):
        kernel.set_desired_state(account, "paused", NOW, "owned-pg-regression-pause")
    stopped = kernel.set_desired_state(account, POST_CREATE_STATE, NOW, "owned-pg-regression-stop")
    assert stopped.desired_state == "stopped"
    assert account.desired_state == "created" and not account.events


def strategy_command(operation="create"):
    response = {
        "id": ID,
        "revision": 1,
        "config": {"instrument_ids": ["TEST:ONE"]},
        "origin_release_id": None,
    }
    return NS(
        key="private-source-key",
        operation=operation,
        request_hash="f" * 64,
        created_at=NOW,
        response=response,
    )


def account_context(operation="open", *, role="strategy"):
    identifier = ID if role == "strategy" else HIDDEN
    response = {
        "id": identifier,
        "role": role,
        "data_mode": "fixture",
        "release_id": RELEASE,
        "instrument_id": "TEST:ONE",
        "currency": "CNY",
        "binding_hash": "a" * 64,
        "processed_at": contract.utc_text(NOW),
        "revision": 0 if operation == "open" else 3,
        "state_hash": "b" * 64,
    }
    command = NS(
        key="private-account-command",
        operation=operation,
        request_hash="f" * 64,
        account_id=identifier,
        created_at=NOW,
        response=response,
    )
    account = NS(
        id=identifier,
        role=role,
        data_mode="fixture",
        release_id=RELEASE,
        instrument_id="TEST:ONE",
        currency="CNY",
        binding_hash="a" * 64,
        binding={"pair_id": "c" * 64},
        created_at=NOW,
    )
    fact = NS(
        command_key=command.key,
        account_id=identifier,
        operation=operation,
        sequence=3,
        result_hash="b" * 64,
        processed_at=NOW,
    )
    return command, account, fact


def test_validate_records_result_saved_even_when_it_failed():
    command = strategy_command("validate")
    command.response["validation"] = {"passed": False, "checked_revision": 1}
    result = sources.project_strategy(command)
    assert result["reason"] == "validation_result_saved"
    assert result["before_version"] is None
    assert "passed" not in result and "validation" not in result


@pytest.mark.parametrize("operation", ["update", "validate", "instance", "visibility"])
def test_strategy_projection_uses_original_result_and_does_not_invent_before(operation):
    command = strategy_command(operation)
    command.response.update(
        revision=8,
        validation={"passed": True, "checked_revision": 8},
        release_id=RELEASE,
        desired_state="paused",
        archived=False,
    )
    release = NS(id=RELEASE, config=command.response["config"])
    result = sources.project_strategy(command, release=release)
    assert result["after_version"]["value"] == 8 and result["before_version"] is None


def test_copy_and_publish_use_actual_original_cross_object_versions():
    command = strategy_command("copy")
    command.response["origin_release_id"] = RELEASE
    release = NS(id=RELEASE, config=command.response["config"], version=4)
    assert sources.project_strategy(command, release=release)["before_version"] == {
        "kind": "release_version",
        "object_id": RELEASE,
        "value": 4,
    }
    command.operation = "publish"
    command.response.update(id=RELEASE, draft_id=ID, draft_revision=9, version=4)
    release.draft_id, release.draft_revision = ID, 9
    assert sources.project_strategy(command, release=release)["before_version"] == {
        "kind": "draft_revision",
        "object_id": ID,
        "value": 9,
    }


@pytest.mark.parametrize(
    "operation", ["open", "submit", "cancel", "state", "archive", "confirm", "resume", "action"]
)
def test_all_account_sources_bind_command_and_original_fact_without_previous_guess(operation):
    command, account, fact = account_context(operation)
    result = sources.project_account(command, account=account, fact=fact)
    assert result["action"] == "account." + operation and result["before_version"] is None
    assert result["object"]["id"] == ID


def test_hidden_benchmark_only_exposes_original_pairs_visible_strategy():
    command, account, fact = account_context("submit", role="benchmark")
    _, strategy, _ = account_context()
    pair = NS(id="c" * 64, benchmark_account_id=HIDDEN, strategy_account_id=ID)
    result = sources.project_account(
        command, account=account, fact=fact, pair=pair, strategy_account=strategy
    )
    assert result["object"] == {"kind": "benchmark", "id": ID}
    assert result["after_version"]["kind"] == "benchmark_revision"
    assert HIDDEN not in contract.canonical(result)
    pair.strategy_account_id = RELEASE
    with pytest.raises(contract.OperationAuditRejected):
        sources.project_account(
            command, account=account, fact=fact, pair=pair, strategy_account=strategy
        )


@pytest.mark.parametrize(
    "field,value",
    [("revision", True), ("data_mode", "real"), ("binding_hash", "f" * 64), ("id", RELEASE)],
)
def test_resealed_account_projection_does_not_accept_wrong_original_source(field, value):
    command, account, fact = account_context("state")
    command.response[field] = value
    with pytest.raises(contract.OperationAuditRejected):
        sources.project_account(command, account=account, fact=fact)


class Session:
    no_autoflush = nullcontext()
    new, dirty, deleted = (), (), ()

    def __init__(self, command, account=None, fact=None):
        self.command, self.account, self.fact = command, account, fact

    def get(self, model, identifier):
        if model in (StrategyCommand, SimulationCommand):
            return self.command if identifier == self.command.key else None
        if model is SimulationAccount:
            return self.account
        if model is StrategyRelease:
            return None
        raise AssertionError("unexpected_source_query")

    def scalar(self, statement):
        assert SimulationFact.__tablename__ in str(statement)
        return self.fact


def saved_strategy():
    command = strategy_command()
    value = payload(**sources.project_strategy(command))
    row = NS(
        id=contract.record_id(value),
        ordinal=value["ordinal"],
        scope=value["scope"],
        source_ref=value["source_ref"],
        source_digest=sources.source_digest("strategy_commands", command),
        strategy_command_key=command.key,
        simulation_command_key=None,
        occurred_at=NOW,
        recorded_at=NOW,
        payload=value,
    )
    return Session(command), row


def test_complete_row_digest_and_all_original_source_bytes_rechecked():
    session, row = saved_strategy()
    assert sources.record_from_row(session, row).id == row.id
    session.command.response["private_nonprojected_field"] = "different-original"
    with pytest.raises(contract.OperationAuditRejected):
        sources.record_from_row(session, row)


@pytest.mark.parametrize(
    "field,value",
    [("ordinal", True), ("scope", "real"), ("source_ref", "f" * 64), ("source_digest", "f" * 64)],
)
def test_row_columns_cannot_disagree_with_original_payload(field, value):
    session, row = saved_strategy()
    setattr(row, field, value)
    with pytest.raises(contract.OperationAuditRejected):
        sources.record_from_row(session, row)


def test_resealed_public_payload_cannot_relabel_original_command_action():
    session, row = saved_strategy()
    row.payload = deepcopy(row.payload)
    row.payload["action"] = "strategy.update"
    row.payload["after_version"]["value"] = 2
    row.id = contract.record_id(row.payload)
    with pytest.raises(contract.OperationAuditRejected):
        sources.record_from_row(session, row)
