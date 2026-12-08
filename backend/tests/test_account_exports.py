"""Account statements preserve exact financial fields without executable inputs."""

import csv
import io
import json
from copy import deepcopy
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest

from laicai.execution import account_exports as exports
from laicai.execution import kernel, replay

AT = datetime(2026, 10, 11, tzinfo=UTC)


def statement():
    event = kernel.Event(
        "event-one",
        "synthetic_dividend",
        AT,
        AT,
        instrument_id="TEST:ACCOUNT",
        claim_id="claim-one",
        cash=Decimal("180.123456789012"),
        receivable=Decimal("200.123456789012"),
        payable=Decimal("20"),
        realized_pnl=Decimal("-1.123456789012"),
        reason="=dangerous formula",
    )
    account = kernel.Account("account-one", "CNY", Decimal("100000"), AT, events=(event,))
    summary = dict.fromkeys(exports.ACCOUNT_FIELDS, "fixture")
    summary.update(
        id=account.account_id,
        role="strategy",
        instrument_id="TEST:ACCOUNT",
        name="@malicious name",
        currency="CNY",
        data_mode="fixture",
        revision=1,
        created_at=replay.encode(AT),
        processed_at=replay.encode(AT),
        initial_cash="100000",
        desired_state="paused",
        archived=False,
        state_hash=replay.account_hash(account),
        binding_hash="b" * 64,
        orders=[],
        provider_payload={"password": "NEVER_EXPORT"},
    )
    fact = SimpleNamespace(
        id="a" * 64,
        sequence=1,
        operation="action",
        processed_at=AT,
        event_id="command-one",
        payload_hash="c" * 64,
        previous_hash="d" * 64,
        result_hash=summary["state_hash"],
        payload={
            "receipt": {
                "id": "e" * 64,
                "source_id": "synthetic-source",
                "input_hash": "f" * 64,
                "recorded_at": replay.encode(AT),
                "provider_payload": {"password": "NEVER_EXPORT"},
            },
            "action": {"raw_price": "NEVER_EXPORT"},
        },
        command_key="PRIVATE_TRANSPORT_KEY",
    )
    return summary, account, [fact]


def test_document_allowlists_all_sections_and_keeps_original_decimal_precision():
    summary, account, facts = statement()
    before = deepcopy(summary), deepcopy(facts)
    output = exports.document(summary, account, facts)
    assert output["contract"] == exports.CONTRACT
    assert output["export_kind"] == "account-ledger-statement"
    assert set(output["account"]) == set(exports.ACCOUNT_FIELDS)
    assert set(output["events"][0]) == {"sequence", *exports.EVENT_FIELDS}
    assert set(output["facts"][0]) == set(exports.FACT_FIELDS)
    assert set(output["source_refs"][0]) == set(exports.REF_FIELDS)
    assert output["balances"]["cash"] == "100180.123456789012"
    assert output["balances"]["realized_pnl"] == "-1.123456789012"
    assert output["balances"]["receivables"] == [
        {"claim_id": "claim-one", "amount": "200.123456789012"}
    ]
    assert output["balances"]["payables"] == [{"claim_id": "claim-one", "amount": "20"}]
    assert output["events"][0]["cash"] == "180.123456789012"
    assert output["source_refs"][0]["received_at"] == replay.encode(AT)
    assert "NEVER_EXPORT" not in str(output) and "PRIVATE_TRANSPORT_KEY" not in str(output)
    assert "provider_payload" not in str(output) and "raw_price" not in str(output)
    assert (summary, facts) == before
    fixed = {name: value for name, value in output.items() if name != "ledger_id"}
    assert output["ledger_id"] == replay.digest(fixed)
    assert exports.document(summary, account, facts) == output


def test_json_csv_share_identity_revision_clock_and_all_record_sections():
    output = exports.document(*statement())
    encoded = exports.render(output, "json")
    assert encoded.media_type == "application/json" and encoded.filename == "account-ledger.json"
    assert json.loads(encoded.content) == output
    assert exports.render(output, "json").content == encoded.content
    csv_file = exports.render(output)
    assert csv_file.content.startswith(b"\xef\xbb\xbf")
    assert csv_file.media_type == "text/csv" and csv_file.filename == "account-ledger.csv"
    rows = list(csv.DictReader(io.StringIO(csv_file.content.decode("utf-8-sig"))))
    assert [row["record_type"] for row in rows] == [
        "account",
        "position",
        "receivable",
        "payable",
        "event",
        "fact",
        "source_ref",
    ]
    for row in rows:
        assert row["account_id"] == "account-one" and row["account_revision"] == "1"
        assert row["ledger_id"] == output["ledger_id"]
        assert row["account_processed_at"] == replay.encode(AT)
        assert row["account_name"] == "'@malicious name"
    event = next(row for row in rows if row["record_type"] == "event")
    assert event["realized_pnl"] == "-1.123456789012"  # numeric, never apostrophe
    assert event["cash"] == "180.123456789012"
    assert event["reason"] == "'=dangerous formula"
    assert "NEVER_EXPORT" not in csv_file.content.decode("utf-8-sig")


@pytest.mark.parametrize("prefix", ["=", "+", "-", "@", "\t", "\r", "\n", "  =", "\ufeff+"])
def test_csv_text_formulas_are_escaped_without_losing_text(prefix):
    text = prefix + "123456789012.123456789012"
    assert exports._cell(text) == "'" + text


def test_empty_opening_still_has_account_record_and_full_csv_schema():
    summary, _, _ = statement()
    summary["revision"] = 0
    account = kernel.Account("account-one", "CNY", Decimal("100000"), AT)
    summary["state_hash"] = replay.account_hash(account)
    output = exports.document(summary, account, [])
    rows = list(csv.DictReader(io.StringIO(exports.render(output).content.decode("utf-8-sig"))))
    assert len(rows) == 1 and rows[0]["record_type"] == "account"
    assert rows[0]["cash"] == "100000"
    assert all(name in rows[0] for name in (*exports.EVENT_FIELDS, *exports.FACT_FIELDS))
    assert rows[0]["execution_price"] == ""  # not a fake zero fill
    assert output["events"] == output["orders"] == output["facts"] == output["source_refs"] == []


def test_source_refs_do_not_relabel_observation_time_as_provider_receipt():
    _, _, facts = statement()
    fact = facts[0]
    fact.operation = "submit"
    fact.payload = {
        "request": {"submitted_at": replay.encode(AT)},
        "provenance": {
            "snapshot_id": "e" * 64,
            "calendar_id": "f" * 64,
            "observation_id": "market-source-observation",
            "source_observed_at": replay.encode(AT),
            "source_secret": "NEVER_EXPORT",
        },
    }
    ref = exports._reference(fact)
    assert ref["snapshot_id"] == "e" * 64 and ref["calendar_id"] == "f" * 64
    assert ref["received_at"] is None
    assert "NEVER_EXPORT" not in str(ref)
    fact.operation, fact.payload = "confirm", {"receipt": None}
    assert exports._reference(fact) is None
    fact.operation, fact.payload = "resume", {"check_id": "a" * 64, "proof": {"secret": 1}}
    assert exports._reference(fact)["input_hash"] == "a" * 64
    fact.operation = "archive"
    assert exports._reference(fact) is None


def test_unsupported_format_is_not_silently_csv():
    with pytest.raises(ValueError, match="UNSUPPORTED_ACCOUNT_EXPORT_FORMAT"):
        exports.render(exports.document(*statement()), "xlsx")
