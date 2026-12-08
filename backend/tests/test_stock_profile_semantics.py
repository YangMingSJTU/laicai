"""Conservative current wire semantics preserve strictly verified legacy IDs."""

from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from stock_profile_semantics_support import NOW, versioned_batch
from test_stock_profile_contract import parse
from test_stock_profile_read_contract import later_batch, read_value

from laicai.market import catalog, stock_profiles, watchlist
from laicai.market import stock_profile_contract as legacy
from laicai.market import stock_profile_v3_contract as current
from laicai.market.stock_profile_facts import evidence_digest, receipt_id, semantic_digest
from laicai.market.stock_profile_read_contract import (
    admit_read,
    rebuild_receipt,
)


def test_projection_preserves_current_payload_ids_and_both_source_timelines():
    original = parse()
    latest = later_batch(original)
    frozen = deepcopy(original.model_dump(mode="json"))
    response = read_value(original, latest)
    accepted = admit_read(response, now=NOW + timedelta(hours=1))
    assert accepted.contract == "stock-profile-read/v3"
    assert accepted.current_source_contract == "stock-profile/v3"
    assert accepted.profile.contract == "stock-profile-projection/v2"
    assert accepted.profile.source_contract == "stock-profile/v3"
    assert accepted.profile.parser_version == "600519-display-profile/v3"
    assert accepted.profile.batch().model_dump(mode="json") == frozen
    assert original.model_dump(mode="json") == frozen
    assert semantic_digest(accepted.profile.batch()) == response["profile"]["snapshot_id"]
    recovered = rebuild_receipt(accepted.profile, accepted.latest_receipt)
    assert recovered == latest
    assert semantic_digest(recovered) == semantic_digest(original)
    assert receipt_id(recovered) == response["latest_receipt"]["receipt_id"]
    assert evidence_digest(recovered) == response["latest_receipt"]["evidence_digest"]
    assert accepted.profile.received_at == original.received_at
    assert accepted.latest_receipt.received_at == latest.received_at
    assert "implemented" not in accepted.model_dump_json()
    for record in accepted.profile.distributions.records:
        assert (record.status, record.implementation_status, record.payment_status) == (
            "reported",
            "unverified",
            "unverified",
        )


@pytest.mark.parametrize("field", ["status", "implementation_status", "payment_status"])
@pytest.mark.parametrize("kind", ["missing", "false_claim"])
def test_wire_status_is_required_and_never_an_implementation_or_payment_claim(field, kind):
    value = read_value()
    row = value["profile"]["distributions"]["records"][0]
    if kind == "missing":
        row.pop(field)
    else:
        row[field] = "implemented" if field == "status" else "verified"
    with pytest.raises(legacy.StockProfileRejected):
        admit_read(value, now=NOW)


@pytest.mark.parametrize("version", [1, 2])
@pytest.mark.parametrize("field", ["source_contract", "parser_version", "evidence", "receipt"])
def test_projection_cannot_relabel_a_frozen_format_or_mix_source_versions(version, field):
    value = read_value()
    other = version
    if field == "source_contract":
        value["profile"][field] = f"stock-profile/v{other}"
    elif field == "parser_version":
        value["profile"][field] = f"600519-display-profile/v{other}"
    elif field == "evidence":
        value["profile"]["quote"]["evidence"]["parser_version"] = f"600519-display-profile/v{other}"
    else:
        value["latest_receipt"]["evidence"][3]["parser_version"] = (
            f"600519-display-profile/v{other}"
        )
    with pytest.raises(legacy.StockProfileRejected):
        admit_read(value, now=NOW)


def test_raw_legacy_profile_and_old_wire_are_not_current_response_options():
    original = versioned_batch(1)
    value = read_value()
    for replacement in (
        {"contract": "stock-profile-read/v1"},
        {"profile": {"snapshot_id": semantic_digest(original), **original.model_dump(mode="json")}},
    ):
        with pytest.raises(legacy.StockProfileRejected):
            admit_read(value | replacement, now=NOW)


