"""Synthetic offline evidence only. No source, SDK, database or runtime calls."""

import importlib.util
import json
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlencode

import pytest

SPEC = importlib.util.spec_from_file_location(
    "build_stock_classifications", Path(__file__).with_name("build_stock_classifications.py")
)
builder = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(builder)
NOW = datetime(2026, 12, 8, 12, tzinfo=UTC)
START = "2026-12-08T00:00:00Z"
END = "2026-12-08T00:00:01Z"


def write(path, value):
    raw = json.dumps(value, ensure_ascii=False).encode()
    path.write_bytes(raw)
    return {"path": str(path), "bytes": len(raw), "sha256": builder.digest(raw)}


@pytest.fixture
def evidence(tmp_path):
    industry = tmp_path / "industry"
    industry.mkdir()
    stocks = [
        {
            "instrument_id": f"STOCK:SH.{600000 + i}",
            "code": str(600000 + i),
            "venue": "SH",
            "name": f"TEST证券{i}",
            "asset_type": "stock",
        }
        for i in range(50)
    ]
    pool = tmp_path / "pool.json"
    pool_ref = write(
        pool,
        {
            "contract": "opportunities-input/v1",
            "data_mode": "real",
            "universe_id": "sse50",
            "securities": stocks,
        },
    )
    session = {
        "contract": "baostock-scoped-industry-session/v1",
        "status": "scoped_50_unique_rows_verified",
        "started_at": START,
        "finished_at": END,
        "login_error_code": "0",
        "logout_error_code": "0",
        "expected_count": 50,
        "retry_count": 0,
        "business_database_access": False,
        "collector_access": False,
        "snapshot_path": str(pool),
        "snapshot_sha256": pool_ref["sha256"],
        "queries": [],
        "rows": [],
    }
    (industry / "collect.py").write_text("# TEST evidence, never executed\n", encoding="utf8")
    for i, stock in enumerate(stocks):
        fact = [
            "2026-12-07",
            "sh." + stock["code"],
            stock["name"],
            "J66货币金融服务",
            builder.STANDARD,
        ]
        q = {
            "operation": "query_stock_industry",
            "parameters": {"code": fact[1], "date": ""},
            "instrument_id": stock["instrument_id"],
            "started_at": START,
            "received_at": END,
            "error_code": "0",
            "fields": builder.FIELDS,
            "rows": [fact],
        }
        # Equal timestamps are valid fixture order; real source sessions are sequential.
        q["started_at"] = END
        ref = write(industry / f"query-{i}.json", q)
        session["queries"].append({**ref, "path": Path(ref["path"]).name})
        session["rows"].append(
            {
                "instrument_id": stock["instrument_id"],
                **dict(zip(builder.FIELDS, fact, strict=True)),
            }
        )
    directory = tmp_path / "directory"
    directory.mkdir()
    topics = [{"id": "BK0002", "name": "主题二"}, {"id": "BK0001", "name": "主题一"}]
    directory_raw = {
        "rc": 0,
        "data": {"total": 2, "diff": [{"f12": x["id"], "f14": x["name"]} for x in topics]},
    }
    body = directory / "concept-directory.body"
    body_ref = write(body, directory_raw)
    params = {
        "pn": "1",
        "pz": "2000",
        "po": "1",
        "np": "1",
        "fltt": "2",
        "invt": "2",
        "fid": "f12",
        "fs": "m:90+t:3",
        "fields": "f12,f14",
    }
    write(
        directory / "concept-directory-metadata.json",
        {
            "http_status": 200,
            "sha256": body_ref["sha256"],
            "body_file": body.name,
            "bytes": body_ref["bytes"],
            "started_at": START,
            "received_at": END,
            "url": "https://push2.eastmoney.com/api/qt/clist/get?" + urlencode(params),
        },
    )
    catalog_path = directory / "catalog.json"
    write(
        catalog_path,
        {
            "contract": "eastmoney-concept-id-catalog/v1",
            "complete": True,
            "total": 2,
            "source_as_of": None,
            "observed_received_at": END,
            "items": topics,
            "sources": [body_ref],
        },
    )
    boards = tmp_path / "boards"
    boards.mkdir()
    manifest = {
        "contract": "stock-boards-scoped-capture/v1",
        "status": "all_50_requested_stocks_received",
        "pool_sha256": pool_ref["sha256"],
        "pool_count": 50,
        "retry_count": 0,
        "business_database_access": False,
        "started_at": START,
        "finished_at": END,
        "requests": [],
    }
    for stock in stocks:
        member_raw = {
            "rc": 0,
            "data": {
                "total": 2,
                "diff": [{"f12": x["id"], "f14": x["name"], "f3": 0} for x in topics],
            },
        }
        ref = write(boards / (stock["code"] + ".json"), member_raw)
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
            "secid": "1." + stock["code"],
        }
        manifest["requests"].append(
            {
                "instrument_id": stock["instrument_id"],
                "name": stock["name"],
                "stock_code": stock["code"],
                "status": "received_complete_for_requested_stock",
                "http_status": 200,
                "url": "https://push2.eastmoney.com/api/qt/slist/get?" + urlencode(params),
                "body_file": Path(ref["path"]).name,
                "sha256": ref["sha256"],
                "board_count": 2,
                "started_at": START,
                "received_at": END,
            }
        )
    manifest_path = boards / "manifest.json"
    write(manifest_path, manifest)
    policy_path = tmp_path / "topics.json"
    write(policy_path, {"contract": "stock-concept-topics/v1", "items": list(reversed(topics))})

    def seal_session():
        path = industry / "session-result.json"
        write(path, session)
        stdout = json.dumps(
            {k: v for k, v in session.items() if k not in {"rows", "queries"}}
        ).encode()
        (industry / "stdout.bin").write_bytes(stdout)
        (industry / "stderr.bin").write_bytes(b"")
        write(
            industry / "parent-result.json",
            {
                "contract": "disposable-source-probe-parent/v1",
                "actual_exit_code": 0,
                "bounded_timeout": False,
                "timeout_cleanup": None,
                "finished_at": END,
                "child_sha256": builder.digest((industry / "collect.py").read_bytes()),
                "files": {
                    "stdout.bin": {"bytes": len(stdout), "sha256": builder.digest(stdout)},
                    "stderr.bin": {"bytes": 0, "sha256": builder.digest(b"")},
                },
            },
        )

    seal_session()
    return {
        "args": [industry / "session-result.json", manifest_path, catalog_path, policy_path],
        "session": session,
        "manifest": manifest,
        "seal_session": seal_session,
        "tmp": tmp_path,
    }


