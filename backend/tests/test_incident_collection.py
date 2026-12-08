"""Independent detection, complete source batches and no false recovery."""

from contextlib import contextmanager, nullcontext
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from sqlalchemy.dialects import postgresql
from test_alert_routes import alert, confirmation
from test_incident_store import finding as legacy_finding

from laicai.platform import incident_collection as collection
from laicai.platform import incident_store as store
from laicai.platform import scans
from laicai.platform.alert_schemas import AlertItem
from laicai.platform.health import DependencyHealth
from laicai.platform.incident_contract import binding_id, validate_finding
from laicai.platform.incident_schemas import IncidentRow
from laicai.platform.scan_records import (
    COVERAGE,
    PROFILE_KEY,
    Profile,
    ScanRecord,
    encode_profile,
    encode_record,
    metadata_key,
)

NOW = datetime(2026, 10, 16, 8, tzinfo=UTC)
SETTINGS = SimpleNamespace(
    market_collection_enabled=False,
    fund_distributions_enabled=False,
    fund_profiles_enabled=False,
    fund_cash_sources_enabled=False,
    stock_profiles_enabled=False,
    stock_daily_display_enabled=False,
)
FINGERPRINTS = {key: "a" * 64 for key in COVERAGE}
NEW_FINGERPRINTS = {key: "b" * 64 for key in COVERAGE}
DATABASE_CONTEXT = "c" * 64


def scan_status(scope, *, phase=None, finished=None):
    values = {}
    if phase is not None:
        cycle = NOW - timedelta(seconds=60)
        profile = Profile(
            "a" * 32, 1, "full", False, False, False, False, False, False, True, cycle
        )
        values[PROFILE_KEY] = encode_profile(profile)
        for key in COVERAGE:
            initial = (
                "disabled"
                if key
                in {
                    "market_collection",
                    "fund_distributions",
                    "fund_profiles",
                    "fund_cash_sources",
                    "stock_profiles",
                    "stock_daily",
                }
                else "pending"
            )
            record = ScanRecord(profile.run_id, profile.cycle, initial, None, None)
            if key == "backtest":
                record = ScanRecord(
                    profile.run_id,
                    profile.cycle,
                    phase,
                    NOW - timedelta(seconds=20) if phase != "pending" else None,
                    finished,
                )
            values[metadata_key(key)] = encode_record(record)
    return scans.project_scans(
        values,
        scope=scope,
        checked_at=NOW,
        market_enabled=False,
        distributions_enabled=False,
        profiles_enabled=False,
        fund_cash_sources_enabled=False,
        stock_profiles_enabled=False,
        stock_daily_enabled=False,
        fixture_database=True,
    )


def existing(finding, *, detected=NOW - timedelta(seconds=5)):
    return IncidentRow(
        incident_id=binding_id(finding.binding),
        binding=finding.binding,
        first_detected_at=detected,
        detected_at=detected,
        recorded_at=detected,
        source_occurred_at=finding.source_occurred_at,
        snapshot=finding.snapshot,
        state=finding.state,
        event_id="b" * 64,
        version=1,
        acknowledgement=None,
        history_terminal=False,
    )


