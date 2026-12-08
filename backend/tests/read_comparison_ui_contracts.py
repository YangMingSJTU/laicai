"""One retained, listener-free ASGI readback for real frontend parser verification."""

import json
import os
import sys
from datetime import UTC, datetime

import accept_comparison_ui as helper
from fastapi.testclient import TestClient
from sqlalchemy import event

DIRECTORY = helper.ROOT / "frontend" / "artifacts" / "t17c3-comparison-ui20260922"
TARGET = DIRECTORY / "offline-contracts.json"


def readback():
    helper.check_flags()
    if TARGET.exists():
        raise RuntimeError("offline contract artifact already exists; refusing overwrite")
    manifest = json.loads((DIRECTORY / "ui.json").read_text(encoding="utf-8"))
    helper.validate_manifest(manifest)
    settings = helper.Settings(static_dir=None)
    engine = helper.checked_engine(settings)
    try:
        before = helper.fingerprint(settings)
        verbs, items = [], []

        def trace(_connection, _cursor, statement, *_args):
            verbs.append(statement.lstrip().split()[0].upper())

        with TestClient(helper.read_only_app(settings)) as client:
            event.listen(client.app.state.engine, "before_cursor_execute", trace)
            try:

                def get(path, **query):
                    response = client.get(path, params={"scope": "fixture", **query})
                    if response.status_code != 200:
                        raise RuntimeError("fixed offline contract read failed")
                    return response

                for item in manifest["items"]:
                    base = f"/api/v1/simulations/accounts/{item['strategy_account_id']}"
                    reports = base + "/comparison-reports"
                    path = reports + "/" + item["current_report_id"]
                    full = get(path).json()
                    if full != item["payload"]:
                        raise RuntimeError("fixed payload changed since initial acceptance")
                    requests = {
                        "full": {},
                        "range": {"start_at": full["points"][1]["as_of"], "end_at": full["end_at"]},
                        "singlepoint": {"start_at": full["end_at"], "end_at": full["end_at"]},
                    }
                    report_views, exports = {}, {}
                    for name, query in requests.items():
                        report_views[name] = full if name == "full" else get(path, **query).json()
                        json_response = get(path + "/export", format="json", **query)
                        csv_response = get(path + "/export", format="csv", **query)
                        body = json_response.json()
                        if any(
                            body[field] != report_views[name][field]
                            for field in (
                                "report_id",
                                "pair_id",
                                "start_at",
                                "end_at",
                                "summary",
                                "points",
                            )
                        ):
                            raise RuntimeError("export changed the selected fixed report")
                        exports[name] = {
                            "json": {"body": body, "headers": dict(json_response.headers)},
                            "csv": {
                                "text": csv_response.content.decode("utf-8"),
                                "utf8_bom": csv_response.content.startswith(b"\xef\xbb\xbf"),
                                "headers": dict(csv_response.headers),
                            },
                        }
                    items.append(
                        {
                            "mode": item["mode"],
                            "strategy_account_id": item["strategy_account_id"],
                            "benchmark_account_id": item["benchmark_account_id"],
                            "pair_id": item["pair_id"],
                            "current_report_id": item["current_report_id"],
                            "account": get(base).json(),
                            "benchmark": get(base + "/benchmark").json(),
                            "history": get(reports).json(),
                            **report_views,
                            "exports": exports,
                        }
                    )
            finally:
                event.remove(client.app.state.engine, "before_cursor_execute", trace)
        after = helper.fingerprint(settings)
        if before != after or not verbs or set(verbs) - {"SELECT", "SHOW", "SET"}:
            raise RuntimeError("offline parser readback changed database rows or schema")
        result = {
            "contract": "comparison-ui-offline-contracts/v1",
            "database": helper.DATABASE,
            "marker": helper.MARKER,
            "data_mode": "fixture",
            "pid": os.getpid(),
            "recorded_at": datetime.now(UTC).isoformat(),
            "listener_started": False,
            "provider_free": True,
            "rows_and_schema_unchanged": True,
            "sql_statement_count": len(verbs),
            "sql_verbs": sorted(set(verbs)),
            "before": helper.compact(before),
            "after": helper.compact(after),
            "items": items,
        }
        helper.write_json(TARGET, result)
        return {
            "artifact": str(TARGET),
            "pid": result["pid"],
            "items": len(items),
            "sql_statement_count": len(verbs),
            "sql_verbs": sorted(set(verbs)),
            "rows_and_schema_unchanged": True,
            "listener_started": False,
        }
    finally:
        engine.dispose()


if __name__ == "__main__":
    if str(helper.ROOT) not in sys.path:
        sys.path.insert(0, str(helper.ROOT))
    try:
        print(json.dumps(readback(), ensure_ascii=False))
    except Exception as error:
        print(json.dumps(helper.safe_error(error, stage="offline-contracts")))
        raise SystemExit(1) from None
