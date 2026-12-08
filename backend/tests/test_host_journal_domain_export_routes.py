"""Domain export boundaries with actual closed QueuePool lifecycle, no server.

Source actions and the journal writer are explicit doubles. The original call
helpers, transaction exits, pool witness, renderers and response bytes run.
"""

import hashlib
import logging
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, Response
from sqlalchemy import text
from starlette.datastructures import QueryParams
from test_account_exports import statement
from test_comparison_exports import payload as comparison_payload
from test_prediction_export_format import payload as payload
from test_resume_command_pool_read import closed_engine

from laicai.execution import (
    account_exports,
    account_routes,
    accounts,
    comparison_exports,
    comparison_routes,
)
from laicai.platform import host_journal as journal
from laicai.platform import host_journal_contract as contract
from laicai.platform.access_observation_runtime import AccessObservationRuntime
from laicai.research.predictions import export as prediction_exports
from laicai.research.predictions import routes as prediction_routes

DOMAINS = ("prediction", "account", "comparison")


def exercise(
    monkeypatch,
    prediction_payload,
    domain,
    *,
    format="json",
    failure=None,
    muted=None,
    primary=None,
):
    case = closed_engine(failing_phase=failure)
    state = SimpleNamespace(
        engine=case.engine,
        host_journal_cleanup_confirmed=True,
        access_observation_runtime=AccessObservationRuntime(),
    )
    request = SimpleNamespace(
        app=SimpleNamespace(state=state), query_params=QueryParams({"format": format})
    )
    module = {
        "prediction": prediction_routes,
        "account": account_routes,
        "comparison": comparison_routes,
    }[domain]
    data = {
        "prediction": prediction_payload,
        "account": account_exports.document(*statement()),
        "comparison": comparison_payload(),
    }[domain]
    renderer = {
        "prediction": prediction_exports,
        "account": account_exports,
        "comparison": comparison_exports,
    }[domain]
    expected = renderer.render(data, format)
    original_logger = case.engine.pool.logger
    disabled = logging.root.manager.disable
    if muted == "disabled":
        monkeypatch.setattr(getattr(original_logger, "logger", original_logger), "disabled", True)
    elif muted == "global":
        logging.disable(logging.CRITICAL)
    elif muted == "none":
        monkeypatch.setattr(case.engine.pool, "_should_log_debug", lambda: False)
        monkeypatch.setattr(case.engine.pool, "_should_log_info", lambda: False)

    def health(engine):
        assert engine is case.engine
        case.phase["value"] = "health"
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
            connection.commit()
            if muted == "none":
                case.engine.pool.logger = None
        case.phase["value"] = "main"
        return SimpleNamespace(status="ready")

    def source(session):
        session.execute(text("SELECT 1"))
        if primary is not None:
            raise primary
        return data

    original_call = module.call

    def call(request, response, _action, *, cleanup_state):
        assert cleanup_state is state
        return original_call(request, response, source, cleanup_state=cleanup_state)

    writes = []
    attempts = []

    def begin(request, action):
        assert action == domain + ".prepare_export"
        attempt = journal.Attempt("9" * 32, "started", lifecycle_state=state)
        attempts.append(attempt)
        return attempt

    def adapter(payload, *, body, format):
        assert payload is data and format in {"json", "csv"}
        assert body == expected.content
        assert case.engine.pool.checkedout() == 0
        assert state.host_journal_cleanup_confirmed is True
        assert not any(item[0] == "swallowed-reset-error" for item in case.observations)
        return {
            "outcome": "prepared",
            "details": {"bytes": len(body), "sha256": hashlib.sha256(body).hexdigest()},
        }

    def finish(attempt, **observed):
        assert attempts == [attempt]
        writes.append(observed)
        return contract.Registration(occurrence_id=attempt.occurrence_id, status="unconfirmed")

    monkeypatch.setattr(module, "call", call)
    monkeypatch.setattr(module, domain + "_result", adapter)
    monkeypatch.setattr(journal, "begin_http", begin)
    monkeypatch.setattr(journal, "finish", finish)
    if domain == "prediction":

        def require_engine(request):
            health(request.app.state.engine)
            return case.engine

        monkeypatch.setattr(prediction_routes, "require_engine", require_engine)
    else:
        monkeypatch.setattr(account_routes, "database_health", health)
    try:
        try:
            if domain == "prediction":
                result = module.export(data["record"]["id"], request, Response(), "context", format)
            elif domain == "account":
                result = module.export_account("account", request, Response(), 1, "fixture", format)
            else:
                result = module.export_report(
                    "account", "a" * 64, request, Response(), "fixture", format, None, None
                )
        except BaseException as error:
            result = error
        return SimpleNamespace(
            result=result,
            writes=writes,
            observed=list(case.observations),
            expected=expected,
            cleanup=state.host_journal_cleanup_confirmed,
            idle=state.access_observation_runtime.idle(),
        )
    finally:
        case.engine.pool.logger = original_logger
        logging.disable(disabled)
        case.engine.dispose()


