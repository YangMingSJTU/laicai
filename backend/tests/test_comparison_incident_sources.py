"""Bounded hash/head proof fixtures; no database, replay or price provider.

These intentionally do not prove every valuation point or comparison arithmetic.
The counterexample below fixes that limitation as part of the public contract.
"""

from contextlib import contextmanager
from copy import deepcopy
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from sqlalchemy.dialects import postgresql
from test_comparison_alerts import HIDDEN, OWNER, PAIR
from test_comparison_alerts import row as diagnostic_row

from laicai.execution import comparison_service, kernel, replay
from laicai.platform import comparison_alerts
from laicai.platform import comparison_incident_sources as sources
from laicai.platform import incident_contract as contract
from laicai.platform.incident_schemas import IncidentBinding, IncidentRow, IncidentSnapshot

NOW = datetime(2026, 10, 16, 10, tzinfo=UTC)
PRIVATE = "postgresql://PRIVATE_PASSWORD@private-host/private-source"
RUNTIME = {
    "contract": "comparison-runtime/v1",
    "account_runtime": {"contract": "forward-account/v7"},
}


def seal(row, report):
    """Seal a controlled test envelope, not a real financial report producer."""
    report["input_hash"] = replay.digest(report["inputs"])
    report["manifest_hash"] = replay.digest(report["manifest"])
    report["id"] = replay.digest(
        {
            "pair_id": report["pair_id"],
            "input_hash": report["input_hash"],
            "manifest_hash": report["manifest_hash"],
        }
    )
    report["payload"]["report_id"] = report["id"]
    report["payload_hash"] = replay.digest(report["payload"])
    row.update(last_report_id=report["id"], last_input_hash=report["input_hash"])


