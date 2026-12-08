"""Offline contracts only; never connect to PostgreSQL or start a Worker."""

import json
from contextlib import nullcontext
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock

import accept_account_matrix as acceptance
import account_matrix_fixtures as fixtures
import pytest
from sqlalchemy.engine import URL

from laicai.execution import (
    accounts,
    benchmark_sources,
    corporate_sources,
    readiness,
    valuation_sources,
)
from laicai.research.pipeline import PipelineRejected, prepare_batch
from laicai.research.strategies import service as strategies

NOW = datetime(2026, 10, 11, 8, 30, tzinfo=UTC)
TOKEN = "0123456789ABCDEF0123456789ABCDEF"


@pytest.fixture
def matrix():
    return fixtures.frames(NOW, token=TOKEN)


def manifest():
    items = []
    for index, key in enumerate(fixtures.MATRIX_KEYS):
        currency, algorithm = key.split("-", 1)
        items.append(
            {
                "key": key,
                "currency": currency,
                "algorithm_id": algorithm,
                "instrument_id": f"TEST:MATRIX_{currency}",
                "release_version": 1,
                "revision": 2,
                "cash": "100",
                "equity": "120.5",
                "state_hash": "a" * 64,
                "binding_hash": "b" * 64,
                **{
                    name: f"{name}-{index}"
                    for name in (
                        "strategy_account_id",
                        "benchmark_account_id",
                        "pair_id",
                        "release_id",
                        "current_report_id",
                        "ledger_id",
                    )
                },
            }
        )
    return {
        "contract": acceptance.CONTRACT,
        "database": acceptance.DATABASE,
        "data_mode": "fixture",
        "api_origin": "http://127.0.0.1:8033",
        "historical_fixture_clock": True,
        "system_clock": True,
        "account_count": 8,
        "visible_account_count": 4,
        "items": items,
    }


def test_frames_have_independent_identity_source_calendar_and_decimal_currency(matrix):
    assert tuple(frame.identity.currency for frame in matrix) == fixtures.CURRENCIES
    for frame in matrix:
        assert frame.identity.id.startswith("TEST:") and len(frame.identity.symbol) <= 32
        assert frame.identity.venue == "TEST" and frame.identity.verification_status == "fixture"
        assert frame.identity.timezone == "UTC"
        assert (
            frame.rules.currency == frame.initial_batch.source.currency == frame.identity.currency
        )
        assert isinstance(frame.initial_cash, Decimal)
        assert frame.identity.capabilities["simulation"].status == "disabled"
        assert all(
            not getattr(frame.initial_batch.source, flag)
            for flag in (
                "identity_verified",
                "usage_verified",
                "units_verified",
                "completion_verified",
            )
        )
        assert frame.calendar.sessions[-1].opens_at > NOW
        assert frame.calendar.sessions[-2].closes_at == frame.last_close < NOW
        assert frame.initial_batch.cutoff < frame.formal_batch.cutoff < frame.last_close
        assert frame.formal_batch.kind == "formal"
        assert frame.initial_batch.kind == frame.valuation_batch.kind == "backfill"
    for name in ("id", "symbol"):
        assert len({getattr(frame.identity, name) for frame in matrix}) == 2
    assert len({frame.initial_batch.source.source_id for frame in matrix}) == 2
    assert len({frame.initial_batch.source.evidence_hash for frame in matrix}) == 2
    assert len({frame.initial_batch.calendar.calendar_id for frame in matrix}) == 2
    assert len({frame.initial_batch.calendar.evidence_hash for frame in matrix}) == 2


@pytest.mark.parametrize("currency_index", (0, 1))
@pytest.mark.parametrize("kind", ("initial_batch", "formal_batch", "valuation_batch"))
def test_all_batches_pass_actual_pure_pipeline(matrix, currency_index, kind):
    prepared = prepare_batch(getattr(matrix[currency_index], kind))
    assert prepared.result.status == "bullish"
    assert prepared.result.reason_code is None


