"""Detached TEST command/fact builders with real kernel and replay calculations.

No database, provider, process, mutable task row or patched replay is involved.
The deliberately successful source rows in ``pending`` are a negative fixture.
"""

from copy import deepcopy
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace as Row
from uuid import uuid4

from laicai.execution import accounts, benchmark, benchmark_service, evidence, kernel, replay
from laicai.research.pipeline import digest as config_digest
from laicai.research.strategies import registry
from laicai.research.strategies.schemas import StrategyConfig

D = Decimal
START = datetime(2026, 10, 19, 16, tzinfo=UTC)
OPEN = datetime(2026, 10, 20, 9, tzinfo=UTC)
CLOSE = datetime(2026, 10, 20, 15, tzinfo=UTC)


def _fact(account, operation, payload, *, key, at, sequence):
    event_id = "command:" + replay.digest({"key": key, "account_id": account.account_id})
    current = replay.apply_operation(
        account, operation, payload, processed_at=at, event_id=event_id
    )
    value = {
        "sequence": sequence,
        "operation": operation,
        "payload": payload,
        "payload_hash": replay.digest(payload),
        "processed_at": replay.encode(at),
        "event_id": event_id,
        "previous_hash": replay.account_hash(account),
        "result_hash": replay.account_hash(current),
        "events": replay.encode(current.events[len(account.events) :]),
    }
    record = Row(
        **{**value, "processed_at": at},
        id=replay.digest({"account_id": account.account_id, **value}),
        account_id=account.account_id,
        command_key=key,
        recorded_at=at,
    )
    return current, record


def _response(row, account, revision, at):
    view = Row(
        **{
            **vars(row),
            "revision": revision,
            "state_hash": replay.account_hash(account),
            "projection": accounts._cache(account, False),
        }
    )
    return accounts._summary(view, account, at)


def _command(key, operation, request, response):
    return Row(
        key=key,
        operation=operation,
        request_hash=replay.digest({"operation": operation, "request": request}),
        account_id=response["id"],
        response=deepcopy(response),
        created_at=datetime.fromisoformat(response["processed_at"]),
    )


