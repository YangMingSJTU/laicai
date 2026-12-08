"""Bounded evidence checks for the opt-in actual browser run, never a launcher."""

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

PROJECTS = {"desktop": 1440, "tablet": 1024, "mobile": 390, "engineering-305": 305}
MAX_RESULTS_BYTES = 16 * 1024 * 1024
MAX_PROOF_BYTES = 16 * 1024
CONTRACT = "current-worker-ui-browser-proof/v1"


class BrowserChecksRejected(ValueError):
    def __init__(self, code):
        self.code = "CURRENT_UI_BROWSER_" + code
        super().__init__(self.code)


def reject(code):
    raise BrowserChecksRejected(code)


def _safe_path(path, root):
    return (
        isinstance(path, Path)
        and path.is_absolute()
        and path.is_relative_to(root)
        and ".." not in path.parts
        and all(not p.is_symlink() and not p.is_junction() for p in (path, *path.parents))
    )


def _json(path, maximum):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError
            result[key] = value
        return result

    def invalid(_value):
        raise ValueError

    try:
        if not path.is_file() or path.stat().st_size > maximum:
            raise ValueError
        with path.open("rb") as source:
            raw = source.read(maximum + 1)
        if not raw or len(raw) > maximum:
            raise ValueError
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=unique, parse_constant=invalid)
        if type(value) is not dict:
            raise ValueError
        return value, hashlib.sha256(raw).hexdigest()
    except Exception:
        reject("EVIDENCE_INVALID")


def _tests(suites):
    if type(suites) is not list:
        reject("RESULTS_INVALID")
    result, pending, visits = [], list(suites), 0
    while pending:
        suite = pending.pop()
        visits += 1
        if visits > 64 or type(suite) is not dict:
            reject("RESULTS_INVALID")
        children, specs = suite.get("suites", []), suite.get("specs", [])
        if type(children) is not list or type(specs) is not list:
            reject("RESULTS_INVALID")
        pending.extend(children)
        for spec in specs:
            if type(spec) is not dict or type(spec.get("tests")) is not list or not spec.get("ok"):
                reject("RESULTS_INVALID")
            result.extend(spec["tests"])
        if len(result) > len(PROJECTS):
            reject("RESULTS_INVALID")
    return result


def verify(output, manifest, manifest_hash, *, api_ready_at):
    """Require all four real projects and matching downloaded-byte proofs.

    The coordinator independently pins DB ownership, the API and sealed inputs.
    This verifier does not run a browser, accept skipped tests or authorize writes.
    """
    try:
        output = Path(output)
        results_path = output / "playwright-results.json"
        browser_output = output / "browser"
        if not _safe_path(results_path, output) or not _safe_path(browser_output, output):
            reject("PATH_INVALID")
        result, result_hash = _json(results_path, MAX_RESULTS_BYTES)
        stats = result.get("stats")
        if (
            type(stats) is not dict
            or any(
                type(stats.get(key)) is not int
                for key in ("expected", "unexpected", "flaky", "skipped")
            )
            or [stats[key] for key in ("expected", "unexpected", "flaky", "skipped")]
            != [4, 0, 0, 0]
            or result.get("errors") != []
        ):
            reject("RESULTS_INVALID")
        started = datetime.fromisoformat(stats["startTime"].replace("Z", "+00:00"))
        now = datetime.now(UTC)
        if started.utcoffset() is None or not api_ready_at <= started <= now:
            reject("RESULT_TIME_INVALID")
        tests = _tests(result.get("suites"))
        names = set()
        for test in tests:
            if (
                type(test) is not dict
                or test.get("projectName") not in PROJECTS
                or test["projectName"] in names
                or test.get("expectedStatus") != "passed"
                or test.get("status") != "expected"
                or type(test.get("results")) is not list
                or len(test["results"]) != 1
                or test["results"][0].get("status") != "passed"
                or test["results"][0].get("errors") != []
            ):
                reject("RESULTS_INVALID")
            names.add(test["projectName"])
        if names != set(PROJECTS):
            reject("RESULTS_INVALID")
        files = list(browser_output.rglob("ui-proof.json"))
        if len(files) != len(PROJECTS):
            reject("PROOF_COUNT_INVALID")
        seen, proofs = set(), []
        for path in files:
            if not _safe_path(path, browser_output):
                reject("PATH_INVALID")
            proof, digest = _json(path, MAX_PROOF_BYTES)
            if (
                set(proof)
                != {
                    "contract",
                    "project",
                    "manifest_sha256",
                    "account_id",
                    "comparison_report_id",
                    "export_hashes",
                    "client_width",
                    "layout_checked",
                }
                or proof["contract"] != CONTRACT
                or proof["project"] not in PROJECTS
                or proof["project"] in seen
                or proof["manifest_sha256"] != manifest_hash
                or proof["account_id"] != manifest["expected"]["strategy_account_id"]
                or proof["comparison_report_id"]
                != manifest["expected"]["current"]["comparison_report_id"]
                or proof["export_hashes"] != manifest["expected"]["export_hashes"]
                or type(proof["client_width"]) is not int
                or not PROJECTS[proof["project"]] - 32
                <= proof["client_width"]
                <= PROJECTS[proof["project"]]
                or proof["layout_checked"] is not True
            ):
                reject("PROOF_INVALID")
            seen.add(proof["project"])
            proofs.append(
                {
                    "project": proof["project"],
                    "path": str(path),
                    "sha256": digest,
                    "client_width": proof["client_width"],
                }
            )
        return {
            "status": "passed",
            "projects": sorted(names),
            "results_sha256": result_hash,
            "proofs": sorted(proofs, key=lambda p: p["project"]),
        }
    except BrowserChecksRejected:
        raise
    except Exception:
        reject("EVIDENCE_INVALID")