@pytest.mark.parametrize("currency_index", (0, 1))
def test_opening_readiness_is_complete_fixture_not_formal(matrix, currency_index):
    frame = matrix[currency_index]
    at = frame.initial_batch.bars[-1].completed_at + timedelta(minutes=10)
    request, bundle, registry = fixtures.readiness_inputs(frame, at)
    report = readiness.check_readiness(request, bundle, registry)
    assert report.status == "fixture_ready", report.reasons
    assert report.fixture_data_ready is True and report.formal_data_ready is False
    for category in readiness.CATEGORIES:
        proof = getattr(bundle, category).proof
        approval = next(item for item in registry.approvals if item.category == category)
        assert proof.instrument_id == approval.instrument_id == frame.identity.id
        assert proof.currency == approval.currency == frame.identity.currency
        assert approval.normalized_payload_hash == readiness.evidence_digest(
            getattr(bundle, category)
        )
    for case in bundle.actions.known_cases:
        assert case.normalized_event.currency == frame.identity.currency
        assert case.normalized_event.instrument_id == frame.identity.id
        approved = next(item for item in registry.known_cases if item.case_id == case.case_id)
        assert approved.expected_normalized_hash == readiness.event_digest(case.normalized_event)


def test_cross_currency_readiness_registry_cannot_approve_other_identity(matrix):
    at = matrix[0].initial_batch.bars[-1].completed_at + timedelta(minutes=10)
    request, bundle, _ = fixtures.readiness_inputs(matrix[1], at)
    _, _, registry = fixtures.readiness_inputs(matrix[0], at)
    report = readiness.check_readiness(request, bundle, registry)
    assert report.status == "blocked" and report.fixture_data_ready is False
    assert report.formal_data_ready is False


@pytest.mark.parametrize("currency_index", (0, 1))
def test_corporate_policy_is_exact_complete_empty_coverage(matrix, currency_index):
    frame = matrix[currency_index]
    supplied, registry, finalization = fixtures.corporate_input(frame, NOW)
    row = SimpleNamespace(
        instrument_id=frame.identity.id,
        currency=frame.identity.currency,
        data_mode="fixture",
        created_at=frame.initial_batch.cutoff + timedelta(minutes=8),
    )
    accepted, provenance = corporate_sources.validate(
        supplied,
        row=row,
        identity=frame.identity,
        now=NOW,
        registry=registry,
        finalization_approvals=(finalization,),
    )
    assert accepted == supplied and provenance["actions"] == []
    assert finalization.input_hash == corporate_sources.input_digest(supplied)
    other = fixtures.corporate_input(matrix[1 - currency_index], NOW)[2]
    with pytest.raises(corporate_sources.SourceRejected, match="ACTION_FINALIZATION_NOT_APPROVED"):
        corporate_sources.validate(
            supplied,
            row=row,
            identity=frame.identity,
            now=NOW,
            registry=registry,
            finalization_approvals=(other,),
        )


def value_inputs(frame):
    bar = frame.valuation_batch.bars[-1]
    return fixtures.valuation_input(
        frame,
        SimpleNamespace(id="snapshot", input_hash="c" * 64),
        SimpleNamespace(
            id="bar",
            source_id=frame.valuation_batch.source.source_id,
            close=bar.close,
            received_at=bar.received_at,
        ),
        NOW,
    )


def test_valuation_approvals_bind_each_receipt_identity_currency_and_normalized_hash(matrix):
    prepared = [value_inputs(frame) for frame in matrix]
    for index, frame in enumerate(matrix):
        supplied, approvals = prepared[index]
        assert supplied.as_of == frame.last_close
        assert supplied.actions.complete is True and supplied.actions.events == ()
        assert (
            supplied.prices[0].price.currency
            == supplied.actions.currency
            == frame.identity.currency
        )
        for category, receipt in (
            ("calendar", supplied.calendar),
            ("market", supplied.prices[0]),
            ("actions", supplied.actions),
        ):
            assert (
                valuation_sources._approved(
                    approvals,
                    category,
                    receipt,
                    frame.identity,
                    supplied.as_of,
                    NOW,
                )
                is True
            )
            assert (
                valuation_sources._approved(
                    prepared[1 - index][1],
                    category,
                    receipt,
                    frame.identity,
                    supplied.as_of,
                    NOW,
                )
                is False
            )
            changed = tuple(replace(item, normalized_hash="0" * 64) for item in approvals)
            assert (
                valuation_sources._approved(
                    changed,
                    category,
                    receipt,
                    frame.identity,
                    supplied.as_of,
                    NOW,
                )
                is False
            )


