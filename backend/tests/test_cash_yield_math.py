from dataclasses import replace
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal, Inexact, localcontext
from fractions import Fraction

import pytest

from laicai.market.cash_yield_math import (
    CashDistribution,
    CashYieldMathRejected,
    ShareConversion,
    calculate_cash_yield,
)

INSTRUMENT = "XSHG:600519"
CUTOFF = datetime(2024, 2, 29, 9, 30, tzinfo=UTC)
DAY = date(2024, 2, 29)


def distribution(event_id="ordinary", ex_date=date(2023, 6, 1), **changes):
    value = CashDistribution(
        event_id=event_id,
        instrument_id=INSTRUMENT,
        scope="real",
        ex_date=ex_date,
        cash_per_unit=Decimal("2.50"),
        available_at=datetime.combine(ex_date, datetime.min.time(), UTC),
        implemented_at=datetime.combine(ex_date, datetime.min.time(), UTC),
        kind="ordinary",
    )
    return replace(value, **changes)


def conversion(conversion_id="split", effective_date=date(2023, 9, 1), **changes):
    value = ShareConversion(
        conversion_id=conversion_id,
        instrument_id=INSTRUMENT,
        scope="real",
        effective_date=effective_date,
        new_units=Decimal("2"),
        old_units=Decimal("1"),
        available_at=datetime.combine(effective_date, datetime.min.time(), UTC),
        implemented_at=datetime.combine(effective_date, datetime.min.time(), UTC),
    )
    return replace(value, **changes)


def calculate(distributions=(), conversions=(), **changes):
    arguments = {
        "instrument_id": INSTRUMENT,
        "scope": "real",
        "currency": "CNY",
        "price": Decimal("100"),
        "price_date": DAY,
        "price_cutoff": CUTOFF,
        "price_basis": "unadjusted",
        "distributions": distributions,
        "conversions": conversions,
    }
    return calculate_cash_yield(**(arguments | changes))


def test_ordinary_and_special_same_day_keep_distinct_ids_and_exact_cash():
    ordinary = distribution()
    special = distribution("special", cash_per_unit=Decimal("1.25"), kind="special")
    result = calculate((ordinary, special))
    assert result.cash_sum == Fraction(15, 4)
    assert result.yield_ratio == Fraction(3, 80)
    assert result.included_ids == ("ordinary", "special")
    assert result.excluded == ()
    assert result.window_start_exclusive == date(2023, 2, 28)
    assert result.window_end_inclusive == DAY
    assert not hasattr(result, "complete") and not hasattr(result, "ready")


def test_empty_input_is_only_math_zero_not_coverage_proof():
    result = calculate()
    assert result.cash_sum == result.yield_ratio == Fraction(0)
    assert result.included_ids == () and result.excluded == ()


def test_only_planned_distributions_are_mathematical_zero_not_implemented_cash():
    result = calculate((distribution(implemented_at=None),))
    assert result.cash_sum == result.yield_ratio == Fraction(0)
    assert result.excluded[0].reason == "not_implemented"


@pytest.mark.parametrize(
    ("day", "start"),
    [
        (DAY, date(2023, 2, 28)),
        (date(2025, 2, 28), date(2024, 2, 28)),
        (date(2024, 12, 31), date(2023, 12, 31)),
        (date(2024, 1, 1), date(2023, 1, 1)),
    ],
)
def test_window_is_twelve_calendar_months_with_leap_clamp(day, start):
    cutoff = datetime.combine(day, datetime.min.time(), UTC) + timedelta(hours=9)
    events = (
        distribution("excluded-start", start),
        distribution("included-first", start + timedelta(days=1)),
        distribution("included-end", day),
        distribution("excluded-future", day + timedelta(days=1)),
    )
    result = calculate(events, price_date=day, price_cutoff=cutoff)
    assert result.window_start_exclusive == start
    assert result.included_ids == ("included-first", "included-end")
    assert tuple(row.reason for row in result.excluded) == ("outside_window", "outside_window")


def test_known_implemented_and_ex_date_must_all_pass_independently():
    events = (
        distribution("planned", implemented_at=None),
        distribution("unknown", available_at=CUTOFF + timedelta(microseconds=1)),
        distribution(
            "later-implementation",
            implemented_at=CUTOFF + timedelta(microseconds=1),
            available_at=CUTOFF + timedelta(microseconds=1),
        ),
        distribution("equal-cutoff", available_at=CUTOFF, implemented_at=CUTOFF),
    )
    result = calculate(events)
    assert result.included_ids == ("equal-cutoff",)
    assert [(row.event_id, row.reason) for row in result.excluded] == [
        ("planned", "not_implemented"),
        ("unknown", "not_known_at_cutoff"),
        ("later-implementation", "implementation_after_cutoff"),
    ]