def fixture(*, zero=False):
    created, checked = NOW - timedelta(days=3), NOW - timedelta(minutes=5)
    row = diagnostic_row(
        pair_created_at=created,
        status="ready",
        reason_code=None,
        last_checked_at=checked,
        next_check_at=checked + timedelta(minutes=1),
    )
    rules = {"lot_size": "100", "private_fixture": PRIVATE}
    plan = {
        "instrument_id": row["strategy_instrument_id"],
        "rules": rules,
        "private_fixture": PRIVATE,
    }
    heads, marks = {}, {}
    for side, account, revision, watermark in (
        ("strategy", OWNER, 2, 7),
        ("benchmark", HIDDEN, 3, 9),
    ):
        revision, watermark = (0, 0) if zero else (revision, watermark)
        binding = {
            "data_mode": "fixture",
            "instrument_id": row[f"{side}_instrument_id"],
            "currency": row[f"{side}_currency"],
            "initial_state": "running",
            "role": side,
            "pair_id": PAIR,
            "rules": rules,
            "benchmark": {"status": "configured", "pair_id": PAIR},
        }
        if side == "benchmark":
            binding["benchmark"].update(strategy_decision=False, plan=plan)
        state = (
            replay.account_hash(kernel.Account(account, "CNY", Decimal("100000"), created))
            if zero
            else ("b" if side == "strategy" else "c") * 64
        )
        row.update(
            {
                f"{side}_created_at": created,
                f"{side}_release_id": "40000000-0000-4000-8000-000000000001",
                f"{side}_initial_cash": Decimal("100000"),
                f"{side}_binding": binding,
                f"{side}_binding_hash": replay.digest(binding),
                f"{side}_state_hash": state,
                f"current_{side}_revision": revision,
                f"last_{side}_revision": revision,
                f"{side}_maximum_fact_sequence": revision if revision else None,
                f"current_{side}_valuation_sequence": watermark,
                f"last_{side}_valuation_sequence": watermark,
                f"{side}_valuation_checked_at": checked - timedelta(minutes=1),
                f"{side}_head_id": ("d" if side == "strategy" else "e") * 64 if revision else None,
                f"{side}_head_account_id": account if revision else None,
                f"{side}_head_sequence": revision if revision else None,
                f"{side}_head_result_hash": state if revision else None,
                f"{side}_head_processed_at": checked - timedelta(minutes=2) if revision else None,
                f"{side}_watermark_account_id": account if watermark else None,
                f"{side}_watermark_sequence": watermark if watermark else None,
                f"{side}_watermark_recorded_at": NOW - timedelta(hours=3) if watermark else None,
                # The original negative reader uses its own current/seen scalar aliases.
                f"{side}_current_account_id": account if watermark else None,
                f"{side}_current_sequence": watermark if watermark else None,
                f"{side}_current_recorded_at": NOW - timedelta(hours=3) if watermark else None,
                f"{side}_seen_account_id": account if watermark else None,
                f"{side}_seen_sequence": watermark if watermark else None,
                f"{side}_seen_recorded_at": NOW - timedelta(hours=3) if watermark else None,
            }
        )
        heads[side], marks[side] = {"revision": revision, "state_hash": state}, watermark
    row["policy"] = {
        "contract": "benchmark-pair/v1",
        "strategy_binding_hash": row["strategy_binding_hash"],
        "benchmark_binding_hash": row["benchmark_binding_hash"],
        "plan": plan,
    }
    row["policy_hash"] = replay.digest(row["policy"])
    pair_input = {
        "id": PAIR,
        "strategy_account_id": OWNER,
        "benchmark_account_id": HIDDEN,
        "instrument_id": row["strategy_instrument_id"],
        "currency": "CNY",
        "initial_cash": "100000",
        "created_at": replay.encode(created),
        "strategy_binding_hash": row["strategy_binding_hash"],
        "benchmark_binding_hash": row["benchmark_binding_hash"],
        "policy_hash": row["policy_hash"],
    }
    end, known, recorded = (
        NOW - timedelta(hours=2),
        NOW - timedelta(hours=2) + timedelta(minutes=1),
        NOW - timedelta(hours=2) + timedelta(minutes=2),
    )
    report = {
        "id": "f" * 64,
        "sequence": 11,
        "pair_id": PAIR,
        "strategy_watermark": marks["strategy"],
        "benchmark_watermark": marks["benchmark"],
        "start_at": created,
        "end_at": end,
        "known_at": known,
        "recorded_at": recorded,
        "inputs": {
            "contract": "comparison-input/v1",
            "pair": pair_input,
            "heads": heads,
            "watermarks": marks,
            "valuation_blocks": {"strategy": [], "benchmark": []},
            "calendar": {"as_of": replay.encode(end), "private_fixture": PRIVATE},
            "points": [{"private_valuation_reference": PRIVATE}],
        },
        "manifest": deepcopy(RUNTIME),
        "status": "complete",
        "payload": {
            "contract": "account-comparison/v1",
            "pair_id": PAIR,
            "currency": "CNY",
            "data_mode": "fixture",
            "start_at": replay.encode(created),
            "end_at": replay.encode(end),
            "known_at": replay.encode(known),
            "published_at": replay.encode(recorded),
            "status": "complete",
            "reasons": [],
            "points": [{"private_price": PRIVATE}],
            "summary": {"status": "complete", "private_fixture": PRIVATE},
        },
    }
    seal(row, report)
    old = deepcopy(row)
    old.update(
        status="blocked",
        reason_code="COMPARISON_PRICE_CORRUPT",
        last_checked_at=NOW - timedelta(minutes=30),
        next_check_at=NOW - timedelta(minutes=15),
    )
    item = comparison_alerts._project(old, scope="fixture", checked_at=NOW)
    binding = IncidentBinding(
        source_scope="fixture",
        source_type="task",
        source_key="account_comparison",
        source_id=item["id"],
        instrument_id=item["instrument_id"],
    )
    target = IncidentRow(
        incident_id=contract.binding_id(binding),
        binding=binding,
        first_detected_at=NOW - timedelta(minutes=20),
        version=1,
        event_id="1" * 64,
        state="open",
        snapshot=IncidentSnapshot(task=item, scan=None, monitor=None),
        source_occurred_at=item["occurred_at"],
        detected_at=NOW - timedelta(minutes=20),
        recorded_at=NOW - timedelta(minutes=20),
        acknowledgement=None,
        history_terminal=False,
    )
    return row, report, target


