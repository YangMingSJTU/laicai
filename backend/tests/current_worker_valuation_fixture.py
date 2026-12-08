"""T18D sealed TEST terminal inputs, not market data or financial permission.

Preparation submits B's original orders but does not confirm, apply actions,
value accounts or compare them. A priced scenario publishes exactly one NEW
raw synthetic C sample through the normal pipeline, never filling prior gaps.
"""

from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import MappingProxyType
from unittest.mock import patch

import current_worker_dividend_fixture as dividend
from account_matrix_fixtures import key
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from laicai.execution import benchmark_sources, replay, resume_gate, valuation, valuation_sources
from laicai.market.models import (
    BarRevision,
    CalendarSnapshot,
    DataSnapshot,
    Observation,
    SnapshotBar,
    StrategyVersion,
)
from laicai.research import pipeline

CONTRACT = "current-worker-valuation-fixture/v1"
HEAD = dividend.HEAD
MARKER = "synthetic:current-worker-valuation/no-market-data-or-real-performance"
PRICE = Decimal("101")
VARIANTS = ("missing", "priced")
_KEYS = {
    "contract",
    "schema_revision",
    "database",
    "dividend",
    "variant",
    "valuation",
    "context_hash",
}
_PUBLICATION_KEYS = {"snapshot_id", "bar_id", "observation_id"}
scenario = dividend.scenario
synthetic_times = dividend.synthetic_times


def reject(code):
    raise RuntimeError("CURRENT_VALUATION_" + code)


def utc_now():
    return datetime.now(UTC)


def _frame(value):
    original = value["dividend"]
    return dividend.scenario(dividend._stamp(original["anchor_utc"]), original["token"])


def price_batch(frame, received_at):
    """One explicitly synthetic latest-close sample; no invented intervening days."""
    received_at = dividend._time(received_at)
    as_of = dividend._stamp(dividend.synthetic_times(frame)["last_completed_close"])
    if not as_of <= received_at < dividend._stamp(dividend.synthetic_times(frame)["next_close"]):
        reject("PRICE_TIME_INVALID")
    source = pipeline.SourceEvidence(
        source_id="worker-valuation-price-" + frame.identity.symbol,
        evidence_hash=replay.digest([MARKER, frame.identity.id, "terminal-price-101"]),
        reviewed_at=received_at,
        covered_start=as_of.date(),
        covered_end=as_of.date(),
        normalization_version="test-terminal-price/v1",
        currency=frame.identity.currency,
        evidence_refs=(MARKER, "synthetic:one-new-C-raw-quote-not-an-exchange-price"),
    )
    bar = pipeline.BarInput(
        trading_date=as_of.date(),
        open=PRICE,
        high=PRICE,
        low=PRICE,
        close=PRICE,
        volume=Decimal("100000"),
        turnover=Decimal("10100000"),
        completed_at=as_of,
        received_at=received_at,
        source_published_at=None,
        raw_hash=replay.digest(
            [MARKER, frame.identity.id, replay.encode(as_of), replay.encode(received_at), "101"]
        ),
    )
    return pipeline.ObservationBatch(
        instrument_id=frame.identity.id,
        data_mode="fixture",
        decision_date=as_of.date(),
        cutoff=received_at,
        kind="backfill",
        source=source,
        calendar=frame.initial_batch.calendar,
        bars=(bar,),
    )


def _price_identifiers(batch):
    prepared = pipeline.prepare_batch(batch)
    bar_id = pipeline.digest({"instrument": batch.instrument_id, "bar": prepared.bar_hashes[0]})
    input_hash = pipeline.digest(
        {
            "bars": [bar_id],
            "calendar": prepared.calendar_hash,
            "strategy": pipeline.STRATEGY_ID,
            "strategy_code": pipeline.STRATEGY_CODE_HASH,
            "decision_date": batch.decision_date.isoformat(),
        }
    )
    return (
        prepared,
        {
            "snapshot_id": pipeline.digest(
                {"input_hash": input_hash, "cutoff": pipeline.utc_string(batch.cutoff)}
            ),
            "bar_id": bar_id,
            "observation_id": pipeline.digest(
                {"input_hash": input_hash, "instrument": batch.instrument_id, "kind": "backfill"}
            ),
        },
        input_hash,
    )


