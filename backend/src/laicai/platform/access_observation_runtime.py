"""Track whole auth/audit offloads even when an awaiting asyncio request is cancelled."""

import threading
import time

from starlette.concurrency import run_in_threadpool

SHUTDOWN_WAIT_SECONDS = 10


class AccessObservationRuntime:
    def __init__(self):
        self._condition = threading.Condition()
        self._pending = set()
        self._closing = False

    def begin(self):
        with self._condition:
            if self._closing:
                raise RuntimeError("ACCESS_OBSERVATION_CLOSING")
            token = object()
            self._pending.add(token)
            return token

    def idle(self):
        with self._condition:
            return not self._pending

    def finish(self, token):
        with self._condition:
            if token not in self._pending:
                raise RuntimeError("ACCESS_OBSERVATION_UNCONFIRMED")
            self._pending.remove(token)
            self._condition.notify_all()

    def close(self):
        with self._condition:
            self._closing = True

    def drain(self):
        deadline = time.monotonic() + SHUTDOWN_WAIT_SECONDS
        with self._condition:
            if not self._closing:
                return False
            while self._pending:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._condition.wait(remaining)
            return True


async def run_access_task(context, callback, *args):
    state = context.lifecycle_state
    runtime = getattr(state, "access_observation_runtime", None)
    if runtime is None:
        # Standalone closed route seams have no lifespan; production installs it.
        return await run_in_threadpool(callback, *args)
    token = runtime.begin()

    def actual():
        primary = None
        try:
            return callback(*args)
        except BaseException as error:
            primary = error
            raise
        finally:
            # Only actual worker completion owns this release. Request
            # cancellation cannot prove that an offloaded call has stopped.
            try:
                runtime.finish(token)
            except BaseException:
                state.access_audit_cleanup_confirmed = False
                if primary is None:
                    raise

    return await run_in_threadpool(actual)


def run_sensitive_sync(state, callback, *args, **kwargs):
    """Admit sync route work at actual entry; a closed lifespan cannot be reused."""
    runtime = getattr(state, "access_observation_runtime", None)
    if runtime is None:
        return callback(*args, **kwargs)
    token = runtime.begin()
    primary = None
    try:
        return callback(*args, **kwargs)
    except BaseException as error:
        primary = error
        raise
    finally:
        try:
            runtime.finish(token)
        except BaseException:
            state.host_journal_cleanup_confirmed = False
            if primary is None:
                raise
