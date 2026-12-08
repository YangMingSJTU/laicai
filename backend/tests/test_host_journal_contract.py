"""Closed models and original-byte pair admission only; no files, PG, API or workers."""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from pydantic import ValidationError

from laicai.platform import host_journal_contract as c

NOW = datetime(2026, 10, 27, 3, 4, 5, 123456, tzinfo=UTC)
ROOT, OCCURRENCE, BACKUP, RESTORE, PLAN = (f"{index:032x}" for index in range(1, 6))
INSTANCE = "00000000-0000-0000-0000-000000000001"
RELEASE = "00000000-0000-0000-0000-000000000002"
RUN = "00000000-0000-0000-0000-000000000003"
SUCCESS = {
    "config.observed_effective": "observed_effective",
    "backup.create": "created",
    "backup.inspect": "archive_verified",
    "backup.restore": "restored_verified",
    "backup.schedule.plan": "planned",
    "backup.schedule.install": "installed",
    "backup.schedule.remove": "removed",
    "report.prepare_export": "prepared",
}
ERRORS = (ValidationError, c.HostJournalRejected)


def root():
    return c.RootDescriptor(contract="host-journal-root/v1", root_id=ROOT, created_at=NOW)


def started(action="backup.create", *, occurrence=OCCURRENCE, **changes):
    channel = (
        "startup"
        if action == "config.observed_effective"
        else "http"
        if action == "report.prepare_export"
        else "cli"
    )
    value = {
        "contract": "host-journal-started/v1",
        "root_id": ROOT,
        "occurrence_id": occurrence,
        "action": action,
        "actor": {
            "kind": "authenticated_single_user" if channel == "http" else "local_program",
            "channel": channel,
        },
        "object": {"kind": "operation_attempt", "id": occurrence},
        "before_version": None,
        "context": {
            "api_instance_id": INSTANCE if channel in {"http", "startup"} else None,
            "schema_revision": "0050_sensitive_access",
            "source_fingerprint": "a" * 64,
            "access_policy_fingerprint": "b" * 64 if channel != "cli" else None,
        },
        "occurred_at": NOW,
        "recorded_at": NOW,
    }
    return c.Started.model_validate({**value, **changes})


def configuration():
    return c.ConfigurationSummary(
        **{
            key: 3 if key == "db_connect_timeout" else False
            for key in c.ConfigurationSummary.model_fields
        }
    )


