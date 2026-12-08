"""Atomic no-trade receipts bound to immutable financial and research inputs.

The caller owns command/account locks and its transaction. Mutable scheduling and
research job rows are never evidence for a historical decision, and this module
does not import the account service or change balances, revisions, or exports.
"""

import re
from copy import deepcopy

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from laicai.execution import decision_jobs, kernel, replay, subjects
from laicai.execution.decision_receipt_contract import CONTRACT, validate_receipt
from laicai.execution.decision_receipt_models import SimulationDecisionReceipt
from laicai.execution.models import SimulationAccount, SimulationCommand, SimulationFact
from laicai.market.models import (
    BarRevision,
    CalendarSnapshot,
    DataSnapshot,
    Observation,
    SnapshotBar,
)
from laicai.research.strategies import observation_contract
from laicai.research.strategies.models import StrategyRelease
from laicai.research.strategies.observation_models import StrategyObservation
from laicai.research.strategies.schemas import StrategyConfig

WINDOW_FIELDS = (
    "id",
    "account_id",
    "resume_fact_id",
    "release_id",
    "decision_close",
    "window_start",
    "window_end",
    "opens_at",
    "execution_closes_at",
    "calendar_hash",
)


class DecisionReceiptStorageRejected(ValueError):
    def __init__(self, code="DECISION_RECEIPT_INVALID", status=409):
        self.code, self.status = code, status
        super().__init__(code)


def _reject(code="DECISION_RECEIPT_INVALID"):
    raise DecisionReceiptStorageRejected(code)


def _fact_dict(fact):
    return {
        name: replay.encode(getattr(fact, name))
        for name in (
            "sequence",
            "operation",
            "payload",
            "payload_hash",
            "processed_at",
            "event_id",
            "previous_hash",
            "result_hash",
            "events",
        )
    }


def _scope(session, row):
    try:
        subjects.require_account_subject(session, row)
    except subjects.SubjectRejected as error:
        _reject(error.code)
    if row.role != "strategy":
        _reject("DECISION_RECEIPT_INVALID")


def _prefix(row, facts, revision):
    if type(revision) is not int or revision < 1 or revision > len(facts):
        _reject()
    prefix = facts[:revision]
    if (
        replay.digest(row.binding) != row.binding_hash
        or any(fact.account_id != row.id for fact in prefix)
        or [fact.sequence for fact in prefix] != list(range(1, revision + 1))
        or any(
            fact.id != replay.digest({"account_id": row.id, **_fact_dict(fact)}) for fact in prefix
        )
    ):
        _reject()
    initial = kernel.Account(
        row.id,
        row.currency,
        row.initial_cash,
        row.created_at,
        desired_state=row.binding["initial_state"],
    )
    account = replay.replay(
        initial,
        (_fact_dict(fact) for fact in prefix),
        expected_mode=row.data_mode,
        expected_instrument_id=row.instrument_id,
    )
    return account, prefix


def _resume_binding(payload, row, prefix):
    epoch = next((fact for fact in reversed(prefix) if fact.operation == "resume"), None)
    window = payload["window"]
    if epoch is None or epoch.id != window["resume_fact_id"]:
        _reject()
    calendar_payload = epoch.payload["proof"]["calendar"]
    calendar = replay.decode_calendar(calendar_payload)
    close = replay._timestamp(window["decision_close"])
    decision = decision_jobs.window_values(
        calendar,
        StrategyConfig.model_validate(row.binding["config"]),
        replay.decode_rules(row.binding["rules"]),
        close,
    )
    expected = {
        "id": replay.digest({"account_id": row.id, "epoch": epoch.id, "decision_close": close}),
        "account_id": row.id,
        "resume_fact_id": epoch.id,
        "release_id": row.release_id,
        "decision_close": replay.encode(close),
        "calendar_hash": replay.digest(calendar_payload),
        **{name: replay.encode(value) for name, value in decision.items() if name != "closes_at"},
    }
    if window != expected or payload["plan"]["calendar"] != calendar_payload:
        _reject()
    registered = payload["plan"]["provenance"]["registered_observation"]
    if replay._timestamp(registered["resumed_at"]) != epoch.processed_at:
        _reject()


