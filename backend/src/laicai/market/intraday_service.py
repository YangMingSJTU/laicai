"""Transactional monitor facts and rules. Reads never collect or enqueue anything."""

import re
from copy import deepcopy
from datetime import UTC, timedelta
from uuid import UUID, uuid5
from zoneinfo import ZoneInfo

from sqlalchemy import and_, func, or_, select, text
from sqlalchemy.orm import Session

from laicai.market.intraday_contract import (
    ALERT_LIMIT,
    MAX_AGE,
    MAX_RULES,
    CommandView,
    CreateRule,
    IntradayRejected,
    RuleView,
    RuntimeEnvelope,
    SavedEvent,
    SetRuleEnabled,
    SourceBatch,
    SourceQuote,
    configured_source,
    crossed,
    digest,
    instant,
    is_fresh,
    request_identity,
    source_url,
    utc_now,
)
from laicai.market.intraday_models import (
    IntradayCommand,
    IntradayEvent,
    IntradayQuote,
    IntradayRule,
    IntradayRuntime,
)
from laicai.market.intraday_time import (
    COLLECTION_INTERVAL_SECONDS,
    COMPARISON_MAX_GAP,
    LEGACY_POLICY,
    SKEW_POLICY,
    SNAPSHOT_POLICY,
    admitted_at_receipt,
    clock_admitted,
    comparable,
    source_deadline,
)
from laicai.market.intraday_views import activate, empty, legacy_view, snapshot_view

# A namespace distinct from legacy research, execution and incident-monitor locks.
_LOCK = 5494755759269400913
_ZONE = ZoneInfo("Asia/Shanghai")
_RULE_NAMESPACE = UUID("968bb797-10ac-40dc-b10e-dd947e5fbdab")


def _target(session):
    from laicai.platform.health import SCHEMA_REVISION

    session.execute(text("SET LOCAL statement_timeout='3000ms'"))
    session.execute(text("SET LOCAL lock_timeout='1000ms'"))
    # PostgreSQL may present timestamptz values in the cluster's local zone.
    # Normalize only this transaction's decoding; external relay timestamps
    # must still satisfy the independent, strict UTC source contract.
    session.execute(text("SET LOCAL TIME ZONE 'UTC'"))
    engine = session.get_bind().engine
    if (
        engine.dialect.name != "postgresql"
        or session.scalar(text("SELECT current_database()")) != engine.url.database
    ):
        raise IntradayRejected("INTRADAY_DATABASE_IDENTITY_MISMATCH")
    if session.scalars(text("SELECT version_num FROM public.alembic_version")).all() != [
        SCHEMA_REVISION
    ]:
        raise IntradayRejected("MIGRATIONS_REQUIRED")


def _lock(session):
    _target(session)
    session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _LOCK})


def _time(value=None):
    return instant(utc_now() if value is None else value)


def _source_key(url):
    return digest({"contract": "intraday-relay/v1", "url": source_url(url)})


def _quote_id(key, source_id, quote, clock_policy=None):
    value = {"source_key": key, "source_id": source_id, "quote": quote.model_dump(mode="json")}
    if clock_policy is not None:
        value["clock_policy"] = clock_policy
    return digest(value)


def _admit_quote(row):
    try:
        quote = SourceQuote.model_validate(deepcopy(row.payload))
        if (
            quote.instrument_id != row.instrument_id
            or quote.quote_at != row.quote_at
            or not clock_admitted(quote.quote_at, row.received_at, row.clock_policy)
            or _quote_id(row.source_key, row.source_id, quote, row.clock_policy) != row.id
        ):
            raise ValueError
        return quote
    except Exception:
        raise IntradayRejected("INTRADAY_SAVED_FACT_INVALID") from None