@pytest.mark.parametrize(
    "currency_index,algorithm,quantity,cash,fees,equity",
    (
        (0, "dual-ma", "700", "29930", "70", "117430"),
        (0, "price-momentum", "300", "69970", "30", "107470"),
        (0, None, "800", "19920", "80", "119920"),
        (1, "dual-ma", "500", "5485.5", "14.5", "21485.5"),
        (1, "price-momentum", "200", "14194.2", "5.8", "20594.2"),
        (1, None, "600", "2582.6", "17.4", "21782.6"),
    ),
)
def test_independent_exact_balance_oracle(
    matrix, currency_index, algorithm, quantity, cash, fees, equity
):
    assert fixtures.expected_balances(matrix[currency_index], algorithm) == {
        "quantity": quantity,
        "cash": cash,
        "fees": fees,
        "equity": equity,
    }


def test_two_real_algorithm_configs_use_distinct_sizing_with_same_currency_identity(matrix):
    for frame in matrix:
        ma, momentum = (fixtures.config_for(frame, algorithm) for algorithm in fixtures.ALGORITHMS)
        assert ma.instrument_ids == momentum.instrument_ids == (frame.identity.id,)
        assert ma.algorithm_id == "dual-ma" and momentum.algorithm_id == "price-momentum"
        assert ma.risk.max_position_weight == Decimal("0.9")
        assert momentum.risk.max_position_weight == Decimal("0.4")


@pytest.mark.parametrize("raises", (False, True))
def test_historical_clock_never_survives_fixture_scope(raises):
    before = accounts.utc_now, strategies.datetime
    try:
        with fixtures.historical_clock(NOW) as controlled:
            assert accounts.utc_now() == strategies.datetime.now(UTC) == NOW
            controlled["now"] += timedelta(seconds=1)
            assert accounts.utc_now() == strategies.datetime.now(UTC) == NOW + timedelta(seconds=1)
            if raises:
                raise LookupError("fixture-only")
    except LookupError:
        assert raises
    assert before == (accounts.utc_now, strategies.datetime)


def test_scoped_test_providers_and_approvals_restore_on_failure(matrix):
    modules = (benchmark_sources, corporate_sources, valuation_sources)
    before = tuple((item.PROVIDERS, item.TRUSTED_REGISTRY) for item in modules)
    finalizations = corporate_sources.FINALIZATION_APPROVALS
    with (
        pytest.raises(LookupError),
        fixtures.benchmark_inputs(matrix[0], NOW, "snapshot"),
        fixtures.corporate_inputs(matrix, NOW),
        fixtures.valuation_inputs({frame.identity.id: value_inputs(frame) for frame in matrix}),
    ):
        assert set(corporate_sources.PROVIDERS) == {frame.identity.id for frame in matrix}
        assert set(valuation_sources.PROVIDERS) == {frame.identity.id for frame in matrix}
        raise LookupError("restore-all")
    assert before == tuple((item.PROVIDERS, item.TRUSTED_REGISTRY) for item in modules)
    assert finalizations == corporate_sources.FINALIZATION_APPROVALS


def test_manifest_contract():
    value = manifest()
    assert acceptance.validate_manifest(value) is value


@pytest.mark.parametrize(
    "field,value",
    (
        ("database", "laicai"),
        ("data_mode", "real"),
        ("api_origin", "http://127.0.0.1:8000"),
        ("historical_fixture_clock", 1),
        ("system_clock", 1),
        ("account_count", True),
        ("visible_account_count", 8),
        ("items", []),
        ("items", [None]),
    ),
)
def test_manifest_rejects_wrong_top_level_contract(field, value):
    supplied = manifest()
    supplied[field] = value
    with pytest.raises(RuntimeError, match="MATRIX_MANIFEST"):
        acceptance.validate_manifest(supplied)


@pytest.mark.parametrize(
    "field,value",
    (
        ("currency", "EUR"),
        ("algorithm_id", "invented"),
        ("instrument_id", "REAL:ABC"),
        ("release_version", True),
        ("release_version", 0),
        ("cash", 100),
        ("cash", "NaN"),
        ("equity", "-1"),
        ("equity", "1e5"),
        ("state_hash", "0" * 63),
        ("binding_hash", None),
        ("current_report_id", ""),
        ("ledger_id", None),
    ),
)
def test_manifest_rejects_wrong_item_contract(field, value):
    supplied = manifest()
    supplied["items"][0][field] = value
    with pytest.raises(RuntimeError, match="MATRIX_MANIFEST"):
        acceptance.validate_manifest(supplied)


