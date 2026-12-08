"""Closed access boundary tests: no listener, database or real credential files."""

import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from laicai.main import create_app
from laicai.platform import access_control as access
from laicai.platform.config import Settings

ORIGIN = "http://127.0.0.1:8047"
PASSWORD = "PRIVATE_PASSWORD_SENTINEL"
VERIFIER = "scrypt$v1$" + "ab" * 16 + "$" + "cd" * 64
LOGIN = {"Origin": ORIGIN, "X-Laicai-Request": "same-origin"}
CAPABILITY = '<meta name="laicai-access-client" content="single-user-session/v1">'


def config(**changes):
    return Settings(
        **{
            "database_url": None,
            "static_dir": None,
            "auth_enabled": True,
            "auth_origin": ORIGIN,
            "auth_password_hash": SecretStr(VERIFIER),
            **changes,
        }
    )


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(access, "verify_password", lambda password, _verifier: password == PASSWORD)
    return TestClient(create_app(config()), base_url=ORIGIN)


def login(client):
    response = client.post("/api/v1/auth/login", json={"password": PASSWORD}, headers=LOGIN)
    assert response.status_code == 200
    return response


def dto(state, csrf=None, expires=None, enabled=True):
    return {
        "contract": "single-user-session/v1",
        "mode": "password" if enabled else "disabled",
        "state": state,
        "csrf_token": csrf,
        "expires_in_seconds": expires,
    }


def test_default_off_and_disabled_session_do_not_read_database_or_body(monkeypatch):
    monkeypatch.delenv("LAICAI_AUTH_ENABLED", raising=False)
    assert Settings().auth_enabled is False
    app = create_app(Settings(database_url=None, static_dir=None, auth_enabled=False))
    app.state.engine = Mock()
    app.state.engine.connect.side_effect = AssertionError("NO_DATABASE_READ")
    source = TestClient(app)
    response = source.get("/api/v1/auth/session")
    assert response.json() == dto("disabled", enabled=False)
    assert response.headers["cache-control"] == "no-store"
    assert source.post("/api/v1/auth/login", content=PASSWORD).status_code == 409
    assert source.post("/api/v1/auth/logout", content=PASSWORD).status_code == 409
    app.state.engine.connect.assert_not_called()


@pytest.mark.parametrize(
    "changes",
    [
        {"auth_origin": None},
        {"auth_password_hash": None},
        {"auth_password_hash": SecretStr("PRIVATE_INVALID_VERIFIER")},
        {"auth_origin": "http://example.com"},
        {"auth_origin": "http://127.0.0.2"},
        {"auth_origin": "http://127.0.0.1/"},
        {"auth_origin": "http://127.0.0.1:80"},
        {"auth_origin": "HTTP://127.0.0.1"},
        {"auth_origin": "http://127.0.0.1?x=PRIVATE"},
        {"auth_origin": "http://PRIVATE@127.0.0.1"},
        {"auth_origin": "https://UPPER.example"},
        {"auth_origin": "https://bad_host.example"},
        {"auth_origin": "https://example.com:0"},
        {"auth_origin": "https://example.com:65536"},
        {"auth_origin": "https://example..com"},
        {"auth_origin": "https://-example.com"},
        {"auth_origin": "https://example-.com"},
    ],
)
def test_enabled_invalid_configuration_fails_closed_without_private_input(changes):
    with pytest.raises(ValidationError) as error:
        config(**changes)
    assert "PRIVATE" not in str(error.value)


@pytest.mark.parametrize(
    "origin",
    [
        "http://127.0.0.1",
        "http://localhost:8047",
        "http://[::1]:8047",
        "https://example.com",
        "https://example.com:8443",
        "https://127.0.0.1",
    ],
)
def test_explicit_origins_admit_only_canonical_forms(origin):
    assert config(auth_origin=origin).auth_origin == origin


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/health",
        "/api/v1/ready",
        "/api/v1/runtime",
        "/api/v1/instruments",
        "/api/v1/unknown",
        "/docs",
        "/redoc",
        "/openapi.json",
        "/private",
        "/api/v1/auth/unknown",
    ],
)
def test_anonymous_default_deny_before_route_database_and_unknown_lookup(client, path):
    client.app.state.engine = Mock()
    response = client.get(path)
    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "ACCESS_AUTHENTICATION_REQUIRED"
    assert response.headers["cache-control"] == "no-store"
    assert len(response.headers["x-request-id"]) == 32
    assert client.app.state.engine.mock_calls == []


