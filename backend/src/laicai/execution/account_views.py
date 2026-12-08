"""Read models for one forward account; never aggregate currencies or invent NAV."""

import base64
import json
import re
from datetime import UTC, datetime

from sqlalchemy import select, text, tuple_
from sqlalchemy.orm import Session

from laicai.execution import (
    accounts,
    decision_jobs,
    registered_signal_contract,
    replay,
    resume_contract,
    resume_gate,
    subjects,
)
from laicai.execution.models import SimulationAccount, SimulationConfirmationRun
from laicai.research.strategies.models import StrategyRelease

_LIST_FIELDS = {
    "version",
    "database",
    "scope",
    "include_archived",
    "limit",
    "upper",
    "members_hash",
    "members_count",
}
REGISTERED_OBSERVATION_FIELDS = (
    "id",
    "run_id",
    "attempt",
    "instance_revision",
    "input_hash",
    "result_hash",
    "contract_hash",
    "generated_at",
    "recorded_at",
    "valid_until",
)


def _registered_observation(
    provenance: dict, *, submitted_at: str, expected_mode="fixture", expected_instrument_id=None
) -> dict | None:
    """Validate the frozen receipt, then expose identifiers rather than proof JSON.

    Never resolve a current instance or its latest observation. A scheduled fact
    missing its own registered receipt is corrupt, not an older manual submission.
    """
    receipt = provenance.get("registered_observation")
    if (
        "registered_observation" not in provenance
        and "decision_window_id" not in provenance
        and provenance.get("kind") != "registered_formal_fixture_submission"
    ):
        return None
    try:
        registered_signal_contract.validate_frozen_registered_signal(
            receipt,
            release_id=provenance["release_id"],
            snapshot_id=provenance["snapshot_id"],
            source_observation_id=provenance["observation_id"],
            decision_close_at=datetime.fromisoformat(provenance["decision_close_at"]),
            submitted_at=datetime.fromisoformat(submitted_at),
            expected_mode=expected_mode,
            expected_instrument_id=expected_instrument_id,
        )
        return {name: receipt[name] for name in REGISTERED_OBSERVATION_FIELDS}
    except (
        registered_signal_contract.SignalContractRejected,
        KeyError,
        TypeError,
        ValueError,
    ):
        raise accounts.AccountConflict("ACCOUNT_REGISTERED_OBSERVATION_MISMATCH") from None


def _source_context(fact, *, expected_mode="fixture", expected_instrument_id=None) -> dict:
    provenance = fact.payload["provenance"]
    return {
        "order_id": fact.payload["request"]["order_id"],
        **{
            name: provenance[name]
            for name in (
                "snapshot_id",
                "calendar_id",
                "observation_id",
                "source_observed_at",
                "decision_generated_at",
                "input_cutoff",
                "target_weight",
            )
        },
        "registered_observation": _registered_observation(
            provenance,
            submitted_at=fact.payload["request"]["submitted_at"],
            expected_mode=expected_mode,
            expected_instrument_id=expected_instrument_id,
        ),
    }


def _list_encode(value: dict) -> str:
    return (
        base64.urlsafe_b64encode(json.dumps(value, sort_keys=True, separators=(",", ":")).encode())
        .decode()
        .rstrip("=")
    )


def _list_decode(token: str, code: str) -> dict:
    try:
        if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,2048}", token):
            raise ValueError
        value = json.loads(
            base64.b64decode(token + "=" * (-len(token) % 4), altchars=b"-_", validate=True)
        )
        # Canonical encoding also rejects duplicate JSON keys and alternate spellings.
        if not isinstance(value, dict) or _list_encode(value) != token:
            raise ValueError
        return value
    except (ValueError, TypeError, UnicodeError):
        raise accounts.AccountConflict(code, 422) from None


def _list_position(value: object) -> tuple[datetime, str]:
    if (
        not isinstance(value, dict)
        or set(value) != {"created_at", "id"}
        or not isinstance(value["id"], str)
        or not 1 <= len(value["id"]) <= 36
        or not isinstance(value["created_at"], str)
    ):
        raise ValueError
    at = datetime.fromisoformat(value["created_at"])
    if at.utcoffset() is None or at.astimezone(UTC).isoformat() != value["created_at"]:
        raise ValueError
    return at, value["id"]


def _list_database(session: Session) -> str:
    engine = session.get_bind().engine
    configured = engine.url.database
    if (
        not isinstance(configured, str)
        or session.scalar(text("SELECT current_database()")) != configured
    ):
        raise accounts.AccountConflict("ACCOUNT_LIST_STORAGE_MISMATCH", 503)
    return replay.digest({"host": engine.url.host, "port": engine.url.port, "database": configured})


