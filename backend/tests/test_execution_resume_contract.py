"""Pure TEST resume receipts and deterministic replay; no provider, DB or wall clock."""

from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from resume_fixtures import fixture_inputs

from laicai.execution import kernel, readiness, replay, resume_contract, resume_gate

NOW = datetime(2026, 1, 10, 16, tzinfo=UTC)
INSTRUMENT = "TEST:RESUME"


@pytest.fixture
def account():
    return kernel.Account(
        "TEST:resume-account",
        "CNY",
        Decimal("100000.123456789012"),
        NOW - timedelta(days=3),
        desired_state="paused",
    )


def proof_for(account):
    _, bundle, registry = fixture_inputs(INSTRUMENT, now=NOW)
    calendar = bundle.calendar.calendar
    close = next(session.closes_at for session in calendar.sessions if session.closes_at > NOW)
    following = kernel.next_legal_session(close, calendar)
    return {
        "contract": "account-resume/v1",
        "account_id": account.account_id,
        "release_id": "TEST:frozen-release",
        "instrument_id": INSTRUMENT,
        "currency": account.currency,
        "data_mode": "fixture",
        "revision": 3,
        "state_hash": replay.account_hash(account),
        "binding_hash": "a" * 64,
        "checked_at": replay.encode(NOW - timedelta(seconds=1)),
        "valid_until": replay.encode(NOW + timedelta(minutes=5)),
        "calendar": replay.encode(calendar),
        "decision": replay.encode(
            {
                "closes_at": close,
                "window_start": close + timedelta(minutes=5),
                "window_end": close + timedelta(minutes=60),
                "opens_at": following.opens_at,
                "execution_closes_at": following.closes_at,
            }
        ),
        "evidence_hashes": {
            category: readiness.evidence_digest(getattr(bundle, category))
            for category in readiness.CATEGORIES
        },
        "registry_hash": replay.digest(resume_gate.registry_payload(registry)),
        "execution_code_hash": readiness.EXECUTION_CODE_HASH,
    }


def payload_for(account):
    proof = proof_for(account)
    return {
        "proof": proof,
        "check_id": resume_contract.check_id(proof),
        "resume_after": replay.encode(NOW),
    }


def reseal(payload):
    payload["check_id"] = resume_contract.check_id(payload["proof"])
    return payload


def apply(account, payload, at=NOW):
    return replay.apply_operation(
        account, "resume", payload, processed_at=at, event_id="TEST:resume-command"
    )


def test_frozen_resume_passes_without_changing_financial_state_or_submitting_orders(account):
    payload = payload_for(account)
    original = deepcopy(payload)
    assert resume_contract.validate(account, payload, NOW) == payload["proof"]
    result = apply(account, payload)
    assert result.desired_state == "running"
    assert kernel.project(result) == kernel.project(account)
    assert result.orders == account.orders == ()
    assert result.events[:-1] == account.events
    assert result.events[-1].kind == "desired_state"
    assert result.events[-1].effective_at == result.events[-1].booked_at == NOW
    assert payload == original


def test_resume_fact_replays_exact_state_and_retains_complete_receipt(account):
    payload = payload_for(account)
    result = apply(account, payload)
    fact = {
        "sequence": 1,
        "operation": "resume",
        "payload": payload,
        "payload_hash": replay.digest(payload),
        "processed_at": replay.encode(NOW),
        "event_id": "TEST:resume-command",
        "previous_hash": replay.account_hash(account),
        "result_hash": replay.account_hash(result),
        "events": replay.encode(result.events[len(account.events) :]),
    }
    assert replay.replay(account, [fact]) == result
    # Freshness is deliberately absent from check_id but present in the immutable
    # fact hash, so an old receipt cannot be extended by editing stored history.
    fact["payload"]["proof"]["valid_until"] = replay.encode(NOW + timedelta(days=1))
    with pytest.raises(replay.ReplayError, match="payload hash"):
        replay.replay(account, [fact])


