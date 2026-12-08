"""Closed SDK phase diagnostics; no external provider or credential IO."""

import json
import sys
from types import SimpleNamespace

import pytest
from test_stock_profile_transport import process as process

from laicai.market import stock_profile_probe as probe
from laicai.market.providers import _stock_profiles_child as child
from laicai.market.providers import stock_profile_transport as transport

PRIVATE = "PRIVATE_STOCK_SOURCE_DIAGNOSTIC_CANARY"


@pytest.mark.parametrize("pair,exitcode", transport.SDK_EXIT_CODES.items())
def test_only_finite_exitcode_maps_are_exported_without_reading_source_output(
    process, pair, exitcode
):
    process.cls.exitcode, process.cls.output = exitcode, PRIVATE.encode()
    with pytest.raises(transport.StockProfileTransportError) as caught:
        transport._run_child()
    assert str(caught.value) == "STOCK_PROFILE_SOURCE_UNAVAILABLE"
    assert (caught.value.source_stage, caught.value.failure_kind) == pair
    assert process.captured["stdout"].closed


@pytest.mark.parametrize("pair,exitcode", transport.SOURCE_EXIT_CODES.items())
def test_non_sdk_failures_use_only_closed_stage_and_kind(process, pair, exitcode):
    process.cls.exitcode, process.cls.output = exitcode, PRIVATE.encode()
    with pytest.raises(transport.StockProfileTransportError) as caught:
        transport._run_child()
    assert caught.value.code == (
        "STOCK_PROFILE_TIMEOUT"
        if pair == ("runtime", "timeout")
        else "STOCK_PROFILE_SOURCE_UNAVAILABLE"
    )
    assert (caught.value.source_stage, caught.value.failure_kind) == pair
    assert PRIVATE not in repr(caught.value)


def test_all_diagnostic_exitcodes_are_unique_and_sdk_wire_stays_unchanged():
    assert len(transport.SDK_EXIT_CODES) == 25
    assert tuple(transport.SDK_EXIT_CODES.values()) == tuple(range(10, 35))
    assert len(set(transport.FAILURE_EXIT_CODES.values())) == len(transport.FAILURE_EXIT_CODES)
    assert transport.SOURCE_EXIT_CODES[("bootstrap", "import_failed")] == 61


@pytest.mark.parametrize("stage", tuple(child.URLS))
@pytest.mark.parametrize(
    "safe_message,kind",
    [
        ("STOCK_PROFILE_NETWORK_UNAVAILABLE", "network_unavailable"),
        ("STOCK_PROFILE_RESPONSE_REJECTED", "response_rejected"),
        ("STOCK_PROFILE_REDIRECT_REJECTED", "response_rejected"),
        ("STOCK_PROFILE_RESPONSE_TOO_LARGE", "response_too_large"),
        (PRIVATE, "call_failed"),
    ],
)
def test_each_sse_stage_has_static_categories_without_remote_error_text(stage, safe_message, kind):
    from datetime import UTC, datetime

    called = []

    def fetch(url, **_kwargs):
        called.append(url)
        if url == child.URLS[stage]:
            raise ValueError(safe_message)
        return b"{}"

    with pytest.raises(child.SourceCollectionRejected) as caught:
        child.collect_documents(fetch=fetch, clock=lambda: datetime(2026, 10, 21, tzinfo=UTC))
    assert caught.value.exit_code == transport.SOURCE_EXIT_CODES[(stage, kind)]
    assert PRIVATE not in str(caught.value)
    assert called[-1] == child.URLS[stage]


@pytest.mark.parametrize("pair,exitcode", transport.SOURCE_EXIT_CODES.items())
def test_child_emits_only_static_non_sdk_exitcode(monkeypatch, capsys, pair, exitcode):
    def rejected():
        print(PRIVATE)
        print(PRIVATE, file=sys.stderr)
        raise child.SourceCollectionRejected(*pair)

    monkeypatch.setattr(child.sys, "argv", ["reader.py"])
    monkeypatch.setattr(child, "collect_documents", rejected)
    assert child.main() == exitcode
    captured = capsys.readouterr()
    assert captured.out == captured.err == ""


@pytest.mark.parametrize("failure", ["dependency_import", "payload_parse"])
def test_main_distinguishes_local_import_and_payload_parse_without_exception_text(
    monkeypatch, capsys, failure
):
    from datetime import UTC, datetime

    from laicai.market.providers import stock_profiles as parser

    monkeypatch.setattr(child.sys, "argv", ["reader.py"])
    collect = []

    def documents():
        collect.append("OFFLINE_DOUBLE")
        return {}, datetime(2026, 10, 21, tzinfo=UTC)

    monkeypatch.setattr(child, "collect_documents", documents)
    if failure == "dependency_import":
        monkeypatch.setitem(sys.modules, "laicai.market.providers.stock_profiles", None)
        expected = transport.SOURCE_EXIT_CODES[("bootstrap", "import_failed")]
    else:

        def reject(*_args, **_kwargs):
            raise ValueError(PRIVATE)

        monkeypatch.setattr(parser, "parse_stock_profile", reject)
        expected = transport.SOURCE_EXIT_CODES[("parse", "payload_invalid")]
    assert child.main() == expected
    assert len(collect) == (failure == "payload_parse")
    captured = capsys.readouterr()
    assert captured.out == captured.err == ""


@pytest.mark.parametrize("code", [f"100020{index:02d}" for index in range(1, 9)])
def test_installed_sdk_transport_errors_never_become_a_claim_about_remote_service(code):
    result = SimpleNamespace(error_code=code, error_msg=PRIVATE)
    with pytest.raises(child.SdkCollectionRejected) as caught:
        child._sdk_call("login", lambda: result)
    assert (
        caught.value.exit_code == transport.SDK_EXIT_CODES[("login", "client_transport_rejected")]
    )
    assert PRIVATE not in str(caught.value)


