"""Explicit capture/prepare for one owned monitor static revision; never activates it."""

import argparse
import contextlib
import importlib
import importlib.util
import json
import sys
from pathlib import Path


def implementation():
    try:
        return importlib.import_module("laicai.market.monitor_static_deployment")
    except ModuleNotFoundError as error:
        if error.name != "laicai.market.monitor_static_deployment":
            raise
    # The frozen helper may capture an old live runtime BEFORE replacing its
    # backend. Use the already installed original package/control dependencies,
    # loading only this helper's fixed sibling source, without sys.path hacks.
    path = (
        Path(__file__).resolve().parents[1]
        / "backend/src/laicai/market/monitor_static_deployment.py"
    )
    spec = importlib.util.spec_from_file_location("laicai_static_revision_reviewer", path)
    if spec is None or spec.loader is None:
        raise ValueError
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("operation", choices=("capture", "prepare", "check"))
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--predecessor", required=True)
    parser.add_argument("--predecessor-sha", required=True)
    parser.add_argument("--review-id")
    parser.add_argument("--review-sha")
    parser.add_argument("--static-dir", type=Path)
    args = parser.parse_args(argv)
    if args.operation != "capture" and not (args.review_id and args.review_sha):
        parser.error("Explicit original review identity is required")
    if args.operation == "prepare" and args.static_dir is None:
        parser.error("A new normal static build is required")
    # Imported libraries do not get a channel for arbitrary exception/DSN text.
    try:
        with contextlib.redirect_stdout(None), contextlib.redirect_stderr(None):
            module = implementation()
            if args.operation == "capture":
                result = module.capture_predecessor(
                    args.root, args.predecessor, args.predecessor_sha
                )
            elif args.operation == "check":
                previous = module._predecessor(
                    args.root,
                    {"deployment_id": args.predecessor, "deployment_sha256": args.predecessor_sha},
                )
                module._review(
                    previous, {"review_id": args.review_id, "review_sha256": args.review_sha}
                )
                result = {"status": "review_verified"}
            else:
                binding = module.prepare_static(
                    args.root,
                    args.predecessor,
                    args.predecessor_sha,
                    args.static_dir,
                    review_id=args.review_id,
                    review_seal=args.review_sha,
                )
                result = {
                    "status": "prepared",
                    "deployment_id": binding.deployment_id,
                    "deployment_sha256": binding.deployment_seal,
                }
        print(json.dumps(result, ensure_ascii=True, allow_nan=False, sort_keys=True))
        return 0
    except Exception:
        print("MONITOR_STATIC_REVISION_UNCONFIRMED", file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