def finished(start=None, *, outcome=None, **changes):
    start = started() if start is None else start
    outcome = SUCCESS[start.action] if outcome is None else outcome
    obj, details, refs = None, None, []
    if outcome not in {"rejected", "unconfirmed", "disabled", "not_due"}:
        if start.action == "config.observed_effective":
            obj = {"kind": "api_instance", "id": INSTANCE}
            details = {"kind": "configuration_effective", "summary": configuration()}
        elif start.action in {"backup.create", "backup.inspect"}:
            obj = {"kind": "backup_archive", "id": BACKUP, "root_id": ROOT}
            details = (
                {
                    "kind": "backup_created",
                    "archive_verification": "toc_only",
                    "retention": "unconfirmed",
                    "removed_count": None,
                }
                if outcome == "created"
                else {"kind": "backup_inspected", "archive_verification": "toc_only"}
            )
            refs = [{"kind": "archive_manifest", "id": BACKUP, "sha256": "c" * 64, "bytes": 123}]
        elif start.action == "backup.restore":
            obj = {"kind": "restore", "id": RESTORE, "backup_id": BACKUP, "root_id": ROOT}
            details = {
                "kind": "restore_verified",
                "target_retained": True,
                "services_started": False,
                "verification": {
                    "verified": True,
                    "table_count": 74,
                    "protection_count": 123,
                    "sequence_count": 15,
                    "logical_sha256": "d" * 64,
                },
            }
            refs = [{"kind": "restore_receipt", "id": RESTORE, "sha256": "c" * 64, "bytes": 123}]
        elif start.action.startswith("backup.schedule."):
            obj = {"kind": "backup_plan", "id": PLAN}
            if outcome == "planned":
                details = {
                    "kind": "schedule_planned",
                    "safe_projection": {
                        "plan_id": PLAN,
                        "backup_root_id": ROOT,
                        "schema_revision": "0050_sensitive_access",
                        "workspace_fingerprint": "a" * 64,
                        "configured_target_fingerprint": "b" * 64,
                    },
                }
            else:
                refs = [
                    {
                        "kind": "schedule_install_receipt"
                        if outcome == "installed"
                        else "schedule_remove_receipt",
                        "id": PLAN,
                        "sha256": "c" * 64,
                        "bytes": 123,
                    }
                ]
        else:
            obj = {"kind": "backtest_report", "id": "e" * 64, "release_id": RELEASE, "run_id": RUN}
            details = {"kind": "report_prepared", "format": "csv", "bytes": 123, "sha256": "f" * 64}
    reason = {
        "rejected": "SOURCE_REJECTED",
        "unconfirmed": "SOURCE_OUTCOME_UNCONFIRMED",
        "disabled": "SOURCE_DISABLED",
        "not_due": "SOURCE_NOT_DUE",
    }.get(outcome, "SOURCE_RESULT_OBSERVED")
    value = {
        "contract": "host-journal-finished/v1",
        "root_id": start.root_id,
        "occurrence_id": start.occurrence_id,
        "started_sha256": c.digest(start),
        "object": obj,
        "after_version": None,
        "outcome": outcome,
        "reason": reason,
        "source_refs": refs,
        "details": details,
        "occurred_at": NOW + timedelta(seconds=1),
        "recorded_at": NOW,
    }
    return c.Finished.model_validate({**value, **changes})


@pytest.mark.parametrize("action", list(SUCCESS))
def test_actual_source_success_domains_and_safe_typed_objects(action):
    start = started(action)
    final = finished(start)
    record = c.make_record(start, final, started_sha256=c.digest(start))
    assert len(c.RootDescriptor.model_fields) == 3 and len(c.Started.model_fields) == 10
    assert len(c.Finished.model_fields) == 12 and len(c.Record.model_fields) == 5
    assert record.journal_status == "recorded" and record.finished.outcome == SUCCESS[action]
    assert c.decode(c.canonical(record), c.Record) == record


@pytest.mark.parametrize("action", list(SUCCESS))
@pytest.mark.parametrize("outcome", ["rejected", "unconfirmed"])
def test_finished_business_unknown_is_separate_from_confirmed_file_registration(action, outcome):
    start = started(action)
    pending = c.make_record(start)
    assert pending.journal_status == "unconfirmed" and pending.finished is None
    complete = c.make_record(start, finished(start, outcome=outcome))
    assert complete.journal_status == "recorded" and complete.finished.outcome == outcome


@pytest.mark.parametrize(
    "action", ["backup.create", "backup.inspect", "backup.restore", "backup.schedule.plan"]
)
def test_actual_disabled_source_outcomes_are_not_disabled_journal(action):
    start = started(action)
    value = c.make_record(start, finished(start, outcome="disabled"))
    assert value.journal_status == "recorded" and value.finished.outcome == "disabled"


def test_daily_not_due_and_created_with_unknown_retention_preserve_original_meanings():
    start = started()
    assert c.make_record(start, finished(start, outcome="not_due")).finished.details is None
    actual = c.make_record(start, finished(start))
    assert actual.finished.outcome == "created"
    assert actual.finished.details.archive_verification == "toc_only"
    assert (
        actual.finished.details.retention == "unconfirmed"
        and actual.finished.details.removed_count is None
    )