@pytest.fixture
def publisher(monkeypatch):
    events, previous, added, missing = [], [], [], []
    current_time = [NOW]

    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def execution_options(self, **options):
            events.append(options)
            return self

        def begin(self):
            return nullcontext()

        def execute(self, statement):
            events.append(str(statement))

        def scalar(self, statement):
            events.append(str(statement))
            return True

    connection = Connection()
    engine = SimpleNamespace(
        connect=lambda: connection, url=SimpleNamespace(database="laicai_test_incidents")
    )

    class Session:
        def __init__(self, bind, **options):
            assert bind is connection and options == {"autoflush": False}

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def scalar(self, statement):
            assert str(statement) == "SELECT current_database()"
            return engine.url.database

        def begin_nested(self):
            return nullcontext()

    def read(session, *, scope, checked_at):
        assert checked_at == current_time[0]
        assert "SELECT pg_try_advisory_xact_lock(91817, 20261016)" in events
        return 0, [item for item in previous if item.binding.source_scope in {scope, "shared"}]

    def append(session, finding, *, detected_at, recorded_at):
        validate_finding(finding, detected_at=detected_at)
        assert recorded_at >= detected_at == current_time[0]
        added.append(finding)
        return object()

    def absent(session, identifier, **options):
        assert options == {"detected_at": current_time[0], "recorded_at": current_time[0]}
        missing.append(identifier)
        return object()

    sources = Mock(
        side_effect=lambda session, *, scope, **kwargs: ([], scan_status(scope), FINGERPRINTS)
    )
    monkeypatch.setattr(collection, "Session", Session)
    monkeypatch.setattr(
        collection,
        "journal_delivery_results",
        lambda _session, scopes: dict.fromkeys(scopes, "no_pending"),
    )
    monkeypatch.setattr(collection, "collect_sources", sources)
    monkeypatch.setattr(store, "read_rows", read)
    monkeypatch.setattr(store, "append_finding", append)
    monkeypatch.setattr(store, "append_not_reported", absent)
    from laicai.platform import health

    monkeypatch.setattr(health, "database_health", lambda _: DependencyHealth(status="ready"))
    from laicai.platform import incident_monitor_state

    identity = Mock(return_value=DATABASE_CONTEXT)
    monkeypatch.setattr(incident_monitor_state, "database_context", identity)
    return SimpleNamespace(
        engine=engine,
        connection=connection,
        events=events,
        previous=previous,
        added=added,
        missing=missing,
        sources=sources,
        identity=identity,
        now=current_time,
    )


def test_all_fifteen_components_once_shared_not_duplicated(publisher):
    result = collection.publish_once(publisher.engine, SETTINGS, clock=lambda: NOW)
    assert result == {
        "contract": "platform-incident-publication/v2",
        "status": "recorded",
        "database_context": DATABASE_CONTEXT,
        "source_checked_at": NOW,
        "recorded_at": NOW,
        "scope_results": {"real": "sampled", "fixture": "sampled"},
        "delivery_results": {"real": "no_pending", "fixture": "no_pending"},
        "observations": 15,
    }
    publisher.identity.assert_called_once()
    assert publisher.identity.call_args.kwargs == {"scope": "real"}
    assert len(publisher.added) == len({binding_id(item.binding) for item in publisher.added}) == 15
    assert sum(item.binding.source_scope == "shared" for item in publisher.added) == 8
    assert {item.binding.source_key for item in publisher.added} == set(COVERAGE)
    assert all(item.state == "open" for item in publisher.added)


def test_monitor_contention_is_a_verified_busy_not_fake_observation(publisher):
    publisher.connection.scalar = lambda statement: False
    result = collection.publish_once(publisher.engine, SETTINGS, clock=lambda: NOW)
    assert result == {
        "contract": "platform-incident-publication/v2",
        "status": "busy",
        "database_context": None,
        "source_checked_at": None,
        "recorded_at": None,
        "scope_results": {},
        "delivery_results": {},
        "observations": 0,
    }
    assert publisher.added == publisher.missing == []
    publisher.sources.assert_not_called()
    publisher.identity.assert_not_called()


def test_failed_scope_does_not_turn_absence_into_recovery(publisher, caplog):
    task = legacy_finding(scope="fixture", task=confirmation(scope="fixture"))
    publisher.previous.append(existing(task))

    def fail(session, *, scope, **_):
        if scope == "fixture":
            raise RuntimeError("SECRET_PASSWORD provider_url")
        return [], scan_status(scope), FINGERPRINTS

    publisher.sources.side_effect = fail
    result = collection.publish_once(publisher.engine, SETTINGS, clock=lambda: NOW)
    assert result["status"] == "recorded"
    assert result["scope_results"] == {"real": "sampled", "fixture": "unavailable"}
    assert publisher.missing == []
    monitors = [item for item in publisher.added if item.binding.source_type == "monitor"]
    assert len(monitors) == 1 and monitors[0].state == "unverified"
    assert monitors[0].binding.source_scope == "fixture"
    assert "SECRET_PASSWORD" not in caplog.text and "provider_url" not in caplog.text


