"""Pure metadata from admitted domain exports and exact prepared response bytes.

Original readers own permissions, locks, financial reconstruction and cleanup.
These adapters never look up an object, replay finance, sample a clock or retry.
"""

import hashlib
from functools import wraps

from laicai.platform import host_journal_contract as c


def _closed(function):
    @wraps(function)
    def call(*args, **kwargs):
        try:
            return function(*args, **kwargs)
        except Exception as error:
            rejected = c.HostJournalRejected()
            try:
                if getattr(error, "cleanup_confirmed", True) is not True:
                    rejected.cleanup_confirmed = False
            except BaseException:
                rejected.cleanup_confirmed = False
            try:
                raise rejected from None
            finally:
                rejected.__context__ = None

    return call


def _input(payload, body, format, keys):
    c.require(type(payload) is dict and set(payload) == keys)
    c.require(type(body) is bytes and len(body) > 0)
    c.require(type(format) is str and format in {"json", "csv"})


def _prepared(object, body, format, exported):
    c.require(type(exported.content) is bytes and exported.content == body)
    details = c.ReportPreparedDetails(
        kind="report_prepared",
        format=format,
        bytes=len(body),
        sha256=hashlib.sha256(body).hexdigest(),
    )
    return {
        "object": object.model_dump(mode="json"),
        "after_version": None,
        "outcome": "prepared",
        "reason": "SOURCE_RESULT_OBSERVED",
        "source_refs": [],
        "details": details.model_dump(mode="json"),
    }


@_closed
def prediction_result(payload, *, body: bytes, format: str):
    from laicai.research.predictions.export import render
    from laicai.research.predictions.service import digest

    _input(payload, body, format, {"report_context", "as_of", "unit", "record"})
    c.require(type(payload["report_context"]) is str and 0 < len(payload["report_context"]) <= 2048)
    row = payload["record"]
    c.require(type(row) is dict)
    evaluation = row["evaluation"]
    c.require(evaluation is None or type(evaluation) is dict)
    object = c.PredictionExportObject(
        kind="prediction_export",
        id=row["id"],
        release_id=row["release_id"],
        config_hash=row["config_hash"],
        data_mode=row["data_mode"],
        prediction_kind=row["kind"],
        context_sha256=digest(payload["report_context"]),
        as_of=payload["as_of"],
        evaluation=None
        if evaluation is None
        else c.PredictionEvaluationRef(
            id=evaluation["id"],
            version=evaluation["version"],
        ),
    )
    return _prepared(object, body, format, render(payload, format))


@_closed
def account_result(payload, *, body: bytes, format: str):
    from laicai.execution import account_exports, replay

    _input(
        payload,
        body,
        format,
        {
            "ledger_id",
            "contract",
            "export_kind",
            "account",
            "balances",
            "orders",
            "events",
            "facts",
            "source_refs",
            "notes",
        },
    )
    c.require(payload["contract"] == account_exports.CONTRACT)
    c.require(payload["export_kind"] == "account-ledger-statement")
    row = payload["account"]
    c.require(type(row) is dict and set(row) == set(account_exports.ACCOUNT_FIELDS))
    c.require(row["role"] == "strategy")
    object = c.AccountLedgerObject(
        kind="account_ledger",
        id=payload["ledger_id"],
        account_id=row["id"],
        release_id=row["release_id"],
        revision=row["revision"],
        state_hash=row["state_hash"],
        binding_hash=row["binding_hash"],
        data_mode=row["data_mode"],
    )
    c.require(
        object.id
        == replay.digest({key: value for key, value in payload.items() if key != "ledger_id"})
    )
    return _prepared(object, body, format, account_exports.render(payload, format))


@_closed
def comparison_result(payload, *, body: bytes, format: str):
    from laicai.execution import comparison_exports

    _input(
        payload,
        body,
        format,
        {
            "contract",
            "pair_id",
            "currency",
            "data_mode",
            "start_at",
            "end_at",
            "status",
            "points",
            "summary",
            "reasons",
            "report_id",
            "known_at",
            "published_at",
        },
    )
    c.require(payload["contract"] == "account-comparison/v1")
    c.require(type(payload["points"]) is list and payload["points"])
    object = c.ComparisonReportObject(
        kind="comparison_report",
        id=payload["report_id"],
        pair_id=payload["pair_id"],
        data_mode=payload["data_mode"],
        start_at=payload["start_at"],
        end_at=payload["end_at"],
        known_at=payload["known_at"],
        published_at=payload["published_at"],
    )
    return _prepared(object, body, format, comparison_exports.render(payload, format))
