"""Pure bounded parsing of reviewed 600519 source responses; no source access."""

import hashlib
import json
import re
from datetime import date, datetime, timedelta

from laicai.market.stock_profile_v3_contract import (
    SOURCE_CODE,
    SSE_REQUEST_URLS,
    ZONE,
    StockCompany,
    StockDistribution,
    StockDistributions,
    StockEvidence,
    StockFinancials,
    StockIndustry,
    StockNumber,
    StockProfileBatch,
    StockProfileRejected,
    StockQuote,
    StockShares,
    admit,
)

DOCUMENT_KEYS = frozenset(
    {"company", "shares", "distributions", "basic", "quote", "profit", "industry"}
)
SSE_SQL_IDS = {
    "company": "COMMON_SSE_CP_GPJCTPZ_GPLB_GPGK_GSGK_C",
    "shares": "COMMON_SSE_CP_GPJCTPZ_GPLB_GPGK_GBJG_C",
    "distributions": "COMMON_SSE_CP_GPJCTPZ_GPLB_LRFP_FH_L",
}
SDK_FIELDS = {
    "basic": ("code", "code_name", "ipoDate", "outDate", "type", "status"),
    "industry": ("updateDate", "code", "code_name", "industry", "industryClassification"),
    "quote": (
        "date",
        "code",
        "open",
        "high",
        "low",
        "close",
        "volume",
        "amount",
        "adjustflag",
        "turn",
        "tradestatus",
        "pctChg",
        "peTTM",
        "pbMRQ",
        "psTTM",
        "pcfNcfTTM",
        "isST",
    ),
    "profit": (
        "code",
        "pubDate",
        "statDate",
        "roeAvg",
        "npMargin",
        "gpMargin",
        "netProfit",
        "epsTTM",
        "MBRevenue",
        "totalShare",
        "liqaShare",
    ),
}
MAX_SSE_BYTES = 256 * 1024
MAX_SDK_ROWS = 32
SDK_URLS = {
    "basic": "https://www.baostock.com/mainContent?file=stockBasic.md",
    "quote": "https://www.baostock.com/mainContent?file=stockKData.md",
    "profit": "https://www.baostock.com/mainContent?file=pythonAPI.md",
    "industry": "https://www.baostock.com/mainContent?file=stockIndustry.md",
}


def _day(value, *, compact=False):
    if not isinstance(value, str):
        raise ValueError
    if compact:
        if not re.fullmatch(r"\d{8}", value):
            raise ValueError
        return datetime.strptime(value, "%Y%m%d").date()
    result = date.fromisoformat(value)
    if result.isoformat() != value:
        raise ValueError
    return result


def _number(value, *, missing=True):
    if missing and value in ("", "-"):
        return StockNumber(value=None, unknown_reason="not_reported")
    return StockNumber(value=value, unknown_reason=None)


def _absent(reason="no_rows"):
    return StockNumber(value=None, unknown_reason=reason)