def test_projection_revalidates_copies_and_private_hash_restore_never_modifies_public_view():
    value = admit_read(read_value(), now=NOW)
    public = value.model_dump(mode="json")
    assert value.profile.batch().contract == "stock-profile/v3"
    assert value.model_dump(mode="json") == public
    record = value.profile.distributions.records[0].model_copy(update={"status": "implemented"})
    distributions = value.profile.distributions.model_copy(
        update={"records": (record, *value.profile.distributions.records[1:])}
    )
    profile = value.profile.model_copy(update={"distributions": distributions})
    with pytest.raises(legacy.StockProfileRejected):
        admit_read(value.model_copy(update={"profile": profile}), now=NOW)


@pytest.mark.parametrize("version", [1, 2])
def test_new_writer_refuses_even_valid_exact_legacy_receipt_before_database_access(
    monkeypatch, version
):
    session = Mock()
    monkeypatch.setattr(stock_profiles, "utc_now", lambda: NOW)
    with pytest.raises(
        stock_profiles.StockProfileStorageRejected, match="STOCK_PROFILE_PAYLOAD_INVALID"
    ):
        stock_profiles.publish(session, versioned_batch(version))
    assert session.mock_calls == []
    assert current.admit(parse(), now=NOW).contract == "stock-profile/v3"


@pytest.mark.parametrize("version", [1, 2, 3])
def test_exact_snapshot_and_receipt_validation_accepts_stored_formats_without_writes(version):
    batch = parse() if version == 3 else versioned_batch(version)
    row = SimpleNamespace(
        id=semantic_digest(batch),
        instrument_id=batch.instrument_id,
        received_at=batch.received_at,
        payload=batch.model_dump(mode="json"),
    )
    assert stock_profiles._snapshot_batch(row, now=NOW) == batch
    receipt = SimpleNamespace(
        **(vars(row) | {"id": receipt_id(batch), "snapshot_id": row.id, "ordinal": 1})
    )
    assert stock_profiles._receipt_fields(receipt, now=NOW) == batch


def old_catalog():
    value = catalog.stock_candidate_instrument().model_copy(deep=True)
    value.capabilities["profile"].status = "available"
    for (key, code), wording in catalog._STOCK_LEGACY_REASONS.items():
        value.capabilities[key].reason_code = code
        value.capabilities[key].reason = wording[0]
    return value


def test_catalog_projection_preserves_status_codes_storage_and_unrelated_capabilities():
    value = old_catalog()
    before = value.model_dump(mode="json")
    result = catalog.public_instrument_summary(value)
    assert value.model_dump(mode="json") == before
    assert result.capabilities["profile"].reason == catalog.STOCK_PROFILE_PUBLIC_REASON
    assert result.capabilities["distributions"].reason == catalog.STOCK_DISTRIBUTION_PUBLIC_REASON
    for key, capability in value.capabilities.items():
        assert result.capabilities[key].status == capability.status
        assert result.capabilities[key].reason_code == capability.reason_code
        if key not in {"profile", "distributions"}:
            assert result.capabilities[key] == capability


@pytest.mark.parametrize("change", ["identity", "code", "custom_reason"])
def test_catalog_projection_does_not_erase_user_wording_or_change_other_identities(change):
    value = old_catalog()
    if change == "identity":
        value.id = "TEST:600519"
    elif change == "code":
        value.capabilities["profile"].reason_code = "USER_WITHDRAWAL"
        value.capabilities["distributions"].reason_code = "USER_WITHDRAWAL"
    else:
        value.capabilities["profile"].reason = "用户保留说明"
        value.capabilities["distributions"].reason = "用户保留说明"
    assert catalog.public_instrument_summary(value) == value


def test_watchlist_direct_serialization_uses_pure_catalog_projection(monkeypatch):
    original = old_catalog()
    session = Mock()
    session.__enter__ = Mock(return_value=session)
    session.__exit__ = Mock(return_value=False)
    session.execute.return_value.all.return_value = [(original, NOW)]
    monkeypatch.setattr(watchlist, "Session", lambda _: session)
    result = watchlist.list_watchlist(object())
    assert result.items[0].instrument.capabilities["profile"].reason == (
        catalog.STOCK_PROFILE_PUBLIC_REASON
    )
    assert (
        original.capabilities["profile"].reason
        == catalog._STOCK_LEGACY_REASONS[("profile", "STOCK_DISPLAY_PROFILE")][0]
    )