class Rows(list):
    def mappings(self):
        return self


class Session:
    def __init__(self, jobs, reports, *, database="laicai_test_comparison_incidents"):
        self.jobs, self.reports = jobs, reports
        self.database = self.connected = database
        self.statements, self.scalar_calls = [], []
        self.inside = False
        self.fail = False
        self.flush = Mock(side_effect=AssertionError("No flush"))
        self.commit = Mock(side_effect=AssertionError("No commit"))

    @property
    @contextmanager
    def no_autoflush(self):
        self.inside = True
        try:
            yield
        finally:
            self.inside = False

    def get_bind(self):
        return SimpleNamespace(engine=SimpleNamespace(url=SimpleNamespace(database=self.database)))

    def get(self, model, identifier):
        return SimpleNamespace(
            id=identifier, verification_status="fixture", venue="TEST", currency="CNY"
        )

    def scalar(self, statement):
        assert self.inside
        self.scalar_calls.append(str(statement))
        return self.connected

    def execute(self, statement):
        assert self.inside
        self.statements.append(statement)
        if self.fail:
            raise RuntimeError(PRIVATE)
        if len(self.statements) == 1:
            return Rows(deepcopy(self.jobs))
        identifiers = statement.compile().params["id_1"]
        return Rows(deepcopy([row for row in self.reports if row["id"] in identifiers]))


@pytest.fixture(autouse=True)
def runtime(monkeypatch):
    manifest = Mock(return_value=deepcopy(RUNTIME))
    monkeypatch.setattr(comparison_service, "manifest", manifest)
    forbidden = Mock(side_effect=AssertionError("No financial replay, report math or provider"))
    for name in ("refresh", "verify_report", "_build_inputs"):
        monkeypatch.setattr(comparison_service, name, forbidden)
    monkeypatch.setattr(comparison_service.comparison_sources, "load", forbidden)
    monkeypatch.setattr(comparison_service.comparison, "evaluate", forbidden)
    return manifest


def collect(row, report, target, *, at=NOW):
    return sources.collect_comparison_candidates(
        Session([row], [report]), scope="fixture", checked_at=at, targets=[target]
    )


def after(target, finding, *, detected=NOW, state=None):
    value = target.model_dump()
    value.update(
        version=target.version + 1,
        event_id="2" * 64,
        state=state or finding.state,
        snapshot=finding.snapshot.model_dump(),
        source_occurred_at=finding.source_occurred_at,
        detected_at=detected,
        recorded_at=detected,
        acknowledgement=None,
    )
    return IncidentRow.model_validate(value)


@pytest.mark.parametrize("zero", [False, True])
def test_later_ready_proves_only_exact_hashes_and_both_heads_without_private_json(zero):
    row, report, target = fixture(zero=zero)
    (finding,) = collect(row, report, target)
    evidence = finding.snapshot.comparison
    contract.validate_finding(finding, detected_at=NOW)
    assert finding.state == "recovered" and finding.binding == target.binding
    assert finding.source_occurred_at == evidence.source_checked_at == row["last_checked_at"]
    assert evidence.object_id == OWNER and evidence.currency == "CNY"
    assert evidence.reference_at == target.snapshot.task.occurred_at
    assert evidence.next_check_at < NOW  # Planned scan time does not prove execution/liveness.
    assert evidence.report.report_id == row["last_report_id"]
    assert evidence.report.recorded_at < evidence.reference_at
    assert evidence.report.verification == "hash_and_heads"
    for side in sources.SIDES:
        assert getattr(evidence, f"checked_{side}_revision") == row[f"current_{side}_revision"]
        assert (
            getattr(evidence, f"checked_{side}_valuation_sequence")
            == row[f"current_{side}_valuation_sequence"]
        )
    public = finding.model_dump_json()
    for private in (
        PRIVATE,
        HIDDEN,
        "policy",
        '"inputs"',
        '"points"',
        '"summary"',
        "private_fixture",
    ):
        assert private not in public