def test_two_splits_adjust_only_events_before_them_without_rounding():
    events = (
        distribution("early", cash_per_unit=Decimal("0.1")),
        distribution("late", date(2023, 12, 1), cash_per_unit=Decimal("0.2")),
    )
    splits = (
        conversion(new_units=Decimal("3")),
        conversion("reverse", date(2023, 10, 1), new_units=Decimal("2"), old_units=Decimal("5")),
    )
    result = calculate(events, splits)
    assert result.cash_sum == Fraction(1, 12) + Fraction(1, 5)
    assert result.yield_ratio == Fraction(17, 6000)


def test_split_before_ex_and_after_price_does_not_adjust_cash():
    result = calculate(
        (distribution(),),
        (
            conversion("old", date(2023, 5, 1)),
            conversion(
                "future",
                date(2024, 3, 1),
                available_at=CUTOFF + timedelta(days=1),
                implemented_at=None,
            ),
        ),
    )
    assert result.cash_sum == Fraction(5, 2)


def test_cash_is_in_ex_date_units_not_announcement_units():
    event = distribution(cash_per_unit=Decimal("10"), unit="per_ex_date_unit")
    before_ex = conversion("before-ex", date(2023, 5, 1))
    after_ex = conversion("after-ex", date(2023, 9, 1))
    result = calculate((event,), (before_ex, after_ex))
    assert result.cash_sum == Fraction(5)
    assert result.included[0].conversion_ids == ("after-ex",)


@pytest.mark.parametrize("unit", ["per_original_unit", "per_announcement_unit"])
def test_ambiguous_original_and_announcement_cash_units_are_rejected(unit):
    with pytest.raises(CashYieldMathRejected, match="UNSUPPORTED_CASH_UNIT"):
        calculate((distribution(unit=unit),))


@pytest.mark.parametrize(
    "changes",
    [
        {"implemented_at": None},
        {
            "implemented_at": CUTOFF + timedelta(seconds=1),
            "available_at": CUTOFF + timedelta(seconds=1),
        },
        {"available_at": CUTOFF + timedelta(seconds=1)},
    ],
)
def test_unknown_split_that_changes_cash_units_cannot_be_silently_ignored(changes):
    with pytest.raises(CashYieldMathRejected, match="UNRESOLVED_CONVERSION"):
        calculate((distribution(),), (conversion(**changes),))


def test_same_day_conversion_has_unknown_cash_units_even_if_ratio_is_one():
    with pytest.raises(CashYieldMathRejected, match="AMBIGUOUS_SAME_DAY_CONVERSION"):
        calculate(
            (distribution(),),
            (conversion(effective_date=date(2023, 6, 1), new_units=Decimal("1")),),
        )


def test_conversion_on_price_date_is_included():
    stamp = datetime(2024, 2, 29, 1, tzinfo=UTC)
    split = conversion(effective_date=DAY, implemented_at=stamp, available_at=stamp)
    assert calculate((distribution(),), (split,)).cash_sum == Fraction(5, 4)


@pytest.mark.parametrize("ex_date", [date(2023, 6, 1), date(2020, 1, 1), date(2025, 1, 1)])
def test_cash_implementation_before_ex_date_rejects_even_excluded_rows(ex_date):
    previous_beijing_day = datetime.combine(ex_date, datetime.min.time(), UTC) - timedelta(
        hours=8, microseconds=1
    )
    with pytest.raises(CashYieldMathRejected, match="IMPLEMENTATION_PRECEDES_EFFECTIVE_DATE"):
        calculate((distribution(ex_date=ex_date, implemented_at=previous_beijing_day),))


@pytest.mark.parametrize("effective_date", [date(2023, 9, 1), date(2020, 1, 1), date(2025, 1, 1)])
def test_split_implementation_before_effective_date_rejects_even_without_cash(effective_date):
    previous_beijing_day = datetime.combine(effective_date, datetime.min.time(), UTC) - timedelta(
        hours=8, microseconds=1
    )
    with pytest.raises(CashYieldMathRejected, match="IMPLEMENTATION_PRECEDES_EFFECTIVE_DATE"):
        calculate(
            conversions=(
                conversion(effective_date=effective_date, implemented_at=previous_beijing_day),
            )
        )


