"""Strict, deterministic command replay for persisted forward-account facts.

The financial kernel deliberately projects balances only. These facts retain the
original requests, complete calendars and rules so replay also restores orders
and lifecycle state, without consulting newer market data or wall-clock time.
"""

import hashlib
import json
import re
from collections.abc import Iterable
from dataclasses import fields, is_dataclass
from datetime import UTC, datetime
from decimal import Decimal, DecimalException
from typing import Any

from laicai.execution import kernel


class ReplayError(ValueError):
    """A persisted command, its chronology or its integrity proof is invalid."""


_DECIMAL = re.compile(r"-?(?:0|[1-9]\d*)(?:\.\d+)?\Z", re.ASCII)
_TIME = re.compile(
    r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})\Z",
    re.ASCII,
)
_HASH = re.compile(r"[0-9a-f]{64}\Z", re.ASCII)


def _aware(value: Any) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ReplayError("timestamps must be timezone-aware datetimes")
    try:
        return value.astimezone(UTC)
    except (ValueError, OverflowError) as error:
        raise ReplayError("timestamp cannot be represented in UTC") from error


def encode(value: Any) -> Any:
    """Encode losslessly; Decimal output never depends on the caller's context."""
    if value is None or type(value) in (str, bool, int):
        return value
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ReplayError("non-finite decimals cannot be persisted")
        if value == 0:
            return "0"
        result = format(value, "f")
        return result.rstrip("0").rstrip(".") if "." in result else result
    if isinstance(value, datetime):
        return _aware(value).isoformat(timespec="microseconds")
    if is_dataclass(value) and not isinstance(value, type):
        return {field.name: encode(getattr(value, field.name)) for field in fields(value)}
    if type(value) is dict:
        if any(type(key) is not str for key in value):
            raise ReplayError("persisted object keys must be strings")
        return {key: encode(item) for key, item in value.items()}
    if type(value) in (list, tuple):
        return [encode(item) for item in value]
    raise ReplayError(f"unsupported persisted type: {type(value).__name__}")