def _rule_dto(row):
    try:
        parsed = CreateRule.model_validate({"request_id": row.id, **deepcopy(row.payload)})
        if (
            parsed.instrument_id != row.instrument_id
            or type(row.version) is not int
            or not 1 <= row.version <= 2147483647
            or type(row.enabled) is not bool
            or row.created_at > row.updated_at
        ):
            raise ValueError
        result = {
            "id": row.id,
            "version": row.version,
            **parsed.model_dump(exclude={"request_id"}),
            "enabled": row.enabled,
            "created_at": row.created_at.astimezone(UTC).isoformat(),
            "updated_at": row.updated_at.astimezone(UTC).isoformat(),
        }
        RuleView.model_validate(result)
        return result
    except Exception:
        raise IntradayRejected("INTRADAY_SAVED_RULE_INVALID") from None


def _rules(session):
    rows = session.scalars(
        select(IntradayRule).order_by(IntradayRule.created_at, IntradayRule.id).limit(MAX_RULES + 1)
    ).all()
    if len(rows) > MAX_RULES:
        raise IntradayRejected("INTRADAY_RULE_CAPACITY", 409)
    for row in rows:
        _rule_dto(row)
    snapshots = _confirmed_versions(session, [(row.id, row.version) for row in rows])
    for row in rows:
        expected = RuleView.model_validate(_rule_dto(row))
        if snapshots.get((row.id, row.version)) != expected:
            raise IntradayRejected("INTRADAY_SAVED_RULE_INVALID")
    return rows


def _confirmed_versions(session, identities):
    if not identities:
        return {}
    predicates = [
        and_(
            IntradayCommand.payload["rule"]["id"].as_string() == rule_id,
            IntradayCommand.payload["rule"]["version"].as_integer() == version,
        )
        for rule_id, version in set(identities)
    ]
    commands = session.scalars(select(IntradayCommand).where(or_(*predicates))).all()
    versions = {}
    for command in commands:
        receipt = CommandView.model_validate(_admit_command(command))
        key = (receipt.rule.id, receipt.rule.version)
        if key in versions:
            raise IntradayRejected("INTRADAY_SAVED_COMMAND_INVALID")
        versions[key] = receipt.rule
    return versions


def _runtime(session, key, now):
    row = session.get(IntradayRuntime, "collector")
    if row is None:
        row = IntradayRuntime(
            id="collector",
            source_key=key,
            source_id=None,
            checked_at=now,
            status="unavailable",
            last_error_code=None,
            quote_ids=[],
        )
        session.add(row)
    return row


def _envelope(runtime):
    raw = runtime.quote_ids
    if type(raw) is list and (not raw or all(type(value) is str for value in raw)):
        return None
    try:
        if type(raw) is not list or len(raw) != 1 or type(raw[0]) is not dict:
            raise ValueError
        if set(raw[0]) != set(RuntimeEnvelope.model_fields):
            raise ValueError
        return RuntimeEnvelope.model_validate(deepcopy(raw[0]))
    except Exception:
        raise IntradayRejected("INTRADAY_SAVED_FACT_INVALID") from None


def _runtime_ids(runtime):
    envelope = _envelope(runtime)
    return list(envelope.quote_ids) if envelope is not None else runtime.quote_ids


def _set_envelope(runtime, quote_ids, last_success_at, policy=SNAPSHOT_POLICY):
    runtime.quote_ids = [
        RuntimeEnvelope(
            contract="intraday-runtime/v3" if policy == SKEW_POLICY else "intraday-runtime/v2",
            time_policy=policy,
            quote_ids=tuple(quote_ids),
            last_success_at=last_success_at,
            next_expected_check_at=runtime.checked_at
            + timedelta(seconds=COLLECTION_INTERVAL_SECONDS),
        ).model_dump(mode="json")
    ]