def test_reuses_exact_old_complete_id_not_later_incomplete_report(runtime):
    row, report, target = fixture()
    newer = deepcopy(report)
    newer.update(
        id="0" * 64, sequence=999, status="incomplete", recorded_at=NOW - timedelta(minutes=1)
    )
    session = Session([row], [report, newer])
    (finding,) = sources.collect_comparison_candidates(
        session, scope="fixture", checked_at=NOW, targets=[target]
    )
    assert finding.snapshot.comparison.report.report_id == report["id"]
    assert session.statements[1].compile().params["id_1"] == [report["id"]]
    runtime.assert_called_once_with()


def test_self_consistent_wrong_point_and_summary_math_is_not_a_full_report_verification():
    row, report, target = fixture()
    report["payload"]["points"] = [
        {"strategy_equity": "1", "benchmark_equity": "2", "strategy_return": "9000"}
    ]
    report["payload"]["summary"] = {
        "status": "complete",
        "strategy_return": "-8000",
        "excess_return": "12345",
    }
    seal(row, report)
    (finding,) = collect(row, report, target)
    assert finding.state == "recovered"
    assert finding.snapshot.comparison.report.verification == "hash_and_heads"
    assert "9000" not in finding.model_dump_json() and "12345" not in finding.model_dump_json()


@pytest.mark.parametrize("side", sources.SIDES)
@pytest.mark.parametrize(
    "changes",
    [
        {"revision": True},
        {"revision": -1},
        {"revision": 2**53},
        {"last_revision": 1},
        {"maximum_fact_sequence": 99},
        {"maximum_fact_sequence": False},
        {"state_hash": "bad"},
        {"head_id": "bad"},
        {"head_account_id": "40000000-0000-4000-8000-000000000001"},
        {"head_sequence": True},
        {"head_sequence": 1},
        {"head_result_hash": "0" * 64},
        {"head_processed_at": NOW},
        {"head_processed_at": NOW.replace(tzinfo=None)},
        {"valuation_sequence": True},
        {"last_valuation_sequence": 1},
        {"watermark_account_id": "40000000-0000-4000-8000-000000000001"},
        {"watermark_sequence": True},
        {"watermark_sequence": 99},
        {"watermark_recorded_at": NOW},
        {"valuation_checked_at": NOW},
        {"valuation_checked_at": NOW.replace(tzinfo=None)},
    ],
)
def test_each_exact_current_side_fact_and_max_valuation_anchor_is_required(side, changes):
    row, report, target = fixture()
    for key, value in changes.items():
        prefix = (
            "current_" + side + "_"
            if key in {"revision", "valuation_sequence"}
            else "last_" + side + "_"
            if key.startswith("last_")
            else side + "_"
        )
        row[prefix + (key.removeprefix("last_") if key.startswith("last_") else key)] = value
    assert collect(row, report, target)[0].state == "unverified"


@pytest.mark.parametrize("side", sources.SIDES)
@pytest.mark.parametrize(
    "field,value",
    [
        ("head_id", "0" * 64),
        ("maximum_fact_sequence", False),
        ("watermark_sequence", 0),
        ("watermark_account_id", OWNER),
        ("state_hash", "0" * 64),
    ],
)
def test_zero_revision_or_watermark_requires_exact_opening_and_null_anchors(side, field, value):
    row, report, target = fixture(zero=True)
    row[side + "_" + field] = value
    assert collect(row, report, target)[0].state == "unverified"