def test_complete_identity_bound_snapshot_preserves_policy_order_and_receipts(evidence):
    result, audit = builder.build(*evidence["args"], now=NOW)
    assert len(result["stocks"]) == 50
    first = result["stocks"][0]
    assert first["industry"]["code"] == "J66"
    assert first["industry"]["name"] == "货币金融服务"
    assert first["industry"]["updated_on"] == "2026-12-07"
    assert [x["id"] for x in first["concepts"]["items"]] == ["BK0001", "BK0002"]
    assert first["concepts"]["updated_on"] is None
    assert first["concepts"]["received_at"] == "2026-12-08T00:00:01Z"
    assert audit["public_redistribution_permission_inferred"] is False


@pytest.mark.parametrize(
    "change",
    [
        "wrong_identity",
        "incomplete_directory",
        "altered_hash",
        "topic_rename",
        "bad_parent",
        "unknown_source",
    ],
)
def test_bad_original_evidence_rejects_without_fallback(evidence, change):
    industry, boards, catalog, topics = evidence["args"]
    if change == "wrong_identity":
        evidence["manifest"]["requests"][0]["instrument_id"] = "STOCK:SH.999999"
        write(boards, evidence["manifest"])
    elif change == "incomplete_directory":
        value = json.loads(catalog.read_bytes())
        value["complete"] = False
        write(catalog, value)
    elif change == "altered_hash":
        (boards.parent / evidence["manifest"]["requests"][0]["body_file"]).write_text("{}")
    elif change == "topic_rename":
        value = json.loads(topics.read_bytes())
        value["items"][0]["name"] = "推测的别名"
        write(topics, value)
    elif change == "bad_parent":
        path = industry.with_name("parent-result.json")
        value = json.loads(path.read_bytes())
        value["actual_exit_code"] = 1
        write(path, value)
    else:
        evidence["manifest"]["requests"][0]["status"] = "no_source"
        write(boards, evidence["manifest"])
    with pytest.raises((ValueError, KeyError)):
        builder.build(*evidence["args"], now=NOW)


def test_valid_source_but_empty_allowlist_is_not_reported_not_no_source(evidence):
    write(evidence["args"][3], {"contract": "stock-concept-topics/v1", "items": []})
    result, _ = builder.build(*evidence["args"], now=NOW)
    concepts = result["stocks"][0]["concepts"]
    assert concepts["status"] == "not_reported"
    assert concepts["source_id"] == "eastmoney-concept-membership/v1"
    assert concepts["items"] == [] and len(concepts["response_sha256"]) == 2
    assert concepts["received_at"] is not None


def test_reused_membership_keeps_original_receipt_not_capture_time(evidence):
    record = evidence["manifest"]["requests"][0]
    original_dir = evidence["tmp"] / "original"
    original_dir.mkdir()
    original = original_dir / "original.body"
    original.write_bytes((evidence["args"][1].parent / record["body_file"]).read_bytes())
    source_start = "2026-12-07T23:00:00Z"
    source_end = "2026-12-07T23:00:01Z"
    write(
        original_dir / "boards-response-metadata.json",
        {
            "contract": "public-stock-boards-probe/v1",
            "queries": [
                {
                    "stock_code": record["stock_code"],
                    "sha256": record["sha256"],
                    "bytes": original.stat().st_size,
                    "status": "public_response_collected",
                    "http_status": 200,
                    "url": record["url"],
                    "started_at": source_start,
                    "finished_at": source_end,
                }
            ],
        },
    )
    record.update(source_started_at=source_start, received_at=source_end, reused_from=str(original))
    write(evidence["args"][1], evidence["manifest"])
    result, _ = builder.build(*evidence["args"], now=NOW)
    assert result["stocks"][0]["concepts"]["received_at"] == source_end


def test_static_failure_never_creates_output_or_echoes_inputs(evidence, capsys):
    evidence["session"]["logout_error_code"] = "10002007"
    evidence["seal_session"]()
    output = evidence["tmp"] / "must-not-exist.json"
    argv = []
    for flag, path in zip(
        ["industry-session", "boards", "concept-catalog", "topics"], evidence["args"], strict=True
    ):
        argv += ["--" + flag, str(path)]
    assert builder.main(argv + ["--output", str(output)]) == 2
    assert not output.exists()
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err == "STOCK_CLASSIFICATIONS_REJECTED\n"


def test_duplicate_json_key_is_rejected():
    with pytest.raises(ValueError):
        builder.decode(b'{"id":"first","id":"second"}')
