"""Explicit same-store schema/relay revision; migration requires --run."""

import argparse
import contextlib
import importlib
import importlib.util
import json
import sys
from pathlib import Path


def implementation():
    try:
        return importlib.import_module("laicai.market.monitor_schema_deployment")
    except ModuleNotFoundError as error:
        if error.name != "laicai.market.monitor_schema_deployment":
            raise
    # Read the old live version with its original installed control libraries.
    # Only capture/check are meaningful until the new files are installed.
    path = (
        Path(__file__).resolve().parents[1]
        / "backend/src/laicai/market/monitor_schema_deployment.py"
    )
    spec = importlib.util.spec_from_file_location("laicai_schema_revision_reviewer", path)
    if spec is None or spec.loader is None:
        raise ValueError
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("operation", choices=("capture", "check", "migrate", "prepare"))
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--predecessor", required=True)
    parser.add_argument("--predecessor-sha", required=True)
    parser.add_argument("--review-id")
    parser.add_argument("--review-sha")
    parser.add_argument("--migration-id")
    parser.add_argument("--migration-sha")
    parser.add_argument("--relay-config", type=Path)
    parser.add_argument("--static-dir", type=Path)
    parser.add_argument("--run", action="store_true")
    args = parser.parse_args(argv)
    if args.operation != "capture" and not (args.review_id and args.review_sha):
        parser.error("Explicit predecessor review is required")
    if args.operation == "migrate" and not args.run:
        parser.error("Migration requires explicit --run after normal original stop")
    if args.run and args.operation != "migrate":
        parser.error("--run is only valid for migration")
    if args.operation == "prepare" and not (
        args.migration_id and args.migration_sha and args.relay_config and args.static_dir
    ):
        parser.error("Explicit migration, relay and static approval are required")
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
                    {"deployment_id": args.predecessor, "deployment_sha256": args.predecessor_sha},
                )
                module.static._review(
                    previous, {"review_id": args.review_id, "review_sha256": args.review_sha}
                )
                result = {"status": "review_verified"}
            elif args.operation == "migrate":
                from laicai.market.monitor_schema_migration import migrate

                result = migrate(
                    args.root,
                    args.predecessor,
                    args.predecessor_sha,
                    review_id=args.review_id,
                    review_seal=args.review_sha,
                )
            else:
                binding = module.prepare_upgrade(
                    args.root,
                    args.predecessor,
                    args.predecessor_sha,
                    module.control._read(args.relay_config)[0],
                    args.static_dir,
                    review_id=args.review_id,
                    review_seal=args.review_sha,
                    migration_id=args.migration_id,
                    migration_seal=args.migration_sha,
                )
                result = {
                    "status": "prepared",
                    "deployment_id": binding.deployment_id,
                    "deployment_sha256": binding.deployment_seal,
                }
        print(json.dumps(result, ensure_ascii=True, allow_nan=False, sort_keys=True))
        return 0
    except Exception:
        print("MONITOR_SCHEMA_REVISION_UNCONFIRMED", file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
