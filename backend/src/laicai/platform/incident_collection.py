"""Independent platform observation, never a financial source or GET side effect."""

import logging
from datetime import UTC, datetime

from sqlalchemy import text
from sqlalchemy.orm import Session

from laicai.platform import (
    account_job_alerts,
    alert_pages,
    alerts,
    comparison_alerts,
    confirmation_alerts,
    decision_window_alerts,
    prediction_alerts,
    scans,
)
from laicai.platform.alert_schemas import AlertItem
from laicai.platform.incident_schemas import (
    Finding,
    IncidentBinding,
    IncidentSnapshot,
    MonitorEvidence,
    ScanEvidence,
)
from laicai.platform.scan_records import COMPONENT_SCOPES, COVERAGE, PROFILE_KEY, metadata_key
from laicai.platform.source_delivery_kinds import DURABLE_SOURCE_KINDS


def utc_now():
    return datetime.now(UTC)


def _clock(clock, after=None):
    try:
        now = clock()
        if not isinstance(now, datetime) or now.utcoffset() is None:
            raise ValueError
        now = now.astimezone(UTC)
        if after is not None and now < after:
            raise ValueError
        return now
    except Exception:
        from laicai.platform.incident_store import IncidentError

        raise IncidentError("INCIDENT_CLOCK_INVALID", 503) from None


def scan_record_fingerprints(values):
    from laicai.platform.incident_contract import digest

    return {
        key: digest(
            {
                "contract": "incident-scan-reference/v1",
                "key": key,
                "profile": values.get(PROFILE_KEY),
                "record": values.get(metadata_key(key)),
            }
        )
        for key in COVERAGE
    }


def collect_sources(session, *, scope, checked_at, settings):
    """Validate all candidates, never only the first page of current reminders."""
    rows = alerts.load_alerts(session, scope=scope, checked_at=checked_at)
    for reader in (
        confirmation_alerts.load_confirmation_alerts,
        account_job_alerts.load_account_job_alerts,
        comparison_alerts.load_comparison_alerts,
        prediction_alerts.load_prediction_alerts,
        decision_window_alerts.load_decision_window_alerts,
    ):
        rows.extend(reader(session, scope=scope, checked_at=checked_at))
    # Validate all nine kinds without current-attention filtering or side effects.
    alert_pages.validate_batch(rows, scope=scope, now=checked_at)
    fingerprints = {}

    def capture(values):
        fingerprints.update(scan_record_fingerprints(values))

    scan_status = scans.load_scans(
        session,
        scope=scope,
        checked_at=checked_at,
        market_enabled=settings.market_collection_enabled,
        distributions_enabled=settings.fund_distributions_enabled,
        profiles_enabled=settings.fund_profiles_enabled,
        fund_cash_sources_enabled=settings.fund_cash_sources_enabled,
        stock_profiles_enabled=settings.stock_profiles_enabled,
        stock_daily_enabled=settings.stock_daily_display_enabled,
        record_sink=capture,
    )
    return [AlertItem.model_validate(row) for row in rows], scan_status, fingerprints


def source_findings(task_items, scan_status, *, scope, record_fingerprints=None):
    from laicai.platform.incident_contract import source_id

    result = []
    for item in task_items:
        # Journal-owned subjects cannot be overwritten by mutable sampling, even
        # before the first delivery. Sampling cannot overwrite their history.
        if item.kind in DURABLE_SOURCE_KINDS:
            continue
        result.append(
            Finding(
                binding=IncidentBinding(
                    source_scope=scope,
                    source_type="task",
                    source_key=item.kind,
                    source_id=item.id,
                    instrument_id=item.instrument_id,
                ),
                state={
                    "active": "open",
                    "waiting": "waiting",
                    "recovered": "recovered",
                    "closed": "closed",
                }[item.state],
                source_occurred_at=item.occurred_at,
                snapshot=IncidentSnapshot(task=item, scan=None, monitor=None),
            )
        )
    for item in scan_status.items:
        actual = COMPONENT_SCOPES[item.key]
        if actual not in {scope, "shared"}:
            continue  # Other-scope skips are not actual evidence for that component.
        state = (
            "open"
            if item.state in {"late", "missing", "invalid", "failed"}
            or item.outcome == "dispatch_errors"
            else "recovered"
            if item.state == "fresh"
            else "waiting"
            if item.state in {"pending", "running"}
            else "unverified"
        )
        evidence = ScanEvidence(
            item=item,
            record_fingerprint=(record_fingerprints or {}).get(item.key),
            worker_mode=scan_status.worker_mode,
            configuration_match=(
                "unrecorded"
                if scan_status.worker_mode is None
                else "mismatch"
                if item.reason_code == "SCAN_CONFIGURATION_MISMATCH"
                else "matched"
            ),
            cycle_started_at=scan_status.cycle_started_at,
        )
        result.append(
            Finding(
                binding=IncidentBinding(
                    source_scope=actual,
                    source_type="scan",
                    source_key=item.key,
                    source_id=source_id("scan", item.key),
                    instrument_id=None,
                ),
                state=state,
                source_occurred_at=item.last_scan or item.started_at,
                snapshot=IncidentSnapshot(task=None, scan=evidence, monitor=None),
            )
        )
    return result


