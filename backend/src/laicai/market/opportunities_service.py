"""Local immutable stock screens. All reads are read-only and never fetch a source."""

from contextlib import contextmanager
from copy import deepcopy

from laicai.market import opportunities_engine as engine
from laicai.market import opportunities_store as store
from laicai.market.intraday_contract import request_identity
from laicai.market.opportunities_contract import (
    STRATEGY,
    History,
    HistoryItem,
    InputSnapshot,
    Snapshot,
    UseReview,
    canonical,
    decode,
    digest,
    instant,
    now_utc,
)
from laicai.market.opportunities_projection import monitor_quotes, project

USE_STORED = object()


@contextmanager
def transaction(root, *, write=False):
    connection = store.connect(root, write=write)
    try:
        yield connection
        connection.commit()
    except BaseException:
        connection.rollback()
        raise
    finally:
        connection.close()


def _time(now):
    return instant(now_utc() if now is None else now)


def register_review(root, review, documents, *, operator_approved=False, now=None):
    """Record a maintainer's explicit review and ORIGINAL evidence bytes.

    This verifies hashes, not a legal grant. There is no built-in approved real
    stock-universe source. The CLI cannot infer rights from connectivity or a URL.
    """
    model = UseReview.model_validate(review)
    at = _time(now)
    if model.reviewed_at > at or model.decision == "approved" and operator_approved is not True:
        raise ValueError("Explicit operator review decision required")
    if set(documents) != {x.name for x in model.documents}:
        raise ValueError("Complete original review documents required")
    total = 0
    originals = {}
    for document in model.documents:
        raw = documents[document.name]
        if type(raw) is not bytes:
            raise ValueError("Original document bytes required")
        total += len(raw)
        sealed = store.encode_original(raw)
        if (
            sealed["bytes"] != document.bytes
            or sealed["sha256"] != document.sha256
            or total > 2 * 1024 * 1024
        ):
            raise ValueError("Review document hash/cap mismatch")
        originals[document.name] = sealed
    payload = model.model_dump(mode="json")
    review_id = digest(payload)
    with transaction(root, write=True) as conn:
        prior = conn.execute("SELECT * FROM reviews WHERE id=?", (review_id,)).fetchone()
        if prior is not None:
            _review(conn, review_id)
            return {"review_id": review_id, "status": "confirmed"}
        store.insert(
            conn,
            "reviews",
            {
                "id": review_id,
                "source_id": model.source_id,
                "payload": {
                    "contract": "opportunities-review-record/v1",
                    "registered_at": at.isoformat(),
                    "review": payload,
                    "documents": originals,
                },
            },
        )
    return {"review_id": review_id, "status": "confirmed"}


def _review(conn, review_id):
    row = conn.execute("SELECT * FROM reviews WHERE id=?", (review_id,)).fetchone()
    if row is None:
        raise ValueError("Reviewed original source use is missing")
    value = store.sealed(row)
    if (
        set(value) != {"contract", "registered_at", "review", "documents"}
        or value["contract"] != "opportunities-review-record/v1"
    ):
        raise ValueError("Review record invalid")
    model = UseReview.model_validate(value["review"])
    if digest(model.model_dump(mode="json")) != review_id or model.source_id != row["source_id"]:
        raise ValueError("Review identity differs")
    if set(value["documents"]) != {x.name for x in model.documents}:
        raise ValueError("Review documents incomplete")
    for document in model.documents:
        raw = store.original(value["documents"][document.name])
        import hashlib

        if len(raw) != document.bytes or hashlib.sha256(raw).hexdigest() != document.sha256:
            raise ValueError("Review original changed")
    return model


def _effective_review(conn, original):
    row = conn.execute(
        "SELECT id FROM reviews WHERE source_id=? ORDER BY rowid DESC LIMIT 1",
        (original.source_id,),
    ).fetchone()
    return _review(conn, row["id"]) if row is not None else original


def import_snapshot(root, original_bytes, *, request_id, now=None):
    request_identity(request_id)
    if type(original_bytes) is not bytes or len(original_bytes) > 2 * 1024 * 1024:
        raise ValueError("Bounded original input required")
    source = InputSnapshot.model_validate(decode(original_bytes))
    at = _time(now)
    request_hash = digest(
        {
            "original": store.encode_original(original_bytes)["sha256"],
            "review_id": source.review_id,
            "strategy_id": STRATEGY,
            "engine_hash": engine.CODE_HASH,
        }
    )
    with transaction(root, write=True) as conn:
        test = bool(conn.execute("SELECT test FROM meta WHERE id=1").fetchone()[0])
        if (source.data_mode == "test") != test:
            raise ValueError("TEST and real stores are separate")
        prior = conn.execute("SELECT * FROM analyses WHERE request_id=?", (request_id,)).fetchone()
        if prior is not None:
            if prior["request_hash"] != request_hash:
                raise ValueError("Original request key conflicts")
            value = _record(conn, prior)
            return {
                "status": "confirmed",
                "analysis_id": value["result"]["analysis"]["id"],
                "request_id": request_id,
            }
        latest = conn.execute("SELECT * FROM analyses ORDER BY seq DESC LIMIT 1").fetchone()
        if latest is not None and at < instant(_record(conn, latest)["created_at"]):
            raise ValueError("Analysis clock regressed")
        review = _review(conn, source.review_id)
        if _effective_review(conn, review) != review:
            raise ValueError("A newer source-use review must be explicitly selected")
        result = engine.calculate(
            source.model_dump(mode="json"), review.model_dump(mode="json"), created_at=at
        )
        payload = {
            "contract": "opportunities-record/v1",
            "request_id": request_id,
            "request_hash": request_hash,
            "created_at": at.isoformat(),
            "engine_hash": engine.CODE_HASH,
            "input_original": store.encode_original(original_bytes),
            "review_id": source.review_id,
            "result": result,
        }
        store.insert(
            conn,
            "analyses",
            {
                "id": result["analysis"]["id"],
                "request_id": request_id,
                "request_hash": request_hash,
                "payload": payload,
            },
        )
    return {
        "status": "confirmed",
        "analysis_id": result["analysis"]["id"],
        "request_id": request_id,
    }


