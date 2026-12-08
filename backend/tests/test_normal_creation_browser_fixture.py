"""Pure current0048 preparation tests; no PG, HTTP, browser or Worker resources."""

from contextlib import contextmanager
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import UUID

import normal_creation_browser_fixture as fixture
import pytest
from sqlalchemy.engine import make_url

from laicai.execution import readiness

TOKEN = "0123456789abcdef0123456789abcdef"


def identity_payload():
    return {
        "database": fixture.database_name(TOKEN),
        "oid": 101,
        "owner": "laicai",
        "owner_oid": 10,
        "marker": fixture.owner_marker(TOKEN),
        "system_identifier": "1234567890123456789",
    }


def test_url(token=TOKEN):
    return make_url(
        "postgresql+psycopg://laicai:unit-only@127.0.0.1:15432/" + fixture.database_name(token)
    )


test_url.__test__ = False


def catalog(sequence="a"):
    return {
        "logical": {
            "schema": {
                "sha256": sequence * 64,
                "trigger_count": 112,
                "components": {
                    name: (sequence if name == "sequences" else "f") * 64
                    for name in (
                        "columns",
                        "triggers",
                        "sequences",
                        "constraints",
                        "indexes",
                        "functions",
                    )
                },
            },
        },
        "protection_and_sequences": {
            "schema_revision": fixture.HEAD,
            "table_count": 72,
            "triggers": {"count": 112},
            "sequences": {"count": 13},
        },
    }


def released(plan, index):
    config = fixture.strategy_config(plan).model_dump(mode="json")
    draft_id = str(UUID(int=index + 1))
    release_id = str(UUID(int=index + 101))
    return {
        "id": release_id,
        "draft_id": draft_id,
        "draft_revision": 1,
        "version": 1,
        "strategy_version_id": "strategy:" + draft_id + ":v1",
        "config": config,
        "code_hash": fixture.CODE_HASH,
        "config_hash": fixture.digest(config),
        "published_at": plan.anchor.isoformat(),
        "instance": {"release_id": release_id, "revision": 1, "desired_state": "disabled"},
    }


def make_prepared(anchor=None):
    anchor = anchor or datetime.now(UTC)
    entries = []
    for index, (project, width, plan) in enumerate(fixture.plan_scenarios(anchor, TOKEN)):
        release = released(plan, index)
        snapshot_id = str(index + 1) * 64
        packet = fixture.approve_inputs(
            fixture.isolated_inputs(
                plan,
                fixture.source_inputs(
                    plan,
                    fixture.initial_batch(plan),
                    snapshot_id,
                    anchor,
                ),
            )
        )
        entries.append(
            {
                "project": project,
                "viewport_width": width,
                "scenario_token": plan.token,
                "instrument_id": plan.instrument_id,
                "snapshot_id": snapshot_id,
                "draft_id": release["draft_id"],
                "release_id": release["id"],
                "instance_id": release["id"],
                "strategy_name": release["config"]["name"],
                "experiment_name": "TEST browser " + str(width) + " " + TOKEN[:12],
                "initial_cash": "100000.00",
                "execution_profile_id": fixture.PROFILE_ID,
                "release": release,
                "packet": fixture.packet_payload(packet),
            }
        )
    payload = {
        "contract": fixture.CONTRACT,
        "schema_revision": fixture.HEAD,
        "token": TOKEN,
        "identity": identity_payload(),
        "scope": "fixture",
        "anchor": anchor.isoformat(),
        "decision_close": (anchor + timedelta(minutes=2)).isoformat(),
        "prepared_at": anchor.isoformat(),
        "catalog": list(fixture.CATALOG),
        "baseline_sha256": fixture.sha256(catalog()),
        "initial_catalog_sha256": fixture.sha256(catalog()),
        "strategy_code_hash": fixture.CODE_HASH,
        "execution_code_hash": readiness.EXECUTION_CODE_HASH,
        "scenarios": entries,
        "limitations": list(fixture.LIMITATIONS),
    }
    return fixture.Prepared(
        fixture.canonical(payload), fixture.canonical(catalog()), fixture.canonical(catalog())
    )


def frozen_unit_head(monkeypatch):
    # Pure doubles model the sealed0048 case, never current0049 resource permission.
    monkeypatch.setattr(fixture, "SCHEMA_REVISION", fixture.HEAD)
    for name, count in zip(
        ("TABLE_COUNT", "PROTECTION_COUNT", "SEQUENCE_COUNT"), fixture.CATALOG, strict=True
    ):
        monkeypatch.setattr(fixture, name, count)


@pytest.fixture(autouse=True)
def frozen_unit_schema(monkeypatch):
    frozen_unit_head(monkeypatch)


