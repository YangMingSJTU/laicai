"""Offline probe contract checks. Run: python scripts/test_probe_market_source.py.

Only synthetic payloads are used; these tests never request market data.
"""

import json
import runpy
import unittest
from datetime import date
from pathlib import Path

PROBE = runpy.run_path(str(Path(__file__).with_name("probe-market-source.py")))
INSPECT_PAYLOAD = PROBE["inspect_payload"]


class MarketSourceProbeTests(unittest.TestCase):
    def setUp(self):
        self.start = date(2026, 9, 1)
        self.end = date(2026, 9, 16)
        self.row = "2026-09-15,1.0,1.1,1.2,0.9,100,110,3,1,0.1,2"

    def payload(self, rows=None, code="510300"):
        return {"rc": 0, "data": {"code": code, "klines": [self.row] if rows is None else rows}}

    def inspect(self, payload):
        return INSPECT_PAYLOAD(json.dumps(payload).encode("utf-8"), self.start, self.end)

    def test_accepts_valid_synthetic_bar_and_returns_only_metadata(self):
        self.assertEqual(
            self.inspect(self.payload()),
            {
                "row_count": 1,
                "first_trading_date": "2026-09-15",
                "last_trading_date": "2026-09-15",
                "field_counts": [11],
                "schema_status": "structurally_valid_only",
            },
        )

    def test_rejects_api_error(self):
        with self.assertRaisesRegex(ValueError, "^unexpected_api_status$"):
            self.inspect({"rc": 1})

    def test_rejects_wrong_instrument(self):
        with self.assertRaisesRegex(ValueError, "^missing_or_mismatched_instrument$"):
            self.inspect(self.payload(code="wrong"))

    def test_rejects_empty_records(self):
        with self.assertRaisesRegex(ValueError, "^empty_or_missing_bars$"):
            self.inspect(self.payload(rows=[]))

    def test_rejects_duplicate_dates(self):
        with self.assertRaisesRegex(ValueError, "^duplicate_or_unordered_dates$"):
            self.inspect(self.payload(rows=[self.row, self.row]))

    def test_rejects_invalid_ohlc_order(self):
        with self.assertRaisesRegex(ValueError, "^invalid_ohlc_order$"):
            self.inspect(self.payload(rows=[self.row.replace("1.2", "0.5")]))

    def test_rejects_nonfinite_values(self):
        with self.assertRaisesRegex(ValueError, "^nonfinite_value$"):
            self.inspect(self.payload(rows=[self.row.replace("1.2", "NaN")]))

    def test_rejects_out_of_range_date(self):
        with self.assertRaisesRegex(ValueError, "^out_of_range_bar$"):
            self.inspect(self.payload(rows=[self.row.replace("2026-09-15", "2026-10-15")]))

    def test_rejects_wrong_field_count(self):
        with self.assertRaisesRegex(ValueError, "^unexpected_field_count$"):
            self.inspect(self.payload(rows=["bad"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
