"""Explicit origin guards with pure requests/fake sessions, never HTTP or SQL IO."""

import asyncio
import builtins
from contextlib import nullcontext
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from laicai.market import watchlist_routes as origin
from laicai.platform import security_audit_capture as capture
from laicai.platform import security_audit_store as store
from laicai.platform.security_audit_contract import Event, Record, record_id

NOW = datetime(2026, 10, 24, 3, 4, 5, 123456, tzinfo=UTC)
OCCURRENCE = "a" * 32
ID_HEADER = "X-Laicai-Security-Audit-ID"
STATUS_HEADER = "X-Laicai-Security-Audit-Status"
PRIVATE = "PRIVATE_body_IP_password_header_DSN"
ENGINE = object()


@pytest.fixture(autouse=True)
def exact_sentinel_pool_boundary(monkeypatch):
    """These unit Session doubles isolate exits; actual engines keep the real witness."""
    original = store.pool_read_guard

    def owned(engine):
        return nullcontext() if engine is ENGINE else original(engine)

    monkeypatch.setattr(store, "pool_read_guard", owned)


def request(*, host="127.0.0.1:8000", headers=None, engine=ENGINE):
    values = {
        "host": host,
        "authorization": PRIVATE,
        "x-request-id": "b" * 32,
        "x-laicai-security-audit-id": "c" * 32,
        "x-forwarded-for": PRIVATE,
        **(headers or {}),
    }

    async def receive():
        raise AssertionError("The guard/audit must not read a request body")

    return Request(
        {
            "type": "http",
            "method": "POST",
            "scheme": "http",
            "server": ("127.0.0.1", 8000),
            "client": (PRIVATE, 12345),
            "path": "/api/v1/watchlist/" + PRIVATE,
            "raw_path": ("/api/v1/watchlist/" + PRIVATE).encode(),
            "root_path": "",
            "query_string": ("token=" + PRIVATE).encode(),
            "headers": [(key.encode(), value.encode()) for key, value in values.items()],
            "app": SimpleNamespace(state=SimpleNamespace(engine=engine)),
        },
        receive=receive,
    )


def event(**changes):
    return Event.model_validate(
        {
            "contract": "platform-security-audit-event/v1",
            "occurrence_id": OCCURRENCE,
            "actor": "unidentified_request",
            "action": "write_rejected",
            "object_kind": "local_write_boundary",
            "object_id": None,
            "before_version": None,
            "after_version": None,
            "reason": "WRITE_ORIGIN_REJECTED",
            "occurred_at": NOW,
            **changes,
        }
    )


def record(value, *, ordinal=1, previous_id=None):
    return Record(
        contract="platform-security-audit-record/v1",
        id=record_id(ordinal, previous_id, value, NOW),
        ordinal=ordinal,
        previous_id=previous_id,
        event=value,
        recorded_at=NOW,
    )


@pytest.fixture(autouse=True)
def deterministic_app_observation(monkeypatch):
    class Clock:
        @staticmethod
        def now(zone):
            assert zone is UTC
            return NOW

    monkeypatch.setattr(capture, "datetime", Clock)
    monkeypatch.setattr(capture, "uuid4", lambda: SimpleNamespace(hex=OCCURRENCE))


@pytest.mark.parametrize(
    "host,headers,reason,message",
    [
        (
            "external.invalid",
            {"origin": "http://external.invalid"},
            "WRITE_HOST_REJECTED",
            "仅本机来源可以修改本地自选。",
        ),
        (
            "127.0.0.1:8000",
            {"sec-fetch-site": "cross-site"},
            "CROSS_SITE_WRITE_REJECTED",
            "该来源不允许修改本地自选。",
        ),
        (
            "127.0.0.1:8000",
            {"origin": "https://external.invalid"},
            "WRITE_ORIGIN_REJECTED",
            "该来源不允许修改本地自选。",
        ),
    ],
)
def test_exact_three_guard_branches_preserve_original_rejection_and_record_closed_event(
    monkeypatch, host, headers, reason, message
):
    persist = Mock(side_effect=lambda engine, value, **_: record(value))
    monkeypatch.setattr(capture, "persist_event", persist)
    with pytest.raises(HTTPException) as raised:
        origin.verify_write_origin(request(host=host, headers=headers))
    response = raised.value
    assert response.status_code == 403
    assert response.detail == {"code": "ORIGIN_NOT_ALLOWED", "message": message}
    assert response.headers == {
        "Cache-Control": "no-store",
        ID_HEADER: OCCURRENCE,
        STATUS_HEADER: "recorded",
    }
    persist.assert_called_once()
    engine, value = persist.call_args.args
    assert engine is ENGINE and value.reason == reason
    assert value.actor == "unidentified_request"
    assert value.object_id is value.before_version is value.after_version is None
    assert value.occurrence_id == OCCURRENCE and value.occurred_at == NOW
    assert persist.call_args.kwargs == {"recorded_at": NOW}
    assert PRIVATE not in value.model_dump_json()
    assert "b" * 32 not in value.model_dump_json()
    assert "c" * 32 not in value.model_dump_json()


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"origin": "http://127.0.0.1:8000"},
        {"origin": "http://localhost:5173"},
        {"origin": "http://127.0.0.1:5173"},
        {"sec-fetch-site": "same-site"},
    ],
)
def test_legal_origin_never_emits_audit_even_if_a_later_error_is_403_or_422(monkeypatch, headers):
    audit = Mock(side_effect=AssertionError("Ordinary errors are not guard observations"))
    monkeypatch.setattr(capture, "audit_write_rejection", audit)
    assert origin.verify_write_origin(request(headers=headers)) is None
    for status in (403, 422):
        ordinary = origin.fail("ORDINARY_BUSINESS_ERROR", "unchanged", status)
        assert ordinary.status_code == status
    audit.assert_not_called()