@pytest.mark.parametrize(
    "action,outcome",
    [
        ("backup.inspect", "created"),
        ("backup.create", "restored_verified"),
        ("backup.schedule.install", "removed"),
        ("report.prepare_export", "disabled"),
        ("config.observed_effective", "not_due"),
    ],
)
def test_a_resealed_complete_record_cannot_relabel_a_different_product_outcome(action, outcome):
    start = started(action)
    with pytest.raises(ERRORS):
        c.make_record(start, finished(start, outcome=outcome))


@pytest.mark.parametrize(
    "field,value",
    [("root_id", "f" * 32), ("occurrence_id", "f" * 32), ("started_sha256", "f" * 64)],
)
def test_finished_is_bound_to_the_exact_original_started_identity_and_bytes(field, value):
    start = started()
    final = finished(start).model_copy(update={field: value})
    with pytest.raises(ERRORS):
        c.make_record(start, final)
    with pytest.raises(c.HostJournalRejected):
        c.make_record(start, started_sha256="f" * 64)


@pytest.mark.parametrize(
    "field", ["password", "cookie", "csrf_token", "path", "exception_message", "credentials"]
)
def test_all_file_envelopes_are_closed_against_private_or_free_text_fields(field):
    for value in [root(), started(), finished()]:
        payload = value.model_dump(mode="json")
        payload[field] = "controlled private content"
        with pytest.raises(ERRORS):
            type(value).model_validate(payload)


def test_verifier_related_fingerprint_and_raw_schedule_plan_are_not_safe_projections():
    payload = started().model_dump(mode="json")
    payload["context"]["access_configuration_fingerprint"] = "c" * 64
    with pytest.raises(ERRORS):
        c.Started.model_validate(payload)
    projection = finished(started("backup.schedule.plan")).details.safe_projection.model_dump(
        mode="json"
    )
    for key in ["secret_sha256", "workspace", "python", "xml_sha256", "secret.dpapi"]:
        with pytest.raises(ERRORS):
            c.SafePlanProjection.model_validate({**projection, key: "c" * 64})


@pytest.mark.parametrize(
    "actor",
    [
        {"kind": "authenticated_single_user", "channel": "cli"},
        {"kind": "local_program", "channel": "http"},
        {"kind": "local_program", "channel": "startup"},
    ],
)
def test_cli_never_guesses_human_or_startup_identity(actor):
    with pytest.raises(ERRORS):
        started(actor=actor)


def test_http_actor_does_not_follow_success_or_failure_outcome():
    start = started(
        "report.prepare_export", actor={"kind": "unauthenticated_request", "channel": "http"}
    )
    assert c.make_record(start, finished(start)).started.actor.kind == "unauthenticated_request"


def test_configuration_whitelist_is_exact_and_all_flags_are_strict_booleans():
    summary = configuration()
    assert len(type(summary).model_fields) == 14
    for name in type(summary).model_fields:
        values = summary.model_dump()
        values[name] = True if name == "db_connect_timeout" else 1
        with pytest.raises(ERRORS):
            c.ConfigurationSummary.model_validate(values)
    for name in ["auth_origin", "auth_password_hash", "database_url", "static_dir"]:
        with pytest.raises(ERRORS):
            c.ConfigurationSummary.model_validate({**summary.model_dump(), name: "private"})


def test_configuration_v1_original_hash_and_shape_stay_fixed_with_v2_reader():
    original = configuration()
    assert c.digest(original) == "9832912cc4901b1cb4b1d6f0ea6e1be0d1cac13b51fa007780c0016decb81b5d"
    start = started("config.observed_effective")
    final = finished(start)
    record = c.make_record(start, final)
    reread = c.Record.model_validate_json(record.model_dump_json())
    assert reread.model_dump() == record.model_dump()
    assert type(reread.finished.details) is c.ConfigurationDetails
    assert "intraday_monitor_enabled" not in reread.finished.details.summary.model_dump()


