"""Exact immutable source decisions and real valuation math without resources."""

from copy import deepcopy
from datetime import timedelta, timezone

import pytest
from sqlalchemy import select
from test_confirmation_source_results_fixtures import _fact
from test_immutable_valuation_proof_fixtures import MODES, fixture_case
from test_valuation_source_results import Session

from laicai.execution import accounts, replay, valuation_audit, valuation_service, valuation_sources
from laicai.execution.resume_gate import registry_payload
from laicai.execution.valuation_models import SimulationValuationReport
from laicai.market.models import BarRevision, Observation
from laicai.platform import account_prefix_proof as prefix
from laicai.platform import immutable_valuation_proof as proof


@pytest.fixture(autouse=True)
def forbid_live_source_lock_or_write(monkeypatch):
    def forbidden(*_args, **_kwargs):
        pytest.fail("mutable state, locks, sources and financial writers forbidden")

    for module, names in (
        (accounts, ("_row", "_reconstruct", "read_account", "_append", "_command")),
        (valuation_service, ("refresh", "history")),
        (valuation_sources, ("load", "_load")),
        (valuation_audit, ("verify",)),
    ):
        for name in names:
            monkeypatch.setattr(module, name, forbidden)
    monkeypatch.setattr(valuation_sources, "PROVIDERS", object())
    monkeypatch.setattr(valuation_sources, "TRUSTED_REGISTRY", object())


def reproduce(fixture, *, session=None, through=None):
    return proof.reproduce_valuation_report(
        session or Session(fixture),
        fixture.row,
        fixture.facts,
        fixture.report,
        recorded_through=fixture.checked_at if through is None else through,
    )


def reseal(fixture):
    report = fixture.report
    report.input_hash = replay.digest(report.inputs)
    report.manifest_hash = replay.digest(report.manifest)
    report.state_hash = replay.digest(report.account_payload)
    report.id = replay.digest(
        valuation_service._identity(
            fixture.row,
            report.account_revision,
            report.state_hash,
            report.as_of,
            report.input_hash,
            report.manifest_hash,
        )
    )
    report.payload.update(
        report_id=report.id,
        account_revision=report.account_revision,
        account_state_hash=report.state_hash,
        status=report.status,
        as_of=replay.encode(report.as_of),
        known_at=replay.encode(report.known_at),
        published_at=replay.encode(report.recorded_at),
    )
    report.payload_hash = replay.digest(report.payload)


def rejected(fixture, reason=None, *, session=None, through=None):
    with pytest.raises(prefix._Rejected) as caught:
        reproduce(fixture, session=session, through=through)
    if reason is not None:
        assert caught.value.reason == reason
    assert str(caught.value) == caught.value.reason
    return caught.value.reason


@pytest.mark.parametrize("mode", sorted(MODES))
def test_all_normal_complete_incomplete_and_rejected_input_modes_reproduce(mode):
    fixture = fixture_case(mode)
    before = deepcopy((vars(fixture.row), vars(fixture.report)))
    saved = reproduce(fixture)
    assert saved == fixture.report.payload
    assert saved["status"] == ("complete" if mode in {"complete", "cash"} else "incomplete")
    assert before == (vars(fixture.row), vars(fixture.report))
    saved["components"]["cash"] = "changed returned copy"
    assert fixture.report.payload["components"]["cash"] != saved["components"]["cash"]


def test_missing_price_is_not_falsely_reclassified_as_a_source_rejection():
    fixture = fixture_case("missing")
    assert fixture.report.inputs["supplied"]["prices"] == []
    assert fixture.report.inputs["accepted_prices"] == []
    assert fixture.report.inputs["reasons"] == []
    saved = reproduce(fixture)
    assert "PRICE_MISSING" in {value["code"] for value in saved["reasons"]}
    assert saved["components"]["equity"] is None
    assert saved["components"]["cash"] != "0"