def test_manifest_forbids_any_account_role_overlap_and_duplicate_report():
    supplied = manifest()
    supplied["items"][0]["benchmark_account_id"] = supplied["items"][1]["strategy_account_id"]
    with pytest.raises(RuntimeError, match="ACCOUNT_ROLES_OVERLAP"):
        acceptance.validate_manifest(supplied)
    supplied = manifest()
    supplied["items"][0]["current_report_id"] = supplied["items"][1]["current_report_id"]
    with pytest.raises(RuntimeError, match="DUPLICATE_OR_MISSING_ID"):
        acceptance.validate_manifest(supplied)


def fake_engine(**url_changes):
    defaults = {"host": "127.0.0.1", "port": 15432, "database": acceptance.DATABASE}
    engine = Mock(url=URL.create("postgresql+psycopg", **(defaults | url_changes)))
    connection = Mock()
    connection.scalar.return_value = acceptance.DATABASE
    engine.connect.return_value = nullcontext(connection)
    return engine, connection


def allow_flags(monkeypatch):
    for flag in acceptance.FLAGS:
        monkeypatch.setenv(flag, "1")


@pytest.mark.parametrize("flag", acceptance.FLAGS)
def test_missing_explicit_flag_never_constructs_engine(monkeypatch, flag):
    allow_flags(monkeypatch)
    monkeypatch.delenv(flag)
    creator = Mock(side_effect=AssertionError("no engine allowed"))
    monkeypatch.setattr(acceptance, "create_database_engine", creator)
    with pytest.raises(RuntimeError, match="EXPLICIT_ISOLATION_REQUIRED"):
        acceptance.checked_engine(None)
    creator.assert_not_called()


@pytest.mark.parametrize(
    "url_changes",
    (
        {"host": "localhost"},
        {"host": "example.com"},
        {"port": 5432},
        {"database": "laicai_test_other"},
        {"query": {"hostaddr": "8.8.8.8"}},
        {"query": {"service": "production"}},
        {"query": {"dbname": "personal"}},
    ),
)
def test_wrong_target_never_connects_and_disposes(monkeypatch, url_changes):
    allow_flags(monkeypatch)
    engine, _ = fake_engine(**url_changes)
    monkeypatch.setattr(acceptance, "create_database_engine", lambda _: engine)
    with pytest.raises(RuntimeError, match="MATRIX_.*DATABASE"):
        acceptance.checked_engine(None)
    engine.connect.assert_not_called()
    engine.dispose.assert_called_once()


def test_connected_identity_and_migration_health_are_required(monkeypatch):
    allow_flags(monkeypatch)
    engine, connection = fake_engine()
    monkeypatch.setattr(acceptance, "create_database_engine", lambda _: engine)
    connection.scalar.return_value = "wrong_test"
    with pytest.raises(RuntimeError, match="CONNECTED_DATABASE_MISMATCH"):
        acceptance.checked_engine(None)
    engine.dispose.assert_called_once()
    engine, _ = fake_engine()
    monkeypatch.setattr(acceptance, "create_database_engine", lambda _: engine)
    monkeypatch.setattr(acceptance, "database_health", lambda _: SimpleNamespace(status="blocked"))
    with pytest.raises(RuntimeError, match="MIGRATED_DATABASE_REQUIRED"):
        acceptance.checked_engine(None)
    engine.dispose.assert_called_once()


def test_exact_isolated_engine_returns_without_disposal(monkeypatch):
    allow_flags(monkeypatch)
    engine, _ = fake_engine()
    monkeypatch.setattr(acceptance, "create_database_engine", lambda _: engine)
    monkeypatch.setattr(acceptance, "database_health", lambda _: SimpleNamespace(status="ready"))
    assert acceptance.checked_engine(None) is engine
    engine.dispose.assert_not_called()


