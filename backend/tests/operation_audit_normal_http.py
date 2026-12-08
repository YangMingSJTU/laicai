"""Bounded normal TCP commands; credentials stay in memory and private password files."""

import hashlib
import json
import time
from collections import Counter

from operation_audit_normal_fixture import TOTAL, require

from laicai.platform.operation_audit_contract import canonical
from laicai.platform.operation_audit_pages import Page

ORIGIN = "http://127.0.0.1:28062"
SAFE_HEADERS = {"content-type", "cache-control", "x-content-type-options", "content-length"}
EXPECTED_ACTIONS = {
    "strategy.create": 8,
    "strategy.update": 1,
    "strategy.validate": 2,
    "strategy.publish": 2,
    "strategy.instance": 2,
    "strategy.visibility": 2,
    "strategy.copy": 1,
    "account.open": 2,
    "account.state": 1,
    "account.archive": 1,
}


def decode(raw):
    def unique(pairs):
        value = {}
        for key, item in pairs:
            require(key not in value)
            value[key] = item
        return value

    require(type(raw) is bytes and 0 < len(raw) <= 1024 * 1024)
    return json.loads(raw, object_pairs_hook=unique)


class Driver:
    def __init__(self, client, *, capture, deadline, clock=time.monotonic):
        require(str(client.base_url).rstrip("/") == ORIGIN)
        require(0 < deadline - clock() <= 90)
        self.client, self.capture, self.deadline, self.clock = client, capture, deadline, clock
        self.csrf = None
        self.counter = 0

    def request(self, label, method, path, *, body=None, expected=200, secret=False):
        remaining = self.deadline - self.clock()
        require(remaining > 0)
        headers = {"Accept": "application/json"}
        if method not in {"GET", "HEAD"}:
            headers["Origin"] = ORIGIN
            if self.csrf is not None:
                headers["X-Laicai-CSRF"] = self.csrf
            if path == "/api/v1/auth/login":
                headers["X-Laicai-Request"] = "same-origin"
        response = self.client.request(
            method,
            path,
            json=body,
            headers=headers,
            follow_redirects=False,
            timeout=min(5, remaining),
        )
        raw = response.content
        require(type(raw) is bytes and len(raw) <= 1024 * 1024)
        observed = {
            "method": method,
            "path": path,
            "status": response.status_code,
            "headers": {
                key.lower(): value
                for key, value in response.headers.items()
                if key.lower() in SAFE_HEADERS
            },
            "body_bytes": len(raw),
            "body_sha256": hashlib.sha256(raw).hexdigest(),
            "body_retained": not secret,
            "body_policy": "secret_body_not_retained" if secret else "original_response_bytes",
        }
        self.capture(label, observed, None if secret else raw)
        self.counter += 1
        require(response.status_code == expected and not response.is_redirect)
        require(
            response.headers.get("content-type", "").split(";")[0].strip().lower()
            == "application/json"
        )
        require(
            "no-store"
            in {
                part.strip().lower()
                for part in response.headers.get("cache-control", "").split(",")
            }
        )
        if path.startswith("/api/v1/system/operation-audit"):
            require(response.headers.get("x-content-type-options") == "nosniff")
        return decode(raw)


