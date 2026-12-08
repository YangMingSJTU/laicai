"""Synthetic closed-DTO unit cases, never an actual real-source positive chain."""

import copy
import json
from dataclasses import replace
from datetime import timedelta
from decimal import localcontext

import pytest
from real_finance_packet_test_inputs import (
    RECEIVED,
    synthetic_calendar_receipt,
    synthetic_closed_inputs,
)

from laicai.execution import real_finance_packet_contract as packet
from laicai.execution import real_session_close_projection as close
from laicai.market import calendar_receipt_contract as calendar_capture
from laicai.market.collection import calendar_for_capture
from laicai.research.pipeline import digest


@pytest.fixture
def inputs():
    original = synthetic_closed_inputs()
    projection = close.build_projection(**original)
    publication = {
        "id": digest(
            {
                "input_hash": projection.snapshot.input_hash,
                "instrument": "XSHG:510300",
                "kind": "backfill",
            }
        ),
        "sequence": 41,
        "instrument_id": "XSHG:510300",
        "strategy_version_id": original["source_strategy"]["id"],
        "snapshot_id": projection.snapshot.id,
        "input_hash": projection.snapshot.input_hash,
        "decision_date": projection.snapshot.decision_date,
        "observed_at": RECEIVED + timedelta(seconds=1),
        "kind": "backfill",
        "status": "bullish",
        "reason_code": None,
        "ma5": "119.00000000000000000000",
        "ma20": "111.50000000000000000000",
        "run_id": "TEST:closed-dto-parser-only",
        "attempt": 1,
        "revises_id": None,
    }
    return {
        "database_identity": {
            "database": "laicai_test_packet_unit",
            "oid": 17001,
            "owner": "laicai_test_operator",
            "owner_oid": 17002,
            "marker": "TEST:unit-metadata-only-not-an-actual-database",
            "system_identifier": "7410000000000000001",
        },
        "view_context": f"v1:{projection.snapshot.id}:none:41",
        "source_strategy": {
            **original["source_strategy"],
            "parameters": {"fast_period": 5, "slow_period": 20, "price_basis": "unadjusted"},
            "output_type": "trend_observation",
        },
        "publication": publication,
        "projection": projection,
        "calendar_receipt": synthetic_calendar_receipt(),
    }


def test_candidate_is_blocked_and_originals_stay_exact(inputs):
    before = copy.deepcopy(inputs)
    value = packet.build_candidate(**inputs)
    assert inputs == before
    assert value.purpose == "candidate_only" and value.blockers == packet.BLOCKERS
    assert value.close_projection == inputs["projection"]
    assert value.source_publication.run_id == "TEST:closed-dto-parser-only"
    assert value.use_limits.financial_use == "not_approved_by_packet"
    assert value.use_limits.derived_business_export == "not_granted_by_packet"
    assert value.contract == "real-finance-review-candidate/v2"
    assert len(value.blockers) == 5
    assert value.original_availability.calendar_source_receipt == "included_exact_original_receipt"
    assert value.calendar_receipt.payload == inputs["calendar_receipt"]["payload"]
    assert not {
        "approval",
        "approved_at",
        "opens_at",
        "tradable",
        "actions",
        "read_at",
        "created_at",
    }.intersection(packet.Candidate.model_fields)


def test_hash_is_fixed_input_only_and_raw_receipt_changes_are_bound(inputs):
    first = packet.build_candidate(**inputs)
    second = packet.build_candidate(**copy.deepcopy(inputs))
    assert packet.candidate_id(first) == packet.candidate_id(second)
    assert packet.decode_candidate(packet.candidate_bytes(first)) == first
    changed = first.model_dump(mode="json")
    changed["database_identity"]["marker"] = "TEST:new-source-database-identity"
    assert packet.candidate_id(changed) != packet.candidate_id(first)
    source = synthetic_closed_inputs()
    source["ordered_bars"][0][1]["raw_hash"] = "a" * 64
    inputs["projection"] = close.build_projection(**source)
    assert packet.candidate_id(packet.build_candidate(**inputs)) != packet.candidate_id(first)


def test_ambient_decimal_context_does_not_change_original_seal_or_content_id(inputs):
    expected = packet.build_candidate(**inputs)
    with localcontext() as decimal_context:
        decimal_context.prec = 1
        actual = packet.candidate_id(packet.build_candidate(**inputs))
        assert actual == packet.candidate_id(expected)


@pytest.mark.parametrize(
    "context,snapshot",
    [
        (None, "a" * 64),
        ("", "a" * 64),
        ("latest", "a" * 64),
        (f"v1:{'a' * 64}:none:0", "a" * 64),
        (f"v1:{'a' * 64}:none:01", "a" * 64),
        (f"v1:{'a' * 64}:none:{2**63}", "a" * 64),
        (f"v1:{'a' * 64}:none:1", "b" * 64),
        (f"v1:{'a' * 64}:none:1\n", "a" * 64),
    ],
)
def test_explicit_context_only_no_latest_or_cross_snapshot(context, snapshot):
    with pytest.raises(packet.PacketRejected):
        packet.fixed_selection(context, snapshot)