def test_anonymous_status_is_exact_safe_contract(client):
    assert client.get("/api/v1/auth/session").json() == dto("anonymous")


def test_login_cookie_and_session_contract_then_logout_revoke(client):
    response = login(client)
    payload = response.json()
    assert set(payload) == set(dto("authenticated"))
    assert payload["state"] == "authenticated"
    assert len(payload["csrf_token"]) == 64
    assert 1 <= payload["expires_in_seconds"] <= 1800
    cookie = response.headers["set-cookie"]
    assert "laicai-local-session=" in cookie and "HttpOnly" in cookie
    assert "Path=/" in cookie and "SameSite=strict" in cookie
    assert "Secure" not in cookie and "Domain=" not in cookie
    token = client.cookies.get("laicai-local-session")
    assert token not in repr(client.app.state.access_runtime._sessions)
    assert PASSWORD not in response.text and VERIFIER not in response.text
    assert client.get("/api/v1/instruments").status_code == 200
    assert client.get("/api/v1/auth/session").json()["csrf_token"] == payload["csrf_token"]
    headers = {"Origin": ORIGIN, "X-Laicai-CSRF": payload["csrf_token"]}
    out = client.post("/api/v1/auth/logout", json={}, headers=headers)
    assert out.status_code == 200 and out.json() == dto("anonymous")
    assert "Max-Age=0" in out.headers["set-cookie"]
    assert client.get("/api/v1/instruments").status_code == 401
    client.cookies.set("laicai-local-session", token)
    assert client.get("/api/v1/auth/session").json() == dto("anonymous")


def test_https_cookie_is_host_prefixed_and_requires_actual_https_scope(monkeypatch):
    monkeypatch.setattr(access, "verify_password", lambda *_: True)
    origin = "https://example.com"
    source = TestClient(create_app(config(auth_origin=origin)), base_url=origin)
    response = source.post(
        "/api/v1/auth/login",
        json={"password": PASSWORD},
        headers={
            "Origin": origin,
            "X-Laicai-Request": "same-origin",
        },
    )
    assert response.status_code == 200
    cookie = response.headers["set-cookie"]
    assert "__Host-laicai-session=" in cookie and "; Secure" in cookie
    assert "Domain=" not in cookie and "Path=/" in cookie
    assert (
        source.get(
            "http://example.com/api/v1/auth/session",
            headers={
                "X-Forwarded-Proto": "https",
                "Forwarded": "proto=https;host=example.com",
            },
        ).status_code
        == 403
    )


@pytest.mark.parametrize(
    "headers",
    [
        {"Host": "example.com"},
        {"Host": "127.0.0.1:8000"},
        {"Host": "127.0.0.1:8047@private.example"},
        {"Host": "127.0.0.1:8047/"},
        {"Host": "127.0.0.1:8047?x"},
        {"Host": "127.0.0.1:8047#x"},
        {"Host": "127.0.0.1:8047 "},
        {"Host": "127.0.0.1:PRIVATE"},
        {"Origin": "http://localhost:8047"},
        {"Origin": "http://127.0.0.1:8000"},
        {"Origin": "null"},
        {"Origin": "http://127.0.0.1:8047/"},
        {"Sec-Fetch-Site": "cross-site"},
        {"Sec-Fetch-Site": "same-site"},
        {"Sec-Fetch-Site": "UNKNOWN"},
        {"Host": "evil.example", "X-Forwarded-Host": "127.0.0.1:8047"},
    ],
)
def test_all_http_surfaces_reject_origin_host_metadata_including_public(client, headers):
    for path in ("/", "/assets/missing.js", "/api/v1/auth/session"):
        response = client.get(path, headers=headers)
        assert response.status_code == 403 and response.headers["cache-control"] == "no-store"
        assert "PRIVATE" not in response.text