def test_negative_case_checks_no_financial_digest_change(monkeypatch):
    session = SimpleNamespace(begin_nested=lambda: nullcontext())
    monkeypatch.setattr(acceptance, "account_digest", lambda *_: "same")

    def rejected():
        raise accounts.AccountConflict("CURRENCY_MISMATCH")

    assert (
        acceptance.rejected_without_facts(session, ("a",), rejected, "CURRENCY_MISMATCH")
        == "CURRENCY_MISMATCH"
    )
    with pytest.raises(RuntimeError, match="NOT_REJECTED"):
        acceptance.rejected_without_facts(session, ("a",), lambda: None, "CURRENCY_MISMATCH")
    with pytest.raises(RuntimeError, match="WRONG_REASON"):
        acceptance.rejected_without_facts(session, ("a",), rejected, "OTHER")
    digest = Mock(side_effect=("before", "after"))
    monkeypatch.setattr(acceptance, "account_digest", digest)
    with pytest.raises(RuntimeError, match="CHANGED_FINANCIAL_FACTS"):
        acceptance.rejected_without_facts(session, ("a",), rejected, "CURRENCY_MISMATCH")


def test_seed_single_outer_transaction_rolls_back_on_finite_failure(monkeypatch, tmp_path):
    for name in ("MANIFEST", "BASELINE", "AUDIT"):
        monkeypatch.setattr(acceptance, name, tmp_path / f"{name}.json")
    monkeypatch.setattr(acceptance, "assert_fresh", lambda *_: None)
    monkeypatch.setattr(acceptance, "fingerprint", lambda *_: {})
    entered, exited = [], []

    class Transaction:
        def __enter__(self):
            entered.append(True)
            return "same-connection"

        def __exit__(self, kind, error, traceback):
            exited.append(kind)

    engine = SimpleNamespace(begin=lambda: Transaction())
    monkeypatch.setattr(
        acceptance,
        "seed_history",
        lambda binding, _: (
            ([], {}) if binding == "same-connection" else pytest.fail("wrong binding")
        ),
    )

    def fail(binding, *_):
        assert binding == "same-connection"
        raise ValueError("synthetic-confirm-failure")

    monkeypatch.setattr(acceptance, "finite_confirm", fail)
    with pytest.raises(ValueError, match="synthetic-confirm-failure"):
        acceptance.seed(engine)
    assert entered == [True] and exited == [ValueError]
    assert list(tmp_path.iterdir()) == []


def mocked_complete_seed(monkeypatch, tmp_path, *, counts=(8, 4), invalid_manifest=False):
    for name in ("MANIFEST", "BASELINE", "AUDIT"):
        monkeypatch.setattr(acceptance, name, tmp_path / f"{name}.json")
    baseline = {"simulation_accounts": {"count": 8}, "account_comparisons": {"count": 4}}
    fingerprints = Mock(side_effect=({}, baseline))
    monkeypatch.setattr(acceptance, "fingerprint", fingerprints)
    monkeypatch.setattr(acceptance, "assert_fresh", lambda *_: None)
    connection = SimpleNamespace(scalar=Mock(side_effect=counts))
    exits = []

    class Transaction:
        def __enter__(self):
            return connection

        def __exit__(self, kind, error, traceback):
            exits.append(kind)

    items = manifest()["items"]
    if invalid_manifest:
        items[0]["state_hash"] = "invalid"

    def history(binding, *_):
        assert binding is connection
        return items, {"second_strategy_preserved_old_history": True}

    def confirmed(binding, *_):
        assert binding is connection
        return ["OPEN_EVIDENCE_CONTEXT_MISMATCH", "CURRENCY_MISMATCH"]

    def reports(binding, *_):
        assert binding is connection
        return "VALUATION_CALENDAR_UNAPPROVED"

    monkeypatch.setattr(acceptance, "seed_history", history)
    monkeypatch.setattr(acceptance, "finite_confirm", confirmed)
    monkeypatch.setattr(acceptance, "finite_reports", reports)
    return SimpleNamespace(begin=lambda: Transaction()), fingerprints, exits, connection


@pytest.mark.parametrize("counts", ((7, 4), (8, 3)))
def test_final_counts_fail_before_commit_and_any_artifact(monkeypatch, tmp_path, counts):
    engine, fingerprints, exits, _ = mocked_complete_seed(monkeypatch, tmp_path, counts=counts)
    with pytest.raises(RuntimeError, match="MATRIX_FINAL_COUNTS_INVALID"):
        acceptance.seed(engine)
    assert exits == [RuntimeError] and fingerprints.call_count == 1
    assert list(tmp_path.iterdir()) == []


