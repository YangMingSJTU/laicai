"""Offline safety checks for the retained TEST bridge acceptance, never seed/live."""

from copy import deepcopy
from datetime import UTC, datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import UUID

import accept_registered_account_bridge as acceptance
import pytest
from sqlalchemy.engine import make_url

from laicai.execution.valuation_models import SimulationValuationReport

NOW = datetime(2026, 10, 11, 13, tzinfo=UTC)
ID_FIELDS = (
    "release_id",
    "strategy_account_id",
    "benchmark_account_id",
    "pair_id",
    "strategy_order_id",
    "benchmark_order_id",
    "registered_observation_id",
    "window_id",
    "current_report_id",
    "ledger_id",
    "state_hash",
    "binding_hash",
)


def hashed(number):
    return format(number, "064x")


def manifest():
    items = []
    for index, (algorithm, currency) in enumerate(
        (algorithm, currency)
        for algorithm in acceptance.ALGORITHMS
        for currency in acceptance.CURRENCIES
    ):
        item = {
            name: str(UUID(int=1000 * (index + 1) + offset))
            if name.endswith("account_id") or name == "release_id"
            else hashed(1000 * (index + 1) + offset)
            for offset, name in enumerate(ID_FIELDS, 1)
        }
        items.append(
            {
                **item,
                "key": f"{currency}-{algorithm}",
                "algorithm_id": algorithm,
                "currency": currency,
                "instrument_id": f"TEST:MATRIX_{currency}_ABCDEF0123456789ABCD",
                "release_version": 1,
                "revision": 4,
                "cash": "100",
                "equity": "1000",
            }
        )
    return {
        "contract": acceptance.CONTRACT,
        "database": acceptance.DATABASE,
        "data_mode": "fixture",
        "historical_fixture_clock": True,
        "historical_initial_valuations": True,
        "system_clock_confirmation_and_reports": True,
        "worker_started": False,
        "api_origin": "http://127.0.0.1:8034",
        "prepared_at": NOW.isoformat(),
        "fingerprint": hashed(999),
        "negative_cases": ["OPEN_EVIDENCE_CONTEXT_MISMATCH", "CURRENCY_MISMATCH"],
        "items": items,
    }


def inventory(value):
    result = {name: [] for name in acceptance.EXPECTED_COUNTS}
    for index, item in enumerate(value["items"]):
        mark_ids = {}
        for role_index, role in enumerate(("strategy", "benchmark")):
            account_id = item[f"{role}_account_id"]
            result["accounts"].append(
                {
                    "id": account_id,
                    "role": role,
                    "release_id": item["release_id"],
                    "instrument_id": item["instrument_id"],
                    "currency": item["currency"],
                    "data_mode": "fixture",
                    "pair_id": item["pair_id"],
                }
            )
            mark_ids[role] = []
            for phase in range(2):
                identifier = hashed(10000 + index * 4 + role_index * 2 + phase)
                mark_ids[role].append(identifier)
                marked_at = NOW - timedelta(days=2 - phase)
                result["valuations"].append(
                    {
                        "id": identifier,
                        "account_id": account_id,
                        "sequence": len(result["valuations"]) + 1,
                        "status": "complete",
                        "as_of": marked_at,
                        "known_at": marked_at + timedelta(minutes=1),
                        "recorded_at": marked_at + timedelta(minutes=2),
                    }
                )
        result["pairs"].append(
            {
                "id": item["pair_id"],
                "strategy_account_id": item["strategy_account_id"],
                "benchmark_account_id": item["benchmark_account_id"],
            }
        )
        snapshot, source = hashed(20000 + index), hashed(30000 + index)
        result["registered_observations"].append(
            {
                "id": item["registered_observation_id"],
                "release_id": item["release_id"],
                "kind": "formal",
                "status": "valid",
                "data_mode": "fixture",
                "snapshot_id": snapshot,
                "source_observation_id": source,
            }
        )
        result["registered_submissions"].append(
            {
                "id": hashed(40000 + index),
                "account_id": item["strategy_account_id"],
                "order_id": item["strategy_order_id"],
                "registered_observation_id": item["registered_observation_id"],
                "window_id": item["window_id"],
                "release_id": item["release_id"],
                "snapshot_id": snapshot,
                "source_observation_id": source,
            }
        )
        result["submitted_windows"].append(
            {
                "id": item["window_id"],
                "account_id": item["strategy_account_id"],
                "release_id": item["release_id"],
                "order_id": item["strategy_order_id"],
                "status": "submitted",
            }
        )
        result["comparisons"].append(
            {
                "id": item["current_report_id"],
                "pair_id": item["pair_id"],
                "status": "complete",
                "recorded_at": NOW - timedelta(minutes=1),
                "point_count": 3,
                **{f"{role}_valuation_ids": ids for role, ids in mark_ids.items()},
            }
        )
    return result