@pytest.mark.parametrize(
    "name,values",
    [
        ("host", ["127.0.0.1:8047", "evil.example"]),
        ("origin", [ORIGIN, ORIGIN]),
        ("cookie", ["x=a", "y=b"]),
        ("x-laicai-csrf", ["a" * 64, "a" * 64]),
        ("x-laicai-request", ["same-origin", "same-origin"]),
        ("sec-fetch-site", ["same-origin", "same-origin"]),
        ("content-length", ["0", "0"]),
        ("content-type", ["application/json", "application/json"]),
    ],
)
def test_duplicate_security_headers_reject_before_body(client, name, values):
    response = client.get("/api/v1/auth/session", headers=[(name, value) for value in values])
    assert response.status_code == 400


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Origin": ORIGIN},
        {"X-Laicai-Request": "same-origin"},
        {"Origin": ORIGIN, "X-Laicai-Request": "wrong"},
    ],
)
def test_login_itself_needs_same_origin_custom_header(client, headers):
    assert (
        client.post("/api/v1/auth/login", json={"password": PASSWORD}, headers=headers).status_code
        == 403
    )


@pytest.mark.parametrize(
    "body",
    [
        b"{}",
        b"[]",
        b"null",
        b'{"password": 42}',
        b'{"password":true}',
        b'{"password":"x","password":"y"}',
        b'{"password":"x","extra":0}',
        b"{",
        b"\xff",
        b'{"password":"\\ud800"}',
        b" " * 1025,
    ],
)
def test_login_rejects_invalid_closed_json_without_secret_or_kdf(client, monkeypatch, body):
    check = Mock(side_effect=AssertionError("NO_KDF"))
    monkeypatch.setattr(access, "verify_password", check)
    response = client.post(
        "/api/v1/auth/login", content=body, headers={**LOGIN, "Content-Type": "application/json"}
    )
    assert response.status_code in {400, 401}
    assert "PRIVATE" not in response.text
    check.assert_not_called()


@pytest.mark.parametrize(
    "content_type", ["text/plain", "application/x-www-form-urlencoded", "multipart/form-data", ""]
)
def test_login_rejects_simple_content_types(client, content_type):
    response = client.post(
        "/api/v1/auth/login",
        content='{"password":"x"}',
        headers={**LOGIN, "Content-Type": content_type},
    )
    assert response.status_code == 400


def test_login_query_bearer_and_url_tokens_are_not_authentication(client):
    assert client.get("/api/v1/auth/session?token=" + "a" * 64).status_code == 400
    assert client.get("/api/v1/instruments?token=" + "a" * 64).status_code == 401
    assert (
        client.get(
            "/api/v1/instruments", headers={"Authorization": "Bearer " + "a" * 64}
        ).status_code
        == 401
    )


@pytest.mark.parametrize(
    "cookie",
    [
        "laicai-local-session=bad",
        "laicai-local-session=",
        "laicai-local-session",
        "laicai-local-session=" + "a" * 64 + "; laicai-local-session=" + "b" * 64,
        'laicai-local-session="' + "a" * 64 + '"',
    ],
)
def test_malformed_or_duplicate_session_cookie_rejects(client, cookie):
    assert client.get("/api/v1/auth/session", headers={"Cookie": cookie}).status_code == 400


def test_unknown_well_formed_cookie_is_anonymous_never_adopted(client):
    assert client.get(
        "/api/v1/auth/session", headers={"Cookie": "laicai-local-session=" + "a" * 64}
    ).json() == dto("anonymous")


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Origin": ORIGIN},
        {"X-Laicai-CSRF": "a" * 64},
        {"Origin": ORIGIN, "X-Laicai-CSRF": "a" * 64},
    ],
)
def test_authenticated_unsafe_requests_need_session_bound_csrf(client, headers):
    login(client)
    response = client.post("/api/v1/auth/logout", json={}, headers=headers)
    assert response.status_code == 403
    assert client.get("/api/v1/instruments").status_code == 200


def test_authenticated_business_write_still_uses_existing_narrower_guard(client):
    payload = login(client).json()
    response = client.put(
        "/api/v1/watchlist/XSHG:510300",
        headers={
            "Origin": ORIGIN,
            "X-Laicai-CSRF": payload["csrf_token"],
        },
    )
    # Access succeeded; the business dependency remains responsible for DB readiness.
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "DATABASE_NOT_CONFIGURED"


