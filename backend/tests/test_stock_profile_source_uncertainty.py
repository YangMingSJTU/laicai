"""Pure public diagnostics and unknown-exit safety; never run a real source."""

import json
from datetime import UTC, datetime

import pytest
from safe_logging_support import safe_logs  # noqa: F401

from laicai.market import stock_profile_probe as probe
from laicai.market.providers import stock_profile_transport as transport

pytestmark = pytest.mark.usefixtures("safe_logs")
PRIVATE = "SYNTHETIC_PRIVATE_PROFILE_PROCESS_DETAILS"
NOW = datetime(2026, 10, 21, 1, tzinfo=UTC)


def unknown():
    return transport.StockProfileTransportError(
        "STOCK_PROFILE_CLEANUP_UNCONFIRMED",
        child_pid=12345,
        child_started_at=NOW,
    )


def output(capsys):
    captured = capsys.readouterr()
    assert PRIVATE not in captured.out + captured.err
    assert "12345" not in captured.out + captured.err
    assert NOW.isoformat() not in captured.out + captured.err
    assert "Traceback" not in captured.out + captured.err
    return json.loads(captured.out)


def test_probe_source_exit_unknown_has_only_closed_unconfirmed_output(monkeypatch, capsys):
    error = unknown()
    # Even mutated diagnostic attributes must not escape the unknown branch.
    error.source_stage = error.failure_kind = PRIVATE

    def failed():
        raise error

    monkeypatch.setattr(probe, "configure_safe_logging", lambda: None)
    monkeypatch.setattr(transport, "collect_bounded", failed)
    assert probe.main(["--once"]) == 3
    assert output(capsys) == {
        "status": "unconfirmed",
        "reason_code": "STOCK_PROFILE_CLEANUP_UNCONFIRMED",
    }


@pytest.mark.parametrize("pair", transport.FAILURE_EXIT_CODES)
def test_probe_accepts_only_reviewed_sdk_and_source_diagnostic_pairs(monkeypatch, capsys, pair):
    def failed():
        raise transport.StockProfileTransportError(
            "STOCK_PROFILE_SOURCE_UNAVAILABLE", source_stage=pair[0], failure_kind=pair[1]
        )

    monkeypatch.setattr(probe, "configure_safe_logging", lambda: None)
    monkeypatch.setattr(transport, "collect_bounded", failed)
    assert probe.main(["--once"]) == 1
    assert output(capsys) == {
        "status": "failed",
        "reason_code": "STOCK_PROFILE_PROBE_UNAVAILABLE",
        "source_stage": pair[0],
        "failure_kind": pair[1],
    }


@pytest.mark.parametrize("bad", [PRIVATE, [], {}, True, None])
def test_probe_revalidates_mutated_diagnostics_before_public_output(monkeypatch, capsys, bad):
    error = transport.StockProfileTransportError("STOCK_PROFILE_RESPONSE_INVALID")
    error.source_stage, error.failure_kind = bad, PRIVATE

    def failed():
        raise error

    monkeypatch.setattr(probe, "configure_safe_logging", lambda: None)
    monkeypatch.setattr(transport, "collect_bounded", failed)
    assert probe.main(["--once"]) == 1
    assert output(capsys) == {
        "status": "failed",
        "reason_code": "STOCK_PROFILE_PROBE_UNAVAILABLE",
    }


@pytest.mark.parametrize("pair", transport.FAILURE_EXIT_CODES)
def test_live_failure_recorder_keeps_closed_source_and_sdk_stages_without_io(pair):
    from test_stock_profile_source_live import _record_failure

    error = transport.StockProfileTransportError(
        "STOCK_PROFILE_SOURCE_UNAVAILABLE", source_stage=pair[0], failure_kind=pair[1]
    )
    result = {}
    _record_failure(error, lambda name, value: result.update({name: value}))
    assert result == {
        "stock_profile_failure_code": "STOCK_PROFILE_SOURCE_UNAVAILABLE",
        "stock_profile_failure_stage": pair[0],
        "stock_profile_failure_kind": pair[1],
    }
    assert PRIVATE not in json.dumps(result)


def test_future_live_source_unknown_is_recorded_as_unknown_and_rethrown(monkeypatch):
    import test_stock_profile_source_live as acceptance

    error = unknown()
    calls, result = [], {}

    def failed():
        calls.append("OFFLINE_DOUBLE_ONLY")
        raise error

    monkeypatch.setattr(acceptance, "collect_bounded", failed)
    with pytest.raises(transport.StockProfileTransportError) as caught:
        acceptance.test_exact_bounded_public_stock_profile(
            lambda name, value: result.update({name: value})
        )
    assert caught.value is error and calls == ["OFFLINE_DOUBLE_ONLY"]
    assert result == {
        "stock_profile_failure_code": "STOCK_PROFILE_CLEANUP_UNCONFIRMED",
        "stock_profile_failure_stage": "not_available",
        "stock_profile_failure_kind": "not_available",
    }
    assert "stock_profile_source_batch" not in result
    assert PRIVATE not in json.dumps(result) and "12345" not in json.dumps(result)


@pytest.mark.parametrize("bad", [PRIVATE, [], {}, True, None])
def test_live_failure_recorder_never_formats_unknown_codes_or_anchors(bad):
    from test_stock_profile_source_live import _record_failure

    error = unknown()
    error.code, error.source_stage, error.failure_kind = bad, [], PRIVATE
    result = {}
    _record_failure(error, lambda name, value: result.update({name: value}))
    assert result == {
        "stock_profile_failure_code": "STOCK_PROFILE_SOURCE_UNAVAILABLE",
        "stock_profile_failure_stage": "not_available",
        "stock_profile_failure_kind": "not_available",
    }