@pytest.mark.parametrize(
    "reason", ["WRITE_HOST_REJECTED", "CROSS_SITE_WRITE_REJECTED", "WRITE_ORIGIN_REJECTED"]
)
def test_engine_none_remains_unconfirmed_and_does_not_call_persistence(monkeypatch, reason):
    persist = Mock(side_effect=AssertionError("No database is configured"))
    monkeypatch.setattr(capture, "persist_event", persist)
    headers = capture.audit_write_rejection(request(engine=None), reason)
    assert headers == {
        "Cache-Control": "no-store",
        ID_HEADER: OCCURRENCE,
        STATUS_HEADER: "unconfirmed",
    }
    persist.assert_not_called()


@pytest.mark.parametrize(
    "error", [RuntimeError(PRIVATE), ValueError(PRIVATE), ImportError(PRIVATE)]
)
def test_capture_failures_do_not_replace_the_original_guard_or_expose_private_text(
    monkeypatch, error
):
    monkeypatch.setattr(capture, "persist_event", Mock(side_effect=error))
    with pytest.raises(HTTPException) as raised:
        origin.verify_write_origin(request(headers={"origin": "null"}))
    assert raised.value.status_code == 403
    assert raised.value.detail == {
        "code": "ORIGIN_NOT_ALLOWED",
        "message": "该来源不允许修改本地自选。",
    }
    assert raised.value.headers[STATUS_HEADER] == "unconfirmed"
    assert PRIVATE not in str(raised.value.detail) + str(raised.value.headers)


@pytest.mark.parametrize("error", [asyncio.CancelledError(), KeyboardInterrupt()])
def test_capture_and_guard_do_not_swallow_cancellation_or_keyboard_interrupt(monkeypatch, error):
    monkeypatch.setattr(capture, "persist_event", Mock(side_effect=error))
    with pytest.raises(type(error)) as raised:
        origin.verify_write_origin(request(headers={"origin": "null"}))
    assert raised.value is error


@pytest.mark.parametrize(
    "origin_value",
    [
        "null",
        "http://localhost:12345",
        "http://localhost:bad",
        "http://user@localhost:5173",
        "http://localhost:5173/path",
        "http://localhost:5173?token=" + PRIVATE,
    ],
)
def test_malformed_or_non_allowlisted_origins_have_only_the_explicit_origin_reason(
    monkeypatch, origin_value
):
    persist = Mock(side_effect=lambda _, value, **kw: record(value))
    monkeypatch.setattr(capture, "persist_event", persist)
    with pytest.raises(HTTPException) as raised:
        origin.verify_write_origin(request(headers={"origin": origin_value}))
    assert raised.value.status_code == 403
    assert persist.call_args.args[1].reason == "WRITE_ORIGIN_REJECTED"
    assert PRIVATE not in persist.call_args.args[1].model_dump_json()


@pytest.mark.parametrize("as_json_dict", [False, True])
def test_capture_readmits_a_returned_record_and_matches_the_original_event(
    monkeypatch, as_json_dict
):
    def persist(_, value, **kw):
        result = record(value)
        return result.model_dump(mode="json") if as_json_dict else result

    monkeypatch.setattr(capture, "persist_event", persist)
    result = capture.audit_write_rejection(request(), "WRITE_ORIGIN_REJECTED")
    assert result[STATUS_HEADER] == "recorded"