def test_impl_exact_beijing_effective_midnight_is_valid_not_utc_date_comparison():
    stamp = datetime(2023, 5, 31, 16, tzinfo=UTC)
    result = calculate((distribution(implemented_at=stamp),))
    assert result.cash_sum == Fraction(5, 2)
    split = conversion(implemented_at=datetime(2023, 8, 31, 16, tzinfo=UTC))
    assert calculate((distribution(),), (split,)).cash_sum == Fraction(5, 4)


@pytest.mark.parametrize("offset", [timedelta(microseconds=-1), timedelta(0)])
def test_cash_implementation_at_or_before_cutoff_counts(offset):
    result = calculate(
        (distribution(implemented_at=CUTOFF + offset, available_at=CUTOFF + offset),)
    )
    assert result.included_ids == ("ordinary",)


def test_cash_implementation_after_cutoff_same_day_stays_excluded():
    stamp = CUTOFF + timedelta(microseconds=1)
    result = calculate((distribution(implemented_at=stamp, available_at=stamp),))
    assert result.cash_sum == 0
    assert result.excluded[0].reason == "implementation_after_cutoff"


@pytest.mark.parametrize("offset", [timedelta(microseconds=-1), timedelta(0)])
def test_conversion_implementation_at_or_before_cutoff_adjusts(offset):
    split = conversion(implemented_at=CUTOFF + offset, available_at=CUTOFF + offset)
    assert calculate((distribution(),), (split,)).cash_sum == Fraction(5, 4)


def test_conversion_implementation_after_cutoff_same_day_cannot_be_ignored():
    stamp = CUTOFF + timedelta(microseconds=1)
    split = conversion(implemented_at=stamp, available_at=stamp)
    with pytest.raises(CashYieldMathRejected, match="UNRESOLVED_CONVERSION"):
        calculate((distribution(),), (split,))


@pytest.mark.parametrize(
    ("implemented_on", "reason"),
    [
        (DAY - timedelta(days=1), None),
        (DAY, "implementation_time_unverified_at_cutoff"),
        (DAY + timedelta(days=1), "implementation_after_cutoff"),
    ],
)
def test_source_confirmed_cash_implementation_date_keeps_its_actual_precision(
    implemented_on, reason
):
    public_bound = datetime.combine(implemented_on, datetime.min.time(), UTC) + timedelta(hours=9)
    event = distribution(
        implemented_at=None, implemented_on=implemented_on, available_at=public_bound
    )
    result = calculate((event,))
    if reason is None:
        assert result.cash_sum == Fraction(5, 2)
        assert result.included_ids == ("ordinary",)
    else:
        assert result.cash_sum == 0
        assert result.included_ids == ()
        assert result.excluded[0].reason == reason


def test_source_confirmed_conversion_date_before_price_date_can_adjust_units():
    split = conversion(
        implemented_at=None,
        implemented_on=DAY - timedelta(days=1),
        available_at=datetime(2024, 2, 28, 9, tzinfo=UTC),
    )
    assert calculate((distribution(),), (split,)).cash_sum == Fraction(5, 4)


def test_cash_date_precision_still_requires_public_evidence_by_cutoff():
    event = distribution(
        implemented_at=None,
        implemented_on=DAY - timedelta(days=1),
        available_at=CUTOFF + timedelta(microseconds=1),
    )
    result = calculate((event,))
    assert result.cash_sum == 0
    assert result.excluded[0].reason == "not_known_at_cutoff"


def test_conversion_date_precision_still_requires_public_evidence_by_cutoff():
    split = conversion(
        implemented_at=None,
        implemented_on=DAY - timedelta(days=1),
        available_at=CUTOFF + timedelta(microseconds=1),
    )
    with pytest.raises(CashYieldMathRejected, match="UNRESOLVED_CONVERSION"):
        calculate((distribution(),), (split,))


@pytest.mark.parametrize("implemented_on", [DAY, DAY + timedelta(days=1)])
def test_conversion_implementation_date_on_or_after_price_day_is_unresolved(implemented_on):
    public_bound = datetime.combine(implemented_on, datetime.min.time(), UTC) + timedelta(hours=9)
    split = conversion(
        implemented_at=None, implemented_on=implemented_on, available_at=public_bound
    )
    with pytest.raises(CashYieldMathRejected, match="UNRESOLVED_CONVERSION"):
        calculate((distribution(),), (split,))


