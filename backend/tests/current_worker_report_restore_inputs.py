"""Detached TEST inputs for G's separately owned restored database.

The original F descriptor remains a source-database provenance object. This
module never calls F's source-database retained guard, changes that object,
opens a connection, or writes a financial fact. The caller owns the RR/read-only
Session and separately verifies the full restored catalog/business snapshots.
"""

from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
from types import MappingProxyType
from unittest.mock import patch

import current_worker_restore_database as restore_database
import current_worker_split_fixture as fixture
from sqlalchemy import select, text

from laicai.execution import (
    accounts,
    benchmark_sources,
    corporate_sources,
    evidence,
    readiness,
    registered_signal_contract,
    replay,
    resume_gate,
    valuation_sources,
)
from laicai.execution.models import SimulationAccount
from laicai.market.models import (
    BarRevision,
    CalendarSnapshot,
    DataSnapshot,
    Instrument,
    Observation,
    SnapshotBar,
    StrategyVersion,
)
from laicai.research.strategies.models import StrategyRelease

CONTRACT = "current-worker-report-restore-inputs/v1"
HEAD = fixture.HEAD
PREFIX = "CURRENT_REPORT_RESTORE_INPUT_"
ERROR_CODES = frozenset(
    PREFIX + name
    for name in (
        "TARGET_IDENTITY_INVALID",
        "TARGET_IDENTITY_MISMATCH",
        "READ_ONLY_REQUIRED",
        "CURRENT_VERSION_REQUIRED",
        "SOURCE_TARGET_MUST_DIFFER",
        "DESCRIPTOR_INVALID",
        "WINDOW_EXPIRED",
        "ACCOUNT_MISMATCH",
        "ORDER_MISMATCH",
        "ACTION_MISMATCH",
        "RULES_MISMATCH",
        "BENCHMARK_PROOF_INVALID",
        "READINESS_PROOF_INVALID",
        "REGISTERED_PROVENANCE_INVALID",
        "OPENING_MISMATCH",
        "PRICE_PUBLICATION_INVALID",
        "SOURCE_UNAPPROVED",
        "VALIDATION_FAILED",
    )
)
_IDENTITY_KEYS = {"database", "oid", "owner", "owner_oid", "marker"}


class InputRejected(ValueError):
    def __init__(self, code):
        self.code = (
            code if type(code) is str and code in ERROR_CODES else PREFIX + "VALIDATION_FAILED"
        )
        super().__init__(self.code)


def reject(name):
    raise InputRejected(PREFIX + name)


def validate_target_identity(value):
    """Validate only the distinct restore lease's five public identity fields."""
    if (
        type(value) is not dict
        or set(value) != _IDENTITY_KEYS
        or type(value["database"]) is not str
        or restore_database.NAME_PATTERN.fullmatch(value["database"]) is None
        or type(value["oid"]) is not int
        or value["oid"] <= 0
        or type(value["owner_oid"]) is not int
        or value["owner_oid"] <= 0
        or type(value["owner"]) is not str
        or value["owner"] != "laicai"
        or type(value["marker"]) is not str
        or restore_database.MARKER_PATTERN.fullmatch(value["marker"]) is None
    ):
        reject("TARGET_IDENTITY_INVALID")
    return deepcopy(value)


def _target(session, target, source_database):
    """Pin this exact restored database, never relabel the original descriptor."""
    url = session.get_bind().engine.url
    if (
        url.drivername != "postgresql+psycopg"
        or (url.host, url.port, url.username) != ("127.0.0.1", 15432, "laicai")
        or url.query
        or url.database != target["database"]
    ):
        reject("TARGET_IDENTITY_MISMATCH")
    if url.database == source_database:
        reject("SOURCE_TARGET_MUST_DIFFER")
    settings = session.execute(
        text(
            "SELECT current_setting('transaction_read_only'),"
            "current_setting('transaction_isolation')"
        )
    ).one()
    if tuple(settings) != ("on", "repeatable read"):
        reject("READ_ONLY_REQUIRED")
    row = session.execute(
        text(
            "SELECT current_database(),d.oid,d.datdba,pg_get_userbyid(d.datdba),current_user,"
            "shobj_description(d.oid,'pg_database') FROM pg_database d "
            "WHERE d.datname=current_database()"
        )
    ).one()
    if tuple(row) != (
        target["database"],
        target["oid"],
        target["owner_oid"],
        target["owner"],
        target["owner"],
        target["marker"],
    ) or any(type(row[index]) is not int for index in (1, 2)):
        reject("TARGET_IDENTITY_MISMATCH")
    revisions = session.scalars(text("SELECT version_num FROM public.alembic_version")).all()
    retired = session.scalar(text("SELECT to_regclass('public.runtime_database_identity')"))
    if revisions != [HEAD] or retired is not None:
        reject("CURRENT_VERSION_REQUIRED")