def test_configuration_v2_binds_monitor_and_source_hash_without_relabelling_v1():
    summary = c.ConfigurationSummaryV2(
        **configuration().model_dump(),
        intraday_monitor_enabled=True,
        intraday_source_fingerprint="e" * 64,
    )
    start = started("config.observed_effective")
    final = finished(
        start,
        details={"kind": "configuration_effective_v2", "summary": summary},
        after_version={
            "kind": "configuration_summary",
            "id": INSTANCE,
            "sha256": c.digest(summary),
        },
    )
    record = c.make_record(start, final)
    assert type(record.finished.details) is c.ConfigurationDetailsV2
    for changes in (
        {"intraday_monitor_enabled": 1},
        {"intraday_source_fingerprint": "http://127.0.0.1:9000/private"},
        {"intraday_source_url": "private"},
    ):
        with pytest.raises(ERRORS):
            c.ConfigurationSummaryV2.model_validate({**summary.model_dump(), **changes})
    unconfigured = c.ConfigurationSummaryV2.model_validate(
        {**summary.model_dump(), "intraday_source_fingerprint": None}
    )
    assert unconfigured.intraday_monitor_enabled is True
    assert unconfigured.intraday_source_fingerprint is None


def test_before_and_after_are_typed_references_without_invented_revision_counters():
    start = started("config.observed_effective")
    final = finished(start)
    reference = c.VersionRef(
        kind="configuration_summary", id=INSTANCE, sha256=c.digest(final.details.summary)
    )
    assert (
        c.make_record(
            start, final.model_copy(update={"after_version": reference})
        ).finished.after_version
        == reference
    )
    with pytest.raises(ERRORS):
        c.make_record(
            start,
            final.model_copy(
                update={"after_version": reference.model_copy(update={"sha256": "f" * 64})}
            ),
        )
    with pytest.raises(ERRORS):
        started(before_version={"kind": "revision", "value": 1})


def test_original_receipt_reference_is_required_for_an_after_reference_hash():
    start, final = started(), finished()
    ref = c.VersionRef(kind="archive_manifest", id=BACKUP, sha256="c" * 64)
    c.make_record(start, final.model_copy(update={"after_version": ref}))
    with pytest.raises(ERRORS):
        c.make_record(start, final.model_copy(update={"after_version": ref, "source_refs": []}))
    with pytest.raises(ERRORS):
        c.make_record(start, final.model_copy(update={"source_refs": final.source_refs * 2}))


def test_install_receipt_cannot_masquerade_as_the_after_version_of_removal():
    start = started("backup.schedule.remove")
    final = finished(start)
    old = c.SourceRef(kind="schedule_install_receipt", id=PLAN, sha256="c" * 64, bytes=123)
    ref = c.VersionRef(kind=old.kind, id=old.id, sha256=old.sha256)
    with pytest.raises(ERRORS):
        c.make_record(start, final.model_copy(update={"source_refs": [old], "after_version": ref}))


@pytest.mark.parametrize(
    "model,field",
    [
        (c.RestoreVerification, "verified"),
        (c.RestoreDetails, "target_retained"),
        (c.RestoreDetails, "services_started"),
    ],
)
def test_constructed_model_boolean_integer_aliases_are_rejected(model, field):
    details = finished(started("backup.restore")).details
    value = details.verification if model is c.RestoreVerification else details
    forged = value.model_copy(update={field: 0 if field == "services_started" else 1})
    with pytest.raises(ERRORS):
        model.model_validate(forged)


def test_exact_canonical_UTF8_originals_no_newline_no_reformat_or_duplicate_keys():
    value = started()
    raw = c.canonical(value)
    assert type(raw) is bytes and not raw.endswith(b"\n") and len(raw) < c.MAX_FILE_BYTES
    assert c.decode(raw, c.Started) == value
    for changed in [
        raw + b"\n",
        b" " + raw,
        json.dumps(value.model_dump(mode="json"), indent=2).encode(),
        raw.replace(b'"root_id":', b'"root_id":"' + ROOT.encode() + b'","root_id":', 1),
    ]:
        with pytest.raises(c.HostJournalRejected):
            c.decode(changed, c.Started)
    with pytest.raises(c.HostJournalRejected):
        c.decode(b" " * (c.MAX_FILE_BYTES + 1), c.Started)


