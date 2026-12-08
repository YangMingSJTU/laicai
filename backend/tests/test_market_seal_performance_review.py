"""Independent deep-guard witnesses using detached objects, never source or DB I/O."""

from copy import deepcopy
from datetime import timedelta

import pytest
from market_seal_performance_support import detached_case
from market_summaries_test_support import no_external_resources as no_external_resources
from test_market_coverage import real_case

from laicai.market import etf_seals, source_policy
from laicai.market.summary_contract import utc
from laicai.research.pipeline import (
    STRATEGY_CODE_HASH,
    STRATEGY_ID,
    CalendarInput,
    digest,
    utc_string,
)
from laicai.research.predictions import input_contract


def identity(case):
    return case.identity if hasattr(case, "identity") else case.identities[0]


def stored(case):
    return case.stored if hasattr(case, "stored") else case.calendar


def members(case):
    return list(enumerate(case.bars)) if hasattr(case, "bars") else case.members


def read(case):
    return etf_seals.seal_etf(case.session, identity(case), case.observation, case.now)


def full_calendar(case):
    return input_contract.validate_calendar_seal(
        stored(case),
        identity=identity(case),
        mode=case.snapshot.data_mode,
        evidence_cutoff=utc(case.snapshot.cutoff),
    )


def reseal_publication(case):
    """Rehash detached saved inputs, so negatives cannot rely on an obsolete seal."""
    case.snapshot.calendar_id = stored(case).id
    original = digest(
        {
            "bars": [bar.id for _, bar in members(case)],
            "calendar": stored(case).id,
            "strategy": STRATEGY_ID,
            "strategy_code": STRATEGY_CODE_HASH,
            "decision_date": case.snapshot.decision_date.isoformat(),
        }
    )
    case.snapshot.input_hash = original
    case.snapshot.id = digest({"input_hash": original, "cutoff": utc_string(case.snapshot.cutoff)})
    case.observation.input_hash = original
    case.observation.snapshot_id = case.snapshot.id
    case.observation.id = digest(
        {"input_hash": original, "instrument": identity(case).id, "kind": case.observation.kind}
    )


def reseal_calendar(case):
    value = stored(case)
    calendar = CalendarInput.model_validate({**value.evidence, "sessions": value.sessions})
    value.id = digest({"mode": case.snapshot.data_mode, **calendar.model_dump(mode="json")})
    reseal_publication(case)


def reseal_bar(case, bar):
    evidence = bar.source_evidence
    bar.content_hash = digest(
        {
            "instrument_id": identity(case).id,
            "data_mode": case.snapshot.data_mode,
            **{
                key: evidence[key]
                for key in (
                    "source_id",
                    "evidence_hash",
                    "normalization_version",
                    "currency",
                    "volume_unit",
                    "price_basis",
                )
            },
            "trading_date": bar.trading_date.isoformat(),
            **{
                key: str(getattr(bar, key).normalize())
                for key in ("open", "high", "low", "close", "volume", "turnover")
            },
            "completed_at": utc_string(bar.completed_at),
        }
    )
    bar.id = digest({"instrument": identity(case).id, "bar": bar.content_hash})
    reseal_publication(case)


def witness_bar_failure(monkeypatch, case, expected):
    """Require the unchanged validator's precise deep reason, not just outer rejection."""
    calendar = full_calendar(case)
    bar = members(case)[0][1]
    with pytest.raises(input_contract.InputRejected) as rejected:
        input_contract.validate_bar_seal(
            bar,
            identity=identity(case),
            calendar=calendar,
            mode=case.snapshot.data_mode,
            receipt_cutoff=case.snapshot.cutoff,
        )
    assert rejected.value.code == expected
    seen = []

    def checked(*args, **kwargs):
        try:
            return input_contract.validate_bar_seal(*args, **kwargs)
        except input_contract.InputRejected as error:
            seen.append(error.code)
            raise

    monkeypatch.setattr(etf_seals, "validate_bar_seal", checked)
    with pytest.raises(etf_seals.EtfSealRejected):
        read(case)
    assert seen == [expected]


