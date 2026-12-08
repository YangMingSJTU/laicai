"""Append-only valuation capture and read-only history, separate from account facts."""

import base64
import hashlib
import json
import re
import sys
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select

from laicai.execution import account_views, accounts, kernel, replay, valuation, valuation_sources
from laicai.execution.valuation_jobs import locked_job, update_job
from laicai.execution.valuation_models import SimulationValuationJob, SimulationValuationReport

_MODULES = (valuation, valuation_sources, sys.modules[__name__])


def _hashes():
    return {
        module.__name__: hashlib.sha256(
            Path(module.__file__).read_text(encoding="utf-8").encode()
        ).hexdigest()
        for module in _MODULES
    }


_LOADED_HASHES = _hashes()


def utc_now():
    return datetime.now(UTC)


def _clock(after):
    now = utc_now()
    if not isinstance(now, datetime) or now.utcoffset() is None or now < after:
        raise accounts.AccountConflict("VALUATION_CLOCK_REGRESSED")
    return now


def manifest():
    hashes = _hashes()
    if hashes != _LOADED_HASHES:
        raise accounts.AccountConflict("VALUATION_ARTIFACT_MISMATCH")
    return {
        "contract": "valuation-runtime/v2",
        "source_hashes": hashes,
        "account_runtime": accounts.environment_manifest(),
    }


def _identity(row, revision, state_hash, as_of, input_hash, manifest_hash):
    return {
        "account_id": row.id,
        "account_revision": revision,
        "state_hash": state_hash,
        "binding_hash": row.binding_hash,
        "as_of": replay.encode(as_of),
        "input_hash": input_hash,
        "manifest_hash": manifest_hash,
    }


def refresh(session, account_id, *, test_scope=False):
    """Caller owns transaction; accounts -> jobs is the sole write lock order."""
    row = accounts._row(session, account_id)
    accounts.account_gate(session, row, test_scope=test_scope)
    account_views.require_scope(session, row.data_mode, row)
    current, facts, _ = accounts._reconstruct(session, row)
    if current.desired_state == "created":
        return {
            "status": "not_started",
            "reason_code": "SIMULATION_NOT_ACTIVATED",
            "report_id": None,
        }
    known_at = _clock(facts[-1].processed_at if facts else row.created_at)
    job = locked_job(session, account_id, now=known_at)
    runtime = manifest()
    try:
        as_of, prices, actions, reasons, inputs = valuation_sources.load(session, row, now=known_at)
        initial = kernel.Account(
            row.id,
            row.currency,
            row.initial_cash,
            row.created_at,
            desired_state=row.binding["initial_state"],
        )
        account, revision, fact_id, fact_at = valuation.select_state(
            initial,
            [{"id": fact.id, **accounts.fact_dict(fact)} for fact in facts],
            as_of=as_of,
            known_at=known_at,
            expected_mode=row.data_mode,
            expected_instrument_id=row.instrument_id,
        )
        state_hash = replay.account_hash(account)
        payload = valuation.evaluate(
            account,
            instrument_id=row.instrument_id,
            revision=revision,
            state_hash=state_hash,
            binding_hash=row.binding_hash,
            last_fact_at=fact_at,
            as_of=as_of,
            known_at=known_at,
            prices=prices,
            actions=actions,
            extra_reasons=reasons,
        )
    except (valuation_sources.SourceRejected, valuation.ValuationRejected) as error:
        update_job(
            session,
            job,
            now=_clock(known_at),
            head_revision=row.revision,
            status="blocked",
            reason_code=error.code,
        )
        return {"status": "blocked", "reason_code": error.code, "report_id": None}
    input_hash, manifest_hash = replay.digest(inputs), replay.digest(runtime)
    identifier = replay.digest(
        _identity(row, revision, state_hash, as_of, input_hash, manifest_hash)
    )
    report = session.get(SimulationValuationReport, identifier)
    finished_at = _clock(known_at)
    created = report is None
    if report is None:
        payload = {
            **payload,
            "report_id": identifier,
            "data_mode": row.data_mode,
            "published_at": replay.encode(finished_at),
        }
        report = SimulationValuationReport(
            id=identifier,
            account_id=row.id,
            account_revision=revision,
            state_hash=state_hash,
            binding_hash=row.binding_hash,
            last_fact_id=fact_id,
            as_of=as_of,
            known_at=known_at,
            recorded_at=finished_at,
            account_payload=replay.account_payload(account),
            inputs=inputs,
            input_hash=input_hash,
            manifest=runtime,
            manifest_hash=manifest_hash,
            payload=payload,
            payload_hash=replay.digest(payload),
            status=payload["status"],
        )
        session.add(report)
        session.flush()
    else:
        verify_report(row, report, facts=facts)
    update_job(
        session,
        job,
        now=finished_at,
        head_revision=row.revision,
        status="ready" if report.status == "complete" else "incomplete",
        reason_code=report.payload["reasons"][0]["code"] if report.payload["reasons"] else None,
        input_hash=input_hash,
        report_id=identifier,
    )
    return {"status": report.status, "report_id": identifier, "created": created}


