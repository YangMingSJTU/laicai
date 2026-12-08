"""Inert bounded normal-HTTP definition; Root supplies actual TCP and PG witnesses.

There is one valid login. The final logout revokes its only session: HTTP reads
23 records as20+3 first, then PG alone establishes the24-record browser baseline.
Authentication bodies are hashed in memory and deliberately never retained.
"""

import hashlib
import json
import re
import time
from collections import Counter
from datetime import UTC, datetime

from sensitive_access_normal_fixture import excluding_access

from laicai.platform.operation_audit_pages import Page as OperationPage
from laicai.platform.runtime_identity import RuntimeIdentity
from laicai.platform.sensitive_access_contract import Record, canonical
from laicai.platform.sensitive_access_pages import Page

ORIGIN = "http://127.0.0.1:28063"
HEAD = "0050_sensitive_access"
PATH = "/api/v1/system/access-audit"
ID_HEADER = "x-laicai-access-audit-id"
STATUS_HEADER = "x-laicai-access-audit-status"
SAFE_HEADERS = frozenset(
    {
        "content-type",
        "content-length",
        "cache-control",
        "x-content-type-options",
        ID_HEADER,
        STATUS_HEADER,
    }
)


class Unconfirmed(ValueError):
    def __init__(self):
        self.code = "SENSITIVE_ACCESS_NORMAL_HTTP_UNCONFIRMED"
        super().__init__(self.code)


def require(value):
    if not value:
        raise Unconfirmed()


def stamp():
    return datetime.now(UTC)


def decode(raw):
    def unique(pairs):
        value = {}
        for key, item in pairs:
            require(key not in value)
            value[key] = item
        return value

    def invalid(_value):
        raise Unconfirmed()

    try:
        require(type(raw) is bytes and 0 < len(raw) <= 1024 * 1024)
        return json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=unique,
            parse_float=invalid,
            parse_constant=invalid,
        )
    except Exception:
        raise Unconfirmed() from None


def original_records(callback):
    values = callback()
    require(type(values) in (list, tuple))
    result = [Record.model_validate(value) for value in values]
    require(len({item.id for item in result}) == len(result))
    require(all(result[i - 1].ordinal > item.ordinal for i, item in enumerate(result) if i))
    return result


def same(left, right):
    return canonical(left) == canonical(right)


def session_state(value, expected):
    require(
        type(value) is dict
        and set(value) == {"contract", "mode", "state", "csrf_token", "expires_in_seconds"}
    )
    require(value["contract"] == "single-user-session/v1" and value["mode"] == "password")
    require(value["state"] == expected)
    if expected == "authenticated":
        require(
            type(value["csrf_token"]) is str and re.fullmatch("[0-9a-f]{64}", value["csrf_token"])
        )
        require(
            type(value["expires_in_seconds"]) is int and 0 < value["expires_in_seconds"] <= 28800
        )
    else:
        require(value["csrf_token"] is value["expires_in_seconds"] is None)


def error_code(value, expected):
    require(type(value) is dict and set(value) == {"detail"})
    detail = value["detail"]
    require(type(detail) is dict and set(detail) == {"code", "message"})
    require(detail["code"] == expected and type(detail["message"]) is str)