@pytest.mark.parametrize(
    "forgery",
    [
        "id",
        "ordinal",
        "extra",
        "nested-extra",
        "nested-invalid",
        "other-event",
        "other-occurrence",
        "wrong-contract",
        "none",
        "untyped",
    ],
)
def test_invalid_or_unbound_persistence_results_cannot_claim_recorded(monkeypatch, forgery):
    def persist(_, value, **kw):
        result = record(value)
        if forgery == "id":
            return result.model_copy(update={"id": "f" * 64})
        if forgery == "ordinal":
            return result.model_copy(update={"ordinal": True})
        if forgery == "extra":
            return result.model_copy(update={"body": PRIVATE})
        if forgery == "nested-extra":
            return result.model_copy(
                update={"event": value.model_copy(update={"headers": PRIVATE})}
            )
        if forgery == "nested-invalid":
            return result.model_copy(
                update={"event": value.model_copy(update={"object_id": PRIVATE})}
            )
        if forgery == "other-event":
            return record(event(reason="WRITE_HOST_REJECTED"))
        if forgery == "other-occurrence":
            return record(event(occurrence_id="d" * 32))
        if forgery == "wrong-contract":
            return result.model_copy(update={"contract": "other/v1"})
        return None if forgery == "none" else SimpleNamespace(event=value)

    monkeypatch.setattr(capture, "persist_event", persist)
    result = capture.audit_write_rejection(request(), "WRITE_ORIGIN_REJECTED")
    assert result[STATUS_HEADER] == "unconfirmed"
    assert PRIVATE not in str(result)


def test_unknown_reasons_cannot_turn_generic_http_errors_into_audit_facts(monkeypatch):
    persist = Mock(side_effect=AssertionError("Only three explicit guard reasons exist"))
    monkeypatch.setattr(capture, "persist_event", persist)
    result = capture.audit_write_rejection(request(), "REQUEST_VALIDATION_FAILED")
    assert result[STATUS_HEADER] == "unconfirmed"
    persist.assert_not_called()


def test_occurrence_ids_are_fresh_server_values_not_any_client_identifier(monkeypatch):
    identifiers = iter(("d" * 32, "e" * 32))
    monkeypatch.setattr(capture, "uuid4", lambda: SimpleNamespace(hex=next(identifiers)))
    first = capture.audit_write_rejection(request(engine=None), "WRITE_HOST_REJECTED")
    second = capture.audit_write_rejection(request(engine=None), "WRITE_HOST_REJECTED")
    assert (first[ID_HEADER], second[ID_HEADER]) == ("d" * 32, "e" * 32)


@pytest.mark.parametrize("error", [ImportError(PRIVATE), RuntimeError(PRIVATE)])
def test_audit_module_import_failure_preserves_original_403_and_static_unconfirmed(
    monkeypatch, error
):
    original_import = builtins.__import__

    def importing(name, *args, **kw):
        if name == "laicai.platform.security_audit_capture":
            raise error
        return original_import(name, *args, **kw)

    monkeypatch.setattr(builtins, "__import__", importing)
    with pytest.raises(HTTPException) as raised:
        origin.verify_write_origin(request(headers={"origin": "null"}))
    assert raised.value.status_code == 403
    assert raised.value.detail == {
        "code": "ORIGIN_NOT_ALLOWED",
        "message": "该来源不允许修改本地自选。",
    }
    assert raised.value.headers["Cache-Control"] == "no-store"
    assert raised.value.headers[STATUS_HEADER] == "unconfirmed"
    assert PRIVATE not in str(raised.value.detail) + str(raised.value.headers)


@pytest.mark.parametrize("error", [asyncio.CancelledError(), KeyboardInterrupt()])
def test_module_import_cancellation_is_not_converted_to_a_successful_rejection(monkeypatch, error):
    original_import = builtins.__import__

    def importing(name, *args, **kw):
        if name == "laicai.platform.security_audit_capture":
            raise error
        return original_import(name, *args, **kw)

    monkeypatch.setattr(builtins, "__import__", importing)
    with pytest.raises(type(error)) as raised:
        origin.verify_write_origin(request(headers={"origin": "null"}))
    assert raised.value is error