def fixture_case(outcome="new"):
    """Build new fill, new zero fill, earlier cancellation or repeated pending.

    ``existing`` has a genuine pre-cutoff cancel fact, followed by a new confirm
    command without a fact. ``pending`` has one genuine missing-evidence fact,
    then a no-op command; it must never prove successful terminal confirmation.
    """
    if type(outcome) is not str or outcome not in {"new", "existing", "zero", "pending"}:
        raise ValueError("Unknown detached confirmation fixture")
    account_id, run_id = str(uuid4()), str(uuid4())
    instrument_id = "TEST:CONFIRMATION_RESULT"
    order_id = replay.digest({"account_id": account_id, "order": "original"})
    rule = kernel.Rules(
        "CNY",
        D("100"),
        D("0.01"),
        D("0.001"),
        D("0.001"),
        D("0"),
        D("0"),
        D("0"),
        D("0"),
        D("0.01"),
        D("0.1"),
        D("0"),
    )
    calendar = kernel.Calendar(
        (kernel.Session(OPEN, CLOSE),),
        START - timedelta(days=1),
        CLOSE + timedelta(days=1),
        START,
    )
    config = StrategyConfig(
        name="Detached confirmation TEST",
        hypothesis="Synthetic command and replay boundaries only.",
        algorithm_id="dual-ma",
        instrument_ids=(instrument_id,),
        parameters={"fast_period": 2, "slow_period": 3},
        minimum_history=3,
    ).model_dump(mode="json")
    release = Row(
        id=replay.digest({"account_id": account_id, "release": "fixture"}),
        config=config,
        config_hash=config_digest(config),
        code_hash=registry.CODE_HASH,
        published_at=START - timedelta(minutes=1),
    )
    binding = {
        "subject": {
            "id": instrument_id,
            "venue": "TEST",
            "currency": "CNY",
            "timezone": "UTC",
            "data_mode": "fixture",
        },
        "data_mode": "fixture",
        "initial_state": "running",
        "name": "Detached confirmation TEST",
        "role": "strategy",
        "pair_id": None,
        "release_id": release.id,
        "config": config,
        "config_hash": release.config_hash,
        "strategy_code_hash": release.code_hash,
        "instrument_id": instrument_id,
        "currency": "CNY",
        "initial_cash": "100000",
        "created_at": replay.encode(START),
        "rules": replay.encode(rule),
        "environment": accounts.environment_manifest(),
        "benchmark": {"kind": "buy_and_hold", "status": "not_configured"},
    }
    row = Row(
        id=account_id,
        role="strategy",
        release_id=release.id,
        instrument_id=instrument_id,
        currency="CNY",
        data_mode="fixture",
        initial_cash=D("100000"),
        created_at=START,
        binding=binding,
        binding_hash=replay.digest(binding),
        archived=False,
    )
    initial = kernel.Account(account_id, "CNY", D("100000"), START)
    times = Row(
        created_at=START,
        submitted_at=START + timedelta(minutes=1),
        due_at=CLOSE,
        queued_at=CLOSE + timedelta(seconds=1),
        started_at=CLOSE + timedelta(seconds=2),
        command_at=CLOSE + timedelta(seconds=3),
        finished_at=CLOSE + timedelta(seconds=4),
        captured_at=CLOSE + timedelta(seconds=5),
        checked_at=CLOSE + timedelta(seconds=6),
    )
    commands = [
        _command(
            f"open:{account_id}",
            "open",
            {
                "release_id": release.id,
                "initial_cash": initial.initial_cash,
                "rules": rule,
                "test_scope": True,
            },
            _response(row, initial, 0, START),
        )
    ]
    request = kernel.Request(
        order_id,
        replay.digest({"account_id": account_id, "intent": "original"}),
        instrument_id,
        "buy",
        D("1000"),
        D("10010"),
        START,
        START,
        times.submitted_at,
        D("100000"),
        START - timedelta(hours=1),
        START,
    )
    submit_key = f"submit:{account_id}"
    current, submitted = _fact(
        initial,
        "submit",
        {
            "request": replay.encode(request),
            "rules": replay.encode(rule),
            "calendar": replay.encode(calendar),
        },
        key=submit_key,
        at=times.submitted_at,
        sequence=1,
    )
    facts = [submitted]
    commands.append(
        _command(
            submit_key,
            "submit",
            {"account_id": account_id, "expected_revision": 0, "test_scope": True},
            _response(row, current, 1, times.submitted_at),
        )
    )
    opening = None
    if outcome in {"new", "zero"}:
        proof = kernel.OpenEvidence(
            replay.digest({"account_id": account_id, "opening": outcome}),
            instrument_id,
            OPEN,
            CLOSE,
            "suspended" if outcome == "zero" else "tradable",
            None if outcome == "zero" else D("10"),
        )
        encoded = replay.encode(proof)
        opening = Row(
            id=replay.digest({"source_id": evidence.SOURCE_ID, "evidence": encoded}),
            instrument_id=instrument_id,
            data_mode="fixture",
            source_id=evidence.SOURCE_ID,
            opens_at=OPEN,
            available_at=CLOSE,
            recorded_at=times.queued_at,
            input_hash=replay.digest(encoded),
            payload=encoded,
        )
    target_key = f"confirm:{run_id}:2"
    if outcome == "existing":
        key, operation, at = f"cancel:{account_id}", "cancel", OPEN - timedelta(hours=1)
        payload = {"order_id": order_id}
    else:
        key = f"confirm:{run_id}:1" if outcome == "pending" else target_key
        operation, at = "confirm", CLOSE if outcome == "pending" else times.command_at
        payload = (
            {"order_id": order_id, **evidence.payload_for(opening)}
            if opening
            else {
                "order_id": order_id,
                "evidence": None,
                "receipt": None,
            }
        )
    current, second = _fact(current, operation, payload, key=key, at=at, sequence=2)
    facts.append(second)
    command_request = {
        "account_id": account_id,
        "expected_revision": None if operation == "confirm" else 1,
        "test_scope": True,
        "order_id": order_id,
    }
    if operation == "confirm":
        command_request["evidence_id"] = opening.id if opening else None
    commands.append(_command(key, operation, command_request, _response(row, current, 2, at)))
    if outcome in {"existing", "pending"}:
        commands.append(
            _command(
                target_key,
                "confirm",
                {
                    "account_id": account_id,
                    "expected_revision": None,
                    "test_scope": True,
                    "order_id": order_id,
                    "evidence_id": None,
                },
                _response(row, current, 2, times.command_at),
            )
        )
    row = Row(
        **{
            **vars(row),
            "revision": 2,
            "state_hash": replay.account_hash(current),
            "projection": accounts._cache(current, False),
        }
    )
    assert replay.replay(initial, [accounts.fact_dict(item) for item in facts]) == current
    context = {
        "account_id": account_id,
        "visible_account_id": account_id,
        "account_role": "strategy",
        "binding_hash": row.binding_hash,
        "pair_id": None,
        "instrument_id": instrument_id,
        "currency": "CNY",
        "data_mode": "fixture",
        "submit_fact_id": submitted.id,
        "order_id": order_id,
        "due_at": CLOSE,
    }
    run = {
        "id": run_id,
        "status": "succeeded",
        "reason_code": None,
        "attempt": 2,
        "created_at": times.submitted_at,
        "updated_at": times.finished_at,
        "next_attempt_at": None,
        "lease_until": None,
        "last_evidence_id": opening.id if opening else None,
    }
    attempt = {
        "run_id": run_id,
        "number": 2,
        "status": "succeeded",
        "reason_code": None,
        "queued_at": times.queued_at,
        "started_at": times.started_at,
        "finished_at": times.finished_at,
        "evidence_id": opening.id if opening else None,
    }
    events = [
        {
            "id": number,
            "contract": "platform-confirmation-source/v1",
            "source_relation": relation,
            "run_id": run_id,
            "captured_at": times.captured_at,
            "operation": "insert",
            "before": None,
            "after": deepcopy(after),
            "context": deepcopy(context),
        }
        for number, relation, after in (
            (3, "confirmation_runs", run),
            (4, "confirmation_attempts", attempt),
        )
    ]
    return Row(
        outcome=outcome,
        row=row,
        facts=facts,
        commands=commands,
        openings=[opening] if opening else [],
        evidence=opening,
        opening=opening,
        context=context,
        events=events,
        initial=initial,
        current=current,
        rule=rule,
        rules=rule,
        calendar=calendar,
        source_times=times,
        release=release,
        submit_fact=submitted,
        command=commands[-1],
        run=run,
        attempt=attempt,
        run_id=run_id,
        order_id=order_id,
        checked_at=times.checked_at,
    )