@pytest.mark.parametrize("value", [1.1, Decimal("1.1"), float("nan"), object(), {1: "bad"}])
def test_canonical_is_never_lossy_or_an_arbitrary_object_renderer(value):
    with pytest.raises(c.HostJournalRejected):
        c.canonical(value)


def test_recursive_input_is_a_fixed_contract_failure_not_an_exception_renderer():
    value = []
    value.append(value)
    with pytest.raises(c.HostJournalRejected) as caught:
        c.canonical(value)
    assert str(caught.value) == "HOST_JOURNAL_INVALID"


def test_nested_shallow_frozen_content_is_revalidated_on_every_read():
    start = started()
    record = c.make_record(start, finished(start))
    record.finished.source_refs[0].__dict__["sha256"] = "f" * 64
    with pytest.raises(ERRORS):
        c.Record.model_validate(record)
    value = started()
    value.context.__dict__["private_path"] = "private"
    with pytest.raises(ERRORS):
        c.make_record(value)


def records(count):
    return [c.make_record(started(occurrence=f"{index:032x}")) for index in range(1, count + 1)]


def test_complete_bounded_root_before_latest_twenty_and_no_cached_prefix_trust():
    values = records(22)
    page = c.make_page(root(), values, checked_at=NOW)
    assert page.member_count == 22 and len(page.items) == 20
    assert [item.started.occurrence_id for item in page.items] == [
        f"{i:032x}" for i in range(22, 2, -1)
    ]
    original_hash = page.member_hash
    values[0].started.context.__dict__["source_fingerprint"] = "f" * 64
    with pytest.raises(ERRORS):
        c.make_page(root(), values, checked_at=NOW)
    fresh = c.make_page(root(), records(23), checked_at=NOW)
    assert fresh.member_hash != original_hash
    assert c.decode(c.canonical(page), c.Page) == page


def test_capacity_and_foreign_or_duplicate_members_never_silently_truncate():
    one = c.make_record(started())
    with pytest.raises(c.HostJournalRejected):
        c.make_page(root(), [one] * 1001, checked_at=NOW)
    with pytest.raises(c.HostJournalRejected):
        c.make_page(root(), [one, one], checked_at=NOW)
    foreign = c.make_record(started(root_id="f" * 32))
    with pytest.raises(c.HostJournalRejected):
        c.make_page(root(), [foreign], checked_at=NOW)


def test_page_disabled_and_unknown_cannot_claim_empty_history_or_keep_facts():
    common = {
        "contract": "host-journal/v1",
        "scope": "host",
        "checked_at": NOW,
        "root_id": None,
        "member_count": None,
        "member_hash": None,
        "items": [],
        "coverage": c.COVERAGE,
        "verification": "not_read",
    }
    disabled = c.Page(state="disabled", reason_code="HOST_JOURNAL_DISABLED", **common)
    assert disabled.member_count is None
    unknown = c.Page(state="unconfirmed", reason_code="HOST_JOURNAL_UNCONFIRMED", **common)
    assert unknown.items == []
    with pytest.raises(ERRORS):
        c.Page.model_validate(disabled.model_copy(update={"member_count": 0}))
    assert c.make_page(root(), [], checked_at=NOW).member_count == 0


@pytest.mark.parametrize(
    "occurrence,status", [(None, "unconfirmed"), (None, "disabled"), (OCCURRENCE, "recorded")]
)
def test_registration_is_not_a_business_outcome(occurrence, status):
    assert c.Registration(occurrence_id=occurrence, status=status).status == status
    with pytest.raises(ERRORS):
        c.Registration(occurrence_id=None, status="recorded")
