"""Seal an isolated local quote relay environment; never installs or starts it."""

import argparse
import hashlib
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

_RETAINED = []


def selection(provider, symbols, candidate_selection=None):
    """Choose an explicit contract before any environment observation or write."""
    if provider not in {None, "efinance", "tencent"}:
        raise ValueError("Unsupported explicit provider")
    spec = importlib.util.spec_from_file_location(
        "laicai_prepared_quote_relay", Path(__file__).with_name("efinance_monitor_relay.py")
    )
    relay = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(relay)
    expanded = provider == "tencent" and symbols != relay.SYMBOLS
    symbols = relay.admit_symbols(symbols, expanded=expanded)
    if candidate_selection is not None:
        if provider != "tencent" or expanded:
            raise ValueError("Dynamic selection requires the original Tencent quota anchor")
        relay.candidate_reference(candidate_selection)
    contract = (
        relay.DYNAMIC_CONFIG
        if candidate_selection is not None
        else relay.EXPANDED_CONFIG
        if expanded
        else "monitor-efinance-relay-config/v1"
        if provider is None
        else "monitor-local-quote-relay-config/v2"
    )
    return provider or "efinance", contract, symbols


def prepare(python, port, symbols, proxy, provider=None, candidate_selection=None):
    from laicai.market import monitor_runtime as runtime
    from laicai.platform import local_control as control

    python = control._unlinked(python.absolute())
    selected, contract, symbols = selection(provider, symbols, candidate_selection)
    runtime.require(python.name.lower() == "python.exe" and python.parent.name == "Scripts")
    environment = python.parent.parent
    runtime.require(environment != Path(sys.prefix).resolve())
    parent = Path(os.environ["LOCALAPPDATA"]) / "LaicaiMonitorSources"
    control._private(parent, create=not parent.exists())
    output = control._private(parent / uuid4().hex, create=True)
    control._write(
        output / "intent.json",
        {
            "contract": "efinance-environment-preparation/v1",
            "status": "outcome_unconfirmed",
            "python": str(python),
            "provider": selected,
            "relay_contract": contract,
            "symbols": symbols,
            "recorded_at": control.now(),
        },
    )
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.upper().startswith(("PG", "LAICAI_"))
    }
    fields = (
        "'efinance_origin':importlib.util.find_spec('efinance').origin,"
        "'efinance_version':importlib.metadata.version('efinance')"
        if selected == "efinance"
        else "'provider':'tencent'"
    )
    probe = (
        "import importlib.metadata,importlib.util,json,os,sys,sysconfig;"
        "print(json.dumps({'prefix':sys.prefix,'base_python':sys._base_executable,"
        "'version':list(sys.version_info[:2]),'purelib':sysconfig.get_path('purelib'),"
        + fields
        + "}))"
    )
    child = subprocess.Popen(
        [str(python), "-I", "-B", "-c", probe],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    try:
        stdout, stderr = child.communicate(timeout=15)
    except BaseException:
        _RETAINED.append(child)
        raise
    runtime.require(child.returncode == 0 and not stderr and len(stdout) < 8192)
    metadata = json.loads(stdout)
    runtime.require(Path(metadata["prefix"]).resolve() == environment.resolve())
    runtime.require(metadata["version"] == [3, 12])
    purelib = Path(metadata["purelib"]).resolve()
    runtime.require(purelib.is_relative_to(environment))
    if selected == "efinance":
        origin = Path(metadata["efinance_origin"]).resolve()
        runtime.require(metadata["efinance_version"] == "0.5.9" and origin.is_relative_to(purelib))
    runtime.require((environment / "pyvenv.cfg").is_file())
    control._write(output / "interpreter-observation.json", metadata | {"original_exit": 0})
    files = runtime.environment_catalog(environment)
    total = sum((environment / name).stat().st_size for name in files)
    manifest = {
        "contract": "monitor-relay-environment/v1",
        "python": str(python),
        "base_python": metadata["base_python"],
        "base_python_sha256": runtime.file_sha(metadata["base_python"]),
        "files": files,
    }
    raw = json.dumps(manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    runtime.require(len(raw) <= 2 * 1024 * 1024)
    manifest_path = output / "environment.json"
    with manifest_path.open("xb") as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    script = control.REPO / "scripts/efinance_monitor_relay.py"
    config = {
        "contract": contract,
        "port": port,
        "python": str(python),
        "script": str(script),
        "script_sha256": runtime.file_sha(script),
        "environment_manifest": str(manifest_path),
        "environment_manifest_sha256": hashlib.sha256(raw).hexdigest(),
        "symbols": symbols,
        "outbound_proxy": proxy,
    }
    if provider is not None:
        config["provider"] = selected
    if candidate_selection is not None:
        config["candidate_selection"] = dict(candidate_selection)
    # Actual startup repeats admission with the new profile's original ports.
    runtime.admit_relay(config, {"local_port": 8062, "public_port": 8060, "pg_port": 15434})
    control._write(output / "relay-config.json", config)
    control._write(
        output / "prepared.json",
        {
            "contract": "efinance-environment-prepared/v1",
            "status": "prepared",
            "file_count": len(files),
            "total_bytes": total,
            "manifest_sha256": config["environment_manifest_sha256"],
        },
    )
    return output / "relay-config.json"


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--python", type=Path)
    parser.add_argument("--port", type=int, default=8063)
    parser.add_argument("--symbols", nargs="+", default=["1.600519", "1.510300"])
    parser.add_argument("--outbound-proxy")
    parser.add_argument("--provider", choices=["efinance", "tencent"])
    parser.add_argument("--candidate-selection-root", type=Path)
    parser.add_argument("--candidate-selection-config-sha256")
    args = parser.parse_args()
    if not args.run:
        parser.print_help()
        return 0
    if args.python is None:
        parser.error("--python is required")
    if (args.candidate_selection_root is None) != (args.candidate_selection_config_sha256 is None):
        parser.error("Both candidate selection root and configuration SHA256 are required")
    try:
        reference = (
            None
            if args.candidate_selection_root is None
            else {
                "root": str(args.candidate_selection_root.absolute()),
                "config_sha256": args.candidate_selection_config_sha256,
            }
        )
        output = prepare(
            args.python, args.port, args.symbols, args.outbound_proxy, args.provider, reference
        )
        print(json.dumps({"status": "prepared", "relay_config": str(output)}), flush=True)
        return 0
    except Exception:
        print('{"status":"unconfirmed","code":"EFINANCE_ENVIRONMENT_UNCONFIRMED"}')
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
