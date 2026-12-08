"""Pure current-head journal oracle; capture is never delivery or authorization.

All rows come from one bounded, quiescent RR/read-only sample. Original PG JSON
bytes bind the sample to the whole catalog; typed projections bind new edges to
the independently replayed partial financial/report snapshot. No provider is invoked.
"""

import hashlib
import json
import re
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import DateTime, Integer, Numeric

from laicai.execution import replay
from laicai.execution.benchmark_models import SimulationBenchmarkPair
from laicai.execution.comparison_models import SimulationComparisonReport
from laicai.execution.models import SimulationAccount, SimulationFact
from laicai.execution.valuation_models import SimulationValuationReport
from laicai.market.models import Instrument
from laicai.platform import (
    comparison_source_contract as comparison,
)
from laicai.platform import (
    confirmation_source_contract as confirmation,
)
from laicai.platform import (
    corporate_source_contract as corporate,
)
from laicai.platform import (
    decision_source_contract as decision,
)
from laicai.platform import (
    task_source_contract as research,
)
from laicai.platform import (
    valuation_source_contract as valuation,
)

CONTRACT = "current-worker-partial-restore-journal/v1"
TABLE = "platform_task_source_events"
SEQUENCE = "platform_task_source_events_id_seq"
MARKERS = {
    "platform_task_source_capture": research.CONTRACT,
    "platform_confirmation_source_capture": confirmation.CONTRACT,
    "platform_valuation_source_capture": valuation.CONTRACT,
    "platform_corporate_source_capture": corporate.CONTRACT,
    "platform_comparison_source_capture": comparison.CONTRACT,
    "platform_decision_source_capture": decision.CONTRACT,
}
PROOF_MODELS = {
    "simulation_accounts": SimulationAccount,
    "simulation_facts": SimulationFact,
    "simulation_benchmark_pairs": SimulationBenchmarkPair,
    "account_valuations": SimulationValuationReport,
    "account_comparisons": SimulationComparisonReport,
    "instruments": Instrument,
}
FAMILIES = {
    research.CONTRACT: ("research_runs", "research_attempts", "backtest_runs", "backtest_attempts"),
    confirmation.CONTRACT: ("confirmation_runs", "confirmation_attempts"),
    valuation.CONTRACT: ("valuation_jobs",),
    corporate.CONTRACT: ("action_jobs",),
    comparison.CONTRACT: ("comparison_jobs",),
    decision.CONTRACT: ("decision_windows",),
}
VALIDATORS = {
    research.CONTRACT: research.validate_source_event,
    confirmation.CONTRACT: confirmation.validate_confirmation_source_event,
    valuation.CONTRACT: valuation.validate_valuation_source_event,
    corporate.CONTRACT: corporate.validate_corporate_source_event,
    comparison.CONTRACT: comparison.validate_comparison_source_event,
    decision.CONTRACT: decision.validate_decision_source_event,
}
ERROR_CODES = frozenset(
    "CURRENT_PARTIAL_RESTORE_JOURNAL_" + suffix
    for suffix in (
        "INVALID",
        "PREFIX_CHANGED",
        "MARKER_INVALID",
        "PROOF_INVALID",
        "CONTEXT_INVALID",
        "CHAIN_INVALID",
        "EDGE_INVALID",
        "CLOCK_INVALID",
        "SEQUENCE_INVALID",
        "INCOMPLETE",
    )
)
_HASH = re.compile(r"[0-9a-f]{64}\Z", re.ASCII)
MAX_ROWS = 1024
MAX_ROW_BYTES = 256 * 1024


class JournalRejected(ValueError):
    def __init__(self, code):
        self.code = (
            code
            if type(code) is str and code in ERROR_CODES
            else ("CURRENT_PARTIAL_RESTORE_JOURNAL_INVALID")
        )
        super().__init__(self.code)


def _reject(suffix):
    raise JournalRejected("CURRENT_PARTIAL_RESTORE_JOURNAL_" + suffix)


def _time(value):
    if type(value) is str:
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if type(value) is not datetime or value.utcoffset() != timedelta(0):
        _reject("CLOCK_INVALID")
    return value.astimezone(UTC)


def _integer(value, minimum=0):
    if type(value) is not int or not minimum <= value <= 9007199254740991:
        _reject("INVALID")
    return value


def _hash(value):
    if type(value) is not str or not _HASH.fullmatch(value):
        _reject("PROOF_INVALID")
    return value


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            _reject("INVALID")
        result[key] = value
    return result