def _original_readiness(frame, original, facts):
    """Recheck original evidence at its original clock, never approve a new order."""
    found = {}
    for operation in ("resume", "submit"):
        selected = [fact for fact in facts if fact.operation == operation]
        if len(selected) != 1:
            reject("READINESS_PROOF_INVALID")
        fact = selected[0]
        proof = (
            fact.payload["proof"]
            if operation == "resume"
            else fact.payload["provenance"]["readiness_proof"]
        )
        at = fixture.chain._stamp(
            original["synthetic_times"]["resume_at" if operation == "resume" else "submitted_at"]
        )
        request, bundle, registry = fixture.chain.readiness_bundle(
            fixture.chain._early(frame) if operation == "resume" else frame, at
        )
        report = readiness.check_readiness(request, bundle, registry)
        if (
            report.status != "fixture_ready"
            or report.reasons
            or proof["checked_at"] != replay.encode(at)
            or proof["valid_until"] != replay.encode(report.valid_until)
            or proof["calendar"] != replay.encode(frame.calendar)
            or proof["evidence_hashes"]
            != {
                category: readiness.evidence_digest(getattr(bundle, category))
                for category in readiness.CATEGORIES
            }
            or proof["registry_hash"] != replay.digest(resume_gate.registry_payload(registry))
            or proof["execution_code_hash"] != readiness.EXECUTION_CODE_HASH
            or proof["evidence_hashes"]["actions"] != original["readiness_hashes"][operation]
            or fact.processed_at != at
        ):
            reject("READINESS_PROOF_INVALID")
        found[operation] = fact
    return found


