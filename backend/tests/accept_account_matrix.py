"""Finite, retained two-algorithm/two-currency TEST acceptance; no Worker/server.

``seed`` refuses any existing business history or prior manifest. ``audit`` is
provider-free and read-only. The calling operator owns database creation and
migration. Never run against another database or the user's daily service.
"""

import argparse
import json
import os
import re
import sys
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from importlib.metadata import version
from pathlib import Path
from unittest.mock import patch

from accept_comparison_ui import guard_sql
from account_matrix_fixtures import (
    ALGORITHMS,
    CURRENCIES,
    MARKER,
    MATRIX_KEYS,
    account_digest,
    benchmark_inputs,
    corporate_inputs,
    expected_balances,
    frames,
    historical_clock,
    key,
    market_digest,
    publish,
    valuation_input,
    valuation_inputs,
)
from restore_test_support import fingerprint as read_fingerprint
from sqlalchemy import event, select, text
from sqlalchemy.orm import Session

from laicai.execution import (
    account_exports,
    accounts,
    benchmark_service,
    benchmark_sources,
    comparison_service,
    comparison_sources,
    corporate_sources,
    evidence,
    kernel,
    replay,
    valuation_audit,
    valuation_service,
    valuation_sources,
)
from laicai.market.catalog import candidate_instrument
from laicai.market.models import BarRevision, DataSnapshot, Instrument, SnapshotBar
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.health import database_health
from laicai.research.pipeline import commit_observation, prepare_batch
from laicai.research.strategies import service as strategies

DATABASE = "laicai_test_account_matrix20261011"
FLAGS = ("LAICAI_ACCOUNT_MATRIX_LIVE_E2E", "LAICAI_E2E_DATABASE_ISOLATED")
CONTRACT = "account-matrix-fixture/v1"
ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / "artifacts" / "account-matrix-manifest-20261011.json"
BASELINE = ROOT / "artifacts" / "account-matrix-baseline-20261011.json"
AUDIT = ROOT / "artifacts" / "account-matrix-audit-20261011.json"


def check_flags():
    if any(os.environ.get(flag) != "1" for flag in FLAGS):
        raise RuntimeError("MATRIX_EXPLICIT_ISOLATION_REQUIRED")


def checked_engine(settings):
    check_flags()
    engine = create_database_engine(settings)
    try:
        if (engine.url.host, engine.url.port, engine.url.database) != (
            "127.0.0.1",
            15432,
            DATABASE,
        ):
            raise RuntimeError("MATRIX_EXACT_DATABASE_REQUIRED")
        # Disallow libpq query arguments that could redirect an otherwise valid URL.
        if {str(name).lower() for name in engine.url.query} & {
            "dbname",
            "database",
            "service",
            "servicefile",
            "host",
            "hostaddr",
            "port",
        }:
            raise RuntimeError("MATRIX_DATABASE_QUERY_OVERRIDE")
        with engine.connect() as connection:
            if connection.scalar(text("SELECT current_database()")) != DATABASE:
                raise RuntimeError("MATRIX_CONNECTED_DATABASE_MISMATCH")
        if database_health(engine).status != "ready":
            raise RuntimeError("MATRIX_MIGRATED_DATABASE_REQUIRED")
        return engine
    except Exception:
        engine.dispose()
        raise


def fingerprint(engine):
    with engine.connect() as connection:
        return read_fingerprint(connection.connection.driver_connection)


def assert_fresh(engine, snapshot):
    with Session(engine) as session:
        instruments = list(session.scalars(text("SELECT to_jsonb(i) FROM instruments i")))
        metadata = list(session.scalars(text("SELECT to_jsonb(m) FROM platform_metadata m")))
    if instruments != [candidate_instrument().model_dump(mode="json")] or metadata != [
        {"key": "queue_schema_version", "value": version("procrastinate")}
    ]:
        raise RuntimeError("MATRIX_ONLY_MIGRATION_BOOTSTRAP_ALLOWED")
    allowed = {"schema", "alembic_version", "instruments", "platform_metadata"}
    if any(item["count"] for name, item in snapshot.items() if name not in allowed):
        raise RuntimeError("MATRIX_EMPTY_MIGRATED_DATABASE_REQUIRED")


