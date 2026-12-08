"""Explicit once-only real SSE50 daily collection. No store/permissions are changed."""

import argparse
import json
import sys
from pathlib import Path

from laicai.market.opportunities_baostock import collect


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--review-id", required=True)
    parser.add_argument("--run", action="store_true")
    args = parser.parse_args(argv)
    if not args.run:
        print('{"status":"inert","requires":"--run"}')
        return 0
    try:
        result = collect(args.output, args.review_id)
        print(json.dumps(result, sort_keys=True), flush=True)
        return 0 if result["status"] == "collected" else 2
    except Exception:
        print(
            '{"status":"unconfirmed","reason_code":"BAOSTOCK_OPERATION_UNCONFIRMED"}',
            file=sys.stderr,
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