def _list_members(session: Session, scope: str, include_archived: bool, upper=None) -> list[dict]:
    query = select(SimulationAccount.id, SimulationAccount.created_at).where(
        SimulationAccount.data_mode == scope, SimulationAccount.role == "strategy"
    )
    if not include_archived:
        query = query.where(SimulationAccount.archived.is_(False))
    if upper is not None:
        at, identifier = _list_position(upper)
        query = query.where(
            tuple_(SimulationAccount.created_at, SimulationAccount.id) <= (at, identifier)
        )
    return [
        {"id": identifier, "created_at": created_at.astimezone(UTC).isoformat()}
        for identifier, created_at in session.execute(
            query.order_by(SimulationAccount.created_at.desc(), SimulationAccount.id.desc())
        )
    ]


def require_scope(session: Session, scope: str, row: SimulationAccount | None = None) -> None:
    if scope == "fixture":
        accounts.fixture_gate(session, row.instrument_id if row else "TEST:view", test_scope=True)
    elif scope != "real":
        raise accounts.AccountConflict("INVALID_ACCOUNT_SCOPE", 422)
    if row is not None and row.data_mode != scope:
        raise accounts.AccountConflict("ACCOUNT_SCOPE_MISMATCH", 403)
    if row is not None:
        try:
            subjects.require_account_subject(session, row)
        except subjects.SubjectRejected as error:
            raise accounts.AccountConflict(error.code, 403) from None


def _name(session: Session, row: SimulationAccount) -> str:
    name = row.binding.get("name")
    return (
        name
        if (
            type(name) is str
            and 1 <= len(name) <= 80
            and name == name.strip()
            and not any(ord(char) < 32 or ord(char) == 127 for char in name)
        )
        else "账户名称不可用"
    )


def require_strategy(row: SimulationAccount) -> None:
    """The independent passive account is read through its paired experiment only."""
    if row.role != "strategy":
        raise accounts.AccountConflict("BENCHMARK_ACCOUNT_READ_ONLY", 403)


def _list_item(session: Session, row: SimulationAccount, summary: dict | None, error=None) -> dict:
    return {
        "id": row.id,
        "release_id": row.release_id,
        "instrument_id": row.instrument_id,
        "name": _name(session, row),
        "currency": row.currency,
        "data_mode": row.data_mode,
        "desired_state": summary["desired_state"] if summary else None,
        "archived": row.archived,
        "health": "ready"
        if summary
        else (
            "incompatible"
            if error
            and error.code
            in ("FROZEN_BINDING_MISMATCH", "LOADED_ARTIFACT_MISMATCH", "FROZEN_RELEASE_MISMATCH")
            else "invalid"
        ),
        "reason_code": error.code if error else None,
        "revision": summary["revision"] if summary else None,
        "cash": summary["cash"] if summary else None,
        "frozen_cash": summary["frozen_cash"] if summary else None,
        "available_cash": summary["available_cash"] if summary else None,
        "order_count": len(summary["orders"]) if summary else None,
    }


