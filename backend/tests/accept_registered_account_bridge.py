"""One finite, retained registered-observation/account TEST acceptance.

No Worker, daily service, external source or real trading permission is used.
Historical clocks/providers exist only inside the synthetic preparation scope.
The fresh database is operator-owned; repeat use is provider-free read-only.
"""

import argparse
import json
import os
import re
import sys
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID

from accept_account_matrix import (
    assert_fresh,
    fingerprint,
    finite_confirm,
    guarded_reads,
    publish_batch,
    store_new,
)
from accept_comparison_ui import read_only_app
from account_matrix_fixtures import (
    ALGORITHMS,
    benchmark_inputs,
    expected_balances,
    frames,
    historical_clock,
    key,
    publish,
    readiness_inputs,
    valuation_input,
    valuation_inputs,
)
from resume_account_fixtures import publish_registered
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from laicai.execution import (
    account_exports,
    account_views,
    accounts,
    benchmark_service,
    benchmark_sources,
    comparison_service,
    corporate_sources,
    replay,
    resume_gate,
    valuation_audit,
    valuation_service,
    valuation_sources,
)
from laicai.execution.benchmark_models import SimulationBenchmarkPair
from laicai.execution.comparison_models import SimulationComparisonReport
from laicai.execution.models import SimulationAccount, SimulationDecisionWindow, SimulationFact
from laicai.execution.valuation_models import SimulationValuationReport
from laicai.market.models import BarRevision, DataSnapshot, Instrument, SnapshotBar
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.health import database_health
from laicai.research.strategies import service as strategies
from laicai.research.strategies.models import StrategyRelease
from laicai.research.strategies.observation_models import StrategyObservation
from laicai.research.strategies.schemas import InstanceCommand

DATABASE = "laicai_test_registered_bridge_accepted20261011"
CONTRACT = "registered-account-bridge-fixture/v1"
ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / "artifacts" / "registered-account-bridge-manifest-20261011.json"
BASELINE = ROOT / "artifacts" / "registered-account-bridge-baseline-20261011.json"
FLAGS = ("LAICAI_REGISTERED_BRIDGE_ACCEPTANCE", "LAICAI_E2E_DATABASE_ISOLATED")
CURRENCIES = ("CNY", "USD")
EXPECTED_COUNTS = {
    "accounts": 8,
    "pairs": 4,
    "registered_observations": 4,
    "registered_submissions": 4,
    "submitted_windows": 4,
    "valuations": 16,
    "comparisons": 4,
}


def checked_engine(settings):
    if any(os.environ.get(flag) != "1" for flag in FLAGS):
        raise RuntimeError("BRIDGE_EXPLICIT_ISOLATION_REQUIRED")
    engine = create_database_engine(settings)
    try:
        if (engine.url.host, engine.url.port, engine.url.database) != (
            "127.0.0.1",
            15432,
            DATABASE,
        ) or engine.url.query:
            raise RuntimeError("BRIDGE_EXACT_DATABASE_REQUIRED")
        with engine.connect() as connection:
            if connection.scalar(text("SELECT current_database()")) != DATABASE:
                raise RuntimeError("BRIDGE_CONNECTED_DATABASE_MISMATCH")
        if database_health(engine).status != "ready":
            raise RuntimeError("BRIDGE_MIGRATED_DATABASE_REQUIRED")
        return engine
    except Exception:
        engine.dispose()
        raise


def early_frame(frame):
    """Only completed previous-day bars can fund the pre-close benchmark plan."""
    bars = frame.initial_batch.bars[:-1]
    last = bars[-1]
    return replace(
        frame,
        initial_batch=frame.initial_batch.model_copy(
            update={
                "bars": bars,
                "decision_date": last.trading_date,
                "cutoff": last.completed_at + timedelta(minutes=2),
            }
        ),
    )


