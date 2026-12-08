"""Read an original resume receipt without submitting or renewing any command."""

import re
from datetime import UTC, datetime
from typing import Literal, TypedDict
from uuid import UUID

from sqlalchemy.orm import Session

from laicai.execution import account_views, accounts, replay
from laicai.execution.models import SimulationAccount, SimulationCommand

MAX_EXPECTED_REVISION = 2_147_483_646
_HASH = re.compile(r"[0-9a-f]{64}")
_KEY = re.compile(r"[A-Za-z0-9_.:-]{8,128}")


class ResumeResult(TypedDict):
    fact_id: str
    revision: int
    state_hash: str
    binding_hash: str
    processed_at: str


class ResumeReceipt(TypedDict):
    contract: Literal["simulation-resume-command/v1"]
    account_id: str
    instrument_id: str
    data_mode: Literal["real", "fixture"]
    expected_revision: int
    check_id: str
    idempotency_key: str
    status: Literal["found", "not_found"]
    result: ResumeResult | None


def admit(account_id, *, key, scope, expected_revision, check_id):
    """Validate the original identity without coercion or accepting alternate spellings."""
    try:
        if (
            type(account_id) is not str
            or str(UUID(account_id)) != account_id
            or type(key) is not str
            or _KEY.fullmatch(key) is None
            or type(scope) is not str
            or scope not in {"real", "fixture"}
            or type(expected_revision) is not int
            or not 0 <= expected_revision <= MAX_EXPECTED_REVISION
            or type(check_id) is not str
            or _HASH.fullmatch(check_id) is None
        ):
            raise ValueError
    except (AttributeError, TypeError, ValueError):
        raise accounts.AccountConflict("INVALID_RESUME_COMMAND_QUERY", 422) from None


def _clean(session):
    # A read must not flush, expire, refresh or silently replace a caller's dirty objects.
    if session.new or session.dirty or session.deleted:
        raise accounts.AccountConflict("RESUME_COMMAND_UNAVAILABLE", 503)


def _instant(value):
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError
    return value.astimezone(UTC).isoformat(timespec="microseconds")


def load(
    session: Session,
    account_id: str,
    *,
    key: str,
    scope: str,
    expected_revision: int,
    check_id: str,
) -> ResumeReceipt:
    admit(
        account_id,
        key=key,
        scope=scope,
        expected_revision=expected_revision,
        check_id=check_id,
    )
    _clean(session)
    # The lifecycle helper accounts._row deliberately locks and refreshes. This read
    # uses its own fresh Session and never takes a financial lock or replaces an identity.
    row = session.get(SimulationAccount, account_id)
    if row is None:
        raise accounts.AccountConflict("ACCOUNT_NOT_FOUND", 404)
    # Historical read admission remains independent of today's execution/source opt-in.
    account_views.require_scope(session, scope, row)
    account_views.require_strategy(row)
    _, facts, _ = accounts._reconstruct(session, row)
    _clean(session)
    result: ResumeReceipt = {
        "contract": "simulation-resume-command/v1",
        "account_id": row.id,
        "instrument_id": row.instrument_id,
        "data_mode": row.data_mode,
        "expected_revision": expected_revision,
        "check_id": check_id,
        "idempotency_key": key,
        "status": "not_found",
        "result": None,
    }
    command = session.get(SimulationCommand, key)
    matching = [fact for fact in facts if fact.command_key == key]
    if command is None:
        if matching:
            raise accounts.AccountConflict("RESUME_COMMAND_INTEGRITY_INVALID")
        # An in-flight/uncommitted command is deliberately indistinguishable from absence.
        return result
    request_hash = replay.digest(
        {
            "operation": "resume",
            "request": {
                "account_id": account_id,
                "expected_revision": expected_revision,
                "check_id": check_id,
                "test_scope": scope == "fixture",
            },
        }
    )
    if (
        command.key != key
        or command.operation != "resume"
        or command.account_id != account_id
        or command.request_hash != request_hash
    ):
        raise accounts.AccountConflict("RESUME_COMMAND_BINDING_MISMATCH")
    try:
        if len(matching) != 1:
            raise ValueError
        fact = matching[0]
        at = _instant(fact.processed_at)
        response = command.response
        if (
            fact.account_id != account_id
            or fact.operation != "resume"
            or type(fact.sequence) is not int
            or fact.sequence != expected_revision + 1
            or type(fact.id) is not str
            or _HASH.fullmatch(fact.id) is None
            or type(fact.result_hash) is not str
            or _HASH.fullmatch(fact.result_hash) is None
            or fact.payload["check_id"] != check_id
            or type(fact.payload["proof"]["revision"]) is not int
            or fact.payload["proof"]["revision"] != expected_revision
            or type(response) is not dict
            or type(response.get("revision")) is not int
            or type(response.get("archived")) is not bool
            or _instant(command.created_at) != at
            or any(
                response.get(name) != expected
                for name, expected in {
                    "id": account_id,
                    "role": "strategy",
                    "release_id": row.release_id,
                    "instrument_id": row.instrument_id,
                    "currency": row.currency,
                    "data_mode": scope,
                    "revision": fact.sequence,
                    "desired_state": "running",
                    "archived": False,
                    "created_at": _instant(row.created_at),
                    "processed_at": at,
                    "initial_cash": replay.encode(row.initial_cash),
                    "state_hash": fact.result_hash,
                    "binding_hash": row.binding_hash,
                }.items()
            )
            or type(row.binding_hash) is not str
            or _HASH.fullmatch(row.binding_hash) is None
        ):
            raise ValueError
        result.update(
            status="found",
            result={
                "fact_id": fact.id,
                "revision": fact.sequence,
                "state_hash": fact.result_hash,
                "binding_hash": row.binding_hash,
                "processed_at": at,
            },
        )
        return result
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        raise accounts.AccountConflict("RESUME_COMMAND_INTEGRITY_INVALID") from None
