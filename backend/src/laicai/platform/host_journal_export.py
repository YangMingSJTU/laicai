"""Observe prepared export bytes without changing domain transactions or rights."""

from contextlib import contextmanager

from fastapi import HTTPException, Response

from laicai.platform import host_journal as journal
from laicai.platform.access_observation_runtime import run_sensitive_sync
from laicai.platform.pool_read_guard import PoolReadUnconfirmed, PoolReadWitness


def _unconfirmed_cleanup(state):
    try:
        state.host_journal_cleanup_confirmed = False
    except BaseException:
        pass


@contextmanager
def managed_context(context, state):
    """Keep the original domain failure when a secondary context exit also fails."""
    try:
        value = context.__enter__()
    except BaseException:
        _unconfirmed_cleanup(state)
        raise
    try:
        yield value
    except BaseException as primary:
        try:
            context.__exit__(type(primary), primary, primary.__traceback__)
        except BaseException:
            _unconfirmed_cleanup(state)
        raise
    else:
        try:
            context.__exit__(None, None, None)
        except BaseException:
            _unconfirmed_cleanup(state)
            raise


@contextmanager
def pool_read_guard(engine, state):
    """Cover the original health borrow and transaction; never change isolation."""
    if engine is None:
        # The original domain health/require_engine path owns this rejection.
        yield
        return
    try:
        witness = PoolReadWitness(engine.pool)
    except BaseException:
        _unconfirmed_cleanup(state)
        raise
    primary = None
    try:
        witness.attach()
        yield witness
    except BaseException as error:
        primary = error
        raise
    finally:
        try:
            confirmed = witness.finish() is True
        except BaseException:
            confirmed = False
        if not confirmed:
            _unconfirmed_cleanup(state)
            if primary is None:
                raise PoolReadUnconfirmed() from None


def _metadata(attempt, callback):
    try:
        return journal.headers(callback())
    except BaseException as error:
        journal._cleanup(error, attempt.lifecycle_state)
        return {journal.STATUS_HEADER: "unconfirmed"}


def _without_metadata(headers):
    names = {journal.ID_HEADER.lower(), journal.STATUS_HEADER.lower()}
    return {name: value for name, value in (headers or {}).items() if name.lower() not in names}


def _decorate(value, metadata):
    # The metadata is auxiliary even after a complete valid file was prepared.
    # A missing header is read as unconfirmed by the client; never redo a file.
    try:
        if isinstance(value, HTTPException):
            value.headers = {**_without_metadata(value.headers), **metadata}
        else:
            for name in (journal.ID_HEADER, journal.STATUS_HEADER):
                if name in value.headers:
                    del value.headers[name]
            value.headers.update(metadata)
    except BaseException:
        try:
            if isinstance(value, HTTPException):
                value.headers = {
                    **_without_metadata(value.headers),
                    journal.STATUS_HEADER: "unconfirmed",
                }
            else:
                for name in (journal.ID_HEADER, journal.STATUS_HEADER):
                    if name in value.headers:
                        del value.headers[name]
                value.headers[journal.STATUS_HEADER] = "unconfirmed"
        except BaseException:
            pass


def observe_export(request, action, prepare, adapter, *, rejected, unavailable):
    """Run a domain prepare once, then observe that admitted payload and body.

    prepare owns its existing permissions, transaction, pool guard and rendering;
    it returns (Response, payload) only after its read resources have exited.
    adapter is pure and receives precisely those response bytes, never a new read.
    """
    state = request.app.state

    def observed():
        try:
            attempt = journal.begin_http(request, action)
        except Exception as error:
            journal._cleanup(error, state)
            attempt = journal.Attempt(None, "unconfirmed", lifecycle_state=state)
        try:
            prepared, payload = prepare()
            if not isinstance(prepared, Response) or type(prepared.body) is not bytes:
                raise TypeError("EXPORT_PREPARATION_UNCONFIRMED")
        except HTTPException as error:

            def finish_error(original=error):
                try:
                    is_rejected = rejected(original) is True
                except BaseException:
                    is_rejected = False
                return journal.finish(
                    attempt,
                    object=None,
                    after_version=None,
                    outcome="rejected" if is_rejected else "unconfirmed",
                    reason="SOURCE_REJECTED" if is_rejected else "SOURCE_OUTCOME_UNCONFIRMED",
                    source_refs=[],
                    details=None,
                )

            _decorate(error, _metadata(attempt, finish_error))
            raise
        except Exception:
            # A regular unknown source outcome is observed without replacing it.
            _metadata(attempt, lambda: journal.finish_unknown(attempt))
            raise
        # An interrupt leaves the original started-only uncertainty. Do not
        # initiate more auxiliary IO while its original failure is propagating.
        metadata = _metadata(
            attempt,
            lambda: journal.finish_from(attempt, adapter, payload, body=prepared.body),
        )
        _decorate(prepared, metadata)
        return prepared

    try:
        return run_sensitive_sync(state, observed)
    except HTTPException:
        raise
    except Exception:
        raise unavailable() from None
