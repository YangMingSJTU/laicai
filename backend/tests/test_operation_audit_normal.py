"""Inert normal-case definitions and credential retention boundaries; no services."""

import hashlib
import json
from types import SimpleNamespace

import operation_audit_normal_fixture as fixture
import operation_audit_normal_http as normal
import pytest

from laicai.local_control import arguments

TOKEN = "a" * 32
PASSWORD = "PRIVATE-AUTH-PASSWORD-NEVER-SAVE"
CSRF = "PRIVATE-CSRF-NEVER-SAVE"


def identity():
    return {
        "database": "laicai_test_op_audit_" + TOKEN,
        "oid": 123,
        "owner": "laicai",
        "owner_oid": 10,
        "marker": "laicai-operation-audit-normal-owner:" + TOKEN,
        "system_identifier": "1234567890123456789",
    }


def test_seed_identity_requires_original_marker_scope_and_exact_integer_types():
    assert fixture.identity_value(identity(), TOKEN) == identity()
    for change in (
        {"oid": True},
        {"database": "retained_daily"},
        {"marker": "foreign"},
        {"owner": "postgres"},
        {"system_identifier": str(2**64)},
    ):
        with pytest.raises(ValueError):
            fixture.identity_value(identity() | change, TOKEN)


def test_control_arguments_use_only_standard_cooperative_commands(tmp_path):
    prepare = fixture.control_arguments("prepare")
    assert arguments(list(prepare[4:])).port == 28062
    for stage in ("ready", "stop"):
        value = fixture.control_arguments(stage, directory=str(tmp_path))
        assert arguments(list(value[4:])).control_directory == str(tmp_path)
        assert "terminate" not in value and "kill" not in value
    assert fixture.control_arguments("start", directory=str(tmp_path))[3] == "laicai.server"
    with pytest.raises(ValueError):
        fixture.control_arguments("start", directory="relative/foreign")
    with pytest.raises(ValueError):
        fixture.control_arguments("prepare", port=8000)


class Client:
    base_url = normal.ORIGIN

    def __init__(self, *, raw=None, headers=None):
        self.calls = []
        self.raw = raw or json.dumps({"state": "authenticated", "csrf_token": CSRF}).encode()
        self.headers = headers or {
            "content-type": "application/json",
            "cache-control": "no-store",
            "set-cookie": PASSWORD,
            "x-laicai-csrf": CSRF,
        }

    def request(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        return SimpleNamespace(
            content=self.raw, headers=self.headers, status_code=200, is_redirect=False
        )


def test_auth_actual_body_is_hashed_and_counted_but_never_retained_with_headers():
    client, captured = Client(), []
    driver = normal.Driver(
        client, capture=lambda *value: captured.append(value), deadline=90, clock=lambda: 0
    )
    result = driver.request(
        "login", "POST", "/api/v1/auth/login", body={"password": PASSWORD}, secret=True
    )
    assert result["csrf_token"] == CSRF
    label, observation, raw = captured[0]
    assert label == "login" and raw is None and observation["body_retained"] is False
    assert observation["body_policy"] == "secret_body_not_retained"
    assert observation["body_bytes"] == len(client.raw)
    assert observation["body_sha256"] == hashlib.sha256(client.raw).hexdigest()
    stored = json.dumps(observation)
    assert PASSWORD not in stored and CSRF not in stored
    assert (
        "set-cookie" not in observation["headers"] and "x-laicai-csrf" not in observation["headers"]
    )
    assert client.calls[0][1]["headers"]["X-Laicai-Request"] == "same-origin"


@pytest.mark.parametrize(
    "headers",
    [
        {"content-type": "application/json-other", "cache-control": "no-store"},
        {"content-type": "application/json", "cache-control": "not-no-store"},
    ],
)
def test_bogus_header_substrings_cannot_count_as_closed_response(headers):
    driver = normal.Driver(
        Client(headers=headers), capture=lambda *_: None, deadline=90, clock=lambda: 0
    )
    with pytest.raises(ValueError):
        driver.request("reading", "GET", "/api/v1/runtime")


def test_actual_business_response_bytes_are_preserved_without_saving_request_body():
    client, captured = Client(raw=b'{"saved":true}'), []
    driver = normal.Driver(
        client, capture=lambda *value: captured.append(value), deadline=90, clock=lambda: 0
    )
    driver.csrf = CSRF
    assert driver.request(
        "write", "POST", "/api/v1/strategies/drafts", body={"idempotency_key": PASSWORD}
    ) == {"saved": True}
    assert captured[0][2] == client.raw
    assert PASSWORD not in json.dumps(captured[0][1]) and CSRF not in json.dumps(captured[0][1])
    assert client.calls[0][1]["headers"]["X-Laicai-CSRF"] == CSRF


def test_expired_budget_rejects_without_http_and_no_retry_or_timeout_expansion():
    client = Client()
    with pytest.raises(ValueError):
        normal.Driver(client, capture=lambda *_: None, deadline=91, clock=lambda: 0)
    moments = iter([0, 91])
    driver = normal.Driver(
        client, capture=lambda *_: None, deadline=90, clock=lambda: next(moments)
    )
    with pytest.raises(ValueError):
        driver.request("expired", "GET", "/api/v1/runtime")
    assert client.calls == []


def test_exact_mixed_source_action_totals_are_not_all_http_or_all_strategy():
    assert sum(normal.EXPECTED_ACTIONS.values()) == 22
    assert (
        sum(
            value
            for action, value in normal.EXPECTED_ACTIONS.items()
            if action.startswith("account.")
        )
        == 4
    )
    assert normal.EXPECTED_ACTIONS["account.open"] == 2


def test_duplicate_actual_json_field_is_not_silently_last_value_wins():
    with pytest.raises(ValueError):
        normal.decode(b'{"state":"authenticated","state":"anonymous"}')