def prepared_frames(now):
    """Add one earlier synthetic session: momentum needs 21 pre-opening samples."""
    result = []
    for frame in frames(now):
        first = frame.initial_batch.bars[0]
        day = timedelta(days=1)
        calendar = frame.initial_batch.calendar
        earliest = calendar.sessions[0].model_copy(
            update={
                "trading_date": first.trading_date - day,
                "close_at": first.completed_at - day,
            }
        )
        calendar = calendar.model_copy(
            update={
                "sessions": (earliest, *calendar.sessions),
                "covered_start": calendar.covered_start - day,
                "as_of": calendar.as_of - day,
            }
        )
        supplied = replace(
            frame.calendar,
            sessions=(
                replace(
                    frame.calendar.sessions[0],
                    opens_at=frame.calendar.sessions[0].opens_at - day,
                    closes_at=frame.calendar.sessions[0].closes_at - day,
                ),
                *frame.calendar.sessions,
            ),
            covers_from=frame.calendar.covers_from - day,
            available_at=frame.calendar.available_at - day,
        )
        previous = first.model_copy(
            update={
                "trading_date": first.trading_date - day,
                "completed_at": first.completed_at - day,
                "received_at": first.received_at - day,
                "raw_hash": replay.digest([first.raw_hash, "extra-synthetic-history"]),
            }
        )

        def extend(batch, calendar=calendar, day=day, previous=previous):
            return batch.model_copy(
                update={
                    "calendar": calendar,
                    "source": batch.source.model_copy(
                        update={
                            "covered_start": batch.source.covered_start - day,
                            "reviewed_at": batch.source.reviewed_at - day,
                        }
                    ),
                    "bars": (previous, *batch.bars),
                }
            )

        result.append(
            replace(
                frame,
                calendar=supplied,
                initial_batch=extend(frame.initial_batch),
                formal_batch=extend(frame.formal_batch),
                valuation_batch=extend(frame.valuation_batch),
            )
        )
    return tuple(result)


def resume_inputs(frame, now):
    request, bundle, registry = readiness_inputs(frame, now)
    return (
        patch.object(resume_gate, "TRUSTED_REGISTRY", registry),
        patch.object(resume_gate, "PROVIDERS", {frame.identity.id: lambda *_: (request, bundle)}),
    )


def inputs_at(session, frame, close, now):
    snapshot = session.scalars(
        select(DataSnapshot).where(
            DataSnapshot.instrument_id == frame.identity.id,
            DataSnapshot.decision_date == close.date(),
        )
    ).one()
    bar = session.scalar(
        select(BarRevision)
        .join(SnapshotBar)
        .where(SnapshotBar.snapshot_id == snapshot.id, BarRevision.trading_date == close.date())
    )
    return valuation_input(replace(frame, last_close=close), snapshot, bar, now)


def first_marks(session, currency_frames, items, now):
    """Private historical TEST marks; final marks and comparisons use real UTC."""
    prepared = {
        frame.identity.id: inputs_at(session, frame, frame.formal_batch.bars[-1].completed_at, now)
        for frame in currency_frames
    }
    with valuation_inputs(prepared), patch.object(valuation_service, "utc_now", lambda: now):
        for item in items:
            for side in ("strategy", "benchmark"):
                result = valuation_service.refresh(
                    session, item[f"{side}_account_id"], test_scope=True
                )
                if result["status"] != "complete":
                    raise RuntimeError("BRIDGE_FIRST_MARK_NOT_COMPLETE")


def final_reports(connection, currency_frames, items):
    now = datetime.now(UTC)
    with Session(connection) as session, session.begin():
        prepared = {
            frame.identity.id: inputs_at(session, frame, frame.last_close, now)
            for frame in currency_frames
        }
        with valuation_inputs(prepared):
            for item in items:
                for side in ("strategy", "benchmark"):
                    identifier = item[f"{side}_account_id"]
                    result = valuation_service.refresh(session, identifier, test_scope=True)
                    repeated = valuation_service.refresh(session, identifier, test_scope=True)
                    if result["status"] != "complete" or repeated != {**result, "created": False}:
                        raise RuntimeError("BRIDGE_FINAL_MARK_NOT_COMPLETE_OR_IDEMPOTENT")
                    valuation_audit.verify(
                        session, identifier, result["report_id"], test_scope=True
                    )
                result = comparison_service.refresh(
                    session, item["strategy_account_id"], test_scope=True
                )
                repeated = comparison_service.refresh(
                    session, item["strategy_account_id"], test_scope=True
                )
                if result["status"] != "complete" or repeated != {**result, "created": False}:
                    raise RuntimeError("BRIDGE_COMPARISON_NOT_COMPLETE_OR_IDEMPOTENT")
                report = comparison_service.detail(
                    session, item["strategy_account_id"], result["report_id"], scope="fixture"
                )
                frame = next(f for f in currency_frames if f.identity.id == item["instrument_id"])
                oracle = expected_balances(frame, item["algorithm_id"])
                if (
                    report["summary"]["point_count"] != 3
                    or report["summary"]["strategy"]["end_equity"] != oracle["equity"]
                ):
                    raise RuntimeError("BRIDGE_COMPARISON_DIFFERS_FROM_ORACLE")
                account = accounts.read_account(
                    session, item["strategy_account_id"], test_scope=True
                )
                ledger = account_exports.load(
                    session,
                    item["strategy_account_id"],
                    scope="fixture",
                    expected_revision=account["revision"],
                )
                item.update(
                    {
                        "current_report_id": result["report_id"],
                        "ledger_id": ledger["ledger_id"],
                        "cash": account["cash"],
                        "equity": oracle["equity"],
                        "revision": account["revision"],
                        "state_hash": account["state_hash"],
                        "binding_hash": account["binding_hash"],
                    }
                )


