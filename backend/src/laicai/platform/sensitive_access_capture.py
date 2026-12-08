"""Observe server access decisions, independently of authentication and transport delivery."""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from uuid import uuid4

from pydantic import SecretStr
from sqlalchemy.engine import Engine

from laicai.platform.bounded_audit_database import owned_audit_engine
from laicai.platform.config import Settings
from laicai.platform.runtime_identity import RuntimeIdentity, database_target_fingerprint
from laicai.platform.sensitive_access_contract import Event, Record
from laicai.platform.sensitive_access_store import persist_event

ID_HEADER = "X-Laicai-Access-Audit-ID"
STATUS_HEADER = "X-Laicai-Access-Audit-Status"


@dataclass(frozen=True)
class Registration:
    occurrence_id: str | None
    status: str

    def headers(self):
        return {STATUS_HEADER: self.status} | (
            {ID_HEADER: self.occurrence_id} if self.occurrence_id is not None else {}
        )


@dataclass(frozen=True, repr=False)
class CaptureContext:
    read_only: bool
    engine: object = field(repr=False)
    identity: object = field(repr=False)
    lifecycle_state: object = field(default=None, repr=False)

    def __repr__(self):
        return "CaptureContext(<redacted>)"


def context_from_scope(scope):
    try:
        state = getattr(scope.get("app"), "state", None)
        # A restored target stays strictly read-only even for permitted auth POSTs.
        # Do not obtain or clone its engine and do not rely on INSERT rejection.
        if getattr(state, "restore_preview_descriptor", None) is not None:
            return CaptureContext(True, None, None, state)
        return CaptureContext(
            False,
            getattr(state, "engine", None),
            getattr(state, "local_runtime_identity", None),
            state,
        )
    except Exception:
        return CaptureContext(False, None, None)


def observe(context, **decision):
    """A registration implementation failure never undoes a known auth decision."""
    try:
        receipt = capture(context, **decision)
        if type(receipt) is Registration and receipt.status in {
            "recorded",
            "unconfirmed",
            "read_only",
        }:
            if receipt.occurrence_id is None:
                if receipt.status != "recorded":
                    return receipt
            elif (
                type(receipt.occurrence_id) is str
                and len(receipt.occurrence_id) == 32
                and all(character in "0123456789abcdef" for character in receipt.occurrence_id)
            ):
                return receipt
    except Exception:
        pass
    return Registration(None, "unconfirmed")


def capture(context, *, action, outcome, reason, occurred_at=None):
    occurrence = uuid4().hex
    unconfirmed = Registration(occurrence, "unconfirmed")
    if context.read_only:
        return Registration(occurrence, "read_only")
    try:
        if not isinstance(context.engine, Engine) or context.identity is None:
            return unconfirmed
        identity = RuntimeIdentity.model_validate(context.identity)
        settings = Settings(
            database_url=SecretStr(context.engine.url.render_as_string(hide_password=False)),
            auth_enabled=False,
            restore_preview_descriptor=None,
        )
        if database_target_fingerprint(settings) != identity.database_target_fingerprint:
            return unconfirmed
        event = Event.model_validate(
            {
                "contract": "sensitive-access-event/v1",
                "occurrence_id": occurrence,
                "source_kind": "server_access_decision",
                "actor": {
                    "kind": "authenticated_single_user"
                    if outcome in {"session_created", "logout_processed"}
                    else "unauthenticated_request",
                    "channel": "http",
                },
                "action": action,
                "object": {"kind": "api_instance", "id": identity.api_instance_id},
                "before_version": None,
                "after_version": None,
                "outcome": outcome,
                "reason": reason,
                "occurred_at": occurred_at or datetime.now(UTC),
                "context": {
                    "schema_revision": identity.schema_revision,
                    "source_fingerprint": identity.source_fingerprint,
                    "access_policy_fingerprint": identity.access_policy_fingerprint,
                },
            }
        )

        def cleanup(confirmed):
            if confirmed is not True and context.lifecycle_state is not None:
                context.lifecycle_state.access_audit_cleanup_confirmed = False

        with owned_audit_engine(context.engine.url, on_cleanup=cleanup) as engine:
            record = Record.model_validate(persist_event(engine, event))
            if record.event != event:
                return unconfirmed
        # Includes the original commit, return/reset and private engine disposal.
        return Registration(occurrence, "recorded")
    except Exception:
        # No automatic resubmission or rollback claim after an uncertain outcome.
        return unconfirmed
