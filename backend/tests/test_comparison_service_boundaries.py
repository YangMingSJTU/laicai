"""Independent pure checks for cross-report action continuity and captured blocks."""

from copy import deepcopy
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from laicai.execution import accounts, replay
from laicai.execution import comparison_service as service
from laicai.execution.valuation_models import SimulationValuationReport

CREATED = datetime(2026, 9, 1, tzinfo=UTC)
FIRST = CREATED + timedelta(days=1)
SECOND = CREATED + timedelta(days=2)
KNOWN = SECOND + timedelta(hours=1)
ACTION_CHANGED = "COMPARISON_ACTION_TERMS_CHANGED"


def action(*, kind="split", effective_at=None, available_at=None, **changes):
    economic_time = effective_at or CREATED + timedelta(hours=1)
    result = {
        "action_id": "fixture:action",
        "instrument_id": "TEST:COMPARISON",
        "currency": "CNY",
        "available_at": replay.encode(available_at or CREATED),
    }
    if kind == "split":
        result.update(ratio="2", effective_at=replay.encode(economic_time))
    else:
        result.update(
            record_at=replay.encode(economic_time),
            ex_at=replay.encode(economic_time + timedelta(minutes=1)),
            pay_at=replay.encode(economic_time + timedelta(minutes=2)),
            gross_per_share="1",
            withholding_rate="0.1",
            money_quantum="0.01",
        )
    return {**result, **changes}


def report(events=(), *, quantities=("200",), coverage=True):
    return SimpleNamespace(
        inputs={"accepted_actions": {"events": list(events)} if coverage else None},
        account_payload={"events": [{"quantity": quantity} for quantity in quantities]},
    )


def timeline(*rows):
    selected = {"strategy": {}, "benchmark": {}}
    points = []
    for at, strategy, benchmark in rows:
        point = {"as_of": replay.encode(at)}
        for side, value in (("strategy", strategy), ("benchmark", benchmark)):
            point[side] = None if value is None else {"invalid_reasons": []}
            if value is not None:
                selected[side][at] = value
        points.append(point)
    return points, selected


def check_actions(points, selected):
    original = deepcopy(selected)
    service._action_consistency(points, selected, created_at=CREATED)
    assert selected == original  # Classification must not rewrite source reports.


def reasons(points, *, index=0, side="strategy"):
    return points[index][side]["invalid_reasons"]


def test_off_grid_report_cannot_supply_conflicting_action_variants():
    valid = action()
    points, selected = timeline((FIRST, report((valid,)), report((valid,))))
    selected["strategy"][FIRST + timedelta(hours=1)] = report((action(ratio="3"),))
    check_actions(points, selected)
    assert reasons(points) == reasons(points, side="benchmark") == []


@pytest.mark.parametrize("kind", ["split", "dividend"])
def test_unrelated_preinception_action_omitted_from_another_coverage_is_not_blocked(kind):
    old = action(kind=kind, effective_at=CREATED - timedelta(days=2))
    points, selected = timeline((FIRST, report((old,)), report()))
    check_actions(points, selected)
    assert reasons(points) == reasons(points, side="benchmark") == []


@pytest.mark.parametrize("kind", ["split", "dividend"])
def test_preinception_only_variants_remain_irrelevant_even_with_changed_terms(kind):
    old = action(kind=kind, effective_at=CREATED - timedelta(days=2))
    revised = action(kind=kind, effective_at=CREATED - timedelta(days=1))
    points, selected = timeline((FIRST, report((old,)), report((revised,))))
    check_actions(points, selected)
    assert reasons(points) == reasons(points, side="benchmark") == []


@pytest.mark.parametrize("kind", ["split", "dividend"])
def test_correction_crossing_account_creation_cannot_escape_continuity_check(kind):
    before = action(kind=kind, effective_at=CREATED - timedelta(days=1))
    after = action(kind=kind, effective_at=CREATED + timedelta(hours=1))
    points, selected = timeline((FIRST, report((before,)), report((after,))))
    check_actions(points, selected)
    assert reasons(points) == reasons(points, side="benchmark") == [ACTION_CHANGED]