def test_durable_confirmation_absence_does_not_replace_the_original_notice(publisher):
    task = legacy_finding(scope="fixture", task=confirmation(scope="fixture"))
    previous = existing(task)
    publisher.previous.append(previous)
    collection.publish_once(publisher.engine, SETTINGS, clock=lambda: NOW)
    assert publisher.missing == []
    assert not any(
        item.binding.source_type == "task" and item.state == "recovered" for item in publisher.added
    )


@pytest.mark.parametrize("reported", (False, True))
def test_decision_sampling_and_absence_never_overwrite_journal_owned_history(publisher, reported):
    from test_decision_window_alerts import project, window

    task = project(window(status="blocked", reason_code="RESUME_PROVIDER_UNAVAILABLE"))
    previous = existing(legacy_finding(scope="fixture", task=task))
    publisher.previous.append(previous)
    publisher.sources.side_effect = lambda session, *, scope, **_: (
        [AlertItem.model_validate(task)] if reported and scope == "fixture" else [],
        scan_status(scope),
        FINGERPRINTS,
    )
    collection.publish_once(publisher.engine, SETTINGS, clock=lambda: NOW)
    assert previous.incident_id not in publisher.missing
    assert not any(item.binding.source_type == "task" for item in publisher.added)


@pytest.mark.parametrize("kind", ["market_research", "registered_observation", "backtest"])
def test_journal_owned_subjects_never_receive_sample_or_absence_even_before_delivery(
    publisher, kind
):
    task = alert(scope="fixture", kind=kind)
    previous = existing(legacy_finding(scope="fixture", task=task))
    publisher.previous.append(previous)
    publisher.sources.side_effect = lambda session, *, scope, **_: (
        [AlertItem.model_validate(task)] if scope == "fixture" else [],
        scan_status(scope),
        FINGERPRINTS,
    )
    collection.publish_once(publisher.engine, SETTINGS, clock=lambda: NOW)
    assert previous.incident_id not in publisher.missing
    assert not any(item.binding.source_type == "task" for item in publisher.added)


def test_sampler_checks_its_own_journal_snapshot_after_an_earlier_drain(publisher, monkeypatch):
    calls = []

    def pending(_session, scopes):
        calls.append("pending")
        assert scopes == ["real", "fixture"]
        return {"real": "no_pending", "fixture": "pending"}

    monkeypatch.setattr(collection, "journal_delivery_results", pending)
    result = collection.publish_once(publisher.engine, SETTINGS, clock=lambda: NOW)
    assert calls == ["pending"]
    assert result["scope_results"] == {"real": "sampled", "fixture": "sampled"}
    assert result["delivery_results"] == {"real": "no_pending", "fixture": "pending"}
    # Valid scan observations are still preserved; backlog is not a source wipe.
    assert result["observations"] == len(publisher.added) == 15