@pytest.mark.parametrize(
    "changes",
    [
        {"pair_id": None},
        {"pair_strategy_account_id": HIDDEN},
        {"pair_benchmark_account_id": OWNER},
        {"strategy_account_id": None},
        {"benchmark_account_id": None},
        {"strategy_role": "benchmark"},
        {"benchmark_role": "strategy"},
        {"strategy_data_mode": "real"},
        {"benchmark_data_mode": "real"},
        {"strategy_instrument_id": "TEST:other"},
        {"benchmark_instrument_id": "TEST:other"},
        {"strategy_currency": "USD"},
        {"benchmark_currency": "USD"},
        {"strategy_created_at": NOW},
        {"benchmark_created_at": NOW},
        {"strategy_initial_cash": Decimal("NaN")},
        {"strategy_initial_cash": "100000"},
        {"benchmark_initial_cash": Decimal("1")},
        {"benchmark_release_id": "private"},
        {"strategy_binding_hash": "0" * 64},
        {"benchmark_binding_hash": "0" * 64},
        {"policy_hash": "0" * 64},
        {"policy": {"private_fixture": PRIVATE}},
        {"reason_code": PRIVATE},
        {"last_report_id": PRIVATE},
        {"last_report_id": []},
        {"last_input_hash": "0" * 64},
        {"next_check_at": None},
        {"next_check_at": NOW - timedelta(hours=1)},
        {"last_checked_at": NOW + timedelta(microseconds=1)},
        {"last_checked_at": NOW.replace(tzinfo=None)},
        {"last_checked_at": NOW - timedelta(minutes=30)},
    ],
)
def test_invalid_ready_is_opaque_unverified_never_private_or_success(changes):
    row, report, target = fixture()
    row.update(changes)
    (finding,) = collect(row, report, target)
    evidence = finding.snapshot.comparison
    assert finding.state == "unverified" and finding.source_occurred_at is None
    assert evidence.object_id == OWNER and evidence.reference_at == NOW
    assert (
        evidence.reference_kind == "platform_observation"
        and evidence.basis_event_id == target.event_id
    )
    assert evidence.verification == "unverified"
    assert evidence.source_checked_at is evidence.next_check_at is evidence.report is None
    assert evidence.checked_strategy_revision is evidence.checked_benchmark_revision is None
    assert (
        evidence.checked_strategy_valuation_sequence
        is evidence.checked_benchmark_valuation_sequence
        is None
    )
    assert PRIVATE not in finding.model_dump_json() and HIDDEN not in finding.model_dump_json()
    contract.validate_finding(finding, detected_at=NOW)


@pytest.mark.parametrize(
    "field,value",
    [
        ("sequence", False),
        ("pair_id", "0" * 64),
        ("status", "incomplete"),
        ("start_at", NOW - timedelta(days=2)),
        ("end_at", NOW),
        ("known_at", NOW),
        ("recorded_at", NOW),
        ("known_at", NOW.replace(tzinfo=None)),
        ("strategy_watermark", 0),
        ("benchmark_watermark", True),
        ("input_hash", "0" * 64),
        ("manifest_hash", "0" * 64),
        ("payload_hash", "0" * 64),
        ("inputs", {"private_fixture": PRIVATE}),
        ("manifest", {"private_fixture": PRIVATE}),
        ("payload", {"private_fixture": PRIVATE}),
    ],
)
def test_corrupt_pointed_envelope_is_not_recovery(field, value):
    row, report, target = fixture()
    report[field] = value
    assert collect(row, report, target)[0].state == "unverified"


@pytest.mark.parametrize(
    "field",
    ["pair", "heads", "watermarks", "valuation_blocks", "calendar", "contract", "points", "extra"],
)
def test_even_rehashed_input_metadata_must_match_pair_both_current_heads_and_watermarks(field):
    row, report, target = fixture()
    report["inputs"][field] = PRIVATE
    seal(row, report)
    assert collect(row, report, target)[0].state == "unverified"