@pytest.mark.parametrize("kind", ["split", "dividend"])
def test_action_at_exact_inception_is_relevant_not_preinception(kind):
    at_creation = action(kind=kind, effective_at=CREATED)
    points, selected = timeline((FIRST, report((at_creation,)), report()))
    check_actions(points, selected)
    assert reasons(points) == []
    assert reasons(points, side="benchmark") == [ACTION_CHANGED]


@pytest.mark.parametrize("kind", ["split", "dividend"])
def test_same_economic_terms_with_new_receipt_availability_are_not_a_revision(kind):
    first = action(kind=kind, available_at=CREATED)
    later = action(kind=kind, available_at=CREATED + timedelta(minutes=1))
    points, selected = timeline((FIRST, report((first,)), report((later,))))
    check_actions(points, selected)
    assert reasons(points) == reasons(points, side="benchmark") == []


@pytest.mark.parametrize("coverage", [True, False])
@pytest.mark.parametrize("kind", ["split", "dividend"])
def test_later_report_revealing_earlier_action_invalidates_missing_historical_point(kind, coverage):
    later = action(kind=kind)
    points, selected = timeline(
        (FIRST, report(coverage=coverage), None),
        (SECOND, report((later,)), None),
    )
    check_actions(points, selected)
    assert reasons(points) == [ACTION_CHANGED]
    assert reasons(points, index=1) == []


def test_history_omission_in_other_account_is_not_masked_by_same_day():
    points, selected = timeline((FIRST, report((action(),)), report()))
    check_actions(points, selected)
    assert reasons(points) == []
    assert reasons(points, side="benchmark") == [ACTION_CHANGED]


@pytest.mark.parametrize("quantities", [(), ("0",), ("0", "0")])
def test_cash_only_account_without_exposure_has_no_action_price_dependency(quantities):
    points, selected = timeline((FIRST, report((action(),)), report(quantities=quantities)))
    check_actions(points, selected)
    assert reasons(points) == reasons(points, side="benchmark") == []


def test_sold_out_account_still_retains_historical_exposure_dependency():
    points, selected = timeline((FIRST, report((action(),)), report(quantities=("200", "-200"))))
    check_actions(points, selected)
    assert reasons(points, side="benchmark") == [ACTION_CHANGED]


def test_not_yet_effective_action_does_not_invalidate_earlier_point():
    future = action(effective_at=SECOND)
    points, selected = timeline((FIRST, report(), report((future,))))
    check_actions(points, selected)
    assert reasons(points) == reasons(points, side="benchmark") == []


def test_repeated_continuity_check_does_not_duplicate_reason():
    points, selected = timeline((FIRST, report((action(),)), report()))
    check_actions(points, selected)
    check_actions(points, selected)
    assert reasons(points, side="benchmark") == [ACTION_CHANGED]


@pytest.fixture
def block_case():
    rows = {
        side: SimpleNamespace(id="fixture-" + side, created_at=CREATED) for side in service.SIDES
    }
    heads = {side: {"revision": 5, "state_hash": "a" * 64} for side in service.SIDES}
    marks = {"strategy": 9, "benchmark": 10}
    identifier = "b" * 64
    previous = SimpleNamespace(
        id=identifier,
        account_id=rows["strategy"].id,
        sequence=9,
        recorded_at=SECOND,
        account_revision=4,
    )
    reports = {identifier: previous}
    queried = []

    def get(model, value):
        assert model is SimulationValuationReport
        queried.append(value)
        return reports.get(value)

    block = {
        "status": "blocked",
        "reason_code": "VALUATION_CALENDAR_UNAPPROVED",
        "last_checked_at": replay.encode(KNOWN),
        "last_seen_revision": 5,
        "last_report_id": identifier,
    }
    return SimpleNamespace(
        rows=rows,
        heads=heads,
        marks=marks,
        previous=previous,
        reports=reports,
        queried=queried,
        blocks={"strategy": block, "benchmark": None},
        session=SimpleNamespace(get=get),
    )


def check_blocks(case, *, known_at=KNOWN):
    return service._validate_blocks(
        case.session, case.blocks, case.rows, case.heads, case.marks, known_at=known_at
    )


def test_null_blocks_are_valid_and_do_not_query_current_job_or_report(block_case):
    block_case.blocks = {"strategy": None, "benchmark": None}
    assert check_blocks(block_case) is None
    assert block_case.queried == []