@pytest.mark.parametrize("minutes", [-1, 1], ids=["1729", "1731"])
def test_self_consistent_real_bar_passes_original_seal_but_not_reviewed_1730(monkeypatch, minutes):
    case = real_case()
    read(case)
    old_ids = (case.bars[0].id, case.snapshot.id, case.observation.id)
    case.bars[0].completed_at += timedelta(minutes=minutes)
    reseal_bar(case, case.bars[0])
    assert all(
        before != after
        for before, after in zip(
            old_ids, (case.bars[0].id, case.snapshot.id, case.observation.id), strict=True
        )
    )
    full = full_calendar(case)
    original_evidence = input_contract.validate_bar_seal(
        case.bars[0],
        identity=case.identity,
        calendar=full,
        mode="real",
        receipt_cutoff=case.snapshot.cutoff,
    )
    accepted = []

    def verified(*args, **kwargs):
        result = input_contract.validate_bar_seal(*args, **kwargs)
        accepted.append(result)
        return result

    monkeypatch.setattr(etf_seals, "validate_bar_seal", verified)
    with pytest.raises(etf_seals.EtfSealRejected):
        read(case)
    assert accepted == [original_evidence]


def test_real_source_approval_withdrawal_is_rechecked_after_previous_success(monkeypatch):
    case = real_case()
    read(case)
    approvals = dict(source_policy.REAL_SOURCE_APPROVALS)
    del approvals[case.bars[0].source_id]
    monkeypatch.setattr(source_policy, "REAL_SOURCE_APPROVALS", approvals)
    witness_bar_failure(monkeypatch, case, "SOURCE_NOT_VERIFIED")


@pytest.mark.parametrize(
    "flag", ["identity_verified", "usage_verified", "units_verified", "completion_verified"]
)
def test_each_real_source_use_flag_is_checked_beyond_valid_content_hash(monkeypatch, flag):
    case = real_case()
    original_hash = case.bars[0].content_hash
    case.bars[0].source_evidence[flag] = False
    reseal_bar(case, case.bars[0])
    assert case.bars[0].content_hash == original_hash
    witness_bar_failure(monkeypatch, case, "SOURCE_NOT_VERIFIED")


@pytest.mark.parametrize(
    "change,reason",
    [
        ("non_boolean_use", "SOURCE_EVIDENCE_INVALID"),
        ("future_review", "EVIDENCE_NOT_YET_AVAILABLE"),
        ("start_after_bar", "SOURCE_COVERAGE_INCOMPLETE"),
        ("end_before_bar", "SOURCE_COVERAGE_INCOMPLETE"),
        ("blank_reference", "SOURCE_EVIDENCE_INVALID"),
        ("publication_before_completion", "PUBLICATION_TIME_INVALID"),
    ],
)
def test_real_source_metadata_deep_reasons_survive_local_calendar_projection(
    monkeypatch, change, reason
):
    case = real_case()
    bar = case.bars[0]
    if change == "non_boolean_use":
        bar.source_evidence["usage_verified"] = 1
    elif change == "future_review":
        bar.source_evidence["reviewed_at"] = utc_string(case.snapshot.cutoff + timedelta(seconds=1))
    elif change == "start_after_bar":
        bar.source_evidence["covered_start"] = (bar.trading_date + timedelta(days=1)).isoformat()
    elif change == "end_before_bar":
        bar.source_evidence["covered_end"] = (bar.trading_date - timedelta(days=1)).isoformat()
    elif change == "blank_reference":
        bar.source_evidence["evidence_refs"] = [" "]
    else:
        bar.source_published_at = bar.completed_at - timedelta(seconds=1)
    reseal_bar(case, bar)
    witness_bar_failure(monkeypatch, case, reason)


def test_real_calendar_approval_withdrawal_is_checked_before_any_bar_projection(monkeypatch):
    case = real_case()
    read(case)
    approvals = dict(source_policy.REAL_CALENDAR_APPROVALS)
    del approvals[case.calendar.calendar_id]
    monkeypatch.setattr(source_policy, "REAL_CALENDAR_APPROVALS", approvals)
    with pytest.raises(input_contract.InputRejected) as rejected:
        full_calendar(case)
    assert rejected.value.code == "CALENDAR_NOT_APPROVED"
    monkeypatch.setattr(
        etf_seals, "validate_bar_seal", lambda *_a, **_kw: pytest.fail("BAR_BEFORE_CALENDAR")
    )
    with pytest.raises(etf_seals.EtfSealRejected):
        read(case)


