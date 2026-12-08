"""Explicit in-memory page inputs; never infer real control from a sealed task.

The decision fixture intentionally supplies a verified running control and full
registered windows. It is not evidence that the actual database has that state.
"""

from collections import defaultdict
from datetime import timedelta

from laicai.platform import alert_attention, alert_pages
from laicai.platform.alert_schemas import AttentionWindow
from laicai.platform.incident_contract import digest

DATABASE = "d" * 64


def decision_contexts(items):
    grouped = defaultdict(list)
    for item in items:
        if item.kind == "decision_window":
            grouped[item.object_id].append(item)
    result = {}
    for owner, rows in grouped.items():
        windows = tuple(
            alert_attention.VerifiedDecisionWindow(
                reference=AttentionWindow(
                    window_id=item.decision_window.window_id,
                    resume_fact_id=item.decision_window.resume_fact_id,
                    created_at=item.decision_window.decision_close - timedelta(days=1),
                    decision_close=item.decision_window.decision_close,
                    window_start=item.decision_window.window_start,
                    window_end=item.decision_window.window_end,
                    status=item.source_status,
                    next_check_at=item.decision_window.next_check_at,
                ),
                successor_missing=item.decision_window.successor_missing,
            )
            for item in sorted(
                rows,
                key=lambda item: (
                    item.decision_window.decision_close,
                    item.decision_window.window_id,
                ),
            )
        )
        control_at = min(value.reference.created_at for value in windows) - timedelta(days=1)
        observed = tuple(
            sorted(
                {
                    control_at,
                    *(value.reference.created_at for value in windows),
                    *(
                        item.decision_window.last_checked_at
                        for item in rows
                        if item.decision_window.last_checked_at is not None
                    ),
                }
            )
        )
        result[owner] = alert_attention.VerifiedDecisionContext(
            account_id=owner,
            release_id=rows[0].decision_window.release_id,
            instrument_id=rows[0].instrument_id,
            account_revision=3,
            head_fact_id="a" * 64,
            head_state_hash="b" * 64,
            control_fact_id="c" * 64,
            control_processed_at=control_at,
            desired_state="running",
            archived=False,
            current_resume_fact_id=windows[-1].reference.resume_fact_id,
            windows=windows,
            context_fingerprint=digest(
                {
                    "controlled_fixture": owner,
                    "windows": [value.reference.model_dump(mode="json") for value in windows],
                }
            ),
            observed_at=observed,
        )
    return result


def attention_page(rows, *, scope, status, limit, now, cursor=None, contexts=None):
    context = alert_pages.decode_cursor(
        cursor, scope=scope, status=status, limit=limit, now=now, database=DATABASE
    )
    items = alert_pages.validate_batch(rows, scope=scope, now=now)
    attention = alert_attention.build_attention(
        items,
        scope=scope,
        checked_at=now,
        contexts=decision_contexts(items) if contexts is None else contexts,
    )
    return alert_pages.build_page(
        items,
        scope=scope,
        status=status,
        limit=limit,
        now=now,
        cursor=context,
        attention=attention,
        database=DATABASE,
    )
