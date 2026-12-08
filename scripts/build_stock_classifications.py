"""Build a public classification snapshot from complete, saved source evidence only.

No network, SDK, runtime, database, AI inference or source-permission inference.
Concept receipt clocks are the original stock-membership receipt clocks. A directory
receipt is not a membership effective date; its completion clock stays in the audit.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import stat
import sys
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

CAP = 8 * 1024 * 1024
HASH = re.compile(r"[a-f0-9]{64}")
STOCK = re.compile(r"STOCK:(SH|SZ)\.([0-9]{6})")
BOARD = re.compile(r"BK[0-9]{4}")
CLOCK = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)")
FIELDS = ["updateDate", "code", "code_name", "industry", "industryClassification"]
STANDARD = "证监会行业分类"


class Rejected(ValueError):
    pass


def need(condition):
    if not condition:
        raise Rejected("STOCK_CLASSIFICATIONS_REJECTED")


def closed(value, keys):
    need(type(value) is dict and set(value) == set(keys.split()))
    return value


def text(value, maximum=120):
    need(
        type(value) is str
        and 0 < len(value) <= maximum
        and value == value.strip()
        and not any(ord(c) < 32 or 127 <= ord(c) <= 159 for c in value)
    )
    return value


def integer(value, lower, upper):
    need(type(value) is int and lower <= value <= upper)
    return value


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def clock(value):
    need(type(value) is str and CLOCK.fullmatch(value))
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def stamp(value):
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def source_day(value, received):
    need(type(value) is str and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value))
    parsed = date.fromisoformat(value)
    need(parsed <= received.astimezone(timezone(timedelta(hours=8))).date())
    return value


def _identity(info):
    # Windows path stat and fstat expose different ctime semantics; use the exact
    # common file identity, length and modification instant, with link checks.
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def unlinked(path, *, directory=False):
    path = Path(os.path.abspath(path))
    for candidate in [*reversed(path.parents), path]:
        info = candidate.lstat()
        need(not stat.S_ISLNK(info.st_mode))
        need(not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)
        if candidate != path or directory:
            need(stat.S_ISDIR(info.st_mode))
        else:
            need(stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
    return path


def read_raw(path, maximum=CAP):
    path = unlinked(path)
    before = path.stat()
    need(before.st_size <= maximum)
    with path.open("rb") as stream:
        opened = os.fstat(stream.fileno())
        need(opened.st_nlink == 1 and _identity(before) == _identity(opened))
        raw = stream.read(maximum + 1)
        held_after = os.fstat(stream.fileno())
    after = path.lstat()
    need(
        after.st_nlink == 1
        and _identity(before) == _identity(held_after) == _identity(after)
        and len(raw) == before.st_size <= maximum
    )
    return raw


def _pairs(items):
    result = {}
    for key, value in items:
        need(key not in result)
        result[key] = value
    return result


def decode(raw):
    def constant(_value):
        raise Rejected("STOCK_CLASSIFICATIONS_REJECTED")

    return json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs, parse_constant=constant)


def load(path):
    raw = read_raw(path)
    return decode(raw), raw


def reference(path, receipt):
    need(type(receipt) is dict and type(receipt.get("sha256")) is str)
    need(HASH.fullmatch(receipt["sha256"]))
    raw = read_raw(path)
    need(digest(raw) == receipt["sha256"])
    if "bytes" in receipt:
        need(type(receipt["bytes"]) is int and len(raw) == receipt["bytes"])
    return decode(raw), raw


def child_path(parent, value):
    need(type(value) is str and Path(value).name == value and value not in {".", ".."})
    return parent / value


def interval(value, now):
    start, end = clock(value["started_at"]), clock(value["received_at"])
    need(start <= end <= now)
    return start, end


def industry_evidence(path, now):
    path = Path(path)
    session, raw = load(path)
    need(session["contract"] == "baostock-scoped-industry-session/v1")
    need(session["status"] == "scoped_50_unique_rows_verified")
    need(session["login_error_code"] == session["logout_error_code"] == "0")
    need(session["expected_count"] == 50 and session["retry_count"] == 0)
    need(session["business_database_access"] is False and session["collector_access"] is False)
    start, end = clock(session["started_at"]), clock(session["finished_at"])
    need(start <= end <= now)
    pool, pool_raw = load(session["snapshot_path"])
    need(digest(pool_raw) == session["snapshot_sha256"])
    need(pool["contract"] == "opportunities-input/v1")
    need(pool["data_mode"] == "real" and pool["universe_id"] == "sse50")
    need(type(pool["securities"]) is list and len(pool["securities"]) == 50)
    identities = {}
    for item in pool["securities"]:
        match = STOCK.fullmatch(text(item["instrument_id"]))
        need(match and item["venue"] == match[1] and item["code"] == match[2])
        need(item["asset_type"] == "stock" and item["instrument_id"] not in identities)
        identities[item["instrument_id"]] = text(item["name"])
    parent, _ = load(path.with_name("parent-result.json"))
    need(parent["contract"] == "disposable-source-probe-parent/v1")
    need(type(parent["actual_exit_code"]) is int and parent["actual_exit_code"] == 0)
    need(parent["bounded_timeout"] is False and parent["timeout_cleanup"] is None)
    need(clock(parent["finished_at"]) >= end)
    need(digest(read_raw(path.with_name("collect.py"))) == parent["child_sha256"])
    need(set(parent["files"]) == {"stdout.bin", "stderr.bin"})
    stdout = read_raw(path.with_name("stdout.bin"))
    stderr = read_raw(path.with_name("stderr.bin"))
    for name, body in [("stdout.bin", stdout), ("stderr.bin", stderr)]:
        receipt = parent["files"][name]
        need(type(receipt["bytes"]) is int and len(body) == receipt["bytes"])
        need(digest(body) == receipt["sha256"])
    need(stderr == b"")
    need(decode(stdout) == {k: v for k, v in session.items() if k not in {"rows", "queries"}})
    need(type(session["queries"]) is list and type(session["rows"]) is list)
    need(len(session["queries"]) == len(session["rows"]) == 50)
    result, paths, previous = {}, set(), start
    for receipt, mirror in zip(session["queries"], session["rows"], strict=True):
        closed(receipt, "path bytes sha256")
        need(receipt["path"] not in paths)
        paths.add(receipt["path"])
        query, _ = reference(child_path(path.parent, receipt["path"]), receipt)
        closed(
            query,
            "operation parameters instrument_id started_at received_at error_code fields rows",
        )
        need(query["operation"] == "query_stock_industry" and query["error_code"] == "0")
        need(query["fields"] == FIELDS and type(query["rows"]) is list and len(query["rows"]) == 1)
        row = query["rows"][0]
        need(type(row) is list and len(row) == len(FIELDS))
        for value in row:
            text(value)
        fact = dict(zip(FIELDS, row, strict=True))
        identity = query["instrument_id"]
        need(identity in identities and identity not in result)
        match = STOCK.fullmatch(identity)
        need(fact["code"] == match[1].lower() + "." + match[2])
        need(query["parameters"] == {"code": fact["code"], "date": ""})
        need(
            fact["code_name"] == identities[identity] and fact["industryClassification"] == STANDARD
        )
        need(mirror == {"instrument_id": identity, **fact})
        received_start, received = interval(query, now)
        need(previous <= received_start <= received <= end)
        previous = received
        split = re.fullmatch(r"([A-Z][0-9]{2})(.+)", fact["industry"])
        need(split)
        result[identity] = {
            "source_id": "baostock-stock-industry/v1",
            "name": text(split[2]),
            "code": split[1],
            "standard": STANDARD,
            "updated_on": source_day(fact["updateDate"], received),
            "received_at": stamp(received),
            "response_sha256": receipt["sha256"],
        }
    need(set(result) == set(identities))
    return identities, result, session["snapshot_sha256"], digest(raw)


def board_rows(value):
    need(type(value) is dict and type(value.get("rc")) is int and value["rc"] == 0)
    data = closed(value["data"], "total diff")
    total = integer(data["total"], 0, 2000)
    need(type(data["diff"]) in {list, dict})
    rows = list(data["diff"].values()) if type(data["diff"]) is dict else data["diff"]
    need(len(rows) <= total)
    result = []
    seen = set()
    for row in rows:
        need(type(row) is dict and type(row.get("f12")) is str and BOARD.fullmatch(row["f12"]))
        name = text(row["f14"])
        need(row["f12"] not in seen)
        seen.add(row["f12"])
        result.append({"id": row["f12"], "name": name})
    return total, result


def source_url(value, endpoint, params):
    need(type(value) is str)
    parsed = urlsplit(value)
    need(parsed.scheme == "https" and parsed.netloc == "push2.eastmoney.com")
    need(parsed.path == endpoint and not parsed.fragment)
    pairs = parse_qsl(parsed.query, keep_blank_values=True, strict_parsing=True)
    need(len(pairs) == len(dict(pairs)) and dict(pairs) == params)


def concept_directory(path, now):
    path = Path(path)
    catalog, raw = load(path)
    need(catalog["contract"] == "eastmoney-concept-id-catalog/v1" and catalog["complete"] is True)
    need(catalog["source_as_of"] is None)
    total = integer(catalog["total"], 1, 700)
    need(type(catalog["sources"]) is list and len(catalog["sources"]) == math.ceil(total / 100))
    combined, hashes, latest, previous = [], [], None, None
    for index, receipt in enumerate(catalog["sources"], 1):
        closed(receipt, "path bytes sha256")
        body_path = Path(receipt["path"])
        value, _ = reference(body_path, receipt)
        page_total, items = board_rows(value)
        need(page_total == total and len(items) == min(100, total - (index - 1) * 100))
        need(
            all(
                set(row) == {"f12", "f14"}
                for row in (
                    value["data"]["diff"].values()
                    if type(value["data"]["diff"]) is dict
                    else value["data"]["diff"]
                )
            )
        )
        metadata_path = (
            body_path.with_name("concept-directory-metadata.json")
            if index == 1
            else body_path.with_suffix(".json")
        )
        metadata, _ = load(metadata_path)
        need(metadata["http_status"] == 200 and metadata["sha256"] == receipt["sha256"])
        need(metadata["body_file"] == body_path.name and metadata["bytes"] == receipt["bytes"])
        start, received = interval(metadata, now)
        need(previous is None or previous <= start)
        previous = latest = received
        params = {
            "pn": str(index),
            "pz": "2000" if index == 1 else "100",
            "po": "1",
            "np": "1",
            "fltt": "2",
            "invt": "2",
            "fid": "f12",
            "fs": "m:90+t:3",
            "fields": "f12,f14",
        }
        source_url(metadata["url"], "/api/qt/clist/get", params)
        need(receipt["sha256"] not in hashes)
        hashes.append(receipt["sha256"])
        combined.extend(items)
    need(clock(catalog["observed_received_at"]) == latest)
    need(catalog["items"] == combined and len({x["id"] for x in combined}) == total)
    need([x["id"] for x in combined] == sorted((x["id"] for x in combined), reverse=True))
    return {item["id"]: item["name"] for item in combined}, hashes, latest, digest(raw)


def memberships(path, identities, pool_hash, now):
    path = Path(path)
    manifest, raw = load(path)
    need(manifest["contract"] == "stock-boards-scoped-capture/v1")
    need(manifest["status"] == "all_50_requested_stocks_received")
    need(manifest["pool_sha256"] == pool_hash and manifest["pool_count"] == 50)
    need(manifest["retry_count"] == 0 and manifest["business_database_access"] is False)
    start, end = clock(manifest["started_at"]), clock(manifest["finished_at"])
    need(start <= end <= now)
    need(type(manifest["requests"]) is list and len(manifest["requests"]) == 50)
    result = {}
    for record in manifest["requests"]:
        identity = record["instrument_id"]
        need(identity in identities and identity not in result)
        match = STOCK.fullmatch(identity)
        need(record["name"] == identities[identity] and record["stock_code"] == match[2])
        need(
            record["status"] == "received_complete_for_requested_stock"
            and record["http_status"] == 200
        )
        params = {
            "forcect": "1",
            "spt": "3",
            "fields": "f1,f12,f152,f3,f14,f128,f136",
            "pi": "0",
            "pz": "1000",
            "po": "1",
            "fid": "f3",
            "fid0": "f4003",
            "invt": "2",
            "secid": ("1." if match[1] == "SH" else "0.") + match[2],
        }
        source_url(record["url"], "/api/qt/slist/get", params)
        value, _ = reference(child_path(path.parent, record["body_file"]), record)
        total, items = board_rows(value)
        need(total == len(items) == record["board_count"])
        began = clock(record["started_at"])
        need(start <= began <= end)
        if "source_started_at" in record or "reused_from" in record:
            original_path = Path(record["reused_from"])
            reference(original_path, record)
            prior, _ = load(original_path.with_name("boards-response-metadata.json"))
            need(prior["contract"] == "public-stock-boards-probe/v1")
            originals = [x for x in prior["queries"] if x["stock_code"] == match[2]]
            need(len(originals) == 1)
            original = originals[0]
            reference(original_path, original)
            need(original["status"] == "public_response_collected")
            need(original["http_status"] == 200 and original["url"] == record["url"])
            need(clock(original["started_at"]) == clock(record["source_started_at"]))
            received = clock(record["received_at"])
            need(clock(original["finished_at"]) == received)
            need(clock(record["source_started_at"]) <= received <= began)
        else:
            began, received = interval(record, now)
        need(received <= end)
        result[identity] = items, record["sha256"], received
    need(set(result) == set(identities))
    return result, digest(raw)


def build(industry_session, boards, concept_catalog, topics, *, now=None):
    now = now or datetime.now(UTC)
    need(isinstance(now, datetime) and now.tzinfo is not None and now.utcoffset() == timedelta(0))
    identities, industries, pool_hash, industry_hash = industry_evidence(industry_session, now)
    catalog, directory_hashes, latest, catalog_hash = concept_directory(concept_catalog, now)
    members, boards_hash = memberships(boards, identities, pool_hash, now)
    policy, policy_raw = load(topics)
    closed(policy, "contract items")
    need(policy["contract"] == "stock-concept-topics/v1")
    need(type(policy["items"]) is list and len(policy["items"]) <= 700)
    seen, names = set(), set()
    for item in policy["items"]:
        closed(item, "id name")
        need(type(item["id"]) is str and item["id"] in catalog and item["id"] not in seen)
        need(text(item["name"]) == catalog[item["id"]] and item["name"] not in names)
        seen.add(item["id"])
        names.add(item["name"])
    stocks, observed, retained = [], 0, 0
    for identity in sorted(identities):
        items, member_hash, received = members[identity]
        for item in items:
            if item["id"] in catalog:
                need(item["name"] == catalog[item["id"]])
        member_ids = {item["id"] for item in items}
        selected = [dict(item) for item in policy["items"] if item["id"] in member_ids]
        need(len(selected) <= 64)
        observed += len(items)
        retained += len(selected)
        hashes = [member_hash, *directory_hashes]
        need(len(hashes) == len(set(hashes)))
        stocks.append(
            {
                "instrument_id": identity,
                "name": identities[identity],
                "industry": industries[identity],
                "concepts": {
                    "status": "available" if selected else "not_reported",
                    "source_id": "eastmoney-concept-membership/v1",
                    "items": selected,
                    "updated_on": None,
                    "received_at": stamp(received),
                    "response_sha256": hashes,
                },
            }
        )
    snapshot = {
        "contract": "stock-classifications/v1",
        "generated_at": stamp(now),
        "stocks": stocks,
    }
    audit = {
        "stocks": len(stocks),
        "raw_memberships": observed,
        "retained_topics": retained,
        "filtered_memberships": observed - retained,
        "not_reported": sum(not item["concepts"]["items"] for item in stocks),
        "industry_session_sha256": industry_hash,
        "boards_manifest_sha256": boards_hash,
        "concept_catalog_sha256": catalog_hash,
        "topics_sha256": digest(policy_raw),
        "concept_directory_received_at": stamp(latest),
        "concept_receipt_semantics": (
            "original per-stock membership receipt; directory receipt is separate"
        ),
        "public_redistribution_permission_inferred": False,
    }
    return snapshot, audit


class Parser(argparse.ArgumentParser):
    def error(self, _message):
        raise Rejected("STOCK_CLASSIFICATIONS_REJECTED")


def main(argv=None):
    try:
        parser = Parser(description=__doc__)
        for flag in ["industry-session", "boards", "concept-catalog", "topics", "output"]:
            parser.add_argument("--" + flag, type=Path, required=True)
        args = parser.parse_args(argv)
        snapshot, audit = build(
            args.industry_session, args.boards, args.concept_catalog, args.topics
        )
        raw = (json.dumps(snapshot, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode(
            "utf-8"
        )
        need(len(raw) <= CAP)
        output = Path(os.path.abspath(args.output))
        unlinked(output.parent, directory=True)
        with output.open("xb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        print(
            json.dumps(
                {"status": "written", "sha256": digest(raw), "bytes": len(raw), "audit": audit},
                ensure_ascii=True,
            )
        )
        return 0
    except Exception:
        print("STOCK_CLASSIFICATIONS_REJECTED", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