@pytest.mark.parametrize(
    "field,value",
    [
        ("contract", "wrong"),
        ("pair_id", "0" * 64),
        ("data_mode", "real"),
        ("currency", "USD"),
        ("status", "incomplete"),
        ("reasons", [PRIVATE]),
        ("points", None),
        ("summary", {"status": "incomplete"}),
        ("known_at", replay.encode(NOW)),
        ("published_at", replay.encode(NOW)),
    ],
)
def test_even_rehashed_payload_metadata_must_match_fixed_report_envelope(field, value):
    row, report, target = fixture()
    report["payload"][field] = value
    seal(row, report)
    assert collect(row, report, target)[0].state == "unverified"


def test_rehashed_pair_bindings_and_policy_still_check_original_role_and_rules():
    row, report, target = fixture()
    row["benchmark_binding"]["benchmark"]["strategy_decision"] = True
    row["benchmark_binding_hash"] = replay.digest(row["benchmark_binding"])
    row["policy"]["benchmark_binding_hash"] = row["benchmark_binding_hash"]
    row["policy_hash"] = replay.digest(row["policy"])
    report["inputs"]["pair"].update(
        benchmark_binding_hash=row["benchmark_binding_hash"], policy_hash=row["policy_hash"]
    )
    seal(row, report)
    assert collect(row, report, target)[0].state == "unverified"


def test_regressed_heads_or_global_valuation_watermarks_do_not_recover_old_incident():
    row, report, target = fixture()
    for side in sources.SIDES:
        row[f"current_{side}_revision"] = row[f"last_{side}_revision"] = row[
            f"{side}_maximum_fact_sequence"
        ] = row[f"{side}_head_sequence"] = 1
        report["inputs"]["heads"][side]["revision"] = 1
        row[f"current_{side}_valuation_sequence"] = row[f"last_{side}_valuation_sequence"] = row[
            f"{side}_watermark_sequence"
        ] = 1
        report["inputs"]["watermarks"][side] = report[side + "_watermark"] = 1
    seal(row, report)
    assert collect(row, report, target)[0].state == "unverified"


@pytest.mark.parametrize("side", sources.SIDES)
def test_latest_incomplete_valuation_advances_global_max_even_if_old_complete_pointer_is_retained(
    side,
):
    row, report, target = fixture()
    # The scalar MAX represents the latest stored valuation regardless of status;
    # the comparison still points at its earlier complete input watermark.
    row[f"current_{side}_valuation_sequence"] += 1
    row[f"{side}_watermark_sequence"] += 1
    assert collect(row, report, target)[0].state == "unverified"


@pytest.mark.parametrize("side", sources.SIDES)
def test_watermark_cannot_regress_below_previous_source_even_with_resealed_report(side):
    row, report, target = fixture()
    for key in (
        f"current_{side}_valuation_sequence",
        f"last_{side}_valuation_sequence",
        f"{side}_watermark_sequence",
    ):
        row[key] = 1
    report["inputs"]["watermarks"][side] = report[side + "_watermark"] = 1
    seal(row, report)
    assert collect(row, report, target)[0].state == "unverified"


@pytest.mark.parametrize("side", sources.SIDES)
def test_financial_head_cannot_regress_below_previous_source_even_with_resealed_report(side):
    row, report, target = fixture()
    for key in (
        f"current_{side}_revision",
        f"last_{side}_revision",
        f"{side}_maximum_fact_sequence",
        f"{side}_head_sequence",
    ):
        row[key] = 1
    report["inputs"]["heads"][side]["revision"] = 1
    seal(row, report)
    assert collect(row, report, target)[0].state == "unverified"


@pytest.mark.parametrize("kind", ["job", "report", "missing_report"])
def test_duplicate_or_absent_ready_references_are_unverified_not_silently_healthy(kind):
    row, report, target = fixture()
    session = Session(
        [row, row] if kind == "job" else [row],
        [] if kind == "missing_report" else [report, report] if kind == "report" else [report],
    )
    findings = sources.collect_comparison_candidates(
        session, scope="fixture", checked_at=NOW, targets=[target]
    )
    assert len(findings) == 1 and findings[0].state == "unverified"