@pytest.mark.parametrize(
    "pending,expected",
    [
        ([], {"real": "no_pending", "fixture": "no_pending"}),
        (["fixture"], {"real": "no_pending", "fixture": "pending"}),
        (["real"], {"real": "pending", "fixture": "no_pending"}),
        (["fixture", "real"], {"real": "pending", "fixture": "pending"}),
    ],
)
def test_journal_pending_projection_is_scope_local_and_uses_only_unreceipted_sources(
    pending, expected
):
    calls = []

    def scalars(statement):
        compiled = statement.compile(dialect=postgresql.dialect())
        sql = str(compiled)
        calls.append(sql)
        assert "SELECT DISTINCT CASE" in sql
        assert "source_relation IN" in sql
        assert "platform_task_source_events.after ->>" in sql
        assert "platform_task_source_events.context ->>" in sql
        assert compiled.params == {
            "contract_1": "platform-task-source/v1",
            "source_relation_1": ["research_runs", "backtest_runs"],
            "after_1": "data_mode",
            "contract_2": "platform-task-source/v1",
            "source_relation_2": ["research_attempts", "backtest_attempts"],
            "context_1": "data_mode",
            "contract_3": "platform-confirmation-source/v1",
            "source_relation_3": ["confirmation_runs", "confirmation_attempts"],
            "context_2": "data_mode",
            "contract_4": "platform-valuation-source/v1",
            "source_relation_4": "valuation_jobs",
            "context_3": "data_mode",
            "contract_5": "platform-corporate-source/v1",
            "source_relation_5": "action_jobs",
            "context_4": "data_mode",
            "contract_6": "platform-comparison-source/v1",
            "source_relation_6": "comparison_jobs",
            "context_5": "data_mode",
            "contract_7": "platform-decision-source/v1",
            "source_relation_7": "decision_windows",
            "context_6": "data_mode",
        }
        assert "NOT (EXISTS" in sql and "platform_task_source_deliveries" in sql
        assert not any(
            token in sql.upper()
            for token in (
                "MAX(",
                "FOR UPDATE",
                "FOR SHARE",
                "FROM RESEARCH_",
                "FROM BACKTEST_",
                "FROM CONFIRMATION_",
                "FROM VALUATION_JOBS",
                "FROM ACTION_JOBS",
            )
        )
        return pending

    result = collection.journal_delivery_results(
        SimpleNamespace(scalars=scalars), ["real", "fixture"]
    )
    assert result == expected and len(calls) == 1


@pytest.mark.parametrize("pending", [[None], ["unknown"], [1], ["fixture"]])
def test_invalid_or_other_scope_pending_does_not_become_a_healthy_zero(pending):
    session = SimpleNamespace(scalars=lambda _statement: pending)
    with pytest.raises(store.IncidentError):
        collection.journal_delivery_results(session, ["real"])


@pytest.mark.parametrize(
    "unavailable,pending", [(False, False), (True, False), (False, True), (True, True)]
)
def test_true_source_failure_and_delivery_backlog_remain_independent(
    publisher, monkeypatch, unavailable, pending
):
    original = publisher.sources.side_effect

    def sources(session, *, scope, **kwargs):
        if unavailable and scope == "fixture":
            raise RuntimeError("PRIVATE_V2_SOURCE_FAILURE")
        return original(session, scope=scope, **kwargs)

    publisher.sources.side_effect = sources
    monkeypatch.setattr(
        collection,
        "journal_delivery_results",
        lambda _session, scopes: {
            scope: "pending" if pending and scope == "fixture" else "no_pending" for scope in scopes
        },
    )
    result = collection.publish_once(publisher.engine, SETTINGS, clock=lambda: NOW)
    assert result["scope_results"] == {
        "real": "sampled",
        "fixture": "unavailable" if unavailable else "sampled",
    }
    assert result["delivery_results"] == {
        "real": "no_pending",
        "fixture": "pending" if pending else "no_pending",
    }


@pytest.mark.parametrize("old_detected,recovered", [(5, False), (30, True)])
def test_returned_scan_needs_new_actual_completion(publisher, old_detected, recovered):
    old_finding = next(
        item
        for item in collection.source_findings(
            [], scan_status("real"), scope="real", record_fingerprints=FINGERPRINTS
        )
        if item.binding.source_key == "backtest"
    )
    prior = existing(old_finding, detected=NOW - timedelta(seconds=old_detected))
    publisher.previous.append(prior)
    publisher.sources.side_effect = lambda session, *, scope, **_: (
        [],
        scan_status(scope, phase="returned", finished=NOW - timedelta(seconds=10)),
        NEW_FINGERPRINTS,
    )
    collection.publish_once(publisher.engine, SETTINGS, clock=lambda: NOW)
    completed = [item for item in publisher.added if item.binding.source_key == "backtest"]
    if recovered:
        assert len(completed) == 1 and completed[0].state == "recovered"
        assert prior.incident_id not in publisher.missing
    else:
        assert completed == [] and publisher.missing == [prior.incident_id]


