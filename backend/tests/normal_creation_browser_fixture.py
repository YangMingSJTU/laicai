"""Inert, current0048 inputs for four real-browser TEST creations.

Import does not touch files, connect to PG, install providers or start resources.
The owning controller supplies a newly created six-field target. Only explicit
``prepare`` seeds historical synthetic sources and normal disabled releases;
it never creates an account, command, decision window, order or Worker.
"""

import hashlib
import json
import os
import re
from copy import deepcopy
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from types import MappingProxyType, SimpleNamespace

from forward_v8_natural_fixture import (
    approve_inputs,
    initial_batch,
    packet_from_payload,
    packet_payload,
    provider_bindings,
    publish_initial,
    publish_release,
    scenario,
    source_inputs,
    strategy_config,
)
from sqlalchemy import text
from sqlalchemy.orm import Session

from laicai.execution import readiness
from laicai.execution.creation_contract import PROFILE_ID
from laicai.platform.health import SCHEMA_REVISION
from laicai.platform.local_backup_database import PROTECTION_COUNT, SEQUENCE_COUNT, TABLE_COUNT
from laicai.research.pipeline import digest
from laicai.research.strategies.registry import CODE_HASH

HEAD = "0048_stock_share_evidence"
CATALOG = (72, 112, 13)
PROJECTS = (("desktop", 1440), ("tablet", 1024), ("mobile", 390), ("narrow-320", 320))
FLAGS = ("LAICAI_NORMAL_CREATION_BROWSER_TEST", "LAICAI_E2E_DATABASE_ISOLATED")
SOURCE_FLAGS = (
    "market_collection_enabled",
    "fund_distributions_enabled",
    "fund_profiles_enabled",
    "fund_cash_sources_enabled",
    "stock_profiles_enabled",
    "stock_daily_display_enabled",
    "stock_cash_evidence_enabled",
    "stock_share_evidence_enabled",
    "incident_monitor_enabled",
    "auth_enabled",
)
CONTRACT = "normal-creation-browser-prepared/v1"
CHILD_CONTRACT = "normal-creation-browser-child-input/v1"
MINIMUM_REMAINING_SECONDS = 60
IDENTITY_FIELDS = ("database", "oid", "owner", "owner_oid", "marker", "system_identifier")
IDENTITY_SQL = (
    "SELECT current_database(),d.oid::bigint,pg_get_userbyid(d.datdba),"
    "d.datdba::bigint,shobj_description(d.oid,'pg_database'),"
    "(pg_control_system()).system_identifier::text "
    "FROM pg_database d WHERE d.datname=current_database()"
)
LIMITATIONS = (
    "FOUR_INDEPENDENT_BROWSER_CREATED_TEST_PAIRS_REQUIRED",
    "INITIAL_HISTORICAL_SYNTHETIC_PUBLICATION_NOT_NATURAL_COLLECTION",
    "ACTUAL_CLOCK_ONLY_ORIGINAL_ANCHOR_PLUS_TWO_MINUTES",
    "ORIGINAL_DELAY30_DEADLINE360_CUTOFF15_UNCHANGED",
    "NO_ACCOUNT_CREATION_DURING_PREPARATION",
    "NO_WORKER_SOURCE_MONITOR_AUTH_OR_CORPORATE_FINALIZATION_PERMISSION",
    "NO_FILL_ACTION_VALUATION_COMPARISON_OR_MULTIDAY_CLAIM",
)


class PreparationRejected(ValueError):
    """A closed code; never interpolate target credentials or arbitrary errors."""


def require(condition, code="NORMAL_CREATION_BROWSER_INPUT_INVALID"):
    if not condition:
        raise PreparationRejected(code)


def canonical(value):
    return json.dumps(
        value, ensure_ascii=True, allow_nan=False, sort_keys=True, separators=(",", ":")
    ).encode()


