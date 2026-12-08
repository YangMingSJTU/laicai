"""Explicit finite public-source check; never stores data or grants capabilities."""

import json
import sys

from laicai.platform.safe_logging import configure_safe_logging


def main(argv=None):
    try:
        configure_safe_logging()
    except BaseException:
        print('{"status":"failed","reason_code":"STOCK_PROFILE_LOGGING_UNAVAILABLE"}')
        return 1
    args = list(sys.argv[1:] if argv is None else argv)
    if args == ["--help"]:
        print("Usage: python -m laicai.market.stock_profile_probe --once (read-only; no database)")
        return 0
    if args != ["--once"]:
        print('{"status":"rejected","reason_code":"STOCK_PROFILE_COMMAND_REQUIRED"}')
        return 2
    StockProfileTransportError = ()
    FAILURE_EXIT_CODES = {}
    try:
        from datetime import UTC, datetime

        from laicai.market.providers.stock_profile_transport import (
            FAILURE_EXIT_CODES,
            StockProfileTransportError,
            collect_bounded,
        )
        from laicai.market.stock_profile_v3_contract import admit, evidence_digest

        batch = admit(collect_bounded(), now=datetime.now(UTC))
        output = {
            "status": "collected",
            "contract": batch.contract,
            "instrument_id": batch.instrument_id,
            "received_at": batch.received_at.isoformat(),
            "evidence_digest": evidence_digest(batch),
            "source_documents": 7,
            "published": False,
        }
    except (Exception, SystemExit) as error:
        if isinstance(error, StockProfileTransportError) and (
            vars(error).get("code") == "STOCK_PROFILE_CLEANUP_UNCONFIRMED"
        ):
            print('{"status":"unconfirmed","reason_code":"STOCK_PROFILE_CLEANUP_UNCONFIRMED"}')
            return 3
        output = {"status": "failed", "reason_code": "STOCK_PROFILE_PROBE_UNAVAILABLE"}
        if isinstance(error, StockProfileTransportError):
            stage, kind = vars(error).get("source_stage"), vars(error).get("failure_kind")
            if type(stage) is str and type(kind) is str and (stage, kind) in FAILURE_EXIT_CODES:
                output.update(source_stage=stage, failure_kind=kind)
        print(json.dumps(output, sort_keys=True))
        return 1
    print(json.dumps(output, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
