"""Opt-in real history admission in a dedicated TEST transaction, never an API/Worker proof."""

import os

import pytest
from resume_account_fixtures import key, seed
from sqlalchemy import event
from test_execution_accounts_postgres import counts, database, workspace

from laicai.execution import account_views, accounts, resume_commands, resume_gate

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.environ.get("LAICAI_RESUME_COMMAND_PG") != "1",
        reason="Explicit LAICAI_RESUME_COMMAND_PG=1 and a dedicated TEST database required",
    ),
]
__all__ = ["database", "workspace"]


def accepted(workspace, monkeypatch):
    item = seed(workspace, monkeypatch)
    checked = account_views.resume_check(workspace, item.account_id, scope="fixture")
    assert checked["status"] == "ready"
    command = key()
    response = accounts.resume_account(
        workspace,
        item.account_id,
        expected_revision=checked["revision"],
        check_id=checked["check_id"],
        key=command,
        test_scope=True,
    )
    return item, checked, command, response


def read(workspace, item, checked, command, **changes):
    values = {
        "key": command,
        "scope": "fixture",
        "expected_revision": checked["revision"],
        "check_id": checked["check_id"],
    }
    values.update(changes)
    return resume_commands.load(workspace, item.account_id, **values)


def test_real_original_receipt_after_later_pause_reads_without_locks_or_mutations(
    workspace, monkeypatch
):
    item, checked, command, response = accepted(workspace, monkeypatch)
    accounts.set_state(
        workspace,
        item.account_id,
        state="paused",
        expected_revision=response["revision"],
        key=key(),
        test_scope=True,
    )
    baseline = counts(workspace, item.account_id)
    statements = []

    def guard(_connection, _cursor, statement, *_args):
        normalized = " ".join(statement.upper().split())
        statements.append(normalized)
        assert normalized.startswith("SELECT ")
        assert "FOR UPDATE" not in normalized and "FOR SHARE" not in normalized

    # Source withdrawal does not turn a historical read into a fresh resume check.
    monkeypatch.setattr(resume_gate, "PROVIDERS", {})
    connection = workspace.connection()
    event.listen(connection, "before_cursor_execute", guard)
    try:
        receipt = read(workspace, item, checked, command)
        assert receipt["status"] == "found"
        assert receipt["result"]["revision"] == response["revision"]
        assert receipt["result"]["state_hash"] == response["state_hash"]
        assert receipt["result"]["processed_at"] == response["processed_at"]
        assert any("SIMULATION_FACTS" in statement for statement in statements)
        assert any("SIMULATION_COMMANDS" in statement for statement in statements)
        assert not workspace.new and not workspace.dirty and not workspace.deleted
    finally:
        event.remove(connection, "before_cursor_execute", guard)
    assert counts(workspace, item.account_id) == baseline
    assert (
        accounts.read_account(workspace, item.account_id, test_scope=True)["desired_state"]
        == "paused"
    )


def test_real_wrong_original_check_or_revision_never_resolves_a_saved_key(workspace, monkeypatch):
    item, checked, command, _response = accepted(workspace, monkeypatch)
    baseline = counts(workspace, item.account_id)
    for changes in ({"check_id": "f" * 64}, {"expected_revision": checked["revision"] + 1}):
        with pytest.raises(accounts.AccountConflict, match="RESUME_COMMAND_BINDING_MISMATCH"):
            read(workspace, item, checked, command, **changes)
    assert counts(workspace, item.account_id) == baseline


def test_real_absent_key_only_reports_snapshot_absence(workspace, monkeypatch):
    item, checked, _command, _response = accepted(workspace, monkeypatch)
    baseline = counts(workspace, item.account_id)
    receipt = read(workspace, item, checked, key())
    assert receipt["status"] == "not_found" and receipt["result"] is None
    assert counts(workspace, item.account_id) == baseline
