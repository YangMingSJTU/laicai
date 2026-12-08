"""Load the current pinned environment in a direct, non-launcher interpreter."""

import contextlib
import os
import sys
from pathlib import Path


def main():
    try:
        if len(sys.argv) != 2:
            return 2
        packages = Path(sys.argv[1])
        if not packages.is_absolute() or packages.name != "site-packages" or not packages.is_dir():
            return 2
        # -I -S excludes user/environment startup. Do not execute editable .pth
        # programs: load the parent's packages and THIS checkout's fixed src.
        sys.path.insert(0, str(packages))
        sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
        with open(os.devnull, "w", encoding="utf-8") as quiet:
            with contextlib.redirect_stdout(quiet), contextlib.redirect_stderr(quiet):
                from laicai.market.providers._stock_profiles_child import main as read_main

        sys.argv[:] = [str(Path(__file__).with_name("_stock_profiles_child.py"))]
        return read_main()
    except (Exception, KeyboardInterrupt, SystemExit):
        # Stable wire value also pinned by SOURCE_EXIT_CODES in the parent.
        return 61


if __name__ == "__main__":
    raise SystemExit(main())