def test_final_manifest_fails_before_commit_and_any_artifact(monkeypatch, tmp_path):
    engine, fingerprints, exits, _ = mocked_complete_seed(
        monkeypatch,
        tmp_path,
        invalid_manifest=True,
    )
    with pytest.raises(RuntimeError, match="MATRIX_MANIFEST_HASH_INVALID"):
        acceptance.seed(engine)
    assert exits == [RuntimeError] and fingerprints.call_count == 1
    assert list(tmp_path.iterdir()) == []


def test_successful_seed_validates_inside_transaction_then_writes_artifacts(monkeypatch, tmp_path):
    engine, fingerprints, exits, connection = mocked_complete_seed(monkeypatch, tmp_path)
    original = acceptance.validate_manifest
    original_store = acceptance.store_new

    def validated(value):
        assert exits == [] and fingerprints.call_count == 1
        assert connection.scalar.call_count == 2
        return original(value)

    def stored(path, value):
        assert exits == [None] and fingerprints.call_count == 2
        return original_store(path, value)

    monkeypatch.setattr(acceptance, "validate_manifest", validated)
    monkeypatch.setattr(acceptance, "store_new", stored)
    result = acceptance.seed(engine)
    assert result["fingerprint"]
    assert sorted(path.name for path in tmp_path.iterdir()) == ["BASELINE.json", "MANIFEST.json"]


@pytest.mark.parametrize(
    "stage", ("fingerprint", "baseline_counts", "baseline_file", "manifest_file")
)
def test_post_commit_failure_explicitly_preserves_database_and_never_retries(
    monkeypatch, tmp_path, stage
):
    engine, fingerprints, exits, _ = mocked_complete_seed(monkeypatch, tmp_path)
    baseline = {"simulation_accounts": {"count": 8}, "account_comparisons": {"count": 4}}
    if stage == "fingerprint":
        fingerprints.side_effect = ({}, OSError("private-storage-message"))
    elif stage == "baseline_counts":
        fingerprints.side_effect = ({}, {**baseline, "simulation_accounts": {"count": 9}})
    else:
        original = acceptance.store_new

        def fail_file(path, value):
            if path.name == ("BASELINE.json" if stage == "baseline_file" else "MANIFEST.json"):
                raise OSError("private-filesystem-message")
            original(path, value)

        monkeypatch.setattr(acceptance, "store_new", fail_file)
    with pytest.raises(RuntimeError, match="^MATRIX_DATABASE_COMMITTED_ARTIFACTS_INCOMPLETE$"):
        acceptance.seed(engine)
    assert exits == [None] and fingerprints.call_count == 2
    assert sorted(path.name for path in tmp_path.iterdir()) == (
        ["BASELINE.json"] if stage == "manifest_file" else []
    )


@pytest.mark.parametrize("fails", (False, True))
def test_read_guard_allows_known_read_locks_and_always_detaches(monkeypatch, fails):
    listener, remover = Mock(), Mock()
    monkeypatch.setattr(acceptance.event, "listen", listener)
    monkeypatch.setattr(acceptance.event, "remove", remover)
    engine = object()
    try:
        with acceptance.guarded_reads(engine):
            listener.assert_called_once_with(engine, "before_cursor_execute", acceptance.guard_sql)
            acceptance.guard_sql(None, None, "SELECT * FROM simulation_accounts FOR UPDATE")
            if fails:
                raise LookupError("read-failed")
    except LookupError:
        assert fails
    remover.assert_called_once_with(engine, "before_cursor_execute", acceptance.guard_sql)


@pytest.mark.parametrize(
    "sql",
    (
        "UPDATE simulation_accounts SET revision=0",
        "DELETE FROM simulation_facts",
        "INSERT INTO simulation_accounts DEFAULT VALUES",
        "DROP TABLE simulation_facts",
        "SELECT 1; DELETE FROM simulation_facts",
        "WITH x AS (DELETE FROM simulation_facts) SELECT 1",
    ),
)
def test_read_guard_rejects_mutation_and_multiple_statements(sql):
    with pytest.raises(RuntimeError, match="refused"):
        acceptance.guard_sql(None, None, sql)


