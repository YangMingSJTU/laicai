"""Start only this checkout, without editable/user startup or credentials."""

import contextlib
import math
import os
import sys
import threading
import time
from pathlib import Path


def _start_watchdog(deadline):
    if type(deadline) not in (int, float) or not math.isfinite(deadline):
        raise ValueError
    remaining = deadline - time.monotonic()
    if not 0 < remaining <= 50:
        raise ValueError
    watchdog = threading.Timer(remaining, os._exit, args=(124,))
    watchdog.daemon = True
    watchdog.start()
    # Intentionally never cancelled: it covers import, network close and final
    # stdout flush. The executable exits directly, avoiding interpreter hooks.


def main():
    try:
        if len(sys.argv) != 3:
            raise ValueError
        deadline = float(sys.argv[2])
        _start_watchdog(deadline)
        packages = Path(sys.argv[1])
        if not packages.is_absolute() or packages.name != "site-packages" or not packages.is_dir():
            raise ValueError
        sys.path.insert(0, str(packages))
        sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
        with open(os.devnull, "w", encoding="utf-8") as quiet:
            with contextlib.redirect_stdout(quiet), contextlib.redirect_stderr(quiet):
                from laicai.market.providers._moutai_announcement_child import main as collect_main
        sys.argv[:] = [str(Path(__file__).with_name("_moutai_announcement_child.py"))]
        return collect_main(deadline=deadline)
    except (Exception, KeyboardInterrupt, SystemExit):
        sys.stdout.write('{"error":"MOUTAI_ANNOUNCEMENT_COLLECTION_FAILED"}')
        sys.stdout.flush()
        return 1


if __name__ == "__main__":
    status = main()
    sys.stdout.flush()
    os._exit(status)
