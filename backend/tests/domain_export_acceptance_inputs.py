"""Inert current50 TEST seeds for three domain exports; Root calls both phases.

All records come from production publication/creation/resume/valuation services.
The caller owns the Session and transaction. No engine, process, sleep, queue
delivery or clock replacement is performed here. The two-minute TEST close is
the original pure scenario close; the benchmark's future order stays unfilled.
"""

import os
import re
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from types import MappingProxyType

from forward_v8_natural_fixture import (
    Scenario,
    approve_inputs,
    initial_batch,
    provider_bindings,
    scenario,
    source_inputs,
    strategy_config,
)
from forward_v8_natural_fixture import (
    identity as scenario_identity,
)
from sqlalchemy import text

from laicai.execution import (
    account_exports,
    account_views,
    accounts,
    benchmark_sources,
    comparison_service,
    creation_contract,
    creation_service,
    readiness,
    readiness_service,
    replay,
    resume_gate,
    valuation_service,
    valuation_sources,
)
from laicai.market.models import Instrument
from laicai.research import pipeline
from laicai.research.predictions import service as predictions
from laicai.research.strategies import service as strategies
from laicai.research.strategies.schemas import CreateDraft, RevisionCommand, StrategyConfig

HEAD = "0050_sensitive_access"
EVIDENCE_KIND = "test_programmatic_domain_seed_manual_valuation_comparison_refresh"
MINIMUM_SETUP_REMAINING = timedelta(seconds=60)
FINISH_WINDOW = timedelta(minutes=5)
IDENTITY_FIELDS = ("database", "oid", "owner", "owner_oid", "marker", "system_identifier")
IDENTITY_SQL = text(
    "SELECT current_database(),d.oid::bigint,pg_get_userbyid(d.datdba),d.datdba::bigint,"
    "shobj_description(d.oid,'pg_database'),(pg_control_system()).system_identifier::text "
    "FROM pg_database d WHERE d.datname=current_database()"
)


def require(value):
    if not value:
        raise ValueError("DOMAIN_EXPORT_ACCEPTANCE_INPUTS_UNCONFIRMED")


def token_value(token):
    require(type(token) is str and re.fullmatch(r"[0-9a-f]{32}", token) is not None)
    return token


def database_name(token):
    return "laicai_test_domain_export_" + token_value(token)


def owner_marker(token):
    return "laicai-domain-export-normal-owner:" + token_value(token)


def identity_value(value, token):
    require(type(value) is dict and set(value) == set(IDENTITY_FIELDS))
    require(value["database"] == database_name(token) and value["owner"] == "laicai")
    require(value["marker"] == owner_marker(token))
    require(all(type(value[key]) is int and 0 < value[key] < 2**32 for key in ("oid", "owner_oid")))
    system = value["system_identifier"]
    require(type(system) is str and re.fullmatch(r"[1-9][0-9]{0,19}", system) is not None)
    require(int(system) < 2**64)
    return tuple(value[key] for key in IDENTITY_FIELDS)


def verify_target(session, token, identity):
    require(os.environ.get("LAICAI_DOMAIN_EXPORT_SEED") == "1")
    expected = identity_value(identity, token)
    require(session.get_bind().engine.url.database == database_name(token))
    with session.no_autoflush:
        require(tuple(session.execute(IDENTITY_SQL).one()) == expected)
        require(session.scalar(text("SELECT version_num FROM alembic_version")) == HEAD)
    return expected


def plan(token, *, anchor):
    """Pure original +2m TEST calendar, with a separate subject namespace."""
    token_value(token)
    require(type(anchor) is datetime and anchor.utcoffset() == timedelta(0))
    original = scenario(anchor, token)
    calendar = original.calendar.model_copy(
        update={
            "calendar_id": "domain-export-calendar-" + token,
            "evidence_hash": pipeline.digest(
                {
                    "domain_export_calendar": token,
                    "calendar": original.calendar.model_dump(mode="json"),
                }
            ),
            "evidence_refs": (EVIDENCE_KIND, "fictional TEST daily sessions, not exchange hours"),
        }
    )
    return replace(original, instrument_id="TEST:DOMAINEXPORT" + token.upper(), calendar=calendar)


def batches(selected):
    """Historic20→21 bars mature backfill now; the future close has no new bar."""
    require(type(selected) is Scenario)
    original = initial_batch(selected)
    source = original.source.model_copy(
        update={
            "source_id": "domain-export-source-" + selected.token,
            "evidence_hash": pipeline.digest({"domain_export_source": selected.token}),
            "normalization_version": "domain-export-test/v1",
            "evidence_refs": (EVIDENCE_KIND,),
        }
    )
    full = original.model_copy(update={"source": source, "kind": "backfill"})
    prior = full.model_copy(
        update={
            "bars": full.bars[:20],
            "decision_date": full.bars[19].trading_date,
            "cutoff": full.bars[19].completed_at + timedelta(minutes=30),
        }
    )
    # Validate rebuilt nested models through the actual pipeline, not model_copy.
    return pipeline.prepare_batch(prior), pipeline.prepare_batch(full)


