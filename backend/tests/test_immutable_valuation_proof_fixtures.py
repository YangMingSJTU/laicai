"""Real detached TEST reports; rejected raw inputs survive without provider IO."""

from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace as Row

from test_confirmation_source_results_fixtures import _command, _fact, _response
from test_valuation_source_results_fixtures import fixture_case as valuation_case

from laicai.execution import accounts, replay, valuation, valuation_service, valuation_sources
from laicai.execution.resume_gate import registry_payload

MODES = {
    "complete",
    "missing",
    "market_unapproved",
    "actions_unapproved",
    "both_unapproved",
    "rejected_malformed_actions",
    "pending",
    "cash",
}


def fixture_case(mode="complete", *, cash=False):
    """Build real R2 reports or cash R0; ``cash=True`` aliases ``mode='cash'``.

    Rejected raw receipts survive in supplied; source reasons are always derived.
    """
    if (
        type(mode) is not str
        or mode not in MODES
        or type(cash) is not bool
        or cash
        and mode not in {"complete", "cash"}
    ):
        raise ValueError("Unknown detached immutable valuation fixture")
    cash = cash or mode == "cash"
    base = valuation_case(cash=cash)
    values = deepcopy(vars(base))
    row, facts, commands = values["row"], values["facts"], values["commands"]
    initial, original = values["initial"], values["report"]
    if mode == "pending":
        submitted = replay.replay(initial, [accounts.fact_dict(facts[0])])
        pending, fact = _fact(
            submitted,
            "confirm",
            {"order_id": values["order_id"], "evidence": None, "receipt": None},
            key=facts[1].command_key,
            at=facts[1].processed_at,
            sequence=2,
        )
        facts = [facts[0], fact]
        commands = commands[:2] + [
            _command(
                fact.command_key,
                "confirm",
                {
                    "account_id": row.id,
                    "expected_revision": None,
                    "test_scope": True,
                    "order_id": values["order_id"],
                    "evidence_id": None,
                },
                _response(row, pending, 2, fact.processed_at),
            )
        ]
        values.update(openings=[], opening=None, evidence=None)
    current = replay.replay(initial, [accounts.fact_dict(fact) for fact in facts])
    row = Row(
        **{
            **vars(row),
            "revision": len(facts),
            "state_hash": replay.account_hash(current),
            "projection": accounts._cache(current, False),
        }
    )
    supplied, registry = values["valuation_input"], values["registry"]
    denied = set()
    if mode == "missing":
        supplied = replace(supplied, prices=())
    if mode in {"market_unapproved", "both_unapproved"}:
        denied.add("market")
    if mode in {"actions_unapproved", "both_unapproved", "rejected_malformed_actions"}:
        denied.add("actions")
    if mode == "rejected_malformed_actions":
        supplied = replace(supplied, actions=replace(supplied.actions, complete=1))
    registry = tuple(value for value in registry if value.category not in denied)
    identity = values["identity"]

    def approved(category, receipt):
        return valuation_sources._approved(
            registry, category, receipt, identity, original.as_of, original.known_at
        )

    assert approved("calendar", supplied.calendar)
    prices, reasons = [], []
    for price in supplied.prices:
        if approved("market", price):
            prices.append(price)
        else:
            reasons.append("VALUATION_MARKET_UNAPPROVED")
    actions = supplied.actions
    if actions is not None and not approved("actions", actions):
        actions = None
        reasons.append("VALUATION_ACTIONS_UNAPPROVED")
    prices, reasons = tuple(prices), tuple(dict.fromkeys(reasons))
    inputs = {
        "contract": "valuation-input/v1",
        "supplied": replay.encode(supplied),
        "registry": registry_payload(registry),
        "accepted_prices": replay.encode(prices),
        "accepted_actions": replay.encode(actions),
        "reasons": list(reasons),
    }
    selected, revision, fact_id, fact_at = valuation.select_state(
        initial,
        [{"id": fact.id, **accounts.fact_dict(fact)} for fact in facts],
        as_of=original.as_of,
        known_at=original.known_at,
    )
    state_hash, input_hash = replay.account_hash(selected), replay.digest(inputs)
    identifier = replay.digest(
        valuation_service._identity(
            row, revision, state_hash, original.as_of, input_hash, original.manifest_hash
        )
    )
    payload = valuation.evaluate(
        selected,
        instrument_id=row.instrument_id,
        revision=revision,
        state_hash=state_hash,
        binding_hash=row.binding_hash,
        last_fact_at=fact_at,
        as_of=original.as_of,
        known_at=original.known_at,
        prices=prices,
        actions=actions,
        extra_reasons=reasons,
    )
    payload.update(
        report_id=identifier, data_mode="fixture", published_at=replay.encode(original.recorded_at)
    )
    report = Row(
        **{
            **vars(original),
            "id": identifier,
            "account_revision": revision,
            "state_hash": state_hash,
            "last_fact_id": fact_id,
            "account_payload": replay.account_payload(selected),
            "inputs": inputs,
            "input_hash": input_hash,
            "payload": payload,
            "payload_hash": replay.digest(payload),
            "status": payload["status"],
        }
    )
    assert valuation_service.verify_report(row, report, facts=facts) == payload
    assert report.status == ("complete" if mode in {"complete", "cash"} else "incomplete")
    context, job = deepcopy(values["context"]), deepcopy(values["job"])
    context.update(
        head_revision=row.revision,
        head_state_hash=row.state_hash,
        head_fact_id=facts[-1].id if facts else None,
    )
    job.update(
        status="ready" if report.status == "complete" else "incomplete",
        reason_code=payload["reasons"][0]["code"] if payload["reasons"] else None,
        last_seen_revision=row.revision,
        last_input_hash=input_hash,
        last_report_id=identifier,
    )
    source = {**deepcopy(values["source"]), "context": context, "after": job}
    values.update(
        base=base,
        mode=mode,
        row=row,
        facts=facts,
        commands=commands,
        command=commands[-1],
        current=current,
        selected=selected,
        report=report,
        report_revision=revision,
        valuation_input=supplied,
        supplied=supplied,
        registry=registry,
        prices=prices,
        actions=actions,
        reasons=reasons,
        inputs=inputs,
        context=context,
        job=job,
        source=source,
        events=[source],
    )
    return Row(**values)