def flags(monkeypatch):
    frozen_unit_head(monkeypatch)
    for key in tuple(__import__("os").environ):
        if key.upper().startswith("PG"):
            monkeypatch.delenv(key)
    for flag in fixture.FLAGS:
        monkeypatch.setenv(flag, "1")
    for flag in fixture.SOURCE_FLAGS:
        monkeypatch.setenv("LAICAI_" + flag.upper(), "0")


@pytest.mark.parametrize(
    "field,current",
    [
        ("SCHEMA_REVISION", "0049_operation_audit"),
        ("TABLE_COUNT", 73),
        ("PROTECTION_COUNT", 120),
        ("SEQUENCE_COUNT", 14),
    ],
)
def test_frozen_unit_head_still_rejects_current_schema_or_catalog(monkeypatch, field, current):
    fixture.require_current_head()
    monkeypatch.setattr(fixture, field, current)
    with pytest.raises(fixture.PreparationRejected, match="CURRENT_HEAD_MISMATCH"):
        fixture.require_current_head()


def test_four_distinct_plans_keep_the_original_clock_window_and_rules():
    at = datetime(2026, 10, 27, 10, 20, 30, 123456, UTC)
    plans = fixture.plan_scenarios(at, TOKEN)
    assert [(project, width) for project, width, _ in plans] == list(fixture.PROJECTS)
    assert len({plan.instrument_id for _, _, plan in plans}) == 4
    assert plans == fixture.plan_scenarios(at, TOKEN)
    for _, _, plan in plans:
        config = fixture.strategy_config(plan)
        packet = fixture.approve_inputs(
            fixture.isolated_inputs(
                plan,
                fixture.source_inputs(
                    plan,
                    fixture.initial_batch(plan),
                    "a" * 64,
                    at,
                ),
            )
        )
        assert plan.anchor == at and plan.decision_close == at + timedelta(seconds=120)
        assert config.timing.delay_minutes == 30 and config.timing.deadline_minutes == 360
        assert packet.bundle.rules.rules.cutoff_minutes == 15
        assert packet.bundle.actions.events == ()


def test_four_namespaced_packets_use_original_matching_without_global_installation():
    value = make_prepared().payload()
    before = deepcopy(readiness.TrustedRegistry())
    _, packets, bindings = fixture.admit_prepared(value)
    assert len(bindings.readiness) == len(bindings.resume) == len(bindings.benchmark) == 4
    assert len(bindings.registry.approvals) == 16 and len(bindings.registry.known_cases) == 8
    assert len({(case.case_id, case.source_id) for case in bindings.registry.known_cases}) == 8
    assert readiness.TrustedRegistry() == before
    assert all(not fixture.provider_bindings(packet).corporate for packet in packets)


def test_namespace_changes_candidates_before_approval_and_preserves_original_inputs():
    _, _, plan = fixture.plan_scenarios(datetime.now(UTC), TOKEN)[0]
    original = fixture.source_inputs(plan, fixture.initial_batch(plan), "a" * 64, plan.anchor)
    before = deepcopy(original)
    selected = fixture.isolated_inputs(plan, original)
    assert original == before
    assert all(
        item.normalized_payload_hash == "0" * 64 for item in original.policy_template.approvals
    )
    assert all(
        item.normalized_payload_hash == "0" * 64 for item in selected.policy_template.approvals
    )
    assert selected.bundle.actions.events == original.bundle.actions.events == ()
    approved = fixture.approve_inputs(selected)
    for item in approved.registry.approvals:
        assert item.normalized_payload_hash == readiness.evidence_digest(
            getattr(approved.bundle, item.category)
        )


@pytest.mark.parametrize(
    "field,value",
    [
        ("database", "laicai_daily_0033"),
        ("oid", True),
        ("owner", "other"),
        ("owner_oid", 0),
        ("marker", "another-run"),
        ("system_identifier", "00123"),
    ],
)
def test_each_owned_identity_field_is_strict(field, value):
    altered = identity_payload() | {field: value}
    with pytest.raises(fixture.PreparationRejected):
        fixture.admit_identity(altered, TOKEN)


@pytest.mark.parametrize(
    "changes",
    [
        {"host": "localhost"},
        {"port": 5432},
        {"username": "another"},
        {"database": "laicai_daily_0033"},
        {"query": {"options": "unit"}},
    ],
)
def test_configured_targets_cannot_drift(changes):
    with pytest.raises(fixture.PreparationRejected, match="TARGET_MISMATCH"):
        fixture.require_url(test_url().set(**changes), TOKEN, identity_payload())