def seed_history(connection, currency_frames):
    """Real service functions and publication receipts, private historical TEST clock."""
    items, sources = [], {}
    close = currency_frames[0].formal_batch.bars[-1].completed_at
    with Session(connection) as session, session.begin():
        for frame in currency_frames:
            session.add(Instrument(**frame.identity.model_dump(mode="json")))
            session.flush()
            sources[frame.identity.id] = publish_batch(session, early_frame(frame).initial_batch)
        with historical_clock(close - timedelta(hours=4)) as clock:
            for algorithm in ALGORITHMS:
                for frame in currency_frames:
                    clock["now"] = close - timedelta(hours=4)
                    release = publish(session, frame, algorithm)
                    strategies.change_instance(
                        session,
                        release["id"],
                        InstanceCommand(
                            expected_revision=1,
                            desired_state="running",
                            idempotency_key=key("enable"),
                        ),
                    )
                    clock["now"] = close - timedelta(hours=3)
                    early = early_frame(frame)
                    with benchmark_inputs(
                        early, clock["now"], sources[frame.identity.id].snapshot_id
                    ):
                        opened = benchmark_service.open_experiment(
                            session,
                            release_id=release["id"],
                            initial_cash=frame.initial_cash,
                            rules=frame.rules,
                            key=key("open"),
                            test_scope=True,
                        )
                    account_id = opened["strategy_account"]["id"]
                    clock["now"] += timedelta(minutes=1)
                    paused = accounts.set_state(
                        session,
                        account_id,
                        state="paused",
                        expected_revision=0,
                        key=key("pause"),
                        test_scope=True,
                    )
                    clock["now"] += timedelta(minutes=1)
                    registry, provider = resume_inputs(early, clock["now"])
                    with registry, provider:
                        checked = account_views.resume_check(session, account_id, scope="fixture")
                        if checked["status"] != "ready":
                            raise RuntimeError("BRIDGE_RESUME_NOT_READY")
                        accounts.resume_account(
                            session,
                            account_id,
                            expected_revision=paused["revision"],
                            check_id=checked["check_id"],
                            key=key("resume"),
                            test_scope=True,
                        )
                    items.append(
                        {
                            "key": f"{frame.identity.currency}-{algorithm}",
                            "algorithm_id": algorithm,
                            "currency": frame.identity.currency,
                            "instrument_id": frame.identity.id,
                            "release_id": release["id"],
                            "release_version": release["version"],
                            "strategy_account_id": account_id,
                            "benchmark_account_id": opened["benchmark_account"]["id"],
                            "pair_id": opened["pair_id"],
                            "benchmark_order_id": opened["benchmark_account"]["orders"][0]["id"],
                        }
                    )
            formal = {
                frame.identity.id: publish_batch(session, frame.formal_batch)
                for frame in currency_frames
            }
            for item in items:
                frame = next(f for f in currency_frames if f.identity.id == item["instrument_id"])
                registered = publish_registered(
                    session,
                    SimpleNamespace(release_id=item["release_id"], batch=frame.formal_batch),
                    formal[frame.identity.id],
                )
                if registered.kind != "formal" or registered.status != "valid":
                    raise RuntimeError("BRIDGE_REGISTERED_FORMAL_FACT_REQUIRED")
                clock["now"] = frame.formal_batch.cutoff + timedelta(seconds=2)
                registry, provider = resume_inputs(frame, clock["now"])
                with registry, provider:
                    window = session.scalar(
                        select(SimulationDecisionWindow).where(
                            SimulationDecisionWindow.account_id == item["strategy_account_id"]
                        )
                    )
                    accepted = accounts.submit_scheduled(
                        session,
                        item["strategy_account_id"],
                        window_id=window.id,
                        key=key("dispatch"),
                        test_scope=True,
                    )
                    repeated = accounts.submit_scheduled(
                        session,
                        item["strategy_account_id"],
                        window_id=window.id,
                        key=key("repeat-dispatch"),
                        test_scope=True,
                    )
                if (
                    len(accepted["orders"]) != 1
                    or repeated != accepted
                    or window.status != "submitted"
                ):
                    raise RuntimeError("BRIDGE_DISPATCH_NOT_EXACTLY_ONCE")
                item.update(
                    {
                        "strategy_order_id": accepted["orders"][0]["id"],
                        "registered_observation_id": registered.id,
                        "window_id": window.id,
                    }
                )
            first_marks(session, currency_frames, items, clock["now"])
            for frame in currency_frames:
                publish_batch(session, frame.valuation_batch)
    return items