def _record(conn, row):
    value = store.sealed(row)
    if (
        set(value)
        != {
            "contract",
            "request_id",
            "request_hash",
            "created_at",
            "engine_hash",
            "input_original",
            "review_id",
            "result",
        }
        or value["contract"] != "opportunities-record/v1"
    ):
        raise ValueError("Record fields invalid")
    if value["engine_hash"] != engine.CODE_HASH:
        raise ValueError("Original engine version is unavailable")
    source = InputSnapshot.model_validate(decode(store.original(value["input_original"])))
    review = _review(conn, value["review_id"])
    result = engine.calculate(
        source.model_dump(mode="json"),
        review.model_dump(mode="json"),
        created_at=instant(value["created_at"]),
    )
    expected = digest(
        {
            "original": value["input_original"]["sha256"],
            "review_id": source.review_id,
            "strategy_id": STRATEGY,
            "engine_hash": engine.CODE_HASH,
        }
    )
    if (
        result != value["result"]
        or result["analysis"]["id"] != row["id"]
        or value["request_id"] != row["request_id"]
        or expected != value["request_hash"]
        or expected != row["request_hash"]
    ):
        raise ValueError("Saved screen does not match original facts")
    return value


def _observations(conn, record, now):
    analysis, candidates = record["result"]["analysis"], record["result"]["candidates"]
    rows = conn.execute(
        "SELECT * FROM observations WHERE analysis_id=? ORDER BY seq LIMIT 4097", (analysis["id"],)
    ).fetchall()
    if len(rows) > 4096:
        raise ValueError("Observation capacity exceeded")
    invalidated, latest = set(), {}
    previous_at, previous_id = instant(analysis["created_at"]), None
    for row in rows:
        value = store.sealed(row)
        if (
            set(value)
            != {
                "contract",
                "analysis_id",
                "previous_id",
                "observed_at",
                "monitor_original",
                "quotes",
                "states",
            }
            or value["contract"] != "opportunities-observation/v1"
            or value["analysis_id"] != analysis["id"]
            or value["previous_id"] != previous_id
            or row["analysis_id"] != analysis["id"]
        ):
            raise ValueError("Observation fields invalid")
        observed = instant(value["observed_at"])
        if not previous_at <= observed <= now:
            raise ValueError("Observation clocks invalid")
        original = store.original(value["monitor_original"])
        monitor = None if original == b"null" else decode(original)
        quotes = monitor_quotes(monitor, [x["instrument_id"] for x in candidates], now=observed)
        states = project(candidates, analysis, quotes, now=observed, invalidated=invalidated)
        if (
            value["quotes"] != quotes
            or value["states"] != states
            or row["id"]
            != digest(
                {
                    "analysis_id": analysis["id"],
                    "previous_id": previous_id,
                    "quotes": quotes,
                    "states": states,
                }
            )
        ):
            raise ValueError("Observation does not bind its original quote")
        invalidated.update(x["instrument_id"] for x in states if x["state"] == "invalidated")
        latest, previous_at, previous_id = quotes, observed, row["id"]
    return invalidated, latest