def test_incomplete_preserves_valid_price_cash_and_sources_but_not_total_value():
    fixture = fixture_case("actions_unapproved")
    saved = reproduce(fixture)
    assert saved["sources"] and saved["positions"][0]["unit_price"] is not None
    assert saved["components"]["cash"] is not None
    assert saved["positions"][0]["market_value"] is None
    assert saved["components"]["held_market_value"] is None
    assert saved["components"]["equity"] is None


@pytest.mark.parametrize("mode", ["market_unapproved", "actions_unapproved", "both_unapproved"])
@pytest.mark.parametrize(
    "change", ["accept_rejected", "drop_reason", "add_reason", "reorder_reasons"]
)
def test_rehashed_acceptance_and_source_reasons_must_be_independently_derived(mode, change):
    fixture = fixture_case(mode)
    inputs = fixture.report.inputs
    if change == "accept_rejected":
        if mode != "actions_unapproved":
            inputs["accepted_prices"] = deepcopy(inputs["supplied"]["prices"])
        else:
            inputs["accepted_actions"] = deepcopy(inputs["supplied"]["actions"])
    elif change == "drop_reason":
        inputs["reasons"] = []
    elif change == "add_reason":
        inputs["reasons"].append("PRIVATE_FORGED_REASON")
    else:
        inputs["reasons"] = [*reversed(inputs["reasons"]), inputs["reasons"][0]]
    reseal(fixture)
    rejected(fixture, "INPUT_UNVERIFIED")


@pytest.mark.parametrize(
    "field,value",
    [("complete", None), ("recorded_at", None), ("events", [{"bad": True}]), ("currency", "USD")],
)
def test_rejected_action_economics_are_preserved_not_promoted_or_overvalidated(field, value):
    fixture = fixture_case("rejected_malformed_actions")
    fixture.report.inputs["supplied"]["actions"][field] = value
    reseal(fixture)
    assert reproduce(fixture) == fixture.report.payload
    assert fixture.report.inputs["accepted_actions"] is None


def test_approved_malformed_actions_cannot_use_the_rejected_input_decoder():
    fixture = fixture_case("complete")
    actions = fixture.report.inputs["supplied"]["actions"]
    actions["complete"] = 1
    fixture.report.inputs["accepted_actions"] = deepcopy(actions)
    approval = next(
        value for value in fixture.report.inputs["registry"] if value["category"] == "actions"
    )
    approval["normalized_hash"] = replay.digest(actions)
    reseal(fixture)
    rejected(fixture, "INPUT_UNVERIFIED")


@pytest.mark.parametrize(
    "kind", ["bar", "member", "publication", "future_publication", "adjusted", "currency"]
)
def test_unapproved_original_prices_still_require_their_real_immutable_source(kind):
    fixture = fixture_case("market_unapproved")
    session = Session(fixture)
    if kind == "bar":
        session.rows.pop((BarRevision, fixture.bar.id))
    elif kind == "member":
        fixture.member.bar_id = "f" * 64
    elif kind == "publication":
        session.rows.pop((Observation, fixture.publication.id))
    elif kind == "future_publication":
        fixture.publication.observed_at = fixture.report.known_at + timedelta(microseconds=1)
    elif kind == "adjusted":
        fixture.bar.price_basis = "adjusted"
    else:
        fixture.bar.currency = "USD"
    rejected(fixture, "INPUT_UNVERIFIED", session=session)


@pytest.mark.parametrize(
    "mutation",
    [
        "no_calendar_approval",
        "future_approval",
        "expired",
        "duplicate",
        "old_close",
        "unknown_contract",
        "extra_supplied",
        "duplicate_price",
    ],
)
def test_hard_original_source_gate_failure_cannot_be_saved_as_verified_incomplete(mutation):
    fixture = fixture_case("missing")
    inputs = fixture.report.inputs
    approval = next(value for value in inputs["registry"] if value["category"] == "calendar")
    if mutation == "no_calendar_approval":
        inputs["registry"] = [value for value in inputs["registry"] if value is not approval]
    elif mutation == "future_approval":
        approval["approved_at"] = replay.encode(fixture.report.known_at + timedelta(seconds=1))
    elif mutation == "expired":
        approval["valid_through"] = replay.encode(fixture.report.known_at)
    elif mutation == "duplicate":
        inputs["registry"].append(deepcopy(approval))
    elif mutation == "old_close":
        inputs["supplied"]["as_of"] = replay.encode(fixture.report.as_of - timedelta(seconds=1))
    elif mutation == "unknown_contract":
        inputs["contract"] = "valuation-input/unknown"
    elif mutation == "extra_supplied":
        inputs["supplied"]["private"] = True
    else:
        price = fixture.base.prices[0]
        inputs["supplied"]["prices"] = replay.encode((price, price))
    reseal(fixture)
    rejected(fixture, "INPUT_UNVERIFIED")


