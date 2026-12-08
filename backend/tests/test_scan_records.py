"""Exact compact scan codecs: pure values only, no database or Worker."""

import json
from dataclasses import FrozenInstanceError, replace
from datetime import UTC, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from laicai.platform import scan_records as records

NOW = datetime(2026, 10, 16, 8, 0, 0, 123457, tzinfo=UTC)
RUN = "a" * 32
PRIVATE = "postgresql://private-user:private-password@private-host/private-db"


def profile(**changes):
    return replace(
        records.Profile(RUN, 1, "research_only", True, False, True, False, False, False, True, NOW),
        **changes,
    )


def record(phase="returned", **changes):
    started = NOW if phase in {"running", "returned", "raised", "dispatch_errors"} else None
    finished = (
        NOW + timedelta(microseconds=1)
        if phase in {"returned", "raised", "dispatch_errors"}
        else None
    )
    return replace(records.ScanRecord(RUN, 1, phase, started, finished), **changes)


def dump(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def invalid(action):
    with pytest.raises(records.ScanRecordInvalid) as caught:
        action()
    assert str(caught.value) == "SCAN_RECORD_INVALID"
    assert PRIVATE not in str(caught.value)


@pytest.mark.parametrize("mode", records.MODES)
@pytest.mark.parametrize("market", [False, True])
@pytest.mark.parametrize("disclosures", [False, True])
@pytest.mark.parametrize("profiles", [False, True])
@pytest.mark.parametrize("stock_profiles", [False, True])
@pytest.mark.parametrize("stock_daily", [False, True])
@pytest.mark.parametrize("fixture", [False, True])
def test_exact_versioned_profile_round_trip_preserves_strict_policy_bits(
    mode, market, disclosures, profiles, stock_profiles, stock_daily, fixture
):
    value = profile(
        mode=mode,
        market_enabled=market,
        disclosures_enabled=disclosures,
        profiles_enabled=profiles,
        fund_cash_sources_enabled=False,
        stock_profiles_enabled=stock_profiles,
        stock_daily_enabled=stock_daily,
        fixture_database=fixture,
    )
    encoded = records.encode_profile(value)
    parsed = json.loads(encoded)
    assert parsed == [
        5,
        RUN,
        1,
        records.MODES.index(mode),
        market,
        disclosures,
        profiles,
        False,
        stock_profiles,
        stock_daily,
        fixture,
        1792137600123457,
    ]
    assert all(type(item) is bool for item in parsed[4:11])
    assert records.decode_profile(encoded) == value
    assert records.encode_profile(records.decode_profile(encoded)) == encoded
    assert len(encoded) <= 128 and " " not in encoded


@pytest.mark.parametrize("phase", records.PHASES)
def test_all_phase_shapes_round_trip_without_raw_results_or_exceptions(phase):
    value = record(phase)
    encoded = records.encode_record(value)
    assert records.decode_record(encoded) == value
    assert len(json.loads(encoded)) == 6 and len(encoded) <= 128
    assert PRIVATE not in encoded
    assert not any(
        word in encoded for word in ("payload", "result", "reason", "password", "worker_id")
    )


@pytest.mark.parametrize(
    "micros", [0, 1, 999999, 1000001, 1792137600123457, records.MAX_SAFE - 1, records.MAX_SAFE]
)
def test_integer_microseconds_are_exact_at_epoch_subseconds_and_max_safe_boundary(micros):
    moment = records.EPOCH + timedelta(microseconds=micros)
    value = record(started_at=moment, finished_at=moment)
    encoded = records.encode_record(value)
    assert json.loads(encoded)[4:] == [micros, micros]
    assert records.decode_record(encoded).finished_at == moment
    assert (
        records.decode_profile(records.encode_profile(profile(started_at=moment))).started_at
        == moment
    )


def test_adjacent_largest_timestamps_are_not_rounded_through_float_seconds():
    first = records.EPOCH + timedelta(microseconds=records.MAX_SAFE - 1)
    second = first + timedelta(microseconds=1)
    encoded = records.encode_record(
        record(started_at=first, finished_at=second, cycle=records.MAX_SAFE)
    )
    assert json.loads(encoded)[2] == records.MAX_SAFE
    assert json.loads(encoded)[4:] == [records.MAX_SAFE - 1, records.MAX_SAFE]
    assert records.decode_record(encoded).finished_at - records.decode_record(
        encoded
    ).started_at == timedelta(microseconds=1)
    assert len(encoded) <= 128


@pytest.mark.parametrize(
    "encoder,value", [(records.encode_profile, profile()), (records.encode_record, record())]
)
@pytest.mark.parametrize("cycle", [True, False, 0, -1, 1.0, "1", None, records.MAX_SAFE + 1])
def test_cycles_are_positive_strict_safe_integers(encoder, value, cycle):
    invalid(lambda: encoder(replace(value, cycle=cycle)))


@pytest.mark.parametrize(
    "decoder,base",
    [
        (records.decode_profile, json.loads(records.encode_profile(profile()))),
        (records.decode_record, json.loads(records.encode_record(record()))),
    ],
)
@pytest.mark.parametrize(
    "position,value",
    [
        (0, True),
        (0, 1.0),
        (0, 0),
        (0, 1),
        (0, 2),
        (0, 3),
        (0, "1"),
        (2, True),
        (2, 1.0),
        (2, 0),
        (2, -1),
        (2, records.MAX_SAFE + 1),
        (3, True),
        (3, 1.0),
        (3, -1),
        (3, 99),
    ],
)
def test_decoded_versions_cycles_and_enum_indices_cannot_coerce_booleans_or_numbers(
    decoder, base, position, value
):
    changed = list(base)
    changed[position] = value
    invalid(lambda: decoder(dump(changed)))


@pytest.mark.parametrize(
    "field",
    [
        "market_enabled",
        "disclosures_enabled",
        "profiles_enabled",
        "fund_cash_sources_enabled",
        "stock_profiles_enabled",
        "stock_daily_enabled",
        "fixture_database",
    ],
)
@pytest.mark.parametrize("value", [0, 1, "true", "false", None, [], {}])
def test_profile_policy_fields_accept_only_actual_booleans(field, value):
    invalid(lambda: records.encode_profile(profile(**{field: value})))
    parsed = json.loads(records.encode_profile(profile()))
    parsed[
        {
            "market_enabled": 4,
            "disclosures_enabled": 5,
            "profiles_enabled": 6,
            "fund_cash_sources_enabled": 7,
            "stock_profiles_enabled": 8,
            "stock_daily_enabled": 9,
            "fixture_database": 10,
        }[field]
    ] = value
    invalid(lambda: records.decode_profile(dump(parsed)))


@pytest.mark.parametrize(
    "identifier",
    [None, True, 1, "", "a" * 31, "a" * 33, "A" * 32, "g" * 32, "a" * 32 + "\n", PRIVATE],
)
def test_run_identifiers_are_exact_lowercase_hex_not_process_ids_or_private_text(identifier):
    invalid(lambda: records.encode_profile(profile(run_id=identifier)))
    invalid(lambda: records.encode_record(record(run_id=identifier)))


@pytest.mark.parametrize("field", ["started_at", "finished_at"])
@pytest.mark.parametrize(
    "moment",
    [
        NOW.replace(tzinfo=None),
        NOW.astimezone(timezone(timedelta(hours=8))),
        records.EPOCH - timedelta(microseconds=1),
        records.EPOCH + timedelta(microseconds=records.MAX_SAFE + 1),
        True,
        1,
        PRIVATE,
    ],
)
def test_record_clocks_require_exact_utc_microsecond_instants_within_safe_range(field, moment):
    invalid(lambda: records.encode_record(record(**{field: moment})))


@pytest.mark.parametrize("phase", ["pending", "disabled", "skipped"])
@pytest.mark.parametrize("clocks", [(NOW, None), (None, NOW), (NOW, NOW)])
def test_unscheduled_policy_and_pending_phases_cannot_borrow_success_clocks(phase, clocks):
    invalid(
        lambda: records.encode_record(record(phase, started_at=clocks[0], finished_at=clocks[1]))
    )


@pytest.mark.parametrize("clocks", [(None, None), (None, NOW), (NOW, NOW)])
def test_running_requires_start_but_never_a_completion(clocks):
    invalid(
        lambda: records.encode_record(
            record("running", started_at=clocks[0], finished_at=clocks[1])
        )
    )


@pytest.mark.parametrize("phase", ["returned", "raised", "dispatch_errors"])
@pytest.mark.parametrize(
    "clocks", [(None, None), (None, NOW), (NOW, None), (NOW, NOW - timedelta(microseconds=1))]
)
def test_terminal_scan_phases_require_ordered_actual_start_and_finish(phase, clocks):
    invalid(
        lambda: records.encode_record(record(phase, started_at=clocks[0], finished_at=clocks[1]))
    )


@pytest.mark.parametrize("decoder", [records.decode_profile, records.decode_record])
@pytest.mark.parametrize(
    "value",
    [
        None,
        True,
        1,
        [],
        {},
        "",
        " ",
        "x" * 129,
        PRIVATE,
        "{}",
        "null",
        "true",
        "[1]",
        "[" * 127,
        "[]\n",
        "[1,NaN]",
        "[1,Infinity]",
    ],
)
def test_bad_unbounded_non_array_or_private_storage_has_only_static_errors(decoder, value):
    invalid(lambda: decoder(value))


@pytest.mark.parametrize(
    "decoder,encoded",
    [
        (records.decode_profile, records.encode_profile(profile())),
        (records.decode_record, records.encode_record(record())),
    ],
)
def test_arrays_are_exact_canonical_without_whitespace_escapes_or_extra_members(decoder, encoded):
    parsed = json.loads(encoded)
    for bad in (
        encoded + " ",
        " " + encoded,
        encoded.replace(",", ", ", 1),
        encoded.replace(RUN, "\\u0061" + RUN[1:]),
        dump(parsed[:-1]),
        dump(parsed + [None]),
    ):
        invalid(lambda bad=bad: decoder(bad))


@pytest.mark.parametrize(
    "decoder,encoded,index",
    [
        (records.decode_profile, records.encode_profile(profile()), 11),
        (records.decode_record, records.encode_record(record()), 4),
        (records.decode_record, records.encode_record(record()), 5),
    ],
)
@pytest.mark.parametrize("value", [True, False, 1.0, -1, records.MAX_SAFE + 1, "1", {}, []])
def test_decoded_clock_values_are_strict_nonnegative_safe_integers(decoder, encoded, index, value):
    parsed = json.loads(encoded)
    parsed[index] = value
    invalid(lambda: decoder(dump(parsed)))


def test_decoded_objects_are_frozen_and_never_alias_the_input_array():
    first = records.decode_profile(records.encode_profile(profile()))
    second = records.decode_record(records.encode_record(record()))
    for value, field in ((first, "mode"), (second, "phase")):
        with pytest.raises(FrozenInstanceError):
            setattr(value, field, PRIVATE)
    for encoder, value in ((records.encode_profile, first), (records.encode_record, second)):
        invalid(lambda encoder=encoder, value=value: encoder(SimpleNamespace(**vars(value))))


@pytest.mark.parametrize("key", records.COVERAGE)
def test_component_storage_namespaces_are_fixed_and_do_not_accept_request_scope(key):
    assert records.metadata_key(key) == f"worker_scan.v5.{records.COMPONENT_SCOPES[key]}.{key}"
    assert len(records.metadata_key(key)) <= 64
    assert len(records.COVERAGE) == len(set(records.COVERAGE)) == 15
    assert list(records.COMPONENT_SCOPES.values()).count("real") == 7
    assert list(records.COMPONENT_SCOPES.values()).count("shared") == 8
    assert list(records.COMPONENT_SCOPES.values()).count("fixture") == 0
    assert records.FINANCIAL == {
        "corporate_action",
        "account_valuation",
        "account_comparison",
        "decision_window",
        "order_confirmation",
    }


def test_old_eleven_and_twelve_component_codecs_are_not_compatible_aliases():
    invalid(lambda: records.decode_profile(dump([1, RUN, 1, 0, True, False, True, 0])))
    invalid(lambda: records.decode_record(dump([1, RUN, 1, 0, None, None])))
    invalid(
        lambda: records.decode_profile(
            dump([2, RUN, 1, 0, True, False, True, True, 1792137600123457])
        )
    )
    invalid(lambda: records.decode_record(dump([2, RUN, 1, 0, None, None])))
    missing_profile_flag = json.loads(records.encode_profile(profile()))
    missing_profile_flag.pop(6)
    invalid(lambda: records.decode_profile(dump(missing_profile_flag)))
    assert records.PROFILE_KEY == "worker_scan.v5.profile"
    assert records.COVERAGE[3:8] == (
        "fund_distributions",
        "fund_profiles",
        "fund_cash_sources",
        "stock_profiles",
        "stock_daily",
    )


@pytest.mark.parametrize("enabled", [False, True])
def test_cash_source_flag_has_its_own_v5_bit_and_old_v4_never_decodes(enabled):
    value = profile(fund_cash_sources_enabled=enabled)
    encoded = records.encode_profile(value)
    parsed = json.loads(encoded)
    assert parsed[0] == 5 and parsed[7] is enabled and len(parsed) == 12
    assert records.decode_profile(encoded).fund_cash_sources_enabled is enabled
    parsed[0] = 4
    invalid(lambda: records.decode_profile(dump(parsed)))
    legacy_record = json.loads(records.encode_record(record()))
    legacy_record[0] = 4
    invalid(lambda: records.decode_record(dump(legacy_record)))


def test_previous_thirteen_component_v3_and_missing_daily_flag_are_not_fallbacks():
    invalid(
        lambda: records.decode_profile(
            dump([3, RUN, 1, 0, True, False, True, False, True, 1792137600123457])
        )
    )
    invalid(lambda: records.decode_record(dump([3, RUN, 1, 0, None, None])))
    encoded = json.loads(records.encode_profile(profile()))
    encoded.pop(8)
    invalid(lambda: records.decode_profile(dump(encoded)))


def test_missing_stock_profile_flag_is_not_inferred_from_the_fund_flag():
    encoded = json.loads(records.encode_profile(profile()))
    encoded.pop(7)
    invalid(lambda: records.decode_profile(dump(encoded)))


@pytest.mark.parametrize(
    "key", [None, True, 1, [], {}, "", "real", PRIVATE, "market_collection.real"]
)
def test_unknown_or_nontext_metadata_component_is_static_failure(key):
    invalid(lambda: records.metadata_key(key))