def test_manifest_and_actual_inventory_preserve_inputs_and_return_measured_counts():
    value = manifest()
    actual = inventory(value)
    originals = deepcopy((value, actual))
    assert acceptance.validate_manifest(value) is value
    assert acceptance.validate_inventory(value, actual) == acceptance.EXPECTED_COUNTS
    assert (value, actual) == originals


@pytest.mark.parametrize(
    "name,changed",
    (
        ("contract", "other"),
        ("database", "laicai_test_somewhere_else"),
        ("data_mode", "real"),
        ("historical_fixture_clock", False),
        ("historical_initial_valuations", False),
        ("system_clock_confirmation_and_reports", False),
        ("worker_started", True),
        ("worker_started", 0),
        ("api_origin", "http://127.0.0.1:8033"),
        ("fingerprint", "X" * 64),
        ("prepared_at", "2026-10-11T13:00:00"),
        ("prepared_at", "2026-10-11T21:00:00+08:00"),
        ("negative_cases", ["CURRENCY_MISMATCH"] * 2),
        ("negative_cases", ["CURRENCY_MISMATCH", {}]),
    ),
)
def test_manifest_rejects_scope_clock_and_receipt_changes(name, changed):
    value = manifest()
    value[name] = changed
    with pytest.raises(RuntimeError, match="BRIDGE_MANIFEST_"):
        acceptance.validate_manifest(value)


@pytest.mark.parametrize("changed", [None, {}, [], [True], "four"])
def test_manifest_requires_exact_four_matrix_rows(changed):
    value = manifest()
    value["items"] = changed
    with pytest.raises(RuntimeError, match="BRIDGE_MANIFEST_MATRIX_INVALID"):
        acceptance.validate_manifest(value)


@pytest.mark.parametrize("field", ID_FIELDS)
def test_manifest_rejects_missing_or_duplicate_each_identity(field):
    for changed in (None, manifest()["items"][1][field]):
        value = manifest()
        value["items"][0][field] = changed
        with pytest.raises(RuntimeError, match="BRIDGE_MANIFEST_"):
            acceptance.validate_manifest(value)


@pytest.mark.parametrize(
    "field", ["strategy_account_id", "release_id", "registered_observation_id"]
)
@pytest.mark.parametrize("changed", ["not-an-id", "A" * 64, 12, True])
def test_manifest_checks_canonical_uuid_and_lowercase_hash(field, changed):
    value = manifest()
    value["items"][0][field] = changed
    with pytest.raises(RuntimeError, match="BRIDGE_MANIFEST_IDENTIFIER_INVALID"):
        acceptance.validate_manifest(value)


@pytest.mark.parametrize("field", ["cash", "equity"])
@pytest.mark.parametrize("changed", ["NaN", "Infinity", "-1", "00", "1e3", "١٢", True, 0, None])
def test_manifest_amounts_are_explicit_nonnegative_decimal_strings(field, changed):
    value = manifest()
    value["items"][0][field] = changed
    with pytest.raises(RuntimeError, match="BRIDGE_MANIFEST_AMOUNT_INVALID"):
        acceptance.validate_manifest(value)


@pytest.mark.parametrize(
    "field,changed", [("release_version", True), ("release_version", 0), ("revision", -1)]
)
def test_manifest_revisions_are_integers_not_booleans(field, changed):
    value = manifest()
    value["items"][0][field] = changed
    with pytest.raises(RuntimeError, match="BRIDGE_MANIFEST_REVISION_INVALID"):
        acceptance.validate_manifest(value)


