"""Explicit finite public query check; never stores or publishes product facts."""

import json
import sys


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if args == ["--help"]:
        print(
            "Usage: python -m laicai.market.stock_distribution_query_probe --once "
            "(read-only public source; no database, Worker or publication)"
        )
        return 0
    if args != ["--once"]:
        print('{"status":"rejected","reason_code":"STOCK_DISTRIBUTION_QUERY_COMMAND_REQUIRED"}')
        return 2
    transport_error = ()
    try:
        from datetime import UTC, datetime

        from laicai.market.providers.stock_distribution_query_transport import (
            StockDistributionQueryTransportError,
            collect_bounded,
        )
        from laicai.market.stock_distribution_query_contract import admit

        transport_error = StockDistributionQueryTransportError
        batch = admit(collect_bounded(), now=datetime.now(UTC))
        # This is a query receipt summary, not an API publication or permission.
        dates = [record.ex_date for record in batch.records]
        output = {
            "status": "collected",
            "contract": batch.contract,
            "instrument_id": batch.instrument_id,
            "completed_at": batch.completed_at.isoformat(),
            "record_count": len(batch.records),
            "observed_earliest_ex_date": min(dates).isoformat(),
            "observed_latest_ex_date": max(dates).isoformat(),
            "semantic_digest": batch.semantic_digest,
            "receipt_digest": batch.receipt_digest,
            "listing_complete_for_query": True,
            "economic_history_complete": "unverified",
            "server_snapshot_atomicity": "unverified",
            "ttm_coverage": "unverified",
            "ttm_cash_per_share": None,
            "ttm_yield": None,
            "published": False,
        }
    except (Exception, SystemExit) as error:
        if isinstance(error, transport_error) and error.args == (
            "STOCK_DISTRIBUTION_QUERY_CLEANUP_UNCONFIRMED",
        ):
            output = {
                "status": "cleanup_unconfirmed",
                "reason_code": "STOCK_DISTRIBUTION_QUERY_CLEANUP_UNCONFIRMED",
                "child_exit_confirmed": False,
                "published": False,
            }
            pid = error.child_pid
            if type(pid) is int and 0 < pid <= 2**32 - 1:
                output["child_pid"] = pid
            print(json.dumps(output, sort_keys=True))
            return 3
        print('{"status":"failed","reason_code":"STOCK_DISTRIBUTION_QUERY_PROBE_UNAVAILABLE"}')
        return 1
    print(json.dumps(output, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