@pytest.mark.parametrize(
    "change,reason",
    [
        ("other_close", "CALENDAR_REVIEW_MISMATCH"),
        ("other_missing", "CALENDAR_INVALID"),
        ("other_duplicate", "CALENDAR_ORDER_INVALID"),
        ("future_as_of", "EVIDENCE_NOT_YET_AVAILABLE"),
        ("foreign_calendar", "CALENDAR_NOT_APPROVED"),
        ("wrong_timezone", "CALENDAR_BINDING_MISMATCH"),
        ("blank_reference", "CALENDAR_INVALID"),
    ],
)
def test_rehashed_full_real_calendar_poison_cannot_hide_outside_selected_bar(
    monkeypatch, change, reason
):
    case = real_case()
    read(case)
    original_id = case.stored.id
    assert case.stored.sessions[5]["trading_date"] != case.bars[0].trading_date.isoformat()
    if change == "other_close":
        close = case.calendar.sessions[5].close_at + timedelta(minutes=1)
        case.stored.sessions[5]["close_at"] = utc_string(close)
    elif change == "other_missing":
        del case.stored.sessions[5]
    elif change == "other_duplicate":
        case.stored.sessions[5] = deepcopy(case.stored.sessions[4])
    elif change == "future_as_of":
        case.stored.as_of = case.snapshot.cutoff + timedelta(seconds=1)
        case.stored.evidence["as_of"] = utc_string(case.stored.as_of)
    elif change == "foreign_calendar":
        case.stored.evidence["calendar_id"] = "unreviewed-calendar"
    elif change == "wrong_timezone":
        case.stored.timezone = case.stored.evidence["timezone"] = "UTC"
    else:
        case.stored.evidence["evidence_refs"] = [" "]
    reseal_calendar(case)
    assert case.stored.id != original_id
    with pytest.raises(input_contract.InputRejected) as rejected:
        full_calendar(case)
    assert rejected.value.code == reason
    monkeypatch.setattr(
        etf_seals, "validate_bar_seal", lambda *_a, **_kw: pytest.fail("BAR_BEFORE_CALENDAR")
    )
    with pytest.raises(etf_seals.EtfSealRejected):
        read(case)


@pytest.mark.parametrize(
    "change", ["gap", "order", "duplicate_bar", "boolean_position", "position_gap", "orphan"]
)
def test_full_membership_guards_are_not_replaced_by_per_bar_session_lookup(monkeypatch, change):
    case = detached_case(count=20)
    full_calendar(case)
    if change == "gap":
        del case.members[10]
        case.members = [(index, bar) for index, (_, bar) in enumerate(case.members)]
    elif change == "order":
        case.members[5], case.members[6] = (5, case.members[6][1]), (6, case.members[5][1])
    elif change == "duplicate_bar":
        case.members[5] = (5, case.members[4][1])
    elif change == "boolean_position":
        case.members[0] = (False, case.members[0][1])
    elif change == "position_gap":
        case.members[5] = (30, case.members[5][1])
    else:
        case.members[5] = (5, None)
    case.snapshot.quality["sample_count"] = len(case.members)
    if change != "orphan":
        reseal_publication(case)
    monkeypatch.setattr(
        etf_seals, "validate_bar_seal", lambda *_a, **_kw: pytest.fail("BAR_BEFORE_MEMBERSHIP")
    )
    with pytest.raises(etf_seals.EtfSealRejected):
        read(case)


def test_saved_5001_members_are_rejected_before_bar_work_with_bounded_query(monkeypatch):
    case = detached_case(count=5000)
    first = deepcopy(case.members[0][1])
    for key in ("trading_date", "completed_at", "received_at"):
        setattr(first, key, getattr(first, key) - timedelta(days=1))
    first.raw_hash = digest({"synthetic_extra_session": first.trading_date.isoformat()})
    for _, bar in case.members:
        bar.source_evidence["covered_start"] = first.trading_date.isoformat()
    first.source_evidence["covered_start"] = first.trading_date.isoformat()
    case.members.insert(0, (0, first))
    case.members = [(index, bar) for index, (_, bar) in enumerate(case.members)]
    case.calendar.covered_start = first.trading_date
    case.calendar.evidence["covered_start"] = first.trading_date.isoformat()
    case.calendar.sessions.insert(
        0,
        {
            "trading_date": first.trading_date.isoformat(),
            "close_at": utc_string(first.completed_at),
        },
    )
    case.snapshot.quality["sample_count"] = 5001
    reseal_bar(case, first)
    reseal_calendar(case)
    calendar = full_calendar(case)
    assert len(calendar.sessions) == 5001
    input_contract.validate_bar_seal(
        first,
        identity=identity(case),
        calendar=calendar,
        mode="fixture",
        receipt_cutoff=case.snapshot.cutoff,
    )
    limits = []

    def bounded(query):
        limits.append(query._limit_clause.value)
        return case.members

    monkeypatch.setattr(case.session, "execute", bounded)
    monkeypatch.setattr(
        etf_seals, "validate_bar_seal", lambda *_a, **_kw: pytest.fail("BAR_BEFORE_COUNT_CAP")
    )
    with pytest.raises(etf_seals.EtfSealRejected):
        read(case)
    assert limits == [5001]