def test_normal_baseline_scan_and_pending_do_not_create_incidents(publisher):
    publisher.sources.side_effect = lambda session, *, scope, **_: (
        [],
        scan_status(scope, phase="pending"),
        FINGERPRINTS,
    )
    result = collection.publish_once(publisher.engine, SETTINGS, clock=lambda: NOW)
    assert result["observations"] == 0
    assert result["status"] == "recorded"
    assert result["scope_results"] == {"real": "sampled", "fixture": "sampled"}
    assert publisher.added == []


def test_all_source_scopes_unavailable_can_commit_only_the_monitor_observations(publisher, caplog):
    publisher.sources.side_effect = ValueError("PRIVATE_SOURCE_CREDENTIAL")
    result = collection.publish_once(publisher.engine, SETTINGS, clock=lambda: NOW)
    assert result["status"] == "recorded" and result["observations"] == 2
    assert result["scope_results"] == {"real": "unavailable", "fixture": "unavailable"}
    assert all(item.binding.source_type == "monitor" for item in publisher.added)
    assert "PRIVATE_SOURCE_CREDENTIAL" not in str(result) + caplog.text


def test_normal_database_receipt_has_only_its_actual_real_scope(publisher):
    publisher.engine.url.database = "laicai_daily"
    result = collection.publish_once(publisher.engine, SETTINGS, clock=lambda: NOW)
    assert result["scope_results"] == {"real": "sampled"}
    assert {call.kwargs["scope"] for call in publisher.sources.call_args_list} == {"real"}


def test_publication_receipt_is_not_observable_until_transaction_exit(publisher):
    completed = []

    @contextmanager
    def transaction():
        completed.append("begin")
        yield
        completed.append("commit")

    publisher.connection.begin = transaction
    result = collection.publish_once(publisher.engine, SETTINGS, clock=lambda: NOW)
    completed.append("returned")
    assert completed == ["begin", "commit", "returned"]
    assert result["status"] == "recorded"


def test_commit_exception_never_returns_a_successful_receipt(publisher):
    @contextmanager
    def transaction():
        yield
        raise RuntimeError("PRIVATE_COMMIT_ERROR")

    publisher.connection.begin = transaction
    with pytest.raises(RuntimeError, match="^PRIVATE_COMMIT_ERROR$"):
        collection.publish_once(publisher.engine, SETTINGS, clock=lambda: NOW)


def test_database_context_failure_never_reads_or_records_source_evidence(publisher):
    publisher.identity.side_effect = RuntimeError("identity unavailable")
    with pytest.raises(RuntimeError, match="^identity unavailable$"):
        collection.publish_once(publisher.engine, SETTINGS, clock=lambda: NOW)
    publisher.sources.assert_not_called()
    assert publisher.added == publisher.missing == []


def test_running_after_fault_is_waiting_not_recovery(publisher):
    old = next(
        item
        for item in collection.source_findings([], scan_status("real"), scope="real")
        if item.binding.source_key == "backtest"
    )
    publisher.previous.append(existing(old))
    publisher.sources.side_effect = lambda session, *, scope, **_: (
        [],
        scan_status(scope, phase="running"),
        FINGERPRINTS,
    )
    collection.publish_once(publisher.engine, SETTINGS, clock=lambda: NOW)
    current = [item for item in publisher.added if item.binding.source_key == "backtest"]
    assert len(current) == 1 and current[0].state == "waiting"


def test_clock_regression_cannot_publish_new_observation(publisher):
    times = iter([NOW, NOW - timedelta(microseconds=1)])
    with pytest.raises(store.IncidentError, match="^INCIDENT_CLOCK_INVALID$"):
        collection.publish_once(publisher.engine, SETTINGS, clock=lambda: next(times))
    assert publisher.added == publisher.missing == []


def test_source_batch_keeps_candidates_after_twentieth(monkeypatch):
    values = [alert(number, scope="fixture") for number in range(1, 26)]
    monkeypatch.setattr(collection.alerts, "load_alerts", lambda *args, **kwargs: values.copy())
    for module, name in (
        (collection.confirmation_alerts, "load_confirmation_alerts"),
        (collection.account_job_alerts, "load_account_job_alerts"),
        (collection.comparison_alerts, "load_comparison_alerts"),
        (collection.prediction_alerts, "load_prediction_alerts"),
        (collection.decision_window_alerts, "load_decision_window_alerts"),
    ):
        monkeypatch.setattr(module, name, lambda *args, **kwargs: [])
    monkeypatch.setattr(
        collection.scans, "load_scans", lambda *args, **kwargs: scan_status("fixture")
    )
    tasks, _, _ = collection.collect_sources(
        object(), scope="fixture", checked_at=NOW, settings=SETTINGS
    )
    assert len(tasks) == 25 and tasks[-1].id == values[-1]["id"]