def test_provider_free_audit_uses_guarded_normal_transaction_and_stable_fingerprint(
    monkeypatch,
    tmp_path,
):
    value = manifest()
    baseline = {"synthetic_fingerprint": "unchanged"}
    value["fingerprint"] = acceptance.replay.digest(baseline)
    for name in ("MANIFEST", "BASELINE", "AUDIT"):
        monkeypatch.setattr(acceptance, name, tmp_path / f"{name}.json")
    acceptance.store_new(acceptance.MANIFEST, value)
    acceptance.store_new(acceptance.BASELINE, baseline)
    fingerprints = Mock(return_value=baseline)
    monkeypatch.setattr(acceptance, "fingerprint", fingerprints)
    listener, remover = Mock(), Mock()
    monkeypatch.setattr(acceptance.event, "listen", listener)
    monkeypatch.setattr(acceptance.event, "remove", remover)
    session = Mock()
    session.begin.return_value = nullcontext()
    monkeypatch.setattr(acceptance, "Session", lambda _: nullcontext(session))
    indexed = {item["strategy_account_id"]: item for item in value["items"]}
    releases = {
        item["release_id"]: {
            "version": item["release_version"],
            "config": {
                "algorithm_id": item["algorithm_id"],
                "instrument_ids": [item["instrument_id"]],
            },
        }
        for item in value["items"]
    }
    monkeypatch.setattr(
        acceptance.accounts, "read_account", lambda _, identifier, **_kw: indexed[identifier]
    )
    monkeypatch.setattr(
        acceptance.strategies, "get_release", lambda _, identifier: releases[identifier]
    )
    monkeypatch.setattr(acceptance.strategies, "release_dict", lambda _, release: release)
    monkeypatch.setattr(
        acceptance.account_exports,
        "load",
        lambda _, identifier, **_kw: {"ledger_id": indexed[identifier]["ledger_id"]},
    )
    monkeypatch.setattr(
        acceptance.comparison_service,
        "detail",
        lambda _, identifier, *_args, **_kw: {
            "currency": indexed[identifier]["currency"],
            "summary": {"strategy": {"end_equity": indexed[identifier]["equity"]}},
        },
    )
    engine = object()
    result = acceptance.audit(engine)
    assert result["rows_and_schema_unchanged"] is True
    assert json.loads(acceptance.AUDIT.read_text())["fingerprint"] == value["fingerprint"]
    assert fingerprints.call_count == 2
    session.execute.assert_not_called()  # no SET TRANSACTION READ ONLY before read locks
    listener.assert_called_once_with(engine, "before_cursor_execute", acceptance.guard_sql)
    remover.assert_called_once_with(engine, "before_cursor_execute", acceptance.guard_sql)


def test_prior_artifacts_refuse_before_any_database_access(monkeypatch, tmp_path):
    existing = tmp_path / "manifest.json"
    existing.touch()
    monkeypatch.setattr(acceptance, "MANIFEST", existing)
    monkeypatch.setattr(acceptance, "fingerprint", Mock(side_effect=AssertionError("no reads")))
    with pytest.raises(RuntimeError, match="PRIOR_ACCEPTANCE_ARTIFACTS_REFUSED"):
        acceptance.seed(None)


def test_cross_currency_market_source_tampering_does_not_pass_formal_identity(matrix):
    # Fixture bypass never permits a REAL publication, even if its payload is valid.
    wrong = matrix[0].formal_batch.model_copy(update={"data_mode": "real"})
    with pytest.raises(PipelineRejected, match="REAL_IDENTITY_REQUIRED"):
        prepare_batch(wrong)


@pytest.mark.parametrize("invalid", (datetime(2026, 10, 11), "2026-10-11", None))
def test_invalid_clock_rejected(invalid):
    with pytest.raises(ValueError, match="MATRIX_CLOCK_INVALID"):
        fixtures.frames(invalid)


@pytest.mark.parametrize("token", ("ABC", "a" * 32, "G" * 32))
def test_invalid_identity_token_rejected(token):
    with pytest.raises(ValueError, match="MATRIX_TOKEN_INVALID"):
        fixtures.frames(NOW, token=token)