def _constant(_):
    _reject("INVALID")


def decode(raw):
    if type(raw) is not str or len(raw.encode("utf-8")) > MAX_ROW_BYTES:
        _reject("INVALID")
    value = json.loads(raw, object_pairs_hook=_pairs, parse_constant=_constant, parse_float=Decimal)
    if type(value) is not dict:
        _reject("INVALID")
    return value


def rows_hash(rows):
    digest = hashlib.sha256()
    for row in rows:
        encoded = row.encode("utf-8")
        digest.update(len(encoded).to_bytes(8, "big"))
        digest.update(encoded)
    return {"count": len(rows), "sha256": digest.hexdigest()}


def _same(left, right):
    # Canonical JSON distinguishes bool/int and never uses permissive Python ==.
    return replay.digest(left) == replay.digest(right)


def markers(value, *, at):
    if type(value) is not dict or set(value) != set(MARKERS):
        _reject("MARKER_INVALID")
    result = {}
    for name, contract in MARKERS.items():
        raw = value[name]
        if type(raw) is not list or len(raw) != 1:
            _reject("MARKER_INVALID")
        row = decode(raw[0])
        if set(row) != {"singleton", "contract", "started_at"} or (
            row["singleton"] is not True or row["contract"] != contract
        ):
            _reject("MARKER_INVALID")
        stamp = _time(row["started_at"])
        if stamp > at:
            _reject("MARKER_INVALID")
        result[contract] = stamp
    return result


def _typed(raw, model):
    columns = {column.name: column for column in model.__table__.columns}
    if set(raw) != set(columns):
        _reject("PROOF_INVALID")
    result = dict(raw)
    for name, column in columns.items():
        value = result[name]
        if value is None:
            if not column.nullable:
                _reject("PROOF_INVALID")
        elif isinstance(column.type, DateTime):
            result[name] = replay.encode(_time(value))
        elif isinstance(column.type, Integer):
            _integer(value)
        elif isinstance(column.type, Numeric):
            if type(value) not in (int, Decimal):
                _reject("PROOF_INVALID")
            result[name] = replay.encode(Decimal(value))
    return result


def _proof(before, after, catalog_before, catalog_after, financial, descriptor):
    if any(type(value) is not dict or set(value) != set(PROOF_MODELS) for value in (before, after)):
        _reject("PROOF_INVALID")
    result = {}
    for name, model in PROOF_MODELS.items():
        if before[name] != after[name] or any(
            catalog["logical"][name] != rows_hash(raw)
            for catalog, raw in ((catalog_before, before[name]), (catalog_after, after[name]))
        ):
            _reject("PROOF_INVALID")
        result[name] = [_typed(decode(row), model) for row in before[name]]
    if (
        type(financial) is not dict
        or set(financial)
        != {
            "contract",
            "variant",
            "context_hash",
            "financial",
            "valuation_reports",
            "comparison_reports",
            "current",
            "comparison_export_hashes",
            "price_publication",
        }
        or financial.get("contract") != "current-worker-partial-checks/v1"
        or financial.get("variant") != "priced"
        or financial.get("context_hash") != descriptor["context_hash"]
        or set(financial["financial"]) != {"strategy", "benchmark"}
        or set(financial["valuation_reports"]) != {"strategy", "benchmark"}
        or set(financial["current"])
        != {"watermarks", "valuation_report_ids", "comparison_report_id"}
        or any(
            set(financial["current"][name]) != {"strategy", "benchmark"}
            for name in ("watermarks", "valuation_report_ids")
        )
        or type(financial["price_publication"]) is not dict
        or set(financial["price_publication"]) != {"snapshot", "bar", "observation", "member"}
    ):
        _reject("PROOF_INVALID")
    chain = descriptor["chain"]
    accounts = {row["id"]: row for row in result["simulation_accounts"]}
    if set(accounts) != {chain[role + "_account_id"] for role in ("strategy", "benchmark")}:
        _reject("PROOF_INVALID")
    all_facts, all_reports = [], []
    for role in ("strategy", "benchmark"):
        original = financial["financial"][role]
        expected_fields = {"account", "facts", "run", "attempts", "commands", "fact_receipts"}
        if role == "strategy":
            expected_fields |= {"export_hashes"}
        if type(original) is not dict or set(original) != expected_fields:
            _reject("PROOF_INVALID")
        row = accounts[chain[role + "_account_id"]]
        account = original["account"]
        if (
            type(account) is not dict
            or set(account)
            != {
                "id",
                "revision",
                "state_hash",
                "binding_hash",
                "cash",
                "fees",
                "frozen_cash",
                "available_cash",
                "positions",
                "orders",
            }
            or any(
                type(account[name]) is not str
                for name in ("cash", "fees", "frozen_cash", "available_cash")
            )
        ):
            _reject("PROOF_INVALID")
        if role == "strategy":
            if type(original["export_hashes"]) is not dict or set(original["export_hashes"]) != {
                "json",
                "csv",
            }:
                _reject("PROOF_INVALID")
            for value in original["export_hashes"].values():
                _hash(value)
        if any(
            not _same(account[name], row[name])
            for name in ("id", "revision", "state_hash", "binding_hash")
        ) or (
            row["role"] != role
            or row["instrument_id"] != chain["instrument_id"]
            or row["data_mode"] != "fixture"
            or row["revision"] != chain["prepared_accounts"][role]["revision"] + 5
            or row["binding_hash"] != chain["prepared_accounts"][role]["binding_hash"]
        ):
            _reject("PROOF_INVALID")
        facts = original["facts"]
        if (
            type(facts) is not list
            or len(facts) != row["revision"]
            or any(
                fact["account_id"] != row["id"]
                or type(fact["sequence"]) is not int
                or fact["sequence"] != index
                for index, fact in enumerate(facts, 1)
            )
            or facts[-1]["result_hash"] != row["state_hash"]
        ):
            _reject("PROOF_INVALID")
        all_facts.extend(facts)
        reports = financial["valuation_reports"][role]
        if (
            type(reports) is not list
            or not reports
            or any(report["account_id"] != row["id"] for report in reports)
        ):
            _reject("PROOF_INVALID")
        all_reports.extend(reports)
    if type(financial["comparison_export_hashes"]) is not dict or set(
        financial["comparison_export_hashes"]
    ) != {"json", "csv"}:
        _reject("PROOF_INVALID")
    for value in financial["comparison_export_hashes"].values():
        _hash(value)
    for table, values in (
        ("simulation_facts", all_facts),
        ("account_valuations", all_reports),
        ("account_comparisons", financial["comparison_reports"]),
    ):
        if not _same(
            sorted(result[table], key=lambda row: row["id"]),
            sorted(values, key=lambda row: row["id"]),
        ):
            _reject("PROOF_INVALID")
    return result, accounts


