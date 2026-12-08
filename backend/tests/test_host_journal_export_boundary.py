"""Business response ownership and auxiliary failures at the shared HTTP shell."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException, Response

from laicai.platform import host_journal as journal
from laicai.platform import host_journal_export as boundary
from laicai.platform.access_observation_runtime import AccessObservationRuntime


def request(*, preview=None):
    state = SimpleNamespace(
        settings=SimpleNamespace(host_journal_root=None),
        restore_preview_descriptor=preview,
        host_journal_cleanup_confirmed=True,
        access_observation_runtime=AccessObservationRuntime(),
    )
    return SimpleNamespace(app=SimpleNamespace(state=state), scope={})


def run(req, prepare, adapter=None, *, rejected=lambda _error: False):
    return boundary.observe_export(
        req,
        "prediction.prepare_export",
        prepare,
        adapter or Mock(side_effect=AssertionError("disabled builder must not run")),
        rejected=rejected,
        unavailable=lambda: HTTPException(503, detail={"code": "DOMAIN_STORAGE_UNAVAILABLE"}),
    )


@pytest.mark.parametrize("preview", [None, object()])
def test_default_off_or_preview_keeps_original_file_and_skips_journal_io(monkeypatch, preview):
    req = request(preview=preview)
    opened = Mock(side_effect=AssertionError("must not inspect a root"))
    monkeypatch.setattr(journal.files, "open_root", opened)
    prepared = Response(b"ORIGINAL-FILE", headers={"Content-Disposition": "attachment"})
    prepare = Mock(return_value=(prepared, {"original": "admitted payload"}))
    assert run(req, prepare) is prepared
    assert prepared.body == b"ORIGINAL-FILE"
    assert prepared.headers["content-disposition"] == "attachment"
    assert prepared.headers[journal.STATUS_HEADER] == "disabled"
    assert journal.ID_HEADER not in prepared.headers
    prepare.assert_called_once_with()
    opened.assert_not_called()
    assert req.app.state.access_observation_runtime.idle()


@pytest.mark.parametrize("phase", ["begin", "finish", "headers"])
def test_auxiliary_failures_do_not_repeat_or_replace_an_original_prepared_file(monkeypatch, phase):
    req = request()
    prepared = Response(
        b"EXACT-ORIGINAL",
        headers={journal.STATUS_HEADER: "recorded", journal.ID_HEADER: "b" * 32},
    )
    prepare = Mock(return_value=(prepared, {"source": "original"}))
    target = {"begin": "begin_http", "finish": "finish_from", "headers": "headers"}[phase]
    monkeypatch.setattr(journal, target, Mock(side_effect=RuntimeError("PRIVATE_ERROR")))
    assert run(req, prepare) is prepared
    prepare.assert_called_once_with()
    assert prepared.body == b"EXACT-ORIGINAL"
    assert prepared.headers[journal.STATUS_HEADER] == "unconfirmed"
    assert journal.ID_HEADER not in prepared.headers
    assert req.app.state.access_observation_runtime.idle()


def test_adapter_receives_the_very_same_admitted_payload_and_response_bytes(monkeypatch):
    req = request()
    payload, body = {"source": "admitted original"}, b"\xef\xbb\xbfCSV\r\n"
    prepared = Response(body, media_type="text/csv")
    builder = Mock(return_value={})

    def finish(attempt, adapter, original, *, body):
        assert original is payload and body is prepared.body
        adapter(original, body=body)
        return {"occurrence_id": "a" * 32, "status": "recorded"}

    monkeypatch.setattr(journal, "finish_from", finish)
    assert run(req, lambda: (prepared, payload), builder) is prepared
    builder.assert_called_once_with(payload, body=body)
    assert prepared.headers[journal.ID_HEADER] == "a" * 32


@pytest.mark.parametrize("failed", ["classification", "registration"])
def test_exact_primary_http_error_survives_auxiliary_failures(monkeypatch, failed):
    req = request()
    primary = HTTPException(
        403, detail={"code": "ORIGINAL_PERMISSION"}, headers={"X-Original": "yes"}
    )
    classify = Mock(return_value=True)
    if failed == "classification":
        classify.side_effect = RuntimeError("PRIVATE_CLASSIFIER")
    else:
        monkeypatch.setattr(journal, "finish", Mock(side_effect=RuntimeError("PRIVATE_REGISTER")))

    def prepare():
        raise primary

    with pytest.raises(HTTPException) as caught:
        run(req, prepare, rejected=classify)
    assert caught.value is primary
    assert primary.status_code == 403 and primary.detail == {"code": "ORIGINAL_PERMISSION"}
    assert primary.headers["X-Original"] == "yes"
    assert "PRIVATE" not in str(primary.headers)


def test_interrupt_does_not_initiate_more_auxiliary_io(monkeypatch):
    req = request()
    finished = Mock(side_effect=AssertionError("must retain started-only uncertainty"))
    monkeypatch.setattr(journal, "finish_unknown", finished)
    primary = KeyboardInterrupt()

    def prepare():
        raise primary

    with pytest.raises(KeyboardInterrupt) as caught:
        run(req, prepare)
    assert caught.value is primary
    finished.assert_not_called()
    assert req.app.state.access_observation_runtime.idle()


def test_closed_lifespan_rejects_before_business_or_journal_work(monkeypatch):
    req = request()
    req.app.state.access_observation_runtime.close()
    begin = Mock(side_effect=AssertionError("no new journal work after closing"))
    monkeypatch.setattr(journal, "begin_http", begin)
    prepare = Mock()
    with pytest.raises(HTTPException) as caught:
        run(req, prepare)
    assert caught.value.status_code == 503
    assert caught.value.detail == {"code": "DOMAIN_STORAGE_UNAVAILABLE"}
    begin.assert_not_called()
    prepare.assert_not_called()


@pytest.mark.parametrize("primary", [None, ValueError("ORIGINAL"), KeyboardInterrupt()])
def test_context_exit_unknown_is_sticky_and_cannot_replace_original_primary(primary):
    req = request()
    secondary = OSError("PRIVATE_EXIT")
    context = SimpleNamespace(
        __enter__=lambda: "opened",
        __exit__=Mock(side_effect=secondary),
    )
    expected = primary if primary is not None else secondary
    with pytest.raises(type(expected)) as caught:
        with boundary.managed_context(context, req.app.state):
            if primary is not None:
                raise primary
    assert caught.value is expected
    assert req.app.state.host_journal_cleanup_confirmed is False