def collect_valuation_findings(session, *, scope, checked_at, targets):
    """Ready cursors supplement existing faults; they never seed healthy history."""
    if not targets:
        return []
    from laicai.platform.valuation_incident_sources import collect_valuation_candidates

    return collect_valuation_candidates(
        session, scope=scope, checked_at=checked_at, targets=targets
    )


def collect_corporate_findings(session, *, scope, checked_at, targets):
    if not targets:
        return []
    from laicai.platform.corporate_incident_sources import collect_corporate_candidates

    return collect_corporate_candidates(
        session, scope=scope, checked_at=checked_at, targets=targets
    )


def collect_comparison_findings(session, *, scope, checked_at, targets):
    if not targets:
        return []
    from laicai.platform.comparison_incident_sources import collect_comparison_candidates

    return collect_comparison_candidates(
        session, scope=scope, checked_at=checked_at, targets=targets
    )


def journal_delivery_results(session, scopes):
    """Project visible pending edges per scope in this exact sampling snapshot.

    Never derive a scope's backlog from aggregate consumer counts or MAX IDs.
    Unknown/missing source scopes fail closed, not as a healthy zero.
    """
    from sqlalchemy import and_, case, exists, select

    from laicai.platform.task_source_delivery_models import PlatformTaskSourceDelivery as Delivery
    from laicai.platform.task_source_models import PlatformTaskSourceEvent as Source

    mode = case(
        (
            and_(
                Source.contract == "platform-task-source/v1",
                Source.source_relation.in_(("research_runs", "backtest_runs")),
            ),
            Source.after["data_mode"].as_string(),
        ),
        (
            and_(
                Source.contract == "platform-task-source/v1",
                Source.source_relation.in_(("research_attempts", "backtest_attempts")),
            ),
            Source.context["data_mode"].as_string(),
        ),
        (
            and_(
                Source.contract == "platform-confirmation-source/v1",
                Source.source_relation.in_(("confirmation_runs", "confirmation_attempts")),
            ),
            Source.context["data_mode"].as_string(),
        ),
        (
            and_(
                Source.contract == "platform-valuation-source/v1",
                Source.source_relation == "valuation_jobs",
            ),
            Source.context["data_mode"].as_string(),
        ),
        (
            and_(
                Source.contract == "platform-corporate-source/v1",
                Source.source_relation == "action_jobs",
            ),
            Source.context["data_mode"].as_string(),
        ),
        (
            and_(
                Source.contract == "platform-comparison-source/v1",
                Source.source_relation == "comparison_jobs",
            ),
            Source.context["data_mode"].as_string(),
        ),
        (
            and_(
                Source.contract == "platform-decision-source/v1",
                Source.source_relation == "decision_windows",
            ),
            Source.context["data_mode"].as_string(),
        ),
        else_=None,
    )
    pending = set(
        session.scalars(
            select(mode)
            .select_from(Source)
            .where(~exists().where(Delivery.source_event_id == Source.id))
            .distinct()
        )
    )
    if set(scopes) not in ({"real"}, {"real", "fixture"}) or any(
        type(value) is not str or value not in scopes for value in pending
    ):
        from laicai.platform.incident_contract import IncidentError

        raise IncidentError()
    return {scope: "pending" if scope in pending else "no_pending" for scope in scopes}