def _contexts(proof, accounts, financial, descriptor):
    chain = descriptor["chain"]
    identities = [row for row in proof["instruments"] if row["id"] == chain["instrument_id"]]
    pairs = proof["simulation_benchmark_pairs"]
    if len(identities) != 1 or len(pairs) != 1 or pairs[0]["id"] != chain["pair_id"]:
        _reject("CONTEXT_INVALID")
    identity, pair = identities[0], pairs[0]
    strategy, benchmark = (
        accounts[chain[role + "_account_id"]] for role in ("strategy", "benchmark")
    )
    if (
        pair["strategy_account_id"] != strategy["id"]
        or pair["benchmark_account_id"] != benchmark["id"]
        or identity["verification_status"] != "fixture"
        or identity["venue"] != "TEST"
        or identity["currency"] != strategy["currency"]
        or benchmark["currency"] != strategy["currency"]
        or pair["policy_hash"] != replay.digest(pair["policy"])
        or strategy["binding_hash"] != replay.digest(strategy["binding"])
        or benchmark["binding_hash"] != replay.digest(benchmark["binding"])
    ):
        _reject("CONTEXT_INVALID")
    expected, witnesses = {}, {}
    for role, row in (("strategy", strategy), ("benchmark", benchmark)):
        facts = financial["financial"][role]["facts"]
        head = {
            "head_revision": row["revision"],
            "head_state_hash": row["state_hash"],
            "head_fact_id": facts[-1]["id"],
        }
        base = {
            "account_id": row["id"],
            "visible_account_id": strategy["id"],
            "account_role": role,
            "binding_hash": row["binding_hash"],
            "pair_id": pair["id"] if role == "benchmark" else None,
            "instrument_id": identity["id"],
            "currency": identity["currency"],
            "data_mode": "fixture",
            **head,
        }
        expected["valuation_jobs", row["id"]] = valuation.ValuationContext.model_validate(base)
        expected["action_jobs", row["id"]] = corporate.CorporateContext.model_validate(
            {**base, "venue": identity["venue"], "timezone": identity["timezone"]}
        )
        reports = financial["valuation_reports"][role]
        sequence = financial["current"]["watermarks"][role]
        _integer(sequence, 1)
        selected = [report for report in reports if report["sequence"] == sequence]
        if len(selected) != 1 or sequence != max(
            _integer(report["sequence"], 1) for report in reports
        ):
            _reject("CONTEXT_INVALID")
        report = selected[0]
        if report["id"] != financial["current"]["valuation_report_ids"][role] or (
            report["account_revision"] != row["revision"]
            or report["state_hash"] != row["state_hash"]
        ):
            _reject("CONTEXT_INVALID")
        witnesses[role] = {
            **head,
            "valuation_sequence": sequence,
            "valuation_report_id": report["id"],
            **{
                "valuation_" + key: report[key]
                for key in (
                    "account_revision",
                    "state_hash",
                    "input_hash",
                    "manifest_hash",
                    "payload_hash",
                    "as_of",
                    "known_at",
                    "recorded_at",
                )
            },
            "valuation_block": None,
        }
    expected["comparison_jobs", pair["id"]] = comparison.ComparisonContext.model_validate(
        {
            "pair_id": pair["id"],
            "strategy_account_id": strategy["id"],
            "benchmark_account_id": benchmark["id"],
            "strategy_binding_hash": strategy["binding_hash"],
            "benchmark_binding_hash": benchmark["binding_hash"],
            "policy_hash": pair["policy_hash"],
            "instrument_id": identity["id"],
            "currency": identity["currency"],
            "data_mode": "fixture",
            "created_at": pair["created_at"],
            "venue": identity["venue"],
            "timezone": identity["timezone"],
            **witnesses,
        }
    )
    return expected


