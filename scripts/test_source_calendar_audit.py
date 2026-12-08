"""Offline tests only: no request to any data provider."""

import unittest
from datetime import date, timedelta
from unittest.mock import patch

import source_calendar_audit as audit


def calendar_payload(start: date, end: date) -> bytes:
    base = date(1970, 1, 1) + timedelta(days=7657)
    values = [
        (139, 12),
        (63, 6),
        ((start - base).days, 18),
        ((end - base).days, 18),
        (1, 1),  # Increase run width by one.
        (1, 1),
        (0, 1),
        (7, 3),  # Include the next seven weekdays in this synthetic run.
    ]
    bits = [(value >> shift) & 1 for value, width in values for shift in range(width)]
    bits += [0] * (-len(bits) % 6)
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
    encoded = "".join(
        alphabet[sum(bits[offset + shift] << shift for shift in range(6))]
        for offset in range(0, len(bits), 6)
    )
    return f'var datelist="{encoded}";var KLC_TD_SH=datelist;'.encode()


def sse_notice() -> bytes:
    ranges = [
        "1月1日（星期三）休市，1月2日（星期四）起照常开市。",
        "1月28日（星期二）至2月4日（星期二）休市，2月5日（星期三）起照常开市。",
        "4月4日（星期五）至4月6日（星期日）休市，4月7日（星期一）起照常开市。",
        "5月1日（星期四）至5月5日（星期一）休市，5月6日（星期二）起照常开市。",
        "5月31日（星期六）至6月2日（星期一）休市，6月3日（星期二）起照常开市。",
        "10月1日（星期三）至10月8日（星期三）休市，10月9日（星期四）起照常开市。",
    ]
    rows = "".join(
        f"<p>（{index}）{name}：{period}</p>"
        for index, name, period in zip(
            "一二三四五六", audit.HOLIDAY_NAMES[2025], ranges, strict=True
        )
    )
    return ("<h1>上海证券交易所2025年部分节假日休市安排</h1>" + rows).encode()


class CalendarAuditTests(unittest.TestCase):
    def test_decoder_includes_weekdays_and_skips_weekends(self):
        payload = calendar_payload(date(2025, 1, 2), date(2025, 1, 6))
        self.assertEqual(
            audit.decode_calendar(payload),
            [date(2025, 1, 2), date(2025, 1, 3), date(2025, 1, 6)],
        )

    def test_decoder_rejects_executable_suffix(self):
        payload = calendar_payload(date(2025, 1, 2), date(2025, 1, 3))
        with self.assertRaisesRegex(ValueError, "unexpected_calendar_wrapper"):
            audit.decode_calendar(payload + b"require('fs')")

    def test_decoder_rejects_wrong_format(self):
        with self.assertRaisesRegex(ValueError, "unsupported_calendar_format"):
            audit.decode_calendar(b'var datelist="AAAA";')

    def test_decoder_rejects_truncated_stream(self):
        with self.assertRaisesRegex(ValueError, "truncated"):
            audit.decode_calendar(b'var datelist="LC/";')

    def test_notice_parses_all_six_holidays_and_cross_month_ranges(self):
        closed = audit.parse_sse_notices(sse_notice(), 2025)
        self.assertIn(date(2025, 2, 4), closed)
        self.assertNotIn(date(2025, 2, 5), closed)
        self.assertIn(date(2025, 10, 8), closed)
        result = audit.compare_year([], 2025, closed)
        self.assertEqual(result["expected_sessions"], 243)

    def test_notice_rejects_unknown_year(self):
        with self.assertRaisesRegex(ValueError, "unverified_year"):
            audit.parse_sse_notices(sse_notice(), 2027)

    def test_notice_rejects_partial_or_changed_layout(self):
        payload = sse_notice().replace("（六）".encode(), b"")
        with self.assertRaisesRegex(ValueError, "unexpected_holiday_sections"):
            audit.parse_sse_notices(payload, 2025)

    def test_notice_rejects_unexplained_weekday_gap(self):
        payload = sse_notice().replace("1月2日".encode(), "1月3日".encode())
        with self.assertRaisesRegex(ValueError, "unexplained_resumption_gap"):
            audit.parse_sse_notices(payload, 2025)

    def test_comparison_detects_missing_session_and_working_weekend(self):
        closed = audit.parse_sse_notices(sse_notice(), 2025)
        start = date(2025, 1, 1)
        dates = [
            day
            for offset in range(365)
            if (day := start + timedelta(days=offset)).weekday() < 5 and day not in closed
        ]
        self.assertTrue(audit.compare_year(dates, 2025, closed)["matches_annual_notice"])
        dates.remove(date(2025, 2, 5))
        dates.append(date(2025, 2, 8))
        result = audit.compare_year(dates, 2025, closed)
        self.assertEqual(result["missing_samples"], ["2025-02-05"])
        self.assertEqual(result["unexpected_samples"], ["2025-02-08"])
        self.assertFalse(result["matches_annual_notice"])

    def test_fetch_failure_does_not_enable_production_or_echo_exception(self):
        with patch.object(audit, "fetch", side_effect=OSError("sensitive proxy detail")):
            result = audit.audit()
        self.assertEqual(result["status"], "failed")
        self.assertFalse(result["production_ready"])
        self.assertFalse(result["prices_requested"])
        self.assertNotIn("sensitive", str(result))


if __name__ == "__main__":
    unittest.main()
