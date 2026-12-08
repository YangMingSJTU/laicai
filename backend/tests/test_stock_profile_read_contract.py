"""Display-fact age and latest source checks are distinct, closed timelines."""

from copy import deepcopy
from datetime import timedelta

import pytest
from test_stock_profile_contract import NOW, parse

from laicai.market.stock_profile_contract import StockProfileRejected
from laicai.market.stock_profile_facts import (
    admit,
    evidence_digest,
    receipt_id,
    semantic_digest,
)
from laicai.market.stock_profile_read_contract import (
    EMPTY_QUALITY,
    EVIDENCE_PATHS,
    REAL_QUALITY,
    SOURCE_IDS,
    StockProfileRead,
    admit_read,
    empty_profile,
    evidence_items,
    project_profile,
    rebuild_receipt,
)


def later_batch(original=None, *, minutes=1, changed=False, changed_hash=True):
    original = original or parse()
    value = original.model_dump(mode="json")
    delta = timedelta(minutes=minutes)
    value["received_at"] = original.received_at + delta
    for section, name in EVIDENCE_PATHS:
        evidence = getattr(getattr(original, section), name)
        value[section][name]["received_at"] = evidence.received_at + delta
    if changed:
        value["financials"]["net_profit"]["value"] = "46033330567.780000"
    if changed_hash:
        value["quote"]["evidence"]["body_sha256"] = "f" * 64
    return admit(value, now=NOW + delta)


def read_value(original=None, latest=None):
    original = original or parse()
    latest = latest or original
    return {
        "contract": "stock-profile-read/v3",
        "current_source_contract": "stock-profile/v3",
        "instrument_id": original.instrument_id,
        "data_mode": "real",
        "quality": dict(REAL_QUALITY),
        "profile": project_profile(original, semantic_digest(original)),
        "latest_receipt": {
            "receipt_id": receipt_id(latest),
            "received_at": latest.model_dump(mode="json")["received_at"],
            "evidence_digest": evidence_digest(latest),
            "evidence": [item.model_dump(mode="json") for item in evidence_items(latest)],
        },
    }


def test_semantic_digest_preserves_facts_but_not_response_envelope_or_receipts():
    original = parse()
    later = later_batch(original)
    assert semantic_digest(original) == semantic_digest(later)
    assert evidence_digest(original) != evidence_digest(later)
    assert receipt_id(original) != receipt_id(later)
    assert semantic_digest(original) != semantic_digest(later_batch(original, changed=True))
    assert semantic_digest(original) == semantic_digest(original)
    assert len(receipt_id(original)) == 64


@pytest.mark.parametrize("helper", [semantic_digest, receipt_id])
def test_digest_helpers_revalidate_constructed_or_copied_instances(helper):
    with pytest.raises(StockProfileRejected):
        helper(parse().model_copy(update={"instrument_id": "XSHG:510300"}))


def test_latest_receipt_rebuilds_exact_batch_without_rewriting_first_snapshot():
    original = parse()
    latest = later_batch(original)
    value = read_value(original, latest)
    admitted = admit_read(value, now=NOW + timedelta(hours=1))
    assert admitted.model_dump(mode="json") == value
    assert admitted.profile.received_at == original.received_at
    assert admitted.latest_receipt.received_at == latest.received_at
    assert tuple(item.source_id for item in admitted.latest_receipt.evidence) == SOURCE_IDS
    assert rebuild_receipt(admitted.profile, admitted.latest_receipt) == latest
    assert admitted.profile.quote.evidence.body_sha256 != (
        admitted.latest_receipt.evidence[3].body_sha256
    )


def test_empty_is_closed_honest_unavailable_without_global_as_of_or_fake_values():
    value = empty_profile()
    assert set(value) == {
        "contract",
        "current_source_contract",
        "instrument_id",
        "data_mode",
        "quality",
        "profile",
        "latest_receipt",
    }
    assert value["data_mode"] == "unavailable" and value["quality"] == EMPTY_QUALITY
    assert value["profile"] is value["latest_receipt"] is None
    assert admit_read(value, now=NOW).model_dump(mode="json") == value


@pytest.mark.parametrize("empty", [False, True])
@pytest.mark.parametrize("source", [None, "stock-profile/v1", "stock-profile/v2"])
def test_current_source_generation_is_required_even_without_facts(empty, source):
    value = empty_profile() if empty else read_value()
    if source is None:
        value.pop("current_source_contract")
    else:
        value["current_source_contract"] = source
    with pytest.raises(StockProfileRejected, match="STOCK_PROFILE_READ_INVALID"):
        admit_read(value, now=NOW)


@pytest.mark.parametrize(
    "change",
    [
        {"contract": "stock-profile/v1"},
        {"instrument_id": "XSHG:510300"},
        {"as_of": "2026-10-20"},
        {"checked_at": NOW},
        {"simulation_allowed": True},
        {"data_mode": "fixture"},
        {"profile": None},
        {"latest_receipt": None},
        {
            "quality": {
                "status": "available",
                "reason_code": "STOCK_DISPLAY_PROFILE",
                "reason": "ok",
            }
        },
    ],
)
def test_real_envelope_rejects_widening_missing_timelines_or_false_quality(change):
    value = read_value()
    value.update(change)
    with pytest.raises(StockProfileRejected, match="^STOCK_PROFILE_READ_INVALID$"):
        admit_read(value, now=NOW)


