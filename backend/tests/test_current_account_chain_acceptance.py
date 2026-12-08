"""Offline safety/math plus opt-in rollback PG coverage; never a Worker/seed."""

import os
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from decimal import Decimal, localcontext
from types import SimpleNamespace
from uuid import UUID

import accept_current_account_chain as acceptance
import pytest
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from laicai.execution import (
    accounts,
    comparison_service,
    corporate_service,
    evidence,
    valuation_service,
)
from laicai.research.pipeline import ObservationBatch

NOW = datetime(2026, 10, 11, 16, tzinfo=UTC)


def hashed(number):
    return format(number, "064x")


def manifest():
    data = acceptance.scenario(NOW, token="A" * 32)
    item = {
        "key": "CNY-price-momentum",
        "algorithm_id": "price-momentum",
        "currency": "CNY",
        "instrument_id": data.frame.identity.id,
        "release_id": str(UUID(int=1)),
        "release_version": 1,
        "strategy_account_id": str(UUID(int=2)),
        "benchmark_account_id": str(UUID(int=3)),
        "action_ids": acceptance.ACTION_IDS.copy(),
        **{
            name: hashed(index + 100)
            for index, name in enumerate(
                (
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
            )
        },
        "revision": 10,
        **{
            name: acceptance.replay.encode(acceptance.expected("final", "strategy")[name])
            for name in ("cash", "fees", "equity", "quantity")
        },
        "benchmark": {
            "revision": 6,
            **{
                name: hashed(200 + index)
                for index, name in enumerate(("state_hash", "binding_hash"))
            },
            **{
                name: acceptance.replay.encode(acceptance.expected("final", "benchmark")[name])
                for name in ("cash", "fees", "equity", "quantity")
            },
        },
        "stages": [
            {
                "stage": stage,
                "as_of": data.closes[index].isoformat(),
                **{
                    f"{role}_valuation_report_id": hashed(300 + index * 2 + number)
                    for number, role in enumerate(acceptance.ROLES)
                },
                **{
                    role: acceptance.replay.encode(acceptance.expected(stage, role))
                    for role in acceptance.ROLES
                },
            }
            for index, stage in enumerate(acceptance.STAGES)
        ],
        "export_hashes": {
            role: {"json": hashed(500 + number), "csv": hashed(600 + number)}
            for number, role in enumerate(("strategy", "comparison"))
        },
    }
    return {
        "contract": acceptance.CONTRACT,
        "database": acceptance.DATABASE,
        "data_mode": "fixture",
        "historical_fixture_clock": True,
        "system_clock_final_reports": True,
        "system_clock_confirmation": False,
        "worker_started": False,
        "api_origin": "http://127.0.0.1:8037",
        "prepared_at": NOW.isoformat(),
        "fingerprint": hashed(999),
        "items": [item],
    }


@pytest.mark.parametrize(
    "stage,strategy,benchmark",
    [
        ("formal", (100000, 0, 0, 0, 0, 0, 100000), (100000, 0, 0, 0, 0, 0, 100000)),
        ("confirmed", (69970, 300, 30030, 30, 0, 0, 99970), (9910, 900, 90090, 90, 0, 0, 99910)),
        ("record", (69970, 300, 30030, 30, 0, 0, 99970), (9910, 900, 90090, 90, 0, 0, 99910)),
        ("accrue", (69970, 300, 30030, 30, 300, 30, 99940), (9910, 900, 90090, 90, 900, 90, 99820)),
        ("pay", (70240, 300, 30030, 30, 0, 0, 99940), (10720, 900, 90090, 90, 0, 0, 99820)),
        ("split", (70240, 600, 30030, 30, 0, 0, 99940), (10720, 1800, 90090, 90, 0, 0, 99820)),
        ("final", (70240, 600, 30030, 30, 0, 0, 103240), (10720, 1800, 90090, 90, 0, 0, 109720)),
    ],
)
def test_oracle_matches_independent_literal_matrix(stage, strategy, benchmark):
    fields = ("cash", "quantity", "cost", "fees", "receivables", "payables", "equity")
    for role, values in (("strategy", strategy), ("benchmark", benchmark)):
        result = acceptance.expected(stage, role)
        assert tuple(result[name] for name in fields) == tuple(map(Decimal, values))
        assert result["nav"] == Decimal(values[-1]) / 100000


def test_oracle_does_not_use_product_planner_or_kernel_and_ignores_decimal_context(monkeypatch):
    def forbidden(*_args, **_kwargs):
        raise AssertionError("oracle used product implementation")

    monkeypatch.setattr(acceptance.kernel, "project", forbidden)
    with localcontext() as context:
        context.prec = 3
        assert acceptance.expected("final", "strategy")["nav"] == Decimal("1.0324")
        assert acceptance.expected("final", "benchmark")["nav"] == Decimal("1.0972")


@pytest.mark.parametrize("moment", [NOW, NOW.replace(hour=14), NOW.replace(hour=15, minute=0)])
def test_complete_calendar_latest_close_and_each_sealed_batch(moment):
    data = acceptance.scenario(moment, token="B" * 32)
    assert data.closes[-1] == max(
        s.closes_at for s in data.frame.calendar.sessions if s.closes_at <= moment
    )
    assert all(
        second - first == timedelta(days=1)
        for first, second in zip(data.closes, data.closes[1:], strict=False)
    )
    sessions = data.frame.calendar.sessions
    assert all(
        second.closes_at - first.closes_at == timedelta(days=1)
        for first, second in zip(sessions, sessions[1:], strict=False)
    )
    assert sessions[-1].closes_at.date() == moment.date() + timedelta(days=2)
    assert data.frame.initial_batch.bars[-1].close == Decimal("100")
    assert data.frame.initial_batch.bars[-2].close == Decimal("99.95")
    assert len(acceptance.early_frame(data.frame).initial_batch.bars) == 21
    for batch in (data.frame.initial_batch, *data.batches):
        assert ObservationBatch.model_validate(batch.model_dump()) == batch
        assert batch.calendar.sessions == data.frame.initial_batch.calendar.sessions
    assert data.actions[0].record_at > data.closes[1]
    assert data.actions[0].pay_at < data.actions[1].effective_at
    assert data.actions[1].ratio == 2


def test_clocks_are_shared_monotonic_and_restored_on_failure():
    modules = (
        accounts,
        evidence,
        corporate_service,
        valuation_service,
        comparison_service,
        acceptance.decision_jobs,
    )
    before = tuple(module.utc_now for module in modules)
    with pytest.raises(RuntimeError, match="test fault"):
        with acceptance.clocks(NOW) as advance:
            assert all(module.utc_now() == NOW for module in modules)
            advance(NOW + timedelta(seconds=1))
            assert all(module.utc_now() == NOW + timedelta(seconds=1) for module in modules)
            with pytest.raises(RuntimeError, match="CHAIN_TEST_CLOCK_REGRESSED"):
                advance(NOW)
            raise RuntimeError("test fault")
    assert tuple(module.utc_now for module in modules) == before


def test_manifest_accepts_independent_expected_values_without_mutation():
    value = manifest()
    before = deepcopy(value)
    assert acceptance.validate_manifest(value) is value
    assert value == before


@pytest.mark.parametrize(
    "change",
    [
        lambda value: value.update(database="laicai_test_registered_bridge_accepted20261011"),
        lambda value: value.update(data_mode="real"),
        lambda value: value.update(worker_started=0),
        lambda value: value.update(system_clock_confirmation=True),
        lambda value: value["items"][0].update(currency="USD"),
        lambda value: value["items"][0].update(instrument_id="XSHG:510300"),
        lambda value: value["items"][0].update(
            benchmark_account_id=value["items"][0]["strategy_account_id"]
        ),
        lambda value: value["items"][0]["stages"].pop(0),
        lambda value: value["items"][0]["stages"][2].update(
            as_of=value["items"][0]["stages"][1]["as_of"]
        ),
        lambda value: value["items"][0]["stages"][3]["strategy"].update(receivables="0"),
        lambda value: value["items"][0]["stages"][5]["strategy"].update(cost="60060"),
        lambda value: value["items"][0].update(cash="100000"),
        lambda value: value["items"][0]["benchmark"].update(fees="180"),
        lambda value: value["items"][0]["export_hashes"]["strategy"].update(json="not-hash"),
    ],
)
def test_manifest_rejects_identity_authority_history_and_math_tampering(change):
    value = manifest()
    change(value)
    with pytest.raises(RuntimeError, match="CHAIN_MANIFEST_"):
        acceptance.validate_manifest(value)


class FakeEngine:
    def __init__(self, url, connected=acceptance.DATABASE):
        self.url, self.connected, self.disposed, self.calls = make_url(url), connected, False, 0

    def connect(self):
        self.calls += 1
        engine = self

        class Connection:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                pass

            def scalar(self, _query):
                return engine.connected

        return Connection()

    def dispose(self):
        self.disposed = True


@pytest.mark.parametrize("flag", acceptance.FLAGS)
def test_flags_refuse_before_engine_creation(monkeypatch, flag):
    for name in acceptance.FLAGS:
        monkeypatch.setenv(name, "1")
    monkeypatch.delenv(flag)
    monkeypatch.setattr(
        acceptance, "create_database_engine", lambda *_: pytest.fail("engine created")
    )
    with pytest.raises(RuntimeError, match="CHAIN_EXPLICIT_ISOLATION_REQUIRED"):
        acceptance.checked_engine(object())


@pytest.mark.parametrize(
    "url",
    [
        "postgresql+psycopg://laicai@localhost:15432/" + acceptance.DATABASE,
        "postgresql+psycopg://postgres@127.0.0.1:15432/" + acceptance.DATABASE,
        "postgresql+psycopg://laicai@127.0.0.1:5432/" + acceptance.DATABASE,
        "postgresql+psycopg://laicai@127.0.0.1:15432/daily",
        "postgresql+psycopg://laicai@127.0.0.1:15432/" + acceptance.DATABASE + "?hostaddr=other",
    ],
)
def test_wrong_target_refused_before_any_connection_and_disposed(monkeypatch, url):
    for name in acceptance.FLAGS:
        monkeypatch.setenv(name, "1")
    engine = FakeEngine(url)
    monkeypatch.setattr(acceptance, "create_database_engine", lambda *_: engine)
    with pytest.raises(RuntimeError, match="CHAIN_EXACT_DATABASE_REQUIRED"):
        acceptance.checked_engine(object())
    assert engine.disposed and engine.calls == 0


@pytest.mark.parametrize(
    "connected,health", [("other", "ready"), (acceptance.DATABASE, "schema_pending")]
)
def test_connected_identity_and_migrated_health_required(monkeypatch, connected, health):
    for name in acceptance.FLAGS:
        monkeypatch.setenv(name, "1")
    engine = FakeEngine(
        "postgresql+psycopg://laicai@127.0.0.1:15432/" + acceptance.DATABASE, connected
    )
    monkeypatch.setattr(acceptance, "create_database_engine", lambda *_: engine)
    monkeypatch.setattr(acceptance, "database_health", lambda *_: SimpleNamespace(status=health))
    with pytest.raises(
        RuntimeError, match="CHAIN_CONNECTED_DATABASE_MISMATCH|CHAIN_MIGRATED_DATABASE_REQUIRED"
    ):
        acceptance.checked_engine(object())
    assert engine.disposed


def test_duplicate_json_keys_and_unreadable_artifacts_refused(tmp_path):
    path = tmp_path / "artifact.json"
    path.write_text('{"items":[],"items":[]}', encoding="utf-8")
    with pytest.raises(RuntimeError, match="CHAIN_ARTIFACT_DUPLICATE_KEY"):
        acceptance.read_json(path)
    with pytest.raises(RuntimeError, match="CHAIN_ARTIFACT_UNREADABLE"):
        acceptance.read_json(tmp_path / "absent.json")


def test_installed_provider_refused_before_retained_reads(monkeypatch):
    monkeypatch.setattr(acceptance.corporate_sources, "PROVIDERS", {"TEST:X": object()})
    monkeypatch.setattr(acceptance, "retained", lambda *_: pytest.fail("read attempted"))
    with pytest.raises(RuntimeError, match="CHAIN_PROVIDER_FREE_REQUIRED"):
        acceptance.audit(object())


def test_retained_fingerprint_mismatch_is_not_reseed(monkeypatch):
    value = manifest()
    monkeypatch.setattr(acceptance, "check_target", lambda *_, **__: None)
    monkeypatch.setattr(
        acceptance, "read_json", lambda path: value if path == acceptance.MANIFEST else {}
    )
    monkeypatch.setattr(
        acceptance, "fingerprint", lambda *_: pytest.fail("wrong retained digest should refuse")
    )
    with pytest.raises(RuntimeError, match="CHAIN_RETAINED_DATABASE_CHANGED"):
        acceptance.retained(object())


def test_crossing_real_close_refuses_before_any_report_or_database_access(monkeypatch):
    prepared = NOW.replace(hour=14)
    data = acceptance.scenario(prepared, token="C" * 32)
    after_close = NOW.replace(hour=15, minute=1)
    assert (
        max(s.closes_at for s in data.frame.calendar.sessions if s.closes_at <= after_close)
        != data.closes[-1]
    )
    monkeypatch.setattr(acceptance, "datetime", SimpleNamespace(now=lambda _tz: after_close))
    monkeypatch.setattr(acceptance, "Session", lambda *_: pytest.fail("database accessed"))
    with pytest.raises(RuntimeError, match="CHAIN_FINAL_CLOSE_CHANGED"):
        acceptance.finish(object(), data, {})


@pytest.mark.parametrize(
    "restored,target,accepted",
    [
        (False, acceptance.DATABASE, True),
        (False, acceptance.RESTORE_DATABASE, False),
        (True, acceptance.RESTORE_DATABASE, True),
        (True, acceptance.DATABASE, False),
        (True, "laicai_test_registered_bridge_restore20261011", False),
    ],
)
def test_restored_target_requires_explicit_exact_separate_scope(
    monkeypatch, restored, target, accepted
):
    for flag in acceptance.FLAGS:
        monkeypatch.setenv(flag, "1")
    engine = FakeEngine("postgresql+psycopg://laicai@127.0.0.1:15432/" + target, target)
    if accepted:
        acceptance.check_target(engine, restored=restored)
        assert engine.calls == 1
    else:
        with pytest.raises(RuntimeError, match="CHAIN_EXACT_DATABASE_REQUIRED"):
            acceptance.check_target(engine, restored=restored)
        assert engine.calls == 0


@pytest.mark.parametrize("restored", [1, None, "true"])
def test_restore_scope_is_strict_boolean(restored):
    with pytest.raises(RuntimeError, match="CHAIN_EXPLICIT_RESTORE_TARGET_REQUIRED"):
        acceptance.check_target(object(), restored=restored)


def test_restore_cannot_seed_before_engine_creation(monkeypatch):
    monkeypatch.setattr(
        acceptance.sys, "argv", ["accept_current_account_chain", "seed", "--restored"]
    )
    monkeypatch.setattr(
        acceptance, "checked_engine", lambda *_, **__: pytest.fail("engine created")
    )
    with pytest.raises(RuntimeError, match="CHAIN_RESTORE_SEED_FORBIDDEN"):
        acceptance.main()


def test_prior_artifacts_refuse_before_fingerprint_or_seed(monkeypatch, tmp_path):
    path = tmp_path / "existing.json"
    path.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(acceptance, "MANIFEST", path)
    monkeypatch.setattr(acceptance, "check_target", lambda *_: None)
    monkeypatch.setattr(acceptance, "fingerprint", lambda *_: pytest.fail("database scanned"))
    with pytest.raises(RuntimeError, match="CHAIN_PRIOR_ARTIFACTS_REFUSED"):
        acceptance.seed(object())


def test_preview_disables_inherited_collectors_and_disposes_audit_engine(monkeypatch, tmp_path):
    directory = tmp_path / "frontend" / "dist"
    directory.mkdir(parents=True)
    (directory / "index.html").write_text("test asset", encoding="utf-8")
    monkeypatch.setattr(acceptance, "ROOT", tmp_path)
    monkeypatch.setenv("LAICAI_FUND_DISTRIBUTIONS_ENABLED", "1")
    monkeypatch.setenv("LAICAI_MARKET_COLLECTION_ENABLED", "1")
    engine = FakeEngine("postgresql+psycopg://laicai@127.0.0.1:15432/" + acceptance.DATABASE)
    monkeypatch.setattr(acceptance, "checked_engine", lambda *_: engine)
    monkeypatch.setattr(acceptance, "audit", lambda *_: {})
    monkeypatch.setattr(acceptance, "read_only_app", lambda settings: settings)
    settings = acceptance.create_preview()
    assert not settings.fund_distributions_enabled
    assert not settings.market_collection_enabled
    assert engine.disposed


def test_restore_verifies_both_audits_fingerprints_and_enabled_triggers_without_relabel(
    monkeypatch,
):
    source, clone = object(), object()
    calls = []
    monkeypatch.setattr(
        acceptance, "check_target", lambda engine, **kwargs: calls.append((engine, kwargs))
    )
    monkeypatch.setattr(
        acceptance,
        "audit",
        lambda engine, **kwargs: {
            "fingerprint": hashed(123),
            "source_database": acceptance.DATABASE,
            "database": acceptance.RESTORE_DATABASE
            if kwargs.get("restored")
            else acceptance.DATABASE,
        },
    )
    monkeypatch.setattr(acceptance, "fingerprint", lambda *_: {"fixed": "same"})
    monkeypatch.setattr(acceptance, "trigger_states", lambda *_: 44)
    result = acceptance.verify_restore(source, clone)
    assert calls == [(source, {}), (clone, {"restored": True})]
    assert result["source_database"] == acceptance.DATABASE
    assert result["restored_database"] == acceptance.RESTORE_DATABASE
    assert result["restored"]["source_database"] == acceptance.DATABASE
    assert result["triggers"] == result["restored_triggers"] == 44


@pytest.mark.integration
def test_current_chain_real_services_in_new_checks_database_rollback():
    """One bounded in-process chain; exact checks DB only, no retained artifacts."""
    raw = os.environ.get("LAICAI_TEST_DATABASE_URL")
    if not raw:
        pytest.skip("dedicated current-chain checks database not configured")
    url = make_url(raw)
    if (url.host, url.port, url.database, url.username) != (
        "127.0.0.1",
        15432,
        "laicai_test_current_chain_checks20261011",
        "laicai",
    ) or url.query:
        pytest.skip("requires exact independent current-chain checks database")
    engine = acceptance.create_database_engine(acceptance.Settings(database_url=SecretStr(raw)))
    try:
        if acceptance.database_health(engine).status != "ready":
            pytest.fail("current-chain checks database must be fully migrated")
        with engine.connect() as connection:
            transaction = connection.begin()
            try:
                assert connection.scalar(text("SELECT current_database()")) == url.database
                assert connection.scalar(text("SELECT count(*) FROM simulation_accounts")) == 0
                data = acceptance.scenario(datetime.now(UTC))
                item = acceptance.prepare_history(connection, data)
                acceptance.provider_free()
                acceptance.finish(connection, data, item)
                acceptance.provider_free()
                assert len(item["stages"]) == 7
                assert item["cash"] == "70240" and item["equity"] == "103240"
                assert item["benchmark"]["cash"] == "10720"
                with Session(connection) as session:
                    payload = acceptance.comparison_service.detail(
                        session,
                        item["strategy_account_id"],
                        item["current_report_id"],
                        scope="fixture",
                    )
                    assert payload["summary"]["point_count"] == 8
                    assert payload["summary"]["excess_return"] == "-0.0648"
                    assert acceptance.exports(session, deepcopy(item)) == item["export_hashes"]
                    benchmark = accounts.read_account(
                        session, item["benchmark_account_id"], test_scope=True
                    )
                    with pytest.raises(accounts.AccountConflict) as denied:
                        acceptance.account_exports.load(
                            session,
                            benchmark["id"],
                            scope="fixture",
                            expected_revision=benchmark["revision"],
                        )
                    assert denied.value.code == "BENCHMARK_ACCOUNT_READ_ONLY"
                    assert denied.value.status == 403
            finally:
                if transaction.is_active:
                    transaction.rollback()
            assert connection.scalar(text("SELECT count(*) FROM simulation_accounts")) == 0
    finally:
        engine.dispose()