def namespaced_inputs(selected, inputs):
    """Rename unapproved TEST candidates, then original approval recomputes seals."""
    require(inputs.request.instrument_id == selected.instrument_id)
    sources = {
        category: f"domain-export-{category}-{selected.token}" for category in readiness.CATEGORIES
    }
    values = {
        category: replace(
            getattr(inputs.bundle, category),
            proof=replace(
                getattr(inputs.bundle, category).proof,
                evidence_id=f"domain-export-{category}-evidence-{selected.token}",
                source_id=sources[category],
            ),
        )
        for category in readiness.CATEGORIES
    }
    values["actions"] = replace(
        values["actions"],
        known_cases=tuple(
            replace(case, case_id=case.case_id + "-" + selected.token, source_id=sources["actions"])
            for case in values["actions"].known_cases
        ),
    )
    template = replace(
        inputs.policy_template,
        approvals=tuple(
            replace(item, source_id=sources[item.category])
            for item in inputs.policy_template.approvals
        ),
        known_cases=tuple(
            replace(case, case_id=case.case_id + "-" + selected.token, source_id=sources["actions"])
            for case in inputs.policy_template.known_cases
        ),
    )
    return replace(inputs, bundle=replace(inputs.bundle, **values), policy_template=template)


@contextmanager
def _bound(slots):
    # Test-only server mappings are explicit and scoped. Existing authority is
    # never merged or adopted, and the original object identities are restored.
    originals = [(module, name, getattr(module, name)) for module, name, _ in slots]
    require(
        all(
            not value.approvals and not value.known_cases
            if isinstance(value, readiness.TrustedRegistry)
            else not value
            for _, _, value in originals
        )
    )
    try:
        for module, name, value in slots:
            setattr(module, name, value)
        yield
    finally:
        for module, name, value in originals:
            setattr(module, name, value)


def creation_slots(packet):
    bindings = provider_bindings(packet)
    return tuple(
        (module, name, value)
        for module, provider_name, providers in (
            (readiness_service, "READINESS_PROVIDERS", bindings.readiness),
            (resume_gate, "PROVIDERS", bindings.resume),
            (benchmark_sources, "PROVIDERS", bindings.benchmark),
        )
        for name, value in ((provider_name, providers), ("TRUSTED_REGISTRY", bindings.registry))
    )


def calendar_authority(selected, *, approved_at):
    """Explicit TEST calendar-only approval; no market/action/finance grant."""
    require(selected.anchor <= approved_at < selected.decision_close)
    receipt = valuation_sources.CalendarReceipt(
        "domain-export-calendar-" + selected.token,
        valuation_sources.input_digest(selected.execution_calendar),
        selected.execution_calendar,
        approved_at,
        selected.timezone,
    )
    approval = valuation_sources.Approval(
        "calendar",
        receipt.source_id,
        valuation_sources.input_digest(receipt),
        selected.instrument_id,
        "CNY",
        selected.timezone,
        "fixture",
        approved_at,
        selected.execution_calendar.covers_from,
        selected.execution_calendar.covers_through,
        FINISH_WINDOW,
    )
    return receipt, approval


def require_setup(selected, now):
    require(selected.anchor <= now and selected.decision_close - now >= MINIMUM_SETUP_REMAINING)


def require_complete(selected, now):
    require(selected.decision_close <= now < selected.anchor + FINISH_WINDOW)
    require(now < selected.next_open)


@dataclass(frozen=True)
class Seed:
    plan: Scenario
    identity: tuple
    release_id: str
    prediction_id: str
    evaluation_id: str
    account_id: str
    benchmark_account_id: str
    pair_id: str
    created_at: str
    snapshots: tuple[str, str]
    calendar_receipt: valuation_sources.CalendarReceipt
    calendar_approval: valuation_sources.Approval