def _admit_runtime(session, runtime, now):
    envelope = _envelope(runtime)
    quote_ids = _runtime_ids(runtime)
    if (
        runtime.id != "collector"
        or not re.fullmatch(r"[0-9a-f]{64}", runtime.source_key)
        or runtime.status not in {"ready", "unavailable"}
        or runtime.checked_at > now
        or type(quote_ids) is not list
        or len(quote_ids) > 32
        or any(
            type(value) is not str or not re.fullmatch(r"[0-9a-f]{64}", value)
            for value in quote_ids
        )
        or len(set(quote_ids)) != len(quote_ids)
        or runtime.status == "ready"
        and (not quote_ids or runtime.last_error_code is not None)
        or runtime.last_error_code is not None
        and runtime.last_error_code not in _SOURCE_FAILURES | {"INTRADAY_UNAVAILABLE"}
        or runtime.source_id is not None
        and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", runtime.source_id)
    ):
        raise IntradayRejected("INTRADAY_SAVED_FACT_INVALID")
    if envelope is not None and (
        envelope.next_expected_check_at
        != runtime.checked_at + timedelta(seconds=COLLECTION_INTERVAL_SECONDS)
        or envelope.last_success_at is not None
        and envelope.last_success_at > runtime.checked_at
        or runtime.status == "ready"
        and envelope.last_success_at != runtime.checked_at
        or quote_ids
        and envelope.last_success_at is None
    ):
        raise IntradayRejected("INTRADAY_SAVED_FACT_INVALID")
    facts = session.scalars(select(IntradayQuote).where(IntradayQuote.id.in_(quote_ids))).all()
    if len(facts) != len(quote_ids) or len({row.instrument_id for row in facts}) != len(facts):
        raise IntradayRejected("INTRADAY_SAVED_FACT_INVALID")
    for row in facts:
        quote = _admit_quote(row)
        if (
            row.source_key != runtime.source_key
            or row.source_id != runtime.source_id
            or row.received_at > runtime.checked_at
            or envelope is not None
            and row.received_at > envelope.last_success_at
            or envelope is not None
            and quote.market_status == "trading"
            and not admitted_at_receipt(row.quote_at, row.received_at, row.clock_policy)
        ):
            raise IntradayRejected("INTRADAY_SAVED_FACT_INVALID")
    return facts


def _event(rule, quote, fact, previous, received_at):
    result = {
        "id": digest({"rule_id": rule.id, "quote_id": fact.id}),
        "rule_id": rule.id,
        "instrument_id": quote.instrument_id,
        "name": quote.name,
        "side": rule.payload["side"],
        "direction": rule.payload["direction"],
        "threshold": rule.payload["threshold"],
        "price": quote.price,
        "triggered_at": received_at.isoformat(),
        "quote_at": quote.quote_at.isoformat(),
        "valid_until": source_deadline(
            quote.quote_at, fact.received_at, fact.clock_policy
        ).isoformat(),
        "source_id": fact.source_id,
        "quote_id": fact.id,
        "previous_quote_id": previous.id,
        "rule_version": rule.version,
        "rule_snapshot": _rule_dto(rule),
        "time_policy": SKEW_POLICY if fact.clock_policy is not None else SNAPSHOT_POLICY,
    }
    return IntradayEvent(
        id=result["id"],
        rule_id=rule.id,
        quote_id=fact.id,
        triggered_at=received_at,
        payload=result,
    )


