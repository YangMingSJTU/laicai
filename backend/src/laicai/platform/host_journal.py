"""Passive host recording; business results and journal confirmation stay separate."""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from laicai.platform import host_journal_contract as contract
from laicai.platform import host_journal_files as files

ID_HEADER = "X-Laicai-Host-Journal-ID"
STATUS_HEADER = "X-Laicai-Host-Journal-Status"
_FROM_ENVIRONMENT = object()


class JournalOptions(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="LAICAI_HOST_JOURNAL_", extra="ignore", hide_input_in_errors=True
    )
    root: Path | None = Field(default=None, repr=False)


class PlacementOptions(BaseSettings):
    """Read only placement pointers, independent of auth and backup credentials."""

    model_config = SettingsConfigDict(
        env_prefix="LAICAI_", extra="ignore", hide_input_in_errors=True
    )
    static_dir: Path | None = Field(default=None, repr=False)
    backup_schedule_root: Path | None = Field(default=None, repr=False)
    backup_root: Path | None = Field(default=None, repr=False)


def configured_forbidden(settings=None, *, extra=()):
    values = (
        {}
        if settings is None
        else {
            "static_dir": getattr(settings, "static_dir", None),
            "backup_schedule_root": getattr(settings, "backup_schedule_root", None),
        }
    )
    options = PlacementOptions(**values)
    return (options.static_dir, options.backup_schedule_root, options.backup_root, *extra)


@dataclass(frozen=True, repr=False)
class Attempt:
    occurrence_id: str | None
    status: str
    root: object = field(default=None, repr=False)
    started: object = field(default=None, repr=False)
    lifecycle_state: object = field(default=None, repr=False)

    def __repr__(self):
        return "HostJournalAttempt(<redacted>)"


def now():
    return datetime.now(UTC)


def placement(path, *, forbidden_roots=()):
    """No audit files in application payloads or known backup/plan destinations."""
    if not isinstance(path, Path) or not path.is_absolute() or ".." in path.parts:
        raise contract.HostJournalRejected()
    workspace = Path(__file__).absolute().parents[4]
    if workspace.is_relative_to(path):
        raise contract.HostJournalRejected()
    if path.is_relative_to(workspace) and not path.is_relative_to(workspace / ".local"):
        raise contract.HostJournalRejected()
    for other in forbidden_roots:
        if other is None:
            continue
        if not isinstance(other, Path) or not other.is_absolute() or ".." in other.parts:
            raise contract.HostJournalRejected()
        if path.is_relative_to(other) or other.is_relative_to(path):
            raise contract.HostJournalRejected()
    return path


def _cleanup(error, state):
    try:
        if getattr(error, "cleanup_confirmed", True) is not True and state is not None:
            state.host_journal_cleanup_confirmed = False
    except BaseException:
        # A secondary diagnostic cannot replace the original business result.
        pass


def begin(action, *, root_path, actor, context, forbidden_roots=(), lifecycle_state=None):
    if root_path is None:
        return Attempt(None, "disabled", lifecycle_state=lifecycle_state)
    occurrence = uuid4().hex
    try:
        path = placement(root_path, forbidden_roots=forbidden_roots)
        root = files.open_root(path, create=False, now=now())
        context = context() if callable(context) else context
        started = contract.Started(
            contract="host-journal-started/v1",
            root_id=root.descriptor.root_id,
            occurrence_id=occurrence,
            action=action,
            actor=actor,
            object={"kind": "operation_attempt", "id": occurrence},
            before_version=None,
            context=context,
            occurred_at=now(),
            recorded_at=now(),
        )
        admitted = files.append_started(root, started)
        contract.require(contract.canonical(admitted) == contract.canonical(started))
        return Attempt(occurrence, "started", root, started, lifecycle_state)
    except BaseException as error:
        _cleanup(error, lifecycle_state)
        if not isinstance(error, Exception):
            raise
        return Attempt(occurrence, "unconfirmed", lifecycle_state=lifecycle_state)


def registration(attempt):
    return contract.Registration(
        occurrence_id=attempt.occurrence_id,
        status="disabled" if attempt.status == "disabled" else "unconfirmed",
    )


def finish(attempt, **observed):
    """An auxiliary error after a known result never replaces that business result."""
    fallback = registration(attempt)
    if attempt.status != "started":
        return fallback
    try:
        finished = contract.Finished(
            contract="host-journal-finished/v1",
            root_id=attempt.started.root_id,
            occurrence_id=attempt.occurrence_id,
            started_sha256=contract.digest(attempt.started),
            occurred_at=now(),
            recorded_at=now(),
            **observed,
        )
        expected = contract.make_record(attempt.started, finished)
        actual = contract.Record.model_validate(files.append_finished(attempt.root, finished))
        contract.require(contract.canonical(actual) == contract.canonical(expected))
        return contract.Registration(occurrence_id=attempt.occurrence_id, status="recorded")
    except BaseException as error:
        _cleanup(error, attempt.lifecycle_state)
        return fallback


def finish_unknown(attempt):
    return finish(
        attempt,
        object=None,
        after_version=None,
        outcome="unconfirmed",
        reason="SOURCE_OUTCOME_UNCONFIRMED",
        source_refs=[],
        details=None,
    )


def headers(value):
    try:
        value = contract.Registration.model_validate(value)
    except Exception:
        value = contract.Registration(occurrence_id=None, status="unconfirmed")
    return {STATUS_HEADER: value.status} | (
        {ID_HEADER: value.occurrence_id} if value.occurrence_id is not None else {}
    )


def cli_context():
    from laicai.platform.health import SCHEMA_REVISION
    from laicai.platform.runtime_identity import source_fingerprint

    try:
        fingerprint = source_fingerprint()
    except Exception:
        fingerprint = None
    return {
        "api_instance_id": None,
        "schema_revision": SCHEMA_REVISION,
        "source_fingerprint": fingerprint,
        "access_policy_fingerprint": None,
    }


