"""Authentication results and audit registration have independent success boundaries."""

from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from pydantic import SecretStr
from test_sensitive_access_contract import INSTANCE, NOW, record

from laicai.platform import sensitive_access_capture as capture
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.runtime_identity import RuntimeIdentity, database_target_fingerprint


@pytest.fixture
def context():
    settings = Settings(
        database_url=SecretStr(
            "postgresql+psycopg://laicai:synthetic@127.0.0.1:15432/laicai_test_closed"
        ),
        auth_enabled=False,
        restore_preview_descriptor=None,
    )
    engine = create_database_engine(settings)
    identity = RuntimeIdentity(
        schema_revision="0051_intraday_monitor",
        source_fingerprint="a" * 64,
        database_target_fingerprint=database_target_fingerprint(settings),
        access_policy_fingerprint="b" * 64,
        api_instance_id=INSTANCE,
        started_at=NOW,
    )
    state = SimpleNamespace(access_audit_cleanup_confirmed=True)
    try:
        yield capture.CaptureContext(False, engine, identity, state)
    finally:
        engine.dispose()


def decision(context):
    return capture.observe(
        context,
        action="access.login",
        outcome="session_created",
        reason="ACCESS_SESSION_CREATED",
        occurred_at=NOW,
    )


def test_actual_decision_is_released_as_recorded_only_after_owned_disposal(monkeypatch, context):
    phases, events = [], []

    @contextmanager
    def owned(url, *, on_cleanup):
        assert url == context.engine.url
        phases.append("entered")
        yield "closed-writer-engine"
        on_cleanup(True)
        phases.append("disposed")

    def persist(engine, event):
        assert engine == "closed-writer-engine" and phases == ["entered"]
        events.append(event)
        return record(value=event)

    monkeypatch.setattr(capture, "owned_audit_engine", owned)
    monkeypatch.setattr(capture, "persist_event", persist)
    received = decision(context)
    assert phases == ["entered", "disposed"] and received.status == "recorded"
    assert events[0].occurrence_id == received.occurrence_id
    assert events[0].actor.kind == "authenticated_single_user"
    assert events[0].object.id == INSTANCE
    assert set(events[0].context.model_dump()) == {
        "schema_revision",
        "source_fingerprint",
        "access_policy_fingerprint",
    }


@pytest.mark.parametrize("failure", ["commit", "dispose"])
def test_registration_unknown_does_not_claim_rollback_or_lose_original_id(
    monkeypatch, context, failure
):
    events = []

    @contextmanager
    def owned(url, *, on_cleanup):
        yield object()
        on_cleanup(failure != "dispose")
        if failure == "dispose":
            raise RuntimeError("PRIVATE_DISPOSAL_FAILURE")

    def persist(engine, event):
        events.append(event)
        if failure == "commit":
            raise RuntimeError("PRIVATE_COMMIT_DELIVERY_UNKNOWN")
        return record(value=event)

    monkeypatch.setattr(capture, "owned_audit_engine", owned)
    monkeypatch.setattr(capture, "persist_event", persist)
    result = decision(context)
    assert result.status == "unconfirmed" and result.occurrence_id == events[0].occurrence_id
    if failure == "dispose":
        assert context.lifecycle_state.access_audit_cleanup_confirmed is False
    assert "PRIVATE" not in repr(result)


def test_readonly_preview_skips_before_even_accessing_its_engine(monkeypatch):
    class ReadOnlyState:
        restore_preview_descriptor = object()

        @property
        def engine(self):
            pytest.fail("restore engine was accessed")

    monkeypatch.setattr(capture, "owned_audit_engine", lambda *a, **k: pytest.fail("connection"))
    context = capture.context_from_scope({"app": SimpleNamespace(state=ReadOnlyState())})
    assert decision(context).status == "read_only"


def test_missing_database_or_identity_stays_unconfirmed_without_io(monkeypatch):
    monkeypatch.setattr(capture, "owned_audit_engine", lambda *a, **k: pytest.fail("connection"))
    result = decision(capture.CaptureContext(False, None, None))
    assert result.status == "unconfirmed" and len(result.occurrence_id) == 32


def test_unexpected_registration_implementation_error_is_passive(monkeypatch):
    def broken(*args, **kwargs):
        raise ValueError("PRIVATE_IMPLEMENTATION_DETAIL")

    monkeypatch.setattr(capture, "capture", broken)
    result = decision(capture.CaptureContext(False, None, None))
    assert result == capture.Registration(None, "unconfirmed")
    assert result.headers() == {capture.STATUS_HEADER: "unconfirmed"}