@pytest.mark.parametrize("status", ["waiting", "blocked", "incomplete"])
def test_nonready_job_is_left_to_original_diagnostic_reader(status, runtime):
    row, report, target = fixture()
    row["status"] = status
    assert collect(row, report, target) == []
    runtime.assert_not_called()


@pytest.mark.parametrize("runtime_error", [False, True])
def test_changed_or_unavailable_runtime_is_not_a_recovery(runtime, runtime_error):
    row, report, target = fixture()
    if runtime_error:
        runtime.side_effect = RuntimeError(PRIVATE)
    else:
        runtime.return_value = {"private_fixture": PRIVATE}
    (finding,) = collect(row, report, target)
    assert finding.state == "unverified" and PRIVATE not in finding.model_dump_json()


def test_invalid_future_source_does_not_recover_by_clock_catchup_without_new_record():
    row, report, target = fixture()
    row.update(last_checked_at=NOW + timedelta(minutes=1), next_check_at=NOW + timedelta(minutes=2))
    (rejected,) = collect(row, report, target)
    previous = after(target, rejected)
    later = NOW + timedelta(minutes=3)
    (unchanged,) = collect(row, report, previous, at=later)
    assert unchanged.state == "unverified"
    assert (
        unchanged.snapshot.comparison.record_fingerprint
        == rejected.snapshot.comparison.record_fingerprint
    )
    assert contract.semantic_signature(unchanged) == contract.semantic_signature(rejected)
    row.update(
        last_checked_at=later - timedelta(seconds=1), next_check_at=later + timedelta(minutes=1)
    )
    (recovered,) = collect(row, report, previous, at=later)
    assert recovered.state == "recovered"
    assert recovered.snapshot.comparison.reference_at == NOW
    assert (
        recovered.snapshot.comparison.record_fingerprint
        != rejected.snapshot.comparison.record_fingerprint
    )


def test_successful_ready_is_quiet_even_later_but_regressed_source_is_unverified():
    row, report, target = fixture()
    (recovered,) = collect(row, report, target)
    previous = after(target, recovered)
    assert collect(row, report, previous) == []
    row.update(last_checked_at=NOW - timedelta(minutes=1), next_check_at=NOW + timedelta(minutes=1))
    assert collect(row, report, previous) == []
    row.update(last_checked_at=NOW - timedelta(minutes=6), next_check_at=NOW - timedelta(minutes=5))
    assert collect(row, report, previous)[0].state == "unverified"


def test_copied_verified_but_unverified_head_needs_genuinely_later_new_source():
    row, report, target = fixture()
    (recovered,) = collect(row, report, target)
    copied = after(target, recovered, state="unverified")
    assert collect(row, report, copied)[0].state == "unverified"
    row.update(last_checked_at=NOW - timedelta(minutes=1), next_check_at=NOW + timedelta(minutes=1))
    assert collect(row, report, copied)[0].state == "recovered"


def test_non_utc_database_presentation_has_same_fingerprint_and_utc_public_clocks():
    row, report, target = fixture()
    (original,) = collect(row, report, target)
    offset = timezone(timedelta(hours=8))
    for value in (row, report):
        for key, clock in value.items():
            if isinstance(clock, datetime):
                value[key] = clock.astimezone(offset)
    (finding,) = collect(row, report, target)
    assert finding.model_dump() == original.model_dump()


@pytest.mark.parametrize("field", ["last_checked_at", "strategy_head_processed_at"])
def test_unrepresentable_utc_conversion_still_gets_opaque_rejected_record_fingerprint(field):
    row, report, target = fixture()
    row[field] = datetime(1, 1, 1, tzinfo=timezone(timedelta(hours=8)))
    (finding,) = collect(row, report, target)
    assert finding.state == "unverified"
    assert len(finding.snapshot.comparison.record_fingerprint) == 64


