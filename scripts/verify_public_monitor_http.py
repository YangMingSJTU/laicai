"""Finite, owned TCP checks of the public reader without a database or tunnel.

This does not prove public HTTPS, a connected source, or daily-service cutover.
"""

import argparse
import hashlib
import json
import re
import socket
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from uuid import uuid4


def assert_empty_snapshot(snapshot):
    """Admit the current, closed v3 no-database response, never a sampled quote."""
    assert isinstance(snapshot, dict)
    expected = {
        "contract": "intraday-monitor/v3",
        "quote_status": "unconfigured",
        "fresh_until": None,
        "poll_interval_seconds": 60,
        "source_id": None,
        "last_error_code": None,
        "instruments": [],
        "rules": [],
        "alerts": [],
        "alert_limit": 50,
        "has_more_alerts": False,
        "collection_interval_seconds": 300,
        "time_policy": "five-minute-snapshot-skew60/v1",
        "max_future_skew_seconds": 60,
        "last_success_at": None,
        "next_expected_check_at": None,
        "snapshot_expires_at": None,
        "availability": "unconfigured",
    }
    assert set(snapshot) == set(expected) | {"checked_at"}, "Closed v3 monitor keys"
    assert {key: value for key, value in snapshot.items() if key != "checked_at"} == expected
    assert snapshot["has_more_alerts"] is False
    checked = snapshot["checked_at"]
    assert isinstance(checked, str)
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,7})?(?:Z|\+00:00)", checked)
    parsed = datetime.fromisoformat(checked.replace("Z", "+00:00"))
    assert parsed.isoformat(timespec="seconds")[:19] == checked[:19]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true")
    args = parser.parse_args()
    if not args.run:
        parser.print_help()
        return 0

    from laicai.platform.safe_logging import configure_safe_logging

    configure_safe_logging()
    import uvicorn
    from laicai.market.intraday_public import PublicMonitorSettings, create_public_app

    origin = "https://yangmingsjtu.github.io"
    settings = PublicMonitorSettings(
        enabled=True,
        allowed_origin=origin,
        database_url=None,
        intraday_monitor_enabled=False,
        intraday_source_url=None,
    )
    app = create_public_app(settings)
    output = Path(__file__).resolve().parents[1] / ".local" / "test-public-http" / uuid4().hex
    output.mkdir(parents=True)
    proof = {
        "contract": "public-monitor-tcp-check/v1",
        "status": "unconfirmed",
        "database": "not_configured",
        "tunnel": "not_used",
        "requests": [],
    }
    proof_path = output / "result.json"

    def save():
        proof_path.write_text(json.dumps(proof, indent=2) + "\n", encoding="utf-8")

    save()
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 8061))
    listener.listen(128)
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host="127.0.0.1",
            port=8061,
            access_log=False,
            log_config=None,
            proxy_headers=False,
            ws="none",
            server_header=False,
            lifespan="on",
        )
    )
    errors = []

    def serve():
        try:
            server.run(sockets=[listener])
        except BaseException:
            errors.append("SERVER_RAISED")

    thread = threading.Thread(target=serve, name="owned-public-tcp")
    thread.start()
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def request(name, path, *, method="GET", headers=None, status, code=None):
        req = urllib.request.Request(
            "http://127.0.0.1:8061" + path, method=method, headers=headers or {}
        )
        try:
            response = opener.open(req, timeout=5)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            body = response.read()
            collected_headers = list(response.headers.items())
            actual_status = response.status
        (output / f"{name}.body").write_bytes(body)
        item = {
            "name": name,
            "path": path,
            "method": method,
            "status": actual_status,
            "headers": collected_headers,
            "body_sha256": hashlib.sha256(body).hexdigest(),
            "body_size": len(body),
        }
        proof["requests"].append(item)
        save()
        assert actual_status == status, name
        normalized = {key.lower(): value for key, value in collected_headers}
        assert "set-cookie" not in normalized, name
        assert normalized.get("access-control-allow-credentials") is None, name
        assert normalized.get("cache-control") == "no-store", name
        assert normalized.get("x-content-type-options") == "nosniff", name
        if code:
            assert json.loads(body)["detail"]["code"] == code, name
        return body, normalized

    passed = False
    try:
        deadline = time.monotonic() + 10
        while not server.started and thread.is_alive() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert server.started and thread.is_alive()
        health, headers = request("health", "/health", headers={"Origin": origin}, status=200)
        assert json.loads(health) == {
            "contract": "public-monitor-health/v1",
            "status": "unconfigured",
            "read_only": True,
        }
        assert headers.get("access-control-allow-origin") == origin
        monitor, headers = request(
            "monitor",
            "/api/v1/monitor",
            headers={"Origin": origin},
            status=200,
        )
        snapshot = json.loads(monitor)
        assert_empty_snapshot(snapshot)
        assert headers.get("access-control-allow-origin") == origin
        proof["monitor_contract"] = snapshot["contract"]
        proof["collection_interval_seconds"] = snapshot["collection_interval_seconds"]
        proof["poll_interval_seconds"] = snapshot["poll_interval_seconds"]
        direct_monitor, _ = request(
            "direct-monitor",
            "/api/v1/monitor",
            status=200,
        )
        assert_empty_snapshot(json.loads(direct_monitor))
        for name, path in [
            ("account", "/api/v1/accounts"),
            ("auth", "/api/v1/auth/session"),
            ("command", "/api/v1/monitor/commands/unknown"),
            ("openapi", "/openapi.json"),
            ("docs", "/docs"),
            ("slash", "/api/v1/monitor/"),
            ("encoded", "/api/v1/%6donitor"),
        ]:
            request(name, path, status=404, code="PUBLIC_MONITOR_NOT_FOUND")
        for method in ["POST", "PUT", "PATCH", "DELETE", "HEAD"]:
            request(
                method.lower(),
                "/api/v1/monitor",
                method=method,
                status=405,
                code=None if method == "HEAD" else "PUBLIC_MONITOR_READ_ONLY",
            )
        request(
            "query",
            "/api/v1/monitor?account=private",
            status=422,
            code="PUBLIC_MONITOR_QUERY_INVALID",
        )
        request(
            "origin",
            "/api/v1/monitor",
            headers={"Origin": origin + ".invalid"},
            status=403,
            code="PUBLIC_MONITOR_ORIGIN_REJECTED",
        )
        _, headers = request(
            "preflight",
            "/api/v1/monitor",
            method="OPTIONS",
            headers={"Origin": origin, "Access-Control-Request-Method": "GET"},
            status=200,
        )
        assert headers.get("access-control-allow-origin") == origin
        assert headers.get("access-control-allow-methods") == "GET"
        request(
            "preflight-write",
            "/api/v1/monitor",
            method="OPTIONS",
            headers={"Origin": origin, "Access-Control-Request-Method": "POST"},
            status=400,
        )
        request("cookie", "/health", headers={"Cookie": "untrusted=ignored"}, status=200)
        passed = True
    finally:
        server.should_exit = True
        thread.join(10)
        listener.close()
        lifecycle = getattr(server, "lifespan", None)
        cleanup = app.state.public_engine_cleanup_confirmed is True
        stopped = (
            not thread.is_alive()
            and not errors
            and lifecycle is not None
            and not any(
                getattr(lifecycle, flag, False)
                for flag in ("startup_failed", "shutdown_failed", "error_occurred")
            )
        )
        proof.update(
            {
                "server_thread_stopped": stopped,
                "engine_cleanup_confirmed": cleanup,
                "status": "passed" if passed and stopped and cleanup else "unconfirmed",
            }
        )
        save()
    print(
        json.dumps(
            {
                "status": proof["status"],
                "proof": str(proof_path),
                "request_count": len(proof["requests"]),
            }
        )
    )
    return 0 if proof["status"] == "passed" else 2


if __name__ == "__main__":
    raise SystemExit(main())
