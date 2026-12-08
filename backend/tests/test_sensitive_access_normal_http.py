"""Closed fake transport/source callbacks only; this is never normal TCP evidence."""

import json
import time
from copy import deepcopy
from datetime import UTC, datetime
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
import sensitive_access_normal_http as http
from test_operation_audit_pages import Session as BusinessSession
from test_sensitive_access_normal_fixture import catalog as actual_fixture_catalog
from test_sensitive_access_pages import DATABASE, Session, row

from laicai.platform import operation_audit_pages, sensitive_access_pages
from laicai.platform.runtime_identity import RuntimeIdentity
from laicai.platform.sensitive_access_contract import Event, Record, record_id

PASSWORD, CSRF = "closed_private_password_value", "c" * 64
IDENTITY = RuntimeIdentity(
    schema_revision=http.HEAD,
    source_fingerprint="a" * 64,
    access_policy_fingerprint="b" * 64,
    database_target_fingerprint="d" * 64,
    api_instance_id="00000000-0000-0000-0000-000000000001",
    started_at=datetime.now(UTC),
)


class ClosedClient:
    base_url = http.ORIGIN

    def __init__(self, mutation=None):
        self.records, self.requests = [], []
        self.authenticated = False
        self.valid_logins = 0
        self.mutation = mutation
        self.other_writes = self.gets = 0

    def append(self, action, outcome, reason):
        count = len(self.records) + 1
        context = {
            "schema_revision": http.HEAD,
            "source_fingerprint": "a" * 64,
            "access_policy_fingerprint": "b" * 64,
        }
        if self.mutation == "wrong_startup_context":
            context["source_fingerprint"] = "f" * 64
        event = Event(
            contract="sensitive-access-event/v1",
            occurrence_id=f"{count:032x}",
            source_kind="server_access_decision",
            action="access." + action,
            actor={
                "kind": "authenticated_single_user"
                if outcome in {"session_created", "logout_processed"}
                else "unauthenticated_request",
                "channel": "http",
            },
            object={"kind": "api_instance", "id": IDENTITY.api_instance_id},
            before_version=None,
            after_version=None,
            outcome=outcome,
            reason=reason,
            occurred_at=datetime.now(UTC),
            context=context,
        )
        registered = datetime.now(UTC)
        self.records.insert(
            0,
            Record(
                contract="sensitive-access-record/v1",
                ordinal=count,
                event=event,
                recorded_at=registered,
                id=record_id(count, event, registered),
            ),
        )
        if self.mutation == "other_table_write":
            self.other_writes += 1
        return event

    def snapshot(self):
        logical = {
            f"closed_table_{i}": {
                "count": self.other_writes if i == 0 else 0,
                "sha256": f"{self.other_writes if i == 0 else 0:064x}",
            }
            for i in range(73)
        }
        logical["platform_sensitive_access_events"] = {
            "count": len(self.records),
            "sha256": f"{len(self.records):064x}",
        }
        components = {
            name: "0" * 64
            for name in ["columns", "triggers", "constraints", "indexes", "functions"]
        }
        components["sequences"] = f"{len(self.records):064x}"
        logical["schema"] = {
            "sha256": f"{len(self.records):064x}",
            "trigger_count": 123,
            "components": components,
        }
        result = {
            "logical": logical,
            "protection_and_sequences": {
                "schema_revision": http.HEAD,
                "table_count": 74,
                "triggers": {"count": 123},
                "sequences": {"count": 15},
            },
        }
        definitions = actual_fixture_catalog()["protection_and_sequences"]["sequences"]
        result["protection_and_sequences"]["sequences"] = definitions
        result["sequence_states"] = [
            [item["name"], len(self.records) if self.records else 1, bool(self.records)]
            if item["name"] == "platform_sensitive_access_events_ordinal_seq"
            else [item["name"], 1, False]
            for item in definitions["items"]
        ]
        return result

    def originals(self):
        return deepcopy(self.records)

    def request(self, method, path, **kwargs):
        self.requests.append((method, path, kwargs))
        headers = kwargs["headers"]
        assert kwargs["follow_redirects"] is False and 0 < kwargs["timeout"] <= 5
        parts = urlsplit(path)
        status = 200
        response_headers = {
            "content-type": "application/json",
            "cache-control": "no-store",
            "x-content-type-options": "nosniff",
            "set-cookie": "not retained",
        }
        if method == "POST":
            assert headers["Origin"] == http.ORIGIN and headers["X-Laicai-Request"] == "same-origin"
            action = parts.path.rsplit("/", 1)[-1]
            body = kwargs["json"]
            if action == "login":
                if set(body) != {"password"} or type(body["password"]) is not str:
                    status, outcome, reason = 400, "rejected", "ACCESS_REQUEST_REJECTED"
                else:
                    assert body["password"] == PASSWORD
                    self.valid_logins += 1
                    self.authenticated = True
                    outcome, reason = "session_created", "ACCESS_SESSION_CREATED"
            elif not self.authenticated:
                status, outcome, reason = 401, "rejected", "ACCESS_AUTHENTICATION_REQUIRED"
            elif headers.get("X-Laicai-CSRF") != CSRF:
                status, outcome, reason = 403, "rejected", "ACCESS_CSRF_REJECTED"
            else:
                self.authenticated = False
                outcome, reason = "logout_processed", "ACCESS_LOGOUT_PROCESSED"
            event = self.append(action, outcome, reason)
            response_headers[http.ID_HEADER] = event.occurrence_id
            response_headers[http.STATUS_HEADER] = (
                "unconfirmed" if self.mutation == "header_unknown" else "recorded"
            )
            payload = (
                self.session()
                if status == 200
                else {"detail": {"code": reason, "message": "closed error"}}
            )
        else:
            self.gets += 1
            if self.mutation == "GET_write":
                self.append("login", "rejected", "ACCESS_REQUEST_REJECTED")
            if parts.path == "/api/v1/auth/session":
                payload = self.session()
            elif not self.authenticated:
                status = 401
                payload = {
                    "detail": {"code": "ACCESS_AUTHENTICATION_REQUIRED", "message": "closed error"}
                }
            elif parts.path == http.PATH:
                query = parse_qs(parts.query)
                value = sensitive_access_pages.read_page(
                    Session([row(r) for r in self.records]),
                    action=query.get("action", ["all"])[0],
                    limit=20,
                    cursor=query.get("cursor", [None])[0],
                    now=datetime.now(UTC),
                    database=DATABASE,
                )
                value["checked_at"] = datetime.now(UTC)
                payload = sensitive_access_pages.Page.model_validate(value).model_dump(mode="json")
                if self.mutation == "page_extra":
                    payload["private"] = "not admitted"
            else:
                assert parts.path == "/api/v1/system/operation-audit"
                value = operation_audit_pages.read_page(
                    BusinessSession([]),
                    scope="fixture",
                    kind="all",
                    limit=20,
                    cursor=None,
                    now=datetime.now(UTC),
                    database=DATABASE,
                )
                value["checked_at"] = datetime.now(UTC)
                payload = operation_audit_pages.Page.model_validate(value).model_dump(mode="json")
        raw = json.dumps(payload, separators=(",", ":")).encode()
        response_headers["content-length"] = str(len(raw))
        return SimpleNamespace(
            status_code=status, headers=response_headers, content=raw, is_redirect=False
        )

    def session(self):
        return {
            "contract": "single-user-session/v1",
            "mode": "password",
            "state": "authenticated" if self.authenticated else "anonymous",
            "csrf_token": CSRF if self.authenticated else None,
            "expires_in_seconds": 28800 if self.authenticated else None,
        }