def test_relogin_rotates_cookie_and_revokes_original_session(client):
    old = login(client)
    token = client.cookies.get("laicai-local-session")
    new = login(client)
    assert token != client.cookies.get("laicai-local-session")
    assert old.json()["csrf_token"] != new.json()["csrf_token"]
    assert (
        client.get(
            "/api/v1/instruments", headers={"Cookie": "laicai-local-session=" + token}
        ).status_code
        == 401
    )


def test_error_safe_middleware_is_outside_access_and_no_store_all_api(client, monkeypatch):
    events = Mock()
    monkeypatch.setattr("laicai.platform.http_safety.emit_event", events)
    login(client)

    @client.app.get("/api/v1/test-private-failure")
    def broken():
        raise RuntimeError(PASSWORD + VERIFIER)

    response = client.get("/api/v1/test-private-failure")
    assert response.status_code == 500
    assert response.headers["cache-control"] == "no-store"
    assert PASSWORD not in response.text and VERIFIER not in response.text
    assert PASSWORD not in repr(events.call_args_list) and VERIFIER not in repr(
        events.call_args_list
    )
    assert [item.cls.__name__ for item in client.app.user_middleware] == [
        "HttpSafetyMiddleware",
        "OperationAuditContextMiddleware",
        "AccessMiddleware",
    ]


def test_auth_enabled_static_shell_marker_and_disabled_original_response(tmp_path):
    (tmp_path / "index.html").write_text(
        "<!doctype html><html><head><title>Test</title>"
        + CAPABILITY
        + "</head><body>shell</body></html>",
        encoding="utf-8",
    )
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "app.js").write_text("console.log('public asset')", encoding="utf-8")
    for enabled in (True, False):
        source = TestClient(
            create_app(config(static_dir=tmp_path, auth_enabled=enabled)), base_url=ORIGIN
        )
        for path in ("/", "/market", "/strategies", "/simulation"):
            response = source.get(path)
            assert response.status_code == 200
            assert ('<meta name="laicai-access" content="password">' in response.text) is enabled
            assert response.headers["cache-control"] == ("no-store" if enabled else "no-cache")
            assert PASSWORD not in response.text and VERIFIER not in response.text
        assert source.get("/assets/app.js").status_code == 200


def test_restart_lifespan_revokes_sessions_without_database(monkeypatch):
    monkeypatch.setattr(access, "verify_password", lambda *_: True)
    monkeypatch.setattr("laicai.platform.runtime_identity.freeze_identity", lambda *_: None)
    app = create_app(config())
    with TestClient(app, base_url=ORIGIN) as first:
        login(first)
        token = first.cookies.get("laicai-local-session")
    assert app.state.access_runtime._sessions == {}
    with TestClient(app, base_url=ORIGIN) as second:
        assert (
            second.get(
                "/api/v1/instruments", headers={"Cookie": "laicai-local-session=" + token}
            ).status_code
            == 401
        )


def test_enabled_websocket_is_closed_without_entering_app():
    entered = Mock()

    async def downstream(*_args):
        entered()

    messages = []

    async def send(message):
        messages.append(message)

    asyncio.run(
        access.AccessMiddleware(downstream, access.AccessRuntime(config()))(
            {"type": "websocket"}, None, send
        )
    )
    assert messages == [{"type": "websocket.close", "code": 1008}]
    entered.assert_not_called()