@pytest.mark.parametrize(
    "case",
    [
        "key",
        "algorithm",
        "currency",
        "role_overlap",
        "order_overlap",
        "identity_split",
        "currency_reuse",
        "real_identity",
    ],
)
def test_manifest_matrix_context_and_roles_are_not_interchangeable(case):
    value = manifest()
    first, second, third, _fourth = value["items"]
    if case == "key":
        first["key"] = second["key"]
    elif case == "algorithm":
        first["algorithm_id"] = "price-momentum"
    elif case == "currency":
        first["currency"] = "USD"
    elif case == "role_overlap":
        first["benchmark_account_id"] = second["strategy_account_id"]
    elif case == "order_overlap":
        first["benchmark_order_id"] = second["strategy_order_id"]
    elif case == "identity_split":
        third["instrument_id"] = "TEST:DIFFERENT"
    elif case == "currency_reuse":
        for item in value["items"]:
            item["instrument_id"] = first["instrument_id"]
    else:
        first["instrument_id"] = "XSHG:510300"
    with pytest.raises(RuntimeError, match="BRIDGE_MANIFEST_"):
        acceptance.validate_manifest(value)


@pytest.mark.parametrize("name", tuple(acceptance.EXPECTED_COUNTS))
@pytest.mark.parametrize("case", ["missing", "extra", "duplicate"])
def test_audit_counts_and_unique_actual_rows_are_required(name, case):
    value = manifest()
    actual = inventory(value)
    if case == "missing":
        actual[name].pop()
    elif case == "extra":
        actual[name].append(deepcopy(actual[name][0]))
    else:
        actual[name][0]["id"] = actual[name][1]["id"]
    with pytest.raises(RuntimeError, match="BRIDGE_ACTUAL_"):
        acceptance.validate_inventory(value, actual)


@pytest.mark.parametrize(
    "name,field,changed",
    (
        ("accounts", "role", "benchmark"),
        ("accounts", "currency", "USD"),
        ("accounts", "data_mode", "real"),
        ("accounts", "pair_id", hashed(888)),
        ("accounts", "instrument_id", "TEST:OTHER"),
        ("pairs", "strategy_account_id", str(UUID(int=888))),
        ("pairs", "benchmark_account_id", str(UUID(int=888))),
        ("registered_observations", "kind", "initialization"),
        ("registered_observations", "status", "insufficient"),
        ("registered_observations", "data_mode", "real"),
        ("registered_observations", "release_id", str(UUID(int=888))),
        ("registered_submissions", "registered_observation_id", hashed(888)),
        ("registered_submissions", "snapshot_id", hashed(888)),
        ("registered_submissions", "source_observation_id", hashed(888)),
        ("registered_submissions", "window_id", hashed(888)),
        ("registered_submissions", "order_id", hashed(888)),
        ("registered_submissions", "account_id", str(UUID(int=888))),
        ("submitted_windows", "status", "waiting_input"),
        ("submitted_windows", "release_id", str(UUID(int=888))),
        ("submitted_windows", "order_id", hashed(888)),
        ("valuations", "status", "incomplete"),
        ("valuations", "account_id", str(UUID(int=888))),
        ("valuations", "sequence", True),
        ("valuations", "as_of", NOW),
        ("valuations", "recorded_at", NOW + timedelta(days=1)),
        ("comparisons", "pair_id", hashed(888)),
        ("comparisons", "status", "incomplete"),
        ("comparisons", "point_count", 2),
        ("comparisons", "recorded_at", NOW + timedelta(seconds=1)),
        ("comparisons", "strategy_valuation_ids", [hashed(888)]),
        ("comparisons", "benchmark_valuation_ids", [hashed(888)]),
    ),
)
def test_audit_checks_each_actual_chain_reference(name, field, changed):
    value = manifest()
    actual = inventory(value)
    actual[name][0][field] = changed
    with pytest.raises(RuntimeError, match="BRIDGE_ACTUAL_"):
        acceptance.validate_inventory(value, actual)


def test_audit_rejects_duplicate_valuation_references_even_when_set_is_complete():
    value = manifest()
    actual = inventory(value)
    references = actual["comparisons"][0]["strategy_valuation_ids"]
    references.append(references[-1])
    with pytest.raises(RuntimeError, match="BRIDGE_ACTUAL_COMPARISON_REFERENCES_INVALID"):
        acceptance.validate_inventory(value, actual)


@pytest.mark.parametrize("field", ["snapshot_id", "source_observation_id"])
@pytest.mark.parametrize("changed", [None, "", "A" * 64, {}])
def test_audit_rejects_equally_invalid_registered_and_frozen_references(field, changed):
    value = manifest()
    actual = inventory(value)
    actual["registered_observations"][0][field] = changed
    actual["registered_submissions"][0][field] = changed
    with pytest.raises(RuntimeError, match="BRIDGE_ACTUAL_REFERENCES_INVALID"):
        acceptance.validate_inventory(value, actual)