def digest(value: Any) -> str:
    canonical = json.dumps(encode(value), sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _object(value: Any, names: set[str], label: str) -> dict:
    if type(value) is not dict or set(value) != names:
        raise ReplayError(f"{label} requires exactly: {', '.join(sorted(names))}")
    return value


def _text(value: Any, label: str) -> str:
    if type(value) is not str or not value.strip():
        raise ReplayError(f"{label} must be a nonempty string")
    return value


def _decimal(value: Any) -> Decimal:
    if type(value) is not str or not _DECIMAL.fullmatch(value):
        raise ReplayError("decimal fields require finite plain decimal strings")
    return Decimal(value)


def _timestamp(value: Any) -> datetime:
    if type(value) is not str or not _TIME.fullmatch(value):
        raise ReplayError("persisted timestamps require timezone-aware ISO strings")
    try:
        return _aware(datetime.fromisoformat(value))
    except ValueError as error:
        raise ReplayError("invalid persisted timestamp") from error


def _construct(cls, values: dict):
    try:
        return cls(**values)
    except (ValueError, TypeError, DecimalException) as error:
        raise ReplayError(str(error)) from error


def decode_rules(value: dict) -> kernel.Rules:
    names = {field.name for field in fields(kernel.Rules)}
    value = _object(value, names, "rules")
    if type(value["cutoff_minutes"]) is not int:
        raise ReplayError("cutoff_minutes must be an integer")
    return _construct(
        kernel.Rules,
        {
            name: (
                _text(value[name], name)
                if name == "currency"
                else value[name]
                if name == "cutoff_minutes"
                else None
                if name == "max_order_quantity" and value[name] is None
                else _decimal(value[name])
            )
            for name in names
        },
    )


def decode_calendar(value: dict) -> kernel.Calendar:
    names = {field.name for field in fields(kernel.Calendar)}
    value = _object(value, names, "calendar")
    if type(value["sessions"]) is not list:
        raise ReplayError("calendar sessions must be an array")
    sessions = []
    for item in value["sessions"]:
        item = _object(item, {"opens_at", "closes_at"}, "session")
        sessions.append(
            _construct(kernel.Session, {key: _timestamp(val) for key, val in item.items()})
        )
    return _construct(
        kernel.Calendar,
        {
            "sessions": tuple(sessions),
            **{name: _timestamp(value[name]) for name in names - {"sessions"}},
        },
    )


def decode_request(value: dict) -> kernel.Request:
    names = {field.name for field in fields(kernel.Request)}
    value = _object(value, names, "request")
    decimal_names = {"quantity", "cash_budget", "historical_volume"}
    return _construct(
        kernel.Request,
        {
            name: (
                _timestamp(value[name])
                if name.endswith("_at")
                else _decimal(value[name])
                if name in decimal_names
                else _text(value[name], name)
            )
            for name in names
        },
    )


def decode_open_evidence(value: dict) -> kernel.OpenEvidence:
    names = {field.name for field in fields(kernel.OpenEvidence)}
    value = _object(value, names, "opening evidence")
    return _construct(
        kernel.OpenEvidence,
        {
            name: (
                _timestamp(value[name])
                if name.endswith("_at")
                else (_decimal(value[name]) if value[name] is not None else None)
                if name == "open_price"
                else _text(value[name], name)
            )
            for name in names
        },
    )


def _confirmation_evidence(
    payload: dict, processed_at: datetime, *, expected_mode="fixture", expected_instrument_id=None
) -> kernel.OpenEvidence | None:
    if payload["evidence"] is None:
        if payload["receipt"] is not None:
            raise ReplayError("missing evidence cannot have a receipt")
        return None
    evidence = decode_open_evidence(payload["evidence"])
    from laicai.execution import evidence as evidence_contract

    receipt = evidence_contract.verify_receipt(
        evidence,
        payload["receipt"],
        expected_mode=expected_mode,
        expected_instrument_id=expected_instrument_id,
    )
    recorded_at = _timestamp(receipt["recorded_at"])
    if not evidence.available_at <= recorded_at <= processed_at:
        raise ReplayError("evidence receipt must exist before confirmation")
    return evidence


def account_payload(account: kernel.Account) -> dict:
    if not isinstance(account, kernel.Account):
        raise ReplayError("expected an Account")
    return encode(account)


def account_hash(account: kernel.Account) -> str:
    return digest(account_payload(account))


def _expected_identity(mode, instrument_id):
    if type(mode) is not str or mode not in ("fixture", "real"):
        raise ReplayError("unknown account data mode")
    if mode == "real" and instrument_id is None:
        raise ReplayError("real replay requires the original account instrument")
    if instrument_id is not None:
        from laicai.execution.subjects import SubjectRejected, require_mode

        try:
            require_mode(instrument_id, mode)
        except SubjectRejected:
            raise ReplayError("account mode and instrument do not match") from None


def _corporate_guard(proof, at, opens_at):
    if proof is None:
        return
    _object(
        proof,
        {"receipt_id", "input_hash", "checked_at", "valid_until", "opens_at"},
        "corporate order guard",
    )
    for name in ("receipt_id", "input_hash"):
        if type(proof[name]) is not str or _HASH.fullmatch(proof[name]) is None:
            raise ReplayError("corporate guard requires immutable receipt hashes")
    if not (
        _timestamp(proof["checked_at"]) <= at < _timestamp(proof["valid_until"])
        and _timestamp(proof["opens_at"]) == opens_at
    ):
        raise ReplayError("corporate guard expired or belongs to another execution window")


def apply_operation(
    account: kernel.Account,
    operation: str,
    payload: dict,
    *,
    processed_at: datetime,
    event_id: str,
    expected_mode: str = "fixture",
    expected_instrument_id: str | None = None,
) -> kernel.Account:
    """Apply one already-authorized command at its original server timestamp.

    Idempotent transport retries belong to the service command table: a second
    submit is never silently accepted here, since the kernel's Order does not
    preserve its complete original Calendar.
    """
    try:
        _expected_identity(expected_mode, expected_instrument_id)
        account_payload(account)
        kernel.project(account)
        processed_at = _aware(processed_at)
        _text(event_id, "event_id")
        if processed_at < account.created_at or any(
            processed_at < event.booked_at for event in account.events
        ):
            raise ReplayError("command time precedes existing account history")
        if operation == "submit":
            names = {"request", "rules", "calendar"}
            if type(payload) is dict and "provenance" in payload:
                names.add("provenance")
                if type(payload["provenance"]) is not dict:
                    raise ReplayError("submit provenance must be an object")
                encode(payload["provenance"])
            payload = _object(payload, names, "submit payload")
            request = decode_request(payload["request"])
            if (
                expected_instrument_id is not None
                and request.instrument_id != expected_instrument_id
            ):
                raise ReplayError("submission belongs to another instrument")
            rules = decode_rules(payload["rules"])
            calendar = decode_calendar(payload["calendar"])
            provenance = payload.get("provenance", {})
            if provenance.get("kind") in {"formal_fixture_submission", "formal_real_submission"}:
                if provenance["kind"] != "formal_" + expected_mode + "_submission":
                    raise ReplayError("submission provenance belongs to another data mode")
            registered = provenance.get("registered_observation")
            if (
                registered is not None
                or "decision_window_id" in provenance
                or provenance.get("kind")
                in {"registered_formal_fixture_submission", "registered_formal_real_submission"}
            ):
                from laicai.execution.registered_signal_contract import (
                    validate_frozen_registered_signal,
                )

                expected_kind = (
                    "registered_formal_fixture_submission"
                    if expected_mode == "fixture"
                    else "registered_formal_real_submission"
                )
                if provenance.get("kind") != expected_kind:
                    raise ReplayError(
                        "scheduled submission requires a frozen registered observation"
                    )
                close_at = _timestamp(provenance["decision_close_at"])
                validate_frozen_registered_signal(
                    registered,
                    release_id=provenance["release_id"],
                    snapshot_id=provenance["snapshot_id"],
                    source_observation_id=provenance["observation_id"],
                    decision_close_at=close_at,
                    submitted_at=processed_at,
                    expected_mode=expected_mode,
                    expected_instrument_id=expected_instrument_id,
                )
                if any(
                    registered[name] != provenance[other]
                    for name, other in (
                        ("config_hash", "config_hash"),
                        ("code_hash", "strategy_code_hash"),
                        ("direction", "direction"),
                    )
                ) or any(
                    Decimal(registered[name]) != Decimal(provenance[name])
                    for name in ("target_weight", "cash_weight")
                ):
                    raise ReplayError(
                        "registered result does not match the frozen account decision"
                    )
                if request.decision_at != processed_at:
                    raise ReplayError("registered account planning must use the acceptance clock")
                resumed_at = max(
                    (
                        event.booked_at
                        for event in account.events
                        if event.kind == "desired_state" and event.reason == "running"
                    ),
                    default=None,
                )
                boundary = resumed_at or account.created_at
                if _timestamp(registered["account_created_at"]) != account.created_at or (
                    registered["resumed_at"]
                    != (encode(resumed_at) if resumed_at is not None else None)
                ):
                    raise ReplayError("registered receipt belongs to another account epoch")
                if not boundary < close_at or not boundary < _timestamp(registered["generated_at"]):
                    raise ReplayError("registered decision precedes the account's active epoch")
                identity = {
                    "account": account.account_id,
                    "release": provenance["release_id"],
                    "observation": provenance["observation_id"],
                    "snapshot": provenance["snapshot_id"],
                    "registered_observation": registered["id"],
                }
                intent = digest(identity)
                if request.intent_id != intent or request.order_id != digest(
                    {"intent": intent, "operation": "order"}
                ):
                    raise ReplayError(
                        "registered order identity does not match its frozen observation"
                    )
            _corporate_guard(
                payload.get("provenance", {}).get("corporate_guard"),
                processed_at,
                kernel.next_legal_session(request.decision_at, calendar).opens_at,
            )
            if request.submitted_at != processed_at:
                raise ReplayError("submission must use the command's server timestamp")
            if request.historical_volume_available_at > request.decision_at:
                raise ReplayError("decision cannot use future liquidity inputs")
            if any(
                order.request.order_id == request.order_id
                or order.request.intent_id == request.intent_id
                for order in account.orders
            ):
                raise ReplayError("an order or intent cannot be submitted a second time")
            if "benchmark" in payload.get("provenance", {}):
                from laicai.execution import benchmark

                return benchmark.apply_initial(
                    account,
                    payload,
                    processed_at,
                    expected_mode=expected_mode,
                    expected_instrument_id=expected_instrument_id,
                )
            return kernel.submit_order(account, request, rules, calendar)
        if operation == "cancel":
            payload = _object(payload, {"order_id"}, "cancel payload")
            return kernel.cancel_before_cutoff(
                account, _text(payload["order_id"], "order_id"), processed_at
            )
        if operation == "confirm":
            names = {"order_id", "evidence", "receipt"}
            if type(payload) is dict and "corporate_guard" in payload:
                names.add("corporate_guard")
            payload = _object(payload, names, "confirm payload")
            order = next(
                (item for item in account.orders if item.request.order_id == payload["order_id"]),
                None,
            )
            if order is None:
                raise ReplayError("confirmation order not found")
            _corporate_guard(payload.get("corporate_guard"), processed_at, order.session.opens_at)
            return kernel.confirm_open(
                account,
                _text(payload["order_id"], "order_id"),
                _confirmation_evidence(
                    payload,
                    processed_at,
                    expected_mode=expected_mode,
                    expected_instrument_id=expected_instrument_id,
                ),
                processed_at,
            )
        if operation == "action":
            from laicai.execution import corporate_actions

            if (
                expected_instrument_id is not None
                and corporate_actions.decode_action(payload["action"]).instrument_id
                != expected_instrument_id
            ):
                raise ReplayError("corporate action belongs to another instrument")
            return corporate_actions.apply(account, payload, processed_at)
        if operation == "resume":
            from laicai.execution import resume_contract

            resume_contract.validate(
                account,
                payload,
                processed_at,
                expected_mode=expected_mode,
                expected_instrument_id=expected_instrument_id,
            )
            return kernel.set_desired_state(account, "running", processed_at, event_id)
        if operation == "state":
            payload = _object(payload, {"state"}, "state payload")
            state = _text(payload["state"], "state")
            if state not in ("running", "paused", "stopped"):
                raise ReplayError("invalid account lifecycle state")
            if account.desired_state == "stopped" and state != "stopped":
                raise ReplayError("a stopped experiment cannot resume")
            if account.desired_state == state:
                return account
            if state == "running":
                raise ReplayError("resume requires a frozen readiness and schedule receipt")
            result = account
            if state in ("paused", "stopped"):
                for order in account.orders:
                    if order.status == "accepted" and processed_at < order.cutoff_at:
                        result = kernel.cancel_before_cutoff(
                            result, order.request.order_id, processed_at
                        )
            return kernel.set_desired_state(result, state, processed_at, event_id)
        if operation == "archive":
            payload = _object(payload, {"archived"}, "archive payload")
            if type(payload["archived"]) is not bool:
                raise ReplayError("archived must be a boolean")
            # Service metadata tracks archival and gates commands. It is not a
            # financial event and must neither release cash nor hide positions.
            return account
        raise ReplayError("unknown account operation")
    except ReplayError:
        raise
    except (ValueError, TypeError, AttributeError, DecimalException) as error:
        raise ReplayError(str(error)) from error


def replay(
    initial: kernel.Account,
    facts: Iterable[dict],
    *,
    expected_mode: str = "fixture",
    expected_instrument_id: str | None = None,
) -> kernel.Account:
    """Rebuild all state, rejecting gaps, reordered inputs or altered results.

    The initial Account already owns its opening cash; it is not added again by
    a synthetic financial event. Storage must independently prevent mutations to
    these facts: hashes detect corruption, not an attacker rewriting all proofs.
    """
    result = initial
    _expected_identity(expected_mode, expected_instrument_id)
    account_payload(initial)
    try:
        kernel.project(initial)
    except (ValueError, TypeError, AttributeError, DecimalException) as error:
        raise ReplayError(str(error)) from error
    last_time = max((event.booked_at for event in initial.events), default=initial.created_at)
    event_ids: set[str] = set()
    names = {
        "sequence",
        "operation",
        "payload",
        "payload_hash",
        "processed_at",
        "event_id",
        "previous_hash",
        "result_hash",
        "events",
    }
    try:
        iterator = iter(facts)
    except TypeError as error:
        raise ReplayError("facts must be iterable") from error
    for sequence, value in enumerate(iterator, start=1):
        fact = _object(value, names, "account fact")
        if type(fact["sequence"]) is not int or fact["sequence"] != sequence:
            raise ReplayError("account facts must be contiguous and start at one")
        at = _timestamp(fact["processed_at"])
        if at < last_time:
            raise ReplayError("account fact timestamps must be chronological")
        event_id = _text(fact["event_id"], "event_id")
        if event_id in event_ids:
            raise ReplayError("duplicate fact event_id")
        for name in ("payload_hash", "previous_hash", "result_hash"):
            if type(fact[name]) is not str or not _HASH.fullmatch(fact[name]):
                raise ReplayError(f"{name} must be a SHA-256 digest")
        if type(fact["payload"]) is not dict or digest(fact["payload"]) != fact["payload_hash"]:
            raise ReplayError("account fact payload hash mismatch")
        if account_hash(result) != fact["previous_hash"]:
            raise ReplayError("account fact previous hash mismatch")
        updated = apply_operation(
            result,
            _text(fact["operation"], "operation"),
            fact["payload"],
            processed_at=at,
            event_id=event_id,
            expected_mode=expected_mode,
            expected_instrument_id=expected_instrument_id,
        )
        if type(fact["events"]) is not list or encode(fact["events"]) != encode(
            updated.events[len(result.events) :]
        ):
            raise ReplayError("account fact events mismatch")
        if account_hash(updated) != fact["result_hash"]:
            raise ReplayError("account fact result hash mismatch")
        result, last_time = updated, at
        event_ids.add(event_id)
    return result
