"""Single bounded public-data child; no inherited DB credentials or grandchildren."""

import json
import re
import sys

from laicai.market.providers.sse_profiles import ProfileCollectionRejected, collect


def main():
    try:
        sys.stdout.write(collect().model_dump_json())
    except ProfileCollectionRejected as error:
        code = str(error)
        if re.fullmatch(r"PROFILE_[A-Z_]{1,80}", code) is None:
            code = "PROFILE_COLLECTION_FAILED"
        sys.stdout.write(json.dumps({"error": code}))
        return 1
    except Exception:
        sys.stdout.write('{"error":"PROFILE_COLLECTION_FAILED"}')
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