@pytest.mark.parametrize("future_profile", [False, True])
def test_unchanged_future_metadata_cannot_recover_when_time_catches_up(publisher, future_profile):
    started = NOW + timedelta(minutes=30)
    completed = started + timedelta(seconds=10)
    cycle = started if future_profile else NOW - timedelta(seconds=60)
    profile = Profile("c" * 32, 1, "full", False, False, False, False, False, False, True, cycle)
    values = {PROFILE_KEY: encode_profile(profile)}
    for key in COVERAGE:
        phase = (
            "disabled"
            if key
            in {
                "market_collection",
                "fund_distributions",
                "fund_profiles",
                "fund_cash_sources",
                "stock_profiles",
                "stock_daily",
            }
            else "pending"
        )
        record = ScanRecord(profile.run_id, profile.cycle, phase, None, None)
        if key == "backtest":
            record = ScanRecord(profile.run_id, profile.cycle, "returned", started, completed)
        values[metadata_key(key)] = encode_record(record)
    original = values.copy()
    fingerprints = collection.scan_record_fingerprints(values)

    def projected(scope, checked):
        return scans.project_scans(
            values,
            scope=scope,
            checked_at=checked,
            market_enabled=False,
            distributions_enabled=False,
            profiles_enabled=False,
            fund_cash_sources_enabled=False,
            stock_profiles_enabled=False,
            stock_daily_enabled=False,
            fixture_database=True,
        )

    invalid = next(
        item
        for item in collection.source_findings(
            [], projected("real", NOW), scope="real", record_fingerprints=fingerprints
        )
        if item.binding.source_key == "backtest"
    )
    assert invalid.snapshot.scan.item.state == "invalid"
    prior = existing(invalid, detected=NOW)
    publisher.previous.append(prior)
    later = completed + timedelta(seconds=1)
    publisher.now[0] = later
    publisher.sources.side_effect = lambda session, *, scope, **_: (
        [],
        projected(scope, later),
        collection.scan_record_fingerprints(values),
    )
    candidate = next(item for item in projected("real", later).items if item.key == "backtest")
    assert candidate.state == "fresh" and candidate.last_scan > prior.detected_at
    collection.publish_once(publisher.engine, SETTINGS, clock=lambda: later)
    assert prior.incident_id in publisher.missing
    assert not any(
        item.binding.source_key == "backtest" and item.state == "recovered"
        for item in publisher.added
    )
    assert values == original and collection.scan_record_fingerprints(values) == fingerprints


def test_opaque_reference_does_not_publish_raw_metadata_text():
    values = {PROFILE_KEY: "PRIVATE_PASSWORD raw-profile", metadata_key("backtest"): "PRIVATE_URL"}
    references = collection.scan_record_fingerprints(values)
    assert len(references) == 15 and all(len(value) == 64 for value in references.values())
    assert "PRIVATE" not in str(references) and "raw-profile" not in str(references)