def _no_duplicates(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError
        value[key] = item
    return value


def _sse(part, key):
    raw = part["body"]
    if (
        not isinstance(raw, bytes)
        or not 1 <= len(raw) <= MAX_SSE_BYTES
        or part["request_url"] != SSE_REQUEST_URLS[key]
    ):
        raise ValueError
    body = json.loads(
        raw.decode("utf-8"),
        object_pairs_hook=_no_duplicates,
        parse_constant=lambda _: (_ for _ in ()).throw(ValueError()),
    )
    if (
        not isinstance(body, dict)
        or body.get("sqlId") != SSE_SQL_IDS[key]
        or body.get("isPagination") != ("true" if key == "distributions" else "false")
        or body.get("actionErrors") != []
        or body.get("actionMessages") != []
        or body.get("fieldErrors") != {}
        or not isinstance(body.get("result"), list)
    ):
        raise ValueError
    rows = body["result"]
    if len(rows) > (5 if key == "distributions" else 1) or any(
        not isinstance(row, dict)
        or len(row) > 100
        or any(
            not isinstance(k, str) or not isinstance(v, (str, type(None))) for k, v in row.items()
        )
        or any(len(v) > 1024 for v in row.values() if isinstance(v, str))
        for row in rows
    ):
        raise ValueError
    for row in rows:
        for identity in ("COMPANY_CODE", "A_STOCK_CODE"):
            if identity in row and row[identity] != "600519":
                raise ValueError
    evidence = StockEvidence(
        source_id=f"sse-stock-{key}/v1",
        evidence_url=SSE_REQUEST_URLS[key],
        body_sha256=hashlib.sha256(raw).hexdigest(),
        received_at=part["received_at"],
    )
    return body, rows, evidence


def _sdk(part, key):
    body = part["body"]
    if (
        not isinstance(body, dict)
        or set(body) != {"fields", "rows"}
        or not isinstance(body["fields"], list)
        or tuple(body["fields"]) != SDK_FIELDS[key]
        or not isinstance(body["rows"], list)
        or len(body["rows"]) > (MAX_SDK_ROWS if key == "quote" else 1)
    ):
        raise ValueError
    rows = []
    for source in body["rows"]:
        if (
            not isinstance(source, list)
            or len(source) != len(SDK_FIELDS[key])
            or any(not isinstance(value, str) or len(value) > 256 for value in source)
        ):
            raise ValueError
        row = dict(zip(SDK_FIELDS[key], source, strict=True))
        if row["code"] != SOURCE_CODE:
            raise ValueError
        rows.append(row)
    evidence = StockEvidence(
        source_id=f"baostock-stock-{key}/v1",
        evidence_url=SDK_URLS[key],
        body_sha256=hashlib.sha256(
            json.dumps(body, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest(),
        received_at=part["received_at"],
    )
    return rows, evidence


def _company(company, basic):
    _, rows, evidence = _sse(company, "company")
    basics, identity_evidence = _sdk(basic, "basic")
    if len(rows) != 1 or len(basics) != 1:
        raise ValueError
    row, identity = rows[0], basics[0]
    if (
        row.get("COMPANY_CODE") != "600519"
        or row.get("A_STOCK_CODE") != "600519"
        or row.get("STATE_CODE_A_DESC") != "上市"
        or identity["code_name"] != row.get("COMPANY_ABBR")
        or identity["type"] != "1"
        or identity["status"] != "1"
        or identity["outDate"] != ""
        or _day(identity["ipoDate"]) != _day(row["A_LIST_DATE"], compact=True)
        or row.get("CSRC_CODE") != "C"
        or row.get("CSRC_GREAT_CODE") != "15"
    ):
        raise ValueError
    return StockCompany(
        full_name=row["FULL_NAME"],
        short_name=row["COMPANY_ABBR"],
        listing_date=_day(row["A_LIST_DATE"], compact=True),
        market_board=row["SEC_TYPE"],
        region=row["AREA_NAME"],
        industry=row["CSRC_GREAT_CODE_DESC"],
        industry_classification="中国上市公司协会行业分类",
        evidence=evidence,
        identity_evidence=identity_evidence,
    )


def _shares(part):
    _, rows, evidence = _sse(part, "shares")
    if len(rows) != 1:
        raise ValueError
    row = rows[0]
    return StockShares(
        as_of=_day(row["TRADE_DATE"], compact=True),
        reported_total=_number(row["TOTAL_DOMESTIC_VOL"]),
        evidence=evidence,
    )


def _industry(part):
    rows, evidence = _sdk(part, "industry")
    if not rows:
        return StockIndustry(
            name=None,
            code=None,
            updated_on=None,
            classification="证监会行业分类",
            unknown_reason="no_rows",
            evidence=evidence,
        )
    row = rows[0]
    match = re.fullmatch(r"([A-Z]\d{2})(.+)", row["industry"])
    if not match or row["code_name"] != "贵州茅台":
        raise ValueError
    return StockIndustry(
        name=match[2],
        code=match[1],
        updated_on=_day(row["updateDate"]),
        classification=row["industryClassification"],
        unknown_reason=None,
        evidence=evidence,
    )


def _quote(part):
    rows, evidence = _sdk(part, "quote")
    if not rows:
        return StockQuote(
            trade_date=None,
            close=_absent(),
            pe_ttm=_absent(),
            pb_mrq=_absent(),
            volume=_absent(),
            turnover=_absent(),
            evidence=evidence,
        )
    parsed = []
    for row in rows:
        if row["adjustflag"] != "3" or row["tradestatus"] != "1" or row["isST"] not in {"0", "1"}:
            raise ValueError
        value = StockQuote(
            trade_date=_day(row["date"]),
            close=_number(row["close"]),
            pe_ttm=_number(row["peTTM"]),
            pb_mrq=_number(row["pbMRQ"]),
            volume=_number(row["volume"]),
            turnover=_number(row["turn"]),
            evidence=evidence,
        )
        end = evidence.received_at.astimezone(ZONE).date() - timedelta(days=1)
        start = max(end - timedelta(days=30), date(2026, 1, 1))
        if not start <= value.trade_date <= end:
            raise ValueError
        for key in ("open", "high", "low", "amount", "pctChg", "psTTM", "pcfNcfTTM"):
            _number(row[key])
        ohlc = [_number(row[key], missing=False).value for key in ("open", "high", "low", "close")]
        if not (0 < ohlc[2] <= min(ohlc[0], ohlc[3]) <= max(ohlc[0], ohlc[3]) <= ohlc[1]):
            raise ValueError
        parsed.append(value)
    dates = [item.trade_date for item in parsed]
    if dates != sorted(set(dates)):
        raise ValueError
    return parsed[-1]


def _financials(part):
    rows, evidence = _sdk(part, "profit")
    if not rows:
        return StockFinancials(
            period_end=None,
            published_on=None,
            revenue=_absent(),
            net_profit=_absent(),
            eps_ttm=_absent(),
            eps_ttm_unit="yuan_per_share",
            roe_average=_absent(),
            roe_average_unit="ratio",
            evidence=evidence,
        )
    row = rows[0]
    for key in ("npMargin", "gpMargin", "totalShare", "liqaShare"):
        _number(row[key])
    return StockFinancials(
        period_end=_day(row["statDate"]),
        published_on=_day(row["pubDate"]),
        revenue=_number(row["MBRevenue"]),
        net_profit=_number(row["netProfit"]),
        eps_ttm=_number(row["epsTTM"]),
        eps_ttm_unit="yuan_per_share",
        roe_average=_number(row["roeAvg"]),
        roe_average_unit="ratio",
        evidence=evidence,
    )


def _distributions(part):
    body, rows, evidence = _sse(part, "distributions")
    page = body["pageHelp"]
    total = page["total"]
    if (
        not isinstance(page, dict)
        or type(total) is not int
        or not 0 <= total <= 1000
        or page.get("pageNo") != 1
        or type(page.get("pageNo")) is not int
        or page.get("pageSize") != 5
        or type(page.get("pageSize")) is not int
        or page.get("pageCount") != max(1, (total + 4) // 5)
        or type(page.get("pageCount")) is not int
        or page.get("data") != rows
        or len(rows) != min(total, 5)
    ):
        raise ValueError
    records = []
    for index, row in enumerate(rows, 1):
        if (
            row.get("COMPANY_CODE") != "600519"
            or row.get("A_STOCK_CODE") != "600519"
            or row.get("COMPANY_ABBR") != "贵州茅台"
            or row.get("NUM") != str(index)
        ):
            raise ValueError
        # A_AFTR_TAX_DIV is intentionally not a personal after-tax cash fact.
        # Tax treatment varies; neither a compound SDK value nor a display
        # equality between the public columns gives an account posting right.
        net_raw = row["A_AFTR_TAX_DIV"]
        if not isinstance(net_raw, str) or not re.fullmatch(
            r"(?:\d+(?:\.\d+)?(?:或\d+(?:\.\d+)?)?|-|)", net_raw
        ):
            raise ValueError
        records.append(
            StockDistribution(
                record_date=_day(row["A_REG_DATE"], compact=True),
                ex_date=_day(row["A_DIV_DATE"], compact=True),
                gross_cash_per_share=row["A_BEFR_TAX_DIV"],
                net_cash_per_share=_absent("tax_treatment_varies"),
            )
        )
    return StockDistributions(
        records=tuple(records),
        total_reported=total,
        ttm_yield=_absent("coverage_unverified"),
        evidence=evidence,
    )


def parse_stock_profile(documents, *, received_at, now):
    """Parse seven closed responses; callers own IO and the explicit clock.

    SSE bodies are original UTF-8 JSON bytes and their exact ``request_url``
    is mandatory: the official shares response does not echo the stock code.
    SDK bodies are closed JSON objects
    containing the exact ``fields`` list and ``rows`` list, with no SDK error
    strings. Each document has its own actual aware ``received_at``.
    """
    try:
        if not isinstance(documents, dict) or set(documents) != DOCUMENT_KEYS:
            raise ValueError
        for key, part in documents.items():
            expected = (
                {"body", "received_at", "request_url"}
                if key in SSE_SQL_IDS
                else {"body", "received_at"}
            )
            if not isinstance(part, dict) or set(part) != expected:
                raise ValueError
        batch = StockProfileBatch(
            received_at=received_at,
            company=_company(documents["company"], documents["basic"]),
            shares=_shares(documents["shares"]),
            quote=_quote(documents["quote"]),
            financials=_financials(documents["profit"]),
            industry=_industry(documents["industry"]),
            distributions=_distributions(documents["distributions"]),
        )
        return admit(batch, now=now)
    except (ValueError, TypeError, KeyError, AttributeError, ArithmeticError, UnicodeError):
        raise StockProfileRejected() from None