def begin_cli(action, *, forbidden_roots=(), root_path=_FROM_ENVIRONMENT):
    # A scheduled command freezes its own configuration. Explicit None must not
    # read the caller's environment, inspect files or derive a runtime context.
    if root_path is None:
        return Attempt(None, "disabled")
    if root_path is _FROM_ENVIRONMENT:
        try:
            root_path = JournalOptions().root
        except Exception:
            return Attempt(uuid4().hex, "unconfirmed")
        if root_path is None:
            return Attempt(None, "disabled")
    try:
        return begin(
            action,
            root_path=root_path,
            actor={"kind": "local_program", "channel": "cli"},
            context=cli_context,
            forbidden_roots=configured_forbidden(extra=forbidden_roots),
        )
    except Exception:
        return Attempt(uuid4().hex, "unconfirmed")


def api_context(state):
    identity = getattr(state, "local_runtime_identity", None)
    if identity is None:
        return {key: None for key in contract.Context.model_fields}
    return {
        "api_instance_id": identity.api_instance_id,
        "schema_revision": identity.schema_revision,
        "source_fingerprint": identity.source_fingerprint,
        "access_policy_fingerprint": identity.access_policy_fingerprint,
    }


def begin_http(request, action):
    from laicai.platform.access_control import Session as AccessSession

    state = request.app.state
    if getattr(state, "restore_preview_descriptor", None) is not None:
        return Attempt(None, "disabled", lifecycle_state=state)
    settings = getattr(state, "settings", None)
    root_path = getattr(settings, "host_journal_root", None)
    if root_path is None:
        return Attempt(None, "disabled", lifecycle_state=state)
    session = request.scope.get("laicai.access_session")
    authenticated = (
        getattr(getattr(state, "access_runtime", None), "enabled", False) is True
        and type(session) is tuple
        and len(session) == 3
        and isinstance(session[1], AccessSession)
    )
    try:
        return begin(
            action,
            root_path=root_path,
            actor={
                "kind": "authenticated_single_user" if authenticated else "unauthenticated_request",
                "channel": "http",
            },
            context=lambda: api_context(state),
            forbidden_roots=configured_forbidden(settings),
            lifecycle_state=state,
        )
    except Exception as error:
        _cleanup(error, state)
        return Attempt(uuid4().hex, "unconfirmed", lifecycle_state=state)


def read_page(root_path, *, checked_at, forbidden_roots=()):
    if root_path is None:
        return contract.Page(
            contract="host-journal/v1",
            state="disabled",
            scope="host",
            checked_at=checked_at,
            root_id=None,
            member_count=None,
            member_hash=None,
            items=[],
            reason_code="HOST_JOURNAL_DISABLED",
            verification="not_read",
            coverage=contract.COVERAGE,
        )
    root = files.open_root(
        placement(root_path, forbidden_roots=forbidden_roots), create=False, now=checked_at
    )
    records = files.read_all(root)
    return contract.make_page(root.descriptor, records, checked_at=checked_at)


def observe_effective_configuration(state, settings):
    if getattr(state, "restore_preview_descriptor", None) is not None:
        return contract.Registration(occurrence_id=None, status="disabled")
    if settings.host_journal_root is None:
        return contract.Registration(occurrence_id=None, status="disabled")
    try:
        attempt = begin(
            "config.observed_effective",
            root_path=settings.host_journal_root,
            actor={"kind": "local_program", "channel": "startup"},
            context=lambda: api_context(state),
            forbidden_roots=configured_forbidden(settings),
            lifecycle_state=state,
        )
    except Exception as error:
        _cleanup(error, state)
        return contract.Registration(occurrence_id=None, status="unconfirmed")
    if attempt.status != "started":
        return registration(attempt)
    try:
        instance = attempt.started.context.api_instance_id
        if instance is None:
            return finish_unknown(attempt)
        from laicai.platform.access_control import intraday_configuration_summary

        summary = contract.ConfigurationSummaryV2(
            **{
                name: getattr(settings, name)
                for name in contract.ConfigurationSummary.model_fields
                if name
                not in {
                    "database_configured",
                    "static_serving_configured",
                    "backup_schedule_configured",
                }
            },
            database_configured=settings.database_url is not None,
            static_serving_configured=settings.static_dir is not None,
            backup_schedule_configured=settings.backup_schedule_root is not None,
            **intraday_configuration_summary(settings),
        )
        return finish(
            attempt,
            object={"kind": "api_instance", "id": instance},
            after_version={
                "kind": "configuration_summary",
                "id": instance,
                "sha256": contract.digest(summary),
            },
            outcome="observed_effective",
            reason="SOURCE_RESULT_OBSERVED",
            source_refs=[],
            details={"kind": "configuration_effective_v2", "summary": summary},
        )
    except BaseException as error:
        _cleanup(error, state)
        return registration(attempt)


def finish_from(attempt, builder, *args, **kwargs):
    if attempt.status != "started":
        return registration(attempt)
    try:
        return finish(attempt, **builder(*args, **kwargs))
    except BaseException as error:
        _cleanup(error, attempt.lifecycle_state)
        return registration(attempt)


def cli_notice(value):
    """A separate, static stderr protocol; never alter the original stdout/result."""
    import json
    import sys

    try:
        value = contract.Registration.model_validate(value)
        if value.status == "disabled":
            return
        print(
            json.dumps(
                {"contract": "host-journal-registration/v1", **value.model_dump(mode="json")},
                sort_keys=True,
                allow_nan=False,
            ),
            file=sys.stderr,
        )
    except BaseException:
        pass