def _source_inputs(frame, sealed_at, price=None):
    sealed_at = dividend._time(sealed_at)
    as_of = dividend._stamp(dividend.synthetic_times(frame)["last_completed_close"])
    calendar = valuation_sources.CalendarReceipt(
        "worker-valuation-calendar-" + frame.identity.symbol,
        replay.digest([MARKER, "calendar", frame.identity.id, replay.encode(frame.calendar)]),
        frame.calendar,
        sealed_at,
        "UTC",
    )
    action = dividend.dividend_for(frame)
    actions = valuation.ActionCoverage(
        "worker-valuation-actions-" + frame.identity.symbol,
        replay.digest(
            [MARKER, "original-nonempty-terms", frame.identity.id, replay.encode(action)]
        ),
        frame.identity.id,
        frame.identity.currency,
        frame.calendar.covers_from,
        frame.calendar.covers_through,
        sealed_at,
        sealed_at,
        True,
        (action,),
    )
    supplied = valuation_sources.ValuationInput(
        as_of, calendar, () if price is None else (price,), actions
    )
    items = [("calendar", calendar), ("actions", actions)]
    if price is not None:
        items.insert(1, ("market", price))
    registry = tuple(
        valuation_sources.Approval(
            category,
            item.source_id,
            valuation_sources.input_digest(item),
            frame.identity.id,
            frame.identity.currency,
            "UTC",
            "fixture",
            sealed_at,
            frame.calendar.covers_from,
            frame.calendar.covers_through,
            timedelta(days=30),
        )
        for category, item in items
    )
    return supplied, registry


def _decode_inputs(value):
    try:
        supplied = benchmark_sources._decode(
            valuation_sources.ValuationInput, value["valuation"]["supplied"]
        )
        registry = tuple(
            benchmark_sources._decode(valuation_sources.Approval, item)
            for item in value["valuation"]["registry"]
        )
        if (
            replay.encode(supplied) != value["valuation"]["supplied"]
            or resume_gate.registry_payload(registry) != value["valuation"]["registry"]
        ):
            reject("INPUT_ENCODING_INVALID")
    except (ValueError, TypeError, KeyError, AttributeError, ArithmeticError):
        reject("INPUT_ENCODING_INVALID")
    return supplied, registry


def validate_descriptor(value):
    if type(value) is not dict or set(value) != _KEYS:
        reject("DESCRIPTOR_INVALID")
    if value["contract"] != CONTRACT or value["schema_revision"] != HEAD:
        reject("DESCRIPTOR_INVALID")
    original = dividend.validate_descriptor(value["dividend"])
    if (
        type(value["database"]) is not str
        or value["database"] != original["database"]
        or type(value["variant"]) is not str
        or value["variant"] not in VARIANTS
        or type(value["valuation"]) is not dict
        or set(value["valuation"]) != {"supplied", "registry", "price_publication"}
        or type(value["valuation"]["supplied"]) is not dict
        or type(value["valuation"]["registry"]) is not list
    ):
        reject("DESCRIPTOR_INVALID")
    supplied, registry = _decode_inputs(value)
    frame = _frame(value)
    sealed_at = supplied.calendar.recorded_at
    start = dividend._stamp(original["evidence_recorded_at"])
    end = dividend._stamp(original["synthetic_times"]["next_close"])
    if not start <= sealed_at < end:
        reject("INPUT_TIME_INVALID")
    publication, price = value["valuation"]["price_publication"], None
    if value["variant"] == "missing":
        if publication is not None or supplied.prices:
            reject("PRICE_VARIANT_INVALID")
    else:
        if (
            type(publication) is not dict
            or set(publication) != _PUBLICATION_KEYS
            or any(
                type(item) is not str or not dividend._HASH.fullmatch(item)
                for item in publication.values()
            )
            or len(supplied.prices) != 1
        ):
            reject("PRICE_VARIANT_INVALID")
        price = supplied.prices[0]
        if not start <= price.recorded_at <= sealed_at:
            reject("PRICE_TIME_INVALID")
        batch = price_batch(frame, price.recorded_at)
        _, identifiers, input_hash = _price_identifiers(batch)
        expected = valuation.PriceReceipt(
            batch.source.source_id,
            identifiers["snapshot_id"],
            identifiers["bar_id"],
            input_hash,
            valuation_sources.kernel.Price(
                frame.identity.id,
                frame.identity.currency,
                PRICE,
                batch.bars[0].completed_at,
                price.recorded_at,
                "raw",
            ),
            price.recorded_at,
        )
        if price != expected or publication != identifiers:
            reject("PRICE_BINDING_INVALID")
    expected_supplied, expected_registry = _source_inputs(frame, sealed_at, price)
    if supplied != expected_supplied or registry != expected_registry:
        reject("FROZEN_INPUT_MISMATCH")
    if (
        type(value["context_hash"]) is not str
        or not dividend._HASH.fullmatch(value["context_hash"])
        or value["context_hash"]
        != replay.digest({k: v for k, v in value.items() if k != "context_hash"})
    ):
        reject("DESCRIPTOR_HASH_INVALID")
    return value