def ingest(engine, url, batch, *, received_at, now=None):
    """Atomic batch, crossing state and alerts; repeated delivery/restart is a no-op.

    Old or equal source clocks never move a rule's baseline backwards. Missing,
    closed or expired samples remove the baseline. Reconnection establishes a
    baseline rather than retrospectively claiming a crossing across a data gap.
    """
    source_payload = batch.model_dump(mode="python")
    if batch.clock_policy is None:
        source_payload.pop("clock_policy", None)
    batch = SourceBatch.model_validate(source_payload)
    instant(received_at)
    key = _source_key(url)
    if any(not clock_admitted(q.quote_at, received_at, batch.clock_policy) for q in batch.quotes):
        raise IntradayRejected("INTRADAY_SOURCE_CLOCK_INVALID")
    if any(
        q.market_status == "trading"
        and not admitted_at_receipt(q.quote_at, received_at, batch.clock_policy)
        for q in batch.quotes
    ):
        raise IntradayRejected("INTRADAY_SOURCE_STALE")
    with Session(engine) as session, session.begin():
        _lock(session)
        checked_at = _time(now)
        if not received_at <= checked_at < received_at + MAX_AGE:
            raise IntradayRejected("INTRADAY_RECEIPT_EXPIRED")
        runtime = session.get(IntradayRuntime, "collector")
        if runtime is not None and runtime.checked_at > received_at:
            return {"status": "ignored", "quotes": 0, "alerts": 0}
        if runtime is not None:
            _admit_runtime(session, runtime, checked_at)
        runtime = runtime or _runtime(session, key, received_at)
        policy_transition = _envelope(runtime) is None
        reconnect_after = runtime.checked_at if runtime.status != "ready" else None
        previous_ids = _runtime_ids(runtime) if runtime.source_key == key else []
        previous_quotes = {
            row.instrument_id: row
            for row in session.scalars(
                select(IntradayQuote).where(IntradayQuote.id.in_(previous_ids))
            ).all()
        }
        facts = {}
        created = 0
        for quote in batch.quotes:
            fact_id = _quote_id(key, batch.source_id, quote, batch.clock_policy)
            same_clock = session.scalar(
                select(IntradayQuote).where(
                    IntradayQuote.source_key == key,
                    IntradayQuote.instrument_id == quote.instrument_id,
                    IntradayQuote.quote_at == quote.quote_at,
                )
            )
            if same_clock is not None:
                # A repeated old source observation keeps its original strict
                # policy, receipt and id; a new source version cannot relabel it.
                if _admit_quote(same_clock) != quote or same_clock.source_id != batch.source_id:
                    raise IntradayRejected("INTRADAY_SOURCE_CLOCK_CONFLICT")
                fact = same_clock
            else:
                fact = IntradayQuote(
                    id=fact_id,
                    source_key=key,
                    source_id=batch.source_id,
                    instrument_id=quote.instrument_id,
                    quote_at=quote.quote_at,
                    received_at=received_at,
                    payload=quote.model_dump(mode="json"),
                    clock_policy=batch.clock_policy,
                )
                session.add(fact)
                created += 1
            prior = previous_quotes.get(quote.instrument_id)
            if prior is not None and prior.quote_at > quote.quote_at:
                facts[quote.instrument_id] = prior
            else:
                facts[quote.instrument_id] = fact
        session.flush()
        alerts = 0
        for rule in _rules(session):
            fact = facts.get(rule.instrument_id)
            if not rule.enabled or fact is None:
                rule.last_quote_id = None
                continue
            quote = _admit_quote(fact)
            if quote.market_status != "trading" or not is_fresh(
                fact.quote_at, fact.received_at, checked_at, fact.clock_policy
            ):
                rule.last_quote_id = None
                continue
            previous = (
                session.get(IntradayQuote, rule.last_quote_id)
                if rule.last_quote_id and not policy_transition
                else None
            )
            if reconnect_after is not None and fact.quote_at < reconnect_after:
                rule.last_quote_id = None
                continue
            if previous is not None:
                previous_quote = _admit_quote(previous)
                if previous.instrument_id != rule.instrument_id:
                    raise IntradayRejected("INTRADAY_SAVED_BASELINE_INVALID")
                if previous.source_key != key or previous.source_id != fact.source_id:
                    rule.last_quote_id = fact.id
                    continue
                if previous.quote_at >= fact.quote_at:
                    continue
                continuous = (
                    previous.source_key == key
                    and previous.source_id == fact.source_id
                    and previous_quote.market_status == "trading"
                    and comparable(
                        previous.quote_at,
                        previous.received_at,
                        fact.quote_at,
                        fact.received_at,
                        SKEW_POLICY if fact.clock_policy is not None else SNAPSHOT_POLICY,
                        previous_clock_policy=previous.clock_policy,
                        clock_policy=fact.clock_policy,
                    )
                    and previous.quote_at.astimezone(_ZONE).date()
                    == fact.quote_at.astimezone(_ZONE).date()
                    and (
                        fact.clock_policy is None
                        or (previous.quote_at.astimezone(_ZONE).hour < 12)
                        == (fact.quote_at.astimezone(_ZONE).hour < 12)
                    )
                    and previous.quote_at >= rule.updated_at
                    and (fact.clock_policy is None or previous.received_at >= rule.updated_at)
                )
                if continuous and crossed(
                    previous_quote.price,
                    quote.price,
                    rule.payload["threshold"],
                    rule.payload["direction"],
                ):
                    event = _event(rule, quote, fact, previous, received_at)
                    if session.get(IntradayEvent, event.id) is None:
                        session.add(event)
                        alerts += 1
            rule.last_quote_id = fact.id
        runtime.source_key = key
        runtime.source_id = batch.source_id
        runtime.checked_at = received_at
        runtime.status = "ready"
        runtime.last_error_code = None
        _set_envelope(
            runtime,
            [row.id for row in facts.values()],
            received_at,
            SKEW_POLICY if batch.clock_policy is not None else SNAPSHOT_POLICY,
        )
    return {"status": "recorded", "quotes": created, "alerts": alerts}


