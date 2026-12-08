"""Re-admit original immutable commands; never call finance writers or readers."""

from sqlalchemy import select

from laicai.execution.benchmark_models import SimulationBenchmarkPair
from laicai.execution.models import SimulationAccount, SimulationCommand, SimulationFact
from laicai.platform.operation_audit_contract import (
    MAX_SAFE,
    AuditObject,
    OperationAuditRejected,
    Record,
    VersionRef,
    canonical,
    digest,
    require,
    utc_clock,
    utc_text,
)
from laicai.research.strategies.models import StrategyCommand, StrategyRelease


def _integer(value, minimum=0):
    require(type(value) is int and minimum <= value <= MAX_SAFE)
    return value


def _object(kind, identifier):
    return AuditObject(kind=kind, id=identifier).model_dump(mode="json")


def _version(kind, identifier, value):
    return VersionRef(kind=kind, object_id=identifier, value=value).model_dump(mode="json")


def _scope(config):
    require(type(config) is dict and type(config.get("instrument_ids")) is list)
    instruments = config["instrument_ids"]
    require(len(instruments) == 1 and type(instruments[0]) is str and instruments[0])
    return "fixture" if instruments[0].startswith("TEST:") else "real"


def source_digest(relation, command):
    require(relation in {"strategy_commands", "simulation_commands"})
    return digest(
        {
            "relation": relation,
            "key": command.key,
            "request_hash": command.request_hash,
            "operation": command.operation,
            "response": command.response,
            "created_at": utc_text(command.created_at),
            "account_id": command.account_id if relation == "simulation_commands" else None,
        }
    )


def project_strategy(command, *, release=None):
    """Only immutable response fields establish versions; no current draft revision."""
    response, operation = command.response, command.operation
    require(type(response) is dict)
    require(
        operation in {"create", "update", "validate", "publish", "copy", "instance", "visibility"}
    )
    before, reason = None, "command_recorded"
    if operation in {"create", "update", "validate", "copy"}:
        identifier, revision = response["id"], _integer(response["revision"], 1)
        scope, obj = _scope(response["config"]), _object("draft", identifier)
        after = _version("draft_revision", identifier, revision)
        if operation in {"create", "copy"}:
            require(revision == 1)
        if operation == "create":
            require(response["origin_release_id"] is None)
        elif operation == "update":
            require(revision >= 2)
        elif operation == "validate":
            validation = response["validation"]
            require(type(validation) is dict and type(validation.get("passed")) is bool)
            require(type(validation.get("checked_revision")) is int)
            require(validation["checked_revision"] == revision)
            reason = "validation_result_saved"
        elif operation == "copy":
            require(release is not None and response["origin_release_id"] == release.id)
            require(scope == _scope(release.config))
            require(response["config"]["instrument_ids"] == release.config["instrument_ids"])
            before = _version("release_version", release.id, _integer(release.version, 1))
    elif operation == "publish":
        identifier = response["id"]
        obj, scope = _object("release", identifier), _scope(response["config"])
        before = _version(
            "draft_revision", response["draft_id"], _integer(response["draft_revision"], 1)
        )
        after = _version("release_version", identifier, _integer(response["version"], 1))
        require(release is not None and release.id == identifier)
        require(release.draft_id == response["draft_id"])
        require(
            type(release.draft_revision) is int
            and release.draft_revision == response["draft_revision"]
        )
        require(type(release.version) is int and release.version == response["version"])
        require(canonical(release.config) == canonical(response["config"]))
    else:
        require(release is not None and release.id == response["release_id"])
        identifier, revision = release.id, _integer(response["revision"], 1)
        scope = _scope(release.config)
        if operation == "instance":
            require(response["desired_state"] in {"disabled", "running", "paused", "stopped"})
            obj, after = (
                _object("instance", identifier),
                _version("instance_revision", identifier, revision),
            )
        else:
            require(type(response["archived"]) is bool)
            obj = _object("release_visibility", identifier)
            after = _version("visibility_revision", identifier, revision)
        # The immutable response does not distinguish a no-op from an increment.
        # A nullable previous reference is honest; current mutable state is not history.
    return {
        "scope": scope,
        "action": "strategy." + operation,
        "object": obj,
        "before_version": before,
        "after_version": after,
        "reason": reason,
        "occurred_at": utc_text(command.created_at),
    }


