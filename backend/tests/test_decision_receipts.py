"""Pure storage-boundary checks; no database, network, worker, or financial writes."""

from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace

import pytest
from test_decision_receipt_contract import valid_receipt

from laicai.execution import decision_receipts as receipts
from laicai.execution import replay
from laicai.execution.models import SimulationCommand
from laicai.platform.models import ResearchAttempt, ResearchRun
from laicai.research.strategies.models import StrategyRelease


class SourceSession:
    def __init__(self, item):
        self.objects = dict(item.env.session.objects)
        self.objects[StrategyRelease, item.env.release.id] = item.env.release
        self.members = list(enumerate(item.env.bars))
        self.gets = []

    def get(self, model, key):
        assert model not in (ResearchRun, ResearchAttempt), "mutable jobs are not history evidence"
        self.gets.append((model, key))
        return self.objects.get((model, key))

    def execute(self, statement):
        assert "ORDER BY snapshot_bars.position" in str(statement)
        return self.members


def source_row(item):
    return SimpleNamespace(
        release_id=item.env.release.id,
        instrument_id=item.env.snapshot.instrument_id,
        binding=item.binding,
    )


def test_source_binding_uses_the_original_immutable_rows_not_mutable_jobs():
    item = valid_receipt()
    session = SourceSession(item)
    item.env.run.status = "failed"
    item.env.receipt.status = "failed"
    receipts._source_binding(session, source_row(item), item.payload)
    assert len(session.gets) == 5


@pytest.mark.parametrize(
    "change",
    ["missing", "bar_order", "bar_ids", "reference_close", "snapshot_hash", "source_time", "seal"],
)
def test_source_binding_does_not_accept_self_asserted_or_reordered_evidence(change):
    item = valid_receipt()
    session = SourceSession(item)
    provenance = item.payload["plan"]["provenance"]
    if change == "missing":
        session.objects.pop((StrategyRelease, item.env.release.id))
    elif change == "bar_order":
        session.members.reverse()
    elif change == "bar_ids":
        provenance["bar_ids"] = list(reversed(provenance["bar_ids"]))
    elif change == "reference_close":
        provenance["planning"]["reference_close"] = "0.01"
    elif change == "snapshot_hash":
        provenance["snapshot_input_hash"] = "0" * 64
    elif change == "source_time":
        provenance["source_observed_at"] = replay.encode(
            item.env.source.observed_at + timedelta(seconds=1)
        )
    else:
        provenance["registered_observation"]["explanation"] += " modified"
    with pytest.raises(receipts.DecisionReceiptStorageRejected, match="DECISION_RECEIPT_INVALID"):
        receipts._source_binding(session, source_row(item), item.payload)


def command_for(payload, offset=timedelta()):
    at = replay._timestamp(payload["consumed_at"]) + offset
    return SimpleNamespace(
        account_id=payload["account_id"],
        operation="submit",
        request_hash=replay.digest(
            {
                "operation": "submit",
                "request": {
                    "account_id": payload["account_id"],
                    "window_id": payload["window"]["id"],
                    "test_scope": True,
                },
            }
        ),
        response={
            "id": payload["account_id"],
            "revision": payload["account_revision"],
            "state_hash": payload["state_hash"],
            "binding_hash": payload["binding_hash"],
            "processed_at": replay.encode(at),
        },
        created_at=at,
    )


class CommandSession:
    def __init__(self, command, key):
        self.command, self.key = command, key

    def get(self, model, key):
        assert model is SimulationCommand and key == self.key
        return self.command


@pytest.mark.parametrize("milliseconds", [0, 1, 10])
def test_command_can_complete_after_consumption_under_a_real_advancing_clock(milliseconds):
    payload = valid_receipt().payload
    command = command_for(payload, timedelta(milliseconds=milliseconds))
    receipts._command_binding(CommandSession(command, payload["command_key"]), payload)


@pytest.mark.parametrize(
    "change",
    [
        "missing",
        "account",
        "operation",
        "request",
        "revision",
        "hash",
        "before",
        "response_time",
        "window",
        "registered",
        "readiness",
    ],
)
def test_command_identity_and_all_three_original_deadlines_are_required(change):
    payload = valid_receipt().payload
    command = command_for(payload)
    if change == "missing":
        command = None
    elif change == "account":
        command.account_id = "other"
    elif change == "operation":
        command.operation = "pause"
    elif change == "request":
        command.request_hash = "0" * 64
    elif change == "revision":
        command.response["revision"] += 1
    elif change == "hash":
        command.response["state_hash"] = "0" * 64
    elif change == "before":
        command.created_at -= timedelta(microseconds=1)
        command.response["processed_at"] = replay.encode(command.created_at)
    elif change == "response_time":
        command.response["processed_at"] = replay.encode(
            command.created_at + timedelta(microseconds=1)
        )
    else:
        target = {
            "window": payload["window"],
            "registered": payload["plan"]["provenance"]["registered_observation"],
            "readiness": payload["readiness_proof"],
        }[change]
        target["window_end" if change == "window" else "valid_until"] = replay.encode(
            command.created_at
        )
    with pytest.raises(receipts.DecisionReceiptStorageRejected, match="DECISION_RECEIPT_INVALID"):
        receipts._command_binding(CommandSession(command, payload["command_key"]), payload)


def test_resume_epoch_must_be_the_latest_original_resume_fact():
    item = valid_receipt()
    payload = deepcopy(item.payload)
    epoch = SimpleNamespace(
        id=payload["window"]["resume_fact_id"],
        operation="resume",
        payload={"proof": {"calendar": payload["plan"]["calendar"]}},
        processed_at=item.env.resumed,
    )
    row = SimpleNamespace(
        id=payload["account_id"], release_id=item.env.release.id, binding=item.binding
    )
    receipts._resume_binding(payload, row, [epoch])
    with pytest.raises(receipts.DecisionReceiptStorageRejected):
        receipts._resume_binding(
            payload, row, [epoch, SimpleNamespace(operation="resume", id="f" * 64)]
        )
    payload["window"]["window_end"] = payload["window"]["opens_at"]
    with pytest.raises(receipts.DecisionReceiptStorageRejected):
        receipts._resume_binding(payload, row, [epoch])