_SOURCE_FAILURES = frozenset(
    {
        "INTRADAY_SOURCE_INVALID",
        "INTRADAY_SOURCE_UNAVAILABLE",
        "INTRADAY_SOURCE_CLOCK_INVALID",
        "INTRADAY_SOURCE_CLOCK_CONFLICT",
        "INTRADAY_RECEIPT_EXPIRED",
        "INTRADAY_SOURCE_STALE",
        "INTRADAY_SOURCE_DENIED",
        "INTRADAY_SOURCE_RATE_LIMITED",
    }
)


def record_failure(engine, url, *, reason, now=None):
    key = _source_key(url)
    with Session(engine) as session, session.begin():
        _lock(session)
        checked_at = _time(now)
        runtime = _runtime(session, key, checked_at)
        _admit_runtime(session, runtime, checked_at)
        previous = _envelope(runtime)
        if runtime.checked_at > checked_at:
            raise IntradayRejected("INTRADAY_CLOCK_INVALID")
        quote_ids = (
            _runtime_ids(runtime) if previous is not None and runtime.source_key == key else []
        )
        last_success = previous.last_success_at if quote_ids else None
        if runtime.source_key != key or not quote_ids:
            runtime.source_id = None
        runtime.source_key = key
        runtime.checked_at = checked_at
        runtime.status = "unavailable"
        runtime.last_error_code = reason if reason in _SOURCE_FAILURES else "INTRADAY_UNAVAILABLE"
        _set_envelope(
            runtime,
            quote_ids,
            last_success,
            previous.time_policy if previous is not None else SKEW_POLICY,
        )
        for rule in _rules(session):
            rule.last_quote_id = None


def _command(session, request_id, request_hash):
    saved = session.get(IntradayCommand, request_id)
    if saved is None:
        return None
    if saved.request_hash != request_hash:
        raise IntradayRejected("INTRADAY_COMMAND_CONFLICT", 409)
    return _admit_command(saved)