def _original_chain(session, original, now):
    """Dedicated restored-row path; intentionally does not call F.retained()."""
    chain = fixture.chain
    if (
        not chain._stamp(original["evidence_recorded_at"])
        <= now
        < chain._stamp(original["synthetic_times"]["next_close"])
    ):
        reject("WINDOW_EXPIRED")
    frame = chain.scenario(chain._stamp(original["anchor_utc"]), original["token"])
    expected = chain.actions_for(frame)
    loaded = {}
    for role in chain.EXPECTED:
        row = session.get(SimulationAccount, original[f"{role}_account_id"])
        if (
            row is None
            or row.role != role
            or row.instrument_id != original["instrument_id"]
            or row.release_id != original["release_id"]
            or row.data_mode != "fixture"
            or row.binding.get("pair_id") != original["pair_id"]
            or row.binding_hash != original["prepared_accounts"][role]["binding_hash"]
        ):
            reject("ACCOUNT_MISMATCH")
        accounts.fixture_gate(session, row.instrument_id, test_scope=True)
        account, facts, _ = accounts._reconstruct(session, row)
        if (
            len(account.orders) != 1
            or account.orders[0].request.order_id != original[f"{role}_order_id"]
            or replay.encode(account.orders[0].session.opens_at)
            != original["synthetic_times"]["opens_at"]
            or replay.encode(account.orders[0].session.closes_at)
            != original["synthetic_times"]["execution_close"]
        ):
            reject("ORDER_MISMATCH")
        actions = [fact for fact in facts if fact.operation == "action"]
        if [fact.payload["phase"] for fact in actions] != list(chain.ACTION_PHASES):
            reject("ACTION_MISMATCH")
        for fact in actions:
            split = fact.payload["phase"] == "split"
            if (
                fact.payload["action_key"] != original["split_id" if split else "action_id"]
                or fact.payload["terms_hash"]
                != original["split_terms_hash" if split else "action_terms_hash"]
                or fact.payload["action"] != original["split_terms" if split else "action_terms"]
            ):
                reject("ACTION_MISMATCH")
        if replay.encode(replay.decode_rules(row.binding["rules"])) != replay.encode(frame.rules):
            reject("RULES_MISMATCH")
        loaded[role] = row, facts
    plan = loaded["benchmark"][0].binding["benchmark"]["plan"]
    try:
        request, bundle, registry = benchmark_sources.verify_prepared(
            {name: plan[name] for name in ("calendar", "reference", "proof")}
        )
    except (ValueError, TypeError, KeyError, AttributeError, ArithmeticError):
        reject("BENCHMARK_PROOF_INVALID")
    expected_request, expected_bundle, expected_registry = chain.readiness_bundle(
        chain._early(frame), chain._stamp(original["synthetic_times"]["benchmark_at"])
    )
    if (
        (request, bundle, registry) != (expected_request, expected_bundle, expected_registry)
        or bundle.actions.events != expected
        or plan["calendar"] != replay.encode(frame.calendar)
        or plan["proof"]["evidence_hashes"]["actions"] != original["readiness_hashes"]["benchmark"]
    ):
        reject("ACTION_MISMATCH")
    identity = session.get(Instrument, original["instrument_id"])
    snapshot, publication, _ = benchmark_sources._snapshot(
        session,
        loaded["benchmark"][0],
        identity,
        request,
        bundle,
        plan["proof"]["snapshot_id"],
        request.checked_at,
    )
    if (
        snapshot.input_hash != plan["proof"]["snapshot_hash"]
        or publication.id != plan["proof"]["observation_id"]
    ):
        reject("BENCHMARK_PROOF_INVALID")
    original_facts = _original_readiness(frame, original, loaded["strategy"][1])
    submission = original_facts["submit"]
    provenance = submission.payload["provenance"]
    if (
        provenance["registered_observation"]["id"] != original["registered_observation_id"]
        or provenance["decision_window_id"] != original["window_id"]
    ):
        reject("REGISTERED_PROVENANCE_INVALID")
    release = session.get(StrategyRelease, original["release_id"])
    signal = registered_signal_contract.load_registered_signal(
        session,
        release=release,
        observation_id=original["registered_observation_id"],
        account_created_at=loaded["strategy"][0].created_at,
        resumed_at=original_facts["resume"].processed_at,
        submitted_at=submission.processed_at,
    )
    if signal.provenance != {"registered_observation": provenance["registered_observation"]}:
        reject("REGISTERED_PROVENANCE_INVALID")
    receipt = evidence.latest_evidence(
        session,
        instrument_id=original["instrument_id"],
        opens_at=chain._stamp(original["synthetic_times"]["opens_at"]),
        now=now,
    )
    if (
        receipt is None
        or receipt.id != original["evidence_id"]
        or replay.encode(receipt.recorded_at) != original["evidence_recorded_at"]
    ):
        reject("OPENING_MISMATCH")
    opening = evidence.payload_for(receipt)["evidence"]
    if (
        opening["open_price"] != "100"
        or opening["state"] != "tradable"
        or opening["available_at"] != original["synthetic_times"]["execution_close"]
    ):
        reject("OPENING_MISMATCH")
    # Return dataclasses only, not ORM rows, accounts, facts or a Session.
    return frame, bundle.actions, registry


def _valuation(session, value, frame, now):
    supplied, registry = fixture.frozen_inputs(value)
    if not supplied.calendar.recorded_at <= now:
        reject("SOURCE_UNAPPROVED")
    price = supplied.prices[0]
    batch = fixture.price_batch(frame, price.recorded_at)
    prepared, publication, input_hash = fixture._price_identifiers(batch)
    expected = {
        BarRevision: (
            publication["bar_id"],
            {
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
            },
        ),
        DataSnapshot: (
            publication["snapshot_id"],
            {
                "id": publication["snapshot_id"],
                "instrument_id": frame.identity.id,
                "calendar_id": prepared.calendar_hash,
                "data_mode": "fixture",
                "decision_date": batch.decision_date,
                "cutoff": price.recorded_at,
                "input_hash": input_hash,
                "quality": {"status": "valid", "sample_count": 1, "price_basis": "unadjusted"},
            },
        ),
        Observation: (
            publication["observation_id"],
            {
                "id": publication["observation_id"],
                "instrument_id": frame.identity.id,
                "strategy_version_id": fixture.pipeline.STRATEGY_ID,
                "snapshot_id": publication["snapshot_id"],
                "input_hash": input_hash,
                "decision_date": batch.decision_date,
                "kind": "backfill",
                "status": "unavailable",
                "reason_code": "INSUFFICIENT_SAMPLES",
                "ma5": None,
                "ma20": None,
            },
        ),
        CalendarSnapshot: (
            prepared.calendar_hash,
            {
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
            },
        ),
        StrategyVersion: (
            fixture.pipeline.STRATEGY_ID,
            {
                "code_hash": fixture.pipeline.STRATEGY_CODE_HASH,
                "parameters": fixture.pipeline.STRATEGY_PARAMETERS,
                "output_type": "trend_observation",
            },
        ),
    }
    for model, (identifier, fields) in expected.items():
        if not fixture._same_fields(session.get(model, identifier), fields):
            reject("PRICE_PUBLICATION_INVALID")
    calendar = session.get(CalendarSnapshot, prepared.calendar_hash)
    observed = session.get(Observation, publication["observation_id"])
    if (
        type(calendar.verified) is not bool
        or not price.recorded_at <= observed.observed_at <= supplied.calendar.recorded_at <= now
        or session.execute(
            select(SnapshotBar.position, SnapshotBar.bar_id)
            .where(SnapshotBar.snapshot_id == publication["snapshot_id"])
            .order_by(SnapshotBar.position)
        ).all()
        != [(0, publication["bar_id"])]
    ):
        reject("PRICE_PUBLICATION_INVALID")
    identity = session.get(Instrument, frame.identity.id)
    if (
        identity is None
        or identity.verification_status != "fixture"
        or identity.venue != "TEST"
        or identity.currency != frame.identity.currency
        or identity.timezone != supplied.calendar.timezone
        or max(day.closes_at for day in supplied.calendar.calendar.sessions if day.closes_at <= now)
        != supplied.as_of
        or any(
            not valuation_sources._approved(
                registry, category, receipt, identity, supplied.as_of, now
            )
            for category, receipt in (
                ("calendar", supplied.calendar),
                ("market", price),
                ("actions", supplied.actions),
            )
        )
    ):
        reject("SOURCE_UNAPPROVED")
    return supplied, registry