@pytest.mark.parametrize("level", ["payload", "proof", "evidence_hashes", "decision", "calendar"])
@pytest.mark.parametrize("mutation", ["missing", "extra", "non_object"])
def test_all_receipt_objects_require_exact_field_sets(account, level, mutation):
    payload = payload_for(account)
    parent = payload if level in ("payload", "proof") else payload["proof"]
    target = payload if level == "payload" else parent[level]
    if mutation == "missing":
        target.pop(next(iter(target)))
    elif mutation == "extra":
        target["caller_supplied"] = True
    elif level == "payload":
        payload = []
    else:
        parent[level] = []
    if isinstance(payload, dict) and isinstance(payload.get("proof"), dict):
        reseal(payload)
    with pytest.raises(replay.ReplayError):
        apply(account, payload)


@pytest.mark.parametrize(
    "field", ["state_hash", "binding_hash", "registry_hash", "execution_code_hash"]
)
@pytest.mark.parametrize("invalid", [None, 1, "", "a" * 63, "A" * 64, "g" * 64])
def test_malformed_content_hashes_rejected_even_after_resigning(account, field, invalid):
    payload = payload_for(account)
    payload["proof"][field] = invalid
    with pytest.raises(replay.ReplayError, match="content hashes"):
        apply(account, reseal(payload))


@pytest.mark.parametrize("field", ["check_id", "state_hash"])
def test_well_formed_wrong_account_or_check_hash_rejected(account, field):
    payload = payload_for(account)
    if field == "check_id":
        payload[field] = "0" * 64
    else:
        payload["proof"][field] = "0" * 64
        reseal(payload)
    with pytest.raises(replay.ReplayError, match="original account state"):
        apply(account, payload)


@pytest.mark.parametrize(
    "field,invalid",
    [
        ("contract", "account-resume/v2"),
        ("account_id", "TEST:another-account"),
        ("currency", "USD"),
        ("data_mode", "real"),
        ("instrument_id", "XSHG:510300"),
        ("release_id", ""),
        ("revision", True),
        ("revision", "3"),
        ("revision", -1),
    ],
)
def test_wrong_identity_mode_version_or_revision_rejected(account, field, invalid):
    payload = payload_for(account)
    payload["proof"][field] = invalid
    with pytest.raises(replay.ReplayError):
        apply(account, reseal(payload))


@pytest.mark.parametrize("state", ["running", "stopped"])
def test_only_paused_accounts_can_consume_resume_receipts(account, state):
    account = replace(account, desired_state=state)
    with pytest.raises(replay.ReplayError, match="lifecycle mismatch"):
        apply(account, payload_for(account))


def test_unresolved_account_issues_block_resume(account):
    account = replace(account, issues=("unaccounted-action",))
    with pytest.raises(replay.ReplayError, match="lifecycle mismatch"):
        apply(account, payload_for(account))


@pytest.mark.parametrize("status", ["accepted", "pending"])
def test_unsettled_orders_block_even_with_correct_account_hash(account, status):
    _, bundle, _ = fixture_inputs(INSTRUMENT, now=NOW)
    submitted_at = NOW - timedelta(days=2)
    request = kernel.Request(
        "TEST:existing-order",
        "TEST:existing-intent",
        INSTRUMENT,
        "buy",
        Decimal("100"),
        Decimal("1001"),
        submitted_at,
        submitted_at,
        submitted_at,
        Decimal("100000"),
        submitted_at - timedelta(hours=1),
        submitted_at,
    )
    live = kernel.submit_order(
        replace(account, desired_state="running"),
        request,
        bundle.rules.rules,
        bundle.calendar.calendar,
    )
    if status == "pending":
        live = kernel.confirm_open(
            live, request.order_id, None, live.orders[0].session.closes_at + timedelta(seconds=1)
        )
    paused = kernel.set_desired_state(live, "paused", NOW - timedelta(seconds=1), "TEST:pause")
    assert paused.orders[0].status == status
    frozen = kernel.project(paused).frozen
    assert frozen == Decimal("1001")
    with pytest.raises(replay.ReplayError, match="lifecycle mismatch"):
        apply(paused, payload_for(paused))
    assert kernel.project(paused).frozen == frozen