@pytest.mark.parametrize("outside_window", [False, True])
def test_cash_two_implementation_precisions_reject_even_excluded_rows(outside_window):
    ex_date = date(2020, 1, 1) if outside_window else date(2023, 6, 1)
    event = distribution(ex_date=ex_date, implemented_on=ex_date)
    with pytest.raises(CashYieldMathRejected, match="IMPLEMENTATION_PRECISION_CONFLICT"):
        calculate((event,))


@pytest.mark.parametrize("future", [False, True])
def test_conversion_two_implementation_precisions_reject_even_without_cash(future):
    effective = date(2025, 1, 1) if future else date(2023, 9, 1)
    split = conversion(effective_date=effective, implemented_on=effective)
    with pytest.raises(CashYieldMathRejected, match="IMPLEMENTATION_PRECISION_CONFLICT"):
        calculate(conversions=(split,))


@pytest.mark.parametrize("bad_date", ["2024-02-30", False, datetime(2023, 6, 1, tzinfo=UTC)])
def test_bad_cash_date_precision_rejects_before_window_exclusion(bad_date):
    event = distribution(ex_date=date(2020, 1, 1), implemented_at=None, implemented_on=bad_date)
    with pytest.raises(CashYieldMathRejected, match="INVALID_DATE"):
        calculate((event,))


@pytest.mark.parametrize("bad_date", ["2024-02-30", False, datetime(2023, 9, 1, tzinfo=UTC)])
def test_bad_conversion_date_precision_rejects_before_applicability(bad_date):
    split = conversion(
        effective_date=date(2025, 1, 1), implemented_at=None, implemented_on=bad_date
    )
    with pytest.raises(CashYieldMathRejected, match="INVALID_DATE"):
        calculate(conversions=(split,))


@pytest.mark.parametrize("ex_date", [date(2020, 1, 1), date(2023, 6, 1), date(2025, 1, 1)])
def test_cash_date_precision_cannot_precede_ex_date_even_when_excluded(ex_date):
    event = distribution(
        ex_date=ex_date, implemented_at=None, implemented_on=ex_date - timedelta(days=1)
    )
    with pytest.raises(CashYieldMathRejected, match="IMPLEMENTATION_PRECEDES_EFFECTIVE_DATE"):
        calculate((event,))


@pytest.mark.parametrize("effective", [date(2020, 1, 1), date(2023, 9, 1), date(2025, 1, 1)])
def test_conversion_date_precision_cannot_precede_effective_even_without_cash(effective):
    split = conversion(
        effective_date=effective, implemented_at=None, implemented_on=effective - timedelta(days=1)
    )
    with pytest.raises(CashYieldMathRejected, match="IMPLEMENTATION_PRECEDES_EFFECTIVE_DATE"):
        calculate(conversions=(split,))


@pytest.mark.parametrize(
    "offset", [timedelta(microseconds=-1), timedelta(0), timedelta(microseconds=1)]
)
def test_exact_utc_path_remains_independent_of_date_only_precision(offset):
    event = distribution(
        implemented_at=CUTOFF + offset, implemented_on=None, available_at=CUTOFF + offset
    )
    result = calculate((event,))
    assert result.included_ids == (() if offset > timedelta(0) else ("ordinary",))


@pytest.mark.parametrize("effective", [date(2020, 1, 1), date(2023, 6, 1), date(2025, 1, 1)])
def test_exact_cash_public_upper_bound_cannot_precede_implementation_even_if_excluded(effective):
    implemented = datetime.combine(effective, datetime.min.time(), UTC)
    event = distribution(
        ex_date=effective,
        implemented_at=implemented,
        available_at=implemented - timedelta(microseconds=1),
    )
    with pytest.raises(CashYieldMathRejected, match="PUBLIC_EVIDENCE_PRECEDES_IMPLEMENTATION"):
        calculate((event,))


@pytest.mark.parametrize("effective", [date(2020, 1, 1), date(2023, 9, 1), date(2025, 1, 1)])
def test_exact_split_public_upper_bound_cannot_precede_implementation_even_without_cash(effective):
    implemented = datetime.combine(effective, datetime.min.time(), UTC)
    split = conversion(
        effective_date=effective,
        implemented_at=implemented,
        available_at=implemented - timedelta(microseconds=1),
    )
    with pytest.raises(CashYieldMathRejected, match="PUBLIC_EVIDENCE_PRECEDES_IMPLEMENTATION"):
        calculate(conversions=(split,))


