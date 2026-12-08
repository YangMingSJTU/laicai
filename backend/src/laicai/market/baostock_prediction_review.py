"""Independent, bounded local-direction use review; no IO or trading approval.

The four official responses were freshly received on 2026-10-25. Their byte
hashes happen to match the earlier review; these are not inherited daily-bar or
historical-execution permissions. The marketplace/API scope ambiguity remains
recorded, rather than being described as a new provider authorization letter.
"""

import hashlib
import json
from dataclasses import asdict, dataclass

from laicai.market.baostock_review import SOURCE_EVIDENCE_HASH, SOURCE_ID

REVIEWED_AT = "2026-10-25T06:01:02.601608+00:00"
INSTRUMENT_ID = "XSHG:510300"
COVERED_YEAR = 2026
PURPOSE = "personal_local_direction_research"
REVIEW_REFERENCE = "docs/baostock-prediction-use-review-20261025.md"


@dataclass(frozen=True)
class DocumentReceipt:
    name: str
    method: str
    url: str
    byte_length: int
    sha256: str
    received_at: str


DOCUMENTS = (
    DocumentReceipt(
        "home.md",
        "POST",
        "https://www.baostock.com/helpdocs/api/markdown/home.md",
        10167,
        "6a931ebea4ff858c46cf89e6c8f448b755cceab10071a35265b576ff09545884",
        "2026-10-25T05:59:17.012280+00:00",
    ),
    DocumentReceipt(
        "DailyUpdates.md",
        "POST",
        "https://www.baostock.com/helpdocs/api/markdown/DailyUpdates.md",
        15120,
        "ddb5f1e153c44ab0e76cebd4506ff0075def6d8884c7fd1d2cd523e2f75a70c8",
        "2026-10-25T05:59:17.188576+00:00",
    ),
    DocumentReceipt(
        "agreement",
        "GET",
        "https://www.baostock.com/articleMall/api/contract?contract_status=1&contract_type=1",
        17011,
        "71bd9741c9fe4617f3370bbcb546330865218986b549ccab5764f5a43ba023fb",
        "2026-10-25T05:59:17.340383+00:00",
    ),
    DocumentReceipt(
        "disclaimer",
        "GET",
        "https://www.baostock.com/articleMall/api/contract?contract_status=1&contract_type=5",
        2542,
        "4172ee9f39f0e33f12be4e84d319fa066a5b48655aa1ea572f6ce905159e9d13",
        "2026-10-25T05:59:17.509210+00:00",
    ),
)


def review_payload():
    """Return a fresh JSON-native description, never an input approval endpoint."""
    return {
        "contract": "baostock-local-prediction-use-review/v1",
        "reviewed_at": REVIEWED_AT,
        "source_id": SOURCE_ID,
        "source_evidence_hash": SOURCE_EVIDENCE_HASH,
        "instrument_id": INSTRUMENT_ID,
        "calendar_year": COVERED_YEAR,
        "purpose": PURPOSE,
        "documents": [asdict(item) for item in DOCUMENTS],
        "scope": {
            "personal_local_only": True,
            "direction_research": True,
            "public_hosting": False,
            "redistribution": False,
            "derived_export": False,
            "commercial_use": False,
            "order_submission": False,
            "simulation": False,
        },
        "basis": (
            "Official API local storage/analysis and ETF moving-average analysis; "
            "existing private user scope."
        ),
        "remaining_ambiguity": (
            "Marketplace content/derivative terms do not expressly resolve anonymous API "
            "numerical local analysis."
        ),
        "official_authorization_letter": False,
    }


REVIEW_EVIDENCE_HASH = hashlib.sha256(
    json.dumps(review_payload(), sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
).hexdigest()
