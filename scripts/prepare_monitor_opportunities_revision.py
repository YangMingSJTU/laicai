"""Explicit opportunity revision capture/check/prepare; never activates a Task."""

import argparse
import contextlib
import importlib
import importlib.util
import json
import sys
from pathlib import Path


def implementation():
    try:
        return importlib.import_module("laicai.market.monitor_opportunities_deployment")
    except ModuleNotFoundError as error:
        if error.name != "laicai.market.monitor_opportunities_deployment":
            raise
    # Capture runs before replacement, using original installed dependencies.
    path = (
        Path(__file__).resolve().parents[1]
        / "backend/src/laicai/market/monitor_opportunities_deployment.py"
    )
    spec = importlib.util.spec_from_file_location("laicai_opportunities_revision_reviewer", path)
    if spec is None or spec.loader is None:
        raise ValueError
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("operation", choices=("capture", "check", "prepare"))
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--predecessor", required=True)
    parser.add_argument("--predecessor-sha", required=True)
    parser.add_argument("--review-id")
    parser.add_argument("--review-sha")
    parser.add_argument("--relay-config", type=Path)
    parser.add_argument("--static-dir", type=Path)
    parser.add_argument("--opportunities-root", type=Path)
    parser.add_argument("--opportunities-config-sha")
    parser.add_argument("--review-note")
    args = parser.parse_args(argv)
    if args.operation != "capture" and not (args.review_id and args.review_sha):
        parser.error("Explicit original predecessor review is required")
    if args.operation == "prepare" and not (
        args.relay_config
        and args.static_dir
        and args.opportunities_root
        and args.opportunities_config_sha
    ):
        parser.error("Explicit relay, static and opportunity configuration approval is required")
    try:
        with contextlib.redirect_stdout(None), contextlib.redirect_stderr(None):
            module = implementation()
            if args.operation == "capture":
                result = module.capture_predecessor(
                    args.root, args.predecessor, args.predecessor_sha
                )
            elif args.operation == "check":
                previous = module._previous(
                    args.root,
                    {
                        "deployment_id": args.predecessor,
                        "deployment_sha256": args.predecessor_sha,
                    },
                )
                module.static._review(
                    previous,
                    {
                        "review_id": args.review_id,
                        "review_sha256": args.review_sha,
                    },
                )
                result = {"status": "review_verified"}
            else:
                binding = module.prepare_opportunities(
                    args.root,
                    args.predecessor,
                    args.predecessor_sha,
                    module.control._read(args.relay_config)[0],
                    args.static_dir,
                    {
                        "root": str(args.opportunities_root),
                        "config_sha256": args.opportunities_config_sha,
                    },
                    review_id=args.review_id,
                    review_seal=args.review_sha,
                    review_note=args.review_note,
                )
                result = {
                    "status": "prepared",
                    "deployment_id": binding.deployment_id,
                    "deployment_sha256": binding.deployment_seal,
                }
        print(json.dumps(result, ensure_ascii=True, allow_nan=False, sort_keys=True))
        return 0
    except Exception:
        print("MONITOR_OPPORTUNITIES_REVISION_UNCONFIRMED", file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