def list_accounts(
    session: Session,
    *,
    scope: str,
    include_archived: bool,
    limit: int,
    context: str | None = None,
    cursor: str | None = None,
) -> dict:
    """Freeze eligible members, not mutable account balances, across keyset pages.

    Openings cannot be deleted or rewritten. Newer openings stay beyond the fixed
    upper bound; an unexpected older insertion or changed archive eligibility
    invalidates the context instead of silently skipping or duplicating members.
    """
    require_scope(session, scope)
    if type(include_archived) is not bool or type(limit) is not int or not 1 <= limit <= 100:
        raise accounts.AccountConflict("INVALID_ACCOUNT_LIST_CONTEXT", 422)
    if cursor is not None and context is None:
        raise accounts.AccountConflict("INVALID_ACCOUNT_LIST_CURSOR", 422)
    database = _list_database(session)
    if context is None:
        members = _list_members(session, scope, include_archived)
        listing = {
            "version": 1,
            "database": database,
            "scope": scope,
            "include_archived": include_archived,
            "limit": limit,
            "upper": members[0] if members else None,
            "members_hash": replay.digest(members),
            "members_count": len(members),
        }
        context = _list_encode(listing)
    else:
        listing = _list_decode(context, "INVALID_ACCOUNT_LIST_CONTEXT")
        try:
            if (
                set(listing) != _LIST_FIELDS
                or type(listing["version"]) is not int
                or listing["version"] != 1
                or listing["database"] != database
                or listing["scope"] != scope
                or type(listing["include_archived"]) is not bool
                or listing["include_archived"] != include_archived
                or type(listing["limit"]) is not int
                or listing["limit"] != limit
                or type(listing["members_count"]) is not int
                or listing["members_count"] < 0
                or not isinstance(listing["members_hash"], str)
                or not re.fullmatch(r"[a-f0-9]{64}", listing["members_hash"])
                or (listing["upper"] is None) != (listing["members_count"] == 0)
            ):
                raise ValueError
            if listing["upper"] is not None:
                _list_position(listing["upper"])
        except (ValueError, TypeError, KeyError):
            raise accounts.AccountConflict("INVALID_ACCOUNT_LIST_CONTEXT", 422) from None
        members = (
            _list_members(session, scope, include_archived, listing["upper"])
            if listing["upper"] is not None
            else []
        )
        if (
            len(members) != listing["members_count"]
            or replay.digest(members) != listing["members_hash"]
        ):
            raise accounts.AccountConflict("ACCOUNT_LIST_CONTEXT_CHANGED", 409)
    context_id = replay.digest(context)
    before = None
    if cursor is not None:
        position = _list_decode(cursor, "INVALID_ACCOUNT_LIST_CURSOR")
        try:
            if set(position) != {"context_id", "before"} or position["context_id"] != context_id:
                raise ValueError
            before = _list_position(position["before"])
            if position["before"] not in members:
                raise ValueError
        except (ValueError, TypeError, KeyError):
            raise accounts.AccountConflict("INVALID_ACCOUNT_LIST_CURSOR", 422) from None
    remaining = [member for member in members if before is None or _list_position(member) < before]
    page_members = remaining[:limit]
    page_ids = [member["id"] for member in page_members]
    rows = list(
        session.scalars(
            select(SimulationAccount)
            .where(SimulationAccount.id.in_(page_ids))
            .order_by(SimulationAccount.created_at.desc(), SimulationAccount.id.desc())
            .execution_options(populate_existing=True)
        )
    )
    if [row.id for row in rows] != page_ids:
        raise accounts.AccountConflict("ACCOUNT_LIST_CONTEXT_CHANGED", 409)
    items = []
    # Same stable order prevents two list reads from deadlocking while locking heads.
    summaries = {}
    for row in sorted(rows, key=lambda item: item.id):
        try:
            summaries[row.id] = (
                accounts.read_account(session, row.id, test_scope=scope == "fixture"),
                None,
            )
        except accounts.AccountConflict as error:
            summaries[row.id] = (None, error)
    for row in rows:
        summary, error = summaries[row.id]
        items.append(_list_item(session, row, summary, error))
    current_members = (
        _list_members(session, scope, include_archived, listing["upper"])
        if listing["upper"] is not None
        else []
    )
    if replay.digest(current_members) != listing["members_hash"] or (
        not include_archived and any(row.archived for row in rows)
    ):
        raise accounts.AccountConflict("ACCOUNT_LIST_CONTEXT_CHANGED", 409)
    has_more = len(remaining) > limit
    return {
        "data_mode": scope,
        "simulation_enabled": False,
        "items": items,
        "has_more": has_more,
        "context": context,
        "context_id": context_id,
        "next_cursor": _list_encode({"context_id": context_id, "before": page_members[-1]})
        if has_more
        else None,
        "membership": "fixed-current-balances",
    }


def _strategy_release(session: Session, row: SimulationAccount) -> dict:
    """Project only the immutable release already checked by account reconstruction."""
    release = session.get(StrategyRelease, row.release_id)
    try:
        if (
            release is None
            or not isinstance(release.id, str)
            or not release.id
            or release.id != row.release_id
            or release.id != row.binding["release_id"]
            or type(release.version) is not int
            or release.version < 1
            or not isinstance(release.config, dict)
            or release.config.get("algorithm_id") not in ("dual-ma", "price-momentum")
            or release.config != row.binding["config"]
            or release.config_hash != row.binding["config_hash"]
            or release.code_hash != row.binding["strategy_code_hash"]
            or any(
                not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{64}", value) is None
                for value in (release.config_hash, release.code_hash)
            )
        ):
            raise ValueError
        # Normalize both clocks before comparing; never label naive or future metadata UTC.
        if (
            not isinstance(release.published_at, datetime)
            or not isinstance(row.created_at, datetime)
            or release.published_at.utcoffset() is None
            or row.created_at.utcoffset() is None
        ):
            raise ValueError
        published_at = release.published_at.astimezone(UTC)
        if published_at > row.created_at.astimezone(UTC):
            raise ValueError
    except (KeyError, TypeError, ValueError, OverflowError):
        raise accounts.AccountConflict("FROZEN_RELEASE_MISMATCH") from None
    return {
        "id": release.id,
        "version": release.version,
        "algorithm_id": release.config["algorithm_id"],
        "published_at": replay.encode(published_at),
        "config_hash": release.config_hash,
        "code_hash": release.code_hash,
    }