@pytest.mark.parametrize(
    "case,kind",
    [
        ("empty", "client_transport_rejected"),
        ("service", "service_rejected"),
        ("fields", "fields_mismatch"),
        ("throws", "call_failed"),
    ],
)
def test_sdk_response_shape_and_call_errors_have_closed_categories(case, kind):
    def operation():
        if case == "throws":
            raise RuntimeError(PRIVATE)
        if case == "empty":
            return None
        return SimpleNamespace(error_code=PRIVATE if case == "service" else "0", fields=[PRIVATE])

    with pytest.raises(child.SdkCollectionRejected) as caught:
        child._sdk_call("basic", operation, fields=child.BASIC_FIELDS)
    assert caught.value.exit_code == transport.SDK_EXIT_CODES[("basic", kind)]
    assert PRIVATE not in str(caught.value)


def test_invalid_diagnostic_pair_cannot_export_untrusted_values():
    error = transport.StockProfileTransportError(
        "STOCK_PROFILE_SOURCE_UNAVAILABLE",
        source_stage=PRIVATE,
        failure_kind=PRIVATE,
    )
    assert error.source_stage is error.failure_kind is None
    with pytest.raises(ValueError, match="^STOCK_PROFILE_SDK_UNAVAILABLE$"):
        child.SdkCollectionRejected(PRIVATE, PRIVATE)


@pytest.mark.parametrize("pair,exitcode", transport.SDK_EXIT_CODES.items())
def test_child_only_returns_the_static_phase_exitcode_with_no_source_prints(
    monkeypatch, capsys, pair, exitcode
):
    def rejected():
        print(PRIVATE)
        print(PRIVATE, file=sys.stderr)
        raise child.SdkCollectionRejected(*pair)

    monkeypatch.setattr(child.sys, "argv", ["reader.py"])
    monkeypatch.setattr(child, "collect_documents", rejected)
    assert child.main() == exitcode
    captured = capsys.readouterr()
    assert captured.out == captured.err == ""


def test_probe_can_report_known_sdk_stage_but_not_raw_code_or_error_message(monkeypatch, capsys):
    def rejected():
        raise transport.StockProfileTransportError(
            "STOCK_PROFILE_SOURCE_UNAVAILABLE",
            source_stage="quote",
            failure_kind="fields_mismatch",
        )

    monkeypatch.setattr(probe, "configure_safe_logging", lambda: None)
    monkeypatch.setattr(transport, "collect_bounded", rejected)
    assert probe.main(["--once"]) == 1
    assert json.loads(capsys.readouterr().out) == {
        "status": "failed",
        "reason_code": "STOCK_PROFILE_PROBE_UNAVAILABLE",
        "source_stage": "quote",
        "failure_kind": "fields_mismatch",
    }


def test_probe_dependency_import_failure_still_has_static_fallback(monkeypatch, capsys):
    monkeypatch.setattr(probe, "configure_safe_logging", lambda: None)
    monkeypatch.setitem(sys.modules, "laicai.market.providers.stock_profile_transport", None)
    assert probe.main(["--once"]) == 1
    assert json.loads(capsys.readouterr().out) == {
        "status": "failed",
        "reason_code": "STOCK_PROFILE_PROBE_UNAVAILABLE",
    }


@pytest.mark.parametrize("pair", [None, ("profit", "fields_mismatch")])
def test_future_opt_in_failure_records_available_closed_diagnostics_without_recollecting(pair):
    from test_stock_profile_source_live import _record_failure

    error = transport.StockProfileTransportError(
        "STOCK_PROFILE_SOURCE_UNAVAILABLE",
        source_stage=None if pair is None else pair[0],
        failure_kind=None if pair is None else pair[1],
    )
    properties = {}
    _record_failure(error, lambda name, value: properties.update({name: value}))
    assert properties == {
        "stock_profile_failure_code": "STOCK_PROFILE_SOURCE_UNAVAILABLE",
        "stock_profile_failure_stage": "not_available" if pair is None else pair[0],
        "stock_profile_failure_kind": "not_available" if pair is None else pair[1],
    }


def test_future_opt_in_failure_properties_cannot_contain_arbitrary_error_values():
    from test_stock_profile_source_live import _record_failure

    error = transport.StockProfileTransportError(PRIVATE)
    error.source_stage = error.failure_kind = PRIVATE
    properties = {}
    _record_failure(error, lambda name, value: properties.update({name: value}))
    assert PRIVATE not in json.dumps(properties)
    assert set(properties.values()) == {"STOCK_PROFILE_RESPONSE_INVALID", "not_available"}


def test_future_live_test_keeps_failure_red_after_recording_static_diagnostics(monkeypatch):
    import test_stock_profile_source_live as acceptance

    error = transport.StockProfileTransportError(
        "STOCK_PROFILE_SOURCE_UNAVAILABLE", source_stage="quote", failure_kind="rows_invalid"
    )
    source_calls, properties = [], {}

    def rejected():
        source_calls.append("OFFLINE_UNIT_DOUBLE_ONLY")
        raise error

    monkeypatch.setattr(acceptance, "collect_bounded", rejected)
    with pytest.raises(transport.StockProfileTransportError) as caught:
        acceptance.test_exact_bounded_public_stock_profile(
            lambda name, value: properties.update({name: value})
        )
    assert caught.value is error
    assert source_calls == ["OFFLINE_UNIT_DOUBLE_ONLY"]
    assert properties["stock_profile_failure_stage"] == "quote"
    assert properties["stock_profile_failure_kind"] == "rows_invalid"
    assert "stock_profile_source_batch" not in properties
