"""Finite, explicit TEST-only CLI acceptance; no API, network, PG or real prices.

Run with backend/.venv/Scripts/python.exe scripts/opportunities_verify.py --run.
It retains its new owned TEST SQLite store and original child outputs under .local.
The synthetic session calendar and documents prove no actual data/source permission.
"""

import argparse
import hashlib
import json
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo

REPO = Path(__file__).resolve().parents[1]


def encode(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True, allow_nan=False).encode("ascii")


def save(path, raw):
    with path.open("xb") as stream:
        stream.write(raw)
    return {"bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}


def run_case(output):
    output.mkdir(parents=True, exist_ok=False)
    inputs, store = output / "inputs", output / "TEST-store"
    inputs.mkdir()
    children = []

    def command(name, args):
        completed = subprocess.run(
            [sys.executable, "-I", "-B", "-m", "laicai.market.opportunities_cli", *args],
            cwd=REPO,
            capture_output=True,
            timeout=15,
            check=False,
        )
        stdout = save(output / f"{len(children):02d}-{name}.stdout", completed.stdout)
        stderr = save(output / f"{len(children):02d}-{name}.stderr", completed.stderr)
        receipt = {
            "operation": name,
            "exit_code": completed.returncode,
            "stdout": stdout,
            "stderr": stderr,
        }
        children.append(receipt)
        save(output / f"{len(children):02d}-{name}.exit.json", encode(receipt))
        if completed.returncode != 0:
            raise ValueError("TEST original child did not succeed")
        return json.loads(completed.stdout)

    command("init", ["init", "--root", str(store), "--test"])
    at = datetime.now(UTC)
    cutoff = at - timedelta(minutes=1)
    local_day = cutoff.astimezone(ZoneInfo("Asia/Shanghai")).date()
    following = local_day
    while (
        following.weekday() > 4
        or datetime(following.year, following.month, following.day, 7, tzinfo=UTC) <= cutoff
    ):
        following += timedelta(days=1)
    dates, day = [], following
    while len(dates) < 61:
        day -= timedelta(days=1)
        if day.weekday() < 5:
            dates.append(day)
    dates.reverse()
    sessions = [
        {
            "trading_date": d.isoformat(),
            "close_at": datetime(d.year, d.month, d.day, 7, tzinfo=UTC).isoformat(),
        }
        for d in [*dates, following]
    ]
    document = b"TEST-only synthetic evidence. No actual provider licence/data or financial claim."
    save(inputs / "test-evidence.txt", document)
    review = {
        "contract": "opportunities-use-review/v1",
        "source_id": "TEST_CLI_SOURCE",
        "decision": "approved",
        "local_analysis": True,
        "public_display": False,
        "reviewed_at": (at - timedelta(minutes=2)).isoformat(),
        "reviewer": "TEST-only operator",
        "scope": "stock_daily_screening",
        "note": document.decode(),
        "documents": [
            {
                "name": "test-evidence.txt",
                "source_uri": "https://example.invalid/TEST",
                "sha256": hashlib.sha256(document).hexdigest(),
                "bytes": len(document),
            }
        ],
    }
    save(inputs / "review.json", encode(review))
    permission = command(
        "review",
        [
            "review",
            "--root",
            str(store),
            "--input",
            str(inputs / "review.json"),
            "--documents",
            str(inputs),
            "--operator-reviewed-use",
        ],
    )
    source = {
        "contract": "opportunities-input/v1",
        "data_mode": "test",
        "source_id": review["source_id"],
        "review_id": permission["review_id"],
        "universe_id": "TEST_CLI_POOL",
        "universe_version": "v1",
        "as_of": dates[-1].isoformat(),
        "cutoff": cutoff.isoformat(),
        "price_basis": "unadjusted",
        "calendar_verified": True,
        "calendar_source_ref": "TEST weekday calendar only; not actual exchange calendar",
        "sessions": sessions,
        "securities": [
            {
                "instrument_id": "TEST:SH.600001",
                "name": "TEST synthetic stock",
                "venue": "SH",
                "code": "600001",
                "asset_type": "stock",
                "listed_at": "2020-01-01",
                "listed": True,
                "risk_warning": False,
                "suspended": False,
                "status_as_of": dates[-1].isoformat(),
                "status_received_at": cutoff.isoformat(),
                "bars": [
                    {
                        "trading_date": d.isoformat(),
                        "close": str(Decimal(100) + Decimal(i) / 10),
                        "amount": "30000000",
                        "completed_at": s["close_at"],
                        "received_at": s["close_at"],
                        "is_complete": True,
                    }
                    for i, (d, s) in enumerate(zip(dates, sessions[:-1], strict=True))
                ],
            }
        ],
    }
    save(inputs / "input.json", encode(source))
    request = str(uuid4())
    args = [
        "import",
        "--root",
        str(store),
        "--input",
        str(inputs / "input.json"),
        "--request-id",
        request,
    ]
    imported = command("import", args)
    assert command("original-key-recheck", args) == imported
    quoted = datetime.now(UTC)
    fresh, expires = quoted + timedelta(seconds=180), quoted + timedelta(seconds=330)
    monitor = {
        "contract": "intraday-monitor/v3",
        "checked_at": quoted.isoformat(),
        "quote_status": "ready",
        "fresh_until": fresh.isoformat(),
        "poll_interval_seconds": 60,
        "source_id": "TEST_SAVED",
        "last_error_code": None,
        "rules": [],
        "alerts": [],
        "alert_limit": 50,
        "has_more_alerts": False,
        "collection_interval_seconds": 300,
        "time_policy": "five-minute-snapshot-skew60/v1",
        "max_future_skew_seconds": 60,
        "last_success_at": quoted.isoformat(),
        "next_expected_check_at": (quoted + timedelta(seconds=300)).isoformat(),
        "snapshot_expires_at": expires.isoformat(),
        "availability": "scheduled",
        "instruments": [
            {
                "instrument_id": "TEST:SH.600001",
                "name": "TEST synthetic stock",
                "last_price": "105",
                "previous_close": "106",
                "quote_at": quoted.isoformat(),
                "received_at": quoted.isoformat(),
                "fresh_until": fresh.isoformat(),
                "snapshot_expires_at": expires.isoformat(),
                "availability": "snapshot",
                "reason": None,
                "clock_policy": "source-clock-skew-60s/v1",
                "last_known_quote": None,
            }
        ],
    }
    save(inputs / "monitor.json", encode(monitor))
    save(inputs / "failure.json", b"null")
    for index, file in enumerate(("monitor.json", "failure.json", "monitor.json", "failure.json")):
        observed = command(
            f"observe-{index}", ["observe", "--root", str(store), "--input", str(inputs / file)]
        )
        assert observed["created"] is True
        snapshot = command(f"read-{index}", ["read", "--root", str(store)])
        expected = "entry_condition_met" if index % 2 == 0 else "waiting_quote"
        assert snapshot["candidates"][0]["state"] == expected
    history = command("history", ["history", "--root", str(store)])
    assert history["items"][0]["id"] == imported["analysis_id"]
    exported = command(
        "export-original",
        ["export", "--root", str(store), "--analysis-id", imported["analysis_id"]],
    )
    assert (
        exported["input_original"]["sha256"]
        == hashlib.sha256((inputs / "input.json").read_bytes()).hexdigest()
    )
    before = hashlib.sha256((store / "opportunities.sqlite3").read_bytes()).hexdigest()
    command("readonly-restart", ["read", "--root", str(store)])
    assert hashlib.sha256((store / "opportunities.sqlite3").read_bytes()).hexdigest() == before
    result = {
        "contract": "opportunities-TEST-cli-acceptance/v1",
        "status": "verified",
        "finished_at": datetime.now(UTC).isoformat(),
        "store": str(store),
        "analysis_id": imported["analysis_id"],
        "children": children,
        "database_sha256": before,
        "test_only": True,
        "network_requests": 0,
        "real_data_or_provider_permission_verified": False,
        "coverage": [
            "import",
            "deterministic_screen",
            "immutable_original_export",
            "four_ordered_success_failure_observations",
            "history",
            "fresh_process_readonly",
        ],
    }
    save(output / "result.json", encode(result))
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--run", action="store_true")
    args = parser.parse_args(argv)
    if not args.run:
        print('{"status":"inert","requires":"--run","test_only":true}')
        return 0
    output = REPO / ".local" / "opportunities-test-cli-20261208" / uuid4().hex
    try:
        result = run_case(output)
        print(json.dumps({"status": result["status"], "output": str(output), "test_only": True}))
        return 0
    except Exception:
        save(output / "unknown.json", encode({"status": "unknown", "retained": True}))
        print(json.dumps({"status": "unknown", "output": str(output)}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