def post_catalog(before, after):
    """Keep all protected data and all15 states except this one new identity allocation."""
    require(type(before) is type(after) is dict)
    require(set(before) == set(after) == {"logical", "protection_and_sequences", "sequence_states"})
    require(before["protection_and_sequences"] == after["protection_and_sequences"])
    first, last = before["logical"], after["logical"]
    require(set(first) == set(last) and len(first) == 75)
    require("platform_sensitive_access_events" in first and "schema" in first)
    for name in set(first) - {"schema", "platform_sensitive_access_events"}:
        require(first[name] == last[name])
    require(
        last["platform_sensitive_access_events"]["count"]
        == first["platform_sensitive_access_events"]["count"] + 1
    )
    require(
        set(first["schema"]) == set(last["schema"]) == {"sha256", "trigger_count", "components"}
    )
    require(first["schema"]["trigger_count"] == last["schema"]["trigger_count"] == 123)
    require(
        set(first["schema"]["components"])
        == set(last["schema"]["components"])
        == {"columns", "triggers", "sequences", "constraints", "indexes", "functions"}
    )
    for name in set(first["schema"]["components"]) - {"sequences"}:
        require(first["schema"]["components"][name] == last["schema"]["components"][name])
    selected = []
    for value in (before, after):
        definitions = value["protection_and_sequences"]["sequences"]
        states = value["sequence_states"]
        require(definitions["count"] == 15 and type(definitions["items"]) is list)
        names = [item["name"] for item in definitions["items"]]
        require(len(names) == len(set(names)) == 15 and type(states) is list and len(states) == 15)
        require(
            all(
                type(item) is list
                and len(item) == 3
                and type(item[0]) is str
                and type(item[1]) is int
                and 1 <= item[1] <= 2**63 - 1
                and type(item[2]) is bool
                for item in states
            )
        )
        require(
            len({item[0] for item in states}) == 15 and {item[0] for item in states} == set(names)
        )
        owned = [
            item for item in states if item[0] == "platform_sensitive_access_events_ordinal_seq"
        ]
        require(len(owned) == 1)
        selected.append(owned[0])

    # JSON preserves bool/int distinctions and exact PG bigint integers. No
    # SQL-row original is parsed or reformatted by this catalog comparison.
    def encoded(value):
        return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)

    require(encoded(excluding_access(before)) == encoded(excluding_access(after)))
    prior, current = selected
    require(current[2] is True and current[1] == prior[1] + (1 if prior[2] else 0))
    return current[1]


class Driver:
    def __init__(self, client, *, capture, deadline, clock=time.monotonic):
        require(str(client.base_url).rstrip("/") == ORIGIN and 0 < deadline - clock() <= 90)
        self.client, self.capture, self.deadline, self.clock = client, capture, deadline, clock
        self.csrf, self.counter = None, 0

    def request(self, label, method, path, *, body=None, expected=200, csrf=None):
        remaining = self.deadline - self.clock()
        require(remaining > 0)
        headers = {"Accept": "application/json"}
        if method != "GET":
            headers.update({"Origin": ORIGIN, "X-Laicai-Request": "same-origin"})
            token = self.csrf if csrf is None else csrf
            if token is not None:
                headers["X-Laicai-CSRF"] = token
        started = stamp()
        try:
            response = self.client.request(
                method,
                path,
                json=body,
                headers=headers,
                follow_redirects=False,
                timeout=min(5, remaining),
            )
            raw = response.content
        except Exception:
            raise Unconfirmed() from None
        finished = stamp()
        require(type(raw) is bytes and len(raw) <= 1024 * 1024)
        secret = path.startswith("/api/v1/auth/") or response.status_code == 401
        metadata = {
            "method": method,
            "path": path,
            "status": response.status_code,
            "headers": {
                name.lower(): value
                for name, value in response.headers.items()
                if name.lower() in SAFE_HEADERS
            },
            "body_bytes": len(raw),
            "body_sha256": hashlib.sha256(raw).hexdigest(),
            "body_retained": not secret,
            "body_policy": "secret_body_not_retained" if secret else "original_response_bytes",
            "started_at": started.isoformat(timespec="microseconds"),
            "finished_at": finished.isoformat(timespec="microseconds"),
        }
        self.capture(label, metadata, None if secret else raw)
        self.counter += 1
        require(response.status_code == expected and not response.is_redirect)
        require(
            response.headers.get("content-type", "").split(";")[0].lower() == "application/json"
        )
        require(response.headers.get("cache-control") == "no-store")
        require(response.headers.get("x-content-type-options") == "nosniff")
        return decode(raw), metadata