def exercise(
    client, prepared, *, password, capture, snapshot, originals, deadline, clock=time.monotonic
):
    """Exactly22 records:5 program seed +15 HTTP strategy +2 HTTP account.

    Root supplies full-catalog/original-source readers for this owned target and
    separately proves normal API/browser/PG process exits. No lifecycle claim here.
    """
    driver = Driver(client, capture=capture, deadline=deadline, clock=clock)
    baseline = originals()
    require(len(baseline) == 5 and all(item.actor.kind == "local_program" for item in baseline))
    before_auth = snapshot()
    driver.request(
        "anonymous-read",
        "GET",
        "/api/v1/system/operation-audit?scope=fixture",
        expected=401,
        secret=True,
    )
    login = driver.request(
        "login", "POST", "/api/v1/auth/login", body={"password": password}, secret=True
    )
    require(login.get("state") == "authenticated" and type(login.get("csrf_token")) is str)
    driver.csrf = login["csrf_token"]
    require(snapshot() == before_auth)

    def key(label):
        return "audit-normal-" + prepared.token + "-http-" + label

    config = {**prepared.config, "name": "TEST HTTP " + prepared.token[:12]}
    create_request = {"config": config, "idempotency_key": key("create")}
    first = driver.request("draft-create", "POST", "/api/v1/strategies/drafts", body=create_request)
    draft_path = "/api/v1/strategies/drafts/" + first["id"]
    updated_config = {**config, "name": config["name"] + " revised"}
    updated = driver.request(
        "draft-update",
        "PATCH",
        draft_path,
        body={
            "config": updated_config,
            "expected_revision": 1,
            "idempotency_key": key("update"),
        },
    )
    require(updated["revision"] == 2)
    validated = driver.request(
        "draft-validate",
        "POST",
        draft_path + "/validate",
        body={
            "expected_revision": 2,
            "idempotency_key": key("validate"),
        },
    )
    require(validated["validation"]["passed"] is True)
    release = driver.request(
        "draft-publish",
        "POST",
        draft_path + "/publish",
        body={
            "expected_revision": 2,
            "idempotency_key": key("publish"),
        },
    )
    release_path = "/api/v1/strategies/releases/" + release["id"]
    instance_path = "/api/v1/strategies/instances/" + release["id"]
    for label, state, revision in (("intent", "running", 1), ("pause", "paused", 2)):
        result = driver.request(
            "strategy-" + label,
            "PUT",
            instance_path,
            body={
                "expected_revision": revision,
                "desired_state": state,
                "idempotency_key": key(label),
            },
        )
        require(result["desired_state"] == state and result["revision"] == revision + 1)
    for label, archived, revision in (("hide", True, 1), ("restore", False, 2)):
        driver.request(
            "strategy-" + label,
            "PUT",
            release_path + "/visibility",
            body={
                "expected_revision": revision,
                "archived": archived,
                "idempotency_key": key(label),
            },
        )
    driver.request(
        "strategy-copy",
        "POST",
        release_path + "/copy",
        body={
            "name": config["name"] + " copied",
            "idempotency_key": key("copy"),
        },
    )
    for index in range(6):
        driver.request(
            "extra-create-" + str(index),
            "POST",
            "/api/v1/strategies/drafts",
            body={
                "config": {**config, "name": config["name"] + " " + str(index)},
                "idempotency_key": key("extra-" + str(index)),
            },
        )
    account_path = "/api/v1/simulations/accounts/" + prepared.account_id
    stopped = driver.request(
        "account-stop",
        "POST",
        account_path + "/state?scope=fixture",
        body={
            "state": "stopped",
            "expected_revision": 0,
            "confirmed": True,
            "idempotency_key": key("account-stop"),
        },
    )
    require(stopped["desired_state"] == "stopped" and stopped["revision"] == 1)
    archived = driver.request(
        "account-archive",
        "PUT",
        account_path + "/visibility?scope=fixture",
        body={
            "archived": True,
            "expected_revision": 1,
            "confirmed": True,
            "idempotency_key": key("account-archive"),
        },
    )
    require(archived["archived"] is True and archived["revision"] == 2)

    expected = originals()
    require(len(expected) == TOTAL)
    require(Counter(item.action for item in expected) == EXPECTED_ACTIONS)
    require(
        Counter(item.actor.kind for item in expected)
        == {"local_program": 5, "authenticated_single_user": 17}
    )
    require(sum(item.action.startswith("account.") for item in expected) == 4)
    require(sum(item.action.startswith("strategy.") for item in expected) == 18)
    require(
        sum(
            item.actor.kind == "authenticated_single_user" and item.action.startswith("account.")
            for item in expected
        )
        == 2
    )

    unchanged = snapshot()
    replay = driver.request(
        "original-key-replay", "POST", "/api/v1/strategies/drafts", body=create_request
    )
    require(canonical(replay) == canonical(first))
    require(snapshot() == unchanged)
    driver.request(
        "same-key-conflict",
        "POST",
        "/api/v1/strategies/drafts",
        expected=409,
        body={
            **create_request,
            "config": {**config, "name": config["name"] + " conflict"},
        },
    )
    require(snapshot() == unchanged)
    driver.request(
        "rolled-back-stale-revision",
        "PATCH",
        draft_path,
        expected=409,
        body={
            "config": config,
            "expected_revision": 1,
            "idempotency_key": key("rollback"),
        },
    )
    require(snapshot() == unchanged)

    path = "/api/v1/system/operation-audit?scope=fixture&kind=all&limit=20"
    first_page = Page.model_validate(driver.request("audit-first20", "GET", path))
    require(
        len(first_page.items) == 20 and first_page.has_more and first_page.member_count == TOTAL
    )
    second_page = Page.model_validate(
        driver.request("audit-final2", "GET", path + "&cursor=" + first_page.next_cursor)
    )
    require(len(second_page.items) == 2 and not second_page.has_more)
    require(first_page.watermark == second_page.watermark)
    require(first_page.member_hash == second_page.member_hash)
    require(first_page.snapshot_at == second_page.snapshot_at)
    require(first_page.items + second_page.items == expected)
    for kind, count in (("strategy", 18), ("account", 4)):
        page = Page.model_validate(
            driver.request("audit-kind-" + kind, "GET", path.replace("kind=all", "kind=" + kind))
        )
        require(len(page.items) == count and page.member_count == TOTAL and not page.has_more)
        require(page.member_hash == first_page.member_hash)
    fresh = Page.model_validate(driver.request("audit-fresh20", "GET", path))
    require(fresh.items == first_page.items and fresh.member_hash == first_page.member_hash)
    real = Page.model_validate(
        driver.request("audit-real-empty", "GET", path.replace("scope=fixture", "scope=real"))
    )
    require(real.items == [] and real.member_count == 0 and real.watermark.ordinal == 0)
    require(snapshot() == unchanged)
    require(originals() == expected)
    driver.request("logout", "POST", "/api/v1/auth/logout", body={}, secret=True)
    driver.csrf = None
    driver.request("withdrawn-read", "GET", path, expected=401, secret=True)
    require(snapshot() == unchanged)
    return {
        "contract": "operation-audit-normal-http/v1",
        "status": "http_and_pg_verified",
        "record_count": TOTAL,
        "local_program_records": 5,
        "authenticated_http_records": 17,
        "authenticated_strategy_records": 15,
        "authenticated_account_records": 2,
        "account_created_via_http": False,
        "worker_started": False,
        "finance_provider_added": False,
        "same_key_replay_unchanged": True,
        "same_key_conflict_unchanged": True,
        "failed_revision_rolled_back_unchanged": True,
        "all_gets_full_catalog_unchanged": True,
        "page_sizes": [20, 2],
        "request_count": driver.counter,
        "expected_records": [item.model_dump(mode="json") for item in expected],
        "lifecycle_checked_by_root": False,
    }
