"""Frozen, deterministic validation of server-produced resume facts, not approval."""

from datetime import datetime

from laicai.execution import kernel, subjects


def check_id(proof: dict) -> str:
    from laicai.execution import replay

    return replay.digest({k: v for k, v in proof.items() if k not in ("checked_at", "valid_until")})


def validate(
    account: kernel.Account,
    payload: dict,
    at: datetime,
    *,
    expected_mode="fixture",
    expected_instrument_id=None,
) -> dict:
    from laicai.execution import replay

    replay._object(payload, {"proof", "check_id", "resume_after"}, "resume payload")
    proof = replay._object(
        payload["proof"],
        {
            "contract",
            "account_id",
            "release_id",
            "instrument_id",
            "currency",
            "data_mode",
            "revision",
            "state_hash",
            "binding_hash",
            "checked_at",
            "valid_until",
            "calendar",
            "decision",
            "evidence_hashes",
            "registry_hash",
            "execution_code_hash",
        },
        "resume proof",
    )
    if (
        proof["contract"] != "account-resume/v1"
        or proof["account_id"] != account.account_id
        or proof["currency"] != account.currency
        or proof["data_mode"] != expected_mode
        or (expected_instrument_id is not None and proof["instrument_id"] != expected_instrument_id)
        or (expected_mode == "real" and expected_instrument_id is None)
        or not replay._text(proof["release_id"], "release")
        or type(proof["revision"]) is not int
        or proof["revision"] < 0
        or account.desired_state not in {"created", "paused"}
        or account.issues
        or any(order.status in ("accepted", "pending") for order in account.orders)
    ):
        raise replay.ReplayError("resume account identity or lifecycle mismatch")
    try:
        subjects.require_mode(proof["instrument_id"], expected_mode)
    except subjects.SubjectRejected:
        raise replay.ReplayError("resume account identity or lifecycle mismatch") from None
    for field in ("state_hash", "binding_hash", "registry_hash", "execution_code_hash"):
        if type(proof[field]) is not str or not replay._HASH.fullmatch(proof[field]):
            raise replay.ReplayError("resume requires complete content hashes")
    hashes = replay._object(
        proof["evidence_hashes"], {"market", "calendar", "actions", "rules"}, "resume evidence"
    )
    if any(
        type(value) is not str or not replay._HASH.fullmatch(value) for value in hashes.values()
    ):
        raise replay.ReplayError("resume evidence hashes invalid")
    if proof["state_hash"] != replay.account_hash(account) or payload["check_id"] != check_id(
        proof
    ):
        raise replay.ReplayError("resume proof does not bind the original account state")
    if not (
        replay._timestamp(proof["checked_at"]) <= at < replay._timestamp(proof["valid_until"])
        and replay._timestamp(payload["resume_after"]) == at
    ):
        raise replay.ReplayError("resume receipt expired or clock invalid")
    calendar = replay.decode_calendar(proof["calendar"])
    decision = replay._object(
        proof["decision"],
        {"closes_at", "window_start", "window_end", "opens_at", "execution_closes_at"},
        "resume decision",
    )
    times = {name: replay._timestamp(value) for name, value in decision.items()}
    if not (
        calendar.available_at
        <= at
        < times["closes_at"]
        < times["window_start"]
        < times["window_end"]
        < times["opens_at"]
        < times["execution_closes_at"]
        <= calendar.covers_through
    ):
        raise replay.ReplayError("resume must register a strictly future original opportunity")
    if not any(item.closes_at == times["closes_at"] for item in calendar.sessions):
        raise replay.ReplayError("resume decision missing from frozen calendar")
    opening = kernel.next_legal_session(times["closes_at"], calendar)
    if (opening.opens_at, opening.closes_at) != (times["opens_at"], times["execution_closes_at"]):
        raise replay.ReplayError("resume cannot substitute a later opening")
    return proof