def seed(engine):
    if MANIFEST.exists() or BASELINE.exists():
        raise RuntimeError("BRIDGE_PRIOR_ARTIFACTS_REFUSED")
    fresh = fingerprint(engine)
    assert_fresh(engine, fresh)
    currency_frames = prepared_frames(datetime.now(UTC))
    old_clock = (accounts.utc_now, strategies.datetime)
    with engine.begin() as connection:
        connection.execute(text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": CONTRACT})
        if MANIFEST.exists() or BASELINE.exists():
            raise RuntimeError("BRIDGE_PRIOR_ARTIFACTS_REFUSED")
        quote = connection.dialect.identifier_preparer.quote
        counts = {
            name: {"count": connection.scalar(text(f"SELECT count(*) FROM public.{quote(name)}"))}
            for name in fresh
            if name != "schema"
        }
        assert_fresh(connection, counts)
        items = seed_history(connection, currency_frames)
        if old_clock != (accounts.utc_now, strategies.datetime):
            raise RuntimeError("BRIDGE_HISTORICAL_CLOCK_LEAK")
        negatives = finite_confirm(connection, currency_frames, items)
        final_reports(connection, currency_frames, items)
        manifest = {
            "contract": CONTRACT,
            "database": DATABASE,
            "data_mode": "fixture",
            "historical_fixture_clock": True,
            "historical_initial_valuations": True,
            "system_clock_confirmation_and_reports": True,
            "worker_started": False,
            "api_origin": "http://127.0.0.1:8034",
            "items": items,
            "negative_cases": negatives,
            "prepared_at": replay.encode(datetime.now(UTC)),
        }
    # Never silently reseed if PostgreSQL commit succeeds but artifact creation fails.
    try:
        baseline = fingerprint(engine)
        manifest["fingerprint"] = replay.digest(baseline)
        store_new(BASELINE, baseline)
        store_new(MANIFEST, manifest)
    except Exception as error:
        raise RuntimeError("BRIDGE_COMMITTED_ARTIFACTS_INCOMPLETE") from error
    return manifest


def _hash(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _uuid(value):
    try:
        return isinstance(value, str) and str(UUID(value)) == value
    except (ValueError, AttributeError, TypeError):
        return False


def _utc(value):
    try:
        parsed = datetime.fromisoformat(value) if isinstance(value, str) else value
        return (
            parsed if isinstance(parsed, datetime) and parsed.utcoffset() == timedelta(0) else None
        )
    except (ValueError, TypeError):
        return None


def validate_manifest(value):
    """Exact retained fixture identity, never an instruction to reseed a database."""
    if not isinstance(value, dict) or any(
        type(value.get(name)) is not type(expected) or value.get(name) != expected
        for name, expected in (
            ("contract", CONTRACT),
            ("database", DATABASE),
            ("data_mode", "fixture"),
            ("historical_fixture_clock", True),
            ("historical_initial_valuations", True),
            ("system_clock_confirmation_and_reports", True),
            ("worker_started", False),
            ("api_origin", "http://127.0.0.1:8034"),
        )
    ):
        raise RuntimeError("BRIDGE_MANIFEST_INVALID")
    if not _hash(value.get("fingerprint")) or _utc(value.get("prepared_at")) is None:
        raise RuntimeError("BRIDGE_MANIFEST_RECEIPT_INVALID")
    negatives = value.get("negative_cases")
    if (
        not isinstance(negatives, list)
        or len(negatives) != 2
        or not all(isinstance(item, str) for item in negatives)
        or set(negatives) != {"OPEN_EVIDENCE_CONTEXT_MISMATCH", "CURRENCY_MISMATCH"}
    ):
        raise RuntimeError("BRIDGE_MANIFEST_NEGATIVES_INVALID")
    items = value.get("items")
    expected = {f"{currency}-{algorithm}" for currency in CURRENCIES for algorithm in ALGORITHMS}
    if (
        not isinstance(items, list)
        or len(items) != 4
        or any(not isinstance(item, dict) for item in items)
        or any(not isinstance(item.get("key"), str) for item in items)
        or {item["key"] for item in items} != expected
    ):
        raise RuntimeError("BRIDGE_MANIFEST_MATRIX_INVALID")
    unique_fields = (
        "release_id",
        "strategy_account_id",
        "benchmark_account_id",
        "pair_id",
        "strategy_order_id",
        "benchmark_order_id",
        "registered_observation_id",
        "window_id",
        "current_report_id",
        "ledger_id",
        "state_hash",
        "binding_hash",
    )
    for item in items:
        if (
            item.get("currency") not in CURRENCIES
            or item.get("algorithm_id") not in ALGORITHMS
            or item["key"] != f"{item.get('currency')}-{item.get('algorithm_id')}"
        ):
            raise RuntimeError("BRIDGE_MANIFEST_CONTEXT_INVALID")
        if any(
            type(item.get(name)) is not int or item[name] < minimum
            for name, minimum in (("release_version", 1), ("revision", 0))
        ):
            raise RuntimeError("BRIDGE_MANIFEST_REVISION_INVALID")
        for name in unique_fields:
            check = (
                _uuid
                if name in ("release_id", "strategy_account_id", "benchmark_account_id")
                else _hash
            )
            if not check(item.get(name)):
                raise RuntimeError("BRIDGE_MANIFEST_IDENTIFIER_INVALID")
        identity = item.get("instrument_id")
        if (
            not isinstance(identity, str)
            or re.fullmatch(r"TEST:[A-Z0-9_:-]{1,59}", identity) is None
        ):
            raise RuntimeError("BRIDGE_MANIFEST_IDENTITY_INVALID")
        for name in ("cash", "equity"):
            amount = item.get(name)
            if (
                not isinstance(amount, str)
                or re.fullmatch(r"(?:0|[1-9][0-9]*)(?:\.[0-9]+)?", amount) is None
                or (name == "equity" and Decimal(amount) <= 0)
            ):
                raise RuntimeError("BRIDGE_MANIFEST_AMOUNT_INVALID")
    if any(len({item[name] for item in items}) != 4 for name in unique_fields):
        raise RuntimeError("BRIDGE_MANIFEST_DUPLICATE_IDENTIFIER")
    for first, second in (
        ("strategy_account_id", "benchmark_account_id"),
        ("strategy_order_id", "benchmark_order_id"),
    ):
        if {item[first] for item in items} & {item[second] for item in items}:
            raise RuntimeError("BRIDGE_MANIFEST_ROLES_OVERLAP")
    groups = [
        {item["instrument_id"] for item in items if item["currency"] == currency}
        for currency in CURRENCIES
    ]
    if any(len(group) != 1 for group in groups) or groups[0] & groups[1]:
        raise RuntimeError("BRIDGE_MANIFEST_CURRENCY_IDENTITIES_INVALID")
    return value


def _read_json(path):
    def unique(pairs):
        result = {}
        for name, value in pairs:
            if name in result:
                raise RuntimeError("BRIDGE_ARTIFACT_DUPLICATE_KEY")
            result[name] = value
        return result

    try:
        return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)
    except (ValueError, OSError):
        raise RuntimeError("BRIDGE_ARTIFACT_UNREADABLE") from None


def validate_inventory(manifest, inventory):
    """Check actual row identities/foreign references, not just expected constants."""
    validate_manifest(manifest)
    if (
        not isinstance(inventory, dict)
        or set(inventory) != set(EXPECTED_COUNTS)
        or any(
            not isinstance(inventory.get(name), list)
            or len(inventory[name]) != count
            or any(not isinstance(row, dict) for row in inventory[name])
            for name, count in EXPECTED_COUNTS.items()
        )
    ):
        raise RuntimeError("BRIDGE_ACTUAL_COUNTS_INVALID")
    maps = {}
    for name, rows in inventory.items():
        check = _uuid if name == "accounts" else _hash
        if any(not check(row.get("id")) for row in rows):
            raise RuntimeError("BRIDGE_ACTUAL_IDENTIFIERS_INVALID")
        maps[name] = {row["id"]: row for row in rows}
        if len(maps[name]) != len(rows):
            raise RuntimeError("BRIDGE_ACTUAL_IDENTIFIERS_INVALID")
    if (
        any(
            type(row.get("sequence")) is not int or row["sequence"] < 1
            for row in inventory["valuations"]
        )
        or len({row["sequence"] for row in inventory["valuations"]}) != 16
    ):
        raise RuntimeError("BRIDGE_ACTUAL_VALUATIONS_INVALID")
    reference_fields = {
        "pairs": (("strategy_account_id", _uuid), ("benchmark_account_id", _uuid)),
        "registered_observations": (
            ("release_id", _uuid),
            ("snapshot_id", _hash),
            ("source_observation_id", _hash),
        ),
        "registered_submissions": (
            ("account_id", _uuid),
            ("release_id", _uuid),
            ("order_id", _hash),
            ("registered_observation_id", _hash),
            ("window_id", _hash),
            ("snapshot_id", _hash),
            ("source_observation_id", _hash),
        ),
        "submitted_windows": (
            ("account_id", _uuid),
            ("release_id", _uuid),
            ("order_id", _hash),
        ),
        "valuations": (("account_id", _uuid),),
        "comparisons": (("pair_id", _hash),),
    }
    if any(
        not check(row.get(field))
        for name, fields in reference_fields.items()
        for row in inventory[name]
        for field, check in fields
    ):
        raise RuntimeError("BRIDGE_ACTUAL_REFERENCES_INVALID")
    expected_accounts = {
        item[f"{role}_account_id"]
        for item in manifest["items"]
        for role in ("strategy", "benchmark")
    }
    if set(maps["accounts"]) != expected_accounts:
        raise RuntimeError("BRIDGE_ACTUAL_ACCOUNTS_INVALID")
    submitted_by_account = {row["account_id"]: row for row in inventory["registered_submissions"]}
    if len(submitted_by_account) != 4:
        raise RuntimeError("BRIDGE_ACTUAL_SUBMISSIONS_INVALID")
    expected_sets = {
        "pairs": "pair_id",
        "registered_observations": "registered_observation_id",
        "submitted_windows": "window_id",
        "comparisons": "current_report_id",
    }
    if any(
        set(maps[name]) != {item[field] for item in manifest["items"]}
        for name, field in expected_sets.items()
    ):
        raise RuntimeError("BRIDGE_ACTUAL_REFERENCES_INVALID")
    prepared_at = _utc(manifest["prepared_at"])
    for item in manifest["items"]:
        for role in ("strategy", "benchmark"):
            account_id = item[f"{role}_account_id"]
            account = maps["accounts"][account_id]
            if any(
                account.get(name) != expected
                for name, expected in (
                    ("role", role),
                    ("release_id", item["release_id"]),
                    ("instrument_id", item["instrument_id"]),
                    ("currency", item["currency"]),
                    ("data_mode", "fixture"),
                    ("pair_id", item["pair_id"]),
                )
            ):
                raise RuntimeError("BRIDGE_ACTUAL_ACCOUNT_CONTEXT_INVALID")
            marks = sorted(
                [row for row in inventory["valuations"] if row.get("account_id") == account_id],
                key=lambda row: row["sequence"],
            )
            if (
                len(marks) != 2
                or any(row.get("status") != "complete" for row in marks)
                or any(
                    not isinstance(row.get(name), datetime) or _utc(row[name]) is None
                    for row in marks
                    for name in ("as_of", "known_at", "recorded_at")
                )
                or not marks[0]["as_of"] < marks[1]["as_of"]
                or not marks[0]["recorded_at"] < marks[1]["recorded_at"] <= prepared_at
                or any(not row["as_of"] <= row["known_at"] <= row["recorded_at"] for row in marks)
            ):
                raise RuntimeError("BRIDGE_ACTUAL_VALUATIONS_INVALID")
        pair = maps["pairs"][item["pair_id"]]
        observed = maps["registered_observations"][item["registered_observation_id"]]
        window = maps["submitted_windows"][item["window_id"]]
        submitted = submitted_by_account.get(item["strategy_account_id"])
        if (
            pair.get("strategy_account_id") != item["strategy_account_id"]
            or pair.get("benchmark_account_id") != item["benchmark_account_id"]
            or observed.get("release_id") != item["release_id"]
            or observed.get("status") != "valid"
            or observed.get("kind") != "formal"
            or observed.get("data_mode") != "fixture"
            or window.get("account_id") != item["strategy_account_id"]
            or window.get("release_id") != item["release_id"]
            or window.get("status") != "submitted"
            or window.get("order_id") != item["strategy_order_id"]
            or submitted is None
            or submitted.get("order_id") != item["strategy_order_id"]
            or submitted.get("registered_observation_id") != observed["id"]
            or submitted.get("window_id") != window["id"]
            or submitted.get("release_id") != item["release_id"]
            or submitted.get("snapshot_id") != observed.get("snapshot_id")
            or submitted.get("source_observation_id") != observed.get("source_observation_id")
        ):
            raise RuntimeError("BRIDGE_ACTUAL_REGISTERED_CHAIN_INVALID")
        comparison = maps["comparisons"][item["current_report_id"]]
        if (
            comparison.get("pair_id") != pair["id"]
            or comparison.get("status") != "complete"
            or comparison.get("point_count") != 3
            or not isinstance(comparison.get("recorded_at"), datetime)
            or _utc(comparison["recorded_at"]) is None
            or comparison["recorded_at"] > prepared_at
        ):
            raise RuntimeError("BRIDGE_ACTUAL_COMPARISONS_INVALID")
        for role in ("strategy", "benchmark"):
            expected_marks = {
                mark["id"]
                for mark in inventory["valuations"]
                if mark.get("account_id") == item[f"{role}_account_id"]
            }
            references = comparison.get(f"{role}_valuation_ids")
            if (
                not isinstance(references, list)
                or len(references) != 2
                or any(not _hash(reference) for reference in references)
                or set(references) != expected_marks
            ):
                raise RuntimeError("BRIDGE_ACTUAL_COMPARISON_REFERENCES_INVALID")
    return {name: len(rows) for name, rows in inventory.items()}


def _inventory(session):
    def value(row, name):
        value = getattr(row, name)
        # PostgreSQL renders timestamptz in the session timezone. Normalize UTC
        # instants instead of mistaking that rendering for a different clock.
        if isinstance(value, datetime) and value.utcoffset() is not None:
            return value.astimezone(UTC)
        return value

    def rows(model, names):
        return [
            {name: value(row, name) for name in names} for row in session.scalars(select(model))
        ]

    accounts_rows = rows(
        SimulationAccount,
        ("id", "role", "release_id", "instrument_id", "currency", "data_mode", "binding"),
    )
    for row in accounts_rows:
        row["pair_id"] = row.pop("binding").get("pair_id")
    strategy_ids = {row["id"] for row in accounts_rows if row["role"] == "strategy"}
    submissions = []
    for fact in session.scalars(select(SimulationFact).where(SimulationFact.operation == "submit")):
        if fact.account_id not in strategy_ids:
            continue
        provenance = fact.payload["provenance"]
        submissions.append(
            {
                "id": fact.id,
                "account_id": fact.account_id,
                "order_id": fact.payload["request"]["order_id"],
                "registered_observation_id": provenance.get("registered_observation", {}).get("id"),
                "window_id": provenance.get("decision_window_id"),
                "release_id": provenance.get("release_id"),
                "snapshot_id": provenance.get("snapshot_id"),
                "source_observation_id": provenance.get("observation_id"),
            }
        )
    comparisons = rows(
        SimulationComparisonReport, ("id", "pair_id", "status", "recorded_at", "payload")
    )
    for row in comparisons:
        points = row.pop("payload")["points"]
        row["point_count"] = len(points)
        for role in ("strategy", "benchmark"):
            row[f"{role}_valuation_ids"] = [
                point[role]["valuation_report_id"]
                for point in points
                if point[role]["valuation_report_id"] is not None
            ]
    return {
        "accounts": accounts_rows,
        "pairs": rows(
            SimulationBenchmarkPair, ("id", "strategy_account_id", "benchmark_account_id")
        ),
        "registered_observations": rows(
            StrategyObservation,
            (
                "id",
                "release_id",
                "kind",
                "status",
                "data_mode",
                "snapshot_id",
                "source_observation_id",
            ),
        ),
        "registered_submissions": submissions,
        "submitted_windows": [
            row
            for row in rows(
                SimulationDecisionWindow, ("id", "account_id", "release_id", "order_id", "status")
            )
            if row["status"] == "submitted"
        ],
        "valuations": rows(
            SimulationValuationReport,
            ("id", "account_id", "sequence", "status", "as_of", "known_at", "recorded_at"),
        ),
        "comparisons": comparisons,
    }


def retained(engine):
    if any(os.environ.get(flag) != "1" for flag in FLAGS):
        raise RuntimeError("BRIDGE_EXPLICIT_ISOLATION_REQUIRED")
    if (engine.url.host, engine.url.port, engine.url.database) != (
        "127.0.0.1",
        15432,
        DATABASE,
    ) or engine.url.query:
        raise RuntimeError("BRIDGE_EXACT_DATABASE_REQUIRED")
    with engine.connect() as connection:
        if connection.scalar(text("SELECT current_database()")) != DATABASE:
            raise RuntimeError("BRIDGE_CONNECTED_DATABASE_MISMATCH")
    manifest = validate_manifest(_read_json(MANIFEST))
    baseline = _read_json(BASELINE)
    if replay.digest(baseline) != manifest["fingerprint"] or fingerprint(engine) != baseline:
        raise RuntimeError("BRIDGE_RETAINED_DATABASE_CHANGED")
    return manifest, baseline


def audit(engine):
    manifest, baseline = retained(engine)
    if any(
        (
            resume_gate.PROVIDERS,
            resume_gate.TRUSTED_REGISTRY.approvals,
            resume_gate.TRUSTED_REGISTRY.known_cases,
            benchmark_sources.PROVIDERS,
            benchmark_sources.TRUSTED_REGISTRY.approvals,
            benchmark_sources.TRUSTED_REGISTRY.known_cases,
            corporate_sources.PROVIDERS,
            corporate_sources.TRUSTED_REGISTRY.approvals,
            corporate_sources.TRUSTED_REGISTRY.known_cases,
            corporate_sources.FINALIZATION_APPROVALS,
            valuation_sources.PROVIDERS,
            valuation_sources.TRUSTED_REGISTRY,
        )
    ):
        raise RuntimeError("BRIDGE_AUDIT_MUST_BE_PROVIDER_FREE")
    with guarded_reads(engine), Session(engine) as session, session.begin():
        inventory = _inventory(session)
        actual_counts = validate_inventory(manifest, inventory)
        for item in manifest["items"]:
            identifier = item["strategy_account_id"]
            for role in ("strategy", "benchmark"):
                account = accounts.read_account(
                    session, item[f"{role}_account_id"], test_scope=True
                )
                if (
                    account["release_id"] != item["release_id"]
                    or account["instrument_id"] != item["instrument_id"]
                    or account["currency"] != item["currency"]
                    or len(account["orders"]) != 1
                    or account["orders"][0]["id"] != item[f"{role}_order_id"]
                    or account["orders"][0]["status"] != "filled"
                    or (
                        role == "strategy"
                        and any(
                            account[name] != item[name]
                            for name in ("cash", "revision", "state_hash", "binding_hash")
                        )
                    )
                ):
                    raise RuntimeError("BRIDGE_ACCOUNT_READBACK_CHANGED")
            release = session.get(StrategyRelease, item["release_id"])
            if (
                release is None
                or release.version != item["release_version"]
                or release.config["algorithm_id"] != item["algorithm_id"]
                or release.config["instrument_ids"] != [item["instrument_id"]]
            ):
                raise RuntimeError("BRIDGE_RELEASE_READBACK_CHANGED")
            submitted = session.scalar(
                select(SimulationFact).where(
                    SimulationFact.account_id == identifier, SimulationFact.operation == "submit"
                )
            )
            receipt = submitted.payload["provenance"]["registered_observation"]
            if (
                receipt["id"] != item["registered_observation_id"]
                or submitted.payload["provenance"]["decision_window_id"] != item["window_id"]
                or receipt["release_id"] != item["release_id"]
            ):
                raise RuntimeError("BRIDGE_REGISTERED_REFERENCE_CHANGED")
            ledger = account_exports.load(
                session, identifier, scope="fixture", expected_revision=item["revision"]
            )
            if ledger["ledger_id"] != item["ledger_id"]:
                raise RuntimeError("BRIDGE_LEDGER_CHANGED")
            report = comparison_service.detail(
                session, identifier, item["current_report_id"], scope="fixture"
            )
            if (
                report["currency"] != item["currency"]
                or report["summary"]["point_count"] != 3
                or report["summary"]["strategy"]["end_equity"] != item["equity"]
            ):
                raise RuntimeError("BRIDGE_REPORT_READBACK_CHANGED")
        for mark in inventory["valuations"]:
            valuation_audit.verify(session, mark["account_id"], mark["id"], test_scope=True)
    if fingerprint(engine) != baseline:
        raise RuntimeError("BRIDGE_AUDIT_WROTE_DATABASE")
    return {
        "contract": CONTRACT,
        "data_mode": "fixture",
        **actual_counts,
        "historical_fixture_clock": manifest["historical_fixture_clock"],
        "historical_initial_valuations": manifest["historical_initial_valuations"],
        "system_clock_confirmation_and_reports": manifest["system_clock_confirmation_and_reports"],
        "rows_schema_and_sequences_unchanged": True,
        "worker_started": False,
        "fingerprint": manifest["fingerprint"],
    }


def create_preview():
    settings = Settings(static_dir=ROOT / "frontend" / "dist", market_collection_enabled=False)
    if not (settings.static_dir / "index.html").is_file():
        raise RuntimeError("BRIDGE_BUILT_ASSETS_REQUIRED")
    engine = checked_engine(settings)
    try:
        audit(engine)
    finally:
        engine.dispose()
    return read_only_app(settings)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("seed", "audit"))
    action = parser.parse_args().action
    engine = checked_engine(Settings())
    try:
        print(json.dumps(seed(engine) if action == "seed" else audit(engine), ensure_ascii=False))
    finally:
        engine.dispose()


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        code = (
            str(error)
            if isinstance(error, RuntimeError) and re.fullmatch(r"BRIDGE_[A-Z_]{1,80}", str(error))
            else "BRIDGE_ACCEPTANCE_FAILED"
        )
        print(
            f"Registered bridge acceptance failed ({type(error).__name__}, {code}).",
            file=sys.stderr,
        )
        sys.exit(1)