def run(client=None, **changes):
    client = client or ClosedClient()
    captured = []
    result = http.exercise(
        client,
        password=PASSWORD,
        startup_identity=IDENTITY,
        capture=lambda *parts: captured.append(parts),
        snapshot=client.snapshot,
        originals=client.originals,
        deadline=time.monotonic() + 89,
        **changes,
    )
    return client, captured, result


def test_closed_fixture_preserves_exact_one_login_and_23_API_then_24_PG_boundaries():
    client, captured, result = run()
    assert client.valid_logins == 1
    assert len(result["expected_records"]) == 24 and result["page_sizes"] == [20, 3]
    assert result["http_read_record_count"] == 23 and result["baseline_record_count"] == 24
    assert result["filter_sizes_before_logout"] == {"login": 12, "logout": 11}
    assert len(result["post_observations"]) == 24
    assert result["after_logout_API_history"].startswith("401_withdrawn")
    assert result["lifecycle_checked_by_root"] is False
    assert result["request_count"] == len(captured) == len(client.requests)


def test_authentication_originals_are_hash_only_and_request_secrets_never_captured():
    _, captured, result = run()
    for _, metadata, body in captured:
        assert set(metadata["headers"]) <= http.SAFE_HEADERS
        assert "set-cookie" not in metadata["headers"]
        if metadata["path"].startswith("/api/v1/auth/") or metadata["status"] == 401:
            assert body is None and metadata["body_retained"] is False
            assert metadata["body_policy"] == "secret_body_not_retained"
        else:
            assert body is not None
        assert PASSWORD not in str(metadata) and CSRF not in str(metadata)
    assert PASSWORD not in json.dumps(result) and CSRF not in json.dumps(result)