@pytest.mark.parametrize("category", ["market", "calendar", "actions", "rules"])
@pytest.mark.parametrize("mutation", ["missing", "wrong_hash"])
def test_all_four_evidence_categories_require_valid_frozen_hashes(account, category, mutation):
    payload = payload_for(account)
    if mutation == "missing":
        payload["proof"]["evidence_hashes"].pop(category)
    else:
        payload["proof"]["evidence_hashes"][category] = "not-sha256"
    with pytest.raises(replay.ReplayError, match="resume evidence"):
        apply(account, reseal(payload))


@pytest.mark.parametrize(
    "field,at",
    [
        ("checked_at", NOW + timedelta(microseconds=1)),
        ("valid_until", NOW),
        ("valid_until", NOW - timedelta(microseconds=1)),
        ("resume_after", NOW - timedelta(microseconds=1)),
        ("resume_after", NOW + timedelta(microseconds=1)),
    ],
)
def test_receipt_time_must_include_exact_processing_instant(account, field, at):
    payload = payload_for(account)
    target = payload if field == "resume_after" else payload["proof"]
    target[field] = replay.encode(at)
    with pytest.raises(replay.ReplayError, match="expired or clock invalid"):
        apply(account, reseal(payload))


def test_checked_at_equal_processing_time_is_allowed(account):
    payload = payload_for(account)
    payload["proof"]["checked_at"] = replay.encode(NOW)
    assert apply(account, payload).desired_state == "running"


@pytest.mark.parametrize("field", ["checked_at", "valid_until", "resume_after"])
def test_naive_receipt_timestamps_are_not_coerced(account, field):
    payload = payload_for(account)
    target = payload if field == "resume_after" else payload["proof"]
    target[field] = "2026-01-10T16:00:00"
    with pytest.raises(replay.ReplayError, match="timezone-aware"):
        apply(account, reseal(payload))


@pytest.mark.parametrize("offset", [timedelta(0), -timedelta(microseconds=1)])
def test_decision_must_be_strictly_future_not_backdated_or_current(account, offset):
    payload = payload_for(account)
    payload["proof"]["decision"]["closes_at"] = replay.encode(NOW + offset)
    with pytest.raises(replay.ReplayError, match="strictly future"):
        apply(account, reseal(payload))


def test_future_decision_must_be_a_real_close_in_frozen_calendar(account):
    payload = payload_for(account)
    close = replay._timestamp(payload["proof"]["decision"]["closes_at"])
    payload["proof"]["decision"]["closes_at"] = replay.encode(close + timedelta(seconds=1))
    with pytest.raises(replay.ReplayError, match="missing from frozen calendar"):
        apply(account, reseal(payload))


def test_future_calendar_evidence_cannot_authorize_resume(account):
    payload = payload_for(account)
    payload["proof"]["calendar"]["available_at"] = replay.encode(NOW + timedelta(seconds=1))
    with pytest.raises(replay.ReplayError, match="strictly future"):
        apply(account, reseal(payload))


def test_cannot_skip_original_next_open_even_when_later_session_is_covered(account):
    payload = payload_for(account)
    calendar = replay.decode_calendar(payload["proof"]["calendar"])
    previous = calendar.sessions[-1]
    later = kernel.Session(
        previous.opens_at + timedelta(days=1), previous.closes_at + timedelta(days=1)
    )
    extended = replace(
        calendar, sessions=(*calendar.sessions, later), covers_through=later.closes_at
    )
    payload["proof"]["calendar"] = replay.encode(extended)
    payload["proof"]["decision"]["opens_at"] = replay.encode(later.opens_at)
    payload["proof"]["decision"]["execution_closes_at"] = replay.encode(later.closes_at)
    with pytest.raises(replay.ReplayError, match="substitute a later opening"):
        apply(account, reseal(payload))


def test_check_identity_stable_across_server_rechecks_but_binds_business_evidence(account):
    proof = proof_for(account)
    original = resume_contract.check_id(proof)
    proof["checked_at"] = replay.encode(NOW)
    proof["valid_until"] = replay.encode(NOW + timedelta(minutes=6))
    assert resume_contract.check_id(proof) == original
    proof["evidence_hashes"]["market"] = "0" * 64
    assert resume_contract.check_id(proof) != original