def _job_map(jobs):
    result = {("comparison_jobs", jobs["comparison"]["pair_id"]): jobs["comparison"]}
    for relation, category in (("action_jobs", "corporate"), ("valuation_jobs", "valuation")):
        for row in jobs[category].values():
            result[relation, row["account_id"]] = row
    return result


def _source_rows(raws, installations, *, through):
    if type(raws) is not list or len(raws) > MAX_ROWS or raws != sorted(raws):
        _reject("INVALID")
    result = {}
    for raw in raws:
        value = decode(raw)
        source = VALIDATORS[value["contract"]](
            value, capture_started_at=installations[value["contract"]]
        )
        if source.id in result or source.captured_at > through:
            _reject("INVALID")
        result[source.id] = (raw, source)
    return result


def verify(
    before,
    after,
    *,
    baseline_catalog,
    after_catalog,
    descriptor,
    baseline_financial,
    baseline_jobs,
    final_jobs,
    started_at,
    stopped_at,
):
    """Close every new row to one actual job edge; never infer delivery from IDs."""
    try:
        started, stopped = _time(started_at), _time(stopped_at)
        old_markers = markers(before["capture_markers"], at=started)
        if before["capture_markers"] != after["capture_markers"]:
            _reject("MARKER_INVALID")
        for table in MARKERS:
            for catalog, value in ((baseline_catalog, before), (after_catalog, after)):
                if catalog["logical"][table] != rows_hash(value["capture_markers"][table]):
                    _reject("MARKER_INVALID")
        proof, accounts = _proof(
            before["proof_tables"],
            after["proof_tables"],
            baseline_catalog,
            after_catalog,
            baseline_financial,
            descriptor,
        )
        contexts = _contexts(proof, accounts, baseline_financial, descriptor)
        old = _source_rows(before["tables"][TABLE], old_markers, through=started)
        new = _source_rows(after["tables"][TABLE], old_markers, through=stopped)
        if any(
            identifier not in new or raw != new[identifier][0]
            for identifier, (raw, _) in old.items()
        ):
            _reject("PREFIX_CHANGED")
        baseline, final = _job_map(baseline_jobs), _job_map(final_jobs)
        if set(baseline) != set(contexts) or set(final) != set(contexts):
            _reject("PROOF_INVALID")
        for role in ("strategy", "benchmark"):
            key = "valuation_jobs", descriptor["chain"][role + "_account_id"]
            report = next(
                row
                for row in baseline_financial["valuation_reports"][role]
                if row["id"] == baseline_financial["current"]["valuation_report_ids"][role]
            )
            if (
                baseline[key]["last_report_id"] != report["id"]
                or baseline[key]["last_input_hash"] != report["input_hash"]
            ):
                _reject("PROOF_INVALID")
        current_comparison = next(
            row
            for row in baseline_financial["comparison_reports"]
            if row["id"] == baseline_financial["current"]["comparison_report_id"]
        )
        pair_key = "comparison_jobs", descriptor["chain"]["pair_id"]
        if (
            baseline[pair_key]["last_report_id"] != current_comparison["id"]
            or baseline[pair_key]["last_input_hash"] != current_comparison["input_hash"]
        ):
            _reject("PROOF_INVALID")
        latest, counts, evidence = {}, dict.fromkeys(contexts, 0), []
        causes = {"own_due": [], "valuation_dependency": []}
        for _, source in sorted(old.values(), key=lambda item: item[1].id):
            key = source.source_relation, source.run_id
            if key in contexts:
                latest[key] = source
        for key, expected in contexts.items():
            if (
                key not in latest
                or not _same(latest[key].after.model_dump(mode="python"), baseline[key])
                or (latest[key].context != expected)
            ):
                _reject("CHAIN_INVALID")
        added = sorted(set(new) - set(old))
        for identifier in added:
            source = new[identifier][1]
            key = source.source_relation, source.run_id
            if key not in contexts or source.operation != "update" or source.before is None:
                _reject("EDGE_INVALID")
            previous = latest[key]
            if source.before != previous.after or source.context != contexts[key]:
                _reject("CHAIN_INVALID")
            at, prior = source.after.last_checked_at, source.before.last_checked_at
            if (
                at is None
                or prior is None
                or not started <= at <= source.captured_at <= stopped
                or (
                    at <= prior
                    or source.captured_at < previous.captured_at
                    or source.after.next_check_at != at + timedelta(minutes=15)
                )
            ):
                _reject("CLOCK_INVALID")
            due = at >= source.before.next_check_at
            dependency = key[0] == "comparison_jobs" and any(
                other.source_relation == "valuation_jobs"
                and other.id < source.id
                and prior < other.after.last_checked_at <= at
                and other.captured_at <= source.captured_at
                for other in evidence
            )
            if not due and not dependency:
                _reject("CLOCK_INVALID")
            if key[0] == "comparison_jobs":
                causes["own_due" if due else "valuation_dependency"].append(identifier)
            allowed = {"last_checked_at", "next_check_at"}
            if key[0] == "action_jobs":
                allowed |= {"last_input_hash"}
            if any(
                not _same(value, final[key][name])
                for name, value in source.after.model_dump(mode="python").items()
                if name not in allowed
            ) or (
                key[0] == "action_jobs"
                and source.after.last_input_hash != final[key]["last_input_hash"]
            ):
                _reject("EDGE_INVALID")
            latest[key], counts[key] = source, counts[key] + 1
            evidence.append(source)
        if any(
            count == 0 or not _same(latest[key].after.model_dump(mode="python"), final[key])
            for key, count in counts.items()
        ):
            _reject("INCOMPLETE")
        old_sequence, new_sequence = (
            before["sequence_runtime"][SEQUENCE],
            after["sequence_runtime"][SEQUENCE],
        )
        configs = baseline_catalog["protection_and_sequences"]["sequences"]["items"]
        selected = [row for row in configs if row["name"] == SEQUENCE]
        if len(selected) != 1 or any(
            not _same(selected[0].get(key), value)
            for key, value in {
                "schema": "public",
                "data_type": "bigint",
                "start": 1,
                "minimum": 1,
                "maximum": 9223372036854775807,
                "increment": 1,
                "cache": 1,
                "cycle": False,
                "owner": "laicai",
                "persistence": "p",
                "owned_by": [
                    {"schema": "public", "table": TABLE, "column": "id", "dependency": "i"}
                ],
            }.items()
        ):
            _reject("SEQUENCE_INVALID")
        start = _integer(old_sequence["last_value"], 1) + int(old_sequence["is_called"])
        if old and (old_sequence["is_called"] is not True or max(old) >= start):
            _reject("SEQUENCE_INVALID")
        if added != list(range(start, start + len(added))) or new_sequence != {
            "last_value": start + len(added) - 1,
            "is_called": True,
        }:
            _reject("SEQUENCE_INVALID")
        return {
            "contract": CONTRACT,
            "new_events": len(added),
            "source_ids": added,
            "subjects": 5,
            "comparison_causes": {
                key: {"count": len(value), "source_ids": value} for key, value in causes.items()
            },
            "by_relation": {
                relation: sum(count for (name, _), count in counts.items() if name == relation)
                for relation in ("action_jobs", "valuation_jobs", "comparison_jobs")
            },
        }
    except JournalRejected:
        raise
    except Exception:
        _reject("INVALID")