@pytest.mark.parametrize(
    "location,key,value",
    [
        ("", "purpose", "approved"),
        ("", "read_at", "2026-10-25T01:00:00Z"),
        ("", "blockers", []),
        ("database_identity", "oid", True),
        ("database_identity", "system_identifier", "18446744073709551616"),
        ("database_identity", "system_identifier", 7410000000000000001),
        ("selection", "watermark", 40),
        ("source_strategy", "code_hash", "f" * 64),
        ("source_publication", "status", "unavailable"),
        ("source_publication", "sequence", 42),
        ("source_publication", "ma5", 119.0),
        ("source_publication", "ma5", "1000000000000000000"),
        ("source_publication", "ma20", "0.000000000000000000001"),
        ("source_publication", "observed_at", "2020-01-01T00:00:00Z"),
        ("original_availability", "market_raw_response", "available"),
        ("original_availability", "calendar_source_receipt", "as_of_is_receipt"),
        ("proposed_opportunity", "opening_price", "4.00"),
        ("use_limits", "financial_use", "approved"),
    ],
)
def test_closed_candidate_rejects_unbound_fields_units_permission_and_clocks(
    inputs, location, key, value
):
    raw = packet.build_candidate(**inputs).model_dump(mode="json")
    target = raw if not location else raw[location]
    target[key] = value
    with pytest.raises(packet.PacketRejected):
        packet.admit_candidate(raw)


@pytest.mark.parametrize(
    "location", ["", "database_identity", "source_publication", "use_limits", "calendar_receipt"]
)
def test_missing_fields_and_model_copy_extras_do_not_silently_disappear(inputs, location):
    good = packet.build_candidate(**inputs)
    raw = good.model_dump(mode="json")
    target = raw if not location else raw[location]
    target.pop(next(iter(target)))
    with pytest.raises(packet.PacketRejected):
        packet.admit_candidate(raw)
    extra = (
        good.model_copy(update={"approval": True})
        if not location
        else good.model_copy(
            update={location: getattr(good, location).model_copy(update={"approval": True})}
        )
    )
    with pytest.raises(packet.PacketRejected):
        packet.admit_candidate(extra)


@pytest.mark.parametrize("raw", [b"", b"\xff", b'{"a":NaN}', b'{"a":1,"a":2}'])
def test_json_decoder_is_closed(raw):
    with pytest.raises(packet.PacketRejected):
        packet.decode_candidate(raw)


def test_explicit_original_strategy_is_bound_without_current_code_hash_substitution(inputs):
    original = synthetic_closed_inputs()
    original["source_strategy"]["code_hash"] = "b" * 64
    original["snapshot"]["input_hash"] = digest(
        {
            "bars": [bar["id"] for _, bar in original["ordered_bars"]],
            "calendar": original["sealed_calendar"]["id"],
            "strategy": original["source_strategy"]["id"],
            "strategy_code": "b" * 64,
            "decision_date": original["snapshot"]["decision_date"],
        }
    )
    original["snapshot"]["id"] = digest(
        {"input_hash": original["snapshot"]["input_hash"], "cutoff": original["snapshot"]["cutoff"]}
    )
    projection = close.build_projection(**original)
    inputs["projection"] = projection
    inputs["view_context"] = f"v1:{projection.snapshot.id}:none:41"
    inputs["source_strategy"]["code_hash"] = "b" * 64
    inputs["publication"].update(
        snapshot_id=projection.snapshot.id, input_hash=projection.snapshot.input_hash
    )
    inputs["publication"]["id"] = digest(
        {
            "input_hash": projection.snapshot.input_hash,
            "instrument": "XSHG:510300",
            "kind": "backfill",
        }
    )
    assert packet.build_candidate(**inputs).source_strategy.code_hash == "b" * 64


def test_payload_cap_and_duplicate_hidden_tail_are_not_truncated(inputs, monkeypatch):
    good = packet.build_candidate(**inputs)
    monkeypatch.setattr(packet, "MAX_BYTES", len(packet.candidate_bytes(good)) - 1)
    with pytest.raises(packet.PacketRejected):
        packet.candidate_bytes(good)
    assert json.loads(close.canonical_bytes(inputs["projection"]))["rows"][-1]["position"] == 20


def test_v1_and_missing_receipt_are_not_supported_by_the_current_contract(inputs):
    raw = packet.build_candidate(**inputs).model_dump(mode="json")
    raw["contract"] = "real-finance-review-candidate/v1"
    with pytest.raises(packet.PacketRejected):
        packet.admit_candidate(raw)
    raw["contract"] = packet.CONTRACT
    del raw["calendar_receipt"]
    with pytest.raises(packet.PacketRejected):
        packet.admit_candidate(raw)