def test_valid_captured_block_allows_equal_time_revision_and_watermark_boundaries(block_case):
    block_case.previous.recorded_at = KNOWN
    block_case.previous.account_revision = 5
    assert check_blocks(block_case) is None
    assert block_case.queried == [block_case.previous.id]


def test_block_can_exist_before_first_valuation_report(block_case):
    block_case.blocks["strategy"]["last_report_id"] = None
    block_case.blocks["strategy"]["last_seen_revision"] = 0
    block_case.blocks["strategy"]["last_checked_at"] = replay.encode(CREATED)
    block_case.marks["strategy"] = 0
    assert check_blocks(block_case) is None
    assert block_case.queried == []


@pytest.mark.parametrize(
    "stamp", [CREATED - timedelta(microseconds=1), KNOWN + timedelta(microseconds=1)]
)
def test_block_cannot_use_preinception_or_future_check_time(block_case, stamp):
    block_case.blocks["strategy"]["last_checked_at"] = replay.encode(stamp)
    with pytest.raises(accounts.AccountConflict, match="COMPARISON_VALUATION_BLOCK_INVALID"):
        check_blocks(block_case)


@pytest.mark.parametrize("revision", [-1, 6, True, None, "5", 5.0])
def test_block_revision_must_be_real_integer_within_saved_head(block_case, revision):
    block_case.blocks["strategy"]["last_seen_revision"] = revision
    with pytest.raises(accounts.AccountConflict, match="COMPARISON_VALUATION_BLOCK_INVALID"):
        check_blocks(block_case)


@pytest.mark.parametrize(
    "field,value",
    [
        ("account_id", "fixture-other"),
        ("sequence", 10),
        ("recorded_at", KNOWN + timedelta(microseconds=1)),
    ],
)
def test_block_report_must_belong_to_side_and_frozen_valuation_watermark(block_case, field, value):
    setattr(block_case.previous, field, value)
    with pytest.raises(accounts.AccountConflict, match="COMPARISON_VALUATION_BLOCK_INVALID"):
        check_blocks(block_case)


def test_block_report_cannot_be_dangling_reference(block_case):
    block_case.reports.clear()
    with pytest.raises(accounts.AccountConflict, match="COMPARISON_VALUATION_BLOCK_INVALID"):
        check_blocks(block_case)


@pytest.mark.parametrize("seen,report_revision", [(5, 6), (3, 4)])
def test_block_report_cannot_come_from_revision_not_yet_seen(block_case, seen, report_revision):
    block_case.blocks["strategy"]["last_seen_revision"] = seen
    block_case.previous.account_revision = report_revision
    with pytest.raises(accounts.AccountConflict, match="COMPARISON_VALUATION_BLOCK_INVALID"):
        check_blocks(block_case)


def test_current_head_advance_does_not_authorize_a_block_above_saved_head(block_case):
    block_case.rows["strategy"].revision = 20
    block_case.blocks["strategy"]["last_seen_revision"] = 6
    with pytest.raises(accounts.AccountConflict, match="COMPARISON_VALUATION_BLOCK_INVALID"):
        check_blocks(block_case)


def test_block_validation_does_not_read_wall_clock(block_case, monkeypatch):
    def forbidden_clock():
        raise AssertionError("historical validation must use captured known_at")

    monkeypatch.setattr(service, "utc_now", forbidden_clock)
    assert check_blocks(block_case) is None


@pytest.mark.parametrize(
    "field",
    [
        "status",
        "reason_code",
        "last_checked_at",
        "last_seen_revision",
        "last_report_id",
    ],
)
def test_block_requires_exact_fields(block_case, field):
    del block_case.blocks["strategy"][field]
    with pytest.raises((accounts.AccountConflict, replay.ReplayError)):
        check_blocks(block_case)


def test_block_does_not_accept_unknown_side_or_extra_metadata(block_case):
    block_case.blocks["other"] = None
    with pytest.raises((accounts.AccountConflict, replay.ReplayError)):
        check_blocks(block_case)
    del block_case.blocks["other"]
    block_case.blocks["strategy"]["external_clock"] = replay.encode(KNOWN)
    with pytest.raises((accounts.AccountConflict, replay.ReplayError)):
        check_blocks(block_case)