@pytest.mark.parametrize("changed", [[{}, {}], [None, None], ["A" * 64, "A" * 64]])
def test_audit_rejects_malformed_comparison_references_with_sanitized_error(changed):
    value = manifest()
    actual = inventory(value)
    actual["comparisons"][0]["strategy_valuation_ids"] = changed
    with pytest.raises(RuntimeError, match="BRIDGE_ACTUAL_COMPARISON_REFERENCES_INVALID"):
        acceptance.validate_inventory(value, actual)


def test_inventory_normalizes_postgres_session_timezone_without_clock_patch():
    local = NOW.astimezone(timezone(timedelta(hours=8)))
    mark = SimpleNamespace(
        id=hashed(1),
        account_id=str(UUID(int=1)),
        sequence=1,
        status="complete",
        as_of=local,
        known_at=local,
        recorded_at=local,
    )

    class FakeSession:
        def scalars(self, statement):
            model = statement.column_descriptions[0]["entity"]
            return [mark] if model is SimulationValuationReport else []

    result = acceptance._inventory(FakeSession())
    assert result["valuations"][0]["recorded_at"] == NOW
    assert result["valuations"][0]["recorded_at"].utcoffset() == timedelta(0)


class FakeEngine:
    def __init__(self, *, database=acceptance.DATABASE, connected=acceptance.DATABASE, query=""):
        self.url = make_url(f"postgresql+psycopg://test@127.0.0.1:15432/{database}{query}")
        self.connected = connected

    def connect(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        pass

    def scalar(self, _statement):
        return self.connected


@pytest.mark.parametrize(
    "case", ["missing_flag", "other_database", "connected_mismatch", "url_override"]
)
def test_retained_refuses_scope_before_loading_artifacts(monkeypatch, case):
    for name in acceptance.FLAGS:
        monkeypatch.setenv(name, "1")
    if case == "missing_flag":
        monkeypatch.delenv(acceptance.FLAGS[0])
        engine = FakeEngine()
    elif case == "other_database":
        engine = FakeEngine(database="laicai_test_not_accepted")
    elif case == "connected_mismatch":
        engine = FakeEngine(connected="laicai")
    else:
        engine = FakeEngine(query="?options=-csearch_path%3Dother")

    def forbidden(_path):
        pytest.fail("Rejected scope must not load retained artifacts")

    monkeypatch.setattr(acceptance, "_read_json", forbidden)
    with pytest.raises(RuntimeError, match="BRIDGE_(EXPLICIT|EXACT|CONNECTED)_"):
        acceptance.retained(engine)


def test_retained_never_rewrites_baseline_or_manifest(monkeypatch):
    value = manifest()
    baseline = {"schema": {"rows": []}}
    value["fingerprint"] = acceptance.replay.digest(baseline)
    originals = deepcopy((value, baseline))
    for name in acceptance.FLAGS:
        monkeypatch.setenv(name, "1")
    monkeypatch.setattr(
        acceptance, "_read_json", lambda path: value if path == acceptance.MANIFEST else baseline
    )
    monkeypatch.setattr(acceptance, "fingerprint", lambda _engine: baseline)
    assert acceptance.retained(FakeEngine()) == (value, baseline)
    assert originals == (value, baseline)
    monkeypatch.setattr(acceptance, "fingerprint", lambda _engine: {"changed": True})
    with pytest.raises(RuntimeError, match="BRIDGE_RETAINED_DATABASE_CHANGED"):
        acceptance.retained(FakeEngine())
    assert originals == (value, baseline)


@pytest.mark.parametrize("payload", ['{"x":1,"x":2}', '{"nested":{"x":1,"x":2}}'])
def test_artifact_json_rejects_duplicate_keys_at_any_depth(tmp_path, payload):
    source = tmp_path / "owned-test.json"
    source.write_text(payload, encoding="utf-8")
    with pytest.raises(RuntimeError, match="BRIDGE_ARTIFACT_DUPLICATE_KEY"):
        acceptance._read_json(source)


def test_audit_refuses_ambient_test_provider_before_reconstruction(monkeypatch):
    monkeypatch.setattr(acceptance, "retained", lambda _: (manifest(), {}))
    monkeypatch.setattr(acceptance.resume_gate, "PROVIDERS", {"TEST:OWNED": lambda: None})
    with pytest.raises(RuntimeError, match="BRIDGE_AUDIT_MUST_BE_PROVIDER_FREE"):
        acceptance.audit(object())