def test_registered_clock_is_hashed_but_need_not_precede_snapshot_cutoff(inputs):
    first = packet.build_candidate(**inputs)
    changed = copy.deepcopy(inputs)
    changed["calendar_receipt"]["registered_at"] = RECEIVED + timedelta(days=1)
    second = packet.build_candidate(**changed)
    assert second.calendar_receipt.registered_at > second.close_projection.snapshot.cutoff
    assert second.calendar_receipt.id == first.calendar_receipt.id
    assert second.calendar_receipt.payload == first.calendar_receipt.payload
    assert packet.candidate_id(second) != packet.candidate_id(first)
    assert packet.candidate_id(second) == packet.candidate_id(packet.build_candidate(**changed))
    assert second.purpose == "candidate_only" and len(second.blockers) == 5
    assert second.use_limits.financial_use == "not_approved_by_packet"


@pytest.mark.parametrize(
    "field,value",
    [
        ("id", "0" * 64),
        ("calendar_snapshot_id", "0" * 64),
        ("registered_at", "2026-10-25T00:58:59Z"),
        ("registered_at", "2026-10-25T08:59:00+08:00"),
        ("registered_at", "2026-10-25T00:59:00"),
        ("registered_at", 1792889940),
        ("registered_at", True),
        ("payload", {}),
        ("payload", []),
    ],
)
def test_receipt_identity_utc_clock_and_closed_payload_are_required(inputs, field, value):
    raw = packet.build_candidate(**inputs).model_dump(mode="json")
    raw["calendar_receipt"][field] = value
    with pytest.raises(packet.PacketRejected):
        packet.admit_candidate(raw)


@pytest.mark.parametrize(
    "field,value",
    [
        ("contract", "other"),
        ("evidence_level", "upstream_wire_response"),
        ("operation", "bars"),
        ("stdout_bytes", True),
        ("stdout_bytes", 2 * 1024 * 1024 + 1),
        ("stdout_sha256", "0" * 64),
        ("metadata_sha256", "0" * 64),
        ("stdout_base64", "not base64"),
        ("approved", True),
    ],
)
def test_retained_sdk_stdout_is_completely_readmitted(inputs, field, value):
    raw = packet.build_candidate(**inputs).model_dump(mode="json")
    raw["calendar_receipt"]["payload"][field] = value
    with pytest.raises(packet.PacketRejected):
        packet.admit_candidate(raw)


def test_a_new_valid_capture_with_identical_dates_cannot_attach_to_the_old_calendar(inputs):
    changed = copy.deepcopy(inputs)
    capture = calendar_capture.capture_from_payload(changed["calendar_receipt"]["payload"])
    metadata = calendar_capture.capture_metadata(capture)
    metadata["basic"][0]["code_name"] = "TEST: different synthetic metadata frame"
    newer = replace(capture, stdout=calendar_capture.canonical_bytes(metadata))
    calendar = calendar_for_capture(newer)
    changed["calendar_receipt"].update(
        id=calendar_capture.capture_id(newer),
        calendar_snapshot_id=digest({"mode": "real", **calendar.model_dump(mode="json")}),
        payload=calendar_capture.capture_payload(newer),
    )
    assert calendar.sessions == calendar_for_capture(capture).sessions
    assert changed["calendar_receipt"]["calendar_snapshot_id"] != inputs["projection"].calendar.id
    with pytest.raises(packet.PacketRejected):
        packet.build_candidate(**changed)


@pytest.mark.parametrize(
    "admit", [packet.admit_candidate, packet.candidate_bytes, packet.candidate_id]
)
def test_shallow_receipt_payload_model_copy_does_not_bypass_capture_recomputation(inputs, admit):
    value = packet.build_candidate(**inputs)
    receipt = value.calendar_receipt.model_copy(
        update={"payload": {**value.calendar_receipt.payload, "stdout_sha256": "0" * 64}}
    )
    with pytest.raises(packet.PacketRejected):
        admit(value.model_copy(update={"calendar_receipt": receipt}))


def test_duplicate_nested_registration_clock_is_rejected(inputs):
    raw = packet.candidate_bytes(packet.build_candidate(**inputs))
    duplicate = raw.replace(
        b'"registered_at":', b'"registered_at":"2026-10-25T00:59:00Z","registered_at":', 1
    )
    with pytest.raises(packet.PacketRejected):
        packet.decode_candidate(duplicate)


def test_synthetic_projection_helper_stays_separate_from_receipt_arguments():
    original = synthetic_closed_inputs()
    assert set(original) == {
        "snapshot",
        "ordered_bars",
        "sealed_calendar",
        "subject",
        "source_strategy",
    }
    receipt = synthetic_calendar_receipt()
    assert set(receipt) == {"id", "calendar_snapshot_id", "registered_at", "payload"}
    assert receipt["calendar_snapshot_id"] == original["sealed_calendar"]["id"]
    captured = calendar_capture.capture_metadata(
        calendar_capture.capture_from_payload(receipt["payload"])
    )
    assert captured["basic"][0]["code_name"].startswith("TEST:")