@pytest.mark.parametrize(
    "key,value",
    [
        ("account_revision", True),
        ("sequence", True),
        ("sequence", 0),
        ("account_revision", 99),
        ("account_id", "wrong"),
        ("binding_hash", "0" * 64),
    ],
)
def test_report_identity_and_counters_are_strict(key, value):
    fixture = fixture_case()
    setattr(fixture.report, key, value)
    rejected(fixture, "IDENTITY_MISMATCH")


@pytest.mark.parametrize(
    "field", ["id", "input_hash", "payload_hash", "manifest_hash", "state_hash"]
)
def test_exact_original_report_hashes_are_mandatory(field):
    fixture = fixture_case()
    setattr(fixture.report, field, "f" * 64)
    rejected(fixture, "HASH_MISMATCH")


@pytest.mark.parametrize("field", ["as_of", "known_at", "recorded_at"])
@pytest.mark.parametrize("bad", ["naive", "future"])
def test_report_clocks_are_original_aware_and_bounded(field, bad):
    fixture = fixture_case()
    setattr(
        fixture.report,
        field,
        fixture.checked_at.replace(tzinfo=None)
        if bad == "naive"
        else fixture.checked_at + timedelta(days=1),
    )
    rejected(fixture, "IDENTITY_MISMATCH")


@pytest.mark.parametrize(
    "kind", ["future_recording", "missing_fact", "wrong_account", "wrong_sequence"]
)
def test_caller_fixed_h_prefix_shape_and_registration_bound_are_defended(kind):
    fixture = fixture_case()
    if kind == "future_recording":
        fixture.facts[-1].recorded_at = fixture.checked_at + timedelta(days=1)
    elif kind == "missing_fact":
        fixture.facts.pop()
        rejected(fixture, "IDENTITY_MISMATCH")
        return
    elif kind == "wrong_account":
        fixture.facts[-1].account_id = "not-owner"
    else:
        fixture.facts[-1].sequence = True
    rejected(fixture, "PREFIX_UNAVAILABLE")


def test_later_same_timestamp_suffix_does_not_rewrite_original_r_or_report():
    fixture = fixture_case()
    expected = reproduce(fixture)
    current, fact = _fact(
        fixture.current,
        "archive",
        {"archived": True},
        key="archive-after-original-valuation",
        at=fixture.facts[-1].processed_at,
        sequence=3,
    )
    fixture.facts.append(fact)
    fixture.row.revision = 3
    fixture.row.state_hash = replay.account_hash(current)
    fixture.row.projection = {"untrusted_current_cache": True}
    assert reproduce(fixture) == expected
    assert fixture.report.account_revision == 2 < fixture.row.revision


def test_original_timezone_is_not_reinterpreted_by_a_later_instrument_setting():
    fixture = fixture_case("missing")
    before = reproduce(fixture)
    fixture.row.timezone = "Asia/Shanghai"
    assert reproduce(fixture) == before


def test_equivalent_pg_offset8_clocks_return_utc_detached_copy_without_mutation():
    fixture = fixture_case()
    expected = reproduce(fixture)
    local = timezone(timedelta(hours=8))
    for name in ("as_of", "known_at", "recorded_at"):
        setattr(fixture.report, name, getattr(fixture.report, name).astimezone(local))
    fixture.row.created_at = fixture.row.created_at.astimezone(local)
    for fact in fixture.facts:
        fact.processed_at = fact.processed_at.astimezone(local)
        fact.recorded_at = fact.recorded_at.astimezone(local)
    before = deepcopy(vars(fixture.report))
    session = Session(fixture)
    read = proof.read_valuation_report(session, fixture.report.id)
    assert all(getattr(read, name).utcoffset() == timedelta(0) for name in proof._TIMES)
    assert reproduce(fixture) == expected
    assert vars(fixture.report) == before
    assert fixture.report.recorded_at.utcoffset() == timedelta(hours=8)


