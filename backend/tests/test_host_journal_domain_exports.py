"""Exact original renderer bytes and admitted metadata only; no SQL or services."""

import copy
import hashlib
from dataclasses import replace
from datetime import UTC, datetime
from unittest.mock import Mock

import pytest
from test_account_exports import statement
from test_comparison_exports import payload as comparison_payload

from laicai.execution import account_exports, comparison, comparison_exports, replay
from laicai.platform import host_journal_contract as c
from laicai.platform import host_journal_domain_exports as adapters
from laicai.research.predictions import export as prediction_export
from laicai.research.predictions import service as prediction_service

ACCOUNT = "00000000-0000-0000-0000-000000000001"
RELEASE = "00000000-0000-0000-0000-000000000002"
NOW = datetime(2026, 10, 27, 8, 9, 10, tzinfo=UTC)


def prediction():
    return {
        "report_context": "原公开context-token",
        "as_of": NOW.isoformat(),
        "unit": "price_return=ratio;weights=ratio",
        "record": {
            "id": "a" * 64,
            "release_id": RELEASE,
            "config_hash": "b" * 64,
            "instrument_id": "TEST:DOMAIN",
            "kind": "formal",
            "data_mode": "fixture",
            "start_date": "2026-10-26",
            "end_date": "2026-10-27",
            "direction": "up",
            "target_weight": "0.9999999999",
            "cash_weight": "0.0000000001",
            "status": "evaluated",
            "evaluation": {
                "id": "c" * 64,
                "version": 2,
                "realized_return": "0.000000000000001",
                "hit": True,
            },
            "use_review": None,
        },
    }


def ledger():
    summary, account, facts = statement()
    account = replace(account, account_id=ACCOUNT)
    summary = {
        **summary,
        "id": ACCOUNT,
        "release_id": RELEASE,
        "state_hash": replay.account_hash(account),
    }
    return account_exports.document(summary, account, facts)


def comparison_document():
    return {**comparison_payload(), "pair_id": "d" * 64}


CASES = {
    "prediction": (
        prediction,
        prediction_export.render,
        adapters.prediction_result,
        "prediction.prepare_export",
    ),
    "account": (ledger, account_exports.render, adapters.account_result, "account.prepare_export"),
    "comparison": (
        comparison_document,
        comparison_exports.render,
        adapters.comparison_result,
        "comparison.prepare_export",
    ),
}


def record(action, observed):
    start = c.Started(
        contract="host-journal-started/v1",
        root_id="1" * 32,
        occurrence_id="2" * 32,
        action=action,
        actor={"kind": "authenticated_single_user", "channel": "http"},
        object={"kind": "operation_attempt", "id": "2" * 32},
        before_version=None,
        context={
            "api_instance_id": ACCOUNT,
            "schema_revision": "0050_sensitive_access",
            "source_fingerprint": "a" * 64,
            "access_policy_fingerprint": "b" * 64,
        },
        occurred_at=NOW,
        recorded_at=NOW,
    )
    finish = c.Finished(
        contract="host-journal-finished/v1",
        root_id=start.root_id,
        occurrence_id=start.occurrence_id,
        started_sha256=c.digest(start),
        occurred_at=NOW,
        recorded_at=NOW,
        **observed,
    )
    return c.make_record(start, finish)


@pytest.mark.parametrize("name", list(CASES))
@pytest.mark.parametrize("format", ["json", "csv"])
def test_exact_original_renderer_body_is_preserved_with_thin_typed_business_identity(name, format):
    factory, render, adapter, action = CASES[name]
    payload = factory()
    before = copy.deepcopy(payload)
    body = render(payload, format).content
    observed = adapter(payload, body=body, format=format)
    value = record(action, observed)
    assert payload == before and value.finished.outcome == "prepared"
    assert value.finished.after_version is None and value.finished.source_refs == []
    assert observed["details"] == {
        "kind": "report_prepared",
        "format": format,
        "bytes": len(body),
        "sha256": hashlib.sha256(body).hexdigest(),
    }
    assert "balances" not in observed["object"] and "source_refs" not in observed["object"]
    assert "原公开context-token" not in c.canonical(observed).decode()
    if format == "csv":
        assert body.startswith(b"\xef\xbb\xbf") and body.endswith(b"\r\n")


@pytest.mark.parametrize("name", list(CASES))
@pytest.mark.parametrize("format", ["json", "csv"])
def test_mutated_actual_response_bytes_cannot_be_bound_to_unchanged_source(name, format):
    factory, render, adapter, _ = CASES[name]
    payload = factory()
    body = render(payload, format).content
    with pytest.raises(c.HostJournalRejected):
        adapter(payload, body=body + b" ", format=format)
    with pytest.raises(c.HostJournalRejected):
        adapter(payload, body=body[3:] if format == "csv" else b"{}", format=format)