@pytest.mark.parametrize(
    "mutation",
    ["header_unknown", "wrong_startup_context", "other_table_write", "GET_write", "page_extra"],
)
def test_concrete_header_source_catalog_and_page_failures_reject_without_retry(mutation):
    client = ClosedClient(mutation)
    with pytest.raises(http.Unconfirmed) as caught:
        run(client)
    assert str(caught.value) == "SENSITIVE_ACCESS_NORMAL_HTTP_UNCONFIRMED"
    assert client.valid_logins <= 1


@pytest.mark.parametrize("remaining", [0, -1, 91])
def test_original_ninety_second_budget_cannot_be_extended(remaining):
    with pytest.raises(http.Unconfirmed):
        http.Driver(
            ClosedClient(), capture=lambda *_: None, deadline=10 + remaining, clock=lambda: 10
        )


def test_wrong_listener_identity_is_rejected_before_any_request():
    client = ClosedClient()
    client.base_url = "http://127.0.0.1:28062"
    with pytest.raises(http.Unconfirmed):
        run(client)
    assert client.requests == []


def test_duplicate_or_float_response_fields_are_never_admitted():
    for raw in [b'{"x":1,"x":2}', b'{"x":1.1}', b'{"x":NaN}', b""]:
        with pytest.raises(http.Unconfirmed):
            http.decode(raw)


def test_actual_three_key_fixture_accepts_exact_one_access_sequence_allocation():
    before = actual_fixture_catalog()
    after = deepcopy(before)
    after["logical"]["platform_sensitive_access_events"] = {"count": 23, "sha256": "a" * 64}
    after["logical"]["schema"]["sha256"] = "b" * 64
    after["logical"]["schema"]["components"]["sequences"] = "c" * 64
    selected = next(
        item
        for item in after["sequence_states"]
        if item[0] == "platform_sensitive_access_events_ordinal_seq"
    )
    selected[1:] = [23, True]
    assert http.post_catalog(before, after) == 23


@pytest.mark.parametrize(
    "mutation",
    ["other_sequence", "missing", "duplicate", "bool_value", "two_allocations", "not_called"],
)
def test_exact_fifteen_sequence_members_and_states_cannot_be_relaxed(mutation):
    before = actual_fixture_catalog()
    after = deepcopy(before)
    after["logical"]["platform_sensitive_access_events"]["count"] += 1
    after["sequence_states"][0][1:] = [23, True]
    if mutation == "other_sequence":
        after["sequence_states"][1][1] += 1
    elif mutation == "missing":
        del after["sequence_states"][-1]
    elif mutation == "duplicate":
        after["sequence_states"][-1] = deepcopy(after["sequence_states"][0])
    elif mutation == "bool_value":
        before["sequence_states"][1][1] = after["sequence_states"][1][1] = True
    elif mutation == "two_allocations":
        after["sequence_states"][0][1] = 24
    else:
        after["sequence_states"][0][2] = False
    with pytest.raises(http.Unconfirmed):
        http.post_catalog(before, after)