def frozen_inputs(value):
    """Return the originally sealed dataclasses; never re-date a restart input."""
    return _decode_inputs(validate_descriptor(value))


def prepare_submitted(connection, anchor, token, variant):
    if type(variant) is not str or variant not in VARIANTS:
        reject("VARIANT_INVALID")
    original = dividend.prepare_submitted(connection, anchor, token)
    frame = dividend.scenario(dividend._stamp(original["anchor_utc"]), token)
    publication, price = None, None
    with Session(connection) as session, session.begin():
        dividend.confirmation._guard(session, original["database"])
        if variant == "priced":
            received_at = dividend._time(utc_now())
            batch = price_batch(frame, received_at)
            prepared, identifiers, input_hash = _price_identifiers(batch)
            # Unlike A's historical helper, this timestamp is another ACTUAL
            # UTC sample, not cutoff + one second invented in the future.
            observed_at = dividend._time(utc_now())
            if observed_at < received_at:
                reject("PRICE_TIME_INVALID")
            written = pipeline.commit_observation(
                session,
                prepared,
                run_id=key("D-terminal-price"),
                attempt=1,
                observed_at=observed_at,
            )
            if (
                written.snapshot_id != identifiers["snapshot_id"]
                or written.observation_id != identifiers["observation_id"]
                or written.kind != "backfill"
                or written.reused
                or written.status != "unavailable"
            ):
                reject("PRICE_PUBLICATION_INVALID")
            publication = identifiers
            price = valuation.PriceReceipt(
                batch.source.source_id,
                identifiers["snapshot_id"],
                identifiers["bar_id"],
                input_hash,
                valuation_sources.kernel.Price(
                    frame.identity.id,
                    frame.identity.currency,
                    PRICE,
                    batch.bars[0].completed_at,
                    received_at,
                    "raw",
                ),
                received_at,
            )
        supplied, registry = _source_inputs(frame, utc_now(), price)
        value = {
            "contract": CONTRACT,
            "schema_revision": HEAD,
            "database": original["database"],
            "dividend": original,
            "variant": variant,
            "valuation": {
                "supplied": replay.encode(supplied),
                "registry": resume_gate.registry_payload(registry),
                "price_publication": publication,
            },
        }
        value["context_hash"] = replay.digest(value)
        return validate_descriptor(value)


def _same_fields(row, expected):
    if row is None:
        return False
    for name, item in expected.items():
        actual = getattr(row, name, None)
        if type(item) in (dict, list):
            if type(actual) is not type(item) or replay.digest(actual) != replay.digest(item):
                return False
        elif type(item) is bool:
            if type(actual) is not bool or actual != item:
                return False
        elif actual != item:
            return False
    return True