def project_account(command, *, account, pair=None, strategy_account=None, fact=None):
    response, operation = command.response, command.operation
    require(type(response) is dict)
    require(
        operation in {"open", "submit", "cancel", "state", "archive", "confirm", "resume", "action"}
    )
    require(account is not None and command.account_id == account.id == response["id"])
    require(account.role == response["role"] and account.role in {"strategy", "benchmark"})
    require(account.data_mode == response["data_mode"] and account.data_mode in {"fixture", "real"})
    require((account.data_mode == "fixture") == account.instrument_id.startswith("TEST:"))
    require(account.release_id == response["release_id"])
    require(
        account.instrument_id == response["instrument_id"]
        and account.currency == response["currency"]
    )
    require(account.binding_hash == response["binding_hash"])
    require(utc_clock(command.created_at) == utc_clock(response["processed_at"]))
    revision = _integer(response["revision"])
    if operation == "open":
        require(revision == 0)
        require(utc_clock(command.created_at) == utc_clock(account.created_at))
    else:
        require(revision > 0 and fact is not None)
        require(fact.command_key == command.key and fact.account_id == account.id)
        require(
            fact.operation == operation and type(fact.sequence) is int and fact.sequence == revision
        )
        require(fact.result_hash == response["state_hash"])
        require(utc_clock(fact.processed_at) == utc_clock(command.created_at))
    kind, identifier, version_kind = "account", account.id, "account_revision"
    if account.role == "benchmark":
        require(pair is not None and strategy_account is not None)
        require(pair.benchmark_account_id == account.id)
        require(
            pair.strategy_account_id == strategy_account.id and strategy_account.role == "strategy"
        )
        require(account.binding["pair_id"] == strategy_account.binding["pair_id"] == pair.id)
        require(account.release_id == strategy_account.release_id)
        require(account.instrument_id == strategy_account.instrument_id)
        require(
            account.currency == strategy_account.currency
            and account.data_mode == strategy_account.data_mode
        )
        kind, identifier, version_kind = "benchmark", strategy_account.id, "benchmark_revision"
    return {
        "scope": account.data_mode,
        "action": "account." + operation,
        "object": _object(kind, identifier),
        "before_version": None,
        "after_version": _version(version_kind, identifier, revision),
        "reason": "command_recorded",
        "occurred_at": utc_text(command.created_at),
    }


def _original_projection(session, row):
    if row.strategy_command_key is not None:
        require(row.simulation_command_key is None)
        command = session.get(StrategyCommand, row.strategy_command_key)
        require(command is not None and command.response is not None)
        operation, response = command.operation, command.response
        release = None
        if operation in {"instance", "visibility"}:
            release = session.get(StrategyRelease, response["release_id"])
        elif operation == "copy":
            release = session.get(StrategyRelease, response["origin_release_id"])
        elif operation == "publish":
            release = session.get(StrategyRelease, response["id"])
        return command, "strategy_commands", project_strategy(command, release=release)
    require(row.simulation_command_key is not None)
    command = session.get(SimulationCommand, row.simulation_command_key)
    require(command is not None)
    account = session.get(SimulationAccount, command.account_id)
    require(account is not None)
    pair, strategy, fact = None, None, None
    if account.role == "benchmark":
        pair = session.get(SimulationBenchmarkPair, account.binding["pair_id"])
        require(pair is not None)
        strategy = session.get(SimulationAccount, pair.strategy_account_id)
    if command.operation != "open":
        fact = session.scalar(
            select(SimulationFact).where(SimulationFact.command_key == command.key)
        )
    projection = project_account(
        command, account=account, pair=pair, strategy_account=strategy, fact=fact
    )
    return command, "simulation_commands", projection


def record_from_row(session, row):
    """Caller supplies its RR/read-only snapshot; every source is checked afresh."""
    try:
        with session.no_autoflush:
            require(not session.new and not session.dirty and not session.deleted)
            require(type(row.payload) is dict and "id" not in row.payload)
            record = Record.model_validate({**row.payload, "id": row.id})
            require(type(row.ordinal) is int and row.ordinal == record.ordinal)
            require(row.scope == record.scope and row.source_ref == record.source_ref)
            require(utc_clock(row.occurred_at) == record.occurred_at)
            require(utc_clock(row.recorded_at) == record.recorded_at)
            command, relation, projection = _original_projection(session, row)
            require(source_digest(relation, command) == row.source_digest)
            actual = {key: record.model_dump(mode="json")[key] for key in projection}
            require(canonical(actual) == canonical(projection))
            return record
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        raise OperationAuditRejected() from None