def record_monitor(root, monitor_snapshot, *, original_bytes=None, now=None):
    at = _time(now)
    raw = canonical(monitor_snapshot).encode("utf-8") if original_bytes is None else original_bytes
    if len(raw) > 1024 * 1024 or decode(raw) != monitor_snapshot:
        raise ValueError("Original monitor bytes mismatch")
    with transaction(root, write=True) as conn:
        row = conn.execute("SELECT * FROM analyses ORDER BY seq DESC LIMIT 1").fetchone()
        if row is None:
            return {"status": "not_ready", "reason_code": "NO_ANALYSIS"}
        record = _record(conn, row)
        review = _effective_review(conn, _review(conn, record["review_id"]))
        if review.decision != "approved" or not review.local_analysis:
            return {
                "status": "not_ready",
                "reason_code": (
                    "SOURCE_USE_DENIED" if review.decision == "denied" else "SOURCE_USE_UNVERIFIED"
                ),
            }
        analysis, candidates = record["result"]["analysis"], record["result"]["candidates"]
        if at < instant(analysis["created_at"]):
            raise ValueError("Observation precedes original analysis")
        invalidated, _ = _observations(conn, record, at)
        quotes = monitor_quotes(monitor_snapshot, [x["instrument_id"] for x in candidates], now=at)
        states = project(candidates, analysis, quotes, now=at, invalidated=invalidated)
        previous = conn.execute(
            "SELECT * FROM observations WHERE analysis_id=? ORDER BY seq DESC LIMIT 1",
            (analysis["id"],),
        ).fetchone()
        previous_id = None if previous is None else previous["id"]
        if previous is not None:
            prior = store.sealed(previous)
            if prior["quotes"] == quotes and prior["states"] == states:
                return {"status": "confirmed", "observation_id": previous_id, "created": False}
        identity = digest(
            {
                "analysis_id": analysis["id"],
                "previous_id": previous_id,
                "quotes": quotes,
                "states": states,
            }
        )
        payload = {
            "contract": "opportunities-observation/v1",
            "analysis_id": analysis["id"],
            "previous_id": previous_id,
            "observed_at": at.isoformat(),
            "monitor_original": store.encode_original(raw),
            "quotes": quotes,
            "states": states,
        }
        store.insert(
            conn,
            "observations",
            {"id": identity, "analysis_id": analysis["id"], "payload": payload},
        )
    return {"status": "confirmed", "observation_id": identity, "created": True}


def empty(reason="UNCONFIGURED", *, now=None, status="not_ready"):
    return Snapshot(
        contract="opportunities/v1",
        checked_at=_time(now),
        status=status,
        reason_code=reason,
        analysis=None,
        candidates=(),
    ).model_dump(mode="json")


def read_snapshot(root, *, analysis_id=None, public=False, monitor_snapshot=USE_STORED, now=None):
    at = _time(now)
    if root is None:
        return empty(now=at)
    with transaction(root) as conn:
        row = (
            conn.execute("SELECT * FROM analyses WHERE id=?", (analysis_id,)).fetchone()
            if analysis_id is not None
            else conn.execute("SELECT * FROM analyses ORDER BY seq DESC LIMIT 1").fetchone()
        )
        if row is None:
            return empty("NO_ANALYSIS", now=at)
        record = _record(conn, row)
        analysis, candidates = (
            deepcopy(record["result"]["analysis"]),
            record["result"]["candidates"],
        )
        if instant(analysis["created_at"]) > at:
            raise ValueError("Stored future screen rejected")
        review = _effective_review(conn, _review(conn, record["review_id"]))
        if review.decision != "approved" or not review.local_analysis:
            return empty(
                "SOURCE_USE_DENIED" if review.decision == "denied" else "SOURCE_USE_UNVERIFIED",
                now=at,
                status="restricted",
            )
        if public and (
            bool(conn.execute("SELECT test FROM meta WHERE id=1").fetchone()[0])
            or not analysis["public_eligible"]
            or not review.public_display
        ):
            return empty(
                "TEST_DATA_NOT_PUBLIC"
                if bool(conn.execute("SELECT test FROM meta WHERE id=1").fetchone()[0])
                else "PUBLIC_USE_NOT_APPROVED",
                now=at,
                status="restricted",
            )
        invalidated, quotes = _observations(conn, record, at)
        if monitor_snapshot is not USE_STORED:
            quotes = monitor_quotes(
                monitor_snapshot, [x["instrument_id"] for x in candidates], now=at
            )
        projected = project(candidates, analysis, quotes, now=at, invalidated=invalidated)
        expired = at >= instant(analysis["valid_until"])
        return Snapshot(
            contract="opportunities/v1",
            checked_at=at,
            status="expired" if expired else "ready" if candidates else "no_candidates",
            reason_code="ANALYSIS_EXPIRED" if expired else record["result"]["reason_code"],
            analysis=analysis,
            candidates=projected,
        ).model_dump(mode="json")


def read_history(root, *, public=False, now=None):
    at = _time(now)
    if root is None:
        return History(
            contract="opportunities-history/v1", checked_at=at, items=(), has_more=False
        ).model_dump(mode="json")
    with transaction(root) as conn:
        rows = conn.execute("SELECT * FROM analyses ORDER BY seq DESC LIMIT 21").fetchall()
        items = []
        test = bool(conn.execute("SELECT test FROM meta WHERE id=1").fetchone()[0])
        for row in rows:
            record = _record(conn, row)
            analysis = record["result"]["analysis"]
            if instant(analysis["created_at"]) > at:
                raise ValueError("Stored future screen rejected")
            review = _effective_review(conn, _review(conn, record["review_id"]))
            if (
                review.decision != "approved"
                or not review.local_analysis
                or public
                and (test or not analysis["public_eligible"] or not review.public_display)
            ):
                continue
            items.append(
                HistoryItem(**analysis, candidate_count=len(record["result"]["candidates"]))
            )
        return History(
            contract="opportunities-history/v1",
            checked_at=at,
            items=tuple(items[:20]),
            has_more=len(rows) > 20,
        ).model_dump(mode="json")