@pytest.mark.parametrize("domain", DOMAINS)
@pytest.mark.parametrize("format", ["json", "csv"])
def test_exact_original_body_headers_after_all_cleanup(monkeypatch, payload, domain, format):
    result = exercise(monkeypatch, payload, domain, format=format)
    assert type(result.result) is Response
    assert result.result.body == result.expected.content
    assert result.result.headers["content-disposition"] == (
        f'attachment; filename="{result.expected.filename}"'
    )
    assert result.result.headers["cache-control"] == "no-store"
    assert result.result.headers["x-content-type-options"] == "nosniff"
    assert result.writes[0]["outcome"] == "prepared"
    assert len(result.writes) == 1 and result.idle and result.cleanup
    assert not any(item[0] == "isolation" for item in result.observed)
    if format == "csv":
        assert result.result.body.startswith(b"\xef\xbb\xbf")
    if domain == "account":
        assert result.result.headers["x-laicai-ledger-id"]
        assert result.result.headers["x-laicai-account-revision"] == "1"
    elif domain == "comparison":
        assert result.result.headers["x-laicai-report-id"] == "a" * 64


@pytest.mark.parametrize("domain", DOMAINS)
@pytest.mark.parametrize("failure", ["health", "main"])
@pytest.mark.parametrize("muted", ["disabled", "global", "none"])
def test_swallowed_reset_never_releases_prepared(monkeypatch, payload, domain, failure, muted):
    result = exercise(monkeypatch, payload, domain, failure=failure, muted=muted)
    assert ("swallowed-reset-error", failure) in result.observed
    assert isinstance(result.result, HTTPException) and result.result.status_code == 503
    assert result.result.detail["code"] == (
        "PREDICTION_STORAGE_UNAVAILABLE"
        if domain == "prediction"
        else "ACCOUNT_STORAGE_UNAVAILABLE"
    )
    assert result.cleanup is False and result.idle
    assert all(item["outcome"] != "prepared" for item in result.writes)


@pytest.mark.parametrize("domain", DOMAINS)
def test_primary_interruption_survives_exit_failure(monkeypatch, payload, domain):
    primary = KeyboardInterrupt()
    result = exercise(monkeypatch, payload, domain, failure="main", primary=primary)
    assert result.result is primary
    assert result.cleanup is False and result.idle
    assert all(item["outcome"] != "prepared" for item in result.writes)


@pytest.mark.parametrize("domain", DOMAINS)
def test_original_permission_rejection_survives_failed_cleanup(monkeypatch, payload, domain):
    primary = (
        prediction_routes.service.PredictionConflict("DERIVED_EXPORT_NOT_ALLOWED", 403)
        if domain == "prediction"
        else accounts.AccountConflict("ACCOUNT_SCOPE_MISMATCH", 403)
    )
    result = exercise(monkeypatch, payload, domain, failure="main", primary=primary)
    assert isinstance(result.result, HTTPException) and result.result.status_code == 403
    assert result.result.detail["code"] == primary.code
    assert result.cleanup is False and result.idle
    assert all(item["outcome"] != "prepared" for item in result.writes)


@pytest.mark.parametrize("module", [prediction_routes, account_routes, comparison_routes])
def test_rejection_classifier_is_closed_and_not_status_only(module):
    for detail in (None, "PRIVATE", {}, {"code": "PRIVATE"}, {"code": []}):
        assert module._export_rejected(HTTPException(403, detail=detail)) is False
    assert (
        module._export_rejected(HTTPException(503, detail={"code": "DERIVED_EXPORT_NOT_ALLOWED"}))
        is False
    )
    assert (
        module._export_rejected(HTTPException(409, detail={"code": "FROZEN_BINDING_MISMATCH"}))
        is False
    )


@pytest.mark.parametrize(
    "module,status,code",
    [
        (prediction_routes, 403, "DERIVED_EXPORT_NOT_ALLOWED"),
        (account_routes, 409, "REVISION_CONFLICT"),
        (comparison_routes, 422, "COMPARISON_RANGE_ENDPOINT_INVALID"),
        (comparison_routes, 409, "BENCHMARK_NOT_CONFIGURED"),
    ],
)
def test_rejection_classifier_uses_exact_original_domain_pair(module, status, code):
    assert module._export_rejected(HTTPException(status, detail={"code": code})) is True
    assert module._export_rejected(HTTPException(503, detail={"code": code})) is False


def test_comparison_does_not_claim_an_account_only_permission_gate():
    assert (
        comparison_routes._export_rejected(
            HTTPException(403, detail={"code": "DERIVED_EXPORT_NOT_ALLOWED"})
        )
        is False
    )