def _admit_command(row):
    try:
        receipt = CommandView.model_validate(deepcopy(row.payload))
        if receipt.request_id != row.request_id or receipt.rule.updated_at != row.created_at:
            raise ValueError
        rule = receipt.rule
        if rule.version == 1:
            request = {
                "action": "create",
                "request_id": receipt.request_id,
                "instrument_id": rule.instrument_id,
                "side": rule.side,
                "direction": rule.direction,
                "threshold": rule.threshold,
            }
            if (
                not rule.enabled
                or rule.created_at != rule.updated_at
                or rule.id != str(uuid5(_RULE_NAMESPACE, receipt.request_id))
            ):
                raise ValueError
        else:
            request = {
                "action": "enabled",
                "rule_id": rule.id,
                "request_id": receipt.request_id,
                "expected_version": rule.version - 1,
                "enabled": rule.enabled,
            }
        if digest(request) != row.request_hash:
            raise ValueError
        return deepcopy(row.payload)
    except Exception:
        raise IntradayRejected("INTRADAY_SAVED_COMMAND_INVALID") from None


def _admit_event(row, quotes, rules, versions, now):
    try:
        saved = SavedEvent.model_validate(deepcopy(row.payload))
        fact = quotes[saved.quote_id]
        previous = quotes[saved.previous_quote_id]
        quote, previous_quote = _admit_quote(fact), _admit_quote(previous)
        original_rule = saved.rule_snapshot
        current_rule = rules[saved.rule_id]
        if (
            saved.id != row.id
            or saved.rule_id != row.rule_id
            or saved.quote_id != row.quote_id
            or saved.triggered_at != row.triggered_at
            or saved.id != digest({"rule_id": saved.rule_id, "quote_id": saved.quote_id})
            or saved.rule_id != original_rule.id
            or saved.rule_version != original_rule.version
            or versions.get((original_rule.id, original_rule.version)) != original_rule
            or original_rule.version > current_rule.version
            or not original_rule.enabled
            or any(
                getattr(saved, key) != getattr(original_rule, key)
                for key in ("instrument_id", "side", "direction", "threshold")
            )
            or any(
                getattr(original_rule, key) != current_rule.payload[key]
                for key in ("instrument_id", "side", "direction", "threshold")
            )
            or original_rule.created_at != current_rule.created_at
            or original_rule.updated_at > previous.quote_at
            or saved.time_policy == SKEW_POLICY
            and original_rule.updated_at > previous.received_at
            or not previous.quote_at < fact.quote_at
            or not fact.received_at == saved.triggered_at <= now
            or (saved.time_policy == SKEW_POLICY) != (fact.clock_policy is not None)
            or saved.quote_at != fact.quote_at
            or saved.valid_until
            != (
                source_deadline(fact.quote_at, fact.received_at, fact.clock_policy)
                if saved.time_policy == SKEW_POLICY
                else fact.quote_at + MAX_AGE
            )
            or saved.instrument_id != quote.instrument_id
            or saved.name != quote.name
            or saved.price != quote.price
            or saved.source_id != fact.source_id
            or fact.source_id != previous.source_id
            or fact.source_key != previous.source_key
            or previous.instrument_id != fact.instrument_id
            or quote.market_status != "trading"
            or previous_quote.market_status != "trading"
            or not is_fresh(fact.quote_at, fact.received_at, saved.triggered_at, fact.clock_policy)
            or not comparable(
                previous.quote_at,
                previous.received_at,
                fact.quote_at,
                fact.received_at,
                saved.time_policy or LEGACY_POLICY,
                previous_clock_policy=previous.clock_policy,
                clock_policy=fact.clock_policy,
            )
            or previous.quote_at.astimezone(_ZONE).date() != fact.quote_at.astimezone(_ZONE).date()
            or saved.time_policy == SKEW_POLICY
            and (previous.quote_at.astimezone(_ZONE).hour < 12)
            != (fact.quote_at.astimezone(_ZONE).hour < 12)
            or not crossed(previous_quote.price, quote.price, saved.threshold, saved.direction)
        ):
            raise ValueError
        return {
            key: deepcopy(value) for key, value in row.payload.items() if key != "rule_snapshot"
        }
    except IntradayRejected:
        raise
    except Exception:
        raise IntradayRejected("INTRADAY_SAVED_EVENT_INVALID") from None


