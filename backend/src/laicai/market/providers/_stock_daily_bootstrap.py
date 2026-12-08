"""Fixed SDK entry under the base interpreter, without executable .pth files."""

import contextlib
import os
import sys
from pathlib import Path


def main():
    try:
        if len(sys.argv) != 4:
            return 2
        packages = Path(sys.argv[1])
        if not packages.is_absolute() or packages.name != "site-packages" or not packages.is_dir():
            return 2
        # -I -S excludes environment/user startup. Load only the parent's pinned
        # package directory and this fixed checkout, not arbitrary .pth programs.
        sys.path.insert(0, str(packages))
        sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
        with open(os.devnull, "w", encoding="utf-8") as quiet:
            with contextlib.redirect_stdout(quiet), contextlib.redirect_stderr(quiet):
                from laicai.market.providers._stock_daily_child import main as child_main
        sys.argv[:] = [str(Path(__file__).with_name("_stock_daily_child.py")), *sys.argv[2:]]
        return child_main()
    except (Exception, KeyboardInterrupt, SystemExit):
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