def _source_binding(session, row, payload):
    """Revalidate exact immutable inputs, never current instance/job status."""
    provenance = payload["plan"]["provenance"]
    frozen = provenance["registered_observation"]
    fact = session.get(StrategyObservation, frozen["id"])
    release = session.get(StrategyRelease, row.release_id)
    snapshot = session.get(DataSnapshot, provenance["snapshot_id"])
    source = session.get(Observation, provenance["observation_id"])
    calendar = session.get(CalendarSnapshot, provenance["calendar_id"])
    if any(item is None for item in (fact, release, snapshot, source, calendar)):
        _reject()
    members = list(
        session.execute(
            select(SnapshotBar.position, BarRevision)
            .join(BarRevision, BarRevision.id == SnapshotBar.bar_id)
            .where(SnapshotBar.snapshot_id == snapshot.id)
            .order_by(SnapshotBar.position)
        )
    )
    bars = [bar for _, bar in members]
    if (
        not bars
        or len(bars) > 5000
        or [position for position, _ in members] != list(range(len(bars)))
        or provenance["bar_ids"] != [bar.id for bar in bars]
        or provenance["bar_ids"] != frozen["input_refs"]["bar_ids"]
        or snapshot.input_hash != provenance["snapshot_input_hash"]
        or snapshot.calendar_id != calendar.id
        or source.snapshot_id != snapshot.id
        or source.input_hash != frozen["source_input_hash"]
        or source.observed_at != replay._timestamp(provenance["source_observed_at"])
        or snapshot.cutoff != replay._timestamp(provenance["input_cutoff"])
        or snapshot.instrument_id != row.instrument_id
        or release.config != row.binding["config"]
        or release.config_hash != row.binding["config_hash"]
        or release.code_hash != row.binding["strategy_code_hash"]
        or replay._decimal(provenance["planning"]["reference_close"]) != bars[-1].close
    ):
        _reject()
    prepared = observation_contract.prepare_observation(
        release, snapshot, source, calendar, bars, kind="formal", generated_at=fact.generated_at
    ).values()
    if any(getattr(fact, name) != value for name, value in prepared.items()):
        _reject()
    for name in (
        "id",
        "run_id",
        "attempt",
        "instance_revision",
        "release_id",
        "strategy_version_id",
        "snapshot_id",
        "source_observation_id",
        "kind",
        "data_mode",
        "status",
        "direction",
        "reason_code",
        "explanation",
        "metrics",
        "limitations",
        "input_refs",
        "input_hash",
        "config_hash",
        "code_hash",
        "contract_hash",
    ):
        if getattr(fact, name) != frozen[name]:
            _reject()
    if fact.decision_date.isoformat() != frozen["decision_date"]:
        _reject()
    for name in ("target_weight", "cash_weight"):
        if getattr(fact, name) != replay._decimal(frozen[name]):
            _reject()
    for name in ("generated_at", "recorded_at", "valid_until"):
        if getattr(fact, name) != replay._timestamp(frozen[name]):
            _reject()


def _command_binding(session, payload, *, expected_mode="fixture"):
    if type(expected_mode) is not str or expected_mode not in {"fixture", "real"}:
        _reject()
    command = session.get(SimulationCommand, payload["command_key"])
    if command is None or (
        command.account_id != payload["account_id"]
        or command.operation != "submit"
        or command.request_hash
        != replay.digest(
            {
                "operation": "submit",
                "request": {
                    "account_id": payload["account_id"],
                    "window_id": payload["window"]["id"],
                    "test_scope": expected_mode == "fixture",
                },
            }
        )
        or any(
            command.response.get(name) != value
            for name, value in {
                "id": payload["account_id"],
                "revision": payload["account_revision"],
                "state_hash": payload["state_hash"],
                "binding_hash": payload["binding_hash"],
            }.items()
        )
        or command.created_at != replay._timestamp(command.response["processed_at"])
        or command.created_at < replay._timestamp(payload["consumed_at"])
        or command.created_at
        >= min(
            replay._timestamp(payload["window"]["window_end"]),
            replay._timestamp(
                payload["plan"]["provenance"]["registered_observation"]["valid_until"]
            ),
            replay._timestamp(payload["readiness_proof"]["valid_until"]),
        )
    ):
        _reject()