def store_new(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as target:
        json.dump(value, target, ensure_ascii=False, indent=2)


def publish_batch(session, batch):
    return commit_observation(
        session,
        prepare_batch(batch),
        run_id=key("publication"),
        attempt=1,
        observed_at=batch.cutoff + timedelta(seconds=1),
    )


def rejected_without_facts(session, identifiers, action, code):
    before = account_digest(session, identifiers)
    try:
        with session.begin_nested():
            action()
    except (
        accounts.AccountConflict,
        valuation_sources.SourceRejected,
        comparison_sources.SourceRejected,
    ) as error:
        if error.code != code:
            raise RuntimeError("MATRIX_NEGATIVE_CASE_WRONG_REASON") from None
    else:
        raise RuntimeError("MATRIX_NEGATIVE_CASE_NOT_REJECTED")
    if account_digest(session, identifiers) != before:
        raise RuntimeError("MATRIX_REJECTION_CHANGED_FINANCIAL_FACTS")
    return code


def seed_history(engine, currency_frames):
    """Private historical fixtures only; return with every clock restored."""
    initial, experiments = {}, []
    with Session(engine) as session, session.begin():
        session.execute(text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": MARKER})
        if session.scalar(text("SELECT count(*) FROM simulation_accounts")):
            raise RuntimeError("MATRIX_RETAINED_ACCOUNTS_REFUSED")
        for frame in currency_frames:
            session.add(Instrument(**frame.identity.model_dump(mode="json")))
            session.flush()
            initial[frame.identity.id] = publish_batch(session, frame.initial_batch)
        decision_close = currency_frames[0].initial_batch.bars[-1].completed_at
        with historical_clock(decision_close + timedelta(minutes=5)) as clock:
            ma_baseline = None
            market_baseline = None
            for algorithm in ALGORITHMS:
                clock["now"] = decision_close + timedelta(
                    minutes=5 if algorithm == "dual-ma" else 12
                )
                for frame in currency_frames:
                    release = publish(session, frame, algorithm)
                    clock["now"] = decision_close + timedelta(
                        minutes=10 if algorithm == "dual-ma" else 15
                    )
                    with benchmark_inputs(
                        frame, clock["now"], initial[frame.identity.id].snapshot_id
                    ):
                        result = benchmark_service.open_experiment(
                            session,
                            release_id=release["id"],
                            initial_cash=frame.initial_cash,
                            rules=frame.rules,
                            key=key("open"),
                            test_scope=True,
                        )
                    experiments.append(
                        {
                            "key": f"{frame.identity.currency}-{algorithm}",
                            "algorithm_id": algorithm,
                            "currency": frame.identity.currency,
                            "instrument_id": frame.identity.id,
                            "release_id": release["id"],
                            "release_version": release["version"],
                            "strategy_name": release["config"]["name"],
                            "strategy_account_id": result["strategy_account"]["id"],
                            "benchmark_account_id": result["benchmark_account"]["id"],
                            "pair_id": result["pair_id"],
                            "benchmark_order_id": result["benchmark_account"]["orders"][0]["id"],
                        }
                    )
                if algorithm == "dual-ma":
                    old_ids = [
                        item[name]
                        for item in experiments
                        for name in ("strategy_account_id", "benchmark_account_id")
                    ]
                    ma_baseline = account_digest(session, old_ids)
                    market_baseline = market_digest(session)
                elif (
                    account_digest(session, old_ids) != ma_baseline
                    or market_digest(session) != market_baseline
                ):
                    raise RuntimeError("MATRIX_SECOND_STRATEGY_CHANGED_OLD_HISTORY")
            formal = {
                frame.identity.id: publish_batch(session, frame.formal_batch)
                for frame in currency_frames
            }
            clock["now"] = decision_close + timedelta(minutes=36)
            for item in experiments:
                frame = next(
                    value for value in currency_frames if value.identity.id == item["instrument_id"]
                )
                accepted = accounts.submit_snapshot(
                    session,
                    item["strategy_account_id"],
                    snapshot_id=formal[frame.identity.id].snapshot_id,
                    calendar=frame.calendar,
                    expected_revision=0,
                    key=key("submit"),
                    test_scope=True,
                )
                item["strategy_order_id"] = accepted["orders"][0]["id"]
                if (
                    accepted["orders"][0]["quantity"]
                    != expected_balances(frame, item["algorithm_id"])["quantity"]
                ):
                    raise RuntimeError("MATRIX_PLANNED_QUANTITY_DIFFERS_FROM_ORACLE")
            for frame in currency_frames:
                publish_batch(session, frame.valuation_batch)
    return experiments, {
        "old_ma_financial_digest": ma_baseline,
        "market_digest_during_second_strategy_publish": market_baseline,
        "second_strategy_preserved_old_history": True,
    }


def finite_confirm(engine, currency_frames, items):
    all_ids = [
        item[name] for item in items for name in ("strategy_account_id", "benchmark_account_id")
    ]
    receipts, negatives = {}, []
    before_clocks = (accounts.utc_now, strategies.datetime)
    started = datetime.now(UTC)
    with Session(engine) as session, session.begin():
        for frame in currency_frames:
            opening = next(
                value for value in frame.calendar.sessions if value.closes_at == frame.last_close
            )
            receipt = evidence.register_evidence(
                session,
                kernel.OpenEvidence(
                    key("opening"),
                    frame.identity.id,
                    opening.opens_at,
                    opening.closes_at,
                    "tradable",
                    frame.execution_price,
                ),
                test_scope=True,
            )
            receipts[frame.identity.currency] = receipt.id
        usd = next(item for item in items if item["key"] == "USD-dual-ma")
        negatives.append(
            rejected_without_facts(
                session,
                all_ids,
                lambda: accounts.confirm_order(
                    session,
                    usd["strategy_account_id"],
                    order_id=usd["strategy_order_id"],
                    evidence_id=receipts["CNY"],
                    key=key("wrong-receipt"),
                    test_scope=True,
                ),
                "OPEN_EVIDENCE_CONTEXT_MISMATCH",
            )
        )
        cny = next(item for item in items if item["key"] == "CNY-dual-ma")
        usd_frame = next(frame for frame in currency_frames if frame.identity.currency == "USD")
        negatives.append(
            rejected_without_facts(
                session,
                all_ids,
                lambda: accounts.open_account(
                    session,
                    release_id=cny["release_id"],
                    initial_cash=usd_frame.initial_cash,
                    rules=usd_frame.rules,
                    key=key("wrong-rules"),
                    test_scope=True,
                ),
                "CURRENCY_MISMATCH",
            )
        )
        with corporate_inputs(currency_frames, started):
            for item in items:
                frame = next(
                    value for value in currency_frames if value.identity.id == item["instrument_id"]
                )
                for side in ("strategy", "benchmark"):
                    identifier = item[f"{side}_account_id"]
                    command_key = key("confirm")
                    values = dict(
                        order_id=item[f"{side}_order_id"],
                        evidence_id=receipts[item["currency"]],
                        key=command_key,
                        test_scope=True,
                    )
                    result = accounts.confirm_order(session, identifier, **values)
                    repeated = accounts.confirm_order(session, identifier, **values)
                    oracle = expected_balances(
                        frame, item["algorithm_id"] if side == "strategy" else None
                    )
                    if (
                        result != repeated
                        or any(result[name] != oracle[name] for name in ("cash", "fees"))
                        or result["orders"][0]["filled_quantity"] != oracle["quantity"]
                    ):
                        raise RuntimeError("MATRIX_CONFIRMATION_OR_RETRY_DIFFERS_FROM_ORACLE")
                    if (
                        not started
                        <= replay._timestamp(result["processed_at"])
                        <= datetime.now(UTC)
                    ):
                        raise RuntimeError("MATRIX_CONFIRMATION_NOT_SYSTEM_CLOCK")
    if before_clocks != (accounts.utc_now, strategies.datetime):
        raise RuntimeError("MATRIX_HISTORICAL_CLOCK_LEAK")
    return negatives


def finite_reports(engine, currency_frames, items):
    prepared = {}
    now = datetime.now(UTC)
    with Session(engine) as session:
        for frame in currency_frames:
            snapshots = list(
                session.scalars(
                    select(DataSnapshot).where(
                        DataSnapshot.instrument_id == frame.identity.id,
                        DataSnapshot.decision_date == frame.last_close.date(),
                    )
                )
            )
            if len(snapshots) != 1:
                raise RuntimeError("MATRIX_VALUATION_SNAPSHOT_AMBIGUOUS")
            snapshot = snapshots[0]
            bar = session.scalar(
                select(BarRevision)
                .join(SnapshotBar)
                .where(
                    SnapshotBar.snapshot_id == snapshot.id,
                    BarRevision.trading_date == frame.last_close.date(),
                )
            )
            prepared[frame.identity.id] = valuation_input(frame, snapshot, bar, now)
    all_ids = [
        item[name] for item in items for name in ("strategy_account_id", "benchmark_account_id")
    ]
    cny_frame, usd_frame = currency_frames
    # Complete USD payload with only CNY approval: fail closed without even a job update.
    with (
        Session(engine) as session,
        session.begin(),
        valuation_inputs({usd_frame.identity.id: prepared[usd_frame.identity.id]}),
    ):
        with patch.object(
            valuation_sources, "TRUSTED_REGISTRY", prepared[cny_frame.identity.id][1]
        ):
            row = session.get(
                accounts.SimulationAccount,
                next(item["strategy_account_id"] for item in items if item["key"] == "USD-dual-ma"),
            )
            negative = rejected_without_facts(
                session,
                all_ids,
                lambda: valuation_sources.load(session, row, now=datetime.now(UTC)),
                "VALUATION_CALENDAR_UNAPPROVED",
            )
    with valuation_inputs(prepared), Session(engine) as session, session.begin():
        for item in items:
            frame = next(
                value for value in currency_frames if value.identity.id == item["instrument_id"]
            )
            for side in ("strategy", "benchmark"):
                identifier = item[f"{side}_account_id"]
                first = valuation_service.refresh(session, identifier, test_scope=True)
                second = valuation_service.refresh(session, identifier, test_scope=True)
                if first["status"] != "complete" or second != {**first, "created": False}:
                    raise RuntimeError("MATRIX_VALUATION_NOT_COMPLETE_OR_IDEMPOTENT")
                valuation_audit.verify(session, identifier, first["report_id"], test_scope=True)
            first = comparison_service.refresh(
                session, item["strategy_account_id"], test_scope=True
            )
            second = comparison_service.refresh(
                session, item["strategy_account_id"], test_scope=True
            )
            if first["status"] != "complete" or second != {**first, "created": False}:
                raise RuntimeError("MATRIX_COMPARISON_NOT_COMPLETE_OR_IDEMPOTENT")
            report = comparison_service.detail(
                session, item["strategy_account_id"], first["report_id"], scope="fixture"
            )
            account = accounts.read_account(session, item["strategy_account_id"], test_scope=True)
            statement = account_exports.load(
                session,
                item["strategy_account_id"],
                scope="fixture",
                expected_revision=account["revision"],
            )
            oracle = expected_balances(frame, item["algorithm_id"])
            if (
                report["currency"] != item["currency"]
                or report["summary"]["point_count"] != 2
                or report["summary"]["strategy"]["end_equity"] != oracle["equity"]
            ):
                raise RuntimeError("MATRIX_COMPARISON_CURRENCY_OR_EQUITY_MISMATCH")
            item.update(
                {
                    "current_report_id": first["report_id"],
                    "ledger_id": statement["ledger_id"],
                    "cash": account["cash"],
                    "equity": oracle["equity"],
                    "fees": account["fees"],
                    "quantity": oracle["quantity"],
                    "revision": account["revision"],
                    "state_hash": account["state_hash"],
                    "binding_hash": account["binding_hash"],
                }
            )
    return negative


def validate_manifest(value):
    if not isinstance(value, dict) or any(
        type(value.get(name)) is not type(expected) or value.get(name) != expected
        for name, expected in (
            ("contract", CONTRACT),
            ("database", DATABASE),
            ("data_mode", "fixture"),
            ("api_origin", "http://127.0.0.1:8033"),
            ("historical_fixture_clock", True),
            ("system_clock", True),
            ("account_count", 8),
            ("visible_account_count", 4),
        )
    ):
        raise RuntimeError("MATRIX_MANIFEST_INVALID")
    items = value.get("items")
    if (
        not isinstance(items, list)
        or any(not isinstance(item, dict) for item in items)
        or [item.get("key") for item in items] != list(MATRIX_KEYS)
    ):
        raise RuntimeError("MATRIX_MANIFEST_ITEMS_INVALID")
    for item in items:
        if item["key"] != f"{item.get('currency')}-{item.get('algorithm_id')}":
            raise RuntimeError("MATRIX_MANIFEST_KEY_CONTEXT_INVALID")
        if type(item.get("release_version")) is not int or item["release_version"] < 1:
            raise RuntimeError("MATRIX_MANIFEST_RELEASE_INVALID")
        for name in ("cash", "equity"):
            if (
                not isinstance(item.get(name), str)
                or re.fullmatch(r"(?:0|[1-9]\d*)(?:\.\d+)?", item[name]) is None
            ):
                raise RuntimeError("MATRIX_MANIFEST_AMOUNT_INVALID")
        for name in ("state_hash", "binding_hash"):
            if (
                not isinstance(item.get(name), str)
                or re.fullmatch(r"[0-9a-f]{64}", item[name]) is None
            ):
                raise RuntimeError("MATRIX_MANIFEST_HASH_INVALID")
    for currency in CURRENCIES:
        group = [item for item in items if item.get("currency") == currency]
        if (
            len(group) != 2
            or {item.get("algorithm_id") for item in group} != set(ALGORITHMS)
            or len({item.get("instrument_id") for item in group}) != 1
        ):
            raise RuntimeError("MATRIX_MANIFEST_CURRENCY_GROUP_INVALID")
    if len({item.get("instrument_id") for item in items}) != 2 or any(
        not isinstance(item.get("instrument_id"), str)
        or not item["instrument_id"].startswith("TEST:")
        for item in items
    ):
        raise RuntimeError("MATRIX_MANIFEST_IDENTITY_INVALID")
    for name in (
        "strategy_account_id",
        "benchmark_account_id",
        "pair_id",
        "release_id",
        "current_report_id",
        "ledger_id",
    ):
        if len({item.get(name) for item in items}) != 4 or any(
            not isinstance(item.get(name), str) or not item[name] for item in items
        ):
            raise RuntimeError("MATRIX_MANIFEST_DUPLICATE_OR_MISSING_ID")
    if {item["strategy_account_id"] for item in items} & {
        item["benchmark_account_id"] for item in items
    }:
        raise RuntimeError("MATRIX_MANIFEST_ACCOUNT_ROLES_OVERLAP")
    return value


def seed(engine):
    if any(path.exists() for path in (MANIFEST, BASELINE, AUDIT)):
        raise RuntimeError("MATRIX_PRIOR_ACCEPTANCE_ARTIFACTS_REFUSED")
    assert_fresh(engine, fingerprint(engine))
    # No persistent clock patch/provider reaches the audit or served application.
    currency_frames = frames(datetime.now(UTC))
    old_clocks = (accounts.utc_now, strategies.datetime)
    # All financial stages share one caller-owned transaction. A failure cannot
    # leave a partially seeded matrix to be resumed or silently overwritten.
    # Finite providers return explicit in-memory inputs, so their independent
    # read-only loader connections do not depend on these uncommitted rows.
    with engine.begin() as connection:
        items, isolation = seed_history(connection, currency_frames)
        if old_clocks != (accounts.utc_now, strategies.datetime):
            raise RuntimeError("MATRIX_HISTORICAL_CLOCK_LEAK")
        negatives = finite_confirm(connection, currency_frames, items)
        negatives.append(finite_reports(connection, currency_frames, items))
        if (
            connection.scalar(text("SELECT count(*) FROM simulation_accounts")) != 8
            or connection.scalar(text("SELECT count(*) FROM account_comparisons")) != 4
        ):
            raise RuntimeError("MATRIX_FINAL_COUNTS_INVALID")
        manifest = validate_manifest(
            {
                "contract": CONTRACT,
                "database": DATABASE,
                "data_mode": "fixture",
                "api_origin": "http://127.0.0.1:8033",
                "historical_fixture_clock": True,
                "system_clock": True,
                "worker_started": False,
                "account_count": 8,
                "visible_account_count": 4,
                "items": items,
                "marker": MARKER,
                "prepared_at": replay.encode(datetime.now(UTC)),
                "negative_cases": negatives,
                "isolation": isolation,
                "limits": [
                    "TEST_ENGINEERING_NOT_REAL_MARKET_OR_PROFIT",
                    "REGISTERED_OBSERVATION_NOT_ACCOUNT_DRIVER",
                    "NO_CURRENCY_CONVERSION_OR_AGGREGATION",
                ],
            }
        )
    # PostgreSQL and the artifact filesystem are not one atomic resource. The
    # financial transaction is now committed. Retain it on any fingerprint or
    # file failure and require operator inspection, never an automatic reseed.
    try:
        baseline = fingerprint(engine)
        if (
            baseline["simulation_accounts"]["count"] != 8
            or baseline["account_comparisons"]["count"] != 4
        ):
            raise RuntimeError("MATRIX_COMMITTED_BASELINE_COUNTS_CHANGED")
        manifest["fingerprint"] = replay.digest(baseline)
        store_new(BASELINE, baseline)
        store_new(MANIFEST, manifest)
    except Exception as error:
        raise RuntimeError("MATRIX_DATABASE_COMMITTED_ARTIFACTS_INCOMPLETE") from error
    return manifest


def audit(engine):
    manifest = validate_manifest(json.loads(MANIFEST.read_text(encoding="utf-8")))
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    if replay.digest(baseline) != manifest["fingerprint"] or fingerprint(engine) != baseline:
        raise RuntimeError("MATRIX_RETAINED_DATABASE_CHANGED")
    if any(
        (
            benchmark_sources.PROVIDERS,
            corporate_sources.PROVIDERS,
            valuation_sources.PROVIDERS,
            valuation_sources.TRUSTED_REGISTRY,
            corporate_sources.TRUSTED_REGISTRY.approvals,
            corporate_sources.TRUSTED_REGISTRY.known_cases,
            corporate_sources.FINALIZATION_APPROVALS,
            benchmark_sources.TRUSTED_REGISTRY.approvals,
            benchmark_sources.TRUSTED_REGISTRY.known_cases,
        )
    ):
        raise RuntimeError("MATRIX_AUDIT_MUST_BE_PROVIDER_FREE")
    # Frozen account reconstruction takes SELECT ... FOR UPDATE locks. Those
    # read locks need a normal transaction, not PostgreSQL READ ONLY. Reuse the
    # trusted acceptance SQL guard to reject DML/DDL, and compare all retained
    # rows/schema/sequences before and after. No arbitrary client SQL is run.
    with guarded_reads(engine), Session(engine) as session, session.begin():
        for item in manifest["items"]:
            account = accounts.read_account(session, item["strategy_account_id"], test_scope=True)
            if any(
                account[name] != item[name]
                for name in ("cash", "revision", "state_hash", "binding_hash")
            ):
                raise RuntimeError("MATRIX_ACCOUNT_READBACK_CHANGED")
            release = strategies.release_dict(
                session, strategies.get_release(session, item["release_id"])
            )
            if (
                release["version"] != item["release_version"]
                or release["config"]["algorithm_id"] != item["algorithm_id"]
                or release["config"]["instrument_ids"] != [item["instrument_id"]]
            ):
                raise RuntimeError("MATRIX_RELEASE_READBACK_CHANGED")
            statement = account_exports.load(
                session,
                item["strategy_account_id"],
                scope="fixture",
                expected_revision=item["revision"],
            )
            if statement["ledger_id"] != item["ledger_id"]:
                raise RuntimeError("MATRIX_LEDGER_READBACK_CHANGED")
            report = comparison_service.detail(
                session, item["strategy_account_id"], item["current_report_id"], scope="fixture"
            )
            if (
                report["currency"] != item["currency"]
                or report["summary"]["strategy"]["end_equity"] != item["equity"]
            ):
                raise RuntimeError("MATRIX_REPORT_READBACK_CHANGED")
    if fingerprint(engine) != baseline:
        raise RuntimeError("MATRIX_AUDIT_MODIFIED_DATABASE")
    result = {
        "contract": CONTRACT,
        "data_mode": "fixture",
        "account_count": 8,
        "visible_account_count": 4,
        "rows_and_schema_unchanged": True,
        "fingerprint": manifest["fingerprint"],
        "worker_started": False,
    }
    # Repeated audits are read-only with respect to business data; retain each
    # result separately instead of replacing a prior acceptance artifact.
    destination = (
        AUDIT if not AUDIT.exists() else AUDIT.with_name(f"account-matrix-audit-{key('read')}.json")
    )
    store_new(destination, result)
    return result


@contextmanager
def guarded_reads(engine):
    event.listen(engine, "before_cursor_execute", guard_sql)
    try:
        yield
    finally:
        event.remove(engine, "before_cursor_execute", guard_sql)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("seed", "audit"))
    args = parser.parse_args()
    engine = checked_engine(Settings())
    try:
        print(
            json.dumps(seed(engine) if args.action == "seed" else audit(engine), ensure_ascii=False)
        )
    finally:
        engine.dispose()


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        # Never emit connection strings, SQL parameters or raw external errors.
        code = (
            str(error)
            if isinstance(error, RuntimeError) and re.fullmatch(r"MATRIX_[A-Z_]{1,80}", str(error))
            else "MATRIX_ACCEPTANCE_FAILED"
        )
        print(
            f"Account matrix acceptance failed ({type(error).__name__}, {code}).", file=sys.stderr
        )
        if code == "MATRIX_DATABASE_COMMITTED_ARTIFACTS_INCOMPLETE":
            print(
                "Database committed; retain it for inspection. "
                "Do not reseed or overwrite artifacts.",
                file=sys.stderr,
            )
        sys.exit(1)