def _exercise(
    client,
    *,
    password,
    startup_identity,
    capture,
    snapshot,
    originals,
    deadline,
    clock=time.monotonic,
):
    """24 actual access decisions; normal GET reads23 before the sole logout.

    All PG callbacks must be actual complete read-only witnesses supplied by Root.
    Closed unit clients used in pure tests are not normal TCP acceptance evidence.
    """
    require(type(password) is str and 14 <= len(password.encode("utf-8")) <= 256)
    identity = RuntimeIdentity.model_validate(startup_identity)
    require(identity.schema_revision == HEAD)
    driver = Driver(client, capture=capture, deadline=deadline, clock=clock)
    initial = snapshot()
    protection = initial["protection_and_sequences"]
    require(
        (
            protection["schema_revision"],
            protection["table_count"],
            protection["triggers"]["count"],
            protection["sequences"]["count"],
        )
        == (HEAD, 74, 123, 15)
    )
    require(
        original_records(originals) == []
        and initial["logical"]["platform_sensitive_access_events"]["count"] == 0
    )
    observations, seen = [], set()

    def get(label, path, expected=200):
        before, prior = snapshot(), original_records(originals)
        value, metadata = driver.request(label, "GET", path, expected=expected)
        require(ID_HEADER not in metadata["headers"] and STATUS_HEADER not in metadata["headers"])
        require(snapshot() == before and same(original_records(originals), prior))
        return value

    def post(label, action, body, *, expected, outcome, reason, csrf=None):
        before, prior = snapshot(), original_records(originals)
        value, metadata = driver.request(
            label, "POST", "/api/v1/auth/" + action, body=body, expected=expected, csrf=csrf
        )
        headers = metadata["headers"]
        occurrence = headers.get(ID_HEADER)
        require(
            headers.get(STATUS_HEADER) == "recorded"
            and type(occurrence) is str
            and re.fullmatch("[0-9a-f]{32}", occurrence)
            and occurrence not in seen
        )
        seen.add(occurrence)
        current = original_records(originals)
        require(len(current) == len(prior) + 1 and same(current[1:], prior))
        record, event = current[0], current[0].event
        require(event.occurrence_id == occurrence and event.action == "access." + action)
        require(event.outcome == outcome and event.reason == reason)
        require(event.object.id == identity.api_instance_id)
        require(
            event.context.schema_revision == identity.schema_revision
            and event.context.source_fingerprint == identity.source_fingerprint
            and event.context.access_policy_fingerprint == identity.access_policy_fingerprint
        )
        require(
            datetime.fromisoformat(metadata["started_at"])
            <= event.occurred_at
            <= datetime.fromisoformat(metadata["finished_at"])
        )
        require(record.ordinal == post_catalog(before, snapshot()))
        observations.append(
            {
                "label": label,
                "status": expected,
                "id": record.id,
                "occurrence_id": occurrence,
                "action": event.action,
                "outcome": outcome,
                "reason": reason,
                "request_started_at": metadata["started_at"],
                "response_finished_at": metadata["finished_at"],
            }
        )
        return value

    session_state(get("session-anonymous", "/api/v1/auth/session"), "anonymous")
    error_code(get("audit-anonymous", PATH, 401), "ACCESS_AUTHENTICATION_REQUIRED")
    malformed = [
        {},
        {"password": None},
        {"password": False},
        {"password": True},
        {"password": 0},
        {"password": 1},
        {"password": []},
        {"password": {}},
        {"other": "closed"},
        {"password": None, "extra": True},
        {"password": [], "extra": False},
    ]
    for index, body in enumerate(malformed):
        result = post(
            "malformed-login-" + str(index),
            "login",
            body,
            expected=400,
            outcome="rejected",
            reason="ACCESS_REQUEST_REJECTED",
        )
        error_code(result, "ACCESS_REQUEST_REJECTED")
    for index in range(10):
        result = post(
            "anonymous-logout-" + str(index),
            "logout",
            {},
            expected=401,
            outcome="rejected",
            reason="ACCESS_AUTHENTICATION_REQUIRED",
        )
        error_code(result, "ACCESS_AUTHENTICATION_REQUIRED")
    authenticated = post(
        "login",
        "login",
        {"password": password},
        expected=200,
        outcome="session_created",
        reason="ACCESS_SESSION_CREATED",
    )
    session_state(authenticated, "authenticated")
    driver.csrf = authenticated["csrf_token"]
    session_state(get("session-authenticated", "/api/v1/auth/session"), "authenticated")
    incorrect = "0" * 64 if driver.csrf != "0" * 64 else "f" * 64
    result = post(
        "csrf-rejected-logout",
        "logout",
        {},
        expected=403,
        outcome="rejected",
        reason="ACCESS_CSRF_REJECTED",
        csrf=incorrect,
    )
    error_code(result, "ACCESS_CSRF_REJECTED")
    session_state(get("session-after-csrf", "/api/v1/auth/session"), "authenticated")

    path = PATH + "?action=all&limit=20"
    first = Page.model_validate(get("audit-first20", path))
    require(len(first.items) == 20 and first.has_more and first.member_count == 23)
    second = Page.model_validate(get("audit-final3", path + "&cursor=" + first.next_cursor))
    require(len(second.items) == 3 and not second.has_more)
    require(
        first.watermark == second.watermark
        and first.member_hash == second.member_hash
        and first.snapshot_at == second.snapshot_at
    )
    prefix = original_records(originals)
    require(same(first.items + second.items, prefix))
    for action, expected in (("login", 12), ("logout", 11)):
        page = Page.model_validate(
            get("audit-kind-" + action, PATH + "?action=" + action + "&limit=20")
        )
        require(len(page.items) == expected and page.member_count == 23 and not page.has_more)
        require(page.member_hash == first.member_hash)
        require(
            same(page.items, [item for item in prefix if item.event.action == "access." + action])
        )
    fresh = Page.model_validate(get("audit-fresh20", path))
    require(same(fresh.items, first.items) and fresh.member_hash == first.member_hash)
    business = OperationPage.model_validate(
        get("operation-audit", "/api/v1/system/operation-audit?scope=fixture&kind=all&limit=20")
    )
    require(business.items == [] and business.member_count == 0)

    result = post(
        "logout",
        "logout",
        {},
        expected=200,
        outcome="logout_processed",
        reason="ACCESS_LOGOUT_PROCESSED",
    )
    driver.csrf = None
    session_state(result, "anonymous")
    session_state(get("session-after-logout", "/api/v1/auth/session"), "anonymous")
    error_code(get("audit-withdrawn", PATH, 401), "ACCESS_AUTHENTICATION_REQUIRED")
    final = original_records(originals)
    require(len(final) == 24 and len(observations) == 24)
    require(
        Counter(item.event.action for item in final) == {"access.login": 12, "access.logout": 12}
    )
    require(
        Counter(item.event.actor.kind for item in final)
        == {"authenticated_single_user": 2, "unauthenticated_request": 22}
    )
    return {
        "contract": "sensitive-access-normal-http/v1",
        "status": "http_and_pg_verified",
        "record_count": 24,
        "baseline_record_count": 24,
        "http_read_record_count": 23,
        "page_sizes": [20, 3],
        "filter_sizes_before_logout": {"login": 12, "logout": 11},
        "valid_password_login_requests": 1,
        "malformed_login_requests": 11,
        "anonymous_logout_requests": 10,
        "csrf_rejections": 1,
        "logout_requests": 1,
        "all_GETs_full_catalog_and_originals_unchanged": True,
        "post_catalog_scope": (
            "access_table_and_its_one_identity_allocation_only;all_15_sequence_states_bound"
        ),
        "authentication_response_body_policy": "hash_only_never_retained",
        "after_logout_API_history": "401_withdrawn;24_record_prefix_verified_in_PG_only",
        "request_count": driver.counter,
        "post_observations": observations,
        "expected_records": [item.model_dump(mode="json") for item in final],
        "baseline_catalog": snapshot(),
        "lifecycle_checked_by_root": False,
        "worker_started": False,
        "finance_provider_added": False,
    }


def exercise(
    client,
    *,
    password,
    startup_identity,
    capture,
    snapshot,
    originals,
    deadline,
    clock=time.monotonic,
):
    try:
        return _exercise(
            client,
            password=password,
            startup_identity=startup_identity,
            capture=capture,
            snapshot=snapshot,
            originals=originals,
            deadline=deadline,
            clock=clock,
        )
    except Unconfirmed:
        raise
    except Exception:
        raise Unconfirmed() from None
