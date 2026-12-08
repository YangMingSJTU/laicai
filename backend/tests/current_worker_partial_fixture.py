"""Current0045 partial sealed TEST terminal inputs, not market data or financial permission.

Preparation submits the original partial-chain orders but does not confirm, apply actions,
value accounts or compare them. A priced scenario publishes exactly one NEW
raw synthetic C sample through the normal pipeline, never filling prior gaps.
"""

from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import MappingProxyType
from unittest.mock import patch

import current_worker_partial_chain_fixture as chain
from account_matrix_fixtures import key
from sqlalchemy import select
from sqlalchemy.orm import Session

from laicai.execution import (
    benchmark_sources,
    corporate_sources,
    readiness,
    replay,
    resume_gate,
    valuation,
    valuation_sources,
)
from laicai.market.models import (
    BarRevision,
    CalendarSnapshot,
    DataSnapshot,
    Observation,
    SnapshotBar,
    StrategyVersion,
)
from laicai.research import pipeline

CONTRACT = "current-worker-partial-fixture/v1"
HEAD = chain.HEAD
MARKER = "synthetic:current-worker-partial/post-unit-no-market-data-or-real-performance"
PRICE = Decimal("50.5")
VARIANTS = ("priced",)
_KEYS = {
    "contract",
    "schema_revision",
    "database",
    "chain",
    "variant",
    "valuation",
    "corporate",
    "context_hash",
}
_PUBLICATION_KEYS = {"snapshot_id", "bar_id", "observation_id"}
scenario = chain.scenario
synthetic_times = chain.synthetic_times


def reject(code):
    raise RuntimeError("CURRENT_PARTIAL_" + code)


def utc_now():
    return datetime.now(UTC)


def _frame(value):
    original = value["chain"]
    return chain.scenario(chain._stamp(original["anchor_utc"]), original["token"])