@pytest.mark.parametrize("field", ["snapshot_id", "instrument_id", "currency", "data_mode"])
def test_profile_identity_or_semantic_reference_cannot_be_relabelled(field):
    value = read_value()
    value["profile"][field] = "a" * 64 if field == "snapshot_id" else "invalid"
    with pytest.raises(StockProfileRejected):
        admit_read(value, now=NOW)


@pytest.mark.parametrize("field", ["receipt_id", "evidence_digest"])
def test_current_receipt_digest_must_rebuild_from_original_facts_and_new_evidence(field):
    value = read_value(parse(), later_batch())
    value["latest_receipt"][field] = "a" * 64
    with pytest.raises(StockProfileRejected):
        admit_read(value, now=NOW + timedelta(hours=1))


@pytest.mark.parametrize("index", range(7))
def test_each_current_evidence_is_bound_to_the_receipt_digest(index):
    value = read_value()
    value["latest_receipt"]["evidence"][index]["body_sha256"] = "a" * 64
    with pytest.raises(StockProfileRejected):
        admit_read(value, now=NOW)


@pytest.mark.parametrize("case", ["missing", "extra", "duplicate", "reordered", "wrong_source"])
def test_exact_seven_source_set_and_stable_order_are_required(case):
    value = read_value()
    evidence = value["latest_receipt"]["evidence"]
    if case == "missing":
        evidence.pop()
    elif case == "extra":
        evidence.append(deepcopy(evidence[0]))
    elif case == "duplicate":
        evidence[-1] = deepcopy(evidence[0])
    elif case == "reordered":
        evidence.reverse()
    else:
        evidence[0]["source_id"] = "sse-fund-disclosure/v1"
    with pytest.raises(StockProfileRejected):
        admit_read(value, now=NOW)


def test_both_original_and_latest_evidence_clocks_must_be_admitted():
    value = read_value(parse(), later_batch())
    with pytest.raises(StockProfileRejected):
        admit_read(value, now=NOW)
    value["latest_receipt"]["received_at"] = (NOW - timedelta(seconds=1)).isoformat()
    with pytest.raises(StockProfileRejected):
        admit_read(value, now=NOW + timedelta(hours=1))
    for clock in (NOW.replace(tzinfo=None), 0):
        with pytest.raises(StockProfileRejected):
            admit_read(read_value(), now=clock)


@pytest.mark.parametrize("index", range(7))
def test_latest_evidence_cannot_predate_corresponding_first_snapshot_evidence(index):
    original = parse()
    current = later_batch(original).model_dump(mode="json")
    section, name = EVIDENCE_PATHS[index]
    current[section][name]["received_at"] = getattr(
        getattr(original, section), name
    ).received_at - timedelta(microseconds=1)
    latest = admit(current, now=NOW + timedelta(hours=1))
    with pytest.raises(StockProfileRejected, match="STOCK_PROFILE_READ_INVALID"):
        admit_read(read_value(original, latest), now=NOW + timedelta(hours=1))


@pytest.mark.parametrize("key", ["profile", "latest_receipt"])
def test_unavailable_cannot_borrow_either_real_timeline(key):
    value = empty_profile()
    value[key] = read_value()[key]
    with pytest.raises(StockProfileRejected):
        admit_read(value, now=NOW)


def test_read_model_revalidation_rejects_constructed_and_copied_values():
    model = StockProfileRead.model_validate(read_value())
    with pytest.raises(StockProfileRejected):
        admit_read(model.model_copy(update={"data_mode": "unavailable"}), now=NOW)


@pytest.mark.parametrize("section", ["root", "profile", "financials", "eps_ttm", "evidence"])
def test_copied_public_models_cannot_drop_unknown_fields_before_admission(section):
    model = StockProfileRead.model_validate(read_value())
    if section == "root":
        model = model.model_copy(update={"permission": True})
    elif section == "evidence":
        evidence = model.latest_receipt.evidence[0].model_copy(update={"permission": True})
        latest = model.latest_receipt.model_copy(
            update={"evidence": (evidence, *model.latest_receipt.evidence[1:])}
        )
        model = model.model_copy(update={"latest_receipt": latest})
    else:
        profile = model.profile
        if section == "profile":
            profile = profile.model_copy(update={"permission": True})
        else:
            financials = profile.financials
            if section == "financials":
                financials = financials.model_copy(update={"derived_pe": "20"})
            else:
                metric = financials.eps_ttm.model_copy(update={"permission": True})
                financials = financials.model_copy(update={"eps_ttm": metric})
            profile = profile.model_copy(update={"financials": financials})
        with pytest.raises(StockProfileRejected):
            profile.batch()
        model = model.model_copy(update={"profile": profile})
    with pytest.raises(StockProfileRejected):
        admit_read(model, now=NOW)
