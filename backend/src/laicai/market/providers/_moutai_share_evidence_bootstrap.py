"""Install the absolute watchdog, then initialize and verify the real venv."""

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


def _activate_venv(prefix, packages):
    """Standard site reads pyvenv.cfg; inserting site-packages is not equivalent."""
    if (
        not prefix.is_absolute()
        or not packages.is_absolute()
        or not (prefix / "pyvenv.cfg").is_file()
        or Path(sys.executable).absolute().parent.parent.resolve() != prefix
        or not packages.is_dir()
        or not packages.is_relative_to(prefix)
    ):
        raise ValueError
    import site

    site.main()
    import importlib.util
    import sysconfig

    if (
        Path(sys.prefix).resolve() != prefix
        or Path(sys.exec_prefix).resolve() != prefix
        or Path(sys.base_prefix).resolve() == prefix
        or Path(sysconfig.get_path("purelib")).resolve() != packages
    ):
        raise ValueError
    for name in ("pydantic", "pypdf"):
        spec = importlib.util.find_spec(name)
        if (
            spec is None
            or spec.origin is None
            or not Path(spec.origin).resolve().is_relative_to(packages)
        ):
            raise ValueError


def main():
    try:
        if len(sys.argv) != 4:
            raise ValueError
        deadline = float(sys.argv[3])
        _start_watchdog(deadline)
        prefix, packages = Path(sys.argv[1]), Path(sys.argv[2])
        with open(os.devnull, "w", encoding="utf-8") as quiet:
            with contextlib.redirect_stdout(quiet), contextlib.redirect_stderr(quiet):
                _activate_venv(prefix, packages)
                sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
                from laicai.market.providers._moutai_share_evidence_child import (
                    main as collect_main,
                )
        sys.argv[:] = [str(Path(__file__).with_name("_moutai_share_evidence_child.py"))]
        return collect_main(deadline=deadline)
    except (Exception, KeyboardInterrupt, SystemExit):
        sys.stdout.write('{"error":"MOUTAI_SHARE_EVIDENCE_COLLECTION_FAILED"}')
        sys.stdout.flush()
        return 1


if __name__ == "__main__":
    status = main()
    sys.stdout.flush()
    os._exit(status)