def validate_stored(session, receipt, *, row, facts=None, verify_command=True):
    """Validate the full original financial prefix and indexed receipt identity."""
    try:
        with session.no_autoflush:
            _scope(session, row)
            if facts is None:
                facts = list(
                    session.scalars(
                        select(SimulationFact)
                        .where(SimulationFact.account_id == row.id)
                        .order_by(SimulationFact.sequence)
                    )
                )
            payload = receipt.payload
            account, prefix = _prefix(row, facts, payload["account_revision"])
            validate_receipt(
                payload, binding=row.binding, prefix_account=account, head_fact=prefix[-1]
            )
            expected = {
                "id": replay.digest(payload),
                "account_id": payload["account_id"],
                "window_id": payload["window"]["id"],
                "resume_fact_id": payload["window"]["resume_fact_id"],
                "release_id": payload["window"]["release_id"],
                "registered_observation_id": payload["plan"]["provenance"][
                    "registered_observation"
                ]["id"],
                "decision_close": replay._timestamp(payload["window"]["decision_close"]),
                "consumed_at": replay._timestamp(payload["consumed_at"]),
                "account_revision": payload["account_revision"],
                "head_fact_id": payload["head_fact_id"],
                "state_hash": payload["state_hash"],
            }
            if any(getattr(receipt, name) != value for name, value in expected.items()):
                _reject()
            _resume_binding(payload, row, prefix)
            # Every submit already is a financial decision receipt; never create a
            # second no-trade interpretation for the same decision close.
            if any(
                fact.operation == "submit"
                and fact.payload.get("provenance", {}).get("decision_close_at") is not None
                and replay._timestamp(fact.payload["provenance"]["decision_close_at"])
                == receipt.decision_close
                for fact in facts
            ):
                _reject("DECISION_RECEIPT_CONFLICT")
            _source_binding(session, row, payload)
            if verify_command:
                _command_binding(session, payload, expected_mode=row.data_mode)
            return receipt
    except DecisionReceiptStorageRejected:
        raise
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
        raise DecisionReceiptStorageRejected() from None


def find_no_trade(session, account_id, decision_close):
    with session.no_autoflush:
        receipt = session.scalar(
            select(SimulationDecisionReceipt).where(
                SimulationDecisionReceipt.account_id == account_id,
                SimulationDecisionReceipt.decision_close == decision_close,
            )
        )
        if receipt is None:
            return None
        row = session.get(SimulationAccount, account_id)
        if row is None:
            _reject()
        return validate_stored(session, receipt, row=row)


def record_no_trade(
    session, *, row, account, facts, window, plan, readiness_proof, consumed_at, key
):
    """Insert one receipt, with no money or account revision change and no commit."""
    if not isinstance(key, str) or re.fullmatch(r"[A-Za-z0-9_.:-]{8,128}", key) is None:
        _reject()
    if not facts or row.revision != len(facts) or row.state_hash != replay.account_hash(account):
        _reject()
    payload = replay.encode(
        {
            "contract": CONTRACT,
            "command_key": key,
            "account_id": row.id,
            "binding_hash": row.binding_hash,
            "account_revision": row.revision,
            "state_hash": row.state_hash,
            "head_fact_id": facts[-1].id,
            "window": {name: getattr(window, name) for name in WINDOW_FIELDS},
            "consumed_at": consumed_at,
            "plan": deepcopy(plan),
            "readiness_proof": deepcopy(readiness_proof),
        }
    )
    values = {
        "id": replay.digest(payload),
        "account_id": row.id,
        "window_id": window.id,
        "resume_fact_id": window.resume_fact_id,
        "release_id": row.release_id,
        "registered_observation_id": plan["provenance"]["registered_observation"]["id"],
        "decision_close": window.decision_close,
        "consumed_at": consumed_at,
        "account_revision": row.revision,
        "head_fact_id": facts[-1].id,
        "state_hash": row.state_hash,
        "payload": payload,
    }
    candidate = SimulationDecisionReceipt(**values)
    validate_stored(session, candidate, row=row, facts=facts, verify_command=False)
    session.execute(
        insert(SimulationDecisionReceipt)
        .values(**values)
        .on_conflict_do_nothing(
            index_elements=[
                SimulationDecisionReceipt.account_id,
                SimulationDecisionReceipt.decision_close,
            ]
        )
    )
    stored = session.scalar(
        select(SimulationDecisionReceipt).where(
            SimulationDecisionReceipt.account_id == row.id,
            SimulationDecisionReceipt.decision_close == window.decision_close,
        )
    )
    if stored is None or stored.id != candidate.id:
        _reject("DECISION_RECEIPT_CONFLICT")
    session.flush()
    return validate_stored(session, stored, row=row, facts=facts, verify_command=False)