def sha256(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def token_value(value):
    require(type(value) is str and re.fullmatch(r"[0-9a-f]{32}", value) is not None)
    return value


def database_name(token):
    return "laicai_test_creation_browser_" + token_value(token)


def owner_marker(token):
    return "laicai-normal-creation-browser-owner:" + token_value(token)


@dataclass(frozen=True)
class OwnedIdentity:
    database: str
    oid: int
    owner: str
    owner_oid: int
    marker: str
    system_identifier: str

    def payload(self):
        return {key: getattr(self, key) for key in IDENTITY_FIELDS}


def admit_identity(value, token):
    value = value.payload() if type(value) is OwnedIdentity else value
    require(type(value) is dict and set(value) == set(IDENTITY_FIELDS))
    require(value["database"] == database_name(token) and value["owner"] == "laicai")
    require(value["marker"] == owner_marker(token))
    require(all(type(value[key]) is int and 0 < value[key] < 2**32 for key in ("oid", "owner_oid")))
    system = value["system_identifier"]
    require(type(system) is str and re.fullmatch(r"[1-9][0-9]{0,19}", system) is not None)
    require(int(system) < 2**64)
    return OwnedIdentity(**value)


def require_current_head():
    require(
        SCHEMA_REVISION == HEAD and (TABLE_COUNT, PROTECTION_COUNT, SEQUENCE_COUNT) == CATALOG,
        "NORMAL_CREATION_BROWSER_CURRENT_HEAD_MISMATCH",
    )


def require_flags():
    require(
        all(os.environ.get(flag) == "1" for flag in FLAGS), "NORMAL_CREATION_BROWSER_FLAGS_REQUIRED"
    )
    require(
        not any(key.upper().startswith("PG") for key in os.environ),
        "NORMAL_CREATION_BROWSER_PG_OVERRIDE",
    )
    require(
        all(
            os.environ.get("LAICAI_" + name.upper()) in {None, "0", "false", "False"}
            for name in SOURCE_FLAGS
        ),
        "NORMAL_CREATION_BROWSER_SOURCE_GATE_ENABLED",
    )


def require_url(url, token, identity):
    identity = admit_identity(identity, token)
    require(
        url.drivername == "postgresql+psycopg"
        and (url.host, url.port, url.username, url.database)
        == ("127.0.0.1", 15432, identity.owner, identity.database)
        and bool(url.password)
        and not url.query,
        "NORMAL_CREATION_BROWSER_TARGET_MISMATCH",
    )


def require_settings(settings, token, identity):
    from sqlalchemy.engine import make_url

    require_current_head()
    require_flags()
    require_url(make_url(settings.require_database_url()), token, identity)
    require(
        all(getattr(settings, name) is False for name in SOURCE_FLAGS)
        and settings.restore_preview_descriptor is None,
        "NORMAL_CREATION_BROWSER_SOURCE_GATE_ENABLED",
    )


def require_target(connection, identity):
    """Must run inside the caller's actual target transaction before any writes."""
    require(
        tuple(connection.execute(text(IDENTITY_SQL)).one()) == tuple(identity.payload().values()),
        "NORMAL_CREATION_BROWSER_DATABASE_IDENTITY_MISMATCH",
    )
    require(
        connection.scalar(text("SELECT version_num FROM alembic_version")) == HEAD,
        "NORMAL_CREATION_BROWSER_DATABASE_HEAD_MISMATCH",
    )


def plan_scenarios(anchor, token):
    """Pure planning from an explicit clock; prepare supplies datetime.now(UTC)."""
    token_value(token)
    require(isinstance(anchor, datetime) and anchor.utcoffset() is not None)
    return tuple(
        (
            project,
            width,
            scenario(
                anchor,
                hashlib.sha256(
                    ("normal-creation-browser/v1:" + token + ":" + project).encode()
                ).hexdigest()[:32],
            ),
        )
        for project, width in PROJECTS
    )


def isolated_inputs(plan, inputs):
    """Namespace synthetic known cases before the separate explicit TEST approval.

    The original fixture uses the same known-case/source keys for every subject.
    Four global registries would then produce multiple approval matches. Only
    these new TEST inputs are renamed; normal matching rules remain unchanged.
    """
    require(inputs.request.instrument_id == plan.instrument_id)
    sources = {
        category: category + "-creation-browser-" + plan.token for category in readiness.CATEGORIES
    }
    values = {
        category: replace(
            getattr(inputs.bundle, category),
            proof=replace(
                getattr(inputs.bundle, category).proof,
                evidence_id=category + "-evidence-" + plan.token,
                source_id=sources[category],
            ),
        )
        for category in readiness.CATEGORIES
    }
    values["actions"] = replace(
        values["actions"],
        known_cases=tuple(
            replace(item, case_id=item.case_id + "-" + plan.token, source_id=sources["actions"])
            for item in values["actions"].known_cases
        ),
    )
    template = replace(
        inputs.policy_template,
        approvals=tuple(
            replace(item, source_id=sources[item.category])
            for item in inputs.policy_template.approvals
        ),
        known_cases=tuple(
            replace(item, case_id=item.case_id + "-" + plan.token, source_id=sources["actions"])
            for item in inputs.policy_template.known_cases
        ),
    )
    return replace(inputs, bundle=replace(inputs.bundle, **values), policy_template=template)


def merged_bindings(packets):
    """Build fixed TEST-only mappings and one unambiguous original-type registry."""
    require(type(packets) is tuple and len(packets) == len(PROJECTS))
    bindings = tuple(provider_bindings(packet) for packet in packets)
    subjects = tuple(packet.request.instrument_id for packet in packets)
    require(
        len(set(subjects)) == len(PROJECTS) and all(value.startswith("TEST:") for value in subjects)
    )
    require(
        all(
            packet.request.data_mode == "fixture" and packet.request.test_scope is True
            for packet in packets
        )
    )
    require(all(not item.corporate and not item.finalization_approvals for item in bindings))
    registry = readiness.TrustedRegistry(
        tuple(approval for item in bindings for approval in item.registry.approvals),
        tuple(case for item in bindings for case in item.registry.known_cases),
    )
    for packet in packets:
        result = readiness.check_readiness(packet.request, packet.bundle, registry)
        require(
            result.status == "fixture_ready" and not result.reasons,
            "NORMAL_CREATION_BROWSER_MERGED_REGISTRY_REJECTED",
        )
    return SimpleNamespace(
        readiness=MappingProxyType(
            {key: provider for item in bindings for key, provider in item.readiness.items()}
        ),
        resume=MappingProxyType(
            {key: provider for item in bindings for key, provider in item.resume.items()}
        ),
        benchmark=MappingProxyType(
            {key: provider for item in bindings for key, provider in item.benchmark.items()}
        ),
        registry=deepcopy(registry),
    )


@dataclass(frozen=True)
class Prepared:
    """Only immutable bytes escape the preparation boundary; reads decode copies."""

    frozen_json: bytes
    baseline_json: bytes
    initial_json: bytes

    def payload(self):
        return json.loads(self.frozen_json)

    def baseline(self):
        return json.loads(self.baseline_json)

    def initial(self):
        return json.loads(self.initial_json)

    @property
    def selections(self):
        return tuple(
            {key: deepcopy(value) for key, value in item.items() if key != "packet"}
            for item in self.payload()["scenarios"]
        )


def remaining_seconds(prepared):
    value = prepared.payload() if type(prepared) is Prepared else prepared
    return (datetime.fromisoformat(value["decision_close"]) - datetime.now(UTC)).total_seconds()


def require_remaining(prepared, minimum=MINIMUM_REMAINING_SECONDS):
    require(type(minimum) is int and MINIMUM_REMAINING_SECONDS <= minimum <= 120)
    require(remaining_seconds(prepared) >= minimum, "NORMAL_CREATION_BROWSER_SETUP_BUDGET_EXPIRED")


def _catalog(engine):
    from current_schema_restore_checks import snapshot

    value = snapshot(engine)
    shape = value["protection_and_sequences"]
    require(
        shape["schema_revision"] == HEAD
        and (shape["table_count"], shape["triggers"]["count"], shape["sequences"]["count"])
        == CATALOG,
        "NORMAL_CREATION_BROWSER_CATALOG_MISMATCH",
    )
    return value


def _no_accounts(connection):
    require(
        all(
            connection.scalar(text("SELECT count(*) FROM " + table)) == 0
            for table in (
                "simulation_accounts",
                "simulation_facts",
                "simulation_commands",
                "simulation_benchmark_pairs",
                "decision_windows",
                "confirmation_runs",
            )
        ),
        "NORMAL_CREATION_BROWSER_PREEXISTING_ACCOUNTS",
    )


def prepare(engine, *, token, identity, minimum_remaining_seconds=MINIMUM_REMAINING_SECONDS):
    """Explicit caller-owned seed; no resource creation, account or app startup.

    A failure is an unknown preparation outcome for the owning controller; it
    must retain the original target and failure. Never re-anchor an old plan.
    """
    require_current_head()
    require_flags()
    identity = admit_identity(identity, token)
    require_url(engine.url, token, identity)
    with engine.connect() as connection, connection.begin():
        connection.execute(text("SET TRANSACTION READ ONLY"))
        require_target(connection, identity)
        _no_accounts(connection)
        require(
            connection.scalar(text("SELECT count(*) FROM strategy_drafts")) == 0,
            "NORMAL_CREATION_BROWSER_PREEXISTING_STRATEGIES",
        )
    original = _catalog(engine)
    anchor = datetime.now(UTC)
    planned = plan_scenarios(anchor, token)
    entries = []
    # One explicit transaction commits only historical TEST sources and normal
    # release commands. An initial publication is not natural collection proof.
    with engine.begin() as connection:
        require_target(connection, identity)
        _no_accounts(connection)
        with Session(bind=connection, join_transaction_mode="rollback_only") as session:
            for project, width, plan in planned:
                initial = publish_initial(session, plan)
                released = publish_release(session, plan)
                require(released["instance"]["desired_state"] == "disabled")
                require(released["code_hash"] == CODE_HASH)
                entries.append((project, width, plan, initial.snapshot_id, deepcopy(released)))
            session.flush()
        _no_accounts(connection)
    # Approval is fixed after the actual publishing transaction has committed.
    scenarios, packets = [], []
    for project, width, plan, snapshot_id, released in entries:
        checked = datetime.now(UTC)
        packet = approve_inputs(
            isolated_inputs(plan, source_inputs(plan, initial_batch(plan), snapshot_id, checked))
        )
        packets.append(packet)
        scenarios.append(
            {
                "project": project,
                "viewport_width": width,
                "scenario_token": plan.token,
                "instrument_id": plan.instrument_id,
                "snapshot_id": snapshot_id,
                "draft_id": released["draft_id"],
                "release_id": released["id"],
                "instance_id": released["id"],
                "strategy_name": released["config"]["name"],
                "experiment_name": "TEST browser " + str(width) + " " + token[:12],
                "initial_cash": "100000.00",
                "execution_profile_id": PROFILE_ID,
                "release": released,
                "packet": packet_payload(packet),
            }
        )
    merged_bindings(tuple(packets))
    baseline = _catalog(engine)
    # The four source observations consume their normal sequence values. Compare
    # all structural components separately from the original sequence-state hash.
    before_schema, after_schema = original["logical"]["schema"], baseline["logical"]["schema"]
    require(
        before_schema["trigger_count"] == after_schema["trigger_count"]
        and all(
            before_schema["components"][key] == after_schema["components"][key]
            for key in ("columns", "triggers", "constraints", "indexes", "functions")
        )
        and original["protection_and_sequences"] == baseline["protection_and_sequences"],
        "NORMAL_CREATION_BROWSER_STRUCTURE_CHANGED",
    )
    payload = {
        "contract": CONTRACT,
        "schema_revision": HEAD,
        "token": token,
        "identity": identity.payload(),
        "scope": "fixture",
        "anchor": anchor.isoformat(),
        "decision_close": (anchor + timedelta(minutes=2)).isoformat(),
        "prepared_at": datetime.now(UTC).isoformat(),
        "catalog": list(CATALOG),
        "baseline_sha256": sha256(baseline),
        "initial_catalog_sha256": sha256(original),
        "strategy_code_hash": CODE_HASH,
        "execution_code_hash": readiness.EXECUTION_CODE_HASH,
        "scenarios": scenarios,
        "limitations": list(LIMITATIONS),
    }
    prepared = Prepared(canonical(payload), canonical(baseline), canonical(original))
    require_remaining(prepared, minimum_remaining_seconds)
    return prepared


def admit_prepared(value):
    """Pure strict decode for the new child; never accepts old 0046 descriptors."""
    require(
        type(value) is dict
        and set(value)
        == {
            "contract",
            "schema_revision",
            "token",
            "identity",
            "scope",
            "anchor",
            "decision_close",
            "prepared_at",
            "catalog",
            "baseline_sha256",
            "initial_catalog_sha256",
            "strategy_code_hash",
            "execution_code_hash",
            "scenarios",
            "limitations",
        }
    )
    require_current_head()
    require(
        value["contract"] == CONTRACT
        and value["schema_revision"] == HEAD
        and value["scope"] == "fixture"
    )
    identity = admit_identity(value["identity"], value["token"])
    require(value["catalog"] == list(CATALOG) and value["limitations"] == list(LIMITATIONS))
    require(
        value["strategy_code_hash"] == CODE_HASH
        and value["execution_code_hash"] == readiness.EXECUTION_CODE_HASH
    )
    for key in ("baseline_sha256", "initial_catalog_sha256"):
        require(type(value[key]) is str and re.fullmatch(r"[0-9a-f]{64}", value[key]) is not None)
    dates = tuple(
        datetime.fromisoformat(value[key]) for key in ("anchor", "prepared_at", "decision_close")
    )
    require(all(stamp.utcoffset() == timedelta(0) for stamp in dates))
    anchor, prepared_at, decision_close = dates
    require(anchor <= prepared_at < decision_close == anchor + timedelta(minutes=2))
    expected = plan_scenarios(anchor, value["token"])
    require(type(value["scenarios"]) is list and len(value["scenarios"]) == len(PROJECTS))
    packets, release_ids, draft_ids = [], [], []
    for entry, (project, width, plan) in zip(value["scenarios"], expected, strict=True):
        require(
            type(entry) is dict
            and set(entry)
            == {
                "project",
                "viewport_width",
                "scenario_token",
                "instrument_id",
                "snapshot_id",
                "draft_id",
                "release_id",
                "instance_id",
                "strategy_name",
                "experiment_name",
                "initial_cash",
                "execution_profile_id",
                "release",
                "packet",
            }
        )
        require(
            (
                entry["project"],
                entry["viewport_width"],
                entry["scenario_token"],
                entry["instrument_id"],
            )
            == (project, width, plan.token, plan.instrument_id)
        )
        require(
            entry["initial_cash"] == "100000.00" and entry["execution_profile_id"] == PROFILE_ID
        )
        require(
            entry["experiment_name"] == "TEST browser " + str(width) + " " + value["token"][:12]
        )
        released = entry["release"]
        require(
            type(released) is dict
            and released["id"] == entry["release_id"]
            and released["draft_id"] == entry["draft_id"]
            and entry["instance_id"] == entry["release_id"]
        )
        require(
            released["code_hash"] == CODE_HASH
            and released["config"]["name"] == entry["strategy_name"]
        )
        require(released["config"]["instrument_ids"] == [plan.instrument_id])
        require(
            released["config"]["timing"]["delay_minutes"] == 30
            and released["config"]["timing"]["deadline_minutes"] == 360
        )
        require(released["instance"]["desired_state"] == "disabled")
        require(released["config"] == strategy_config(plan).model_dump(mode="json"))
        require(released["config_hash"] == digest(released["config"]))
        require(released["version"] == released["draft_revision"] == 1)
        packet = packet_from_payload(entry["packet"])
        require(
            packet.request.instrument_id == plan.instrument_id
            and packet.snapshot_id == entry["snapshot_id"]
        )
        require(anchor <= packet.request.checked_at <= prepared_at < decision_close)
        expected_packet = approve_inputs(
            isolated_inputs(
                plan,
                source_inputs(
                    plan,
                    initial_batch(plan),
                    entry["snapshot_id"],
                    packet.request.checked_at,
                ),
            )
        )
        require(
            packet_payload(packet) == packet_payload(expected_packet),
            "NORMAL_CREATION_BROWSER_FIXED_PACKET_MISMATCH",
        )
        packets.append(packet)
        release_ids.append(entry["release_id"])
        draft_ids.append(entry["draft_id"])
    require(len(set(release_ids)) == len(set(draft_ids)) == len(PROJECTS))
    return identity, tuple(packets), merged_bindings(tuple(packets))
