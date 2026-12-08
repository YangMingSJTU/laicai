"""Reuse restore fingerprinting without making the repository root importable."""

from pathlib import Path
from runpy import run_path

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "verify_restore.py"
fingerprint = run_path(str(_SCRIPT), run_name="laicai_restore_verification")["fingerprint"]
