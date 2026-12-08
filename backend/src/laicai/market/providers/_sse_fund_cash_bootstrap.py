"""Load this checkout in the original base interpreter without editable startup."""

import contextlib
import importlib.util
import os
import sys
from pathlib import Path


def _admit_guard(raw_handle, anchor):
    """Only stdlib executes before the inherited source-lifetime proof is checked."""
    path = Path(__file__).with_name("_fund_cash_process_guard.py")
    spec = importlib.util.spec_from_file_location("_laicai_cash_guard_bootstrap", path)
    if spec is None or spec.loader is None:
        raise ValueError
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    # No close/unlock/with: the raw inherited handle stays open until OS exit.
    return module.admit_inherited(raw_handle, anchor)


def _load_main(packages):
    packages = Path(packages)
    if not packages.is_absolute() or packages.name != "site-packages" or not packages.is_dir():
        raise ValueError
    # -I -S excludes environmental/user startup; never execute editable .pth code.
    sys.path.insert(0, str(packages))
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
    with open(os.devnull, "w", encoding="utf-8") as quiet:
        with contextlib.redirect_stdout(quiet), contextlib.redirect_stderr(quiet):
            from laicai.market.providers._sse_fund_cash_child import main
    return main


def main():
    try:
        if len(sys.argv) not in {2, 4}:
            raise ValueError
        if len(sys.argv) == 4:
            _admit_guard(sys.argv[2], sys.argv[3])
        read_main = _load_main(sys.argv[1])
        sys.argv[:] = [str(Path(__file__).with_name("_sse_fund_cash_child.py"))]
        return read_main()
    except (Exception, KeyboardInterrupt, SystemExit):
        sys.stdout.write('{"error":"FUND_CASH_COLLECTION_FAILED"}')
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