@pytest.mark.parametrize("mutation", ["boolean_alias", "integer_alias", "float"])
def test_resealed_payload_json_types_are_not_python_equal_aliases(mutation):
    fixture = fixture_case("cash" if mutation == "boolean_alias" else "complete")
    if mutation == "boolean_alias":
        fixture.report.payload["account_revision"] = False
    elif mutation == "integer_alias":
        fixture.report.payload["positions"] = [
            {**fixture.report.payload["positions"][0], "quantity": 1000}
        ]
    else:
        fixture.report.payload["account_revision"] = 2.0
        rejected(fixture, "HASH_MISMATCH")
        return
    fixture.report.payload_hash = replay.digest(fixture.report.payload)
    rejected(fixture, "HASH_MISMATCH")


def test_resealed_wrong_amount_and_reason_cannot_replace_real_calculation():
    fixture = fixture_case("both_unapproved")
    fixture.report.payload["components"]["cash"] = "1"
    fixture.report.payload["reasons"] = []
    fixture.report.payload_hash = replay.digest(fixture.report.payload)
    rejected(fixture, "HASH_MISMATCH")


def test_resealed_old_runtime_remains_closed():
    fixture = fixture_case()
    fixture.report.manifest["contract"] = "old-runtime"
    reseal(fixture)
    rejected(fixture, "RUNTIME_UNAVAILABLE")


def test_read_exact_id_uses_only_immutable_columns_and_never_autoflushes():
    fixture = fixture_case()
    session = Session(fixture)
    result = proof.read_valuation_report(session, fixture.report.id)
    assert vars(result) == vars(fixture.report)
    result.inputs["reasons"].append("RETURNED_COPY_ONLY")
    assert fixture.report.inputs["reasons"] == []
    statement = select(*(getattr(SimulationValuationReport, name) for name in proof._REPORT_FIELDS))
    assert "FOR UPDATE" not in str(statement)
    assert set(statement.selected_columns.keys()) == set(proof._REPORT_FIELDS)


def test_missing_exact_report_and_unknown_storage_errors_are_closed():
    fixture = fixture_case()
    session = Session(fixture)
    with pytest.raises(prefix._Rejected) as missing:
        proof.read_valuation_report(session, "f" * 64)
    assert missing.value.reason == "MISSING_REFERENCE"
    session.failure = RuntimeError("postgresql://private:secret@host/db?credential=secret")
    with pytest.raises(prefix._Rejected) as failed:
        proof.read_valuation_report(session, fixture.report.id)
    assert failed.value.reason == "PREFIX_UNAVAILABLE"
    assert "secret" not in str(failed.value)


@pytest.mark.parametrize("kind", ["depth", "rows", "float"])
def test_rejected_original_wire_has_resource_and_json_type_bounds(kind, monkeypatch):
    fixture = fixture_case("rejected_malformed_actions")
    value = fixture.report.inputs["supplied"]["actions"]
    if kind == "depth":
        monkeypatch.setattr(proof, "MAX_WIRE_DEPTH", 3)
    elif kind == "rows":
        monkeypatch.setattr(proof, "MAX_INPUT_ROWS", 1)
    else:
        value["complete"] = 1.0
        rejected(fixture, "HASH_MISMATCH")
        return
    rejected(fixture, "INPUT_UNVERIFIED")


def test_approval_duration_and_boolean_flags_roundtrip_exactly():
    fixture = fixture_case()
    assert registry_payload(fixture.registry) == fixture.report.inputs["registry"]
    fixture.report.inputs["registry"][0]["max_age"]["microseconds"] = True
    reseal(fixture)
    rejected(fixture, "INPUT_UNVERIFIED")