def price_batch(frame, received_at):
    """One explicitly synthetic latest-close sample; no invented intervening days."""
    received_at = chain._time(received_at)
    as_of = chain._stamp(chain.synthetic_times(frame)["last_completed_close"])
    if not (
        chain.split_for(frame).effective_at
        < as_of
        <= received_at
        < chain._stamp(chain.synthetic_times(frame)["next_close"])
    ):
        reject("PRICE_TIME_INVALID")
    source = pipeline.SourceEvidence(
        source_id="worker-partial-price-" + frame.identity.symbol,
        evidence_hash=replay.digest(
            [MARKER, frame.identity.id, "terminal-price-50.5-post-split-2:1"]
        ),
        reviewed_at=received_at,
        covered_start=as_of.date(),
        covered_end=as_of.date(),
        normalization_version="test-partial-post-unit-price/v1",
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
        turnover=Decimal("5050000"),
        completed_at=as_of,
        received_at=received_at,
        source_published_at=None,
        raw_hash=replay.digest(
            [
                MARKER,
                frame.identity.id,
                replay.encode(as_of),
                replay.encode(received_at),
                "50.5",
                "post-split-2:1",
            ]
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
    sealed_at = chain._time(sealed_at)
    if price is None:
        reject("PRICE_REQUIRED")
    as_of = chain._stamp(chain.synthetic_times(frame)["last_completed_close"])
    calendar = valuation_sources.CalendarReceipt(
        "worker-partial-calendar-" + frame.identity.symbol,
        replay.digest([MARKER, "calendar", frame.identity.id, replay.encode(frame.calendar)]),
        frame.calendar,
        sealed_at,
        "UTC",
    )
    actions = valuation.ActionCoverage(
        "worker-partial-actions-" + frame.identity.symbol,
        replay.digest(
            [
                MARKER,
                "original-nonempty-terms",
                frame.identity.id,
                replay.encode(chain.actions_for(frame)),
            ]
        ),
        frame.identity.id,
        frame.identity.currency,
        frame.calendar.covers_from,
        frame.calendar.covers_through,
        sealed_at,
        sealed_at,
        True,
        chain.actions_for(frame),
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


def corporate_for(frame, sealed_at):
    """Freeze the independent source envelope once before the first Worker."""
    at = chain._stamp(chain.synthetic_times(frame)["submitted_at"])
    _, bundle, registry = chain.readiness_bundle(frame, at)
    return chain.corporate_inputs(frame, bundle.actions, registry, sealed_at)


def _corporate_payload(supplied, registry, finals):
    return {
        "supplied": resume_gate.registry_payload(supplied),
        "registry": resume_gate.registry_payload(registry),
        "finalization_approvals": resume_gate.registry_payload(finals),
    }


def _decode_corporate(value):
    try:
        saved = value["corporate"]
        if type(saved) is not dict or set(saved) != {
            "supplied",
            "registry",
            "finalization_approvals",
        }:
            reject("CORPORATE_ENCODING_INVALID")
        supplied = benchmark_sources._decode(corporate_sources.CorporateInput, saved["supplied"])
        registry = benchmark_sources._decode(readiness.TrustedRegistry, saved["registry"])
        if type(saved["finalization_approvals"]) is not list:
            reject("CORPORATE_ENCODING_INVALID")
        finals = tuple(
            benchmark_sources._decode(corporate_sources.FinalizationApproval, item)
            for item in saved["finalization_approvals"]
        )
        if _corporate_payload(supplied, registry, finals) != saved:
            reject("CORPORATE_ENCODING_INVALID")
        return supplied, registry, finals
    except (ValueError, TypeError, KeyError, AttributeError, ArithmeticError):
        reject("CORPORATE_ENCODING_INVALID")


def validate_descriptor(value):
    if type(value) is not dict or set(value) != _KEYS:
        reject("DESCRIPTOR_INVALID")
    if value["contract"] != CONTRACT or value["schema_revision"] != HEAD:
        reject("DESCRIPTOR_INVALID")
    original = chain.validate_descriptor(value["chain"])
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
    start = chain._stamp(original["evidence_recorded_at"])
    end = chain._stamp(original["synthetic_times"]["next_close"])
    if not start <= sealed_at < end:
        reject("INPUT_TIME_INVALID")
    publication, price = value["valuation"]["price_publication"], None
    if (
        type(publication) is not dict
        or set(publication) != _PUBLICATION_KEYS
        or any(
            type(item) is not str or not chain._HASH.fullmatch(item)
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
    corporate = _decode_corporate(value)
    if corporate != corporate_for(frame, sealed_at):
        reject("FROZEN_CORPORATE_INPUT_MISMATCH")
    if (
        type(value["context_hash"]) is not str
        or not chain._HASH.fullmatch(value["context_hash"])
        or value["context_hash"]
        != replay.digest({k: v for k, v in value.items() if k != "context_hash"})
    ):
        reject("DESCRIPTOR_HASH_INVALID")
    return value


def frozen_inputs(value):
    """Return the originally sealed dataclasses; never re-date a restart input."""
    return _decode_inputs(validate_descriptor(value))


def frozen_corporate_inputs(value):
    """Return original corporate dataclasses without adopting a new receipt time."""
    return _decode_corporate(validate_descriptor(value))


def prepare_submitted(connection, anchor, token, variant="priced"):
    if type(variant) is not str or variant not in VARIANTS:
        reject("VARIANT_INVALID")
    original = chain.prepare_submitted(connection, anchor, token)
    frame = chain.scenario(chain._stamp(original["anchor_utc"]), token)
    publication, price = None, None
    with Session(connection) as session, session.begin():
        chain.confirmation._guard(session, original["database"])
        received_at = chain._time(utc_now())
        batch = price_batch(frame, received_at)
        prepared, identifiers, input_hash = _price_identifiers(batch)
        # Unlike A's historical helper, this timestamp is another ACTUAL
        # UTC sample, not cutoff + one second invented in the future.
        observed_at = chain._time(utc_now())
        if observed_at < received_at:
            reject("PRICE_TIME_INVALID")
        written = pipeline.commit_observation(
            session,
            prepared,
            run_id=key("partial-post-unit-price"),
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
        corporate = corporate_for(frame, supplied.calendar.recorded_at)
        value = {
            "contract": CONTRACT,
            "schema_revision": HEAD,
            "database": original["database"],
            "chain": original,
            "variant": variant,
            "valuation": {
                "supplied": replay.encode(supplied),
                "registry": resume_gate.registry_payload(registry),
                "price_publication": publication,
            },
            "corporate": _corporate_payload(*corporate),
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


def retained(session, value, now, *, target_identity=None):
    """Recheck original raw publication/member/bytes and detached inputs, SELECT only."""
    value = validate_descriptor(value)
    now = chain._time(now)
    source = chain.retained(session, value["chain"], now, target_identity=target_identity)
    supplied, registry = frozen_inputs(value)
    if not supplied.calendar.recorded_at <= now:
        reject("INPUT_FROM_FUTURE")
    frame = source["frame"]
    with session.no_autoflush:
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
            <= chain._time(observed.observed_at)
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


def seal_after_commit(session, value, now=None, *, target_identity=None):
    value = validate_descriptor(value)
    now = utc_now() if now is None else now
    chain.seal_after_commit(session, value["chain"], now, target_identity=target_identity)
    retained(session, value, now, target_identity=target_identity)
    return value


@contextmanager
def provide_inputs(session, value, now, *, target_identity=None):
    """Install only the same originally sealed TEST inputs on source or target."""
    supplied, registry = retained(session, value, now, target_identity=target_identity)
    corporate, corporate_registry, finals = frozen_corporate_inputs(value)
    instrument_id = value["chain"]["instrument_id"]
    providers = MappingProxyType({instrument_id: lambda *_: supplied})
    session = None
    del value, target_identity
    with (
        patch.object(
            corporate_sources,
            "PROVIDERS",
            MappingProxyType({instrument_id: lambda *_: corporate}),
        ),
        patch.object(corporate_sources, "TRUSTED_REGISTRY", corporate_registry),
        patch.object(corporate_sources, "FINALIZATION_APPROVALS", finals),
        patch.object(valuation_sources, "PROVIDERS", providers),
        patch.object(valuation_sources, "TRUSTED_REGISTRY", registry),
    ):
        yield