def test_changed_invalid_reference_is_persisted_before_it_naturally_becomes_valid(
    publisher, monkeypatch
):
    from laicai.platform.incident_contract import not_reported_signature, semantic_signature

    values = {}

    def records(finish, *, cycle=NOW - timedelta(seconds=60), number=1):
        profile = Profile(
            "d" * 32, number, "full", False, False, False, False, False, False, True, cycle
        )
        values.clear()
        values[PROFILE_KEY] = encode_profile(profile)
        for key in COVERAGE:
            phase = (
                "disabled"
                if key
                in {
                    "market_collection",
                    "fund_distributions",
                    "fund_profiles",
                    "fund_cash_sources",
                    "stock_profiles",
                    "stock_daily",
                }
                else "pending"
            )
            record = ScanRecord(profile.run_id, number, phase, None, None)
            if key == "backtest":
                record = ScanRecord(
                    profile.run_id, number, "returned", finish - timedelta(seconds=1), finish
                )
            values[metadata_key(key)] = encode_record(record)

    def batch(scope):
        status = scans.project_scans(
            values,
            scope=scope,
            checked_at=publisher.now[0],
            market_enabled=False,
            distributions_enabled=False,
            profiles_enabled=False,
            fund_cash_sources_enabled=False,
            stock_profiles_enabled=False,
            stock_daily_enabled=False,
            fixture_database=True,
        )
        return [], status, collection.scan_record_fingerprints(values)

    records(NOW + timedelta(minutes=25))
    tasks, status, proof = batch("real")
    first = next(
        value
        for value in collection.source_findings(
            tasks, status, scope="real", record_fingerprints=proof
        )
        if value.binding.source_key == "backtest"
    )
    old = existing(first, detected=NOW)
    publisher.previous.append(old)
    signatures = {old.incident_id: semantic_signature(first)}
    original_append, original_missing = store.append_finding, store.append_not_reported

    def save_row(identifier, value):
        publisher.previous[:] = [
            row for row in publisher.previous if row.incident_id != identifier
        ] + [value]

    def append(session, finding, **options):
        identifier, signature = binding_id(finding.binding), semantic_signature(finding)
        if signatures.get(identifier) == signature:
            return None
        original_append(session, finding, **options)
        prior = next((row for row in publisher.previous if row.incident_id == identifier), None)
        saved = existing(finding, detected=publisher.now[0])
        if prior:
            saved = saved.model_copy(
                update={"first_detected_at": prior.first_detected_at, "version": prior.version + 1}
            )
        save_row(identifier, saved)
        signatures[identifier] = signature
        return object()

    def absent(session, identifier, **options):
        prior = next(row for row in publisher.previous if row.incident_id == identifier)
        signature = not_reported_signature(prior.binding, prior.snapshot, prior.source_occurred_at)
        if signatures[identifier] == signature:
            return None
        original_missing(session, identifier, **options)
        save_row(
            identifier,
            prior.model_copy(
                update={
                    "state": "unverified",
                    "detected_at": publisher.now[0],
                    "recorded_at": publisher.now[0],
                    "version": prior.version + 1,
                }
            ),
        )
        signatures[identifier] = signature
        return object()

    monkeypatch.setattr(store, "append_finding", append)
    monkeypatch.setattr(store, "append_not_reported", absent)
    publisher.sources.side_effect = lambda session, *, scope, **_: batch(scope)
    publisher.now[0] = NOW + timedelta(minutes=1)
    records(NOW + timedelta(minutes=30))  # Different invalid B, same public state/reason.
    collection.publish_once(publisher.engine, SETTINGS, clock=lambda: publisher.now[0])
    second = next(row for row in publisher.previous if row.incident_id == old.incident_id)
    assert (
        second.version == 2
        and second.snapshot.scan.record_fingerprint != old.snapshot.scan.record_fingerprint
    )
    publisher.now[0] = NOW + timedelta(minutes=30, seconds=1)
    collection.publish_once(publisher.engine, SETTINGS, clock=lambda: publisher.now[0])
    unseen = next(row for row in publisher.previous if row.incident_id == old.incident_id)
    assert (
        unseen.state == "unverified"
        and unseen.snapshot.scan.record_fingerprint == second.snapshot.scan.record_fingerprint
    )
    current = publisher.now[0]
    records(current + timedelta(seconds=2), cycle=current + timedelta(seconds=1), number=2)
    publisher.now[0] = current + timedelta(seconds=3)
    collection.publish_once(publisher.engine, SETTINGS, clock=lambda: publisher.now[0])
    actual = next(row for row in publisher.previous if row.incident_id == old.incident_id)
    assert (
        actual.state == "recovered"
        and actual.snapshot.scan.record_fingerprint != second.snapshot.scan.record_fingerprint
    )
