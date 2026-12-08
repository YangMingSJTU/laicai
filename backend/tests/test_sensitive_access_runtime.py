import asyncio
import threading
from types import SimpleNamespace

import anyio
import pytest
from starlette.concurrency import run_in_threadpool

from laicai.platform import sensitive_access_runtime as runtime
from laicai.platform.access_control import AccessRejected
from laicai.platform.sensitive_access_capture import CaptureContext, Registration

CONTEXT = CaptureContext(False, None, None)


def test_login_observation_follows_actual_result_in_same_thread(monkeypatch):
    observations = []

    def login(password, old):
        observations.append(("login", threading.get_ident()))
        return "PRIVATE_COOKIE", {"state": "authenticated", "csrf_token": "PRIVATE_CSRF"}

    def observe(context, **event):
        observations.append((event["outcome"], threading.get_ident()))
        return Registration("a" * 32, "unconfirmed")

    monkeypatch.setattr(runtime, "observe", observe)
    result = runtime.login_observed(SimpleNamespace(login=login), "PRIVATE_PASSWORD", None, CONTEXT)
    assert (
        result.payload["state"] == "authenticated" and result.registration.status == "unconfirmed"
    )
    assert observations[0][1] == observations[1][1]
    assert [item[0] for item in observations] == ["login", "session_created"]
    assert "PRIVATE" not in repr(result)


def test_rejected_login_keeps_original_error_and_actual_reason(monkeypatch):
    original = AccessRejected("ACCESS_LOGIN_THROTTLED", 429, 5)
    events = []

    def login(*args):
        raise original

    def observe(context, **event):
        events.append(event)
        return Registration("b" * 32, "recorded")

    monkeypatch.setattr(runtime, "observe", observe)
    result = runtime.login_observed(SimpleNamespace(login=login), "private", None, CONTEXT)
    assert result.error is original and result.error.retry_after == 5
    assert events[0]["outcome"] == "rejected" and events[0]["reason"] == original.code


def test_unexpected_runtime_failure_is_not_replaced_by_audit_interruption(monkeypatch):
    original = ValueError("closed primary error")

    def login(*args):
        raise original

    def observe(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(runtime, "observe", observe)
    with pytest.raises(ValueError) as error:
        runtime.login_observed(SimpleNamespace(login=login), "private", None, CONTEXT)
    assert error.value is original


def test_actual_thread_completion_is_observed_even_when_waiter_is_cancelled(monkeypatch):
    started, release = threading.Event(), threading.Event()
    observed = []

    def login(*args):
        observed.append(("login_started", threading.get_ident()))
        started.set()
        assert release.wait(2)
        return "private", {"state": "authenticated"}

    def observe(context, **event):
        observed.append((event["outcome"], threading.get_ident()))
        return Registration("c" * 32, "recorded")

    monkeypatch.setattr(runtime, "observe", observe)

    async def run():
        async def waiting():
            await run_in_threadpool(
                runtime.login_observed, SimpleNamespace(login=login), "private", None, CONTEXT
            )

        async with anyio.create_task_group() as tasks:
            tasks.start_soon(waiting)
            assert await anyio.to_thread.run_sync(started.wait, 1)
            tasks.cancel_scope.cancel()
            release.set()

    asyncio.run(run())
    assert [value[0] for value in observed] == ["login_started", "session_created"]
    assert observed[0][1] == observed[1][1]
