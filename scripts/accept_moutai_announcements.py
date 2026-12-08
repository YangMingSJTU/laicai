"""Explicit, source-only acceptance of one normal bounded issuer enumeration.

No database, scheduler, API, financial approval or additional network requests.
The collector owns its one child; this runner observes its exact handle only.
"""

import argparse
import contextlib
import hashlib
import json
import os
import subprocess
import time
import uuid
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path


def _write(path, raw):
    with path.open("xb") as stream:
        stream.write(raw)
    return {"path": path.name, "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}


def _json(value):
    return json.dumps(value, ensure_ascii=False, indent=2, default=str).encode("utf-8")


def _code_hashes(root):
    paths = [
        "scripts/accept_moutai_announcements.py",
        "backend/src/laicai/market/providers/moutai_announcement_collection.py",
        "backend/src/laicai/market/providers/_moutai_announcement_bootstrap.py",
        "backend/src/laicai/market/providers/_moutai_announcement_child.py",
        "backend/src/laicai/market/providers/moutai_announcement_listing.py",
    ]
    return {path: hashlib.sha256((root / path).read_bytes()).hexdigest() for path in paths}


def _poll(process):
    try:
        return process.poll()
    except BaseException:
        return None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true", help="Perform one bounded real-source run")
    args = parser.parse_args(argv)
    if not args.run:
        parser.error("--run is required; no network or artifacts created")

    root = Path(__file__).resolve().parents[1]
    folder = root / "artifacts" / ("moutai-announcements-live-" + uuid.uuid4().hex)
    folder.mkdir(parents=True, exist_ok=False)
    native_popen = subprocess.Popen
    handles = []

    def observed_popen(*args, **kwargs):
        process = native_popen(*args, **kwargs)
        handles.append((process, datetime.now(UTC).isoformat()))
        return process

    receipt = {
        "contract": "moutai-announcement-source-acceptance/v1",
        "started_at": datetime.now(UTC).isoformat(),
        "status": "failed",
        "database_access": False,
        "financial_coverage_admitted": False,
        "code_hashes": _code_hashes(root),
        "files": [],
    }
    began = time.monotonic()
    status = 1
    with open(os.devnull, "w", encoding="utf-8") as quiet:
        with contextlib.redirect_stdout(quiet), contextlib.redirect_stderr(quiet):
            try:
                from laicai.market.providers import moutai_announcement_collection as source
                from laicai.market.providers.moutai_announcement_listing import (
                    parse_listing_page,
                    validate_two_rounds,
                )
            except Exception:
                receipt["error"] = "RUNTIME_IMPORT_FAILED"
                source = None

            subprocess.Popen = observed_popen
            try:
                if source is None:
                    raise RuntimeError
                expected = root / "backend/src/laicai/market/providers"
                if (
                    Path(source.__file__).resolve()
                    != expected / "moutai_announcement_collection.py"
                    or Path(parse_listing_page.__code__.co_filename).resolve()
                    != expected / "moutai_announcement_listing.py"
                ):
                    raise RuntimeError
                receipt["setup_seconds"] = time.monotonic() - began
                collector_began = time.monotonic()
                bundle = source.collect_bounded()
                receipt["collector_seconds"] = time.monotonic() - collector_began
                receipt["files"].append(
                    _write(folder / "bundle.json", bundle.model_dump_json().encode("utf-8"))
                )
                rounds = []
                for number, frames in enumerate((bundle.round_one, bundle.round_two), 1):
                    parsed = []
                    for frame in frames:
                        raw = frame.raw_utf8.encode("utf-8")
                        record = _write(folder / f"round-{number}-page-{frame.page:02d}.html", raw)
                        record.update(
                            source_url=frame.source_url,
                            received_at=frame.received_at,
                            round=number,
                            page=frame.page,
                        )
                        receipt["files"].append(record)
                        parsed.append(
                            parse_listing_page(
                                raw,
                                source_url=frame.source_url,
                                expected_page=frame.page,
                                received_at=frame.received_at,
                            )
                        )
                    rounds.append(tuple(parsed))
                enumeration = validate_two_rounds(*rounds)
                receipt["files"].append(
                    _write(folder / "rows.json", _json([asdict(row) for row in enumeration.rows]))
                )
                receipt.update(
                    status="two_stable_rounds",
                    total_records=enumeration.total_records,
                    total_pages=enumeration.total_pages,
                    first_published_on=str(enumeration.rows[0].published_on),
                    last_published_on=str(enumeration.rows[-1].published_on),
                    child_started_at=bundle.started_at,
                    child_completed_at=bundle.completed_at,
                )
                status = 0
            except BaseException as error:
                if source is not None and isinstance(error, source.CollectionCleanupUnconfirmed):
                    receipt.update(
                        status="child_exit_unconfirmed",
                        error="MOUTAI_ANNOUNCEMENT_COLLECTION_CLEANUP_UNCONFIRMED",
                    )
                elif source is not None and isinstance(error, source.CollectionRejected):
                    receipt["error"] = (
                        error.code
                        if type(error.code) is str and error.code in source.ERROR_CODES
                        else "MOUTAI_ANNOUNCEMENT_COLLECTION_FAILED"
                    )
                else:
                    receipt.setdefault("error", "ACCEPTANCE_FAILED")
            finally:
                subprocess.Popen = native_popen
                receipt["children"] = [
                    {"pid": process.pid, "observed_at": stamp, "returncode": _poll(process)}
                    for process, stamp in handles
                ]

    if (
        len(handles) != 1
        or type(receipt["children"][0]["returncode"]) is not int
        or receipt["children"][0]["returncode"] != 0
    ):
        status = 1
        if receipt["status"] == "two_stable_rounds":
            receipt.update(status="failed", error="CHILD_EXIT_NOT_SUCCESSFUL")
    try:
        receipt["code_verification"] = (
            "matched" if _code_hashes(root) == receipt["code_hashes"] else "changed"
        )
    except BaseException:
        receipt["code_verification"] = "unconfirmed"
    if receipt["code_verification"] != "matched":
        status = 1
        if receipt["status"] != "child_exit_unconfirmed":
            receipt.update(
                status="failed",
                error=(
                    "SOURCE_CHANGED_DURING_RUN"
                    if receipt["code_verification"] == "changed"
                    else "SOURCE_HASH_UNCONFIRMED"
                ),
            )
    receipt.update(completed_at=datetime.now(UTC).isoformat(), runner_exit=status)
    _write(folder / "receipt.json", _json(receipt))
    print(json.dumps({"status": receipt["status"], "artifact": str(folder), "exit": status}))
    return status


if __name__ == "__main__":
    raise SystemExit(main())
