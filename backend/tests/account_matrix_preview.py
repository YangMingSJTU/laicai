"""Provider-free, GET-only factory for the already accepted retained TEST matrix.

Run only on loopback 8033 with the two explicit matrix isolation flags. This
factory never seeds, migrates, starts a Worker or approves a source. Business
history and built assets must already exist and match the retained baseline.
"""

import json

from accept_account_matrix import (
    BASELINE,
    MANIFEST,
    ROOT,
    checked_engine,
    fingerprint,
    validate_manifest,
)
from accept_comparison_ui import read_only_app

from laicai.execution import replay
from laicai.platform.config import Settings


def create_preview():
    directory = ROOT / "frontend" / "dist"
    if not (directory / "index.html").is_file():
        raise RuntimeError("MATRIX_BUILT_ASSETS_REQUIRED")
    settings = Settings(static_dir=directory, market_collection_enabled=False)
    engine = checked_engine(settings)
    try:
        manifest = validate_manifest(json.loads(MANIFEST.read_text(encoding="utf-8")))
        baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
        if replay.digest(baseline) != manifest["fingerprint"] or fingerprint(engine) != baseline:
            raise RuntimeError("MATRIX_RETAINED_DATABASE_CHANGED")
    finally:
        engine.dispose()
    return read_only_app(settings)