@pytest.mark.parametrize("domain", DOMAINS)
def test_original_source_arguments_and_exact_prepared_bytes_reach_adapter(
    monkeypatch, payload, domain
):
    """Closed read seam checks wiring; real transaction/pool cases are above."""
    from laicai.platform import host_journal_export as boundary

    module = {
        "prediction": prediction_routes,
        "account": account_routes,
        "comparison": comparison_routes,
    }[domain]
    data = {
        "prediction": payload,
        "account": account_exports.document(*statement()),
        "comparison": comparison_payload(),
    }[domain]
    renderer = {
        "prediction": prediction_exports,
        "account": account_exports,
        "comparison": comparison_exports,
    }[domain]
    expected = renderer.render(data, "csv")
    sentinel = object()
    state = SimpleNamespace(engine=sentinel)
    request = SimpleNamespace(
        app=SimpleNamespace(state=state), query_params=QueryParams({"format": "csv"})
    )
    order = []
    session = SimpleNamespace()

    @contextmanager
    def owned_guard(engine, actual_state):
        assert engine is sentinel and actual_state is state
        order.append("guard-enter")
        yield
        order.append("guard-exit")

    def call(request, response, action, *, cleanup_state):
        assert cleanup_state is state
        order.append("call")
        return action(session)

    original_render = renderer.render

    def render(value, format):
        assert order[-1] == "guard-exit"
        order.append("render")
        return original_render(value, format)

    def adapter(value, *, body, format):
        assert value == data and format == "csv" and body == expected.content
        order.append("adapter")

    def observe(actual_request, action, prepare, bound_adapter, *, rejected, unavailable):
        assert actual_request is request and action == domain + ".prepare_export"
        prepared, value = prepare()
        bound_adapter(value, body=prepared.body)
        return prepared

    monkeypatch.setattr(boundary, "pool_read_guard", owned_guard)
    monkeypatch.setattr(boundary, "observe_export", observe)
    monkeypatch.setattr(module, "call", call)
    monkeypatch.setattr(module, domain + "_result", adapter)
    monkeypatch.setattr(renderer, "render", render)
    if domain == "prediction":
        row = SimpleNamespace(id=data["record"]["id"], release_id="release", kind="backfill")
        session.get = lambda model, identity: row if identity == row.id else None
        session.scalar = lambda query: row
        monkeypatch.setattr(
            module.service, "frozen_prediction", lambda value: order.append("frozen")
        )
        monkeypatch.setattr(
            module.service,
            "context_for",
            lambda actual, release, kind, token: ({"as_of": data["as_of"]}, data["report_context"]),
        )
        monkeypatch.setattr(
            module.service,
            "visible_query",
            lambda value: SimpleNamespace(where=lambda condition: None),
        )
        monkeypatch.setattr(module.service, "latest_evaluations", lambda actual, context: {})
        monkeypatch.setattr(module.service, "row_dict", lambda *args: data["record"])

        def permission(actual, record, latest, *, as_of):
            assert actual is session and record is row and latest is None
            assert as_of.isoformat() == data["as_of"]
            order.append("permission")
            return {}

        monkeypatch.setattr(module, "check_export_permissions", permission)
        result = module.export(row.id, request, Response(), "context", "csv")
        assert order == [
            "guard-enter",
            "call",
            "frozen",
            "permission",
            "guard-exit",
            "render",
            "adapter",
        ]
    elif domain == "account":

        def load(actual, account_id, *, scope, expected_revision):
            assert actual is session and (account_id, scope, expected_revision) == (
                "account",
                "fixture",
                17,
            )
            return data

        monkeypatch.setattr(account_exports, "load", load)
        result = module.export_account("account", request, Response(), 17, "fixture", "csv")
    else:

        def detail(actual, account_id, report_id, *, scope, start_at, end_at):
            assert actual is session
            assert (account_id, report_id, scope, start_at, end_at) == (
                "account",
                "report",
                "fixture",
                "original-start",
                "original-end",
            )
            return data

        monkeypatch.setattr(module.comparison_service, "detail", detail)
        result = module.export_report(
            "account",
            "report",
            request,
            Response(),
            "fixture",
            "csv",
            "original-start",
            "original-end",
        )
    assert result.body == expected.content
    if domain != "prediction":
        assert order == ["guard-enter", "call", "guard-exit", "render", "adapter"]


@pytest.mark.parametrize("module", [prediction_routes, account_routes])
def test_nonexport_call_retains_its_original_context_path(monkeypatch, module):
    from laicai.platform import host_journal_export as boundary

    sentinel = object()
    state = SimpleNamespace(engine=sentinel)
    request = SimpleNamespace(app=SimpleNamespace(state=state))
    order = []

    class Transaction:
        def __enter__(self):
            order.append("transaction-enter")

        def __exit__(self, *_args):
            order.append("transaction-exit")

    class Session:
        def __init__(self, engine):
            assert engine is sentinel

        def __enter__(self):
            order.append("session-enter")
            return self

        def __exit__(self, *_args):
            order.append("session-exit")

        def begin(self):
            return Transaction()

    def forbidden(*args):
        pytest.fail("ordinary list/write call entered new export managed context")

    monkeypatch.setattr(module, "Session", Session)
    monkeypatch.setattr(boundary, "managed_context", forbidden)
    if module is prediction_routes:
        monkeypatch.setattr(module, "require_engine", lambda request: sentinel)
    else:
        monkeypatch.setattr(
            module, "database_health", lambda engine: SimpleNamespace(status="ready")
        )
    response = Response()
    assert module.call(request, response, lambda session: {"original": True}) == {"original": True}
    assert response.headers["cache-control"] == "no-store"
    assert order == ["session-enter", "transaction-enter", "transaction-exit", "session-exit"]