def fixture_benchmark():
    """A real paired benchmark chain using its unchanged historical authority.

    Only fresh account identifiers and their pair policy are constructed here.
    The prepared readiness proof, reference prices and source clocks retain the
    original ``test_benchmark.prepared_inputs`` values throughout replay.
    """
    from test_benchmark import prepared_inputs

    template, rule, prepared = prepared_inputs()
    original_prepared = deepcopy(prepared)
    account_id, owner_id, run_id = str(uuid4()), str(uuid4()), str(uuid4())
    initial = kernel.Account(
        account_id, template.currency, template.initial_cash, template.created_at
    )
    owner_initial = kernel.Account(
        owner_id, template.currency, template.initial_cash, template.created_at
    )
    frozen = benchmark.plan(initial, rule, prepared)
    instrument_id = frozen["instrument_id"]
    calendar = replay.decode_calendar(frozen["calendar"])
    opens_at, close = replay._timestamp(frozen["opens_at"]), replay._timestamp(frozen["closes_at"])
    created = initial.created_at
    times = Row(
        created_at=created,
        submitted_at=created + timedelta(seconds=7),
        due_at=close,
        queued_at=close + timedelta(seconds=1),
        started_at=close + timedelta(seconds=2),
        command_at=close + timedelta(seconds=3),
        finished_at=close + timedelta(seconds=4),
        captured_at=close + timedelta(seconds=5),
        checked_at=close + timedelta(seconds=6),
    )
    config = StrategyConfig(
        name="Detached paired benchmark TEST",
        hypothesis="Original benchmark authority and visible owner remain distinct.",
        algorithm_id="dual-ma",
        instrument_ids=(instrument_id,),
        parameters={"fast_period": 2, "slow_period": 3},
        minimum_history=3,
    ).model_dump(mode="json")
    release = Row(
        id=replay.digest({"account_id": owner_id, "release": "paired-fixture"}),
        config=config,
        config_hash=config_digest(config),
        code_hash=registry.CODE_HASH,
        published_at=created - timedelta(minutes=1),
    )
    open_key = f"open:{owner_id}"
    pair_id = replay.digest(
        {"strategy_account_id": owner_id, "benchmark_account_id": account_id, "key": open_key}
    )
    base_binding = {
        "subject": {
            "id": instrument_id,
            "venue": "TEST",
            "currency": "CNY",
            "timezone": "UTC",
            "data_mode": "fixture",
        },
        "data_mode": "fixture",
        "initial_state": "running",
        "name": "Detached benchmark TEST",
        "pair_id": pair_id,
        "release_id": release.id,
        "config": config,
        "config_hash": release.config_hash,
        "strategy_code_hash": release.code_hash,
        "instrument_id": instrument_id,
        "currency": initial.currency,
        "initial_cash": replay.encode(initial.initial_cash),
        "created_at": replay.encode(created),
        "rules": replay.encode(rule),
        "environment": accounts.environment_manifest(),
    }
    owner_binding = {
        **deepcopy(base_binding),
        "role": "strategy",
        "benchmark": {"kind": "buy_and_hold", "status": "configured", "pair_id": pair_id},
    }
    binding = {
        **deepcopy(base_binding),
        "role": "benchmark",
        "benchmark": {
            "kind": "buy_and_hold",
            "status": "configured",
            "pair_id": pair_id,
            "strategy_decision": False,
            "plan": deepcopy(frozen),
        },
    }
    attributes = {
        "release_id": release.id,
        "instrument_id": instrument_id,
        "currency": initial.currency,
        "data_mode": "fixture",
        "initial_cash": initial.initial_cash,
        "created_at": created,
        "archived": False,
    }
    owner = Row(
        **attributes,
        id=owner_id,
        role="strategy",
        binding=owner_binding,
        binding_hash=replay.digest(owner_binding),
        revision=0,
        state_hash=replay.account_hash(owner_initial),
        projection=accounts._cache(owner_initial, False),
    )
    row = Row(
        **attributes,
        id=account_id,
        role="benchmark",
        binding=binding,
        binding_hash=replay.digest(binding),
    )
    policy = {
        "contract": "benchmark-pair/v1",
        "strategy_binding_hash": owner.binding_hash,
        "benchmark_binding_hash": row.binding_hash,
        "plan": deepcopy(frozen),
    }
    pair = Row(
        id=pair_id,
        strategy_account_id=owner_id,
        benchmark_account_id=account_id,
        created_at=created,
        policy=policy,
        policy_hash=replay.digest(policy),
    )
    opening_key = "benchmark-open:" + replay.digest({"key": open_key, "pair_id": pair_id})
    commands = [
        _command(
            opening_key,
            "open",
            {"pair_id": pair_id, "role": "benchmark", "test_scope": True},
            _response(row, initial, 0, created),
        )
    ]
    submit_key = "benchmark-submit:" + replay.digest({"pair_id": pair_id})
    payload = benchmark.submission(
        initial,
        frozen,
        pair_id=pair_id,
        policy_hash=pair.policy_hash,
        submitted_at=times.submitted_at,
    )
    current, submitted = _fact(
        initial, "submit", payload, key=submit_key, at=times.submitted_at, sequence=1
    )
    commands.append(
        _command(
            submit_key,
            "submit",
            {"account_id": account_id, "pair_id": pair_id, "test_scope": True},
            _response(row, current, 1, times.submitted_at),
        )
    )
    order_id = current.orders[0].request.order_id
    proof = kernel.OpenEvidence(
        replay.digest({"account_id": account_id, "opening": "paired"}),
        instrument_id,
        opens_at,
        close,
        "tradable",
        D("10"),
    )
    encoded = replay.encode(proof)
    opening = Row(
        id=replay.digest({"source_id": evidence.SOURCE_ID, "evidence": encoded}),
        instrument_id=instrument_id,
        data_mode="fixture",
        source_id=evidence.SOURCE_ID,
        opens_at=opens_at,
        available_at=close,
        recorded_at=times.queued_at,
        input_hash=replay.digest(encoded),
        payload=encoded,
    )
    target_key = f"confirm:{run_id}:2"
    current, confirmed = _fact(
        current,
        "confirm",
        {"order_id": order_id, **evidence.payload_for(opening)},
        key=target_key,
        at=times.command_at,
        sequence=2,
    )
    facts = [submitted, confirmed]
    commands.append(
        _command(
            target_key,
            "confirm",
            {
                "account_id": account_id,
                "expected_revision": None,
                "test_scope": True,
                "order_id": order_id,
                "evidence_id": opening.id,
            },
            _response(row, current, 2, times.command_at),
        )
    )
    row = Row(
        **{
            **vars(row),
            "revision": 2,
            "state_hash": replay.account_hash(current),
            "projection": accounts._cache(current, False),
        }
    )
    assert prepared == original_prepared
    assert benchmark_service.verify_pair(pair, owner, row, facts) == frozen
    assert replay.replay(initial, [accounts.fact_dict(item) for item in facts]) == current
    context = {
        "account_id": account_id,
        "visible_account_id": owner_id,
        "account_role": "benchmark",
        "binding_hash": row.binding_hash,
        "pair_id": pair_id,
        "instrument_id": instrument_id,
        "currency": initial.currency,
        "data_mode": "fixture",
        "submit_fact_id": submitted.id,
        "order_id": order_id,
        "due_at": close,
    }
    run = {
        "id": run_id,
        "status": "succeeded",
        "reason_code": None,
        "attempt": 2,
        "created_at": times.submitted_at,
        "updated_at": times.finished_at,
        "next_attempt_at": None,
        "lease_until": None,
        "last_evidence_id": opening.id,
    }
    attempt = {
        "run_id": run_id,
        "number": 2,
        "status": "succeeded",
        "reason_code": None,
        "queued_at": times.queued_at,
        "started_at": times.started_at,
        "finished_at": times.finished_at,
        "evidence_id": opening.id,
    }
    events = [
        {
            "id": number,
            "contract": "platform-confirmation-source/v1",
            "source_relation": relation,
            "run_id": run_id,
            "captured_at": times.captured_at,
            "operation": "insert",
            "before": None,
            "after": deepcopy(after),
            "context": deepcopy(context),
        }
        for number, relation, after in (
            (3, "confirmation_runs", run),
            (4, "confirmation_attempts", attempt),
        )
    ]
    return Row(
        outcome="new",
        row=row,
        owner=owner,
        pair=pair,
        facts=facts,
        commands=commands,
        openings=[opening],
        evidence=opening,
        opening=opening,
        context=context,
        events=events,
        initial=initial,
        current=current,
        rule=rule,
        rules=rule,
        calendar=calendar,
        source_times=times,
        release=release,
        submit_fact=submitted,
        command=commands[-1],
        run=run,
        attempt=attempt,
        run_id=run_id,
        order_id=order_id,
        checked_at=times.checked_at,
        plan=frozen,
        prepared=prepared,
        owner_initial=owner_initial,
    )