@pytest.mark.parametrize("effective", [date(2020, 1, 1), date(2023, 6, 1), date(2025, 1, 1)])
def test_date_cash_public_beijing_day_cannot_precede_implementation_even_if_excluded(effective):
    previous_beijing_day = datetime.combine(effective, datetime.min.time(), UTC) - timedelta(
        hours=8, microseconds=1
    )
    event = distribution(
        ex_date=effective,
        implemented_at=None,
        implemented_on=effective,
        available_at=previous_beijing_day,
    )
    with pytest.raises(CashYieldMathRejected, match="PUBLIC_EVIDENCE_PRECEDES_IMPLEMENTATION"):
        calculate((event,))


@pytest.mark.parametrize("effective", [date(2020, 1, 1), date(2023, 9, 1), date(2025, 1, 1)])
def test_date_split_public_beijing_day_cannot_precede_implementation_even_without_cash(effective):
    previous_beijing_day = datetime.combine(effective, datetime.min.time(), UTC) - timedelta(
        hours=8, microseconds=1
    )
    split = conversion(
        effective_date=effective,
        implemented_at=None,
        implemented_on=effective,
        available_at=previous_beijing_day,
    )
    with pytest.raises(CashYieldMathRejected, match="PUBLIC_EVIDENCE_PRECEDES_IMPLEMENTATION"):
        calculate(conversions=(split,))


def test_exact_public_bound_equal_to_implementation_is_valid_for_cash_and_conversion():
    cash_stamp = datetime(2023, 6, 1, 1, tzinfo=UTC)
    split_stamp = datetime(2023, 9, 1, 1, tzinfo=UTC)
    event = distribution(implemented_at=cash_stamp, available_at=cash_stamp)
    split = conversion(implemented_at=split_stamp, available_at=split_stamp)
    assert calculate((event,), (split,)).cash_sum == Fraction(5, 4)


def test_date_only_public_bound_can_be_same_beijing_day_without_fabricating_implementation_time():
    implementation_day = DAY - timedelta(days=1)
    public_bound = datetime(2024, 2, 27, 16, tzinfo=UTC)
    event = distribution(
        implemented_at=None, implemented_on=implementation_day, available_at=public_bound
    )
    split = conversion(
        implemented_at=None, implemented_on=implementation_day, available_at=public_bound
    )
    assert calculate((event,), (split,)).cash_sum == Fraction(5, 4)


@pytest.mark.parametrize("kind", ["cash", "conversion"])
def test_date_only_public_clock_overflow_rejects_with_static_diagnostic(kind):
    arguments = {
        "implemented_at": None,
        "implemented_on": DAY - timedelta(days=1),
        "available_at": datetime.max.replace(tzinfo=UTC),
    }
    inputs = (
        {"distributions": (distribution(**arguments),)}
        if kind == "cash"
        else {"conversions": (conversion(**arguments),)}
    )
    with pytest.raises(CashYieldMathRejected, match="INVALID_PUBLIC_EVIDENCE_CLOCK"):
        calculate(**inputs)


@pytest.mark.parametrize(
    "cutoff",
    [
        datetime(2024, 2, 28, 16, tzinfo=UTC),
        datetime(2024, 2, 29, 15, 59, 59, 999999, tzinfo=UTC),
    ],
)
def test_price_cutoff_accepts_the_exact_beijing_day_boundaries(cutoff):
    assert calculate(price_cutoff=cutoff).window_end_inclusive == DAY


@pytest.mark.parametrize(
    "cutoff",
    [
        datetime(2024, 2, 28, 15, 59, 59, 999999, tzinfo=UTC),
        datetime(2024, 2, 29, 16, tzinfo=UTC),
        datetime.max.replace(tzinfo=UTC),
    ],
)
def test_price_cutoff_rejects_neighboring_local_dates_and_date_overflow(cutoff):
    with pytest.raises(CashYieldMathRejected, match="INVALID_PRICE_CLOCK"):
        calculate(price_cutoff=cutoff)


@pytest.mark.parametrize(
    "value",
    [
        True,
        1,
        1.0,
        "1",
        Decimal("0"),
        Decimal("-1"),
        Decimal("NaN"),
        Decimal("sNaN"),
        Decimal("Infinity"),
        Decimal("1e100000000"),
        Decimal("1e-100000000"),
        Decimal("1" * 39),
    ],
)
def test_all_numeric_inputs_are_strict_positive_bounded_decimals(value):
    for arguments in (
        {"price": value},
        {"distributions": (distribution(cash_per_unit=value),)},
        {"conversions": (conversion(new_units=value),)},
        {"conversions": (conversion(old_units=value),)},
    ):
        with pytest.raises(CashYieldMathRejected):
            calculate(**arguments)


