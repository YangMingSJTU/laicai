"""Reviewed evidence allowlists. Connectivity alone never approves a provider.

Only populate these maps after a source audit demonstrates the required capability.
There is intentionally no environment variable or public API to bypass this gate.
"""

from laicai.market.baostock_prediction_review import (
    SOURCE_EVIDENCE_HASH as PREDICTION_SOURCE_EVIDENCE_HASH,
)
from laicai.market.baostock_prediction_review import (
    SOURCE_ID as PREDICTION_SOURCE_ID,
)
from laicai.market.baostock_review import (
    CALENDAR_EVIDENCE_HASH,
    CALENDAR_ID,
    SOURCE_EVIDENCE_HASH,
    SOURCE_ID,
)

REAL_SOURCE_APPROVALS: dict[str, str] = {SOURCE_ID: SOURCE_EVIDENCE_HASH}
REAL_CALENDAR_APPROVALS: dict[str, str] = {CALENDAR_ID: CALENDAR_EVIDENCE_HASH}
# Independent 2026-10-25 local-direction review, not inherited daily/backtest use.
# This exact pair is necessary; the prediction use-review resolver additionally
# freezes and verifies the independent review, subject, year and generation time.
# Exact existing bar seals remain unchanged.
# This grants neither derived export nor readiness/account/trading authority.
REAL_PREDICTION_APPROVALS: dict[str, str] = {
    PREDICTION_SOURCE_ID: PREDICTION_SOURCE_EVIDENCE_HASH,
}