def _save_command(session, request_id, request_hash, rule, now):
    receipt = {
        "contract": "intraday-command/v1",
        "request_id": request_id,
        "status": "confirmed",
        "rule": _rule_dto(rule),
    }
    session.add(
        IntradayCommand(
            request_id=request_id, request_hash=request_hash, created_at=now, payload=receipt
        )
    )
    return receipt


def _rule_source(session, settings, instrument_id, now):
    url = configured_source(settings) if settings is not None else None
    runtime = session.get(IntradayRuntime, "collector")
    envelope = _envelope(runtime) if runtime is not None else None
    window = COMPARISON_MAX_GAP if envelope is not None else MAX_AGE
    if (
        url is None
        or runtime is None
        or runtime.source_key != _source_key(url)
        or runtime.status != "ready"
        or not runtime.checked_at <= now < runtime.checked_at + window
    ):
        raise IntradayRejected("INTRADAY_SOURCE_NOT_READY", 409)
    rows = _admit_runtime(session, runtime, now)
    matches = [row for row in rows if row.instrument_id == instrument_id]
    if len(matches) != 1:
        raise IntradayRejected("INTRADAY_INSTRUMENT_NOT_AVAILABLE", 409)
    fact = matches[0]
    quote = _admit_quote(fact)
    acceptable = (
        admitted_at_receipt(fact.quote_at, fact.received_at, fact.clock_policy)
        and now < fact.received_at + COMPARISON_MAX_GAP
        if envelope is not None
        else is_fresh(fact.quote_at, fact.received_at, now, fact.clock_policy)
    )
    if fact.source_key != runtime.source_key or quote.market_status == "trading" and not acceptable:
        raise IntradayRejected("INTRADAY_SOURCE_NOT_READY", 409)


def create_rule(engine, command, *, settings=None, now=None):
    command = CreateRule.model_validate(command.model_dump())
    request_hash = digest({"action": "create", **command.model_dump()})
    with Session(engine) as session, session.begin():
        _lock(session)
        prior = _command(session, command.request_id, request_hash)
        if prior is not None:
            return prior
        checked_at = _time(now)
        _rule_source(session, settings, command.instrument_id, checked_at)
        if session.scalar(select(func.count()).select_from(IntradayRule)) >= MAX_RULES:
            raise IntradayRejected("INTRADAY_RULE_CAPACITY", 409)
        rule = IntradayRule(
            id=str(uuid5(_RULE_NAMESPACE, command.request_id)),
            version=1,
            instrument_id=command.instrument_id,
            enabled=True,
            created_at=checked_at,
            updated_at=checked_at,
            payload=command.model_dump(exclude={"request_id"}),
            last_quote_id=None,
        )
        session.add(rule)
        session.flush()
        receipt = _save_command(session, command.request_id, request_hash, rule, checked_at)
    return receipt


def set_enabled(engine, rule_id, command, *, settings=None, now=None):
    request_identity(rule_id)
    command = SetRuleEnabled.model_validate(command.model_dump())
    request_hash = digest({"action": "enabled", "rule_id": rule_id, **command.model_dump()})
    with Session(engine) as session, session.begin():
        _lock(session)
        prior = _command(session, command.request_id, request_hash)
        if prior is not None:
            return prior
        checked_at = _time(now)
        rule = session.get(IntradayRule, rule_id)
        if rule is None:
            raise IntradayRejected("INTRADAY_RULE_NOT_FOUND", 404)
        _rule_dto(rule)
        if rule.version != command.expected_version:
            raise IntradayRejected("INTRADAY_RULE_VERSION_CONFLICT", 409)
        if checked_at < rule.updated_at or rule.version == 2147483647:
            raise IntradayRejected("INTRADAY_CLOCK_INVALID", 409)
        if command.enabled:
            _rule_source(session, settings, rule.instrument_id, checked_at)
        rule.version += 1
        rule.enabled = command.enabled
        rule.updated_at = checked_at
        rule.last_quote_id = None
        receipt = _save_command(session, command.request_id, request_hash, rule, checked_at)
    return receipt


