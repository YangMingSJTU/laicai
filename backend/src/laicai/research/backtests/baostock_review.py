"""Reviewed, deliberately bounded retrospective ETF experiment; not a live mandate.

See docs/baostock-execution-review.md. Coverage is post-hoc evidence, not a claim
that the 2026 interim report was available during February. No network or DB I/O.
"""

import hashlib
import json

from laicai.market.baostock_review import CALENDAR_EVIDENCE_HASH, SOURCE_EVIDENCE_HASH

START_DATE = "2026-02-02"
END_DATE = "2026-06-30"
WARMUP_DATE = "2026-01-05"
DECISION_DELAY = 180
INTERIM_URL = (
    "https://www.sse.com.cn/disclosure/fund/announcement/c/new/2026-08-29/510300_20260829_2Q86.pdf"
)
RULES_URL = (
    "https://www.sse.com.cn/lawandrules/sselawsrules2025/repeal/rules/c/10824490/"
    "files/dcbe58edb194451d93f19b1f7dd8fb4c.docx"
)
PUBLIC_REFS = (
    "https://www.baostock.com/mainContent?file=stockKData.md",
    RULES_URL,
    "https://www.sse.com.cn/disclosure/fund/announcement/c/new/2025-11-24/510300_20251124_ZZ6T.pdf",
    "https://www.sse.com.cn/assortment/fund/etf/question/c/c_20240118_5734755.shtml",
    "https://www.sse.com.cn/disclosure/announcement/general/c/c_20251222_10802507.shtml",
    INTERIM_URL,
    "docs/baostock-execution-review.md",
)

EVIDENCE = {
    "kind": "baostock-510300-retrospective-h1-2026/v1",
    "instrument_id": "XSHG:510300",
    "interval": [START_DATE, END_DATE],
    "warmup_start": WARMUP_DATE,
    "price_source_review": SOURCE_EVIDENCE_HASH,
    "calendar_review": CALENDAR_EVIDENCE_HASH,
    "rule_document_sha256": "7aa2319f6dcf597be1e86b3b69d7c2ad0e6acb2a5d0cc6be48a01af602fded40",
    "prospectus_2025_sha256": "187c5b55642435732d4d1a09802d5434bc547b5569763ca9207102bd60caa60d",
    "interim_sha256": "c58a800bd564014e2d49826a0e9ccd965fdee8333a37f138e41442ad71dfe0ad",
    "action_coverage": "post-hoc interim sections 4.7, 6.4.11, 9, 10.8; no events in interval",
    "action_review_received_at": "2026-10-11T08:54:32+00:00",
    "calendar_known_by": "2025-12-23T00:00:00+08:00",
    "availability_policy": "assume_after_close",
    "decision_delay_minutes": DECISION_DELAY,
    "execution_model": "next daily open proxy at 09:30; not proof of actual auction fill",
    "price_limit_policy": (
        "block both sides at or beyond rounded 10 percent limits including slippage"
    ),
    "rules": {
        "currency": "CNY",
        "lot_size": "100",
        "tick_size": "0.001",
        "max_order_quantity": "1000000",
        "buy_fee_rate": "0.0003",
        "sell_fee_rate": "0.0003",
        "minimum_fee": "5",
        "buy_tax_rate": "0",
        "sell_tax_rate": "0",
        "slippage_bps": "5",
        "money_quantum": "0.01",
        "participation": "0.01",
        "cash_buffer": "100",
        "cutoff_minutes": 15,
    },
    "cost_policy": (
        "all fees, taxes, slippage, participation, buffer and cutoff are research assumptions"
    ),
    "scope": "personal local historical research only; no hosting or redistribution approval",
    "forward_permission": False,
    "public_refs": list(PUBLIC_REFS),
}
EVIDENCE_HASH = hashlib.sha256(
    json.dumps(EVIDENCE, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
).hexdigest()