@pytest.mark.parametrize("name", list(CASES))
@pytest.mark.parametrize("invalid", [True, "xml", None])
def test_no_format_is_guessed_and_nonbytes_are_not_coerced(name, invalid):
    factory, render, adapter, _ = CASES[name]
    payload = factory()
    body = render(payload, "json").content
    with pytest.raises(c.HostJournalRejected):
        adapter(payload, body=body, format=invalid)
    with pytest.raises(c.HostJournalRejected):
        adapter(payload, body=bytearray(body), format="json")


def test_prediction_keeps_context_service_ASCII_digest_and_exact_evaluation_snapshot():
    payload = prediction()
    result = adapters.prediction_result(
        payload, body=prediction_export.render(payload, "json").content, format="json"
    )
    obj = result["object"]
    assert obj["context_sha256"] == prediction_service.digest(payload["report_context"])
    assert obj["context_sha256"] != c.digest(payload["report_context"])
    assert obj["evaluation"] == {"id": "c" * 64, "version": 2}
    assert obj["config_hash"] == payload["record"]["config_hash"] and obj["as_of"].endswith(
        ".000000+00:00"
    )
    payload["record"]["evaluation"] = None
    none = adapters.prediction_result(
        payload, body=prediction_export.render(payload, "csv").content, format="csv"
    )
    assert none["object"]["evaluation"] is None


@pytest.mark.parametrize("version", [True, "2", 2.0, 0])
def test_fully_renderable_prediction_still_rejects_wrong_evaluation_reference_type(version):
    payload = prediction()
    payload["record"]["evaluation"]["version"] = version
    with pytest.raises(c.HostJournalRejected):
        adapters.prediction_result(
            payload, body=prediction_export.render(payload, "json").content, format="json"
        )


def test_ledger_uses_original_ASCII_content_id_and_rejects_resealed_UTF8_substitute():
    payload = ledger()
    original = {key: value for key, value in payload.items() if key != "ledger_id"}
    assert payload["ledger_id"] == replay.digest(original) and payload["ledger_id"] != c.digest(
        original
    )
    prepared = adapters.account_result(
        payload, body=account_exports.render(payload, "json").content, format="json"
    )
    assert (
        prepared["object"]["id"] == payload["ledger_id"]
        and prepared["object"]["account_id"] == ACCOUNT
    )
    payload["ledger_id"] = c.digest(original)
    with pytest.raises(c.HostJournalRejected):
        adapters.account_result(
            payload, body=account_exports.render(payload, "json").content, format="json"
        )


@pytest.mark.parametrize(
    "field,value",
    [("revision", True), ("id", "not-a-UUID"), ("role", "benchmark"), ("data_mode", "real")],
)
def test_rehashed_ledger_cannot_relabel_unadmitted_account_domain(field, value):
    payload = ledger()
    payload["account"][field] = value
    payload["ledger_id"] = replay.digest(
        {key: value for key, value in payload.items() if key != "ledger_id"}
    )
    with pytest.raises(c.HostJournalRejected):
        adapters.account_result(
            payload, body=account_exports.render(payload, "json").content, format="json"
        )


def test_comparison_object_uses_fixed_actual_range_and_no_URL_account_or_invented_version():
    payload = comparison_document()
    selected = comparison.select_range(
        payload, start_at=payload["end_at"], end_at=payload["end_at"]
    )
    result = adapters.comparison_result(
        selected, body=comparison_exports.render(selected, "csv").content, format="csv"
    )
    assert result["object"] == {
        "kind": "comparison_report",
        "id": selected["report_id"],
        "pair_id": selected["pair_id"],
        "data_mode": selected["data_mode"],
        **{
            key: c.utc_text(selected[key])
            for key in ("start_at", "end_at", "known_at", "published_at")
        },
    }
    assert result["after_version"] is None and "account_id" not in result["object"]
    with pytest.raises(c.HostJournalRejected):
        adapters.comparison_result(
            selected, body=comparison_exports.render(payload, "csv").content, format="csv"
        )


@pytest.mark.parametrize("name", list(CASES))
def test_private_extra_top_fields_and_formatter_failures_have_fixed_library_error(
    name, monkeypatch
):
    factory, render, adapter, _ = CASES[name]
    payload = factory()
    bad = {**payload, "password": "SYNTHETIC_PRIVATE"}
    with pytest.raises(c.HostJournalRejected) as caught:
        adapter(bad, body=b"source", format="json")
    assert str(caught.value) == "HOST_JOURNAL_INVALID" and caught.value.__context__ is None
    module = {
        "prediction": prediction_export,
        "account": account_exports,
        "comparison": comparison_exports,
    }[name]
    error = ValueError("SYNTHETIC_PRIVATE")
    error.cleanup_confirmed = False
    monkeypatch.setattr(module, "render", Mock(side_effect=error))
    with pytest.raises(c.HostJournalRejected) as caught:
        adapter(payload, body=b"source", format="json")
    assert str(caught.value) == "HOST_JOURNAL_INVALID" and caught.value.cleanup_confirmed is False