def read_command(engine, request_id):
    request_identity(request_id)
    with engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
        with connection.begin(), Session(connection, autoflush=False) as session:
            connection.execute(text("SET TRANSACTION READ ONLY"))
            _target(session)
            row = session.get(IntradayCommand, request_id)
            if row is None:
                raise IntradayRejected("INTRADAY_COMMAND_NOT_FOUND", 404)
            return _admit_command(row)


def empty_monitor(*, now=None, legacy=False):
    return empty(_time(now), legacy=legacy)


def read_monitor(engine, settings, *, now=None):
    url = configured_source(settings)
    if engine is None:
        if url is not None:
            raise IntradayRejected("INTRADAY_DATABASE_UNAVAILABLE")
        return empty_monitor(now=now)
    with engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
        with connection.begin(), Session(connection, autoflush=False) as session:
            connection.execute(text("SET TRANSACTION READ ONLY"))
            _target(session)
            checked_at = _time(now)
            runtime = session.get(IntradayRuntime, "collector")
            legacy = runtime is not None and _envelope(runtime) is None
            result = empty_monitor(now=checked_at, legacy=legacy)
            rule_rows = _rules(session)
            result["rules"] = [_rule_dto(row) for row in rule_rows]
            events = session.scalars(
                select(IntradayEvent)
                .order_by(IntradayEvent.triggered_at.desc(), IntradayEvent.id.desc())
                .limit(ALERT_LIMIT + 1)
            ).all()
            try:
                event_models = [SavedEvent.model_validate(deepcopy(row.payload)) for row in events]
            except Exception:
                raise IntradayRejected("INTRADAY_SAVED_EVENT_INVALID") from None
            if legacy and any(item.time_policy is not None for item in event_models):
                legacy = False
                result = empty_monitor(now=checked_at)
                result["rules"] = [_rule_dto(row) for row in rule_rows]
            event_quote_ids = {
                identity
                for item in event_models
                for identity in (item.quote_id, item.previous_quote_id)
            }
            event_quotes = {
                row.id: row
                for row in session.scalars(
                    select(IntradayQuote).where(IntradayQuote.id.in_(event_quote_ids))
                ).all()
            }
            rule_map = {row.id: row for row in rule_rows}
            event_versions = _confirmed_versions(
                session, [(item.rule_id, item.rule_version) for item in event_models]
            )
            admitted_events = [
                _admit_event(row, event_quotes, rule_map, event_versions, checked_at)
                for row in events
            ]
            for item, saved in zip(admitted_events, event_models, strict=True):
                item["active"] = False
                if not legacy:
                    item["time_policy"] = saved.time_policy or LEGACY_POLICY
            result["alerts"] = admitted_events[:ALERT_LIMIT]
            result["has_more_alerts"] = len(events) > ALERT_LIMIT
            if url is None:
                return result
            result["quote_status"] = "unavailable"
            if not legacy:
                result["availability"] = "waiting"
            if runtime is None or runtime.source_key != _source_key(url):
                result["last_error_code"] = "INTRADAY_AWAITING_SOURCE"
                return result
            facts = _admit_runtime(session, runtime, checked_at)
            result["source_id"] = runtime.source_id
            result["last_error_code"] = runtime.last_error_code
            if legacy:
                legacy_view(result, facts, runtime, checked_at, _admit_quote)
            else:
                envelope = _envelope(runtime)
                if envelope is None:
                    return result  # Policy transition has not collected its first sample yet.
                snapshot_view(result, facts, runtime, envelope, checked_at, _admit_quote)
            return activate(
                result, facts, runtime, event_quotes, rule_map, checked_at, _admit_quote
            )