def test_two_batched_selects_are_unlocked_scoped_and_only_pointed_report_is_read(runtime):
    row, report, target = fixture()
    session = Session([row], [report])
    sources.collect_comparison_candidates(
        session, scope="fixture", checked_at=NOW, targets=[target]
    )
    assert (
        len(session.statements) == 2 and session.scalar_calls == ["SELECT current_database()"] * 2
    )
    sql = [str(query.compile(dialect=postgresql.dialect())).lower() for query in session.statements]
    assert "left outer join simulation_benchmark_pairs" in sql[0]
    assert (
        "incident_comparison_strategy_head" in sql[0]
        and "incident_comparison_benchmark_head" in sql[0]
    )
    assert "max(simulation_facts.sequence)" in sql[0]
    assert "max(account_valuations.sequence)" in sql[0]
    assert (
        "simulation_accounts.data_mode" in sql[0]
        and "incident_comparison_strategy.data_mode" in sql[0]
    )
    assert "account_valuations.status" not in sql[0]  # MAX includes incomplete reports.
    assert "where account_comparisons.id in" in sql[1] and "max(" not in sql[1]
    assert session.statements[1].compile().params["id_1"] == [report["id"]]
    for query in sql:
        assert query.startswith("select ")
        for forbidden in (
            "for update",
            "for share",
            "pg_advisory",
            "projection",
            "archived",
            "desired_state",
            "simulation_facts.payload",
            "simulation_facts.events",
        ):
            assert forbidden not in query
    session.flush.assert_not_called()
    session.commit.assert_not_called()
    runtime.assert_called_once_with()


@pytest.mark.parametrize("scope", ["fixture", "real"])
def test_no_baseline_without_target_or_real_scope_never_reads_fixture_finance(scope, runtime):
    row, report, target = fixture()
    session = Session([row], [report])
    assert (
        sources.collect_comparison_candidates(
            session, scope=scope, checked_at=NOW, targets=[] if scope == "fixture" else [target]
        )
        == []
    )
    assert not session.statements and not session.scalar_calls
    runtime.assert_not_called()


@pytest.mark.parametrize(
    "actual,connected",
    [
        ("laicai_preview", "laicai_preview"),
        ("laicai_test_fixture", "laicai_preview"),
        ("laicai_contest", "laicai_contest"),
    ],
)
def test_fixture_gate_is_actual_database_and_cannot_be_bypassed_by_url(actual, connected):
    row, report, target = fixture()
    session = Session([row], [report], database=actual)
    session.connected = connected
    with pytest.raises(contract.IncidentError) as error:
        sources.collect_comparison_candidates(
            session, scope="fixture", checked_at=NOW, targets=[target]
        )
    assert error.value.status == 403 and error.value.code == "INCIDENTS_FIXTURE_ISOLATION_REQUIRED"
    assert not session.statements


@pytest.mark.parametrize("kind", ["scope", "clock", "duplicate", "identity", "future"])
def test_invalid_request_or_target_is_static_and_precedes_source_queries(kind):
    row, report, target = fixture()
    session = Session([row], [report])
    scope, at, targets = "fixture", NOW, [target]
    if kind == "scope":
        scope = PRIVATE
    if kind == "clock":
        at = NOW.replace(tzinfo=None)
    if kind == "duplicate":
        targets.append(target)
    if kind == "identity":
        targets = [target.model_copy(update={"incident_id": "0" * 64})]
    if kind == "future":
        targets = [target.model_copy(update={"recorded_at": NOW + timedelta(seconds=1)})]
    with pytest.raises(contract.IncidentError) as error:
        sources.collect_comparison_candidates(session, scope=scope, checked_at=at, targets=targets)
    assert str(error.value) == "INCIDENTS_STORAGE_UNAVAILABLE" and PRIVATE not in str(error.value)
    assert not session.statements and not session.scalar_calls


def test_driver_errors_are_static_not_connection_information():
    row, report, target = fixture()
    session = Session([row], [report])
    session.fail = True
    with pytest.raises(contract.IncidentError) as error:
        sources.collect_comparison_candidates(
            session, scope="fixture", checked_at=NOW, targets=[target]
        )
    assert str(error.value) == "INCIDENTS_STORAGE_UNAVAILABLE" and error.value.__cause__ is None
