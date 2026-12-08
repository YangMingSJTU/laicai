"""Load only the parent's pinned packages in the direct SDK interpreter."""

import contextlib
import os
import site
import sys
from pathlib import Path


def main():
    try:
        if len(sys.argv) != 5:
            return 2
        packages = Path(sys.argv[1])
        if not packages.is_absolute() or packages.name != "site-packages" or not packages.is_dir():
            return 2
        # -I -S excludes user/environment imports and global third-party paths.
        # No database, source configuration or persisted SDK state is inspected.
        with open(os.devnull, "w", encoding="utf-8") as quiet:
            with contextlib.redirect_stdout(quiet), contextlib.redirect_stderr(quiet):
                site.addsitedir(str(packages))
                from laicai.market.providers._baostock_child import main as read_main

        sys.argv[:] = [str(Path(__file__).with_name("_baostock_child.py")), *sys.argv[2:]]
        return read_main()
    except (Exception, SystemExit):
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