class SessionFactory:
    def __init__(self, *, commit_error=None, close_error=None):
        self.trace = []
        self.commit_error, self.close_error = commit_error, close_error

    def __call__(self, engine, *, autoflush):
        assert engine is ENGINE and autoflush is False
        return self

    def __enter__(self):
        self.trace.append("session_enter")
        return self

    def __exit__(self, *exc):
        self.trace.append("session_exit")
        if self.close_error is not None:
            raise self.close_error

    def begin(self):
        factory = self

        class Transaction:
            def __enter__(self):
                factory.trace.append("transaction_enter")

            def __exit__(self, *exc):
                factory.trace.append("transaction_exit")
                if factory.commit_error is not None:
                    raise factory.commit_error

        return Transaction()

    def execute(self, statement):
        self.trace.append(str(statement))


def test_recorded_is_returned_only_after_commit_and_session_exit(monkeypatch):
    session = SessionFactory()
    monkeypatch.setattr(store, "Session", session)
    monkeypatch.setattr(capture, "persist_event", store.persist_event)

    def append(owned, value, **_):
        assert owned is session
        assert session.trace[-2:] == [
            "SET LOCAL statement_timeout = '1500ms'",
            "SET LOCAL lock_timeout = '250ms'",
        ]
        session.trace.append("append")
        return record(value)

    monkeypatch.setattr(store, "append_event", append)
    result = capture.audit_write_rejection(request(), "WRITE_ORIGIN_REJECTED")
    assert result[STATUS_HEADER] == "recorded"
    assert session.trace[-3:] == ["append", "transaction_exit", "session_exit"]


@pytest.mark.parametrize("phase", ["commit", "session_close"])
def test_uncertain_commit_or_session_close_never_claims_recorded(monkeypatch, phase):
    error = RuntimeError(PRIVATE)
    session = SessionFactory(
        commit_error=error if phase == "commit" else None,
        close_error=error if phase == "session_close" else None,
    )
    monkeypatch.setattr(store, "Session", session)
    monkeypatch.setattr(store, "append_event", lambda _, value, **kw: record(value))
    monkeypatch.setattr(capture, "persist_event", store.persist_event)
    result = capture.audit_write_rejection(request(), "WRITE_ORIGIN_REJECTED")
    assert result[STATUS_HEADER] == "unconfirmed"
    assert session.trace[-2:] == ["transaction_exit", "session_exit"]


def test_wrong_actual_database_target_is_unconfirmed_before_any_audit_insert(monkeypatch):
    class WrongTargetSession(SessionFactory):
        no_autoflush = nullcontext()

        def get_bind(self):
            return SimpleNamespace(
                engine=SimpleNamespace(url=SimpleNamespace(database="test_expected"))
            )

        def execute(self, statement):
            self.trace.append(str(statement))
            if "SELECT current_database()" in str(statement):
                return SimpleNamespace(
                    one=lambda: ("test_WRONG", PRIVATE, 1, "127.0.0.1", 5432, store.SCHEMA_REVISION)
                )

        def scalar(self, *_):
            raise AssertionError("Database target rejection precedes any row selection/write")

    session = WrongTargetSession()
    monkeypatch.setattr(store, "Session", session)
    monkeypatch.setattr(capture, "persist_event", store.persist_event)
    result = capture.audit_write_rejection(request(), "WRITE_ORIGIN_REJECTED")
    assert result[STATUS_HEADER] == "unconfirmed"
    assert any("SELECT current_database()" in sql for sql in session.trace)
    assert not any("pg_advisory" in sql for sql in session.trace)
    assert PRIVATE not in str(result)


@pytest.mark.parametrize("error", [asyncio.CancelledError(), KeyboardInterrupt()])
@pytest.mark.parametrize("cleanup", ["transaction", "session"])
def test_secondary_cleanup_does_not_replace_original_cancellation(monkeypatch, error, cleanup):
    session = SessionFactory(
        commit_error=RuntimeError(PRIVATE) if cleanup == "transaction" else None,
        close_error=RuntimeError(PRIVATE) if cleanup == "session" else None,
    )
    monkeypatch.setattr(store, "Session", session)
    monkeypatch.setattr(store, "append_event", Mock(side_effect=error))
    with pytest.raises(type(error)) as raised:
        store.persist_event(ENGINE, event(), recorded_at=NOW)
    assert raised.value is error


@pytest.mark.parametrize("error", [asyncio.CancelledError(), KeyboardInterrupt()])
def test_cancellation_during_commit_survives_secondary_session_close(monkeypatch, error):
    session = SessionFactory(commit_error=error, close_error=RuntimeError(PRIVATE))
    monkeypatch.setattr(store, "Session", session)
    monkeypatch.setattr(store, "append_event", lambda _, value, **kw: record(value))
    with pytest.raises(type(error)) as raised:
        store.persist_event(ENGINE, event(), recorded_at=NOW)
    assert raised.value is error