def _runtime_corporate(frame, original, registry, now, target):
    """A new labelled TEST envelope, not a relabelled source fact/receipt."""
    proof = replace(
        original.proof,
        evidence_id="restore-runtime-" + str(target["oid"]) + "-" + original.proof.evidence_id,
        as_of=now,
        available_at=now,
        recorded_at=now,
    )
    current = replace(original, proof=proof)
    approvals = tuple(
        replace(approval, normalized_payload_hash=readiness.evidence_digest(current))
        for approval in registry.approvals
        if approval.category == "actions"
    )
    current_registry = readiness.TrustedRegistry(approvals, registry.known_cases)
    supplied = corporate_sources.CorporateInput(
        current,
        tuple(
            corporate_sources.Finalization(
                event.action_id,
                fixture.chain.corporate_actions.terms_hash(event),
                event.available_at,
                event.pay_at if isinstance(event, fixture.chain.kernel.Dividend) else None,
            )
            for event in current.events
        ),
    )
    final = corporate_sources.FinalizationApproval(
        corporate_sources.input_digest(supplied),
        proof.source_id,
        frame.identity.id,
        frame.identity.currency,
        now,
        frame.calendar.covers_from,
        frame.calendar.covers_through,
    )
    return supplied, current_registry, (final,)


@contextmanager
def provide_inputs(session, descriptor, now, *, target_identity):
    """Enter on a read Session, then retain only immutable provider dataclasses.

    Parent/child catalog and financial/report comparisons remain independent;
    neither the original descriptor nor its source database identity is changed.
    """
    try:
        target = validate_target_identity(target_identity)
        try:
            value = deepcopy(fixture.validate_descriptor(descriptor))
            now = fixture.chain._time(now)
        except Exception:
            reject("DESCRIPTOR_INVALID")
        with session.no_autoflush:
            _target(session, target, value["database"])
            frame, original, approvals = _original_chain(session, value["chain"], now)
            supplied, registry = _valuation(session, value, frame, now)
        corporate, corporate_registry, finals = _runtime_corporate(
            frame, original, approvals, now, target
        )
        instrument_id = frame.identity.id
    except InputRejected:
        raise
    except Exception:
        raise InputRejected(PREFIX + "VALIDATION_FAILED") from None
    # The parent's read Session may now close. No provider or live generator
    # local retains it or any of the reconstructed ORM rows/facts.
    session = None
    del descriptor, value, frame, original, approvals, target
    with (
        patch.object(
            corporate_sources, "PROVIDERS", MappingProxyType({instrument_id: lambda *_: corporate})
        ),
        patch.object(corporate_sources, "TRUSTED_REGISTRY", corporate_registry),
        patch.object(corporate_sources, "FINALIZATION_APPROVALS", finals),
        patch.object(
            valuation_sources, "PROVIDERS", MappingProxyType({instrument_id: lambda *_: supplied})
        ),
        patch.object(valuation_sources, "TRUSTED_REGISTRY", registry),
    ):
        yield