def detail(session: Session, account_id: str, *, scope: str) -> dict:
    row = accounts._row(session, account_id)
    require_scope(session, scope, row)
    require_strategy(row)
    account, facts, _ = accounts._reconstruct(session, row)
    strategy_release = _strategy_release(session, row)
    checked_at = accounts._clock(facts[-1].processed_at if facts else row.created_at)
    summary = accounts._summary(row, account, facts[-1].processed_at if facts else row.created_at)
    jobs = {
        item.order_id: item
        for item in session.scalars(
            select(SimulationConfirmationRun).where(
                SimulationConfirmationRun.account_id == account_id
            )
        )
    }
    orders = []
    for order in summary["orders"]:
        job = jobs.get(order["id"])
        orders.append(
            {
                **order,
                "can_cancel": order["status"] == "accepted"
                and checked_at < datetime.fromisoformat(order["cutoff_at"]),
                "confirmation": None
                if job is None
                else {
                    "status": job.status,
                    "reason_code": job.reason_code,
                    "attempt": job.attempt,
                    "next_attempt_at": replay.encode(job.next_attempt_at),
                    "updated_at": replay.encode(job.updated_at),
                },
            }
        )
    return {
        **summary,
        **_list_item(session, row, summary),
        "strategy_release": strategy_release,
        "checked_at": replay.encode(checked_at),
        "decision_schedule": decision_jobs.summary(session, account_id),
        "orders": orders,
        "events": replay.encode(account.events),
        "rules": row.binding["rules"],
        "source_context": [
            _source_context(
                fact, expected_mode=row.data_mode, expected_instrument_id=row.instrument_id
            )
            for fact in facts
            if fact.operation == "submit"
        ],
    }


def resume_check(session: Session, account_id: str, *, scope: str) -> dict:
    row = accounts._row(session, account_id)
    require_scope(session, scope, row)
    require_strategy(row)
    account, facts, _ = accounts._reconstruct(session, row)
    now = accounts._clock(facts[-1].processed_at if facts else row.created_at)
    base = {
        "account_id": row.id,
        "instrument_id": row.instrument_id,
        "data_mode": row.data_mode,
        "revision": row.revision,
        "checked_at": replay.encode(now),
    }
    try:
        proof = resume_gate.evaluate(session, row, account, now)
        finished_at = accounts._clock(now)
        payload = {
            "proof": proof,
            "check_id": resume_contract.check_id(proof),
            "resume_after": replay.encode(finished_at),
        }
        try:
            resume_contract.validate(
                account,
                payload,
                finished_at,
                expected_mode=row.data_mode,
                expected_instrument_id=row.instrument_id,
            )
        except replay.ReplayError:
            raise resume_gate.ResumeRejected("RESUME_CHECK_EXPIRED") from None
    except resume_gate.ResumeRejected as error:
        return {
            **base,
            "status": "blocked",
            "resume_allowed": False,
            "valid_until": None,
            "check_id": None,
            "first_decision": None,
            "reasons": [
                {
                    "category": "resume",
                    "code": error.code,
                    "message": {
                        "RESUME_CHECK_EXPIRED": "检查已过期，请重新核验；账户仍保持原状态。",
                        "RESUME_EVIDENCE_MISSING": "此账户尚无获准的数据装载器，不能恢复自动决策。",
                        "RESUME_ACCOUNT_UNSETTLED": (
                            "有未确认订单或未解决问题，原有冻结资金继续保留。"
                        ),
                        "RESUME_ACCOUNT_STATE_INVALID": (
                            "仅未归档的待启用或暂停账户可启用；停止账户不可恢复。"
                        ),
                        "RESUME_CORPORATE_ACTION_UNACCOUNTED": (
                            "有公司行动尚未完成核算，暂不能恢复。"
                        ),
                        "RESUME_READINESS_BLOCKED": (
                            "行情、日历、公司行动或费用规则尚未通过完整核验。"
                        ),
                        "RESUME_RULES_CHANGED": "当前费用规则与账户冻结版本不同，不能直接替换。",
                        "RESUME_EXECUTION_COVERAGE_INCOMPLETE": (
                            "已核验的证据尚未覆盖原下一交易时段。"
                        ),
                    }.get(error.code, "恢复条件尚未满足，账户状态和原有资金保持不变。"),
                }
            ],
        }
    return {
        **base,
        "status": "ready",
        "resume_allowed": True,
        "reasons": [],
        "valid_until": replay.encode(
            min(
                datetime.fromisoformat(proof["valid_until"]),
                datetime.fromisoformat(proof["decision"]["closes_at"]),
            )
        ),
        "check_id": payload["check_id"],
        "first_decision": proof["decision"],
    }