@pytest.mark.parametrize(
    "changes",
    [
        {"event_id": ""},
        {"event_id": "a" * 129},
        {"event_id": "x\ny"},
        {"ex_date": "2023-02-30"},
        {"ex_date": datetime(2023, 6, 1, tzinfo=UTC)},
        {"available_at": datetime(2023, 5, 1)},
        {"implemented_at": "2023-06-01"},
        {"available_at": datetime(2023, 5, 1, tzinfo=timezone(timedelta(hours=8)))},
        {"currency": "USD"},
        {"unit": "per_ten_shares"},
        {"kind": "cancelled"},
        {"instrument_id": "XSHG:510300"},
        {"scope": "fixture"},
    ],
)
def test_bad_event_is_rejected_even_when_outside_window(changes):
    with pytest.raises(CashYieldMathRejected):
        calculate((replace(distribution(ex_date=date(2020, 1, 1)), **changes),))


@pytest.mark.parametrize(
    "changes",
    [
        {"conversion_id": " "},
        {"effective_date": "2024-02-30"},
        {"available_at": datetime(2023, 8, 1)},
        {"implemented_at": "future"},
        {"instrument_id": "XSHG:510300"},
        {"scope": "fixture"},
    ],
)
def test_bad_future_conversion_is_rejected_even_when_not_applicable(changes):
    with pytest.raises(CashYieldMathRejected):
        calculate(conversions=(replace(conversion(effective_date=date(2025, 1, 1)), **changes),))


@pytest.mark.parametrize(
    "arguments",
    [
        {"price_date": "2024-02-29"},
        {"price_date": date(1, 1, 1)},
        {"price_cutoff": CUTOFF.replace(tzinfo=None)},
        {"price_cutoff": CUTOFF.astimezone(timezone(timedelta(hours=8)))},
        {"price_cutoff": CUTOFF + timedelta(hours=8)},
        {"price_basis": "forward_adjusted"},
        {"currency": "USD"},
        {"instrument_id": "TEST:XSHG:600519"},
        {"scope": "unknown"},
        {"distributions": iter(())},
        {"conversions": None},
        {"distributions": (None,)},
        {"conversions": (object(),)},
        {"distributions": (distribution(),) * 1001},
        {"conversions": (conversion(),) * 101},
    ],
)
def test_invalid_price_identity_clock_and_collection_bounds(arguments):
    with pytest.raises(CashYieldMathRejected):
        calculate(**arguments)


def test_duplicate_ids_reject_without_economic_deduplication_or_revision_selection():
    with pytest.raises(CashYieldMathRejected, match="DUPLICATE_ID"):
        calculate((distribution(), distribution(cash_per_unit=Decimal("3"))))
    with pytest.raises(CashYieldMathRejected, match="DUPLICATE_ID"):
        calculate(conversions=(conversion(), conversion(new_units=Decimal("3"))))


def test_low_precision_decimal_context_and_inexact_traps_do_not_change_fraction_math():
    with localcontext() as context:
        context.prec = 2
        context.traps[Inexact] = True
        result = calculate(
            (distribution(cash_per_unit=Decimal("0.123456789012345678")),),
            (conversion(new_units=Decimal("3")),),
            price=Decimal("0.07"),
        )
    assert result.cash_sum == Fraction(123456789012345678, 3 * 10**18)
    assert result.yield_ratio == result.cash_sum / Fraction(7, 100)


def test_fraction_growth_is_bounded_instead_of_becoming_a_giant_integer():
    conversions = tuple(
        conversion(f"split-{i}", new_units=Decimal("1e18"), old_units=Decimal("1e-18"))
        for i in range(40)
    )
    with pytest.raises(CashYieldMathRejected, match="RATIONAL_LIMIT"):
        calculate((distribution(),), conversions)


def test_explicit_fixture_scope_requires_matching_test_identity_everywhere():
    identity = "TEST:XSHG:600519"
    result = calculate(
        (distribution(instrument_id=identity, scope="fixture"),),
        instrument_id=identity,
        scope="fixture",
    )
    assert result.cash_sum == Fraction(5, 2)


def test_included_cash_and_applied_conversion_ids_are_explainable():
    result = calculate((distribution(),), (conversion(),))
    assert result.included[0].event_id == "ordinary"
    assert result.included[0].kind == "ordinary"
    assert result.included[0].cash_on_price_units == Fraction(5, 4)
    assert result.included[0].conversion_ids == ("split",)