def verify_report(row, report, *, facts=None):
    """Verify stored bytes and anchor metadata; never rerun history with new code."""
    payload = report.payload
    try:
        if facts is not None and report.account_revision > 0:
            anchor = next(
                (fact for fact in facts if fact.sequence == report.account_revision), None
            )
            if anchor is None or (
                anchor.id != report.last_fact_id
                or anchor.result_hash != report.state_hash
                or anchor.processed_at > report.known_at
            ):
                raise ValueError("report anchor mismatch")
        if (
            report.account_id != row.id
            or report.binding_hash != row.binding_hash
            or not 0 <= report.account_revision <= row.revision
            or replay.digest(payload) != report.payload_hash
            or replay.digest(report.inputs) != report.input_hash
            or replay.digest(report.manifest) != report.manifest_hash
            or replay.digest(report.account_payload) != report.state_hash
            or any(
                report.account_payload.get(key) != value
                for key, value in {
                    "account_id": row.id,
                    "currency": row.currency,
                    "initial_cash": replay.encode(row.initial_cash),
                    "created_at": replay.encode(row.created_at),
                }.items()
            )
            or (
                report.account_revision == 0
                and (
                    report.last_fact_id is not None
                    or report.state_hash
                    != replay.account_hash(
                        kernel.Account(
                            row.id,
                            row.currency,
                            row.initial_cash,
                            row.created_at,
                            desired_state=row.binding["initial_state"],
                        )
                    )
                )
            )
            or report.id
            != replay.digest(
                _identity(
                    row,
                    report.account_revision,
                    report.state_hash,
                    report.as_of,
                    report.input_hash,
                    report.manifest_hash,
                )
            )
            or not report.as_of <= report.known_at <= report.recorded_at
            or any(
                payload.get(key) != value
                for key, value in {
                    "contract": "account-valuation/v1",
                    "report_id": report.id,
                    "account_id": row.id,
                    "instrument_id": row.instrument_id,
                    "currency": row.currency,
                    "data_mode": row.data_mode,
                    "account_revision": report.account_revision,
                    "account_state_hash": report.state_hash,
                    "binding_hash": report.binding_hash,
                    "as_of": replay.encode(report.as_of),
                    "known_at": replay.encode(report.known_at),
                    "published_at": replay.encode(report.recorded_at),
                    "status": report.status,
                }.items()
            )
        ):
            raise ValueError("report mismatch")
    except (ValueError, TypeError, KeyError, AttributeError):
        raise accounts.AccountConflict("VALUATION_REPORT_INVALID") from None
    return payload


def _cursor(account_id, scope, watermark, before):
    return (
        base64.urlsafe_b64encode(
            json.dumps(
                {
                    "v": 1,
                    "account": account_id,
                    "scope": scope,
                    "watermark": watermark,
                    "before": before,
                },
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        )
        .decode()
        .rstrip("=")
    )


def _decode_cursor(value, account_id, scope):
    try:
        if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,1024}", value):
            raise ValueError("bad cursor")
        result = json.loads(
            base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)
        )
        if (
            set(result) != {"v", "account", "scope", "watermark", "before"}
            or type(result["v"]) is not int
            or result["v"] != 1
            or result["account"] != account_id
            or result["scope"] != scope
            or any(
                type(result[key]) is not int or result[key] <= 0 for key in ("watermark", "before")
            )
            or result["before"] > result["watermark"]
        ):
            raise ValueError("bad cursor")
        return result["watermark"], result["before"]
    except (ValueError, TypeError, KeyError, UnicodeError):
        raise accounts.AccountConflict("INVALID_VALUATION_CURSOR", 422) from None


def history(session, account_id, *, scope, limit=20, cursor=None):
    row = accounts._row(session, account_id)
    account_views.require_scope(session, scope, row)
    _, facts, _ = accounts._reconstruct(session, row)
    query = select(SimulationValuationReport).where(SimulationValuationReport.account_id == row.id)
    if cursor is None:
        latest = session.scalar(query.order_by(SimulationValuationReport.sequence.desc()).limit(1))
        watermark = latest.sequence if latest else 0
        before = None
    else:
        watermark, before = _decode_cursor(cursor, row.id, scope)
        latest = session.scalar(query.where(SimulationValuationReport.sequence == watermark))
        previous = session.scalar(query.where(SimulationValuationReport.sequence == before))
        if latest is None or previous is None:
            raise accounts.AccountConflict("INVALID_VALUATION_CURSOR", 422)
    query = query.where(SimulationValuationReport.sequence <= watermark)
    if before is not None:
        query = query.where(SimulationValuationReport.sequence < before)
    reports = list(
        session.scalars(query.order_by(SimulationValuationReport.sequence.desc()).limit(limit + 1))
    )
    job = session.get(SimulationValuationJob, account_id)
    items = [verify_report(row, report, facts=facts) for report in reports[:limit]]
    has_more = len(reports) > limit
    return {
        "account_id": row.id,
        "instrument_id": row.instrument_id,
        "data_mode": row.data_mode,
        "currency": row.currency,
        "current_revision": row.revision,
        "latest_report_id": latest.id if latest else None,
        "items": items,
        "has_more": has_more,
        "next_cursor": _cursor(row.id, scope, watermark, reports[limit - 1].sequence)
        if has_more
        else None,
        "job": None
        if job is None
        else {
            "status": job.status,
            "reason_code": job.reason_code,
            "last_checked_at": replay.encode(job.last_checked_at),
            "next_check_at": replay.encode(job.next_check_at),
        },
    }