def publish_once(engine, settings, *, clock=utc_now):
    """One finite collection; serialization is independent of Worker ownership."""
    from laicai.platform import incident_store as store
    from laicai.platform.health import database_health
    from laicai.platform.incident_contract import binding_id, source_id
    from laicai.platform.incident_monitor_schemas import PublicationResult
    from laicai.platform.incident_monitor_state import database_context

    if database_health(engine).status != "ready":
        raise store.IncidentError("INCIDENTS_STORAGE_UNAVAILABLE", 503)
    with engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
        with connection.begin(), Session(connection, autoflush=False) as session:
            connection.execute(text("SET LOCAL statement_timeout = '10s'"))
            connection.execute(text("SET LOCAL search_path = public"))
            acquired = connection.scalar(text("SELECT pg_try_advisory_xact_lock(91817, 20261016)"))
            if acquired is not True:
                return PublicationResult(
                    contract="platform-incident-publication/v2",
                    status="busy",
                    database_context=None,
                    source_checked_at=None,
                    recorded_at=None,
                    scope_results={},
                    delivery_results={},
                    observations=0,
                ).model_dump()
            actual = session.scalar(text("SELECT current_database()"))
            if type(actual) is not str or actual != engine.url.database:
                raise store.IncidentError("INCIDENTS_STORAGE_UNAVAILABLE", 503)
            context = database_context(session, scope="real")
            checked = _clock(clock)
            scope_list = ["real", "fixture"] if "test" in actual.lower().split("_") else ["real"]
            previous, findings, successful = {}, {}, set()
            for scope in scope_list:
                _, rows = store.read_rows(session, scope=scope, checked_at=checked)
                previous.update({row.incident_id: row for row in rows})
                try:
                    with session.begin_nested():
                        tasks, scan_status, fingerprints = collect_sources(
                            session,
                            scope=scope,
                            checked_at=checked,
                            settings=settings,
                        )
                        batch = source_findings(
                            tasks,
                            scan_status,
                            scope=scope,
                            record_fingerprints=fingerprints,
                        )
                        # Financial source subjects belong exclusively to the journal.
                    successful.add(scope)
                except Exception:
                    # A source failure cannot erase its previous observations or
                    # publish a false recovery. Do not persist the exception text.
                    logging.getLogger(__name__).warning("Incident source snapshot unavailable")
                    batch = [
                        Finding(
                            binding=IncidentBinding(
                                source_scope=scope,
                                source_type="monitor",
                                source_key="source_snapshot",
                                source_id=source_id("monitor", "source_snapshot"),
                                instrument_id=None,
                            ),
                            state="unverified",
                            source_occurred_at=None,
                            snapshot=IncidentSnapshot(
                                task=None,
                                scan=None,
                                monitor=MonitorEvidence(
                                    reason_code="INCIDENT_SOURCE_UNAVAILABLE",
                                ),
                            ),
                        )
                    ]
                for finding in batch:
                    identity = binding_id(finding.binding)
                    if identity in findings and findings[identity] != finding:
                        raise store.IncidentError("INCIDENTS_STORAGE_UNAVAILABLE", 503)
                    findings[identity] = finding
            recorded = _clock(clock, checked)
            appended = 0
            seen = set()
            for identity, finding in findings.items():
                old = previous.get(identity)
                if finding.binding.source_type == "scan":
                    # Do not create healthy baseline incidents. A later returned
                    # call must genuinely finish after the prior detection; an
                    # old invalid/future timestamp becoming past is no recovery.
                    if old is None and finding.state != "open":
                        continue
                    if (
                        old is not None
                        and finding.state == "recovered"
                        and (
                            finding.source_occurred_at is None
                            or finding.source_occurred_at <= old.detected_at
                            or finding.snapshot.scan.record_fingerprint is None
                            or old.snapshot.scan.record_fingerprint is None
                            or finding.snapshot.scan.record_fingerprint
                            == old.snapshot.scan.record_fingerprint
                        )
                    ):
                        seen.add(identity)
                        if old.state not in {"recovered", "closed"}:
                            appended += (
                                store.append_not_reported(
                                    session,
                                    identity,
                                    detected_at=checked,
                                    recorded_at=recorded,
                                )
                                is not None
                            )
                        continue
                seen.add(identity)
                appended += (
                    store.append_finding(
                        session,
                        finding,
                        detected_at=checked,
                        recorded_at=recorded,
                    )
                    is not None
                )
            for identity, old in previous.items():
                if (
                    identity not in seen
                    and old.binding.source_scope in successful
                    and old.binding.source_type in {"task", "monitor"}
                    and not (
                        old.binding.source_type == "task"
                        and old.binding.source_key in DURABLE_SOURCE_KINDS
                    )
                    and old.state not in {"recovered", "closed"}
                ):
                    appended += (
                        store.append_not_reported(
                            session,
                            identity,
                            detected_at=checked,
                            recorded_at=recorded,
                        )
                        is not None
                    )
            delivery_results = journal_delivery_results(session, scope_list)
            result = PublicationResult(
                contract="platform-incident-publication/v2",
                status="recorded",
                database_context=context,
                source_checked_at=checked,
                recorded_at=recorded,
                scope_results={
                    scope: "sampled" if scope in successful else "unavailable"
                    for scope in scope_list
                },
                delivery_results=delivery_results,
                observations=appended,
            ).model_dump()
    # A caller observes this receipt only after the transaction context has
    # actually committed. recorded_at is event recording time, not commit time.
    return result