def retained(session, value, now):
    """Recheck original raw publication/member/bytes and detached inputs, SELECT only."""
    value = validate_descriptor(value)
    now = dividend._time(now)
    source = dividend.retained(session, value["dividend"], now)
    supplied, registry = frozen_inputs(value)
    if not supplied.calendar.recorded_at <= now:
        reject("INPUT_FROM_FUTURE")
    frame = source["frame"]
    with session.no_autoflush:
        if value["variant"] == "missing":
            count = session.scalar(
                select(func.count())
                .select_from(BarRevision)
                .where(
                    BarRevision.instrument_id == frame.identity.id,
                    BarRevision.trading_date == supplied.as_of.date(),
                )
            )
            if type(count) is not int or count != 0:
                reject("UNEXPECTED_TERMINAL_PRICE")
        else:
            price = supplied.prices[0]
            batch = price_batch(frame, price.recorded_at)
            prepared, publication, input_hash = _price_identifiers(batch)
            bar = session.get(BarRevision, publication["bar_id"])
            snapshot = session.get(DataSnapshot, publication["snapshot_id"])
            observed = session.get(Observation, publication["observation_id"])
            calendar = session.get(CalendarSnapshot, prepared.calendar_hash)
            version = session.get(StrategyVersion, pipeline.STRATEGY_ID)
            bar_fields = {
                **batch.bars[0].model_dump(exclude={"is_complete"}),
                "id": publication["bar_id"],
                "instrument_id": frame.identity.id,
                "data_mode": "fixture",
                "source_id": batch.source.source_id,
                "source_evidence": batch.source.model_dump(mode="json"),
                "normalization_version": batch.source.normalization_version,
                "price_basis": "unadjusted",
                "currency": frame.identity.currency,
                "volume_unit": "share",
                "content_hash": prepared.bar_hashes[0],
                "revises_id": None,
            }
            calendar_fields = {
                "id": prepared.calendar_hash,
                "venue": "TEST",
                "timezone": "UTC",
                "data_mode": "fixture",
                "covered_start": batch.calendar.covered_start,
                "covered_end": batch.calendar.covered_end,
                "as_of": batch.calendar.as_of,
                "verified": True,
                "sessions": [item.model_dump(mode="json") for item in batch.calendar.sessions],
                "evidence": batch.calendar.model_dump(mode="json", exclude={"sessions"}),
            }
            snapshot_fields = {
                "id": publication["snapshot_id"],
                "instrument_id": frame.identity.id,
                "calendar_id": prepared.calendar_hash,
                "data_mode": "fixture",
                "decision_date": batch.decision_date,
                "cutoff": price.recorded_at,
                "input_hash": input_hash,
                "quality": {"status": "valid", "sample_count": 1, "price_basis": "unadjusted"},
            }
            observation_fields = {
                "id": publication["observation_id"],
                "instrument_id": frame.identity.id,
                "strategy_version_id": pipeline.STRATEGY_ID,
                "snapshot_id": publication["snapshot_id"],
                "input_hash": input_hash,
                "decision_date": batch.decision_date,
                "kind": "backfill",
                "status": "unavailable",
                "reason_code": "INSUFFICIENT_SAMPLES",
                "ma5": None,
                "ma20": None,
            }
            if (
                not _same_fields(bar, bar_fields)
                or not _same_fields(snapshot, snapshot_fields)
                or not _same_fields(calendar, calendar_fields)
                or type(calendar.verified) is not bool
                or not _same_fields(observed, observation_fields)
                or not _same_fields(
                    version,
                    {
                        "code_hash": pipeline.STRATEGY_CODE_HASH,
                        "parameters": pipeline.STRATEGY_PARAMETERS,
                        "output_type": "trend_observation",
                    },
                )
                or not price.recorded_at
                <= dividend._time(observed.observed_at)
                <= supplied.calendar.recorded_at
                <= now
            ):
                reject("PERSISTED_PRICE_INVALID")
            members = session.execute(
                select(SnapshotBar.position, SnapshotBar.bar_id)
                .where(SnapshotBar.snapshot_id == publication["snapshot_id"])
                .order_by(SnapshotBar.position)
            ).all()
            if members != [(0, publication["bar_id"])]:
                reject("PERSISTED_PRICE_MEMBERS_INVALID")
    return supplied, registry


def seal_after_commit(session, value, now=None):
    value = validate_descriptor(value)
    now = utc_now() if now is None else now
    dividend.seal_after_commit(session, value["dividend"], now)
    retained(session, value, now)
    return value


@contextmanager
def provide_inputs(session, value, now):
    supplied, registry = retained(session, value, now)
    original = value["dividend"]
    providers = MappingProxyType({original["instrument_id"]: lambda *_: supplied})
    with (
        dividend.provide_inputs(session, original, now),
        patch.object(valuation_sources, "PROVIDERS", providers),
        patch.object(valuation_sources, "TRUSTED_REGISTRY", registry),
    ):
        yield