def prepare(session, *, token, identity):
    """Root-only phase1, in caller transaction; no account timestamps supplied."""
    expected = verify_target(session, token, identity)
    selected = plan(token, anchor=datetime.now(UTC))
    require_setup(selected, datetime.now(UTC))
    prepared_prior, prepared_full = batches(selected)
    session.add(Instrument(**scenario_identity(selected).model_dump(mode="json")))
    session.flush()
    config = StrategyConfig.model_validate(
        {
            **strategy_config(selected).model_dump(mode="json"),
            "name": "Domain export TEST " + token[-8:],
            "note": EVIDENCE_KIND,
            "prediction_target": {
                "kind": "direction",
                "horizon_sessions": 1,
                "return_basis": "close_to_close_price",
                "price_basis": "unadjusted",
                "up_threshold": "0.01",
                "down_threshold": "-0.01",
            },
        }
    )
    draft = strategies.create_draft(
        session, CreateDraft(config=config, idempotency_key="domain-draft-" + token)
    )

    def command(prefix):
        return RevisionCommand(expected_revision=1, idempotency_key=prefix + token)

    strategies.validate_draft(session, draft["id"], command("domain-validate-"))
    release = strategies.publish_draft(session, draft["id"], command("domain-publish-"))
    first = pipeline.commit_observation(
        session,
        prepared_prior,
        run_id="domain-prior-" + token,
        attempt=1,
        observed_at=datetime.now(UTC),
    )
    prediction = predictions.issue_prediction(
        session, release["id"], first.snapshot_id, kind="backfill"
    )
    latest = pipeline.commit_observation(
        session,
        prepared_full,
        run_id="domain-full-" + token,
        attempt=1,
        observed_at=datetime.now(UTC),
    )
    evaluation = predictions.evaluate_record(session, prediction.id)
    require(evaluation.status == "evaluated" and evaluation.payload["price_return"] is not None)
    packet = approve_inputs(
        namespaced_inputs(
            selected,
            source_inputs(selected, prepared_full.batch, latest.snapshot_id, datetime.now(UTC)),
        )
    )
    require_setup(selected, datetime.now(UTC))
    with _bound(creation_slots(packet)):
        inputs = creation_contract.CreationInput(
            scope="fixture",
            release_id=release["id"],
            name="Domain export paired TEST",
            initial_cash="100000.00",
            execution_profile_id=creation_contract.PROFILE_ID,
        )
        preview = creation_service.prepare(session, inputs).preview
        require(preview["creation_allowed"] is True)
        created = creation_service.create(
            session,
            creation_contract.CreationCommand(
                **inputs.model_dump(),
                check_id=preview["check_id"],
                idempotency_key="domain-create-" + token,
                confirmed=True,
            ),
        )
        check = account_views.resume_check(session, created["id"], scope="fixture")
        require(check["resume_allowed"] is True and check["revision"] == 0)
        resumed = accounts.resume_account(
            session,
            created["id"],
            expected_revision=0,
            check_id=check["check_id"],
            key="domain-resume-" + token,
            test_scope=True,
        )
        require(resumed["revision"] == 1 and resumed["desired_state"] == "running")
    receipt, approval = calendar_authority(selected, approved_at=datetime.now(UTC))
    require_setup(selected, datetime.now(UTC))
    return Seed(
        selected,
        expected,
        release["id"],
        prediction.id,
        evaluation.id,
        created["id"],
        created["benchmark_account_id"],
        created["pair_id"],
        created["created_at"],
        (first.snapshot_id, latest.snapshot_id),
        receipt,
        approval,
    )


def complete(session, seed, *, identity):
    """Root-only phase2 after real close; explicit manual refresh, then stop."""
    require(type(seed) is Seed)
    require(verify_target(session, seed.plan.token, identity) == seed.identity)
    require_complete(seed.plan, datetime.now(UTC))
    supplied = valuation_sources.ValuationInput(seed.plan.decision_close, seed.calendar_receipt)

    def provider(loader, row, now):
        verify_target(loader, seed.plan.token, identity)
        require(row.instrument_id == seed.plan.instrument_id)
        require(row.id in (seed.account_id, seed.benchmark_account_id))
        require_complete(seed.plan, now)
        return supplied

    slots = (
        (valuation_sources, "PROVIDERS", MappingProxyType({seed.plan.instrument_id: provider})),
        (valuation_sources, "TRUSTED_REGISTRY", (seed.calendar_approval,)),
    )
    with _bound(slots):
        values = [
            valuation_service.refresh(session, identifier, test_scope=True)
            for identifier in (seed.account_id, seed.benchmark_account_id)
        ]
        require(all(value["status"] == "complete" for value in values))
        compared = comparison_service.refresh(session, seed.account_id, test_scope=True)
        require(compared["status"] == "complete")
        report = comparison_service.detail(
            session, seed.account_id, compared["report_id"], scope="fixture"
        )
        require(len(report["points"]) == 2 and report["points"][-1]["comparable"] is True)
    before = accounts.read_account(session, seed.account_id, test_scope=True)
    require(before["desired_state"] == "running" and before["revision"] == 1)
    stopped = accounts.set_state(
        session,
        seed.account_id,
        state="stopped",
        expected_revision=1,
        key="domain-stop-" + seed.plan.token,
        test_scope=True,
    )
    ledger = account_exports.load(
        session, seed.account_id, scope="fixture", expected_revision=stopped["revision"]
    )
    require(stopped["revision"] == 2 and len(ledger["facts"]) == 2)
    return {
        "evidence_kind": EVIDENCE_KIND,
        "instrument_id": seed.plan.instrument_id,
        "release_id": seed.release_id,
        "prediction_kind": "backfill",
        "prediction_id": seed.prediction_id,
        "evaluation_id": seed.evaluation_id,
        "account_id": seed.account_id,
        "benchmark_account_id": seed.benchmark_account_id,
        "account_revision": stopped["revision"],
        "ledger_id": ledger["ledger_id"],
        "pair_id": seed.pair_id,
        "comparison_report_id": report["report_id"],
        "start_at": report["start_at"],
        "end_at": report["end_at"],
        "valuation_report_ids": [value["report_id"] for value in values],
        "actual_completed_at": replay.encode(datetime.now(UTC)),
        "boundaries": [
            "programmatic_creation_not_HTTP",
            "backfill_not_formal_prediction",
            "manual_refresh_not_Worker_delivery",
            "cash_only_no_fill_or_dividend_claim",
        ],
    }