def runtime(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(access, "verify_password", lambda *_: True)
    return access.AccessRuntime(config(), clock=lambda: now[0]), now


def test_session_status_does_not_extend_idle_and_activity_does(monkeypatch):
    store, now = runtime(monkeypatch)
    token, _ = store.login(PASSWORD)
    now[0] += 100
    assert store.authenticate(token, touch=False)[1] == 1700
    now[0] += 100
    assert store.authenticate(token)[1] == 1800
    now[0] += 1800
    assert store.authenticate(token) == (None, None)


def test_absolute_expiry_never_renews_with_activity(monkeypatch):
    store, now = runtime(monkeypatch)
    token, _ = store.login(PASSWORD)
    for _ in range(28):
        now[0] += 1000
        assert store.authenticate(token)[0] is not None
    now[0] = 100 + 28800
    assert store.authenticate(token) == (None, None)


def test_eight_session_cap_evicts_oldest_and_never_stores_raw_token(monkeypatch):
    store, now = runtime(monkeypatch)
    tokens = []
    for _ in range(9):
        token, _ = store.login(PASSWORD)
        tokens.append(token)
        now[0] += 61
    assert len(store._sessions) == 8
    assert store.authenticate(tokens[0]) == (None, None)
    assert store.authenticate(tokens[-1])[0] is not None
    assert all(token not in repr(store._sessions) for token in tokens)


def test_global_attempt_budget_is_bounded_and_uses_monotonic_boundary(monkeypatch):
    store, now = runtime(monkeypatch)
    monkeypatch.setattr(access, "verify_password", lambda *_: False)
    for _ in range(5):
        with pytest.raises(access.AccessRejected) as error:
            store.login(PASSWORD)
        assert error.value.status == 401
    with pytest.raises(access.AccessRejected) as error:
        store.login(PASSWORD)
    assert error.value.status == 429 and error.value.retry_after == 60
    assert len(store._attempts) == 5
    now[0] += 60
    with pytest.raises(access.AccessRejected) as error:
        store.login(PASSWORD)
    assert error.value.status == 401 and len(store._attempts) == 1


def test_actual_kdf_concurrency_flag_lasts_until_thread_exit_and_recovers(monkeypatch):
    store, _now = runtime(monkeypatch)
    entered, release = threading.Event(), threading.Event()

    def blocked(*_args):
        entered.set()
        assert release.wait(2)
        raise RuntimeError("PRIVATE_KDF_FAILURE")

    monkeypatch.setattr(access, "verify_password", blocked)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(store.login, PASSWORD)
        assert entered.wait(2)
        try:
            with pytest.raises(access.AccessRejected) as error:
                store.login(PASSWORD)
            assert error.value.status == 429 and store._hash_active
        finally:
            release.set()
        with pytest.raises(RuntimeError):
            future.result(timeout=2)
    assert not store._hash_active
    monkeypatch.setattr(access, "verify_password", lambda *_: True)
    assert store.login(PASSWORD)[1]["state"] == "authenticated"


def test_chunked_login_body_is_bounded_before_kdf(client, monkeypatch):
    check = Mock(side_effect=AssertionError("NO_KDF"))
    monkeypatch.setattr(access, "verify_password", check)

    def pieces():
        yield b'{"password":"'
        yield b"x" * 1025
        yield b'"}'

    response = client.post(
        "/api/v1/auth/login",
        content=pieces(),
        headers={**LOGIN, "Content-Type": "application/json"},
    )
    assert response.status_code == 400
    check.assert_not_called()


def test_logout_requires_empty_closed_json_and_does_not_revoke_on_rejection(client):
    payload = login(client).json()
    response = client.post(
        "/api/v1/auth/logout",
        json={"extra": PASSWORD},
        headers={"Origin": ORIGIN, "X-Laicai-CSRF": payload["csrf_token"]},
    )
    assert response.status_code == 400
    assert client.get("/api/v1/instruments").status_code == 200


def test_authentication_kdf_failure_is_static_500_with_no_credential_echo(client, monkeypatch):
    monkeypatch.setattr(
        access, "verify_password", Mock(side_effect=RuntimeError(PASSWORD + VERIFIER))
    )
    response = client.post("/api/v1/auth/login", json={"password": PASSWORD}, headers=LOGIN)
    assert response.status_code == 500
    assert PASSWORD not in response.text and VERIFIER not in response.text
    assert not client.app.state.access_runtime._hash_active


def test_late_kdf_after_lifecycle_clear_cannot_resurrect_session(monkeypatch):
    store, _now = runtime(monkeypatch)
    entered, release = threading.Event(), threading.Event()

    def blocked(*_args):
        entered.set()
        assert release.wait(2)
        return True

    monkeypatch.setattr(access, "verify_password", blocked)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(store.login, PASSWORD)
        assert entered.wait(2)
        store.clear()
        assert store._hash_active
        release.set()
        with pytest.raises(access.AccessRejected) as error:
            future.result(timeout=2)
        assert error.value.code == "ACCESS_LOGIN_UNAVAILABLE"
    assert store._sessions == {} and not store._hash_active


def test_cancelled_awaiter_does_not_release_actual_kdf_concurrency(monkeypatch):
    from starlette.concurrency import run_in_threadpool

    store, _now = runtime(monkeypatch)
    entered, release, finished = threading.Event(), threading.Event(), threading.Event()

    def blocked(*_args):
        entered.set()
        assert release.wait(2)
        return False

    monkeypatch.setattr(access, "verify_password", blocked)

    def sync_login():
        try:
            return store.login(PASSWORD)
        finally:
            finished.set()

    async def exercise():
        task = asyncio.create_task(run_in_threadpool(sync_login))
        assert await asyncio.to_thread(entered.wait, 2)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        assert store._hash_active
        with pytest.raises(access.AccessRejected) as error:
            store.login(PASSWORD)
        assert error.value.status == 429
        release.set()

    try:
        asyncio.run(exercise())
    finally:
        release.set()
    assert finished.wait(2)
    assert not store._hash_active


def test_failed_csrf_and_public_asset_do_not_extend_idle(client):
    now = [100.0]
    store = client.app.state.access_runtime
    store._clock = lambda: now[0]
    login(client)
    token = client.cookies.get("laicai-local-session")
    now[0] += 100
    assert client.post("/api/v1/auth/logout", json={}).status_code == 403
    client.get("/assets/not-present.js")
    assert store.authenticate(token, touch=False)[1] == 1700


@pytest.mark.parametrize(
    "method,path",
    [
        ("GET", "/api/v1/instruments"),
        ("POST", "/api/v1/auth/login"),
        ("PUT", "/api/v1/watchlist/XSHG:510300"),
    ],
)
def test_rejected_boundary_does_not_consume_request_body(monkeypatch, method, path):
    entered, read = Mock(), Mock()

    async def downstream(*_args):
        entered()

    async def receive():
        read()
        raise AssertionError("PRIVATE_BODY_MUST_NOT_BE_READ")

    messages = []

    async def send(message):
        messages.append(message)

    scope = {
        "type": "http",
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "headers": [(b"host", b"127.0.0.1:8047")],
    }
    asyncio.run(
        access.AccessMiddleware(downstream, access.AccessRuntime(config()))(scope, receive, send)
    )
    assert messages[0]["status"] in {401, 403}
    entered.assert_not_called()
    read.assert_not_called()


def test_missing_host_is_rejected_before_public_or_auth_routes():
    messages = []

    async def forbidden(*_args):
        raise AssertionError("NO_DOWNSTREAM")

    async def send(message):
        messages.append(message)

    scope = {"type": "http", "scheme": "http", "path": "/", "method": "GET", "headers": []}
    asyncio.run(
        access.AccessMiddleware(forbidden, access.AccessRuntime(config()))(scope, forbidden, send)
    )
    assert messages[0]["status"] == 403


def test_https_authenticated_read_does_not_grant_remote_business_write(monkeypatch):
    monkeypatch.setattr(access, "verify_password", lambda *_: True)
    origin = "https://example.com"
    source = TestClient(create_app(config(auth_origin=origin)), base_url=origin)
    response = source.post(
        "/api/v1/auth/login",
        json={"password": PASSWORD},
        headers={
            "Origin": origin,
            "X-Laicai-Request": "same-origin",
        },
    )
    csrf = response.json()["csrf_token"]
    assert source.get("/api/v1/instruments").status_code == 200
    denied = source.put(
        "/api/v1/watchlist/XSHG:510300", headers={"Origin": origin, "X-Laicai-CSRF": csrf}
    )
    assert denied.status_code == 403
    assert denied.json()["detail"]["code"] == "ORIGIN_NOT_ALLOWED"


@pytest.mark.parametrize(
    "header,value",
    [
        ("Host", "x" * 256),
        ("Origin", "x" * 256),
        ("Cookie", "x" * 4097),
        ("X-Laicai-CSRF", "a" * 65),
        ("X-Laicai-Request", "x" * 33),
        ("Sec-Fetch-Site", "x" * 33),
        ("Content-Length", "1" * 21),
        ("Content-Type", "x" * 129),
    ],
)
def test_security_header_storage_has_fixed_bounds(client, header, value):
    response = client.get("/api/v1/auth/session", headers={header: value})
    assert response.status_code == 400


@pytest.mark.parametrize(
    "authority",
    ["127.0.0.1:8047:", "127.0.0.1:", "127.0.0.1:08047", "127.0.0.1:0", "LOCALHOST:8047"],
)
def test_authority_is_exact_canonical_configuration_not_parser_equivalence(client, authority):
    assert client.get("/", headers={"Host": authority}).status_code == 403


@pytest.mark.parametrize(
    "document",
    [
        b"<html><body>No head</body></html>",
        b"<head></head><head></head>",
        b"</head><head>",
        b"<head>\xff</head>",
        b'<head><meta name="laicai-access" content="password"></head>',
        b"<head>" + b"x" * (2 * 1024 * 1024) + b"</head>",
    ],
    ids=[
        "missing-head",
        "duplicate-head",
        "reversed-head",
        "invalid-utf8",
        "existing-marker",
        "oversize",
    ],
)
def test_enabled_static_entry_fails_closed_before_serving_invalid_unbounded_html(
    tmp_path, document
):
    (tmp_path / "index.html").write_bytes(document)
    with pytest.raises(RuntimeError, match="ACCESS_FRONTEND_INVALID"):
        create_app(config(static_dir=tmp_path))


def test_enabled_static_html_is_frozen_at_create_not_read_again_per_request(tmp_path):
    (tmp_path / "index.html").write_text(
        "<head><title>original</title>" + CAPABILITY + "</head>", encoding="utf-8"
    )
    source = TestClient(create_app(config(static_dir=tmp_path)), base_url=ORIGIN)
    (tmp_path / "index.html").write_text("PRIVATE_CHANGED_INVALID", encoding="utf-8")
    response = source.get("/")
    assert response.status_code == 200 and "original" in response.text
    assert "PRIVATE_CHANGED_INVALID" not in response.text
    assert '<meta name="laicai-access" content="password">' in response.text


def test_slow_body_has_one_bounded_whole_read_deadline(monkeypatch):
    from starlette.requests import Request

    from laicai.platform import access_routes

    monkeypatch.setattr(access_routes, "BODY_READ_TIMEOUT", 0.01)

    async def exercise():
        event = asyncio.Event()

        async def stalled():
            await event.wait()
            raise AssertionError("UNREACHABLE")

        request = Request(
            {
                "type": "http",
                "method": "POST",
                "path": "/api/v1/auth/login",
                "headers": [(b"content-type", b"application/json")],
            },
            stalled,
        )
        with pytest.raises(access.AccessRejected) as error:
            await access_routes._body(request)
        assert error.value.status == 408 and error.value.code == "ACCESS_REQUEST_TIMED_OUT"

    asyncio.run(exercise())


def test_unexpected_token_collision_never_revokes_prior_session(monkeypatch):
    store, now = runtime(monkeypatch)
    token, _ = store.login(PASSWORD)
    now[0] += 61
    original = dict(store._sessions)
    monkeypatch.setattr(access.secrets, "token_hex", lambda _size: token)
    with pytest.raises(access.AccessRejected) as error:
        store.login(PASSWORD, token)
    assert error.value.code == "ACCESS_LOGIN_UNAVAILABLE"
    assert store._sessions == original
    assert store.authenticate(token)[0] is not None


@pytest.mark.parametrize(
    "document",
    [
        "<head></head>",
        "<head><!--" + CAPABILITY + "--></head>",
        "<head><script>'" + CAPABILITY + "'</script></head>",
        "<head><template>" + CAPABILITY + "</template></head>",
        "<template><head>" + CAPABILITY + "</head></template>",
        "<head></head><body>" + CAPABILITY + "</body>",
        "<head>" + CAPABILITY + CAPABILITY + "</head>",
        "<head>" + CAPABILITY.replace("single-user-session/v1", "wrong") + "</head>",
        '<head><meta name="laicai-access-client" '
        'content="single-user-session/v1" content="wrong"></head>',
        '<head><meta name="wrong" name="laicai-access-client" '
        'content="single-user-session/v1"></head>',
        "<head>" + CAPABILITY + '<meta name="laicai-access" content="password"></head>',
    ],
    ids=[
        "missing",
        "comment",
        "script",
        "template",
        "nested-head",
        "outside-head",
        "duplicate",
        "wrong-version",
        "duplicate-content",
        "duplicate-name",
        "existing-gate",
    ],
)
def test_frontend_capability_must_be_one_actual_direct_head_meta(tmp_path, document):
    (tmp_path / "index.html").write_text(document, encoding="utf-8")
    with pytest.raises(RuntimeError, match="ACCESS_FRONTEND_INVALID"):
        create_app(config(static_dir=tmp_path))


@pytest.mark.parametrize("closing", ["</head>", "</HEAD>"])
@pytest.mark.parametrize("newline", ["\n", "\r\n"], ids=["lf", "crlf"])
def test_frontend_marker_uses_original_unicode_positions_and_ignores_comment_decoys(
    tmp_path, closing, newline
):
    document = (
        "<!doctype html>\n<html>\n<head>\n<title>İ — 原文</title>\n<!-- </head><head> -->\n"
        + CAPABILITY
        + "\n"
        + closing
        + "<body>İ unchanged</body></html>"
    )
    document = document.replace("\n", newline)
    (tmp_path / "index.html").write_bytes(document.encode("utf-8"))
    source = TestClient(create_app(config(static_dir=tmp_path)), base_url=ORIGIN)
    response = source.get("/")
    gate = '<meta name="laicai-access" content="password">'
    closing_index = document.rindex(closing)
    assert response.text == document[:closing_index] + gate + document[closing_index:]


def test_frontend_capability_assertion_does_not_claim_javascript_bundle_loaded(tmp_path):
    (tmp_path / "index.html").write_text("<head>" + CAPABILITY + "</head>", encoding="utf-8")
    # This is a build capability declaration, deliberately not a JS execution proof.
    source = TestClient(create_app(config(static_dir=tmp_path)), base_url=ORIGIN)
    assert source.get("/").status_code == 200


@pytest.mark.parametrize(
    "document",
    [
        "<html><div></div><head>" + CAPABILITY + "</head></html>",
        "<html></html><head>" + CAPABILITY + "</head>",
        "<head><div></div>" + CAPABILITY + "</head>",
        "before<head>" + CAPABILITY + "</head>",
        "<head>bare text" + CAPABILITY + "</head>",
        "&copy;<head>" + CAPABILITY + "</head>",
        "<head>&copy;" + CAPABILITY + "</head>",
        "<head>&#65;" + CAPABILITY + "</head>",
    ],
    ids=[
        "closed-prefix-element",
        "closed-html",
        "head-div",
        "prefix-text",
        "head-text",
        "prefix-entity",
        "head-entity",
        "head-character-reference",
    ],
)
def test_capability_cannot_follow_content_that_browser_would_move_out_of_head(tmp_path, document):
    (tmp_path / "index.html").write_text(document, encoding="utf-8")
    with pytest.raises(RuntimeError, match="ACCESS_FRONTEND_INVALID"):
        create_app(config(static_dir=tmp_path))


@pytest.mark.parametrize(
    "path", ["/", "/assets/missing.js", "/api/v1/auth/session", "/api/v1/instruments"]
)
def test_enabled_normal_or_controlled_results_have_closed_frame_and_mime_headers(client, path):
    response = client.get(path)
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["content-security-policy"] == "frame-ancestors 'none'"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert response.headers["cache-control"] == "no-store"


def test_enabled_header_policy_applies_to_successful_login_and_authenticated_business(client):
    for response in (login(client), client.get("/api/v1/instruments")):
        assert response.headers["content-security-policy"] == "frame-ancestors 'none'"
        assert response.headers["x-frame-options"] == "DENY"


def test_disabled_header_policy_stays_unchanged_and_outer_static_500_is_separate(client):
    disabled = TestClient(
        create_app(Settings(database_url=None, static_dir=None, auth_enabled=False))
    )
    response = disabled.get("/api/v1/instruments")
    assert "x-frame-options" not in response.headers
    assert "content-security-policy" not in response.headers
    login(client)

    @client.app.get("/api/v1/outer-failure")
    def broken():
        raise RuntimeError("PRIVATE_FAILURE")

    failed = client.get("/api/v1/outer-failure")
    assert failed.status_code == 500 and "PRIVATE_FAILURE" not in failed.text
    assert failed.headers["content-type"] == "application/json"
    assert "content-security-policy" not in failed.headers