def test_prepared_reads_are_copies_and_minimum_setup_budget_cannot_be_lowered():
    prepared = make_prepared()
    first = prepared.payload()
    first["scenarios"][0]["initial_cash"] = "0"
    assert prepared.payload()["scenarios"][0]["initial_cash"] == "100000.00"
    fixture.require_remaining(prepared)
    with pytest.raises(fixture.PreparationRejected):
        fixture.require_remaining(prepared, 1)
    with pytest.raises(fixture.PreparationRejected, match="SETUP_BUDGET_EXPIRED"):
        fixture.require_remaining(make_prepared(datetime.now(UTC) - timedelta(seconds=61)))


@pytest.mark.parametrize(
    "alter",
    [
        lambda value: value.update(schema_revision="0046_forward_simulation"),
        lambda value: value.update(
            decision_close=(
                datetime.fromisoformat(value["anchor"]) + timedelta(minutes=3)
            ).isoformat()
        ),
        lambda value: value["scenarios"][0]["release"]["config"]["timing"].update(delay_minutes=31),
        lambda value: value["scenarios"][1].update(release_id=value["scenarios"][0]["release_id"]),
        lambda value: value["scenarios"][0].update(instrument_id="SSE:510300"),
        lambda value: value["scenarios"][0].update(instance_id="wrong-instance"),
    ],
)
def test_prepared_admission_rejects_old_head_clock_config_and_subject_substitutions(alter):
    value = make_prepared().payload()
    alter(value)
    with pytest.raises(fixture.PreparationRejected):
        fixture.admit_prepared(value)


def test_packet_is_recomputed_from_original_scenario_before_child_admission():
    value = make_prepared().payload()
    # This packet is independently readiness-valid, but has an unnamespaced
    # policy. It cannot substitute for the fixed four-scenario approval recipe.
    _, _, plan = fixture.plan_scenarios(datetime.fromisoformat(value["anchor"]), TOKEN)[0]
    packet = fixture.approve_inputs(
        fixture.source_inputs(plan, fixture.initial_batch(plan), "1" * 64, plan.anchor)
    )
    value["scenarios"][0]["packet"] = fixture.packet_payload(packet)
    with pytest.raises(fixture.PreparationRejected, match="FIXED_PACKET_MISMATCH"):
        fixture.admit_prepared(value)


class Connection:
    def __init__(self):
        self.writing = False

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.writing = False

    def begin(self):
        return self

    def execute(self, statement):
        if str(statement) == fixture.IDENTITY_SQL:
            return SimpleNamespace(one=lambda: tuple(identity_payload().values()))
        return None

    def scalar(self, statement):
        return fixture.HEAD if "version_num" in str(statement) else 0


class Engine:
    url = test_url()

    def __init__(self):
        self.connection = Connection()

    def connect(self):
        return self.connection

    @contextmanager
    def begin(self):
        with self.connection as connection:
            connection.writing = True
            yield connection


def test_explicit_preparation_seeds_four_sources_and_disabled_releases_before_approval(monkeypatch):
    flags(monkeypatch)
    engine = Engine()
    calls = []
    snapshots = iter((catalog("a"), catalog("b")))
    monkeypatch.setattr(fixture, "_catalog", lambda _: next(snapshots))
    monkeypatch.setattr(fixture, "Session", lambda **_: SimpleNamespaceContext())
    monkeypatch.setattr(
        fixture,
        "publish_initial",
        lambda session, plan: (
            calls.append(("source", engine.connection.writing))
            or SimpleNamespace(snapshot_id="a" * 64)
        ),
    )

    def publish(session, plan):
        calls.append(("release", engine.connection.writing))
        return released(plan, len(calls))

    monkeypatch.setattr(fixture, "publish_release", publish)
    original_approve = fixture.approve_inputs

    def approve(inputs):
        calls.append(("approval", engine.connection.writing))
        return original_approve(inputs)

    monkeypatch.setattr(fixture, "approve_inputs", approve)
    prepared = fixture.prepare(engine, token=TOKEN, identity=identity_payload())
    assert calls[:8] == [(kind, True) for _ in range(4) for kind in ("source", "release")]
    assert calls[8:] == [("approval", False)] * 4
    assert len(prepared.selections) == 4
    assert all(
        entry["release"]["instance"]["desired_state"] == "disabled" for entry in prepared.selections
    )
    assert prepared.initial() == catalog("a") and prepared.baseline() == catalog("b")
    fixture.admit_prepared(prepared.payload())


class SimpleNamespaceContext:
    def __enter__(self):
        return self

    def __exit__(self, *_):
        return None

    def flush(self):
        pass
